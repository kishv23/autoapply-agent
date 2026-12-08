"""Command line:  python -m autoapply <command>"""
import argparse
import csv
import json

from . import db, ramp
from .settings import CONFIG, DATA, load_companies, todo_answers


def cmd_init(a):
    db.init()
    (DATA / "screenshots").mkdir(parents=True, exist_ok=True)
    print(f"Database ready at {db.DB_PATH}")
    todos = todo_answers()
    if todos:
        print("Fill these in data/answers.yaml before applying:\n  - " + "\n  - ".join(todos))
    c = load_companies()
    print(f"Company boards tracked: {sum(len(v) for v in c.values())}")
    print(f"Ramp: day {ramp.day_number()}, target {ramp.daily_target()} today, approval needed: {ramp.approval_required()}")


LOGIN_PAGES = ["https://www.linkedin.com/login", "https://www.naukri.com/nlogin/login", "https://internshala.com/login",
               "https://wellfound.com/login", "https://unstop.com/auth/login", "https://cutshort.io/login"]


def cmd_login(a):
    """Sign in to every portal at once: one normal Chrome window with a tab per portal (SSO works)."""
    from . import connections
    if connections.chrome_exe() and CONFIG.get("connect_mode", "auto") != "controlled":
        print("Chrome is opening with one tab per portal. Sign in on each (SSO is fine), then CLOSE the Chrome window.")
        print(connections.connect_in_chrome(list(connections.SITES)))
        return
    from .apply.browser import Browser
    with Browser(headless=False, allow=True) as b:
        b.page.goto(LOGIN_PAGES[0])
        for url in LOGIN_PAGES[1:]:
            try:
                b.ctx.new_page().goto(url, wait_until="domcontentloaded")
            except Exception:
                pass
        input("Log in on each tab (LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort), "
              "then press Enter here to save and close...")


def cmd_discover(a):
    from .discovery import ats, boards
    if a.only in (None, "boards"):
        print("Job boards:", boards.run([a.keyword] if a.keyword else None))
    if a.only in (None, "careers"):
        print("Career pages:", ats.run())


def cmd_web(a):
    from . import web
    web.serve(port=a.port, open_browser=not a.no_browser)


def cmd_connect(a):
    from . import connections
    print(connections.connect(a.site))


def cmd_check(a):
    from . import connections
    print(connections.check([a.site] if a.site else None))


def cmd_disconnect(a):
    from . import connections
    print(connections.disconnect(a.site))


def cmd_portals(a):
    from .discovery import portals
    print(portals.run([a.site] if a.site else None))


def cmd_find_companies(a):
    from .discovery.search import find_companies
    print(find_companies([a.keyword] if a.keyword else None))


def cmd_posts(a):
    from .discovery.search import hiring_posts
    print(hiring_posts())


def cmd_score(a):
    from . import scoring
    print(scoring.run(limit=a.limit))


def cmd_apply(a):
    from .apply import runner
    print(runner.run(max_apps=a.limit, dry_run=a.dry_run or None, ignore_hours=True))


def cmd_inbox(a):
    from .inbox import gmail
    print(gmail.run())


def cmd_run(a):
    from . import scheduler
    scheduler.main()


def cmd_status(a):
    print(f"Ramp day {ramp.day_number()} | target today {ramp.daily_target()} | applied today {db.applied_today()}")
    for r in db.rows("SELECT verdict, COUNT(*) n FROM jobs GROUP BY verdict"):
        print(f"  jobs {r['verdict']}: {r['n']}")
    for r in db.rows("SELECT status, COUNT(*) n FROM applications GROUP BY status ORDER BY n DESC"):
        print(f"  applications {r['status']}: {r['n']}")


def cmd_export_leads(a):
    leads = db.rows("SELECT * FROM leads WHERE exported=0")
    path = DATA / "hiring_post_leads.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["author", "author_title", "company", "role", "post_url", "snippet", "found_at"],
                           extrasaction="ignore")
        w.writeheader(); w.writerows(leads)
    with db.conn() as c:
        c.execute("UPDATE leads SET exported=1 WHERE exported=0")
    print(f"{len(leads)} new leads -> {path} (import into your cold email / calling system)")


def main():
    p = argparse.ArgumentParser(prog="autoapply")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(f=cmd_init)
    sub.add_parser("login").set_defaults(f=cmd_login)
    d = sub.add_parser("discover"); d.add_argument("--only", choices=["boards", "careers"]); d.add_argument("--keyword")
    d.set_defaults(f=cmd_discover)
    sites = list(CONFIG.get("connections", {}))
    cn = sub.add_parser("connect"); cn.add_argument("--site", required=True, choices=sites); cn.set_defaults(f=cmd_connect)
    ck = sub.add_parser("check"); ck.add_argument("--site", choices=sites); ck.set_defaults(f=cmd_check)
    dc = sub.add_parser("disconnect"); dc.add_argument("--site", required=True, choices=sites); dc.set_defaults(f=cmd_disconnect)
    po = sub.add_parser("portals"); po.add_argument("--site"); po.set_defaults(f=cmd_portals)
    fc = sub.add_parser("find-companies"); fc.add_argument("--keyword"); fc.set_defaults(f=cmd_find_companies)
    sub.add_parser("posts").set_defaults(f=cmd_posts)
    s = sub.add_parser("score"); s.add_argument("--limit", type=int, default=200); s.set_defaults(f=cmd_score)
    ap = sub.add_parser("apply"); ap.add_argument("--limit", type=int); ap.add_argument("--dry-run", action="store_true")
    ap.set_defaults(f=cmd_apply)
    sub.add_parser("inbox").set_defaults(f=cmd_inbox)
    sub.add_parser("run").set_defaults(f=cmd_run)
    w = sub.add_parser("web"); w.add_argument("--port", type=int, default=8600); w.add_argument("--no-browser", action="store_true")
    w.set_defaults(f=cmd_web)
    sub.add_parser("status").set_defaults(f=cmd_status)
    sub.add_parser("export-leads").set_defaults(f=cmd_export_leads)
    a = p.parse_args()
    db.init()
    a.f(a)
