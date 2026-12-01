"""Category bases: one high-quality base resume per job category (job type x main stack).

New category  -> a base is generated once (strong model, full write/review/fix) and saved here.
Known category -> every post is tailored from that base (strong model), guided by a deterministic
                 coverage report that says exactly which requirements the base meets or misses.
"""
import json
import re
from datetime import datetime

from . import config
from .schemas import JobAnalysis, SampleResume
from .skeleton import fmt_months, mentions, skill_periods

_YEARS = re.compile(r"(\d+(?:\.\d+)?)\s*年以上")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9.+#]*")
# Words that name no concrete technology: a requirement made only of these can't be judged by skill tags.
GENERIC = {"api", "rest", "restful", "web", "ci", "cd", "ai", "saas", "ui", "ux", "os", "db", "it", "pc", "pm", "pl",
           "sql", "nosql", "rdb", "rdbms", "iac", "sre", "ios", "android", "or", "and", "app", "apps"}
TECH_KINDS = ("技術", "AI活用")


# ---------------- storage ----------------

def _path(key: str):
    return config.CATEGORY_DIR / f"{re.sub(r'[^a-z0-9-]', '-', key.lower())}.json"


def list_categories() -> list[dict]:
    if not config.CATEGORY_DIR.exists():
        return []
    out = []
    for p in sorted(config.CATEGORY_DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        out.append({"key": d["key"], "label": d["label"], "primary_stack": d["primary_stack"],
                    "covers": d.get("covers", []), "posts": len(d.get("posts", []))})
    return out


def load(key: str) -> tuple[dict, SampleResume] | None:
    p = _path(key)
    if not p.exists():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    return d, SampleResume(**d["resume"])


def save(key: str, label: str, primary_stack: list[str], resume: SampleResume, candidate: dict) -> None:
    config.CATEGORY_DIR.mkdir(parents=True, exist_ok=True)
    periods = skill_periods(candidate, resume)
    d = {
        "key": key, "label": label, "primary_stack": primary_stack,
        "created": datetime.now().isoformat(timespec="seconds"),
        # what this base proves, shown to the classifier so it can judge fit
        "covers": [f"{k} {fmt_months(v)}" for k, v in sorted(periods.items(), key=lambda x: -x[1])[:20]],
        "resume": resume.model_dump(),
        "posts": [],
    }
    _path(key).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def record_post(key: str, job_title: str) -> None:
    p = _path(key)
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        d.setdefault("posts", []).append({"title": job_title, "at": datetime.now().isoformat(timespec="seconds")})
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------- coverage ----------------

def _judge(text: str, periods: dict[str, int]) -> tuple[str, str]:
    """-> (status, detail). status: met | short | missing | undecided"""
    words = {w.lower() for w in _WORD.findall(text)} - GENERIC
    hits = [t for t in periods if mentions(t, text) or words & {w.lower() for w in _WORD.findall(t)}]
    m = _YEARS.search(text)
    need = round(float(m.group(1)) * 12) if m else 0
    if not hits:
        if words:
            return "missing", f"該当技術（{', '.join(sorted(words))}）を使った案件がない"
        return "undecided", "技術名で判定できない要件（記述・人物像で示す）"
    best = max(hits, key=lambda t: periods[t])
    if need and periods[best] < need:
        return "short", f"{best} は案件期間合計 {fmt_months(periods[best])}、要件 {fmt_months(need)} に不足"
    return "met", f"{best} {fmt_months(periods[best])}"


def coverage(candidate: dict, analysis: JobAnalysis, resume: SampleResume) -> dict:
    periods = skill_periods(candidate, resume)
    rows = []
    for must, reqs in ((True, analysis.must_requirements), (False, analysis.nice_requirements)):
        for r in reqs:
            if r.kind in TECH_KINDS:
                status, detail = _judge(r.text, periods)
            else:
                status, detail = "undecided", "技術名で判定できない要件（記述・人物像で示す）"
            rows.append({"requirement": r.text, "must": must, "status": status, "detail": detail})
    tech_must = [x for x in rows if x["must"] and x["status"] != "undecided"]
    ratio = sum(x["status"] == "met" for x in tech_must) / len(tech_must) if tech_must else 1.0
    return {"rows": rows, "must_ratio": ratio}


def report_text(cov: dict) -> str:
    mark = {"met": "〇 満たす", "short": "△ 年数不足", "missing": "× 経験なし", "undecided": "－ 記述で示す"}
    return "\n".join(f"- [{'必須' if x['must'] else '尚可'}] {x['requirement']} → {mark[x['status']]}（{x['detail']}）"
                     for x in cov["rows"])
