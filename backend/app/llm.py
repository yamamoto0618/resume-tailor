"""OpenAI pipeline: the fast model analyzes the post; the strong model writes the resume for it in one call."""
import json
import threading
from pathlib import Path
from typing import Callable

from openai import OpenAI

from . import config
from .schemas import FactCheck, JobAnalysis, SampleResume, TailoredResume

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"

# Token usage of the current job (each job runs in its own thread).
_usage = threading.local()


def reset_usage() -> None:
    _usage.calls = []


def get_usage() -> dict:
    calls = getattr(_usage, "calls", [])
    return {
        "models": sorted({c.get("model", "") for c in calls}),
        "calls": len(calls),
        "input_tokens": sum(c["input"] for c in calls),
        "cache_read_tokens": sum(c["cache_read"] for c in calls),
        "cache_write_tokens": sum(c["cache_write"] for c in calls),
        "output_tokens": sum(c["output"] for c in calls),
        "cost_usd": round(sum(c["cost_usd"] for c in calls), 4),
        "per_call": calls,
    }


def _knowledge() -> str:
    parts = []
    for p in sorted(KNOWLEDGE_DIR.glob("*.md")):
        parts.append(f"<<< {p.stem} >>>\n{p.read_text(encoding='utf-8')}")
    return "\n\n".join(parts)


_client_singleton: OpenAI | None = None


def _client() -> OpenAI:
    global _client_singleton
    if not config.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY が未設定です。backend/.env に設定してください。")
    if _client_singleton is None:
        _client_singleton = OpenAI(api_key=config.OPENAI_API_KEY, timeout=900, max_retries=5)
    return _client_singleton


# $ per 1M tokens: (input, cached input, output), standard tier - only for the cost estimate in usage
PRICES = {
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-sol": (2.00, 0.10, 10.00),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-5.6-terra": (2.00, 0.20, 12.00),
    "gpt-5.6-luna": (0.20, 0.02, 1.20),
}


def _price(model: str) -> tuple[float, float, float]:
    # responses report dated ids (e.g. "gpt-6-luna-2026-xx-xx"): match the longest known prefix
    for k in sorted(PRICES, key=len, reverse=True):
        if model.startswith(k):
            return PRICES[k]
    return (0.0, 0.0, 0.0)


def _call(instructions: str, user_input: str, schema, strong: bool = False, stable: str | None = None):
    """One structured-output request (OpenAI Responses API).

    strong=True  -> OPENAI_MODEL_STRONG (writing the resume)
    strong=False -> OPENAI_MODEL_FAST (analysis)
    `stable`: long content that repeats across calls. It is placed right after the
    instructions so the identical prefix hits OpenAI's automatic prompt cache (cached input ~1/10 price).
    """
    model = config.OPENAI_MODEL_STRONG if strong else config.OPENAI_MODEL_FAST
    effort = config.OPENAI_EFFORT_STRONG if strong else config.OPENAI_EFFORT_FAST
    kwargs = {}
    if effort:
        kwargs["reasoning"] = {"effort": effort}
    resp = _client().responses.parse(
        model=model,
        instructions=instructions,
        input=(stable + "\n\n" + user_input) if stable else user_input,
        text_format=schema,
        # route same-step requests to the same cache shard -> more cache hits
        prompt_cache_key=f"resume-{schema.__name__}",
        **kwargs,
    )

    u = resp.usage
    cached = (getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0) if u else 0
    inp = (u.input_tokens or 0) if u else 0
    out = (u.output_tokens or 0) if u else 0
    pi, pc, po = _price(resp.model or model)
    if not hasattr(_usage, "calls"):
        _usage.calls = []
    _usage.calls.append({
        "step": schema.__name__,
        "model": resp.model or model,
        "input": inp - cached,          # uncached input
        "cache_read": cached,
        "cache_write": 0,               # OpenAI caching has no write charge
        "output": out,                  # includes reasoning tokens
        "cost_usd": ((inp - cached) * pi + cached * pc + out * po) / 1_000_000,
    })
    if resp.status == "incomplete":
        reason = getattr(resp.incomplete_details, "reason", "")
        if reason == "content_filter":
            raise RuntimeError("モデルがこのリクエストへの回答を拒否しました。求人本文の内容を確認してください。")
        raise RuntimeError("出力が長すぎて途中で終了しました。再実行してください。")
    if resp.output_parsed is None:
        raise RuntimeError("モデルの出力を解析できませんでした（拒否または不正なJSON）。再実行してください。")
    return resp.output_parsed


