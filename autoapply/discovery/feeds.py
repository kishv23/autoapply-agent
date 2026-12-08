"""Free public job feeds: remote-job boards (Remotive, Remote OK, We Work Remotely, Jobicy, Himalayas, Arbeitnow)
and the public job lists of careers-page systems (Workable, SmartRecruiters, Recruitee) for companies we follow.

Only jobs matching your roles are kept. Remote jobs restricted to other countries ("US only") are dropped, because
outside India you only take remote roles open to someone in India.
"""
import html
import re
import time
import xml.etree.ElementTree as ET

import requests

from .. import db, tasks
from ..filters import title_ok

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AutoApply/1.0 (personal job search)"}
OPEN_TO_INDIA = re.compile(r"\b(india|anywhere|worldwide|world ?wide|global|apac|asia|emea|remote)\b", re.I)
ONLY_ELSEWHERE = re.compile(r"\b(us|usa|u\.s\.|united states|canada|uk|united kingdom|europe|eu|germany|latam|"
                            r"brazil|mexico|australia|philippines|south africa)\b", re.I)


def _text(h: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def open_to_india(restriction: str) -> bool:
    r = (restriction or "").strip()
    if not r:
        return True
    if re.search(r"\bindia\b", r, re.I):
        return True
    return not ONLY_ELSEWHERE.search(r) or bool(re.search(r"anywhere|worldwide|global", r, re.I))


def _get(url, **kw):
    r = requests.get(url, headers=UA, timeout=30, **kw)
    r.raise_for_status()
    return r


# ----------------------------------------------------------------- remote boards
def remotive(role):
    for j in _get("https://remotive.com/api/remote-jobs", params={"search": role, "limit": 100}).json().get("jobs", []):
        yield {"title": j.get("title"), "company": j.get("company_name"), "url": j.get("url"),
               "location": j.get("candidate_required_location") or "Remote", "description": _text(j.get("description")),
               "posted_at": j.get("publication_date"), "restriction": j.get("candidate_required_location")}


def remoteok(role):
    for j in _get("https://remoteok.com/api").json()[1:]:
        yield {"title": j.get("position"), "company": j.get("company"), "url": j.get("apply_url") or j.get("url"),
               "location": j.get("location") or "Remote", "description": _text(j.get("description")),
               "posted_at": j.get("date"), "restriction": j.get("location")}


WWR_FEEDS = ["remote-product-jobs", "remote-sales-and-marketing-jobs", "remote-back-end-programming-jobs",
             "remote-full-stack-programming-jobs", "remote-management-and-finance-jobs", "remote-customer-support-jobs"]


def weworkremotely(role):
    for feed in WWR_FEEDS:
        root = ET.fromstring(_get(f"https://weworkremotely.com/categories/{feed}.rss").content)
        for it in root.iter("item"):
            t = it.findtext("title") or ""
            company, _, title = t.partition(":")
            yield {"title": title.strip() or t, "company": company.strip(), "url": it.findtext("link"),
                   "location": it.findtext("region") or "Remote", "description": _text(it.findtext("description")),
                   "posted_at": it.findtext("pubDate"), "restriction": it.findtext("region")}
        time.sleep(1)


def jobicy(role):
    tag = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
    for j in _get("https://jobicy.com/api/v2/remote-jobs", params={"count": 50, "tag": tag}).json().get("jobs", []):
        yield {"title": j.get("jobTitle"), "company": j.get("companyName"), "url": j.get("url"),
               "location": j.get("jobGeo") or "Remote", "description": _text(j.get("jobDescription") or j.get("jobExcerpt")),
               "posted_at": j.get("pubDate"), "restriction": j.get("jobGeo")}


def himalayas(role):
    cursor = None
    for _ in range(3):                                   # newest ~60 jobs per run (no search parameter)
        d = _get("https://himalayas.app/jobs/api", params={"limit": 20, **({"cursor": cursor} if cursor else {})}).json()
        for j in d.get("jobs", []):
            loc = ", ".join(j.get("locationRestrictions") or []) or "Remote, worldwide"
            yield {"title": j.get("title"), "company": j.get("companyName"), "url": j.get("applicationLink") or j.get("guid"),
                   "location": loc, "description": _text(j.get("description") or j.get("excerpt")),
                   "posted_at": None, "restriction": ", ".join(j.get("locationRestrictions") or [])}
        cursor = d.get("nextCursor")
        if not cursor:
            break


def arbeitnow(role):
    for j in _get("https://www.arbeitnow.com/api/job-board-api").json().get("data", []):
        if not j.get("remote"):
            continue                                     # Europe on-site isn't for you; remote ones are
        yield {"title": j.get("title"), "company": j.get("company_name"), "url": j.get("url"),
               "location": f"Remote ({j.get('location') or 'Europe'})", "description": _text(j.get("description")),
               "posted_at": None, "restriction": j.get("location")}


BOARDS = {"remotive": remotive, "remoteok": remoteok, "weworkremotely": weworkremotely, "jobicy": jobicy,
          "himalayas": himalayas, "arbeitnow": arbeitnow}
ONCE_PER_RUN = {"remoteok", "weworkremotely", "himalayas", "arbeitnow"}    # feeds without a search: read once, filter by role


# ----------------------------------------------------------------- careers-page systems (per company)
def workable(slug):
    d = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}").json()
    for j in d.get("jobs", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        yield {"title": j.get("title"), "company": d.get("name") or slug, "url": j.get("url") or j.get("application_url"),
               "location": ("Remote, " if j.get("telecommuting") else "") + loc, "is_remote": bool(j.get("telecommuting")),
               "description": _text(j.get("description"))}


def smartrecruiters(slug):
    d = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100}).json()
    for j in d.get("content", []):
        loc = j.get("location") or {}
        yield {"title": j.get("name"), "company": (j.get("company") or {}).get("name") or slug,
               "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
               "location": ("Remote, " if loc.get("remote") else "") + ", ".join(x for x in (loc.get("city"), loc.get("country")) if x),
               "is_remote": bool(loc.get("remote")), "description": ""}


