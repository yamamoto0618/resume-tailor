"""Merge fixed candidate facts with the LLM rewrite and render an A4 PDF (WeasyPrint)."""
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from weasyprint import HTML

from . import config
from .schemas import JobAnalysis, TailoredResume

TEMPLATES = Path(__file__).parent / "templates"

# Skill-sheet style phase matrix (KNスキルシート)
PHASE_COLUMNS = ["要件定義", "基本設計", "詳細設計", "実装・単体", "結合テスト", "総合テスト", "保守・運用"]
PHASE_MAP = {
    "要件定義": ["要件定義", "要件整理", "データ調査・分析"],
    "基本設計": ["基本設計"],
    "詳細設計": ["詳細設計"],
    "実装・単体": ["実装", "開発", "単体テスト", "不具合改修", "コードレビュー", "環境構築"],
    "結合テスト": ["テスト", "結合テスト"],
    "総合テスト": ["総合テスト", "リリース"],
    "保守・運用": ["保守", "運用", "問い合わせ対応", "障害調査"],
}


def phase_flags(phases: list[str]) -> list[bool]:
    return [any(k in p for p in phases for k in PHASE_MAP[col]) for col in PHASE_COLUMNS]


def build_context(candidate: dict, analysis: JobAnalysis, resume: TailoredResume, source_url: str | None) -> dict:
    rewrites = {p.id: p for p in resume.projects}
    projects = []
    for i, p in enumerate(candidate["projects"], 1):
        rw = rewrites.get(p["id"])
        projects.append({
            "no": i,
            "fact": p,  # fixed fields: period, title, team, role, phases, environment
            "phase_flags": phase_flags(p["phases"]),
            "detail_level": rw.detail_level if rw else "standard",
            "overview": rw.overview if rw else p["overview"],
            "tasks": rw.tasks if rw else p["tasks"],
            "judgment": rw.judgment if rw else None,
            "efforts": rw.efforts if rw else p["efforts"],
            "outcome": rw.outcome if rw else None,
        })

    skill_groups: dict[str, list] = {}
    for s in candidate["skills"]:
        skill_groups.setdefault(s["category"], []).append(s)
    groups = list(skill_groups.items())
    half = (len(groups) + 1) // 2
    # Two side-by-side columns like the original 実務経験 table
    left, right = groups[:half], groups[half:]

    def flatten(gs):
        rows = []
        for cat, items in gs:
            for j, it in enumerate(items):
                rows.append({"cat": cat if j == 0 else None, "span": len(items), **it})
        return rows

    lrows, rrows = flatten(left), flatten(right)
    n = max(len(lrows), len(rrows))
    skill_rows = [(lrows[i] if i < len(lrows) else None, rrows[i] if i < len(rrows) else None) for i in range(n)]

    name = candidate["name"] if config.NAME_DISPLAY == "full" else candidate["name_initial"]
    today = date.today()
    return {
        "name": name,
        "today": f"{today.year}年{today.month}月{today.day}日現在",
        "timeline": candidate["career_timeline"],
        "skill_rows": skill_rows,
        "certifications": candidate["certifications"],
        "resume": resume,
        "analysis": analysis,
        "projects": projects,
        "phase_columns": PHASE_COLUMNS,
        "include_notes": config.INCLUDE_RECRUITER_NOTES,
        "source_url": source_url,
    }


def render_pdf(ctx: dict, out_path: Path) -> Path:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    html = env.get_template("resume.html").render(**ctx)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html, base_url=str(TEMPLATES)).write_pdf(out_path)
    return out_path
