"""Firecrawl (firecrawl.dev): reads web pages in its own cloud browser and returns clean text + links.

Used only where the free routes fall short, so the free plan (1,000 credits a month) lasts:
  * company careers pages the agent's own invisible browser can't read (heavy JavaScript, blocks headless browsers,
    or shows no job links): 1 credit per page,
  * Google-style search when no Serper key has searches left: 2 credits per 10 results.
A daily budget (config.yaml firecrawl.credits_per_day, default 30) keeps it inside the month. Several keys
(FIRECRAWL_API_KEY, FIRECRAWL_API_KEY_2 ...) rotate automatically like every other key; add them on the API keys page.
"""
import re

import requests

from .. import db
from ..settings import CONFIG, now

API = "https://api.firecrawl.dev/v2"
ENV = "FIRECRAWL_API_KEY"
MD_LINK = re.compile(r"\[([^\]\n]{2,160})\]\((https?://[^\s)]+)\)")


def budget_left() -> int:
    per_day = int((CONFIG.get("firecrawl") or {}).get("credits_per_day", 30))
    used = (db.get_settings().get("firecrawl_used") or {}).get(now().strftime("%Y-%m-%d"), 0)
    return max(0, per_day - used)


def available(credits: int = 1) -> bool:
    from .. import keys
    return bool(keys.candidates(ENV)) and budget_left() >= credits


def _spend(n: int):
    day = now().strftime("%Y-%m-%d")
    used = db.get_settings().get("firecrawl_used") or {}
    db.put_setting("firecrawl_used", {day: used.get(day, 0) + n})


def _post(path: str, body: dict, credits: int, timeout: int = 90) -> dict:
    from .. import keys
    if budget_left() < credits:
        raise RuntimeError("Firecrawl: today's credit budget is used (config.yaml firecrawl.credits_per_day)")
    pool = keys.candidates(ENV)
    if not pool:
        raise RuntimeError("no working FIRECRAWL_API_KEY: add one on the API keys page (free at firecrawl.dev)")
    last = ""
    for kid, key in pool:
        r = requests.post(API + path, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        if r.status_code == 200:
            keys.record(kid); _spend(credits)
            return r.json().get("data") or {}
        last = f"{r.status_code} {r.text[:160]}"
        if r.status_code == 401:
            keys.mark(kid, "invalid", last)
        elif r.status_code == 402:
            keys.mark(kid, "used_up", last)          # this account's credits are gone (free credits renew monthly)
        elif r.status_code == 429:
            keys.mark(kid, "quota", last)
        else:
            break                                    # the page itself failed: don't burn the other keys on it
    raise RuntimeError(f"Firecrawl said: {last}")


def scrape(url: str) -> dict:
    """{'title', 'markdown', 'links': [{'text','href'}]} for one page (1 credit)."""
    d = _post("/scrape", {"url": url, "formats": ["markdown", "links"], "onlyMainContent": False,
                          "waitFor": 2500, "timeout": 60000}, credits=1)
    md = d.get("markdown") or ""
    links = [{"text": re.sub(r"[*_`#]+", "", t).strip(), "href": h} for t, h in MD_LINK.findall(md)]
    seen = {l["href"] for l in links}
    links += [{"text": "", "href": h} for h in (d.get("links") or []) if isinstance(h, str) and h not in seen]
    return {"title": (d.get("metadata") or {}).get("title") or "", "markdown": md, "links": links}


def search(q: str, limit: int = 10) -> list[dict]:
    """Search results in Serper's shape [{'link','title','snippet'}] (2 credits per 10 results)."""
    d = _post("/search", {"query": q, "limit": limit}, credits=max(2, (limit + 9) // 10 * 2), timeout=60)
    web = d.get("web") if isinstance(d, dict) else d
    return [{"link": w.get("url", ""), "title": w.get("title", ""), "snippet": w.get("description", "")}
            for w in (web or []) if isinstance(w, dict)]
