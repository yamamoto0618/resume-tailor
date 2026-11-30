"""Best-effort job-post fetcher.

Public pages (Wantedly, Green, many company/agency sites) usually work.
BizReach / doda / some others need login or block bots: we detect that and
ask the user to paste the text instead.
"""
import json
import re

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
MAX_CHARS = 30000
LOGIN_HINTS = ("ログインして", "会員登録して", "ログインが必要", "Sign in to", "ログイン・会員登録")
JOB_HINTS = ("必須", "歓迎", "業務内容", "仕事内容", "応募資格", "求める", "スキル", "開発環境", "募集")


class FetchError(Exception):
    pass


def _clean(text: str) -> str:
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _jsonld_jobposting(soup: BeautifulSoup) -> str | None:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for it in items:
            if isinstance(it, dict) and it.get("@type") == "JobPosting":
                parts = [it.get("title", "")]
                org = it.get("hiringOrganization")
                if isinstance(org, dict):
                    parts.append(f"企業: {org.get('name', '')}")
                for key in ("employmentType", "skills", "qualifications", "experienceRequirements"):
                    if it.get(key):
                        parts.append(f"{key}: {it[key]}")
                desc = BeautifulSoup(it.get("description", ""), "lxml").get_text("\n")
                parts.append(desc)
                return _clean("\n".join(str(p) for p in parts if p))
    return None


def _next_data_strings(soup: BeautifulSoup) -> str | None:
    """Pull long Japanese strings out of Next.js payloads (e.g. Wantedly)."""
    tag = soup.find("script", id="__NEXT_DATA__")
    if not tag or not tag.string:
        return None
    out: list[str] = []

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and len(v) > 40 and re.search(r"[ぁ-んァ-ン一-龥]", v):
            out.append(v)

    try:
        walk(json.loads(tag.string))
    except json.JSONDecodeError:
        return None
    seen, uniq = set(), []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return _clean("\n\n".join(uniq)) or None


def fetch_job_text(url: str) -> str:
    try:
        resp = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"}, timeout=25)
    except requests.RequestException as e:
        raise FetchError(f"URLにアクセスできませんでした: {e}") from e
    if resp.status_code in (401, 403):
        raise FetchError(f"このサイトは自動取得を許可していません (HTTP {resp.status_code})。求人本文を貼り付けてください。")
    if resp.status_code >= 400:
        raise FetchError(f"HTTP {resp.status_code}。求人本文を貼り付けてください。")
    resp.encoding = resp.apparent_encoding or resp.encoding
    soup = BeautifulSoup(resp.text, "lxml")

    title = soup.title.get_text(strip=True) if soup.title else ""
    candidates = [c for c in (_jsonld_jobposting(soup), _next_data_strings(soup)) if c]

    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "form", "iframe"]):
        t.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    candidates.append(_clean(main.get_text("\n")))

    best = max(candidates, key=lambda c: sum(c.count(h) for h in JOB_HINTS) * 1000 + min(len(c), 20000))
    text = f"{title}\n\n{best}"[:MAX_CHARS]

    hits = sum(text.count(h) for h in JOB_HINTS)
    if len(text) < 400 or hits < 2:
        if any(h in text for h in LOGIN_HINTS):
            raise FetchError("ログインが必要なページのようです（BizReach・doda など）。求人本文を貼り付けてください。")
        raise FetchError("求人本文を取得できませんでした。ページ内容を貼り付けてください。")
    return text
