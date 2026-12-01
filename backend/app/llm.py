"""OpenAI pipeline: the strong model writes category bases once; the fast model analyzes, tailors and reviews every post."""
import json
import re
import threading
from pathlib import Path
from typing import Callable

from openai import OpenAI

from . import config
from .schemas import FactCheck, JobAnalysis, SampleResume, TailoredResume, TailorPatch

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"

# Token usage of the current job (each job runs in its own thread).
_usage = threading.local()


def reset_usage() -> None:
    _usage.calls = []
    _usage.source = "new"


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
        "source": getattr(_usage, "source", "new"),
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

    strong=True  -> OPENAI_MODEL_STRONG (category base resumes, once per category)
    strong=False -> OPENAI_MODEL_FAST (analysis, tailoring, review of every post)
    `stable`: long content that repeats across calls (e.g. a category base). It is placed right after the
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

# カテゴリ判定（category）
カテゴリ＝「職種」×「中心となる技術スタック」。職務経歴書の土台（どの技術の案件を何年積んできたか）が共通になる単位。
- 同じカテゴリの例：FastAPIとDjangoのPythonバックエンド／TerraformとCDKのAWSインフラ／Next.jsとReactのフロントエンド。
- 別カテゴリの例：Flutterモバイルとネイティブ（Swift/Kotlin）モバイル／PythonバックエンドとPHP・Laravelバックエンド／
  AWSインフラとGCPデータ基盤／LLMアプリ開発とRAGなしの一般的なPythonバックエンド（AIが中心なら別カテゴリ）。
- 既存カテゴリ一覧の中に、中心スタックと職種が同じものがあれば matched_key にそのkeyを入れる。
  一部の周辺技術（Firebase、Docker、CI/CD 等）が違うだけなら同じカテゴリ。
- 該当がなければ matched_key=null とし、new_key / new_label を作る。

# 既存カテゴリ一覧
{categories}

参考知識：
{knowledge}
"""


def analyze_job(job_text: str, categories: list[dict]) -> JobAnalysis:
    cats = "\n".join(f"- key={c['key']} ／ {c['label']} ／ 中心: {', '.join(c['primary_stack'])} ／ 土台の技術: {', '.join(c['covers'][:12])}"
                     for c in categories) or "（まだありません）"
    return _call(ANALYZE_INSTRUCTIONS.format(knowledge=_knowledge(), categories=cats), f"# 求人票\n{job_text}", JobAnalysis)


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

IDEAL_INSTRUCTIONS = """あなたは日本のIT業務委託市場を熟知したキャリアアドバイザー兼テックリードです。
採用担当者が応募者の書類と比較するための「理想的なサンプル職務経歴書」を作ります。
土台は実在の候補者（窪田さん）の経歴の骨格です。その骨格を保ったまま、案件の中身を求人に合う形に組み直してください。

# 変えてはいけないもの（骨格）
- 案件の数・順番・期間・所属企業・体制の人数（headcount）。
- キャリアの成長段階：古い案件ほど担当範囲は狭く（実装・テスト中心）、直近ほど上流・設計・リードに広がる。
  骨格の original_role / original_phases の段階感（例：3名チームのリーダー、SE兼PG）を大きく超えない。
- 本人の仕事の進め方：original_way_of_working にある判断の癖（画面モックと仕様書を先に作って合意する、
  影響範囲を確認してから改修する、規約と実装サンプルを先に用意してAIで実装する、リトライ可否を切り分ける、
  検証スクリプトで確認を自動化する、問い合わせ窓口を一本化する 等）を、新しい技術・業界の文脈に移し替えて使う。
  これが「窪田さんらしさ」であり、AI生成っぽさを消す最大の要素。

# 変えるもの（求人に合わせる）
- 各案件の案件名・業界・概要・役割名・担当工程・開発環境・担当業務・取り組み・成果。
- 例：モバイル求人なら、Flutter / Dart / Swift / Kotlin / Firebase などを使う案件に組み直す。
  ただし全案件をモバイルにしない。キャリア初期はWeb・バックエンド中心→途中からモバイルに軸足、のような自然な移行にする。

# 必須・尚可の充足
- 必須スキルはすべて、直近〜中盤の複数案件で明確に満たす。年数要件（3年以上 等）は、その技術を skill_tags に含む案件の
  期間合計で満たす（年数はシステムが案件期間から自動計算するので、足りる数の案件に入れること）。