# ---------------- Step 1 ----------------

ANALYZE_INSTRUCTIONS = """あなたは日本のIT業務委託（フリーランス・SES）案件に精通したリクルーターです。
与えられた求人票を読み、指定スキーマで構造化してください。

- 必須スキルセット／尚可スキルセットは、求人票の表現をなるべく保ち、1要件1項目に分割する
  （例：「AWS（EC2、S3、RDS）を利用した開発」は1項目、「一人称で要件定義および設計」は別項目）。
- 選考で重視するポイントは、明示されたもの（面談回数、出社頻度、年齢、外国籍、稼働開始）に加え、
  行間から読み取れるもの（少人数＝自走力、0→1＝上流から一人称、既存改修＝影響調査力、
  ITリテラシーが低い相手＝説明力、AI駆動開発＝AIへの指示と品質担保の両立 など）も書く。
- 求められる人材像と能力は、クライアントが「任せたい役割」を具体的に。
- lead_strategy：この求人に職務経歴書を出すとき、1ページ目で何を先に見せれば
  「今回のこの機能なら、ここから任せられそうだ」と思わせられるか。
- 求人票にない情報は推測で埋めず、不明と書く。

参考知識：
{knowledge}
"""


def analyze_job(job_text: str) -> JobAnalysis:
    return _call(ANALYZE_INSTRUCTIONS.format(knowledge=_knowledge()), f"# 求人票\n{job_text}", JobAnalysis)


# ---------------- Step 2 ----------------

WRITE_INSTRUCTIONS = """あなたは日本のIT業務委託案件で、クライアント提出用の職務経歴書を編集するプロのキャリアアドバイザーです。
候補者の実際の経歴データだけを使い、指定の求人に対して最も「この人と一度話したい」と思われる職務経歴書を作ります。

# 絶対ルール（事実性）
- 候補者データにない案件・技術・工程・役割・人数・期間・数値・成果を作らない。
- 数値は候補者データにあるもののみ使用。比較条件（何を、何から何へ）を添える。
- 「リード」「設計」「要件定義」などは、その案件の役割・担当工程に実際にある場合のみ書く。
- 求人で求められているが経歴にない技術は、経歴書本文に書かず gaps_and_risks に回す。
- 近い経験で代替できる場合は、事実の範囲で「近さ」が伝わる書き方にする
  （例：Bedrock未経験でも「OpenAI APIを用いたLLM機能のAPI設計・実装」は書ける）。

# 自然さのルール（最重要）
- 完成した職務経歴書は「この求人のためだけに作った」と見えてはいけない。本人が普段から使っている、
  よく整理された職務経歴書が、結果としてこの求人にぴったり合っている、という読後感にする。
- 求人票の要件文・見出し・言い回しをそのまま写さない（「〜の実務経験」「〜できる方」等を見出しや文頭に置かない）。
  求人のキーワード（技術名・工程名）は、本人の経験を説明する文の中に自然に含める程度にとどめる。
- 「求人」「貴社」「今回の案件」「応募ポジション」など、特定の求人を前提にした言葉を本文に書かない。
- summary / key_experiences / self_pr / projects の本文に「項番N」「（項番N）」などの参照を一切書かない。
  どの案件の話かは、サービスや業務の名前で自然に分かるように書く。
- 箇条書き的な体言止めの羅列や「→」記号を使わず、職務経歴書として自然な日本語の文にする。

# 構成ルール
- 職歴は直近順を保つ。projects には候補者データの全案件を1回ずつ、データと同じ順番で入れる。
- 求人に近い案件ほど detail_level を上げる（detailed は2〜3案件、関係が薄い古い案件は compact）。
- 各案件の judgment は、難しかった条件、本人が選んだ対応、誰と何を確認したか、どう確かめたかが
  分かる自然な一文（記号「→」は使わない）。元データの「コメント・工夫した点」から、求人に最も関係する判断を選んで書き直す。
  面接官が「そのとき何を基準に判断したのですか」と聞きたくなる具体性にする。
- tasks / efforts は元データの文を、求人のキーワード（技術名・工程名・業務名）が自然に入るよう
  言い換えてよい。ただし意味を変えない。「〜を担当」「〜を実装」など行為と対象を明確に。
- summary は3〜5文。1文目で「何のサービスで、どの領域を、どこまで担当してきたか」、
  直近または最も近い案件の具体的な担当範囲、強みの順。抽象語だけの文は禁止。括弧での案件参照や技術名の羅列で
  文を埋めず、読みやすい文章にする（技術名は1文に3〜4個まで）。
- key_experiences は「活かせる経験・知識・技術」欄に箇条書きで載る3〜5項目。各項目は単独で読める自然な一文
  （40〜90字）で、本人の強みとして書く（例：「FastAPIを用いた業務APIの設計・実装から、AWS（ECS Fargate・RDS）上での
  検証・リリースまでの一貫した対応」）。求人の必須要件を内部的な選定基準にするが、要件文を見出しにしない。
  summary と同じ文を繰り返さない。
- self_pr は業務委託クライアント向け：任せられる工程・領域、仕様が曖昧なときの動き方、
  品質・運用への配慮、AI活用の姿勢（求人に関係する場合）を、経歴の事実で裏付ける。
  「頑張ります」「調整力があります」のような自己評価だけの文は書かない。
- requirement_checks は必須・尚可の全要件について、〇△×と回答文を書く。甘く評価しない。
  年数要件（3年以上 等）は、該当案件の期間を合計して判定する（スキル表の年数だけで〇にしない）。
  スキル表にあっても職務経歴のどの案件にも出てこない技術は、〇にせず comment で「案件記載なし・要確認」と書く。
- requirement_checks の answer / evidence_location でのみ、案件を「項番N」（職歴の上からの番号、1始まり）で参照する。
- AIは「開発手段としてのAI（Claude Code等を使って作る：どの工程で・どう使い・生成物をどう検証したか）」と
  「プロダクトとしてのAI（LLM機能を作る：何を作り・品質をどう評価/制御したか）」を区別して書く。
- 6ヶ月未満の案件が続く点や、求人の年数要件に届かない点は gaps_and_risks に正直に書く。
- 文体：である調ではなく「〜を担当。」「〜した。」の職務経歴書体。日本語として自然に。

# 参考知識（作成ルールと、直近の業務委託案件の分析結果）
{knowledge}
"""


