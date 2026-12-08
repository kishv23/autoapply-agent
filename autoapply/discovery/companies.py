"""Companies hiring on their own careers pages, found and followed automatically.

Every company the agent comes across is followed: a careers-page search hit, or a job found on LinkedIn / Indeed /
Naukri / any board whose application actually lives on the company's Greenhouse / Lever / Ashby / Workable /
SmartRecruiters / Recruitee board (their public job lists are then read for free, no login), or an Indian careers
system (Keka / Darwinbox / Zoho Recruit / Freshteam: its careers page is read in an invisible browser).
A starter list of well-known companies that hire interns and freshers through public boards gives wide coverage from
day one; boards that don't exist (any more) are dropped automatically.
"""
import re
import time
from urllib.parse import urlparse

from .. import db
from ..ats_detect import detect
from ..settings import load_companies, save_companies

FEED_ATS = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee")
PAGE_ATS = {"keka": r"https?://([a-z0-9-]+)\.keka\.com", "darwinbox": r"https?://([a-z0-9-]+)\.darwinbox\.(?:in|com)",
            "zohorecruit": r"https?://([a-z0-9-]+)\.zohorecruit\.(?:com|in)", "freshteam": r"https?://([a-z0-9-]+)\.freshteam\.com"}
CAREERS_ROOT = {"keka": "https://{}.keka.com/careers/", "darwinbox": "https://{}.darwinbox.in/ms/candidate/careers",
                "zohorecruit": "https://{}.zohorecruit.com/jobs/Careers", "freshteam": "https://{}.freshteam.com/jobs"}
BOARD_URL = {"greenhouse": "https://job-boards.greenhouse.io/{}", "lever": "https://jobs.lever.co/{}",
             "ashby": "https://jobs.ashbyhq.com/{}", "workable": "https://apply.workable.com/{}",
             "smartrecruiters": "https://jobs.smartrecruiters.com/{}", "recruitee": "https://{}.recruitee.com"}

# Well-known companies that post internships / new-grad / GTM / product roles on public boards (India + remote-friendly).
# Not all of them will have a role for you on a given day; any board that doesn't exist is removed after one check.
SEED = {
    "greenhouse": ["postman", "browserstack", "hackerrank", "druva", "mongodb", "elastic", "datadog", "okta", "airtable",
                   "intercom", "anthropic", "scaleai", "vercel", "retool", "webflow", "grammarly", "duolingo", "gitlab",
                   "databricks", "cloudflare", "twilio", "instacart", "asana", "gusto", "brex", "plaid", "figma",
                   "discord", "robinhood", "coinbase", "dropbox", "pinterest", "reddit", "stripe", "airbnb", "samsara",
                   "rubrik", "zscaler", "nutanix", "confluent", "hashicorp", "sumologic", "amplitude", "mixpanel",
                   "zapier", "calendly", "doordash", "lyft", "tripadvisor", "smartsheet", "fivetran", "dbtlabs"],
    "lever": ["razorpay", "cred", "meesho", "upstox", "khatabook", "jupiter", "slice", "palantir", "spotify", "mistral",
              "zeta", "kreditbee", "groww", "dunzo", "sharechat", "unacademy", "vedantu", "leadsquared", "whatfix",
              "highradius", "rippling", "outreach", "clari", "gong", "attentive"],
    "ashby": ["openai", "ramp", "linear", "notion", "deel", "vanta", "supabase", "replit", "anysphere", "perplexity",
              "elevenlabs", "mercury", "posthog", "claylabs", "attio", "runway", "sierra", "decagon", "modal", "temporal",
              "lovable", "cohere", "hightouch", "census", "langchain", "pinecone", "weaviate", "hex", "retool",
              "multiplier", "atlan", "rocketlane", "zenskar", "spotdraft"],
}


def follow_seed() -> int:
    """Once: add the starter list to the companies you follow."""
    if db.get_settings().get("seeded_companies_v1"):
        return 0
    c = load_companies()
    added = 0
    for ats, slugs in SEED.items():
        have = {s.lower() for s in c.get(ats, [])}
        for s in slugs:
            if s.lower() not in have:
                c.setdefault(ats, []).append(s); have.add(s.lower()); added += 1
    save_companies(c)
    db.put_setting("seeded_companies_v1", True)
    return added


def follow_from_jobs() -> int:
    """Every job whose application lives on a careers system -> follow that company (all its openings, for free)."""
    c, added = load_companies(), 0
    pages = set(c.get("pages") or [])
    for r in db.rows("SELECT DISTINCT COALESCE(apply_url, url) link FROM jobs WHERE COALESCE(apply_url, url) IS NOT NULL"):
        link = r["link"] or ""
        ats, slug = detect(link)
        if ats in FEED_ATS and slug and slug.lower() not in {s.lower() for s in c.get(ats, [])} and len(slug) < 60:
            c.setdefault(ats, []).append(slug); added += 1
            continue
        for kind, rx in PAGE_ATS.items():
            m = re.match(rx, link)
            if m:
                root = CAREERS_ROOT[kind].format(m.group(1))
                if root not in pages:
                    c.setdefault("pages", []).append(root); pages.add(root); added += 1
    if added:
        save_companies(c)
    return added


def drop_dead(bad: list[str]):
    """Boards that answered 'not found': stop checking them."""
    if not bad:
        return
    c = load_companies()
    for item in bad:
        ats, _, slug = item.partition(":")
        if ats in c and slug in c[ats]:
            c[ats].remove(slug)
    save_companies(c)


