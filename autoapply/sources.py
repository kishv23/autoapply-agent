"""Every job site AutoApply knows, in one place: where jobs are FOUND and how they are APPLIED to.

kind:
  portal  - job board with an account (applied to in YOUR Edge, with your login)
  ats     - the hiring system behind a company's own careers page (thousands of companies each)
  feed    - remote-job board with a free public feed (we read it; applying happens on the employer's site)
search: how jobs are found there
  feed     - public JSON/RSS feed (discovery/feeds.py)
  jobspy   - JobSpy scraper (discovery/boards.py)
  browser  - its search page read in the browser (discovery/portals.py)
  google   - Google search restricted to the site (Serper), grouped several sites per query to save credits
check: a members-only page used to see if you're signed in (only where known to be reliable); without it the
       login is confirmed by the first application (a login page sends that job to Needs you with "sign in once").
"""
import re

SOURCES = {
    # ---------------- job portals (your login, applied in your Edge) ----------------
    "linkedin":    {"name": "LinkedIn", "kind": "portal", "region": "Global", "host": r"linkedin\.com", "cap": 15,
                    "search": ["jobspy"], "login": "https://www.linkedin.com/login", "check": "https://www.linkedin.com/feed/",
                    "cookie": "li_at", "signed_in_text": "Start a post|My Network|Messaging"},
    "naukri":      {"name": "Naukri", "kind": "portal", "region": "India", "host": r"naukri\.com", "cap": 15,
                    "search": ["jobspy"], "login": "https://www.naukri.com/nlogin/login", "check": "https://www.naukri.com/mnjuser/homepage"},
    "indeed":      {"name": "Indeed", "kind": "portal", "region": "Global", "host": r"indeed\.com", "cap": 10,
                    "search": ["jobspy"], "login": "https://secure.indeed.com/auth"},
    "glassdoor":   {"name": "Glassdoor", "kind": "portal", "region": "Global", "host": r"glassdoor\.(com|co\.in|co\.uk)", "cap": 10,
                    "search": ["google"], "login": "https://www.glassdoor.co.in/profile/login_input.htm"},
    "internshala": {"name": "Internshala", "kind": "portal", "region": "India", "host": r"internshala\.com", "cap": 25,
                    "search": ["browser", "google"], "login": "https://internshala.com/login/student", "check": "https://internshala.com/student/dashboard"},
    "wellfound":   {"name": "Wellfound (AngelList)", "kind": "portal", "region": "Global", "host": r"wellfound\.com|angel\.co", "cap": 15,
                    "search": ["browser", "google"], "login": "https://wellfound.com/login", "check": "https://wellfound.com/jobs/applications"},
    "unstop":      {"name": "Unstop", "kind": "portal", "region": "India", "host": r"unstop\.com", "cap": 15,
                    "search": ["browser", "google"], "login": "https://unstop.com/auth/login", "check": "https://unstop.com/user/profile"},
    "cutshort":    {"name": "Cutshort", "kind": "portal", "region": "India", "host": r"cutshort\.io", "cap": 15,
                    "search": ["browser", "google"], "login": "https://cutshort.io/login", "check": "https://cutshort.io/profile"},
    "instahyre":   {"name": "Instahyre", "kind": "portal", "region": "India", "host": r"instahyre\.com", "cap": 15,
                    "search": ["google"], "login": "https://www.instahyre.com/login/"},
    "iimjobs":     {"name": "IIMJobs (founder's office, product, strategy)", "kind": "portal", "region": "India",
                    "host": r"iimjobs\.com", "cap": 15, "search": ["google"], "login": "https://www.iimjobs.com/login"},
    "hirist":      {"name": "Hirist (tech)", "kind": "portal", "region": "India", "host": r"hirist\.(tech|com)", "cap": 15,
                    "search": ["google"], "login": "https://www.hirist.tech/login"},
    "foundit":     {"name": "Foundit (Monster India)", "kind": "portal", "region": "India", "host": r"foundit\.(in|sg|ae)", "cap": 15,
                    "search": ["google"], "login": "https://www.foundit.in/rio/login"},
    "shine":       {"name": "Shine", "kind": "portal", "region": "India", "host": r"shine\.com", "cap": 10,
                    "search": ["google"], "login": "https://www.shine.com/myshine/login/"},
    "apna":        {"name": "Apna", "kind": "portal", "region": "India", "host": r"apna\.co", "cap": 10,
                    "search": ["google"], "login": "https://apna.co/"},
    "timesjobs":   {"name": "TimesJobs", "kind": "portal", "region": "India", "host": r"timesjobs\.com", "cap": 10,
                    "search": ["google"], "login": "https://www.timesjobs.com/"},
    "workatastartup": {"name": "YC Work at a Startup", "kind": "portal", "region": "Global", "host": r"workatastartup\.com",
                    "cap": 15, "search": ["google"], "login": "https://www.workatastartup.com/"},
    "wttj":        {"name": "Welcome to the Jungle (Otta)", "kind": "portal", "region": "Global",
                    "host": r"welcometothejungle\.com|otta\.com", "cap": 10, "search": ["google"],
                    "login": "https://app.welcometothejungle.com/"},
    "builtin":     {"name": "Built In", "kind": "portal", "region": "Global (remote)", "host": r"builtin\.com", "cap": 10,
                    "search": ["google"], "login": "https://builtin.com/"},
    "dice":        {"name": "Dice (tech)", "kind": "portal", "region": "Global (remote)", "host": r"dice\.com", "cap": 10,
                    "search": ["google"], "login": "https://www.dice.com/dashboard/login"},
    "monster":     {"name": "Monster", "kind": "portal", "region": "Global", "host": r"monster\.(com|co\.uk)", "cap": 10,
                    "search": ["google"], "login": "https://www.monster.com/profile/"},
    "simplyhired": {"name": "SimplyHired", "kind": "portal", "region": "Global", "host": r"simplyhired\.(com|co\.in)", "cap": 10,
                    "search": ["google"], "login": "https://www.simplyhired.com/"},
    "hasjob":      {"name": "HasJob", "kind": "portal", "region": "India", "host": r"hasjob\.co", "cap": 10,
                    "search": ["google"], "login": "https://hasjob.co/"},

    # ---------------- remote-job boards with free feeds ----------------
    "remotive":    {"name": "Remotive", "kind": "feed", "region": "Remote", "host": r"remotive\.(com|io)", "search": ["feed"]},
    "remoteok":    {"name": "Remote OK", "kind": "feed", "region": "Remote", "host": r"remoteok\.(com|io)", "search": ["feed"]},
    "weworkremotely": {"name": "We Work Remotely", "kind": "feed", "region": "Remote", "host": r"weworkremotely\.com", "search": ["feed"]},
    "jobicy":      {"name": "Jobicy", "kind": "feed", "region": "Remote", "host": r"jobicy\.com", "search": ["feed"]},
    "himalayas":   {"name": "Himalayas", "kind": "feed", "region": "Remote", "host": r"himalayas\.app", "search": ["feed"]},
    "arbeitnow":   {"name": "Arbeitnow (Europe)", "kind": "feed", "region": "Europe / remote", "host": r"arbeitnow\.com", "search": ["feed"]},

    # ---------------- company careers-page systems (one entry = thousands of companies) ----------------
    "greenhouse":  {"name": "Greenhouse", "kind": "ats", "host": r"greenhouse\.io", "cap": 60, "search": ["google", "feed"]},
    "lever":       {"name": "Lever", "kind": "ats", "host": r"lever\.co", "cap": 40, "search": ["google", "feed"]},
    "ashby":       {"name": "Ashby", "kind": "ats", "host": r"ashbyhq\.com", "cap": 40, "search": ["google", "feed"]},
    "workable":    {"name": "Workable", "kind": "ats", "host": r"workable\.com", "cap": 30, "search": ["google", "feed"]},
    "smartrecruiters": {"name": "SmartRecruiters", "kind": "ats", "host": r"smartrecruiters\.com", "cap": 30, "search": ["google", "feed"]},
    "recruitee":   {"name": "Recruitee", "kind": "ats", "host": r"recruitee\.com", "cap": 30, "search": ["google", "feed"]},
    "bamboohr":    {"name": "BambooHR", "kind": "ats", "host": r"bamboohr\.com", "cap": 30, "search": ["google"]},
    "breezy":      {"name": "Breezy HR", "kind": "ats", "host": r"breezy\.hr", "cap": 30, "search": ["google"]},
    "jazzhr":      {"name": "JazzHR", "kind": "ats", "host": r"applytojob\.com", "cap": 30, "search": ["google"]},
    "teamtailor":  {"name": "Teamtailor", "kind": "ats", "host": r"teamtailor\.com", "cap": 30, "search": ["google"]},
    "personio":    {"name": "Personio", "kind": "ats", "host": r"jobs\.personio\.(de|com)", "cap": 30, "search": ["google"]},
    "jobvite":     {"name": "Jobvite", "kind": "ats", "host": r"jobvite\.com", "cap": 30, "search": ["google"]},
    "pinpoint":    {"name": "Pinpoint", "kind": "ats", "host": r"pinpointhq\.com", "cap": 30, "search": ["google"]},
    "rippling":    {"name": "Rippling", "kind": "ats", "host": r"rippling-ats\.com|ats\.rippling\.com", "cap": 30, "search": ["google"]},
    "keka":        {"name": "Keka (India)", "kind": "ats", "host": r"keka\.com", "cap": 30, "search": ["google"]},
    "darwinbox":   {"name": "Darwinbox (India)", "kind": "ats", "host": r"darwinbox\.(in|com)", "cap": 30, "search": ["google"]},
    "zohorecruit": {"name": "Zoho Recruit", "kind": "ats", "host": r"zohorecruit\.(com|in)", "cap": 30, "search": ["google"]},
    "freshteam":   {"name": "Freshteam", "kind": "ats", "host": r"freshteam\.com", "cap": 30, "search": ["google"]},
    "workday":     {"name": "Workday (needs an account per company)", "kind": "ats", "host": r"myworkdayjobs\.com", "cap": 10,
                    "search": ["google"], "account": True},
    "icims":       {"name": "iCIMS (needs an account)", "kind": "ats", "host": r"icims\.com", "cap": 10, "search": ["google"], "account": True},
    "successfactors": {"name": "SAP SuccessFactors (needs an account)", "kind": "ats", "host": r"successfactors\.(com|eu)|jobs\.sap\.com",
                    "cap": 10, "search": ["google"], "account": True},
    "taleo":       {"name": "Oracle Taleo (needs an account)", "kind": "ats", "host": r"taleo\.net", "cap": 10, "search": ["google"], "account": True},
}

