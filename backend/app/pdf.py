"""Merge fixed candidate facts with the LLM rewrite and render an A4 PDF (WeasyPrint)."""
import re
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from weasyprint import HTML

from . import config
from .schemas import JobAnalysis, SampleResume, TailoredResume
from .skeleton import fmt_months, headcount, lookup_period, skill_periods

TEMPLATES = Path(__file__).parent / "templates"

# Display order of skill categories; unknown categories go last in data order.
CATEGORY_ORDER = ["言語・FW", "クラウド", "DB", "AI駆動開発", "ツール"]
SKILLS_PER_ROW = 2


def skill_rows(skills: list[dict], order: list[str] | None = None) -> list[dict]:
    """Group by category and lay each category's items out SKILLS_PER_ROW per row.

    Returns rows like {"cat": "言語・FW" | None, "span": 3, "cells": [skill|None, ...]}.
    """
    groups: dict[str, list] = {}
    for s in skills:
        groups.setdefault(s["category"], []).append(s)
    pref = order or CATEGORY_ORDER
    ordered = [c for c in pref if c in groups] + [c for c in groups if c not in pref]

    rows = []
    for cat in ordered:
        items = groups[cat]
        chunks = [items[i:i + SKILLS_PER_ROW] for i in range(0, len(items), SKILLS_PER_ROW)]
        for j, chunk in enumerate(chunks):
            rows.append({
                "cat": cat if j == 0 else None,
                "span": len(chunks),
                "cells": chunk + [None] * (SKILLS_PER_ROW - len(chunk)),
            })
    return rows


_REF = re.compile(r"[（(]\s*項番\s*[0-9０-９]+(?:\s*[、,・]\s*[0-9０-９]+)*\s*[）)]|項番\s*[0-9０-９]+\s*(?:にて|で|の)?")


def _clean(text: str | None) -> str | None:
    """Safety net: the resume body must not contain 項番 references (they belong in the agent answers only)."""
    if text is None:
        return None
    return re.sub(r"\s+([。、])", r"\1", _REF.sub("", text)).strip()


def _clean_resume(r: TailoredResume) -> TailoredResume:
    r = r.model_copy(deep=True)
    r.summary = _clean(r.summary)
    r.self_pr = [_clean(x) for x in r.self_pr]
    for k in r.key_experiences:
        k.evidence = _clean(k.evidence)
    for p in r.projects:
        p.overview, p.judgment, p.outcome = _clean(p.overview), _clean(p.judgment), _clean(p.outcome)
        p.tasks = [_clean(x) for x in p.tasks]
        p.efforts = [_clean(x) for x in p.efforts]
    return r


def build_context(candidate: dict, analysis: JobAnalysis, resume, source_url: str | None) -> dict:
    if isinstance(resume, SampleResume):
        return build_ideal_context(candidate, resume)
    resume = _clean_resume(resume)
    rewrites = {p.id: p for p in resume.projects}
    projects = []
    for i, p in enumerate(candidate["projects"], 1):
        rw = rewrites.get(p["id"])
        efforts = list(rw.efforts) if rw else list(p["efforts"])
        if rw and rw.judgment:
            efforts.insert(0, rw.judgment)  # judgment sentence first, same style as the rest
        projects.append({
            "no": i,
            "fact": p,  # fixed fields: period, title, team, role, phases, environment
            "overview": rw.overview if rw else p["overview"],
            "tasks": rw.tasks if rw else p["tasks"],
            "efforts": efforts,
            "outcome": rw.outcome if rw else None,
        })

    name = candidate["name"] if config.NAME_DISPLAY == "full" else candidate["name_initial"]
    today = date.today()
    return {
        "name": name,
        "today": f"{today.year}年{today.month}月{today.day}日現在",
        "timeline": candidate["career_timeline"],
        "skill_rows": skill_rows(candidate["skills"]),
        "skills_per_row": SKILLS_PER_ROW,
        "certifications": candidate["certifications"],
        "resume": resume,
        "projects": projects,
        "footer": "",
    }


def _clean_sample(r: SampleResume) -> SampleResume:
    r = r.model_copy(deep=True)
    r.summary = _clean(r.summary)
    r.self_pr = [_clean(x) for x in r.self_pr]
    for k in r.key_experiences:
        k.evidence = _clean(k.evidence)
    for p in r.projects:
        p.overview, p.outcome = _clean(p.overview), _clean(p.outcome)
        p.tasks = [_clean(x) for x in p.tasks]
        p.efforts = [_clean(x) for x in p.efforts]
    return r


def build_ideal_context(candidate: dict, resume: SampleResume) -> dict:
    resume = _clean_sample(resume)
    rewrites = {p.id: p for p in resume.projects}
    projects = []
    for i, base in enumerate(candidate["projects"], 1):
        rw = rewrites.get(base["id"])
        if rw is None:  # should not happen; fall back to the real project
            fact, overview, tasks, efforts, outcome = base, base["overview"], base["tasks"], base["efforts"], None
        else:
            n = headcount(base)
            team = f"{n}名" + (f"（{rw.team_breakdown}）" if rw.team_breakdown else "")
            fact = {
                "period_start": base["period_start"], "period_end": base["period_end"], "duration": base["duration"],
                "title": rw.title, "industry": rw.industry, "role": rw.role, "phases": rw.phases,
                "environment": {g.label: g.items for g in rw.environment}, "team_size": team,
            }
            overview, tasks, efforts, outcome = rw.overview, rw.tasks, rw.efforts, rw.outcome
        projects.append({"no": i, "fact": fact, "overview": overview, "tasks": tasks,
                         "efforts": efforts, "outcome": outcome})

    periods = skill_periods(candidate, resume)
    skills = []
    for cat in resume.skill_table:
        for name in cat.skills:
            n = lookup_period(periods, name)
            if n:  # drop anything not backed by a project
                skills.append({"category": cat.category, "name": name, "period": fmt_months(n)})

    name = candidate["name"] if config.NAME_DISPLAY == "full" else candidate["name_initial"]
    today = date.today()
    return {
        "name": name,
        "today": f"{today.year}年{today.month}月{today.day}日現在",
        "timeline": candidate["career_timeline"],
        "skill_rows": skill_rows(skills, order=[c.category for c in resume.skill_table]),
        "skills_per_row": SKILLS_PER_ROW,
        "certifications": candidate["certifications"],
        "resume": resume,
        "projects": projects,
        "footer": getattr(config, "SAMPLE_FOOTER", ""),
    }


def render_pdf(ctx: dict, out_path: Path) -> Path:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    html = env.get_template("resume.html").render(**ctx)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    HTML(string=html, base_url=str(TEMPLATES)).write_pdf(out_path)
    return out_path