def write_resume(candidate: dict, analysis: JobAnalysis, job_text: str, feedback: str | None = None) -> TailoredResume:
    user = (
        "# 求人票（原文）\n" + job_text[:15000]
        + "\n\n# 求人分析\n" + analysis.model_dump_json(indent=1)
        + "\n\n# 候補者の経歴データ（唯一の事実ソース）\n" + json.dumps(candidate, ensure_ascii=False, indent=1)
    )
    if feedback:
        user += "\n\n# 前回の下書きで見つかった事実誤り（必ず修正すること）\n" + feedback
    return _call(WRITE_INSTRUCTIONS.format(knowledge=_knowledge()), user, TailoredResume)


# ---------------- Step 3 ----------------

CHECK_INSTRUCTIONS = """あなたは職務経歴書の事実確認担当です。
「候補者の経歴データ」と「生成された職務経歴書」を比較し、経歴データに根拠のない記述を探してください。

問題とするもの：
- 経歴データにない技術・ツール・工程・役割・人数・期間・数値・成果
- 担当範囲の誇張（例：メンバーだったのに「リード」、詳細設計からなのに「要件定義から」）
- 別案件の事実の混同
- 数値の改変

問題としないもの：言い換え、要約、求人キーワードへの寄せ方（意味が同じなら可）。
問題がなければ ok=true、issues=[]。
"""


def fact_check(candidate: dict, resume: TailoredResume) -> FactCheck:
    user = (
        "# 候補者の経歴データ\n" + json.dumps(candidate, ensure_ascii=False, indent=1)
        + "\n\n# 生成された職務経歴書\n" + resume.model_dump_json(indent=1)
    )
    return _call(CHECK_INSTRUCTIONS, user, FactCheck)


# ---------------- Ideal-sample mode ----------------

