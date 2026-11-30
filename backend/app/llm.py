"""Three-step OpenAI pipeline: analyze job post -> write tailored resume -> fact-check (+1 revision)."""
import json
from pathlib import Path
from typing import Callable

from openai import OpenAI

from . import config
from .schemas import FactCheck, JobAnalysis, TailoredResume

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"


def _knowledge() -> str:
    parts = []
    for p in sorted(KNOWLEDGE_DIR.glob("*.md")):
        parts.append(f"<<< {p.stem} >>>\n{p.read_text(encoding='utf-8')}")
    return "\n\n".join(parts)


def _client() -> OpenAI:
    if not config.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY が未設定です。backend/.env に設定してください。")
    return OpenAI(api_key=config.OPENAI_API_KEY, timeout=600)


def _call(instructions: str, user_input: str, schema):
    kwargs = {}
    model = config.OPENAI_MODEL
    if config.OPENAI_REASONING_EFFORT and (model.startswith("gpt-5") or model.startswith("o")):
        kwargs["reasoning"] = {"effort": config.OPENAI_REASONING_EFFORT}
    resp = _client().responses.parse(
        model=model, instructions=instructions, input=user_input, text_format=schema, **kwargs
    )
    if resp.output_parsed is None:
        raise RuntimeError("モデルの出力を解析できませんでした（拒否または不正なJSON）。")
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


def run_pipeline(candidate: dict, job_text: str, progress: Callable[[str], None] = lambda s: None):
    progress("求人票を分析中")
    analysis = analyze_job(job_text)
    progress("職務経歴書を作成中")
    resume = write_resume(candidate, analysis, job_text)
    progress("事実確認中")
    check = fact_check(candidate, resume)
    if not check.ok and check.issues:
        progress("事実誤りを修正中")
        fb = "\n".join(f"- [{i.location}] {i.problem} → {i.fix}" for i in check.issues)
        resume = write_resume(candidate, analysis, job_text, feedback=fb)
    return analysis, resume, check