def run() -> dict:
    """Hands-off: follow new companies, read every followed board / careers page, keep only roles that fit you."""
    from . import career_pages, directory
    stats = {"seeded": follow_seed(), "followed_from_jobs": follow_from_jobs()}
    last = db.get_settings().get("cc_last_harvest") or 0
    if time.time() - last > 20 * 3600:              # grow the directory from Common Crawl about once a day
        stats["harvest"] = directory.harvest()
        db.put_setting("cc_last_harvest", time.time())
    s = directory.sweep()
    stats["boards"] = {"new": s["new_jobs"], **s}
    try:
        stats["pages"] = career_pages.run()
    except Exception as e:
        stats["pages"] = {"error": str(e)[:120]}
    return stats


def _key(company: str) -> str:
    return db.norm(company)


def _site_matches(company: str, url: str) -> bool:
    host = urlparse(url or "").netloc.lower().replace("-", "")
    keys = {k for k in db.company_keys(company) if len(k) >= 4}
    words = [w for w in db.norm(company).split() if len(w) >= 4]
    return any(k in host for k in keys) or any(w in host for w in words)


def directory() -> dict:
    """Every company you follow / that's hiring on its own careers page, with what's open for you."""
    from ..sources import SOURCES
    career_kinds = [k for k, v in SOURCES.items() if v["kind"] == "ats"]
    qs = ",".join("?" * len(career_kinds))
    rows = db.rows(f"""SELECT j.company, j.ats, COALESCE(j.apply_url, j.url) link, j.found_at, a.status, j.verdict
                       FROM jobs j LEFT JOIN applications a ON a.job_id=j.id
                       WHERE (j.ats IN ({qs}) OR j.source IN ({qs}) OR j.source='career_page') AND j.dup_of IS NULL""",
                   tuple(career_kinds) * 2)
    junk = re.compile(r"^(www|glassdoor|shine|unstop|naukri|indeed|linkedin|google|remote|india|bangalore|bengaluru|mumbai|"
                      r"delhi|pune|hyderabad|chennai|gurgaon|noida|careers?|jobs?|recruiting|recruitment|application|apply|hiring|"
                      r"talent|team|company|unknown)$", re.I)
    groups: list[tuple[set, dict]] = []
    def bucket(company, link):
        keys = db.company_keys(company, link)
        for ks, d in groups:
            if db.same_company(keys, ks):
                ks |= keys
                return d
        d = {"company": re.sub(r"\s+\d+$", "", company.strip()), "ats": None, "board": None, "careers": None, "open": 0, "applied": 0, "in_line": 0,
             "last_found": None}
        groups.append((keys, d))
        return d
    sites = {r["ckey"]: r["careers_url"] for r in db.rows("SELECT ckey, careers_url FROM company_sites WHERE careers_url IS NOT NULL")}
    for r in rows:
        if not _key(r["company"]) or junk.match(r["company"].strip()):
            continue
        d = bucket(r["company"], r["link"] or "")
        d["ats"] = d["ats"] or r["ats"]
        if not d["careers"]:
            d["careers"] = sites.get(_key(r["company"]))
        st = r["status"]
        if st in ("applied", "acknowledged", "assessment", "interview", "offer", "rejected"):
            d["applied"] += 1
        elif st in ("approved", "needs_you", "awaiting_approval") or (st is None and r["verdict"] in ("queued", "new")):
            d["open"] += 1
            if st == "approved":
                d["in_line"] += 1
        if (r["found_at"] or "") > (d["last_found"] or ""):
            d["last_found"] = r["found_at"]
        if not d["board"]:
            ats, slug = detect(r["link"] or "")
            if ats in BOARD_URL and slug:
                d["board"] = BOARD_URL[ats].format(slug)
            elif r["link"] and any(re.match(rx, r["link"]) for rx in PAGE_ATS.values()):
                host = urlparse(r["link"]).netloc
                d["board"] = f"https://{host}/"
    followed = load_companies()
    for ats_kind in FEED_ATS:
        for slug in followed.get(ats_kind, []):
            name = re.sub(r"[-_ ]?\d+$", "", slug.replace("%20", " ")).replace("-", " ").title()
            d = bucket(name, BOARD_URL[ats_kind].format(slug))
            d["ats"] = d["ats"] or ats_kind
            d["board"] = d["board"] or BOARD_URL[ats_kind].format(slug)
    for page in followed.get("pages") or []:
        host = urlparse(page).netloc
        d = bucket(host.split(".")[0].replace("-", " ").title(), page)
        d["ats"] = d["ats"] or "careers page"; d["board"] = d["board"] or page
    lst = sorted((d for _, d in groups), key=lambda d: (-d["open"], -d["applied"], d["company"].lower()))
    for d in lst:                                   # only show a careers link that is really the company's own site
        if d["careers"] and not _site_matches(d["company"], d["careers"]):
            d["careers"] = None
    from . import directory
    ds = directory.stats()
    return {"companies": lst, "directory": ds,
            "followed": max(ds["boards"], sum(len(followed.get(a, [])) for a in FEED_ATS)) + len(followed.get("pages") or []),
            "hiring_for_you": sum(1 for d in lst if d["open"]), "open_roles": sum(d["open"] for d in lst),
            "applied": sum(d["applied"] for d in lst)}
