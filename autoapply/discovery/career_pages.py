"""Company career pages: any careers URL you add (Accounts -> Career pages, or companies.yaml `pages:`).

Opens each page in the agent browser, collects links whose text looks like one of your target roles, and saves them
as jobs. Links that point to Greenhouse / Lever / Ashby / Workable are also added to the ATS feeds for next time.
Applying then happens on the employer's own site, by the same agent.
"""
import random
import re
import time
from urllib.parse import urljoin, urlparse

from .. import db
from ..ats_detect import detect
from ..filters import title_ok
from ..settings import CONFIG, load_companies, save_companies

LINKS_JS = r"""
() => [...document.querySelectorAll('a[href]')].map(a => {
  let card = a; for (let i = 0; i < 4 && card.parentElement; i++) { card = card.parentElement; if ((card.innerText||'').length > 160) break; }
  return {href: a.href, text: (a.innerText || a.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 160),
          card: (card.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 300)};
}).filter(x => x.href.startsWith('http'))
"""


def company_from(url: str, page_title: str = "") -> str:
    t = re.split(r"\s+[|\-–—·:]\s+", page_title or "")
    for part in t:
        if part and not re.search(r"career|job|opening|hiring|work with|join", part, re.I) and len(part) < 40:
            return part.strip()
    host = urlparse(url).netloc.split(":")[0]
    host = re.sub(r"^(www|careers|jobs|apply)\.", "", host)
    return host.split(".")[0].replace("-", " ").title()


def scan(page, url: str) -> list[dict]:
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(random.randint(2500, 4000))
    for _ in range(3):
        page.mouse.wheel(0, 2500); page.wait_for_timeout(900)
    company = company_from(url, page.title())
    seen, jobs = set(), []
    for l in page.evaluate(LINKS_JS):
        href = l["href"].split("#")[0]
        if href in seen or not l["text"] or not title_ok(l["text"]):
            continue
        seen.add(href)
        ats, _ = detect(href)
        jobs.append(_listing_job(company, ats, l["text"], href, l["card"]))
    return [j for j in jobs if title_ok(j["title"])]


AGO = re.compile(r"\s+(?:posted\s+)?(\d+\s*\+?\s*(?:minute|min|hour|hr|day|week|month)s?\s+ago|today|yesterday|just now)\b\s*(.*)$", re.I)
TAIL = re.compile(r"\s*\b(\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\+?)\s*(?:years?|yrs?)?\b.*$|"
                  r"\s*\b(full[ -]?time|part[ -]?time|internship|contract|temporary)\b.*$", re.I)


def split_listing(text: str) -> dict:
    """'Product Intern 5 days ago Office - Sector 58 - Gurgaon 0.6 Years Full Time' ->
    title 'Product Intern', location 'Office - Sector 58 - Gurgaon', experience '0.6 Years', posted 5 days ago."""
    out = {"title": (text or "").strip(), "location": "", "experience": "", "days_ago": None}
    m = AGO.search(out["title"])
    if not m:
        return out
    out["title"] = out["title"][:m.start()].strip(" -·|")
    ago, rest = m.group(1).lower(), m.group(2).strip()
    n = re.match(r"(\d+)", ago)
    unit = 0 if re.search(r"min|hour|hr|today|just", ago) else 1 if "yesterday" in ago or "day" in ago else \
        7 if "week" in ago else 30
    out["days_ago"] = (int(n.group(1)) if n else 1) * unit if unit else 0
    exp = re.search(r"\d+(?:\.\d+)?\s*(?:(?:-|–|to)\s*\d+(?:\.\d+)?)?\+?\s*(?:years?|yrs?)", rest, re.I) or \
        re.search(r"\b\d+(?:\.\d+)?\s*(?:-|–|to)\s*\d+(?:\.\d+)?\b", rest)
    if exp:
        out["experience"] = exp.group(0).strip()
        if not re.search(r"year|yr", out["experience"], re.I):
            out["experience"] += " years"
    loc = rest[:exp.start()] if exp else rest
    out["location"] = re.sub(r"\b(full[ -]?time|part[ -]?time|internship|contract|temporary)\b.*$", "", loc, flags=re.I).strip(" -·|,")
    return out


def jobs_from_links(url: str, title: str, links: list[dict]) -> list[dict]:
    company = company_from(url, title)
    seen, jobs = set(), []
    for l in links:
        href = (l.get("href") or "").split("#")[0]
        text = (l.get("text") or "").strip()
        if not href.startswith("http") or href in seen or not text or not title_ok(text):
            continue
        seen.add(href)
        ats, _ = detect(href)
        jobs.append(_listing_job(company, ats, text, href, l.get("card", "")))
    return [j for j in jobs if title_ok(j["title"])]