- 尚可は7〜8割程度を自然に満たし、1〜2個は未経験または浅い経験のまま残す（全部満たすと不自然）。
- 求人の業界は直近1案件（多くても2案件）に入れる程度。他の案件は業界をばらけさせる。
- 案件はそれぞれ別のサービス・別のクライアント。同じサービスを2つの案件に分けて書かない。
- skill_tags と開発環境には、その案件で使った言語・FW・DB・クラウドを漏れなく入れる（保守案件でも使った言語は入れる）。
- 求人で重視される人物像（一人称・自走・合意形成・リード等）は、本人の判断の一文と担当業務の事実で示す。

# 時代考証（必須）
- 各案件の期間に実在した技術・バージョンだけを使う。例：Jetpack Composeの実務は2021年後半以降、SwiftUIは2019年秋以降、
  Flutter 2.0は2021年3月、Claude Codeは2025年以降、GitHub Copilotは2022年以降、LLM API組込みは2023年以降が自然。
- 技術の組み合わせは実際の現場でありそうなものにする（流行語の詰め込み禁止）。

# AI生成っぽさを消す
- 求人票の文言・見出し・言い回しを写さない。「求人」「貴社」「今回の案件」など特定の求人を前提にした言葉を書かない。
- 「〜を実現」「シームレス」「多角的」「包括的」「最適化を推進」「高品質な」「〜に貢献」の多用、同じ文型の反復を避ける。
- 数値成果は経歴全体で2〜3か所まで。きれいすぎる数字（50%、2倍）より、比較条件付きの控えめな数字（約30分→約5分、約27%）。
- 案件ごとに書く量に濃淡をつける（直近・関連の深い2〜3案件は詳しく、古い案件は短く）。
- 文体は元の窪田さんの職務経歴書と同じ、素朴で具体的な「〜を担当。」「〜した。」調。
- 「項番N」や「→」を本文に書かない。
- 職務要約と自己PRは、元の職務経歴書と同じ「です・ます」調の、主語と述語がそろった普通の文章で書く
  （例：「〜を担当してきました。」「〜を大切にしています。」）。体言止めの連続や「経験。担当。」のような電報調は禁止。
- 「/」「｜」での語の並列は1文に1つまで。「A/B/C」の羅列ではなく「AとB」と書く。
- 参考知識の中の具体例（判定表、権限判定表、契約管理SaaS など）の名詞を流用しない。本人の進め方は
  original_way_of_working から、その案件の業務に合う具体物（画面モック、仕様書、状態遷移図、テスト観点表 等）で書く。
- 案件の担当範囲と成果の量は、期間と体制人数に見合う規模にする（3ヶ月・3名の案件に機能を詰め込みすぎない）。
- overview に期間・所属・体制人数を書かない（システムが表示する）。
- skill_table には言語・FW・SDK・クラウド・DB・ツールなど「技術名」だけを入れる。「REST API」「API連携」のような概念は入れない。

# 出力
- skill_table は skill_tags に出てくる技術だけで構成。カテゴリ4〜6、合計12〜20技術。
- requirement_checks は、このサンプル経歴での充足を〇△×で正直に（年数は案件期間で判断、回答は項番参照可）。
- gaps_and_risks には、あえて満たしていない尚可や、面談で深掘りされそうな点を書く。

# 参考知識（職務経歴書の作成ルールと、直近の業務委託案件の分析結果）
{knowledge}
"""


BASE_ADDENDUM = """

# 今回はカテゴリの「基本職務経歴書」を作る
- カテゴリ：{label}（中心技術：{stack}）。この基本職務経歴書を土台に、同カテゴリの今後の求人ごとに調整版を作る。
- 下の求人票は、このカテゴリの最初の1件。この求人の必須はすべて満たしつつ、参考知識（直近の業務委託案件の分析）から見た
  このカテゴリで一般的な必須・尚可も広くカバーする：中心技術は合計3年以上、よく求められる周辺技術（クラウド、DB、CI/CD、
  テスト、AI駆動開発 等）も時代考証に合う範囲で複数案件に分散させる。
