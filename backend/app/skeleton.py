"""Fixed career skeleton (what never changes) + skill-period arithmetic.

In ideal-sample mode the LLM rewrites project *content*, but periods, headcounts, employers and
seniority come from the real history, and skill years are computed here from project periods so the
skill table always agrees with the project list (clients check exactly this).
"""
import re

from .schemas import SampleResume

_YM = re.compile(r"(\d{4})年(\d{1,2})月")


def _ym(s: str) -> int:
    m = _YM.search(s)
    if not m:
        raise ValueError(f"bad date: {s}")
    return int(m.group(1)) * 12 + int(m.group(2)) - 1


def months(p: dict) -> int:
    return _ym(p["period_end"]) - _ym(p["period_start"]) + 1


def fmt_months(n: int) -> str:
    y, m = divmod(n, 12)
    if y and m:
        return f"{y}年{m}ヶ月"
    return f"{y}年" if y else f"{m}ヶ月"


def headcount(p: dict) -> int:
    m = re.search(r"(\d+)\s*名", p["team_size"])
    return int(m.group(1)) if m else 0


def skeleton(candidate: dict) -> list[dict]:
    """What the LLM must keep. Original content is included as 'working-style source', not as text to copy."""
    out = []
    for p in candidate["projects"]:
        out.append({
            "id": p["id"],
            "period": f'{p["period_start"]}～{p["period_end"]}',
            "months": months(p),
            "employer": p["company"],
            "headcount": headcount(p),
            "original_role": p["role"],
            "original_phases": p["phases"],
            "original_way_of_working": p["efforts"] + p.get("metrics", []),
        })
    return out


def _norm(s: str) -> str:
    return re.sub(r"[\s・.\-]", "", s).lower()


_VER = re.compile(r"[\s（(]*(?:v?\d[\d.x]*|LTS|系)[^、,]*$", re.I)


def base_name(item: str) -> str:
    """'Python 3.12' -> 'Python', 'Ubuntu 24.04 LTS' -> 'Ubuntu', 'AWS（ECS Fargate）' -> 'AWS'."""
    item = re.split(r"[（(]", item)[0].strip()
    return _VER.sub("", item).strip() or item


def project_tags(sp) -> list[str]:
    tags = list(sp.skill_tags)
    for g in sp.environment:
        tags += [base_name(i) for i in g.items]
    return tags


def skill_periods(candidate: dict, resume: SampleResume) -> dict[str, int]:
    """skill name -> total months across projects that use it (skill_tags + 開発環境 entries)."""
    by_id = {p["id"]: p for p in candidate["projects"]}
    total: dict[str, int] = {}
    canon: dict[str, str] = {}
    for sp in resume.projects:
        base = by_id.get(sp.id)
        if not base:
            continue
        seen = set()
        for tag in project_tags(sp):
            k = _norm(tag)
            if k in seen:
                continue
            seen.add(k)
            canon.setdefault(k, tag)
            total[k] = total.get(k, 0) + months(base)
    return {canon[k]: v for k, v in total.items()}


def mentions(tag: str, text: str) -> bool:
    """Does normalized `text` mention skill `tag`? ASCII names match on word boundaries (Go != Django/Google)."""
    t, x = _norm(tag), _norm(text)
    if not t:
        return False
    if t.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", x) is not None
    return t in x


def lookup_period(periods: dict[str, int], name: str) -> int | None:
    k = _norm(name)
    for tag, n in periods.items():
        if _norm(tag) == k:
            return n
    return None


# ---------------- deterministic validation (ideal mode) ----------------

_YEARS = re.compile(r"(\d+(?:\.\d+)?)\s*年以上")
_META = re.compile(r"(期間|所属|体制)\s*[：:]")
NOT_A_SKILL = {"restapi", "api", "rest", "webapi"}
_NEGATIVE = re.compile(r"(確認できません|確認できない|未経験ですが|未経験のため|経験はありません|経験がありません|経験はない|経験がない|"
                       r"経験こそ|直接の経験|携わったことはありません|ではありませんが)")


def merged_view(candidate: dict, resume: SampleResume) -> list[dict]:
    """What the PDF will show per project (system-fixed fields + LLM content)."""
    by_id = {p["id"]: p for p in candidate["projects"]}
    out = []
    for i, sp in enumerate(resume.projects, 1):
        b = by_id.get(sp.id, {})
        out.append({
            "項番": i, "期間(システム表示)": f'{b.get("period_start")}～{b.get("period_end")}（{b.get("duration")}）',
            "所属(システム表示)": b.get("company"), "体制人数(システム表示)": headcount(b) if b else None,
            **sp.model_dump(),
        })
    return out


