"""The company directory: every company job board AutoApply can read, growing every day, swept for roles that fit you.

Where companies come from (all free, no login):
  * Common Crawl (index.commoncrawl.org), a free public archive of the web: it lists the job-board addresses it has
    seen on Greenhouse, Lever, Ashby, Workable, SmartRecruiters and Recruitee -> tens of thousands of companies.
    A few pages are harvested per day and the place is remembered, so the directory keeps growing.
  * every job found anywhere whose application lives on one of those boards (LinkedIn/Indeed/Naukri included),
  * the starter list + companies you follow (data/companies.yaml).
Sweeping: each run reads the boards checked longest ago (companies with roles for you more often), several at a time,
through each board's free public job list (about a second each). Openings that fit your roles and level go to Jobs.
Boards that no longer exist are dropped.
"""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

from .. import db, tasks
from ..ats_detect import detect

UA = {"User-Agent": "AutoApply/1.0 (personal job search; contact: owner of this laptop)"}
CC_PATTERNS = {               # what to ask Common Crawl for, per careers system
    "greenhouse": ["boards.greenhouse.io/*", "job-boards.greenhouse.io/*"],
    "lever": ["jobs.lever.co/*"],
    "ashby": ["jobs.ashbyhq.com/*"],
    "workable": ["apply.workable.com/*"],
    "smartrecruiters": ["jobs.smartrecruiters.com/*"],
    "recruitee": ["*.recruitee.com"],
}
_lock = threading.Lock()