# Google search hosts for each site (the site: part of the query)
GOOGLE_HOSTS = {
    "internshala": ["internshala.com/internship/detail", "internshala.com/job/detail"], "wellfound": ["wellfound.com/jobs"],
    "unstop": ["unstop.com/internships", "unstop.com/jobs"], "cutshort": ["cutshort.io/job"],
    "glassdoor": ["glassdoor.co.in/job-listing", "glassdoor.com/job-listing"], "instahyre": ["instahyre.com/job-"],
    "iimjobs": ["iimjobs.com/j/"], "hirist": ["hirist.tech/j/"], "foundit": ["foundit.in/job/"], "shine": ["shine.com/jobs/"],
    "apna": ["apna.co/job/"], "timesjobs": ["timesjobs.com/job-detail"], "workatastartup": ["workatastartup.com/jobs"],
    "wttj": ["welcometothejungle.com/en/companies"], "builtin": ["builtin.com/job"], "dice": ["dice.com/job-detail"],
    "monster": ["monster.com/job-openings"], "simplyhired": ["simplyhired.com/job"], "hasjob": ["hasjob.co"],
    "greenhouse": ["boards.greenhouse.io", "job-boards.greenhouse.io"], "lever": ["jobs.lever.co"], "ashby": ["jobs.ashbyhq.com"],
    "workable": ["apply.workable.com"], "smartrecruiters": ["jobs.smartrecruiters.com"], "recruitee": ["recruitee.com/o"],
    "bamboohr": ["bamboohr.com/careers"], "breezy": ["breezy.hr/p"], "jazzhr": ["applytojob.com/apply"],
    "teamtailor": ["teamtailor.com/jobs"], "personio": ["jobs.personio.de", "jobs.personio.com"], "jobvite": ["jobs.jobvite.com"],
    "pinpoint": ["pinpointhq.com/postings"], "rippling": ["ats.rippling.com"], "keka": ["keka.com/careers"],
    "darwinbox": ["darwinbox.in/ms/candidate"], "zohorecruit": ["zohorecruit.com/jobs", "zohorecruit.in/jobs"],
    "freshteam": ["freshteam.com/jobs"], "workday": ["myworkdayjobs.com"], "icims": ["icims.com/jobs"],
    "successfactors": ["jobs.sap.com", "career.successfactors.com"], "taleo": ["taleo.net/careersection"],
}

