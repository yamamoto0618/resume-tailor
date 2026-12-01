"""Structured-output schemas shared by the LLM steps.

All fields are required (OpenAI strict structured outputs); use `None` / [] for "not applicable".
"""
from typing import Literal

from pydantic import BaseModel, Field


# ---------- Step 1: job post analysis ----------

class Requirement(BaseModel):
    text: str = Field(description="求人票の要件を原文に近い表現で")
    kind: Literal["技術", "工程", "業務領域", "マネジメント", "AI活用", "コミュニケーション", "その他"]


class CategoryDecision(BaseModel):
    matched_key: str | None = Field(description="既存カテゴリに該当すればそのkey。該当なしならnull")
    new_key: str | None = Field(description="新規カテゴリの場合のkey（英小文字とハイフン。例：mobile-flutter, backend-python, infra-aws）。既存ならnull")
    new_label: str | None = Field(description="新規カテゴリの表示名（例：モバイル（Flutter））。既存ならnull")
    primary_stack: list[str] = Field(description="この求人の中心となる技術（言語・FW・プラットフォーム・クラウド）2〜5個")
    reason: str = Field(description="判定理由（1文）")


class JobAnalysis(BaseModel):
    job_title: str
    company_or_client: str | None = Field(description="企業名またはエンド業界。不明ならnull")
    employment_type: Literal["業務委託", "SES", "正社員", "契約社員", "不明"]
    industry: str = Field(description="業界・ドメイン")
    project_background: str = Field(description="プロジェクトの背景・詳細（なぜ今募集しているか）")
    responsibilities: list[str] = Field(description="具体的な担当業務")
    required_phases: list[str] = Field(description="担当工程（要件定義、基本設計 など）")
    tech_stack: list[str]
    must_requirements: list[Requirement] = Field(description="必須スキルセット")
    nice_requirements: list[Requirement] = Field(description="尚可スキルセット")
    screening_points: list[str] = Field(description="選考で重視するポイント（明示＋行間から読み取れるもの）")
    ideal_persona: list[str] = Field(description="求められる人材像と能力")
    conditions: str = Field(description="期間・精算幅・稼働・リモート/出社・面談回数など")
    archetype: Literal[
        "生成AI・エージェント開発",
        "バックエンド・API開発",
        "フルスタック・SaaS開発",
        "クラウド基盤・SRE・インフラ",
        "データ基盤・データエンジニアリング",
        "フロントエンド開発",
        "モバイルアプリ開発",
        "テックリード・PL・上流",
        "保守運用・移行",
        "その他",
    ]
    lead_strategy: str = Field(description="この求人に対して職務経歴書の冒頭で何を先に見せるべきか（2〜3文）")
    category: CategoryDecision


# ---------- Step 2: tailored resume ----------

class KeyExperience(BaseModel):
    requirement: str = Field(description="内部用：この項目で応える求人要件（PDFには出さない）")
    evidence: str = Field(
        description="PDFに載る強みの一文（40〜90字）。対象・行為・範囲が分かる自然な文。求人の要件文を写さない。項番参照禁止"
    )
    source_project_ids: list[str]


class ProjectRewrite(BaseModel):
    id: str = Field(description="候補者データの案件ID（p1, p2 ...）。全案件を1回ずつ")
    detail_level: Literal["detailed", "standard", "compact"]
    overview: str = Field(description="サービス概要と、今回の求人に関係する背景（2〜3文）")
    tasks: list[str] = Field(description="担当業務。detailed:4〜6、standard:3〜4、compact:2〜3")
    judgment: str = Field(
        description="本人の判断が見える自然な一文（60〜110字）。難しかった条件、選んだ対応、関係者との進め方、確かめ方が"
        "読み取れること。『→』などの記号でつながず文章で書く。主な取り組みの先頭に通常の箇条書きとして載る"
    )
    efforts: list[str] = Field(description="主な取り組み・工夫。detailed:2〜4、standard:1〜3、compact:0〜1")
    outcome: str | None = Field(
        description="成果。元データの数値は比較条件付きで。数値がない場合は誰にとって何が変わったか。書けなければnull"
    )


class RequirementCheck(BaseModel):
    requirement: str = Field(description="求人票の要件（原文どおり）")
    must: bool = Field(description="必須ならtrue、尚可ならfalse")
    level: Literal["〇", "△", "×"] = Field(description="〇：直接の実務経験あり／△：近い・部分的な経験／×：なし")
    answer: str = Field(
        description="エージェントに返すスキル回答（業界の回答例形式）。年数または『項番Nにて、N名体制で〜を担当』で根拠を示す。"
        "△×は『〜の経験はありませんが、〜の経験があり対応可能です』と代替経験を具体的に。80字程度"
    )
    evidence_location: str = Field(description="職務経歴書のどこに根拠があるか（例：項番2・担当業務2行目）")
    comment: str = Field(description="採用担当者向けの補足（不足点、面談で確認すべき点）")