def validate(candidate: dict, analysis, resume: SampleResume) -> list[str]:
    issues: list[str] = []
    periods = skill_periods(candidate, resume)
    all_tags = list(periods)

    for req in analysis.must_requirements + analysis.nice_requirements:
        m = _YEARS.search(req.text)
        if not m:
            continue
        need = round(float(m.group(1)) * 12)
        hits = [t for t in all_tags if mentions(t, req.text)]
        kind = "必須" if req in analysis.must_requirements else "尚可"
        if not hits:
            issues.append(f"{kind}「{req.text}」：該当技術がどの案件の skill_tags にもない。求人の表記どおりの技術名を、"
                          f"合計{fmt_months(need)}以上になる案件の skill_tags と内容に入れること。")
            continue
        best = max(hits, key=lambda t: periods[t])
        if periods[best] < need:
            issues.append(f"{kind}「{req.text}」：{best} の案件期間合計は {fmt_months(periods[best])} で、"
                          f"{fmt_months(need)}に足りない。時代考証に合う範囲で、{best} を使う案件を増やす"
                          f"（その案件の内容・環境・skill_tags も一貫させる）。")

    # the body must read as someone who has done this job: no admissions of missing experience
    body = {"職務要約": resume.summary, "自己PR": " ".join(resume.self_pr),
            "活かせる経験": " ".join(k.evidence for k in resume.key_experiences)}
    for i, sp in enumerate(resume.projects, 1):
        body[f"項番{i}"] = " ".join([sp.overview, *sp.tasks, *sp.efforts, sp.outcome or ""])
    for where, txt in body.items():
        m = _NEGATIVE.search(txt)
        if m:
            issues.append(f"{where}に経験不足を示す表現「{m.group(0)}」がある。求人の業務を実際に経験した人物として、"
                          "具体的な担当業務で書き直す（留意点は gaps_and_risks にだけ書く）。")

    # compare the Japanese "service" words only: drop tech names (ASCII), brackets and generic words
    generic = (r"(システム|アプリ|サービス|開発|機能|追加|改修|保守|運用|向け|新規|支援|基盤|構築|管理|移行|段階的|"
               r"プラットフォーム|モバイル|ネイティブ|バックエンド|フロントエンド|インフラ|リニューアル|刷新|[のと・、])")
    titles = [re.sub(generic, "", re.sub(r"[\x00-\x7F（）()「」【】／/]", "", sp.title)) for sp in resume.projects]
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            if _lcs(titles[i], titles[j]) >= 3:
                issues.append(f"項番{i + 1}と項番{j + 1}が同じサービスに見える（{resume.projects[i].title}／{resume.projects[j].title}）。"
                              "案件ごとに別のサービス・クライアントにする。")

    # copied job-post wording (Japanese part only, so tech names don't count)
    jp = lambda t: re.sub(r"[\x00-\x7F（）()「」、。・／/]", "", t)
    prose = {"職務要約": resume.summary, "自己PR": " ".join(resume.self_pr),
             "活かせる経験": " ".join(k.evidence for k in resume.key_experiences)}
    for req in analysis.must_requirements + analysis.nice_requirements:
        for where, txt in prose.items():
            if _lcs(jp(req.text), jp(txt)) >= 12:  # near-verbatim only; short overlaps are fine
                issues.append(f"{where}が求人の要件文「{req.text}」の言い回しをほぼそのまま使っている。"
                              "同じ事実を本人の経験の言葉（具体的な対象・行為）で言い換える。")

    for i, sp in enumerate(resume.projects, 1):
        if _META.search(sp.overview):
            issues.append(f"項番{i}の overview に期間・所属・体制が書かれている。これらはシステムが表示するので本文から削除する。")
    return issues


# bracketed notes like 【採用比較用・架空サンプル】 / （架空サンプル） / [サンプル]: the document must read as a real resume
_LABEL = re.compile(r"[【\[［（(〔][^】\]］）)〕]{0,20}(サンプル|架空|比較用)[^】\]］）)〕]{0,20}[】\]］）)〕]\s*")


def strip_labels(text: str) -> str:
    return _LABEL.sub("", text).strip()


def tidy(resume: SampleResume) -> SampleResume:
    """Silent cleanups that don't need the LLM."""
    r = resume.model_copy(deep=True)
    r.summary = strip_labels(r.summary)
    r.self_pr = [strip_labels(x) for x in r.self_pr]
    for k in r.key_experiences:
        k.evidence = strip_labels(k.evidence)
    for p in r.projects:
        p.title, p.overview = strip_labels(p.title), strip_labels(p.overview)
        p.tasks = [strip_labels(x) for x in p.tasks]
        p.efforts = [strip_labels(x) for x in p.efforts]
        p.outcome = strip_labels(p.outcome) if p.outcome else p.outcome
        p.phases = list(dict.fromkeys(p.phases))
        p.overview = re.sub(r"^\s*(期間|所属|体制)\s*[：:][^。]*?(?:｜|。)", "", p.overview).strip()
        p.overview = re.sub(r"^\s*(所属|体制)\s*[：:][^。]*?(?:｜|。)", "", p.overview).strip()
    for c in r.skill_table:
        c.skills = [s for s in c.skills if _norm(s) not in NOT_A_SKILL]
    r.skill_table = [c for c in r.skill_table if c.skills]
    return r


def downgrade_unmet(candidate: dict, analysis, resume: SampleResume) -> SampleResume:
    """If a year requirement is still unmet after revisions, don't let the 〇×回答 claim otherwise."""
    r = resume.model_copy(deep=True)
    periods = skill_periods(candidate, r)
    for c in r.requirement_checks:
        m = _YEARS.search(c.requirement)
        if not m or c.level != "〇":
            continue
        need = round(float(m.group(1)) * 12)
        hits = [periods[t] for t in periods if mentions(t, c.requirement)]
        if hits and max(hits) < need:
            c.level = "△"
            c.comment = f"案件期間の合計は{fmt_months(max(hits))}で年数要件に未達。" + c.comment
    return r


def _lcs(a: str, b: str) -> int:
    best = 0
    prev = [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best
