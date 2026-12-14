"""Job boards via JobSpy: LinkedIn, Naukri, Indeed.

Google Jobs through JobSpy no longer returns data (Google is searched through Serper instead). When a board limits
our searches (HTTP 429, e.g. LinkedIn), it is left alone for a few hours instead of being hit again every run, and
JobSpy's raw error lines are replaced by one plain sentence.
"""
import logging
import math
import time

from .. import db
from ..ats_detect import detect
from ..filters import title_ok
from ..settings import CONFIG, load_companies, save_companies


def _clean(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


BROKEN = {"google"}                 # JobSpy's Google Jobs scraper returns nothing any more
BACKOFF_HOURS = 6


class _Catch(logging.Handler):
    """Collect JobSpy's log lines instead of printing them; notice when a board blocks us."""
    def __init__(self):
        super().__init__(logging.WARNING)
        self.limited = set()
    def emit(self, rec):
        msg, name = rec.getMessage(), rec.name.lower()
        if "429" in msg or "blocked" in msg.lower() or "too many requests" in msg.lower():
            for site in ("linkedin", "indeed", "naukri", "glassdoor", "zip_recruiter"):
                if site in name or site in msg.lower():
                    self.limited.add(site)


def _resting() -> dict:
    t = time.time()
    return {k: v for k, v in (db.get_settings().get("board_backoff") or {}).items() if v > t}


def run(keywords: list[str] | None = None, only_sites: list[str] | None = None) -> dict:
    from jobspy import scrape_jobs

    S = CONFIG["search"]
    keywords = keywords or S["keywords"]
    want = set(only_sites) if only_sites else None   # one portal's agent asks for just its own board
    stats = {"seen": 0, "new": 0, "errors": 0, "resting": []}
    companies = load_companies()
    new_slugs = False
    catch = _Catch()
    js = logging.getLogger("jobspy")
    js.addHandler(catch); js.propagate = False
    for name in list(logging.root.manager.loggerDict):
        if name.lower().startswith("jobspy"):
            lg = logging.getLogger(name); lg.propagate = False
            if catch not in lg.handlers:
                lg.addHandler(catch)

    for loc in S["locations"]:
        for kw in keywords:
            resting = _resting()
            sites = [s for s in loc["sites"] if s not in BROKEN and s not in resting and (want is None or s in want)]
            if not sites:
                continue
            try:
                df = scrape_jobs(
                    site_name=sites,
                    search_term=kw,
                    google_search_term=f"{kw} jobs {loc['location']} since yesterday",
                    location=loc["location"],
                    is_remote=loc.get("is_remote", False),
                    results_wanted=S["results_per_search"],
                    hours_old=S["hours_old"],
                    country_indeed=loc.get("country_indeed", "India"),
                    linkedin_fetch_description=True,
                    description_format="markdown",
                    verbose=0,
                )
            except Exception as e:
                print(f"  ! {loc['name']} / {kw}: {e}")
                stats["errors"] += 1
                time.sleep(20)
                continue

            before_new = stats["new"]
            for r in df.to_dict("records"):
                stats["seen"] += 1
                title, company = _clean(r.get("title")), _clean(r.get("company"))
                if not title or not company or not title_ok(title):
                    continue
                url = _clean(r.get("job_url"))
                direct = _clean(r.get("job_url_direct"))
                # If the board links out to an ATS we can auto-apply on, apply there instead.
                ats, slug = detect(direct or "")
                if ats == "other" or not direct:
                    ats, _ = detect(url or "")
                    if ats in ("google", "other"):
                        ats = "other"          # indeed stays 'indeed' -> not auto-applied (Needs you)
                if slug and ats in companies and slug not in companies[ats]:
                    companies[ats].append(slug)
                    new_slugs = True
                job = {
                    "source": _clean(r.get("site")),
                    "ats": ats,
                    "company": company,
                    "title": title,
                    "location": _clean(r.get("location")) or loc["location"],
                    "is_remote": bool(_clean(r.get("is_remote"))) or loc.get("is_remote", False),
                    "url": url,
                    "apply_url": direct or url,
                    "description": _clean(r.get("description")) or "",
                    "posted_at": str(_clean(r.get("date_posted")) or ""),
                }
                if db.add_job(job):
                    stats["new"] += 1
            print(f"  {', '.join(sites)} · {loc['name']} · '{kw}': {len(df)} found, {stats['new'] - before_new} new")
            if catch.limited:
                back = db.get_settings().get("board_backoff") or {}
                for site in catch.limited:
                    back[site] = time.time() + BACKOFF_HOURS * 3600
                    print(f"  {site.title()} is limiting automated searches from this connection: leaving it alone for "
                          f"{BACKOFF_HOURS} h (your account and applying are not affected; other sites keep searching)")
                db.put_setting("board_backoff", back)
                stats["resting"] = sorted(set(stats["resting"]) | catch.limited)
                catch.limited.clear()
            time.sleep(8)  # be gentle: boards block fast scrapers

    if new_slugs:
        save_companies(companies)
    return stats