class TailoredResume(BaseModel):
    target_label: str = Field(description="内部用：対象案件名（短く。PDFには出さない）")
    summary: str = Field(description="職務要約。3〜5文、220〜330字。項番参照禁止")
    key_experiences: list[KeyExperience] = Field(description="活かせる経験・知識・技術。3〜5項目")
    self_pr: list[str] = Field(description="自己PR。2〜4段落、各80〜160字。項番参照禁止")
    projects: list[ProjectRewrite]
    requirement_checks: list[RequirementCheck] = Field(description="必須・尚可の全要件")
    entry_comment: str = Field(
        description="エントリー時の本人コメント3文：①年数＋対応工程 ②最も近い案件で誰と何をどう進めたか ③この経験を活かし貢献できる点。稼働条件の希望は書かない"
    )
    interview_hooks: list[str] = Field(description="面接官がこの経歴書を読んで聞きたくなる質問3〜5個")
    gaps_and_risks: list[str] = Field(description="要件に対して不足・弱い点と、面談での補い方")


# ---------- Step 3: fact check ----------

class FactIssue(BaseModel):
    location: str
    problem: str
    fix: str


class FactCheck(BaseModel):
    ok: bool
    issues: list[FactIssue]


# ---------- Ideal-sample mode: Kubota's career skeleton, content re-targeted to the job ----------

PHASES = Literal[
    "要件定義", "要件整理", "基本設計", "詳細設計", "実装", "単体テスト", "結合テスト", "総合テスト",
    "テスト", "リリース", "環境構築", "運用保守", "障害対応", "コードレビュー", "技術検証",
]


class EnvGroup(BaseModel):
    label: str = Field(description="【】の見出し。例：言語・FW／モバイル／OS・サーバ／DB／クラウド／ツール")
    items: list[str] = Field(description="バージョンはその時期に実在したものだけ（例：2020年ならSwift 5.2、Flutter 1.22）")


class SampleProject(BaseModel):
    id: str = Field(description="骨格の案件ID（p1〜）。全案件を1回ずつ、同じ順番で")
    title: str = Field(description="案件名。実在の職務経歴書にありそうな素朴な名前（例：『店舗向け在庫管理アプリの新規開発』）")
    industry: str = Field(description="業界・ドメイン（短く）")
    team_breakdown: str | None = Field(description="体制の内訳（例：PM1名、iOS2名、Android2名、サーバ3名）。人数合計は骨格の人数と一致。不要ならnull")
    role: str
    phases: list[PHASES]
    environment: list[EnvGroup]
    skill_tags: list[str] = Field(
        description="この案件で実務として使った主要技術の正規名（スキル年数の集計に使う）。例：Flutter, Dart, Kotlin, Swift, Firebase, AWS"
    )
    overview: str = Field(description="概要2〜3文。サービス内容と、この案件の状況・制約")
    tasks: list[str] = Field(description="担当業務。重要案件4〜6、その他2〜4")
    efforts: list[str] = Field(description="主な取り組み・工夫した点。先頭は本人の判断が見える一文。重要案件2〜4、その他1〜2")
    outcome: str | None = Field(description="成果。数値を使うのは経歴全体で2〜3案件まで。比較条件付き。なければ誰にとって何が変わったか、またはnull")


class SkillCategory(BaseModel):
    category: str = Field(description="例：言語・FW／モバイル／クラウド／DB／AI駆動開発／ツール")
    skills: list[str] = Field(description="skill_tags に出てくる正規名のみ。期間はシステムが案件期間から自動計算する")


class SampleResume(BaseModel):
    summary: str = Field(description="職務要約。3〜5文、220〜330字。項番参照禁止")
    key_experiences: list[KeyExperience] = Field(description="活かせる経験・知識・技術。3〜5項目")
    self_pr: list[str] = Field(description="自己PR。2〜4段落、各80〜160字。項番参照禁止")
    projects: list[SampleProject]
    skill_table: list[SkillCategory] = Field(description="実務経験表。4〜6カテゴリ、合計12〜20技術")
    requirement_checks: list[RequirementCheck] = Field(description="必須・尚可の全要件（このサンプル経歴での充足）")
    entry_comment: str
    interview_hooks: list[str]
    gaps_and_risks: list[str] = Field(description="意図的に満たしていない尚可など、サンプルとしての留意点")


# ---------- Tailoring a category base to one job post ----------

class TailorPatch(BaseModel):
    summary: str = Field(description="職務要約。3〜5文、220〜330字、です・ます調。項番参照禁止")
    key_experiences: list[KeyExperience] = Field(description="活かせる経験・知識・技術。3〜5項目")
    self_pr: list[str] = Field(description="自己PR。2〜4段落、各80〜160字、です・ます調。項番参照禁止")
    project_patches: list[SampleProject] = Field(
        description="差し替える案件だけを完全な形で（id は差し替え対象）。要件の不足を埋める案件と、"
        "言い回しを求人の業務に寄せる直近・関連案件。通常2〜4件、不足が大きければそれ以上"
    )
    skill_table: list[SkillCategory] = Field(description="差し替え後の案件に合わせた実務経験表。4〜6カテゴリ、12〜20技術")
    requirement_checks: list[RequirementCheck]
    entry_comment: str
    interview_hooks: list[str]
    gaps_and_risks: list[str]
