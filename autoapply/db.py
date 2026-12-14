"""SQLite storage: jobs, applications, emails, leads, events."""
import json
import re
import sqlite3
from contextlib import contextmanager

from .settings import DATA, now

DB_PATH = DATA / "autoapply.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    source TEXT,              -- linkedin / naukri / indeed / google / greenhouse / lever / ashby
    ats TEXT,                 -- where the application form lives: greenhouse / lever / ashby / linkedin / naukri / other
    company TEXT,
    title TEXT,
    location TEXT,
    is_remote INTEGER,
    url TEXT,
    apply_url TEXT,
    description TEXT,
    posted_at TEXT,
    found_at TEXT,
    dedupe_key TEXT UNIQUE,
    score INTEGER,
    score_reason TEXT,
    verdict TEXT DEFAULT 'new'   -- new / queued / rejected
);
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY,
    job_id INTEGER UNIQUE REFERENCES jobs(id),
    channel TEXT,
    status TEXT,              -- awaiting_approval / approved / applied / needs_you / failed / skipped
                              -- then from inbox: acknowledged / assessment / interview / offer / rejected
    note TEXT,
    answers TEXT,
    screenshot TEXT,
    created_at TEXT,
    applied_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY,
    gmail_id TEXT UNIQUE,
    application_id INTEGER,
    from_addr TEXT,
    subject TEXT,
    snippet TEXT,
    received_at TEXT,
    category TEXT,
    company TEXT,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    post_url TEXT UNIQUE,
    author TEXT,
    author_title TEXT,
    company TEXT,
    role TEXT,
    snippet TEXT,
    found_at TEXT,
    exported INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY,
    qkey TEXT UNIQUE,         -- normalised question text
    question TEXT,
    answer TEXT,              -- NULL until you answer it in the dashboard
    first_app_id INTEGER,
    seen INTEGER DEFAULT 1,
    created_at TEXT,
    answered_at TEXT
);
CREATE TABLE IF NOT EXISTS site_state (
    site TEXT PRIMARY KEY,
    paused_until TEXT,
    reason TEXT,
    fail_streak INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS connections (
    site TEXT PRIMARY KEY,
    status TEXT,              -- connected / not_connected / expired / connecting / checking / error
    detail TEXT,
    checked_at TEXT
);
CREATE TABLE IF NOT EXISTS company_sites (
    ckey TEXT PRIMARY KEY,       -- normalised company name
    careers_url TEXT,            -- the company's own careers page (NULL = looked up, none found)
    checked_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    application_id INTEGER,
    ts TEXT,
    kind TEXT,
    detail TEXT
);
"""

# Status precedence so a late "thanks for applying" email never overwrites "interview"
STATUS_RANK = {
    "awaiting_approval": 0, "approved": 1, "needs_you": 1, "failed": 1, "skipped": 1,
    "applied": 2, "acknowledged": 3, "assessment": 4, "interview": 5, "offer": 6, "rejected": 7,
}


@contextmanager
def conn():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")      # readers never block the writer
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(questions)")}
        for col in ("draft", "last_company", "updated_at"):      # answer bank (added Dec 2026)
            if col not in cols:
                c.execute(f"ALTER TABLE questions ADD COLUMN {col} TEXT")
        acols = {r[1] for r in c.execute("PRAGMA table_info(applications)")}
        if "need" not in acols:                # why a job waits for you (Queue > Needs you groups)
            c.execute("ALTER TABLE applications ADD COLUMN need TEXT")
        jcols = {r[1] for r in c.execute("PRAGMA table_info(jobs)")}
        for col, typ in (("title_sig", "TEXT"), ("dup_of", "INTEGER")):     # duplicate detection (Dec 2026)
            if col not in jcols:
                c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
        c.execute("CREATE INDEX IF NOT EXISTS jobs_title_sig ON jobs(title_sig)")
        ecols = {r[1] for r in c.execute("PRAGMA table_info(emails)")}
        for col in ("account", "direction"):                       # several inboxes, in + out
            if col not in ecols:
                c.execute(f"ALTER TABLE emails ADD COLUMN {col} TEXT")


def backup(keep: int = 7) -> str:
    """Daily copy of the database in data/backups (last `keep` kept)."""
    import sqlite3 as _s
    d = DATA / "backups"; d.mkdir(exist_ok=True)
    dst = d / f"autoapply-{now():%Y%m%d}.db"
    src = _s.connect(DB_PATH); out = _s.connect(dst)
    with out:
        src.backup(out)
    src.close(); out.close()
    for old in sorted(d.glob("autoapply-*.db"))[:-keep]:
        try:
            old.unlink()
        except Exception:
            pass
    return str(dst)


def repair():
    """Run at portal start: clear leftovers from crashes / older versions."""
    _repair()
    # older versions paused a whole careers system (all of Greenhouse) after two companies' forms failed: lift those
    shared = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "keka", "darwinbox", "zohorecruit",
              "freshteam", "workday", "icims", "jobvite", "bamboohr", "jazzhr", "teamtailor", "personio", "breezy")
    with conn() as c:
        c.execute(f"UPDATE site_state SET paused_until=NULL, fail_streak=0 WHERE site IN ({','.join('?' * len(shared))})", shared)
        c.execute("""UPDATE applications SET note='' WHERE status='approved' AND note LIKE '%is paused today%'
                     AND (note LIKE 'greenhouse %' OR note LIKE 'lever %' OR note LIKE 'ashby %' OR note LIKE 'jobs.smartrecruiters.com %'
                          OR note LIKE 'apply.workable.com %')""")
    from .discovery.career_pages import split_listing
    for r in rows("SELECT id, title, location, description FROM jobs WHERE source='career_page' AND title LIKE '% ago %'"):
        p = split_listing(r["title"])
        if p["title"] and p["title"] != r["title"]:
            desc = (f"Experience: {p['experience']}\n" if p["experience"] else "") + (r["description"] or "")
            with conn() as c:
                c.execute("UPDATE jobs SET title=?, location=COALESCE(NULLIF(location,''), ?), description=?, title_sig=? WHERE id=?",
                          (p["title"], p["location"], desc, title_sig(p["title"]), r["id"]))
    for r in rows("SELECT id, title FROM jobs WHERE title_sig IS NULL"):
        with conn() as c:
            c.execute("UPDATE jobs SET title_sig=? WHERE id=?", (title_sig(r["title"]), r["id"]))
    with conn() as c:   # older Needs-you jobs get their reason group
        for r in c.execute("SELECT id, note FROM applications WHERE status='needs_you' AND need IS NULL").fetchall():
            c.execute("UPDATE applications SET need=? WHERE id=?", (need_of(r["note"]), r["id"]))
    with conn() as c:   # every sent application has a date, so the Sent tracker and Jobs > Applied always agree
        c.execute("""UPDATE applications SET applied_at=COALESCE(updated_at, created_at) WHERE applied_at IS NULL
                     AND status IN ('applied','acknowledged','assessment','interview','offer','rejected')""")
    # "questions" that are really the site saying the role is gone: not going ahead
    for q in rows("SELECT id, first_app_id FROM questions WHERE answer IS NULL AND draft IS NULL"):
        txt = rows("SELECT question FROM questions WHERE id=?", (q["id"],))[0]["question"]
        if re.search(r"not listed|not found|no longer (available|open|listed)|isn'?t available|not available|has been closed|"
                     r"expired|was removed", txt, re.I) and not txt.strip().endswith("?"):
            with conn() as c:
                c.execute("DELETE FROM questions WHERE id=?", (q["id"],))
                c.execute("""UPDATE applications SET status='skipped', need=NULL, note=?, updated_at=? WHERE id=? AND status='needs_you'""",
                          (f"not going ahead: {txt[:150]}", ts(), q["first_app_id"]))
    # jobs from remote-job boards parked as "apply by hand": the agent applies to them now (listing -> employer's form)
    from .settings import CONFIG
    if CONFIG["apply"].get("mode", "extension") == "extension":
        with conn() as c:
            c.execute("""UPDATE applications SET status='approved', need=NULL, note='queued: goes out in your Edge', updated_at=?
                         WHERE status='needs_you' AND need='manual' AND job_id IN (SELECT id FROM jobs WHERE ats IN
                         ('weworkremotely','remotive','remoteok','jobicy','himalayas','arbeitnow'))""", (ts(),))
    # "questions" that were really the job title / company name (an AI slip): remove them, put their jobs back in line
    for q in rows("""SELECT q.id, q.question, j.title, j.company, a.id app_id FROM questions q
                     JOIN applications a ON a.id=q.first_app_id JOIN jobs j ON j.id=a.job_id
                     WHERE q.answer IS NULL AND q.draft IS NULL"""):
        if norm(q["question"]) in (norm(q["title"]), norm(q["company"])):
            with conn() as c:
                c.execute("DELETE FROM questions WHERE id=?", (q["id"],))
                c.execute("""UPDATE applications SET status='approved', need=NULL, note='queued again (that was not a real question)',
                             updated_at=? WHERE id=? AND status='needs_you'""", (ts(), q["app_id"]))
    n = merge_duplicates()
    cq = clean_queue()
    if any(cq.values()):
        print(f"  queue clean-up: {cq}")
    if n:
        print(f"  merged {n} duplicate job(s): the same opening found on two sites / under two company names")


def _repair():
    from .settings import CONFIG
    with conn() as c:
        if not CONFIG["scoring"].get("ai_gate", False):
            c.execute("UPDATE jobs SET verdict='new' WHERE verdict='rejected' AND score IS NOT NULL AND score > 0")
        if CONFIG["ramp"].get("approval_days", 0) == 0:
            c.execute("UPDATE applications SET status='approved', note='hands-off: queued', updated_at=? "
                      "WHERE status='awaiting_approval'", (ts(),))
        c.execute("UPDATE connections SET status='not_connected', detail='interrupted, try again' "
                  "WHERE status IN ('connecting','checking')")
        bad = [r[0] for r in c.execute("""SELECT id FROM questions WHERE question LIKE '%captcha%' OR question LIKE '%robot%'
                                          OR TRIM(LOWER(question)) IN ('resume','cv','resume/cv','resume / cv','upload resume','attach resume')""")]
        c.execute("""UPDATE applications SET status='approved', note='queued: the agent attaches your resume itself', updated_at=?
                     WHERE status='needs_you' AND note LIKE '%Questions%' AND (note LIKE '%: Resume' OR note LIKE '%: CV')""", (ts(),))
        for qid in bad:
            c.execute("DELETE FROM questions WHERE id=?", (qid,))
        c.execute("""UPDATE applications SET status='approved', note='CAPTCHA hand-off fixed: will retry', updated_at=?
                     WHERE status='needs_you' AND (note LIKE '%Captcha%' OR note LIKE '%CAPTCHA%')""", (ts(),))
        if CONFIG["apply"].get("mode", "extension") == "extension":
            # failures from the agent's separate browser (its own logins, its window closing) say nothing about your Edge
            c.execute("""UPDATE site_state SET paused_until=NULL, fail_streak=0, reason='cleared: now using your Edge'
                         WHERE reason LIKE '%password%' OR reason LIKE '%has been closed%' OR reason LIKE '%autoapply login%'
                            OR reason LIKE '%stuck%' OR reason LIKE '%sign in%'""")
            c.execute("""UPDATE applications SET note='queued: goes out in your Edge', updated_at=?
                         WHERE status='approved' AND (note LIKE '%is paused today%' OR note LIKE '%retrying later%')""", (ts(),))
        c.execute("UPDATE jobs SET ats='indeed' WHERE ats='other' AND apply_url LIKE '%indeed.com%'")
        if "indeed" in CONFIG["apply"]["auto_sites"] and CONFIG["apply"].get("mode", "extension") == "extension":
            # in your own Edge Indeed works like any site: put the ones parked for "apply by hand" back in line
            c.execute("""UPDATE applications SET channel='indeed', status='approved', note='queued: goes out in your Edge', updated_at=?
                         WHERE status='needs_you' AND (note LIKE '%Indeed%' OR note LIKE '%indeed form%')
                           AND job_id IN (SELECT id FROM jobs WHERE ats='indeed')""", (ts(),))
        else:
            c.execute("""UPDATE applications SET channel='other', status='needs_you',
                         note='Indeed-hosted form: apply by hand (Indeed blocks automation)', updated_at=?
                         WHERE status IN ('approved','awaiting_approval') AND job_id IN (SELECT id FROM jobs WHERE ats='indeed')""", (ts(),))


def ts():
    return now().isoformat(timespec="seconds")


def norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\b(inc|llc|ltd|pvt|private|limited|technologies|technology|labs|ai|hq)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def dedupe_key(company: str, title: str) -> str:
    return f"{norm(company)}|{norm(title)}"


# ------------------------------------------------------------------ same job, posted twice (fuzzy)
_GENERIC = set("solutions solution digital payments services service software systems group india global consulting "
               "the co company corp corporation international enterprises ventures innovations network networks "
               "online tech infotech infosystems pte gmbh sa bv plc".split())
_TITLE_FILLER = set("the a an of and for with at to in on job opening opportunity hiring urgent role position "
                    "immediate joiner joiners wfh fresher freshers".split())
_TITLE_SAME = {"founders": "founder", "founder's": "founder", "mgmt": "management", "pm": "product manager",
               "apm": "associate product manager", "sr": "senior", "jr": "junior", "internship": "intern",
               "interns": "intern", "ops": "operations", "gtm": "go to market", "eng": "engineer", "engineering": "engineer"}


def company_keys(company: str, url: str = "") -> set[str]:
    """Ways a company is written: 'Paytm Payments Pvt Ltd' -> {paytmpayments, paytm}; plus its careers-page slug."""
    words = norm(company).split()
    keys = set()
    if words:
        keys.add("".join(words))
        core = [w for w in words if w not in _GENERIC]
        if core:
            keys.add("".join(core))
    try:
        from .ats_detect import detect
        from urllib.parse import urlparse
        _, slug = detect(url or "")
        if slug:
            keys.add(re.sub(r"[^a-z0-9]", "", slug.lower()))
        host = urlparse(url or "").netloc.lower()
        m = re.match(r"([a-z0-9-]+)\.(keka|darwinbox|zohorecruit|freshteam|bamboohr|recruitee|teamtailor|breezy|"
                     r"applytojob|pinpointhq|jobs\.personio)\.", host)
        if m:
            keys.add(m.group(1).replace("-", ""))
    except Exception:
        pass
    return {k for k in keys if len(k) >= 3}


def same_company(a: set, b: set) -> bool:
    for x in a:
        for y in b:
            if x == y or (min(len(x), len(y)) >= 5 and (x.startswith(y) or y.startswith(x))):
                return True
    return False


_NOISE_BRACKETS = re.compile(r"[(\[][^)\]]*\b(remote|hybrid|on.?site|in.?office|wfh|work from home|m/f/d|f/m/d|m/w/d|w/m/d|"
                             r"\d+\s*(\+\s*)?(yrs?|years?|months?)|full.?time|part.?time|paid|unpaid|stipend|immediate|"
                             r"india|bangalore|bengaluru|mumbai|delhi|ncr|gurgaon|gurugram|noida|pune|hyderabad|chennai|kolkata|"
                             r"ahmedabad|jaipur|indore|kochi|chandigarh|usa|us|uk|europe|emea|apac|global|worldwide|anywhere)\b[^)\]]*[)\]]")


def title_sig(title: str) -> str:
    """'Intern - Product Management (Remote)' and 'Product Management Intern' -> same signature."""
    t = _NOISE_BRACKETS.sub(" ", (title or "").lower())
    t = re.sub(r"[’']s\b", "s", t)
    toks = []
    for w in re.split(r"[^a-z0-9']+", t):
        w = _TITLE_SAME.get(w, w)
        toks += [x for x in w.split() if x and x not in _TITLE_FILLER]
    return " ".join(sorted(set(toks)))


_SITE_TAIL = re.compile(r"\s*[-|–—]\s*(jobs? in [a-z .,]+|shine(\.com)?|naukri(\.com)?|indeed|glassdoor|linkedin|foundit|"
                        r"iimjobs|hirist|instahyre|apna|timesjobs)\s*$", re.I)
_LEVEL = {"intern", "internship", "trainee", "junior", "jr", "associate", "fresher", "entry", "level", "graduate"}


def clean_title(title: str) -> str:
    """'AI Engineer Intern - Jobs in Pune - Shine' -> 'AI Engineer Intern' (site names are not part of the role)."""
    t = re.sub(r"\s+jobs? in [^-|–—]+$", "", (title or "").strip(), flags=re.I)     # "... Job in MaanavaN"
    for _ in range(3):
        t2 = _SITE_TAIL.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    return t or (title or "").strip()


def canon_url(url: str) -> str:
    """The same posting's link written two ways -> one form (no tracking bits, no trailing slash, any host case)."""
    u = (url or "").strip().lower()
    if not u:
        return ""
    u = re.sub(r"^https?://(www\.|m\.)?", "", u)
    u = re.sub(r"[?#].*$", "", u).rstrip("/")
    u = re.sub(r"^glassdoor\.[a-z.]+/", "glassdoor/", u)
    return u


def _sig_close(a: str, b: str) -> bool:
    """Two titles at ONE company that are the same role: same words, or one's words inside the other's once level words
    (intern, junior...) are set aside — 'Intern Founder's Office' = 'Founders' Office'."""
    if not a or not b:
        return False
    if a == b:
        return True
    A, B = set(a.split()) - _LEVEL, set(b.split()) - _LEVEL
    return len(A) >= 2 and A == B                      # only the level word differs ("Intern Founder's Office" = "Founders' Office")


def find_duplicate(company: str, title: str, url: str = "", exclude: int | None = None):
    """The job already saved that is this same opening (any site), or None: same link, or same company + same role."""
    sig = title_sig(clean_title(title))
    cu = canon_url(url)
    if cu and re.search(r"\d{5,}|[0-9a-f]{8}-[0-9a-f]{4}|jv_|/jobs?/[^/]+/[^/]+", cu):   # a link to ONE posting (has its id)
        for r in rows("SELECT id, url, apply_url, title_sig FROM jobs WHERE dup_of IS NULL AND (url LIKE ? OR apply_url LIKE ?)",
                      (f"%{cu.split('/')[-1]}%", f"%{cu.split('/')[-1]}%")):
            words = set((r["title_sig"] or "").split()) & set(sig.split())
            if r["id"] != exclude and cu in (canon_url(r["url"]), canon_url(r["apply_url"])) and len(words) >= 2:
                return r["id"]
    if not sig:
        return None
    keys = company_keys(company, url)
    for r in rows("SELECT id, company, url, apply_url, title_sig FROM jobs WHERE dup_of IS NULL"):
        if r["id"] != exclude and _sig_close(sig, r["title_sig"] or "") and \
                same_company(keys, company_keys(r["company"], r["apply_url"] or r["url"])):
            return r["id"]
    return None


def dedupe_existing() -> int:
    """One pass over saved jobs: the same opening saved twice is folded into the first one; a copy still waiting to be
    sent is taken out of the line (the original keeps going, or was already sent)."""
    n = 0
    for j in rows("SELECT id, company, title, url, apply_url FROM jobs WHERE dup_of IS NULL ORDER BY id"):
        t = clean_title(j["title"])
        if t != j["title"]:
            with conn() as c:
                c.execute("UPDATE jobs SET title=?, title_sig=? WHERE id=?", (t, title_sig(t), j["id"]))
        first = find_duplicate(j["company"], t, j["apply_url"] or j["url"] or "", exclude=j["id"])
        if first:
            from .settings import find_only
            orig = (rows("SELECT * FROM jobs WHERE id=?", (first,)) or [None])[0]
            if orig and find_only(orig) and not find_only(j):         # keep the copy that isn't on We Work Remotely
                with conn() as c:
                    c.execute("UPDATE jobs SET dup_of=? WHERE id=?", (j["id"], first))
                for a in rows("SELECT id FROM applications WHERE job_id=? AND status IN ('approved','awaiting_approval')", (first,)):
                    set_status(a["id"], "skipped", f"same job as #{j['id']} on another site (applied from there)", force=True)
                n += 1
                continue
        if first and first < j["id"]:
            with conn() as c:
                c.execute("UPDATE jobs SET dup_of=? WHERE id=?", (first, j["id"]))
            for a in rows("SELECT id FROM applications WHERE job_id=? AND status IN ('approved','awaiting_approval','needs_you')",
                          (j["id"],)):
                set_status(a["id"], "skipped", f"same job as #{first} (found twice): not applied twice", force=True)
            if rows("SELECT 1 FROM applications WHERE job_id=? AND applied_at IS NOT NULL", (j["id"],)):   # the copy went out
                for a in rows("SELECT id FROM applications WHERE job_id=? AND applied_at IS NULL AND status IN "
                              "('approved','awaiting_approval','needs_you')", (first,)):
                    set_status(a["id"], "skipped", "already applied to this same job (listed twice)", force=True)
            n += 1
    return n


def company_sent(company: str, url: str = "", days: int = 30, exclude_app: int | None = None) -> int:
    """Applications sent (or being sent right now) to this company in the last `days` days, any spelling."""
    keys = company_keys(company, url)
    since = (now() - __import__("datetime").timedelta(days=days)).isoformat()
    n = 0
    for r in rows("""SELECT a.id, j.company, j.url, j.apply_url FROM applications a JOIN jobs j ON j.id=a.job_id
                     WHERE (a.applied_at >= ? OR a.note LIKE 'applying now%')""", (since,)):
        if r["id"] != exclude_app and same_company(keys, company_keys(r["company"], r["apply_url"] or r["url"])):
            n += 1
    return n


def clean_queue() -> dict:
    """Queued jobs that shouldn't go out: Google redirect links, an unknown employer, remote only for another country,
    and more roles at one company than per_company_limit (best matches kept)."""
    from .settings import CONFIG
    from .filters import location_ok
    stats = {"bad_link": 0, "no_employer": 0, "other_country": 0, "company_limit": 0, "renamed": 0, "not_your_level": 0}
    q = rows("""SELECT a.id, a.note, j.id jid, j.company, j.title, j.url, j.apply_url, j.location, j.is_remote, j.score FROM applications a
                JOIN jobs j ON j.id=a.job_id WHERE a.status IN ('approved','awaiting_approval') AND j.dup_of IS NULL
                ORDER BY COALESCE(j.score,0) DESC, a.id""")
    site_names = re.compile(r"^(www|glassdoor|shine|unstop|naukri|indeed|linkedin|foundit|instahyre|iimjobs|hirist|apna|"
                            r"timesjobs|monster|simplyhired|dice|builtin|wellfound|cutshort|internshala|google)$", re.I)
    def skip(app_id, why, key):
        with conn() as c:
            c.execute("UPDATE applications SET status='skipped', need=NULL, note=?, updated_at=? WHERE id=?", (why, ts(), app_id))
        stats[key] += 1
    keep = []
    for r in q:
        link = r["apply_url"] or r["url"] or ""
        if re.search(r"google\.[a-z.]+/(goto|url)\?", link):
            skip(r["id"], "not going ahead: the search gave a hidden Google link, not the job page", "bad_link"); continue
        if site_names.match((r["company"] or "").replace(" ", "")) or re.match(
                r"^(remote|hybrid|on.?site|india|anywhere|worldwide|bengaluru|bangalore|mumbai|delhi|pune|hyderabad|chennai)$",
                (r["company"] or "").strip(), re.I):
            from .discovery.search import parse_portal_title
            co, t, loc = parse_portal_title(r["title"], link)
            if not co:
                skip(r["id"], "not going ahead: couldn't tell which company is hiring", "no_employer"); continue
            with conn() as c:
                c.execute("UPDATE jobs SET company=?, title=?, location=COALESCE(NULLIF(?, ''), location) WHERE id=?",
                          (co, t or r["title"], loc, r["jid"]))
            r = {**r, "company": co}; stats["renamed"] += 1
        from .jobfilters import TAG, check
        full = (rows("SELECT * FROM jobs WHERE id=?", (r["jid"],)) or [{}])[0]
        ok_f, why_f = check(dict(full))
        if not ok_f:
            skip(r["id"], TAG + why_f, "not_your_level"); continue
        keep.append(r); continue
        from .filters import title_ok, experience_ok, min_years, pay_ok
        desc = (rows("SELECT description FROM jobs WHERE id=?", (r["jid"],)) or [{}])[0].get("description") or ""
        ok_pay, why_pay = pay_ok({"title": r["title"], "description": desc})
        if not ok_pay:
            skip(r["id"], f"not going ahead: {why_pay}", "not_your_level"); continue
        from .filters import any_eligibility
        if any_eligibility():
            keep.append(r); continue
        if not experience_ok(desc, link):
            skip(r["id"], f"not going ahead: needs {min_years(desc + ' ' + link)}+ years of experience", "not_your_level"); continue
        from .filters import title_place_ok
        if not location_ok(r["location"], r["is_remote"]) or not title_place_ok(r["title"], r["is_remote"]):
            skip(r["id"], f"not going ahead: remote only for people living there ({r['location']})", "other_country"); continue
        keep.append(r)
    limit = int(CONFIG["apply"].get("per_company_limit", 2) or 0)
    if limit:
        taken = {}
        for r in keep:                       # best matches first
            k = min(company_keys(r["company"], r["apply_url"] or r["url"]) or {norm(r["company"])})
            already = taken.setdefault(k, company_sent(r["company"], r["apply_url"] or r["url"]))
            if (r.get("note") or "").startswith("you clicked Apply"):
                taken[k] = already + 1; continue       # you chose this one yourself: it always goes
            if already >= limit:
                skip(r["id"], f"not going ahead: already applying to {limit} roles at {r['company']} this month "
                              f"(more looks like spam to recruiters)", "company_limit")
            else:
                taken[k] = already + 1
    return stats


def merge_duplicates() -> int:
    """One-time clean-up of copies already saved: keep the one you applied to (or the first); the others are
    hidden and never applied to."""
    order = {"offer": 9, "interview": 8, "assessment": 7, "acknowledged": 6, "rejected": 5, "applied": 5,
             "approved": 3, "needs_you": 3, "awaiting_approval": 2, "skipped": 1}
    jobs = rows("""SELECT j.id, j.company, j.title, j.url, j.apply_url, a.id app_id, a.status FROM jobs j
                   LEFT JOIN applications a ON a.job_id=j.id WHERE j.dup_of IS NULL ORDER BY j.id""")
    groups = {}
    for j in jobs:
        groups.setdefault(title_sig(j["title"]), []).append(j)
    merged = 0
    with conn() as c:
        for sig, js in groups.items():
            if len(js) < 2 or not sig:
                continue
            clusters = []
            for j in js:
                keys = company_keys(j["company"], j["apply_url"] or j["url"])
                for cl in clusters:
                    if same_company(keys, cl["keys"]):
                        cl["jobs"].append(j); cl["keys"] |= keys; break
                else:
                    clusters.append({"keys": keys, "jobs": [j]})
            for cl in clusters:
                if len(cl["jobs"]) < 2:
                    continue
                keep = max(cl["jobs"], key=lambda j: (order.get(j["status"] or "", 0), -j["id"]))
                sent = order.get(keep["status"] or "", 0) >= 5
                for j in cl["jobs"]:
                    if j["id"] == keep["id"]:
                        continue
                    c.execute("UPDATE jobs SET dup_of=?, verdict='duplicate' WHERE id=?", (keep["id"], j["id"]))
                    if j["status"] in ("approved", "awaiting_approval", "needs_you", None) and j["app_id"]:
                        c.execute("UPDATE applications SET status='skipped', note=?, updated_at=? WHERE id=?",
                                  (f"duplicate of job #{keep['id']}" + (" (you already applied there)" if sent else
                                   " (same job on another site)"), ts(), j["app_id"]))
                    merged += 1
    return merged


def add_job(job: dict) -> bool:
    """Insert a job; returns True if it was new. The same opening found again (another site, another spelling of
    the company, title words in another order) is not added twice."""
    from .settings import off_site
    if off_site(job):                                    # a site you turned off (config apply.off_sites)
        return False
    job = {**job, "title": clean_title(job.get("title", ""))}
    key = dedupe_key(job.get("company", ""), job.get("title", ""))
    if find_duplicate(job.get("company", ""), job.get("title", ""), job.get("apply_url") or job.get("url") or ""):
        return False
    with conn() as c:
        cur = c.execute(
            """INSERT OR IGNORE INTO jobs (source, ats, company, title, location, is_remote, url, apply_url,
               description, posted_at, found_at, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (job.get("source"), job.get("ats"), job.get("company"), job.get("title"), job.get("location"),
             int(bool(job.get("is_remote"))), job.get("url"), job.get("apply_url") or job.get("url"),
             (job.get("description") or "")[:20000], job.get("posted_at"), ts(), key),
        )
        if cur.rowcount == 1:
            c.execute("UPDATE jobs SET title_sig=? WHERE id=?", (title_sig(job.get("title", "")), cur.lastrowid))
        return cur.rowcount == 1


def log(application_id, kind, detail=""):
    with conn() as c:
        c.execute("INSERT INTO events (application_id, ts, kind, detail) VALUES (?,?,?,?)",
                  (application_id, ts(), kind, detail if isinstance(detail, str) else json.dumps(detail)))


def set_status(app_id: int, status: str, note: str | None = None, force: bool = False, **extra):
    with conn() as c:
        row = c.execute("SELECT status FROM applications WHERE id=?", (app_id,)).fetchone()
        if not row:
            return
        if not force and STATUS_RANK.get(status, 0) < STATUS_RANK.get(row["status"], 0) and row["status"] != "rejected":
            return
        sets, vals = ["status=?", "updated_at=?"], [status, ts()]
        if status != "needs_you":
            sets.append("need=NULL")
        elif "need" not in extra:
            extra["need"] = need_of(note or "")
        if note is not None:
            sets.append("note=?"); vals.append(note)
        for k, v in extra.items():
            sets.append(f"{k}=?"); vals.append(v)
        c.execute(f"UPDATE applications SET {', '.join(sets)} WHERE id=?", (*vals, app_id))
    log(app_id, "status", f"{status}: {note or ''}")


def applied_today(channel: str | None = None) -> int:
    day = now().date().isoformat()
    q = "SELECT COUNT(*) FROM applications WHERE applied_at LIKE ?"
    args = [f"{day}%"]
    if channel:
        q += " AND channel=?"; args.append(channel)
    with conn() as c:
        return c.execute(q, args).fetchone()[0]


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


# ---------- questions the agent couldn't answer ----------
_STOP = set("a an the and or of to in on for with your you do does did have has are is was were be been what which how "
             "please describe tell us about give an example any this that at as by from it its our we i my me can will "
             "would should if there their them".split())


def _qwords(q: str) -> set:
    return {w for w in norm(q).split() if w not in _STOP and len(w) > 1}


def similar_question(q: str, min_overlap: float = 0.75):
    """An existing question that means the same (same key words), or None."""
    w = _qwords(q)
    if len(w) < 2:
        return None
    best, score = None, 0.0
    for r in rows("SELECT id, question FROM questions"):
        o = _qwords(r["question"])
        if not o:
            continue
        s = len(w & o) / len(w | o)
        if s > score:
            best, score = r, s
    return best if score >= min_overlap else None


def add_question(question: str, app_id: int | None, draft: str | None = None, company: str | None = None):
    """Answer bank. Same or near-same question -> one entry (seen +1). draft = what the agent wrote from your resume
    (used right away, shown in Questions for you to check). No draft = the agent couldn't answer: the job waits for you."""
    q = (question or "").strip()
    if not q:
        return
    key = norm(q)[:200]
    with conn() as c:
        hit = c.execute("SELECT id FROM questions WHERE qkey=?", (key,)).fetchone()
        if not hit:
            sim = similar_question(q)
            hit = (sim["id"],) if sim else None
        if hit:
            c.execute("""UPDATE questions SET seen=seen+1, last_company=COALESCE(?, last_company), updated_at=?,
                         draft=CASE WHEN answer IS NULL AND draft IS NULL THEN ? ELSE draft END WHERE id=?""",
                      (company, ts(), (draft or None) and draft[:3000], hit[0]))
        else:
            c.execute("""INSERT INTO questions (qkey, question, first_app_id, created_at, draft, last_company, updated_at)
                         VALUES (?,?,?,?,?,?,?)""", (key, q[:500], app_id, ts(), (draft or None) and draft[:3000], company, ts()))


def _lessons_table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS site_lessons (site TEXT, at TEXT, ok INTEGER, secs INTEGER, steps INTEGER,
                 path TEXT, note TEXT)""")


def add_lesson(site: str, ok: bool, secs: int, steps: int, path: str, note: str):
    with conn() as c:
        _lessons_table(c)
        c.execute("INSERT INTO site_lessons VALUES (?,?,?,?,?,?,?)", (site, ts(), int(ok), secs, steps, path[:400], (note or "")[:300]))


def lessons_for(site: str) -> str:
    """What earlier applications on this site taught: how they reached Submit, how long it took, what blocked it."""
    with conn() as c:
        _lessons_table(c)
        rs = c.execute("SELECT ok, secs, steps, path, note FROM site_lessons WHERE site=? ORDER BY at DESC LIMIT 8", (site,)).fetchall()
    if not rs:
        return ""
    oks = [r for r in rs if r[0]]
    out = []
    if oks:
        out.append(f"{len(oks)} of the last {len(rs)} applications here went through, in about "
                   f"{int(sum(r[1] for r in oks) / len(oks))} s / {round(sum(r[2] for r in oks) / len(oks))} steps.")
        paths = [r[3] for r in oks if r[3]]
        if paths:
            out.append("The way that worked: " + paths[0])
    bad = [r[4] for r in rs if not r[0] and r[4]][:2]
    if bad:
        out.append("What went wrong before (avoid it): " + " | ".join(bad))
    return " ".join(out)


def learning_stats() -> dict:
    with conn() as c:
        _lessons_table(c)
        ok = [r[0] for r in c.execute("SELECT secs FROM site_lessons WHERE ok=1 ORDER BY at DESC LIMIT 40").fetchall()]
        sites = c.execute("SELECT COUNT(DISTINCT site) FROM site_lessons WHERE ok=1").fetchone()[0]
        mem = c.execute("SELECT COUNT(*) FROM questions WHERE answer IS NOT NULL OR draft IS NOT NULL").fetchone()[0]
    recent, before = ok[:10], ok[10:20]
    return {"answers_remembered": mem, "sites_learned": sites, "sent_tracked": len(ok),
            "avg_secs_recent": int(sum(recent) / len(recent)) if recent else None,
            "avg_secs_before": int(sum(before) / len(before)) if before else None}


def learned_answers() -> dict:
    """Your saved answers first; the agent's own earlier drafts too, so the same question always gets the same answer."""
    out = {r["question"]: r["answer"] for r in rows("SELECT question, answer FROM questions WHERE answer IS NOT NULL")}
    for r in rows("SELECT question, draft FROM questions WHERE answer IS NULL AND draft IS NOT NULL"):
        out.setdefault(r["question"], r["draft"])
    return out


# ---------- per-site health ----------
def lift_slip_pauses() -> int:
    """Pauses from our own slips (tab closed, lost page, timeouts) are lifted: they say nothing about the site."""
    with conn() as c:
        n = c.execute("""UPDATE site_state SET paused_until=NULL WHERE paused_until IS NOT NULL AND (reason LIKE '%tab was closed%'
                         OR reason LIKE '%lost the application%' OR reason LIKE '%AI unavailable%' OR reason LIKE '%Navigate back%'
                         OR reason LIKE '%stopped changing%' OR reason LIKE '%time limit%' OR reason LIKE '%agent stopped%'
                         OR reason LIKE '%took over%' OR reason LIKE '%set aside%')""").rowcount
    return n


def site_paused(site: str) -> str | None:
    r = rows("SELECT paused_until, reason FROM site_state WHERE site=?", (site,))
    if r and r[0]["paused_until"] and r[0]["paused_until"] > ts():
        return r[0]["reason"]
    return None


def site_result(site: str, ok: bool, reason: str = "", max_streak: int = 2):
    """Two hard failures in a row on one site -> pause that site until tomorrow."""
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO site_state (site, fail_streak) VALUES (?, 0)", (site,))
        if ok:
            c.execute("UPDATE site_state SET fail_streak=0 WHERE site=?", (site,))
            return
        c.execute("UPDATE site_state SET fail_streak=fail_streak+1 WHERE site=?", (site,))
        streak = c.execute("SELECT fail_streak FROM site_state WHERE site=?", (site,)).fetchone()[0]
        if streak >= max_streak:
            from datetime import timedelta
            until = (now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).isoformat(timespec="seconds")
            c.execute("UPDATE site_state SET paused_until=?, reason=?, fail_streak=0 WHERE site=?",
                      (until, f"{streak} failures in a row: {reason}"[:300], site))


def attempts_today(site: str) -> int:
    """Visits counted against a site's daily safety limit. Jobs handed to you because they need YOU (sign in, a
    question only you can answer, a site we don't automate) don't use it up."""
    day = now().date().isoformat()
    return rows("""SELECT COUNT(DISTINCT e.application_id) n FROM events e JOIN applications a ON a.id=e.application_id
                   WHERE e.kind='attempt' AND e.ts LIKE ? AND a.channel=?
                     AND NOT (a.status='needs_you' AND COALESCE(a.need,'') IN ('login','question','manual'))
                     AND NOT (a.status='skipped' AND (a.note LIKE '%closed%' OR a.note LIKE '%weak fit%' OR a.note LIKE 'filtered:%'
                              OR a.note LIKE '%pays about%' OR a.note LIKE '%not going ahead%' OR a.note LIKE '%by you%'))""",
                (f"{day}%", site))[0]["n"]


def need_of(note: str) -> str:
    """Guess the reason group for older Needs-you notes."""
    n = (note or "").lower()
    if "sign in" in n or "login" in n or "log in" in n or "password" in n or "account" in n:
        return "login"
    if "question" in n:
        return "question"
    if "captcha" in n:
        return "captcha"
    if "by hand" in n or "isn't auto-applied" in n or "not automated" in n or "indeed form" in n:
        return "manual"
    return "stuck"


def requeue_need(need: str, channel: str | None = None, note: str = "queued again: goes out in your Edge") -> int:
    """What you were needed for is done (signed in / answered): put those jobs back in line."""
    with conn() as c:
        cur = c.execute(f"""UPDATE applications SET status='approved', need=NULL, note=?, updated_at=?
                            WHERE status='needs_you' AND need=? {"AND channel=?" if channel else ""}
                            AND (SELECT COUNT(*) FROM events e WHERE e.application_id=applications.id AND e.kind='attempt') < 2""",
                        (note, ts(), need) + ((channel,) if channel else ()))
        return cur.rowcount


# ---------- portal accounts ----------
def set_connection(site: str, status: str, detail: str = ""):
    with conn() as c:
        c.execute("""INSERT INTO connections (site, status, detail, checked_at) VALUES (?,?,?,?)
                     ON CONFLICT(site) DO UPDATE SET status=excluded.status, detail=excluded.detail,
                     checked_at=excluded.checked_at""", (site, status, detail[:300], ts()))


def connection(site: str) -> dict:
    r = rows("SELECT * FROM connections WHERE site=?", (site,))
    return r[0] if r else {"site": site, "status": "not_connected", "detail": "", "checked_at": None}


# ---------- portal settings (override config.yaml without rewriting it) ----------
def get_settings() -> dict:
    return {r["key"]: json.loads(r["value"]) for r in rows("SELECT key, value FROM settings")}


def put_setting(key: str, value):
    with conn() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))
