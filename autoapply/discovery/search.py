"""Google search via Serper.dev: finds company job boards and LinkedIn hiring posts."""
import re

import requests

from .. import db
from ..ats_detect import detect
from ..llm import chat_json
from ..settings import CONFIG, env, load_companies, save_companies


def serper(q: str, num: int = 10, tbs: str | None = None) -> list[dict]:
    """Google results via Serper. Uses 10 results per query (the request shape verified to work on this key);
    if Serper rejects a request, retries once without the date filter and reports Serper's own reason."""
    from .. import keys
    from . import firecrawl
    pool = keys.candidates("SERPER_API_KEY")
    if not pool:
        if firecrawl.available(2):               # no Serper searches left: Firecrawl search stands in
            return firecrawl.search(q, limit=10)
        raise RuntimeError("no working SERPER_API_KEY: add one on the API keys page (free at serper.dev)")
    last = ""
    for kid, key in pool:                  # next Serper account when one has no credits left
        headers = {"X-API-KEY": key, "Content-Type": "application/json"}
        bodies = [{"q": q, "num": 10, **({"tbs": tbs} if tbs else {})}, {"q": q, "num": 10}]
        for body in bodies:
            r = requests.post("https://google.serper.dev/search", json=body, headers=headers, timeout=30)
            if r.status_code == 200:
                keys.record(kid)
                return r.json().get("organic", [])
            last = f"{r.status_code} {r.text[:160]}"
            low = r.text.lower()
            if r.status_code in (400, 402, 403) and ("credit" in low or "not enough" in low or "balance" in low):
                keys.mark(kid, "used_up", last); break
            if r.status_code == 401 or (r.status_code == 403 and "key" in low):
                keys.mark(kid, "invalid", last); break
            if r.status_code == 429:
                keys.mark(kid, "quota", last); break
    if not keys.candidates("SERPER_API_KEY") and firecrawl.available(2):
        return firecrawl.search(q, limit=10)
    raise RuntimeError(f"Serper said: {last}")


SITES = {"greenhouse": "boards.greenhouse.io OR site:job-boards.greenhouse.io",
         "lever": "jobs.lever.co", "ashby": "jobs.ashbyhq.com"}


def find_companies(keywords: list[str] | None = None) -> dict:
    """Search Google for ATS job pages matching our keywords and save the company slugs."""
    keywords = keywords or CONFIG["search"]["keywords"]
    companies = load_companies()
    added = 0
    for ats, site in SITES.items():
        for kw in keywords:
            try:
                results = serper(f'site:{site} "{kw}"', num=30, tbs="qdr:m")
            except Exception as e:
                print(f"  ! search {ats}/{kw}: {e}")
                continue
            for r in results:
                found_ats, slug = detect(r.get("link", ""))
                if found_ats == ats and slug and slug not in companies[ats]:
                    companies[ats].append(slug)
                    added += 1
    save_companies(companies)
    return {"added": added, "total": sum(len(v) for v in companies.values())}


EXTRACT_SYS = """You read Google results for LinkedIn posts. For each result decide if it is a person announcing
their company is hiring for a role relevant to: {roles}. Return {{"leads":[{{"i":<index>,"relevant":true/false,
"author":"","author_title":"","company":"","role":""}}]}}. Use only what the text says; empty string if unknown."""