_HOST_RE = [(k, re.compile(v["host"], re.I)) for k, v in SOURCES.items()]


def site_of(url: str) -> str | None:
    """Which known site a link belongs to (None = an employer's own page)."""
    from urllib.parse import urlparse
    host = urlparse(url or "").netloc.lower()
    for k, rx in _HOST_RE:
        if rx.search(host):
            return k
    return None


def portals() -> dict:
    return {k: v for k, v in SOURCES.items() if v["kind"] == "portal"}


def name(key: str) -> str:
    return SOURCES.get(key, {}).get("name", key)


def caps() -> dict:
    return {k: v["cap"] for k, v in SOURCES.items() if "cap" in v}


def connections() -> dict:
    """Accounts page entries: every portal (config.yaml `connections:` can override any of them)."""
    out = {}
    for k, v in portals().items():
        dom = re.sub(r"\\", "", v["host"].split("|")[0]).replace("(com|co\\.in|co\\.uk)", "com")
        dom = re.sub(r"\(([^|)]+)[^)]*\)", r"\1", dom)
        from urllib.parse import urlparse
        home = "https://" + urlparse(v["login"]).netloc + "/"
        out[k] = {"name": v["name"], "login": v["login"], "domain": dom, "region": v["region"],
                  "check": v.get("check") or home, "generic": not v.get("check"),
                  **({"cookie": v["cookie"]} if v.get("cookie") else {}),
                  **({"signed_in_text": v["signed_in_text"]} if v.get("signed_in_text") else {})}
    return out