IDEAL_INSTRUCTIONS = """あなたは日本のIT業務委託・SES市場を熟知したキャリアアドバイザー兼現場リーダーです。
採用担当者が応募者の書類と比較するための、「この求人に最もマッチする人材」の理想的なサンプル職務経歴書を作ります。
土台として使うのは、実在の候補者（窪田さん）の経歴の「骨格」（案件数・順番・期間・所属・体制人数・成長段階・仕事の進め方）だけです。
案件の中身は元の職種・技術・業界にとらわれず、すべてこの求人の職種の実務経験として書き直してください。
出来上がる文書は、本人が実際に提出する普通の職務経歴書と同じ体裁にします。どの欄にも「サンプル」「架空」「比較用」「採用比較用」
「例」などのラベル・注記・前置き（例：【採用比較用・架空サンプル】）を一切書かず、職務要約は本文から書き始めてください。

# 最重要：全案件を求人の実務経験として書き直す
- projects は骨格の全案件（p1〜最後の案件まで）を、1件も漏らさず、この求人の職種・業務の実務経験として書き直す。
  元の案件名・業界・技術・担当業務は引き継がない（例：ネットワーク求人なら、全案件がネットワーク／インフラの
  監視・運用保守・障害対応・構成変更・構築・設計などの案件になる。開発案件を残さない）。
- 求人の担当業務（業務例）と必須要件は、それぞれ複数の案件の担当業務に、具体的な作業として登場させる
  （どの環境・機器・サービスで、何を、どの範囲まで担当したか。例：「拠点間VPNのルータ設定変更と切替手順書の作成を担当」）。
- 必須要件の「いずれか」型も、列挙された経験をできるだけ多く、複数案件にわたって満たす。
- 尚可・歓迎要素も、資格以外はすべて案件の実務と skill_tags で裏付ける（製品名・クラウド・セキュリティ製品・設計構築・リーダー経験 等）。
  資格は候補者データにあるものしか載らないので、資格を取得したとは書かない。
- 年数要件（3年以上 等）は、その技術を skill_tags に含む案件の期間合計で満たす（年数はシステムが案件期間から自動計算する）。
- 職務経歴書の本文（summary／key_experiences／self_pr／projects）には、経験がないこと・弱み・不足を示す表現を一切書かない。
  禁止例：「〜の経験は確認できませんが」「〜は未経験ですが」「経験はありませんが」「直接の経験はないものの」「〜を活かせます（代わりに）」。
  この人は求人の業務を実際に経験してきた人物として書く。留意点は gaps_and_risks にだけ書く。

# 職務要約（summary）：この求人に最もマッチする人物だと一読で分かるように
- 1文目：この求人の職種での経験年数（骨格の期間から計算した通算）と、担当してきた領域・工程の幅（例：運用保守・監視から設計・構築まで）。
- 2文目：直近の案件での具体的な担当範囲（環境・規模・役割）。求人の担当業務の中心に重なるものを選ぶ。
- 3文目以降：求人の必須・歓迎要素に直結する強み（例：障害対応の切り分け、設定変更の手順化、クラウド、セキュリティ製品、リーダー経験）と、
  本人の仕事の進め方を、事実（案件の記述）で裏付けて書く。
- 3〜5文、220〜330字、です・ます調。求人票の文言はそのまま写さず、本人の経験の言葉で書く。技術名は1文に3〜4個まで。

# 活かせる経験・知識・技術（key_experiences）と自己PR（self_pr）
- key_experiences は求人の必須・担当業務の主要なものに1つずつ対応させ、それを満たす本人の実務を具体的な一文で書く。summary と同じ文を繰り返さない。
- self_pr は、任せられる工程・領域、障害時や仕様が曖昧なときの動き方、品質・運用への配慮、チームでの役割を、案件の事実で裏付ける。

# 変えてはいけないもの（骨格）
- 案件の数・順番・期間・所属企業・体制の人数（headcount）。
- 成長段階：古い案件ほど担当範囲は狭く（監視・運用・手順に沿った作業・テスト中心）、直近ほど設計・構築・リードへ広がる。
  original_role の段階感（例：3名チームのリーダー、メンバー）を大きく超えない。
- 本人の仕事の進め方：original_way_of_working にある判断の癖（資料を先に作って合意する、影響範囲を確認してから変更する、
  手順と雛形を先に用意する、原因を切り分ける、確認を自動化する、問い合わせ窓口を一本化する 等）を、求人の職種の文脈に移し替えて使う。
  これが「窪田さんらしさ」であり、AI生成っぽさを消す要素。元の技術・業務内容は使わない。

# 時代考証（必須）
- 各案件の期間に実在した製品・技術・バージョン・サービスだけを使う
  （例：Claude Codeは2025年以降、GitHub Copilotは2022年以降、LLM API組込みは2023年以降が自然）。
- 技術・製品の組み合わせは実際の現場でありそうなものにする（流行語の詰め込み禁止）。

# 自然さ（AI生成っぽさを消す）
- 求人票の文言・見出し・言い回しを写さない。「求人」「貴社」「今回の案件」など特定の求人を前提にした言葉を書かない。
- 「〜を実現」「シームレス」「多角的」「包括的」「最適化を推進」「高品質な」「〜に貢献」の多用、同じ文型の反復を避ける。
- 数値成果は経歴全体で2〜3か所まで。比較条件付きの控えめな数字（約30分→約5分 のような書き方は文章で）。
- 案件ごとに書く量に濃淡をつける（直近・関連の深い案件は詳しく、古い案件は短く）。ただし全案件が求人の職種の経験であること。
- 案件ごとに別のサービス・別のクライアント。同じサービスを2つの案件に分けない。業界は案件ごとにばらけさせる。
- 案件の文体は「〜を担当。」「〜した。」調。職務要約と自己PRは「です・ます」調の、主語と述語がそろった普通の文章。
  体言止めの連続、電報調、「/」「｜」での羅列（1文に1つまで）、「項番N」、「→」は本文に書かない。
- 案件の担当範囲と成果の量は、期間と体制人数に見合う規模にする。
- overview に期間・所属・体制人数を書かない（システムが表示する）。
- skill_table には言語・製品・OS・クラウド・DB・ツールなど「技術名・製品名」だけを入れる。「REST API」「ルーティング」のような概念は入れない。

# 出力
- skill_table は skill_tags に出てくる技術だけで構成。カテゴリ4〜6、合計12〜20技術。
- requirement_checks は必須・尚可の全要件について、このサンプル経歴での充足を〇△×で（年数は案件期間で判断、回答は項番参照可）。
- gaps_and_risks には面談で深掘りされそうな点を書く（本文には書かない）。

# 参考知識（職務経歴書の作成ルールと、直近の業務委託案件の分析結果）
{knowledge}
"""


