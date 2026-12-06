"""OpenAI spend and remaining credit for the UI footer.

OpenAI has no API that returns the prepaid credit balance for a normal API key, so the balance is
OPENAI_CREDIT_USD (what you had on OPENAI_CREDIT_SINCE) minus what was spent since then:
- this app's own spend, summed from output/*/result.json (instant, this app only), and
- if OPENAI_ADMIN_KEY is set, the organization's spend from the Costs API (all usage, reported with some delay).
"""
import json
import time
from datetime import datetime

import requests

from . import config

_cache: dict = {"at": 0.0, "value": None}
COSTS_TTL = 60  # seconds; the Costs API is not live anyway


def _since_ts() -> float:
    if config.OPENAI_CREDIT_SINCE:
        return datetime.fromisoformat(config.OPENAI_CREDIT_SINCE).timestamp()
    return datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def app_spend(since: float) -> float:
    total = 0.0
    for p in config.OUTPUT_DIR.glob("*/result.json"):
        try:
            if p.stat().st_mtime < since:
                continue
            total += json.loads(p.read_text(encoding="utf-8")).get("usage", {}).get("cost_usd", 0) or 0
        except (OSError, json.JSONDecodeError):
            continue
    return total


def org_spend(since: float) -> float | None:
    if not config.OPENAI_ADMIN_KEY:
        return None
    if time.time() - _cache["at"] < COSTS_TTL:
        return _cache["value"]
    total, page = 0.0, None
    for _ in range(20):
        params = {"start_time": int(since), "bucket_width": "1d", "limit": 180}
        if page:
            params["page"] = page
        r = requests.get("https://api.openai.com/v1/organization/costs", params=params,
                         headers={"Authorization": f"Bearer {config.OPENAI_ADMIN_KEY}"}, timeout=20)
        r.raise_for_status()
        d = r.json()
        for bucket in d.get("data", []):
            for res in bucket.get("results", []):
                total += float((res.get("amount") or {}).get("value") or 0)
        if not d.get("has_more"):
            break
        page = d.get("next_page")
    _cache.update(at=time.time(), value=total)
    return total


def summary() -> dict:
    since = _since_ts()
    app = app_spend(since)
    org_error = None
    try:
        org = org_spend(since)
    except requests.RequestException as e:
        org, org_error = None, f"Costs APIの取得に失敗しました（{e.__class__.__name__}）"
    spent = org if org is not None else app
    credit = config.OPENAI_CREDIT_USD
    return {
        "since": datetime.fromtimestamp(since).strftime("%Y-%m-%d"),
        "app_spend_usd": round(app, 4),
        "org_spend_usd": None if org is None else round(org, 4),
        "spend_source": "org" if org is not None else "app",
        "credit_usd": credit,
        "balance_usd": None if credit is None else round(credit - spent, 4),
        "error": org_error,
    }