def init():
    with db.conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS boards (ats TEXT, slug TEXT, source TEXT, added_at TEXT, checked_at TEXT,
                     status TEXT, jobs_total INTEGER DEFAULT 0, matches INTEGER DEFAULT 0, company TEXT,
                     PRIMARY KEY (ats, slug))""")
        c.execute("CREATE INDEX IF NOT EXISTS boards_checked ON boards(checked_at)")


def add(ats: str, slug: str, source: str) -> bool:
    if not slug or len(slug) > 60 or ats not in CC_PATTERNS:
        return False
    init()
    with db.conn() as c:
        cur = c.execute("INSERT OR IGNORE INTO boards (ats, slug, source, added_at) VALUES (?,?,?,?)",
                        (ats, slug, source, db.ts()))
        return cur.rowcount == 1


def stats() -> dict:
    init()
    r = db.rows("""SELECT COUNT(*) n, SUM(checked_at IS NOT NULL) checked, SUM(matches > 0) hiring,
                   SUM(status='dead') dead FROM boards""")[0]
    by = {x["ats"]: x["n"] for x in db.rows("SELECT ats, COUNT(*) n FROM boards WHERE COALESCE(status,'')!='dead' GROUP BY ats")}
    return {"boards": (r["n"] or 0) - (r["dead"] or 0), "checked": r["checked"] or 0, "hiring_for_you": r["hiring"] or 0,
            "by_system": by, "harvest": db.get_settings().get("cc_progress") or {}}


# ------------------------------------------------------------------ growing the directory
def import_known() -> int:
    """companies.yaml (starter list, your follows, auto-follows) -> directory."""
    from ..settings import load_companies
    n = 0
    for ats, slugs in load_companies().items():
        for s in slugs or []:
            n += add(ats, s, "followed")
    return n


def _cc_index() -> str:
    r = requests.get("https://index.commoncrawl.org/collinfo.json", headers=UA, timeout=30)
    r.raise_for_status()
    return r.json()[0]["id"]                          # newest crawl first


def harvest(pages_per_system: int = 3) -> dict:
    """Add companies from Common Crawl, a few pages per careers system per run; remembers where it stopped."""
    init()
    prog = db.get_settings().get("cc_progress") or {}
    try:
        index = _cc_index()
    except Exception as e:
        return {"error": f"Common Crawl unreachable: {str(e)[:100]}"}
    out = {}
    for ats, patterns in CC_PATTERNS.items():
        for pat in patterns:
            key = f"{ats}|{pat}"
            p = prog.get(key) or {}
            if p.get("index") != index:
                p = {"index": index, "page": 0, "pages": None}
            base = f"https://index.commoncrawl.org/{index}-index"
            params = {"url": pat, "output": "json", "fl": "url", "filter": "status:200"}
            if pat.startswith("*."):
                params.update(url=pat[2:], matchType="domain")
            try:
                if p["pages"] is None:
                    r = requests.get(base, params={**params, "showNumPages": "true"}, headers=UA, timeout=60)
                    p["pages"] = int(r.json().get("pages", 0)) if r.ok else 0
                added = 0
                for _ in range(pages_per_system):
                    if p["page"] >= (p["pages"] or 0):
                        break
                    tasks.progress(f"Company directory · {ats} · page {p['page'] + 1}/{p['pages']} from Common Crawl")
                    r = requests.get(base, params={**params, "page": p["page"]}, headers=UA, timeout=120)
                    p["page"] += 1
                    if not r.ok:
                        continue
                    seen = set()
                    for line in r.text.splitlines():
                        try:
                            url = json.loads(line)["url"]
                        except Exception:
                            continue
                        a, slug = detect(url)
                        if a == ats and slug and slug not in seen:
                            seen.add(slug)
                            added += add(ats, slug, "commoncrawl")
                    time.sleep(2)                       # be polite to a free public service
                out[key] = {"added": added, "page": p["page"], "pages": p["pages"]}
            except Exception as e:
                out[key] = {"error": str(e)[:100]}
            prog[key] = p
    db.put_setting("cc_progress", prog)
    total = sum(v.get("added", 0) for v in out.values())
    print(f"  company directory: +{total} companies from Common Crawl ({stats()['boards']} in total)")
    return {"added": total, "detail": out}


# ------------------------------------------------------------------ sweeping boards for roles that fit you
def _fetchers():
    from .ats import FETCHERS
    from .feeds import COMPANY_FEEDS
    return {**FETCHERS, **COMPANY_FEEDS}


def _one(ats: str, slug: str) -> dict:
    from ..filters import title_ok
    from .ats import _fresh
    fetch = _fetchers().get(ats)
    res = {"ats": ats, "slug": slug, "status": "ok", "total": 0, "matches": 0, "new": 0, "company": None}
    try:
        for job in fetch(slug):
            res["total"] += 1
            name = job.pop("company_name", None) or job.get("company")
            if name:
                job["company"] = name; res["company"] = res["company"] or name
            if not title_ok(job.get("title")) or not _fresh(job.get("posted_at")):
                continue
            res["matches"] += 1
            if isinstance(job.get("posted_at"), (int, float)):
                job["posted_at"] = datetime.fromtimestamp(job["posted_at"] / 1000, tz=timezone.utc).isoformat()
            job.setdefault("source", ats); job.setdefault("ats", ats)
            job.setdefault("company", slug.replace("-", " ").title())
            with _lock:
                if db.add_job(job):
                    res["new"] += 1
    except requests.HTTPError as e:
        res["status"] = "dead" if e.response is not None and e.response.status_code in (404, 410) else "error"
    except Exception:
        res["status"] = "error"
    return res


def sweep(limit: int = 600, workers: int = 6) -> dict:
    """Read the boards checked longest ago (companies with roles for you: daily; others: about weekly)."""
    init()
    import_known()
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    week_ago = (datetime.now(timezone.utc) - timedelta(days=6)).isoformat()
    due = db.rows("""SELECT ats, slug FROM boards WHERE COALESCE(status,'') != 'dead' AND (checked_at IS NULL
                     OR (matches > 0 AND checked_at < ?) OR checked_at < ?)
                     ORDER BY (checked_at IS NULL) DESC, matches DESC, checked_at LIMIT ?""", (day_ago, week_ago, limit))
    due = [d for d in due if d["ats"] in _fetchers()]
    out = {"checked": 0, "new_jobs": 0, "hiring": 0, "dropped": 0}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, r in enumerate(pool.map(lambda d: _one(d["ats"], d["slug"]), due), 1):
            if i % 20 == 0:
                tasks.progress(f"Company careers pages · {i}/{len(due)} boards checked · {out['new_jobs']} new jobs for you")
            with db.conn() as c:
                c.execute("""UPDATE boards SET checked_at=?, status=?, jobs_total=?, matches=?, company=COALESCE(?, company)
                             WHERE ats=? AND slug=?""", (db.ts(), r["status"], r["total"], r["matches"], r["company"],
                                                         r["ats"], r["slug"]))
            out["checked"] += 1; out["new_jobs"] += r["new"]
            out["hiring"] += r["matches"] > 0; out["dropped"] += r["status"] == "dead"
    print(f"  company careers pages: {out['checked']} boards checked, {out['hiring']} hiring for your roles, "
          f"{out['new_jobs']} new jobs, {out['dropped']} boards gone")
    return out