def _listing_job(company, ats, text, href, card=""):
    from datetime import timedelta
    from ..settings import now
    p = split_listing(text)
    desc = card or ""
    if p["experience"]:
        desc = f"Experience: {p['experience']}\n{desc}"
    return {"source": "career_page", "ats": ats if ats not in ("indeed",) else "other", "company": company,
            "title": p["title"][:150], "location": p["location"][:120], "url": href, "apply_url": href, "description": desc,
            **({"posted_at": (now() - timedelta(days=p["days_ago"])).strftime("%Y-%m-%d")} if p["days_ago"] is not None else {})}


def scan_firecrawl(url: str) -> list[dict]:
    """Read the page with Firecrawl's cloud browser (1 credit), for pages the agent's own browser can't read."""
    from . import firecrawl
    p = firecrawl.scrape(url)
    return jobs_from_links(url, p["title"], p["links"])


def run(urls: list[str] | None = None) -> dict:
    from ..apply.browser import Browser, Ephemeral
    companies = load_companies()
    urls = urls or list(companies.get("pages") or [])
    from . import firecrawl
    stats = {"pages": len(urls), "found": 0, "new": 0, "errors": 0, "read_by_firecrawl": 0}
    if not urls:
        return stats
    added_slug = False
    # public careers pages need no login: in Edge mode read them in a clean, invisible browser (no profile, no clash)
    opener = Ephemeral(headless=True) if CONFIG["apply"].get("mode", "extension") == "extension" else Browser()
    try:
        b = opener.__enter__()
    except Exception as e:                          # no local browser available: Firecrawl only
        print(f"  ! invisible browser unavailable ({str(e)[:80]}); reading careers pages with Firecrawl where possible")
        b = None
    try:
        for url in urls:
            found, err = [], None
            if b is not None:
                try:
                    found = scan(b.page, url)
                except Exception as e:
                    err = str(e).splitlines()[0][:150]
            if not found and firecrawl.available():     # nothing readable: let Firecrawl's cloud browser try
                try:
                    found = scan_firecrawl(url); stats["read_by_firecrawl"] += 1; err = None
                except Exception as e:
                    err = err or str(e)[:150]
            if err and not found:
                print(f"  ! career page {url}: {err}"); stats["errors"] += 1; continue
            stats["found"] += len(found)
            for j in found:
                ats, slug = detect(j["url"])
                if slug and ats in ("greenhouse", "lever", "ashby") and slug not in companies.get(ats, []):
                    companies.setdefault(ats, []).append(slug); added_slug = True
                # open the posting once for its description (helps scoring)
                if b is not None:
                    try:
                        b.page.goto(j["url"], wait_until="domcontentloaded"); b.page.wait_for_timeout(2000)
                        j["description"] = (b.page.inner_text("main") if b.page.locator("main").count()
                                            else b.page.inner_text("body"))[:15000]
                    except Exception:
                        pass
                if db.add_job(j):
                    stats["new"] += 1
                if b is not None:
                    time.sleep(random.uniform(2, 4))
    finally:
        if b is not None:
            opener.__exit__(None, None, None)
    if added_slug:
        save_companies(companies)
    return stats


def add_job_from_url(url: str, title: str = "", company: str = "") -> int:
    """'Apply to any job link': create a job + an approved application for one URL. Returns application id."""
    ats, _ = detect(url)
    company = company or company_from(url)
    title = title or f"Role at {company} ({urlparse(url).path.rstrip('/').split('/')[-1][:40] or 'link'})"
    job = {"source": "your_link", "ats": ats, "company": company, "title": title, "location": "", "url": url,
           "apply_url": url, "description": ""}
    db.add_job(job)
    jid = db.rows("SELECT id FROM jobs WHERE dedupe_key=?", (db.dedupe_key(company, title),))[0]["id"]
    from ..ats_detect import channel_for
    with db.conn() as c:
        c.execute("UPDATE jobs SET verdict='queued', score=COALESCE(score, 100), score_reason='added by you' WHERE id=?", (jid,))
        c.execute("""INSERT OR IGNORE INTO applications (job_id, channel, status, note, created_at, updated_at)
                     VALUES (?,?,?,?,?,?)""", (jid, channel_for(ats), "approved", "your link", db.ts(), db.ts()))
    return db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))[0]["id"]
