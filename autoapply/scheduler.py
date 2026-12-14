"""Runs the whole pipeline on a timer. Start with:  python -m autoapply run"""
import traceback

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler

from . import db, notify, ramp  # noqa
from .settings import TZ, env, now
from .inbox.gmail import CREDS, TOKEN, TOKENS


def safe(name):
    def deco(fn):
        def run():
            print(f"[{now():%H:%M}] {name} ...")
            try:
                print(f"[{now():%H:%M}] {name}: {fn()}")
            except Exception:
                print(f"[{now():%H:%M}] {name} FAILED\n{traceback.format_exc()}")
        run.__name__ = name
        return run
    return deco


@safe("discover+score")
def busy_applying() -> bool:
    """The agent is sending applications right now (and has jobs it may send): job search waits, so the AI keys and the
    network all go to applying. Search runs when you're not applying (or when nothing in line may go)."""
    import time as _t
    from . import extension_api as X
    if not AUTO_APPLY.get("on"):
        return False
    if X.SESSIONS or _t.time() - X.STATE.get("last_finish", 0) < 180:
        why = X.STATE.get("why") or ""
        return not ("none can go now" in why or "no jobs in line" in why) or bool(X.SESSIONS)
    return False


def idle_search():
    """Every 10 min: if you're not applying and the last search is over an hour old, search now."""
    import time as _t
    from . import db, tasks
    if busy_applying() or tasks.running("search"):
        return
    if _t.time() - float(db.get_settings().get("last_search") or 0) > 3600:
        from .web import search_everything
        tasks.submit("search", search_everything)


def discover_and_score():
    if busy_applying():
        print("  search waits: the agent is applying (it runs when you're not)")
        return {"waiting": "applying"}
    from .discovery import ats, boards, feeds
    from . import scoring
    from .discovery import companies
    return {"boards": boards.run(), "company_careers": companies.run(), "remote_boards": feeds.run(), "scoring": scoring.run()}


@safe("portals")
def portals_job():
    from .discovery import portals
    from . import scoring
    from .settings import CONFIG
    if CONFIG["apply"].get("mode", "extension") == "extension":
        # Edge mode: Internshala/Wellfound/Unstop/Cutshort are found by the grouped Google search (no second browser)
        return {"portals": "found via Google search in Edge mode", "scoring": scoring.run()}
    return {"portals": portals.run(), "scoring": scoring.run()}


@safe("check-accounts")
def check_accounts():
    from . import connections
    from .settings import CONFIG
    if CONFIG["apply"].get("mode", "extension") == "extension":
        from . import extension_api as X
        return X.request_login_check()        # your Edge logins, checked by the extension
    return connections.check()


@safe("role-search")
def find_companies():
    """Daily: search every saved role across company career pages worldwide (skips roles searched recently)."""
    from .web import search_role, watched
    return {r: search_role(r, force=False) for r in watched()}


@safe("hiring-posts")
def hiring_posts():
    from .discovery.search import hiring_posts as hp
    return hp()


def agents_discover():
    """Every ~15 min, when you're not applying: the next portal agent in the rotation mines its own openings, so each
    portal (LinkedIn, Naukri, Indeed, Internshala, Unstop, YC) fills its own queue instead of only Naukri/Indeed."""
    import time as _t
    from . import agents, tasks
    if busy_applying() or tasks.running("search") or tasks.running("agents"):
        return
    tasks.submit("agents", lambda: agents.discover_round(1))


AUTO_APPLY = {"on": True}      # the portal's Auto-apply switch (the CLI `run` keeps it on)


@safe("apply")
def _apply():
    from .apply import runner
    return runner.run()


def apply_tick():
    from .settings import CONFIG
    if AUTO_APPLY["on"] and CONFIG["apply"].get("mode", "extension") != "extension":
        _apply()


@safe("inbox")
def inbox():
    from .inbox import gmail
    return gmail.run()


@safe("daily-summary")
def summary():
    today = now().date().isoformat()
    n = db.applied_today()
    replies = db.rows("SELECT category, COUNT(*) n FROM emails WHERE received_at LIKE ? GROUP BY category", (f"{today}%",))
    needs = db.rows("SELECT COUNT(*) n FROM applications WHERE status IN ('needs_you','awaiting_approval')")[0]["n"]
    txt = (f"Day {ramp.day_number()} summary: {n}/{ramp.daily_target()} applied today. "
           f"Waiting on you: {needs}. Replies: " + (", ".join(f"{r['category']} {r['n']}" for r in replies) or "none"))
    notify.send(txt)
    return txt


@safe("career-pages")
def career_pages_job():
    from .discovery import career_pages
    from . import scoring
    return {"career_pages": career_pages.run(), "scoring": scoring.run()}


def add_jobs(s):
    s.add_job(discover_and_score, "interval", hours=4, next_run_time=now(), id="discover")
    s.add_job(idle_search, "interval", minutes=10, id="idle_search")
    s.add_job(agents_discover, "interval", minutes=15, id="agents_discover")
    s.add_job(career_pages_job, "cron", hour="9,15", minute=10, id="career_pages")
    s.add_job(apply_tick, "interval", minutes=5, id="apply")
    s.add_job(portals_job, "cron", hour="8,13,18", minute=40, id="portals")
    s.add_job(check_accounts, "cron", hour=8, minute=20, id="check_accounts")
    if env("SERPER_API_KEY"):
        s.add_job(find_companies, "cron", hour="9,21", minute=5, id="role_search")
        s.add_job(hiring_posts, "cron", hour="9,17", minute=30, id="hiring_posts")
    if CREDS.exists() or TOKEN.exists() or TOKENS.exists():
        s.add_job(inbox, "interval", minutes=10, next_run_time=now(), id="inbox")
    else:
        print("Gmail not set up yet: inbox tracking is off (README step 5).")
    s.add_job(summary, "cron", hour=21, minute=0, id="summary")
    s.add_job(lambda: db.backup(), "cron", hour=21, minute=10, id="backup")


def background():
    """For the portal: finding jobs always runs; applying waits for the Auto-apply switch."""
    from apscheduler.schedulers.background import BackgroundScheduler
    s = BackgroundScheduler(timezone=TZ, executors={"default": ThreadPoolExecutor(3)},
                            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600})
    add_jobs(s)
    s.start()
    return s


def main():
    db.init()
    s = BlockingScheduler(timezone=TZ, executors={"default": ThreadPoolExecutor(3)},
                          job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600})
    add_jobs(s)
    print(f"AutoApply running. Ramp day {ramp.day_number()}, target {ramp.daily_target()} today. Ctrl+C to stop.")
    try:
        s.start()
    except (KeyboardInterrupt, SystemExit):
        print("Stopped.")