def hiring_posts() -> dict:
    hp = CONFIG["hiring_posts"]
    roles = CONFIG["search"]["keywords"]
    stats = {"seen": 0, "new": 0}
    groups = [roles[i:i + 4] for i in range(0, len(roles), 4)]
    for g in groups:
        terms = " OR ".join(f'"{r}"' for r in g)
        q = f'site:linkedin.com/posts ("hiring" OR "we are hiring" OR "we\'re hiring" OR "looking for") ({terms})'
        try:
            results = serper(q, num=hp["results_per_query"], tbs=hp["lookback"])
        except Exception as e:
            print(f"  ! hiring posts: {e}")
            continue
        if not results:
            continue
        stats["seen"] += len(results)
        listing = "\n".join(f"[{i}] {r.get('title','')} | {r.get('snippet','')}" for i, r in enumerate(results))
        try:
            out = chat_json(EXTRACT_SYS.format(roles=", ".join(roles)), listing)
        except Exception as e:
            print(f"  ! extract: {e}")
            continue
        for lead in out.get("leads", []):
            i = lead.get("i")
            if not lead.get("relevant") or not isinstance(i, int) or i >= len(results):
                continue
            r = results[i]
            author = lead.get("author") or re.split(r"\s+(?:on|posted on)\s+LinkedIn", r.get("title", ""))[0]
            with db.conn() as c:
                cur = c.execute(
                    """INSERT OR IGNORE INTO leads (post_url, author, author_title, company, role, snippet, found_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (r.get("link"), author, lead.get("author_title"), lead.get("company"), lead.get("role"),
                     r.get("snippet"), db.ts()))
                stats["new"] += cur.rowcount
    return stats


# ---------------------------------------------------------------- role search across career pages, worldwide
# Platforms that host companies' own career pages. One Google query per platform per role.
CAREER_HOSTS = [
    "boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com", "apply.workable.com",
    "jobs.smartrecruiters.com", "myworkdayjobs.com", "recruitee.com", "teamtailor.com", "bamboohr.com/careers",
    "breezy.hr", "applytojob.com", "jobs.jobvite.com", "keka.com/careers", "zohorecruit.com", "darwinbox.in",
    "freshteam.com/jobs", "careers.hireology.com", "pinpointhq.com", "rippling-ats.com",
]
TITLE_SPLIT = re.compile(r"\s+[|\-–—@]\s+|\s+at\s+", re.I)


SITE_WORDS = re.compile(r"^(www|glassdoor|shine|unstop|naukri|indeed|linkedin|foundit|instahyre|iimjobs|hirist|apna|timesjobs|"
                        r"monster|simplyhired|dice|builtin|wellfound|cutshort|internshala|google|jobs?|careers?|hasjob|"
                        r"welcometothejungle|otta|workatastartup|remotive|remoteok|jobicy|himalayas)$", re.I)
CITIES = re.compile(r"^(remote|india|bengaluru|bangalore|mumbai|delhi|new delhi|ncr|gurgaon|gurugram|noida|pune|hyderabad|"
                    r"chennai|kolkata|ahmedabad|jaipur|kochi|chandigarh|indore|anywhere|worldwide|hybrid)\b", re.I)


def parse_portal_title(title: str, link: str = "") -> tuple[str, str, str]:
    """Job-site result titles -> (company, role, location). Examples:
    'Zycus hiring AI GTM Engineer Job in Mumbai' -> Zycus / AI GTM Engineer / Mumbai
    'AI Engineer Intern Job in AGRATI Tech Labs ...' -> AGRATI Tech Labs / AI Engineer Intern
    'Data Modeling and AI Engineer Intern in Airbus Group ...' -> Airbus Group / Data Modeling and AI Engineer Intern"""
    t = re.sub(r"\s*(\.\.\.|…)\s*$", "", (title or "").strip())
    t = re.sub(r"\s*[|\-–—]\s*(glassdoor|shine\.?com|unstop|naukri\.?com|indeed|foundit|instahyre|iimjobs|hirist)\b.*$", "", t, flags=re.I)
    m = re.match(r"^(?P<co>.+?)\s+(is\s+)?hiring\s+(for\s+)?(?P<t>.+?)(\s+(job|jobs|internship|role|position))?(\s+in\s+(?P<loc>.+))?$", t, re.I)
    if m:
        return m["co"].strip(), m["t"].strip(), (m["loc"] or "").strip()
    m = re.match(r"^(?P<t>.+?)\s+(job|jobs|internship|vacancy)\s+(in|at)\s+(?P<co>.+)$", t, re.I)
    if m and not CITIES.match(m["co"]):
        return m["co"].strip(), m["t"].strip(), ""
    m = re.match(r"^(?P<t>.+?)\s+(at|@)\s+(?P<co>[^|]+)$", t, re.I)
    if m:
        return m["co"].strip(), m["t"].strip(), ""
    m = re.match(r"^(?P<t>.+?\b(?i:intern|internship|engineer|manager|associate|analyst|executive|office|fellow))\s+in\s+(?P<co>[A-Z].+)$", t)
    if m and not CITIES.match(m["co"]):
        return m["co"].strip(), m["t"].strip(), ""
    # job-site addresses that carry the company: shine.com/jobs/<role>/<company>/<id>, glassdoor .../<role>-<company>-JV_...
    mm = re.search(r"shine\.com/jobs/[^/]+/([^/]+)/\d+", link or "") or re.search(r"internshala\.com/(?:internship|job)/detail/.+?-at-([a-z0-9-]+?)\d*$", link or "")
    if mm:
        return mm.group(1).replace("-", " ").title(), t, ""
    mm = re.search(r"glassdoor\.[a-z.]+/job-listing/([a-z0-9-]+)-JV_", link or "", re.I)
    if mm:                                   # .../gtm-engineer-ai-automation-growth-kalaiworks-JV_... -> Kalaiworks
        words = mm.group(1).split("-")
        title_words = set(re.findall(r"[a-z0-9]+", t.lower()))
        rest = [w for w in words if w not in title_words]
        if rest:
            return rest[-1].title(), t, ""
    return "", t, ""


def _company_from_result(link: str, title: str) -> str:
    from urllib.parse import urlparse
    from .ats_slug import slug_company
    from ..sources import site_of, SOURCES
    guess = slug_company(link)
    if guess and not SITE_WORDS.match(guess.replace(" ", "")):
        return guess
    site = site_of(link)
    if site and SOURCES[site]["kind"] == "portal":          # a job site: the employer is in the title, never the site
        co, _, _ = parse_portal_title(title, link)
        return co if co and not SITE_WORDS.match(co.replace(" ", "")) and not CITIES.match(co) else ""
    parts = [p.strip() for p in TITLE_SPLIT.split(title or "") if p.strip()]
    if len(parts) >= 2 and not SITE_WORDS.match(parts[-1].replace(" ", "")):
        return parts[-1][:60]
    sub = urlparse(link).netloc.split(".")[0]
    return "" if SITE_WORDS.match(sub) else sub.replace("-", " ").title()


def SOURCES_KIND(key):
    from ..sources import SOURCES
    return SOURCES.get(key, {}).get("kind")


def site_groups(size: int = 6) -> list[list[str]]:
    """Every site searched through Google, in groups (one query covers several sites: saves Serper credits)."""
    from ..sources import GOOGLE_HOSTS, SOURCES
    hosts = [h for k, hs in GOOGLE_HOSTS.items() if "google" in SOURCES.get(k, {}).get("search", []) for h in hs]
    return [hosts[i:i + size] for i in range(0, len(hosts), size)]


def role_search(role: str, hosts: list[str] | None = None, per_host: int = 20, tbs: str = "qdr:m") -> dict:
    """Find openings for one ROLE on company career pages worldwide; saves them as jobs (then scored)."""
    from .. import db
    from ..ats_detect import detect
    from . import ats as ats_feeds
    role = role.strip()
    stats = {"role": role, "queries": 0, "results": 0, "new": 0, "companies_added": 0}
    companies = load_companies()
    from ..filters import matches_role
    from ..sources import site_of, name as site_name
    groups = [[h] for h in hosts] if hosts else site_groups()
    for gi, group in enumerate(groups, 1):
        host = ", ".join(group)
        try:
            from .. import tasks as _tasks
            _tasks.progress(f"Job sites & career pages · '{role}' · group {gi}/{len(groups)}: "
                            f"{', '.join(sorted({site_name(site_of('https://' + h) or h) for h in group}))} ({stats['new']} new so far)")
            results = serper(f'"{role}" (' + " OR ".join(f"site:{h}" for h in group) + ")", num=per_host, tbs=tbs)
        except Exception as e:
            print(f"  ! role search {host}: {str(e)[:120]}"); continue
        stats["queries"] += 1; stats["results"] += len(results)
        for r in results:
            link, title = r.get("link", ""), r.get("title", "")
            if re.search(r"google\.[a-z.]+/(goto|url)\?", link):
                continue                     # a Google redirect that hides the real job page: unusable
            ats, slug = detect(link)
            if ats in ("workable", "smartrecruiters", "recruitee") and slug and slug not in companies.get(ats, []):
                companies.setdefault(ats, []).append(slug); stats["companies_added"] += 1   # followed via its public feed
            if ats in ("greenhouse", "lever", "ashby") and slug:
                if slug not in companies.get(ats, []):
                    companies.setdefault(ats, []).append(slug); stats["companies_added"] += 1
                    # pull that company's live openings for this role straight from its job feed (full description)
                    try:
                        for job in ats_feeds.FETCHERS[ats](slug):
                            name = job.pop("company_name", None)
                            if name:
                                job["company"] = name
                            if matches_role(job.get("title"), role) and db.add_job({**job, "source": "career_page"}):
                                stats["new"] += 1
                    except Exception as e:
                        print(f"  ! feed {ats}:{slug}: {str(e)[:100]}")
                    continue
            title = re.sub(r"^(job application for|apply for|careers?\s*[:|-])\s+", "", title.strip(), flags=re.I)
            title = re.sub(r"\s+at\s+([^|@\-–—]+)$", r" - \1", title)
            jt = TITLE_SPLIT.split(title)[0].strip() or title
            if not matches_role(jt, role):
                continue
            company = _company_from_result(link, title)
            if site_of(link) and SOURCES_KIND(site_of(link)) == "portal":
                pc, pt, ploc = parse_portal_title(title, link)
                jt, loc = (pt or jt), ploc
            else:
                loc = ""
            if not company:
                continue                     # can't tell who is hiring: skip rather than guess
            job = {"source": site_of(link) or "career_page", "ats": ats,
                   "company": company, "title": jt[:150], "location": loc,
                   "url": link, "apply_url": link, "description": r.get("snippet", "")}
            if db.add_job(job):
                stats["new"] += 1
    save_companies(companies)
    print(f"  role search '{role}': {stats['results']} results from {stats['queries']} searches over {sum(map(len, groups))} sites, "
          f"{stats['new']} new jobs")
    return stats


GENERIC_ROLES = ["internship", "fresher", "graduate trainee", "entry level", "new grad", "junior", "trainee", "intern"]


def watched_roles() -> list[str]:
    """What the search looks for. No role family picked in Admin > Filters = every role: broad fresher / intern searches."""
    from .. import db
    from ..filters import all_roles
    if all_roles():
        return GENERIC_ROLES
    return db.get_settings().get("watch_roles") or CONFIG.get("role_search", {}).get("default_roles", [])


def role_search_all() -> dict:
    return {r: role_search(r) for r in watched_roles()}


# ---------------------------------------------------------------- each company's OWN careers page
NOT_OFFICIAL = re.compile(r"lever\.co|greenhouse\.io|ashbyhq|workable|smartrecruiters|myworkdayjobs|linkedin|naukri|indeed|glassdoor|"
                          r"wellfound|internshala|unstop|cutshort|ambitionbox|instahyre|foundit|monster|shine\.com|apna\.co|"
                          r"wikipedia|crunchbase|zoominfo|facebook|twitter|x\.com|instagram|youtube|builtin|levels\.fyi|teamblind", re.I)


def careers_page(company: str) -> str | None:
    """Find (once) and remember the company's official careers page, e.g. 'Paytmpayments' -> paytmpayments.com/careers."""
    from .. import db
    key = db.norm(company)
    if not key:
        return None
    hit = db.rows("SELECT careers_url FROM company_sites WHERE ckey=?", (key,))
    if hit:
        return hit[0]["careers_url"]
    url = None
    try:
        for r in serper(f"{company} careers"):
            link = r.get("link", "")
            from .companies import _site_matches
            if not NOT_OFFICIAL.search(link) and re.search(r"career|jobs|join|work-with|openings|hiring", link, re.I) \
                    and _site_matches(company, link):
                url = link.split("#")[0]
                break
    except Exception as e:
        print(f"  ! careers page for {company}: {str(e)[:100]}")
        return None
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO company_sites (ckey, careers_url, checked_at) VALUES (?,?,?)", (key, url, db.ts()))
    return url


def fill_careers_pages(limit: int = 40) -> int:
    """Look up the official careers page for companies with matching jobs that don't have one yet (1 credit each, cached)."""
    from .. import db, tasks as _tasks
    rows = db.rows("""SELECT DISTINCT j.company FROM jobs j WHERE j.verdict='queued' AND j.company IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM company_sites s WHERE s.ckey = LOWER(TRIM(j.company)))""")
    done = 0
    for r in rows:
        if done >= limit:
            break
        if db.rows("SELECT 1 FROM company_sites WHERE ckey=?", (db.norm(r["company"]),)):
            continue
        _tasks.progress(f"Finding official careers pages · {r['company']}")
        careers_page(r["company"]); done += 1
    return done


def recover_hidden(limit: int = 80) -> dict:
    """Older searches kept jobs whose only link was a coded Google redirect (google.com/goto?url=...), which the agent
    can't open. Look each one up again by its title and company, and when the real posting is found (the company's
    careers page, its job board, or a job site), put the real link in and send it back through the normal checks."""
    from urllib.parse import urlparse
    from ..ats_detect import detect
    from ..sources import site_of
    from .companies import _site_matches
    rows = db.rows("""SELECT a.id app_id, j.id jid, j.title, j.company FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE a.status='skipped' AND a.note LIKE '%hidden Google link%' LIMIT ?""", (limit,))
    out = {"checked": 0, "recovered": 0, "not_found": 0}
    for r in rows:
        out["checked"] += 1
        title = re.split(r"\s+(job in|jobs in|at|\||-|–)\s+", r["title"] or "", maxsplit=1, flags=re.I)[0].strip()
        company = (r["company"] or "").strip()
        real_co = company if company and not SITE_WORDS.match(company.replace(" ", "")) else ""
        try:
            results = serper(f'"{title}" {real_co} job'.strip(), num=8)
        except Exception as e:
            print(f"  ! recover links: {str(e)[:100]}"); break
        hit = None
        for res in results:
            link = res.get("link", "")
            if not link.startswith("http") or re.search(r"google\.[a-z.]+/", link):
                continue
            ats, _ = detect(link)
            words = [w for w in re.findall(r"[a-z]{4,}", title.lower())][:4]
            same_title = sum(w in (res.get("title", "") + " " + link).lower() for w in words) >= max(1, len(words) - 1)
            if same_title and ((ats and ats != "other") or (real_co and _site_matches(real_co, link)) or site_of(link)):
                hit = (link, ats if ats and ats != "other" else (site_of(link) or "other")); break
        if not hit:
            out["not_found"] += 1
            db.set_status(r["app_id"], "skipped", "not going ahead: the search gave a hidden Google link and the real job page "
                                                  "could not be found again", force=True)
            continue
        link, ats = hit
        with db.conn() as c:
            c.execute("UPDATE jobs SET url=?, apply_url=?, ats=? WHERE id=?", (link, link, ats, r["jid"]))
            c.execute("UPDATE applications SET channel=? WHERE id=?", (ats, r["app_id"]))
        db.set_status(r["app_id"], "approved", "queued again: found the real job page (" + urlparse(link).netloc + ")", force=True)
        out["recovered"] += 1
    if out["recovered"]:
        db.clean_queue()                          # the usual checks (role, level, location, per-company limit) run again
    print(f"  hidden Google links: {out['recovered']} real job pages found again, {out['not_found']} not found")
    return out