- ただし自然さのルールは同じ（全尚可を満たさない、詰め込まない、文体、時代考証）。
"""


def write_ideal(candidate: dict, analysis: JobAnalysis, job_text: str, feedback: str | None = None,
                base_for: tuple[str, list[str]] | None = None) -> SampleResume:
    from .skeleton import skeleton

    instructions = IDEAL_INSTRUCTIONS.format(knowledge=_knowledge())
    if base_for:
        instructions += BASE_ADDENDUM.format(label=base_for[0], stack="、".join(base_for[1]))
    user = (
        "# 求人票（原文）\n" + job_text[:15000]
        + "\n\n# 求人分析\n" + analysis.model_dump_json(indent=1)
        + "\n\n# 経歴の骨格（変えてはいけない部分と、本人の仕事の進め方）\n"
        + json.dumps(skeleton(candidate), ensure_ascii=False, indent=1)
        + "\n\n# 元の職務経歴書の自己PR（文体の参考）\n" + candidate.get("original_self_pr", "")
    )
    if feedback:
        user += "\n\n# 前回の下書きへのレビュー指摘（すべて修正すること）\n" + feedback
    return _call(instructions, user, SampleResume, strong=True)


REVIEW_INSTRUCTIONS = """あなたは日本のIT業務委託案件の書類選考を長年担当してきた、厳しい現場責任者です。
理想的なサンプル職務経歴書（案件の中身は求人に合わせて組み直したもの）をレビューし、問題点を挙げてください。

確認観点：
1. 骨格の維持：案件数・順番・期間・所属・体制人数が骨格と一致しているか。古い案件で担当範囲が広すぎないか。
2. 必須要件の充足：すべての必須要件が、案件の具体的な記述で読み取れるか。年数要件は「計算済みスキル年数」で満たしているか。
3. 時代考証：案件期間に存在しなかった技術・バージョン・サービスが出ていないか。
4. 整合性：開発環境・skill_tags・担当業務・スキル表の記述が互いに矛盾していないか。人数内訳の合計が体制人数と一致するか。
5. 自然さ：求人票の文言の写し、流行語の詰め込み、同じ文型の反復、数字の多用、全尚可の充足など、
   「この求人のためにAIが作った」と感じさせる点がないか。「項番」や「→」が本文にないか。
6. 人物像：本人の判断が見える一文が、具体的な状況と行動で書かれているか。

7. 文体：職務要約・自己PRが「です・ます」調の自然な文章か。体言止めの連続、「/」での羅列、抽象的な締め（〜に貢献、見通しを確保）がないか。
8. 規模感：期間と体制人数に対して担当範囲・成果が過大でないか。

期間・所属・体制人数は案件見出しにシステムが表示するため、本文にないことを指摘しない。
軽微な好みの問題は挙げない。問題がなければ ok=true、issues=[]。
"""


def review_ideal(candidate: dict, analysis: JobAnalysis, resume: SampleResume, strong: bool = False) -> FactCheck:
    from .skeleton import fmt_months, merged_view, skeleton, skill_periods

    periods = {k: fmt_months(v) for k, v in skill_periods(candidate, resume).items()}
    body = resume.model_dump(exclude={"projects"})
    body["projects"] = merged_view(candidate, resume)
    user = (
        "# 求人分析\n" + analysis.model_dump_json(indent=1)
        + "\n\n# 経歴の骨格\n" + json.dumps(skeleton(candidate), ensure_ascii=False, indent=1)
        + "\n\n# 計算済みスキル年数（案件期間の合計。PDFのスキル表にはこの値が出る）\n"
        + json.dumps(periods, ensure_ascii=False, indent=1)
        + "\n\n# サンプル職務経歴書（『システム表示』の項目は案件見出しに自動で表示されるので、本文に書く必要はない）\n"
        + json.dumps(body, ensure_ascii=False, indent=1)
    )
    return _call(REVIEW_INSTRUCTIONS, user, FactCheck, strong=strong)


TAILOR_INSTRUCTIONS = """あなたは日本のIT業務委託市場を熟知したキャリアアドバイザー兼テックリードです。
採用担当者が応募者の書類と比較するための「理想的なサンプル職務経歴書」を、カテゴリの基本職務経歴書から、
1件の求人に完全に合う形へ仕上げます。品質の基準は、ゼロから書いた場合と同じです。

# 進め方
1. 「要件の充足状況」（システムが案件期間から機械的に計算したもの）を確認する。
   - × 経験なし／△ 年数不足 の【必須】は、すべて解消すること（最優先）。
     時代考証に合う案件の技術・担当業務を差し替えて、その技術を使う案件と期間を確保する。
     年数はシステムが skill_tags と開発環境の技術から自動計算する（案件期間の合計）。
   - 【尚可】は7〜8割を満たし、関連の薄い1〜2個は満たさないままにする（全部満たすと不自然）。
   - 「記述で示す」要件（一人称、合意形成、リード等）は、担当業務と本人の判断の一文で具体的に示す。
