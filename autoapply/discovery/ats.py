"""Company career pages via public ATS job-board feeds (Greenhouse, Lever, Ashby). No login needed."""
import html
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from .. import db
from ..filters import title_ok
from ..settings import CONFIG, load_companies

UA = {"User-Agent": "Mozilla/5.0 (job search for personal use)"}
TAG = re.compile(r"<[^>]+>")


def _text(h: str) -> str:
    return re.sub(r"\s+", " ", TAG.sub(" ", html.unescape(h or ""))).strip()


def _fresh(iso_or_ms) -> bool:
    hours = CONFIG["search"]["hours_old"] * 3  # career pages: allow a wider window
    try:
        if isinstance(iso_or_ms, (int, float)):
            dt = datetime.fromtimestamp(iso_or_ms / 1000, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(iso_or_ms).replace("Z", "+00:00"))
        return dt > datetime.now(timezone.utc) - timedelta(hours=hours)
    except Exception:
        return True


def greenhouse(slug):
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", headers=UA, timeout=30)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        yield {"source": "greenhouse", "ats": "greenhouse", "company": slug.replace("-", " ").title(),
               "title": j.get("title"), "location": (j.get("location") or {}).get("name", ""),
               "url": j.get("absolute_url"), "apply_url": j.get("absolute_url"),
               "description": _text(j.get("content")), "posted_at": j.get("updated_at"),
               "company_name": (j.get("company_name") or "")}


def lever(slug):
    r = requests.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", headers=UA, timeout=30)
    r.raise_for_status()
    for j in r.json():
        cats = j.get("categories") or {}
        yield {"source": "lever", "ats": "lever", "company": slug.replace("-", " ").title(),
               "title": j.get("text"), "location": cats.get("location", ""),
               "is_remote": (j.get("workplaceType") == "remote"),
               "url": j.get("hostedUrl"), "apply_url": j.get("applyUrl") or (j.get("hostedUrl", "") + "/apply"),
               "description": j.get("descriptionPlain") or _text(j.get("description")),
               "posted_at": j.get("createdAt")}


def ashby(slug):
    r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", headers=UA, timeout=30)
    r.raise_for_status()
    for j in r.json().get("jobs", []):
        yield {"source": "ashby", "ats": "ashby", "company": slug.replace("-", " ").title(),
               "title": j.get("title"), "location": j.get("location", ""),
               "is_remote": bool(j.get("isRemote")),
               "url": j.get("jobUrl"), "apply_url": j.get("applyUrl") or (j.get("jobUrl", "") + "/application"),
               "description": j.get("descriptionPlain") or _text(j.get("descriptionHtml")),
               "posted_at": j.get("publishedAt")}


FETCHERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby}


def run() -> dict:
    stats = {"companies": 0, "seen": 0, "new": 0, "bad_slugs": []}
    for ats, slugs in load_companies().items():
        fetch = FETCHERS.get(ats)
        if not fetch:
            continue
        for slug in slugs:
            stats["companies"] += 1
            try:
                for job in fetch(slug):
                    stats["seen"] += 1
                    name = job.pop("company_name", None)
                    if name:
                        job["company"] = name
                    if not title_ok(job.get("title")) or not _fresh(job.get("posted_at")):
                        continue
                    if isinstance(job.get("posted_at"), (int, float)):
                        job["posted_at"] = datetime.fromtimestamp(job["posted_at"] / 1000, tz=timezone.utc).isoformat()
                    if db.add_job(job):
                        stats["new"] += 1
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    stats["bad_slugs"].append(f"{ats}:{slug}")
                else:
                    print(f"  ! {ats}:{slug}: {e}")
            except Exception as e:
                print(f"  ! {ats}:{slug}: {e}")
            time.sleep(1)
    print(f"  career feeds: {stats['companies']} companies, {stats['seen']} openings, {stats['new']} new matching your roles")
    return stats