def recruitee(slug):
    d = _get(f"https://{slug}.recruitee.com/api/offers/").json()
    for j in d.get("offers", []):
        yield {"title": j.get("title"), "company": j.get("company_name") or slug, "url": j.get("careers_url"),
               "location": ("Remote, " if j.get("remote") else "") + (j.get("location") or ""), "is_remote": bool(j.get("remote")),
               "description": _text(j.get("description"))}


COMPANY_FEEDS = {"workable": workable, "smartrecruiters": smartrecruiters, "recruitee": recruitee}


def _save(site, j, stats):
    from ..ats_detect import detect
    if not j.get("title") or not j.get("url") or not title_ok(j["title"]):
        return
    if site in BOARDS and not open_to_india(j.get("restriction")):
        stats["not_open_to_india"] += 1
        return
    ats, _ = detect(j["url"])
    if db.add_job({"source": site, "ats": ats, "company": (j.get("company") or "").strip()[:80], "title": j["title"].strip()[:200],
                   "location": (j.get("location") or "")[:200], "is_remote": j.get("is_remote", site in BOARDS),
                   "url": j["url"], "description": j.get("description") or "", "posted_at": j.get("posted_at")}):
        stats["new"] += 1
    stats["seen"] += 1


def run(roles: list[str] | None = None) -> dict:
    from ..discovery.search import watched_roles
    from ..settings import load_companies
    roles = roles or watched_roles()
    stats = {"seen": 0, "new": 0, "not_open_to_india": 0, "errors": {}}
    for site, fn in BOARDS.items():
        for role in (roles[:1] if site in ONCE_PER_RUN else roles):
            tasks.progress(f"Remote boards · {site} · '{role}' ({stats['new']} new so far)")
            try:
                for j in fn(role):
                    _save(site, j, stats)
            except Exception as e:
                stats["errors"][site] = str(e)[:120]
                print(f"  ! {site}: {str(e)[:120]}")
                break
    print(f"  remote boards: {stats['seen']} matching, {stats['new']} new, "
          f"{stats['not_open_to_india']} skipped (remote but not open to India)")
    return stats


def run_companies() -> dict:
    """Workable / SmartRecruiters / Recruitee boards of the companies you follow (public lists, no login)."""
    from ..settings import load_companies, save_companies
    stats = {"seen": 0, "new": 0, "not_open_to_india": 0, "errors": {}, "dropped": 0}
    companies, dead = load_companies(), []
    for ats, fn in COMPANY_FEEDS.items():
        for slug in companies.get(ats, [])[:300]:
            tasks.progress(f"Company careers pages · {ats} · {slug} ({stats['new']} new so far)")
            try:
                for j in fn(slug):
                    _save(ats, j, stats)
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 404:
                    dead.append((ats, slug))
            except Exception as e:
                print(f"  ! {ats}:{slug}: {str(e)[:100]}")
            time.sleep(0.5)
    if dead:
        for ats, slug in dead:
            companies[ats].remove(slug)
        save_companies(companies); stats["dropped"] = len(dead)
    return stats