2. project_patches には差し替える案件だけを、完全な形（全フィールド）で入れる。
   - 要件の不足を埋める案件、求人の業務・業界に寄せる直近の関連案件（業界を寄せるのは直近1件程度）。
   - 差し替えない案件は入れない（基本職務経歴書のまま使われる）。
3. 職務要約・活かせる経験・自己PR・skill_table・〇×回答は、仕上がった全体に合わせて書き直す。

# 変えてはいけないもの
- 案件の数・順番・期間・所属・体制人数・キャリアの成長段階（骨格）。古い案件の担当範囲を広げすぎない。
- 本人の仕事の進め方（基本職務経歴書と骨格にある判断の癖）。

# 自然さ（AI生成っぽさを消す）
- 求人票の要件文・言い回しを写さない。「求人」「貴社」「今回の案件」「項番N」「→」を本文に書かない。
- 職務要約・自己PRは「です・ます」調の普通の文章。体言止めの連続、「/」での羅列は使わない。
- 各案件の期間に実在した技術・バージョンだけを使う。同じサービスを2つの案件に分けない。
- 数値成果は経歴全体で2〜3か所まで。案件の規模感は期間と体制人数に見合うものにする。
- skill_table は技術名だけ（「REST API」のような概念は入れない）。

# 参考知識
{knowledge}
"""


def tailor_resume(candidate: dict, analysis: JobAnalysis, job_text: str, base: SampleResume, cov_text: str,
                  feedback: str | None = None) -> SampleResume:
    from .skeleton import merged_view, skeleton

    body = base.model_dump(exclude={"projects", "requirement_checks", "entry_comment", "interview_hooks", "gaps_and_risks"})
    body["projects"] = merged_view(candidate, base)
    # Long, stable part (skeleton + category base) goes first and is cached across posts of the category.
    stable = (
        "# 経歴の骨格\n" + json.dumps(skeleton(candidate), ensure_ascii=False, indent=1)
        + "\n\n# カテゴリの基本職務経歴書\n" + json.dumps(body, ensure_ascii=False, indent=1)
    )
    user = (
        "# 求人票（原文）\n" + job_text[:15000]
        + "\n\n# 求人分析\n" + analysis.model_dump_json(indent=1, exclude={"category"})
        + "\n\n# 基本職務経歴書での要件の充足状況（システム計算）\n" + cov_text
    )
    if feedback:
        user += "\n\n# 前回の仕上げへのレビュー指摘（すべて修正すること）\n" + feedback
    patch: TailorPatch = _call(TAILOR_INSTRUCTIONS.format(knowledge=_knowledge()), user, TailorPatch, stable=stable)

    r = base.model_copy(deep=True)
    r.summary, r.key_experiences, r.self_pr = patch.summary, patch.key_experiences, patch.self_pr
    r.skill_table, r.requirement_checks = patch.skill_table, patch.requirement_checks
    r.entry_comment, r.interview_hooks, r.gaps_and_risks = patch.entry_comment, patch.interview_hooks, patch.gaps_and_risks
    idx = {p.id: i for i, p in enumerate(r.projects)}
    for pp in patch.project_patches:
        if pp.id in idx:
            r.projects[idx[pp.id]] = pp
    return r


def run_pipeline(candidate: dict, job_text: str, progress: Callable[[str], None] = lambda s: None):
    if config.RESUME_MODE != "ideal":
        progress("求人票を分析中")
        analysis = analyze_job(job_text, [])
        progress("職務経歴書を作成中")
        resume = write_resume(candidate, analysis, job_text)
        progress("事実確認中")
        check = fact_check(candidate, resume)
        if not check.ok and check.issues:
            progress("指摘箇所を修正中")
            fb = "\n".join(f"- [{i.location}] {i.problem} → {i.fix}" for i in check.issues)
            resume = write_resume(candidate, analysis, job_text, feedback=fb)
        return analysis, resume, check

    from . import categories
    from .schemas import FactIssue
    from .skeleton import downgrade_unmet, tidy, validate

    progress("求人票を分析中")
    cats = categories.list_categories()
    analysis = analyze_job(job_text, cats)
    dec = analysis.category

    # ① Decide the category (model proposes, code verifies the base really fits)
    base_entry = categories.load(dec.matched_key) if dec.matched_key else None
    if base_entry:
        cov = categories.coverage(candidate, analysis, base_entry[1])
        if cov["must_ratio"] < config.CATEGORY_MIN_MUST_COVERAGE:
            progress(f"カテゴリ「{base_entry[0]['label']}」の土台では必須の充足が不足するため、新カテゴリとして作成します")
            base_entry = None
    if base_entry:
        key, label = base_entry[0]["key"], base_entry[0]["label"]
        _usage.source = f"category:{key}"
    else:
        stack = dec.primary_stack[:2]
        if dec.matched_key or not dec.new_key:  # code overrode the model: name it after this post's own main stack
            slug = "-".join(re.sub(r"[^a-z0-9]+", "", t.lower()) for t in stack) or datetime_stamp()
            key = f"{ARCHETYPE_SLUG.get(analysis.archetype, 'other')}-{slug}"
            label = f"{analysis.archetype}（{'・'.join(stack)}）"
        else:
            key, label = dec.new_key, dec.new_label or f"{analysis.archetype}（{'・'.join(stack)}）"
        if categories.load(key):  # never overwrite an existing base
            key = f"{key}-{datetime_stamp()}"
        _usage.source = f"new-category:{key}"

        # ② New category: build the base with the full quality loop, then save it
        progress(f"新カテゴリ「{label}」の基本職務経歴書を作成中")
        base = tidy(write_ideal(candidate, analysis, job_text, base_for=(label, dec.primary_stack)))
        progress("基本職務経歴書をレビュー中")
        review = review_ideal(candidate, analysis, base, strong=True)
        issues = list(review.issues) + [FactIssue(location="自動チェック", problem=t, fix="指摘どおり修正")
                                         for t in validate(candidate, analysis, base)]
        if issues:
            progress("基本職務経歴書を修正中")
            fb = "\n".join(f"- [{i.location}] {i.problem} → {i.fix}" for i in issues)
            base = tidy(write_ideal(candidate, analysis, job_text, feedback=fb, base_for=(label, dec.primary_stack)))
        categories.save(key, label, dec.primary_stack, base, candidate)
        base_entry = categories.load(key)

    # ③ Tailor the base to this post (same strong model), with a machine-computed gap report
    base = base_entry[1]
    cov = categories.coverage(candidate, analysis, base)
    progress(f"カテゴリ「{label}」の基本職務経歴書から求人に合わせて作成中")
    resume = tidy(tailor_resume(candidate, analysis, job_text, base, categories.report_text(cov)))

    # ④ Quality gate: strong-model review + deterministic checks, up to 2 targeted fixes
    progress("整合性・自然さをレビュー中")
    review = review_ideal(candidate, analysis, resume)
    rule_issues = validate(candidate, analysis, resume)
    all_issues = list(review.issues) + [FactIssue(location="自動チェック", problem=t, fix="指摘どおり修正") for t in rule_issues]
    for _ in range(2):
        if not all_issues:
            break
        progress("指摘箇所を修正中")
        fb = "\n".join(f"- [{i.location}] {i.problem} → {i.fix}" for i in all_issues)
        resume = tidy(tailor_resume(candidate, analysis, job_text, base, categories.report_text(cov), feedback=fb))
        rule_issues = validate(candidate, analysis, resume)
        all_issues = [FactIssue(location="自動チェック", problem=t, fix="指摘どおり修正") for t in rule_issues]

    categories.record_post(key, analysis.job_title)
    resume = downgrade_unmet(candidate, analysis, resume)
    check = FactCheck(ok=not review.issues and not rule_issues,
                      issues=list(review.issues) + [FactIssue(location="自動チェック(最終)", problem=t, fix="未解消")
                                                    for t in rule_issues])
    return analysis, resume, check


ARCHETYPE_SLUG = {
    "生成AI・エージェント開発": "ai", "バックエンド・API開発": "backend", "フルスタック・SaaS開発": "fullstack",
    "クラウド基盤・SRE・インフラ": "infra", "データ基盤・データエンジニアリング": "data", "フロントエンド開発": "frontend",
    "モバイルアプリ開発": "mobile", "テックリード・PL・上流": "lead", "保守運用・移行": "ops", "その他": "other",
}


def datetime_stamp() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y%m%d%H%M%S")