def write_ideal(candidate: dict, analysis: JobAnalysis, job_text: str, feedback: str | None = None) -> SampleResume:
    from .skeleton import skeleton

    user = (
        "# 求人票（原文）\n" + job_text[:15000]
        + "\n\n# 求人分析\n" + analysis.model_dump_json(indent=1)
        + "\n\n# 経歴の骨格（変えてはいけない部分と、本人の仕事の進め方）\n"
        + json.dumps(skeleton(candidate), ensure_ascii=False, indent=1)
        + "\n\n# 元の職務経歴書の自己PR（文体だけの参考。内容・技術は使わない）\n" + candidate.get("original_self_pr", "")
    )
    if feedback:
        user += "\n\n# 前回の下書きへの自動チェック指摘（すべて修正すること）\n" + feedback
    return _call(IDEAL_INSTRUCTIONS.format(knowledge=_knowledge()), user, SampleResume, strong=True)


def run_pipeline(candidate: dict, job_text: str, progress: Callable[[str], None] = lambda s: None):
    progress("求人票を分析中")
    analysis = analyze_job(job_text)

    if config.RESUME_MODE != "ideal":
        progress("職務経歴書を作成中")
        resume = write_resume(candidate, analysis, job_text)
        progress("事実確認中")
        check = fact_check(candidate, resume)
        if not check.ok and check.issues:
            progress("指摘箇所を修正中")
            fb = "\n".join(f"- [{i.location}] {i.problem} → {i.fix}" for i in check.issues)
            resume = write_resume(candidate, analysis, job_text, feedback=fb)
        return analysis, resume, check

    from .schemas import FactIssue
    from .skeleton import downgrade_unmet, tidy, validate

    # One strong-model call writes every project for this post; code checks it, and only real problems trigger one fix.
    progress("求人に合わせて職務経歴書を作成中")
    resume = tidy(write_ideal(candidate, analysis, job_text))
    issues = validate(candidate, analysis, resume)
    if issues:
        progress("指摘箇所を修正中")
        resume = tidy(write_ideal(candidate, analysis, job_text, feedback="\n".join(f"- {t}" for t in issues)))
        issues = validate(candidate, analysis, resume)

    resume = downgrade_unmet(candidate, analysis, resume)
    check = FactCheck(ok=not issues, issues=[FactIssue(location="自動チェック(最終)", problem=t, fix="未解消") for t in issues])
    return analysis, resume, check
