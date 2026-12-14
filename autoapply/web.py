"""AutoApply portal: serves web/ (HTML/CSS/JS) and a JSON API, and runs the agent in the same process.

Start:  .venv\\Scripts\\python -m autoapply web      (start.bat does this and opens the browser)
Open:   http://localhost:8600
"""
import base64
import json
import mimetypes
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, notify, ramp, tasks
from .sources import SOURCES
from .settings import CONFIG, DATA, ROOT, SCREENSHOTS, env, load_companies, now, save_companies, todo_answers

WEB = ROOT / "web"
STATE = {"scheduler": None, "bot_on": False}

# ---------------------------------------------------------------- settings the portal may change
SETTABLE = {
    "dry_run": ("apply", "dry_run", bool),
    "show_cursor": ("apply", "show_cursor", bool),
    "min_score": ("scoring", "min_score", int),
    "approval_days": ("ramp", "approval_days", int),
    "auto_sites": ("apply", "auto_sites", list),
    "daily_targets": ("ramp", "daily_targets", list),
    "working_hours": ("ramp", "working_hours", list),
    "parallel": ("apply", "parallel", int),
    "browser": ("apply", "browser", str),
    "mode": ("apply", "mode", str),
}


def apply_overrides():
    for k, v in db.get_settings().items():
        if k in SETTABLE:
            sec, key, _ = SETTABLE[k]
            CONFIG[sec][key] = v
    from . import admin
    admin.apply_saved()                                     # your Admin changes win over config.yaml
    off = set(CONFIG["apply"].get("off_sites") or [])      # a turned-off site stays off whatever a saved list says
    CONFIG["apply"]["auto_sites"] = [k for k in CONFIG["apply"]["auto_sites"] if k not in off]
    set_roles(watched(), save=False)


def watched() -> list[str]:
    from .discovery.search import watched_roles
    return watched_roles()


def set_roles(roles: list[str], save: bool = True):
    """Your 2-3 Settings keywords REPLACE the search everywhere: job boards, career pages, portals, title filter."""
    roles = [re.sub(r"\s+", " ", r).strip() for r in roles if r and len(r.strip()) >= 2][:16]
    if not roles:
        return
    CONFIG["search"]["keywords"] = list(roles)
    CONFIG["search"]["roles"] = list(roles)
    CONFIG.setdefault("portals", {})["keywords"] = list(roles)
    if save:
        db.put_setting("watch_roles", roles)
        db.put_setting("last_search", 0)          # new roles -> search again on the next Jobs visit


SEARCH_STEPS = ["Company career pages worldwide", "LinkedIn · Naukri · Indeed · Google Jobs", "Every company careers page you follow",
                "Scoring matches against your resume"]


def search_everything():
    """One button / one automatic run: every source for your roles, then scoring. Progress shows in the portal."""
    import time as _t
    from . import scoring
    from .discovery import ats, boards, feeds
    roles, out = watched(), {}
    db.put_setting("last_search", _t.time())
    if env("SERPER_API_KEY") or env("FIRECRAWL_API_KEY"):
        tasks.progress(f"Step 1/4 · {SEARCH_STEPS[0]}: {', '.join(roles)}")
        out["career_pages"] = {r: search_role(r, force=True, score=False) for r in roles}
    else:
        tasks.progress("Step 1/4 · career pages skipped (no SERPER_API_KEY)")
    tasks.progress(f"Step 2/4 · {SEARCH_STEPS[1]}")
    out["boards"] = boards.run(roles)
    tasks.progress(f"Step 3/4 · {SEARCH_STEPS[2]}")
    from .discovery import companies as _companies
    out["feeds"] = _companies.run()
    tasks.progress("Step 4/4 · remote-job boards (Remotive, Remote OK, We Work Remotely, Jobicy, Himalayas, Arbeitnow)")
    try:
        out["remote_boards"] = feeds.run(roles)
    except Exception as e:
        out["remote_boards"] = {"new": 0, "error": str(e)[:150]}
    tasks.progress(f"Scoring · {SEARCH_STEPS[3]}")
    out["scoring"] = scoring.run(limit=500)
    if env("SERPER_API_KEY") or env("FIRECRAWL_API_KEY"):
        from .discovery.search import fill_careers_pages
        out["careers_pages_found"] = fill_careers_pages()
    new = (sum(v.get("new", 0) for v in out.get("career_pages", {}).values()) + out["boards"]["new"] + sum((v or {}).get("new", 0) for v in out["feeds"].values() if isinstance(v, dict))
           + out["remote_boards"].get("new", 0))
    out["summary"] = f"{new} new jobs found, {out['scoring']['queued']} new matches for you"
    return out


def maybe_auto_search():
    """Called when you open Jobs: searches by itself if the last search is older than search.auto_refresh_minutes."""
    import time as _t
    mins = CONFIG["search"].get("auto_refresh_minutes", 180)
    from . import scheduler
    if tasks.running("search") or scheduler.busy_applying():
        return
    if _t.time() - (db.get_settings().get("last_search") or 0) > mins * 60:
        tasks.submit("search", search_everything)


def search_role(role: str, force: bool = True, score: bool = True):
    from .discovery.search import role_search
    from . import scoring
    last = db.get_settings().get("role_last", {})
    hrs = CONFIG.get("role_search", {}).get("refresh_hours", 20)
    import time as _t
    if not force and _t.time() - last.get(role.lower(), 0) < hrs * 3600:
        return {"role": role, "skipped": "searched recently"}
    out = role_search(role)
    last[role.lower()] = _t.time(); db.put_setting("role_last", last)
    if score:
        out["scoring"] = scoring.run()
    return out


def sources_view():
    """Every job site: what it is, whether the agent applies there, your login, and how many jobs it has given you."""
    found = {r["source"]: r["n"] for r in db.rows("SELECT source, COUNT(*) n FROM jobs GROUP BY source")}
    by_ats = {r["ats"]: r["n"] for r in db.rows("SELECT ats, COUNT(*) n FROM jobs GROUP BY ats")}
    sent = {r["channel"]: r["n"] for r in db.rows(
        "SELECT channel, COUNT(*) n FROM applications WHERE applied_at IS NOT NULL GROUP BY channel")}
    out = []
    for k, v in SOURCES.items():
        conn = db.connection(k) if v["kind"] == "portal" else None
        out.append({"key": k, "name": v["name"], "kind": v["kind"], "region": v.get("region", "Worldwide"), "host": v["host"],
                    "search": v["search"], "auto": k in CONFIG["apply"]["auto_sites"], "account": bool(v.get("account")),
                    "jobs": max(found.get(k, 0), by_ats.get(k, 0)), "sent": sent.get(k, 0),
                    "login": conn["status"] if conn else None})
    return out


def settings_view():
    return {k: CONFIG[sec].get(key) for k, (sec, key, _) in SETTABLE.items()} | {
        "all_sites": [k for k, v in SOURCES.items() if v["kind"] != "feed"] + ["other"],
        "keys": {"MISTRAL_API_KEY": bool(env("MISTRAL_API_KEY")), "GEMINI_API_KEY": bool(env("GEMINI_API_KEY")), "GROQ_API_KEY": bool(env("GROQ_API_KEY")),
                 "OPENAI_API_KEY": bool(env("OPENAI_API_KEY") and not env("OPENAI_API_KEY", "").endswith("...")),
                 "SERPER_API_KEY": bool(env("SERPER_API_KEY") or env("FIRECRAWL_API_KEY")),
                 "FIRECRAWL_API_KEY": bool(env("FIRECRAWL_API_KEY")),
                 "TELEGRAM_BOT_TOKEN": bool(env("TELEGRAM_BOT_TOKEN"))},
        "models": {"fast": CONFIG["llm"].get("fast", {}).get("model"), "smart": CONFIG["llm"].get("smart", {}).get("model")},
    }


# ---------------------------------------------------------------- system health
def health():
    import shutil as _sh
    import sys as _sys
    checks = []
    add = lambda name, ok, fix="": checks.append({"name": name, "ok": bool(ok), "fix": "" if ok else fix})
    add("Running inside the agent's own Python (.venv)", ".venv" in _sys.prefix or _sys.prefix != _sys.base_prefix,
        "Start AutoApply with start.bat, not another Python")
    try:
        import playwright  # noqa: F401
        from playwright._impl._driver import compute_driver_executable  # noqa: F401
        pw = True
    except Exception:
        pw = False
    add("Browser automation installed (Playwright)", pw, "Run setup.bat again")
    from .connections import chrome_exe
    from .apply.browser import channel as _ch
    add(f"{'Microsoft Edge' if _ch() == 'msedge' else 'Google Chrome'} found", chrome_exe(),
        "Install it, or switch the browser in Settings")
    add("AI key set (Mistral / Gemini / Groq / OpenAI)", env("MISTRAL_API_KEY") or env("GEMINI_API_KEY") or env("GROQ_API_KEY") or
        (env("OPENAI_API_KEY") and not env("OPENAI_API_KEY", "").endswith("...")), "Add a key in .env")
    add("Resume file present", (ROOT / CONFIG["apply"]["resume_pdf"]).exists(), "Upload it in Settings")
    add("Answers complete", not todo_answers(), "Fill the TODO lines in data/answers.yaml")
    try:
        db.put_setting("_health", db.ts()); dbok = True
    except Exception:
        dbok = False
    add("Database writable", dbok, "Pause OneDrive sync for this folder, or move it to C:\\My_Auto_Apply")
    free = _sh.disk_usage(str(DATA)).free / 1e9
    add(f"Disk space ({free:.1f} GB free)", free > 0.5, "Free up disk space")
    if CONFIG["apply"].get("mode", "extension") == "extension":
        from . import extension_api as X
        add("AutoApply extension connected in your browser", X.connected(),
            "Install it once: edge://extensions > Developer mode > Load unpacked > the 'extension' folder")
    try:
        from . import keys as _k
        for p in _k.view()["providers"]:
            if p["in_use"]:
                add(f"{p['name']}: {p['working']} of {len(p['keys'])} key(s) working", p["working"] > 0,
                    f"Add a key on the API keys page (free at {p['get']})")
    except Exception as e:
        add("API keys readable", False, str(e)[:120])
    in_onedrive = "onedrive" in str(ROOT).lower()
    checks.append({"name": "Folder outside OneDrive (avoids sync locking the database)", "ok": not in_onedrive,
                   "fix": "Recommended: move the folder to C:\\My_Auto_Apply" if in_onedrive else "", "warn_only": True})
    return checks


# ---------------------------------------------------------------- read models
APP_SQL = """SELECT a.id, a.status, a.channel, a.note, a.need, a.applied_at, a.created_at, a.updated_at, a.screenshot,
             j.id AS job_id, j.company, j.title, j.location, j.ats, j.source, j.score, j.score_reason, j.url,
             j.apply_url, j.is_remote FROM applications a JOIN jobs j ON j.id=a.job_id"""


def overview():
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) n FROM applications GROUP BY status")}
    jobs = {r["verdict"]: r["n"] for r in db.rows("SELECT verdict, COUNT(*) n FROM jobs WHERE dup_of IS NULL GROUP BY verdict")}
    jobs["matches"] = db.rows(f"""SELECT COUNT(*) n FROM jobs j LEFT JOIN applications a ON a.job_id=j.id
                                 WHERE {JOB_VIEWS['matched']}""")[0]["n"]
    caps = CONFIG["ramp"]["channel_caps"]
    sites = [{"site": s, "cap": c, "attempts": db.attempts_today(s), "applied": db.applied_today(s),
              "paused": db.site_paused(s)} for s, c in caps.items()]
    week = db.rows("""SELECT substr(applied_at,1,10) d, COUNT(*) n FROM applications
                      WHERE applied_at IS NOT NULL GROUP BY d ORDER BY d DESC LIMIT 14""")
    feed = db.rows("""SELECT e.ts, e.kind, e.detail, a.id app_id, j.company, j.title FROM events e
                      LEFT JOIN applications a ON a.id=e.application_id LEFT JOIN jobs j ON j.id=a.job_id
                      ORDER BY e.id DESC LIMIT 25""")
    replies = db.rows("SELECT category, COUNT(*) n FROM emails WHERE category!='other' GROUP BY category")
    total_applied = sum(counts.get(k, 0) for k in ("applied", "acknowledged", "assessment", "interview", "offer", "rejected"))
    return {
        "ramp": {"day": ramp.day_number(), "target": ramp.daily_target(), "applied_today": db.applied_today(),
                 "tomorrow": ramp.daily_target(_tomorrow()), "batch_day": db.get_settings().get("batch_day"),
                 "approval_required": ramp.approval_required(), "working_hours": CONFIG["ramp"]["working_hours"],
                 "in_hours": ramp.in_working_hours()},
        "counts": counts, "jobs": jobs, "sites": sites, "week": week[::-1], "feed": feed,
        "replies": {r["category"]: r["n"] for r in replies}, "total_applied": total_applied,
        "questions_pending": db.rows("SELECT COUNT(*) n FROM questions WHERE answer IS NULL AND draft IS NULL")[0]["n"],
        "todos": todo_answers(), "bot_on": STATE["bot_on"], "tasks": tasks.recent(8),
        "accounts": accounts(), "settings": settings_view(), "resume": resume_info(),
        "searching": [t["name"] for t in tasks.running() if t["name"] in ("discover", "career_pages", "portals", "score")],
        "jobs_total": sum(jobs.values()),
        "captcha": _captcha_state(), "health": health(), "roles": watched(), "extension": _ext_state(),
        "sources": {k: {"name": v["name"], "host": v["host"], "kind": v["kind"]} for k, v in SOURCES.items()},
        "keys": _keys_state(), "results": __import__("autoapply.quality", fromlist=["results"]).results(),
        "learning": db.learning_stats(), "blockers": _safe(blockers, []),
        "asks": __import__("autoapply.extension_api", fromlist=["asks_view"]).asks_view(),
    }


def _safe(fn, default):
    try:
        return fn()
    except Exception as e:
        print("  !", fn.__name__, e)
        return default


def blockers() -> list[dict]:
    """Everything that stops the agent right now, each with what YOU do about it. Shown as a red banner on every page and
    sent as a notification, so the agent never sits stuck in silence."""
    import time as _t
    from . import extension_api as X, keys
    out = []
    def add(level, title, fix, link="", key=None):
        out.append({"level": level, "title": title, "fix": fix, "link": link, "key": key or title})
    on = STATE.get("bot_on")
    # 1. AI keys
    try:
        for p in keys.view()["providers"]:
            if not p["in_use"]:
                continue
            nm = p["name"].split(" (")[0]
            for k in p["keys"]:
                if k["status"] == "invalid":
                    add("error", f"{nm} key {k['n']} (…{k['last4']}) was rejected", "It was deleted or mistyped. Re-enter it "
                        "in API keys (left menu) (or make a new one at aistudio.google.com/apikey).", "fix", f"inv-{k['kid']}")
            if p["keys"] and p["working"] == 0:
                until = min((u for k in p["keys"] for u in (k.get("out") or {}).values()), default="")
                add("error", f"All {nm} keys are out of quota", (f"They come back by themselves around {until[11:16]}. " if until else "") +
                    "To keep going now, add a key from another Google Cloud project in API keys (left menu).", "fix", "ai-out")
    except Exception:
        pass
    if not (env("GEMINI_API_KEY") or env("GROQ_API_KEY") or env("MISTRAL_API_KEY")):
        add("error", "No AI key", "Add a Gemini key in API keys (left menu).", "#/keys")
    err_at, ok_at = X.STATE.get("ai_error_at", 0), X.STATE.get("ai_ok_at", 0)
    if err_at > ok_at and _t.time() - err_at < 600 and (_t.time() - ok_at > 120):
        e = X.STATE.get("ai_error", "")
        fix = ("The key was refused: re-enter it in API keys (left menu)." if re.search(r"401|403|invalid|API key not valid", e, re.I) else
               "The AI is overloaded or over its per-minute limit. The agent waits and retries by itself; if this stays for "
               "10 minutes, add another Gemini key in API keys (left menu).")
        add("warn", "The AI isn't answering", f"{fix} (last error: {e[:120]})", "fix", "ai-busy")
    # 2. the Edge extension
    if CONFIG["apply"].get("mode", "extension") == "extension":
        seen = X.STATE.get("last_seen", 0)
        if on and _t.time() - seen > 90:
            add("error", "The Edge extension isn't connected",
                "Open Microsoft Edge (keep it open), go to edge://extensions, press Reload on AutoApply, and check its "
                "Errors button. Also turn off Sleeping tabs for this site in Edge settings.", "fix", "ext")
    # 3. nothing to do / blocked
    if on:
        from . import ramp
        queued = db.rows("SELECT COUNT(*) n FROM applications WHERE status='approved'")[0]["n"]
        if ramp.remaining_today() > 0 and not X.SESSIONS:
            why = X.STATE.get("why") or ""
            if queued == 0 and not [t for t in tasks.running() if t["name"] == "search"]:
                add("warn", "No jobs left in line", "The agent is searching for more by itself. You can also press Run now > "
                    "Find jobs.", "fix", "empty")
            elif why.startswith("pausing") and _t.time() - X.STATE.get("why_at", 0) < 180:
                add("info", "Next job in a moment", why[:120].capitalize() + ": a normal pause on job portals so your "
                    "accounts look like a person applying. Company-site jobs go in between.", "", "pause")
            elif why and "busy" not in why and _t.time() - X.STATE.get("why_at", 0) < 180:
                add("warn", "Nothing it may send right now: it needs more jobs",
                    why[:220] + ". The agent is fine; the jobs left are on sites at their daily safety limit (they go "
                    "tomorrow). Fix searches all your company job boards now for more.", "fix", "why")
        if not ramp.in_working_hours():
            add("info", "Outside working hours", "The agent starts again inside your working hours (Settings).", "#/settings")
    for s in list(X.SESSIONS.values()):
        idle, age = _t.time() - s.get("last_contact", _t.time()), _t.time() - s.get("started", _t.time())
        if idle > 60 or age > 2 * int(CONFIG["apply"].get("max_seconds_per_application", 150)):
            add("error", f"The agent looks stuck on {s['job']['company']}",
                f"No progress for {int(min(idle, age))} s. Press Fix: it is set aside (retried later) and the next job starts.",
                "fix", "stuck")
    # 4. applications that need your hand
    n = len(getattr(X, "ASKS", {}) or {})
    if n:
        add("warn", f"The agent asked you {n} question{'s' if n > 1 else ''}", "Answer in Needs you; it carries on straight after.",
            "#/queue", "asks")
    return out


def fix_agent(key: str | None = None) -> dict:
    """The banner's Fix button: does every repair the agent can do by itself, then says what (if anything) only you can do."""
    import time as _t
    from . import extension_api as X, keys, llm
    did, you = [], []
    # 1. an application that stopped moving: set it aside (retried later) so the line moves
    for s in list(X.SESSIONS.values()):
        idle = _t.time() - s.get("last_contact", _t.time())
        age = _t.time() - s.get("started", _t.time())
        if idle > 30 or age > 2 * int(CONFIG["apply"].get("max_seconds_per_application", 150)) or key == "stuck":
            X._needs(s, "set aside by Fix: it had stopped moving (it is retried later)", "stuck")
            did.append(f"Set aside the stuck application at {s['job']['company']} (it is retried later)")
    # 2. pauses that were the agent's own fault
    n = db.lift_slip_pauses()
    if n:
        did.append(f"Lifted {n} site pause(s) caused by the agent's own slips")
    # 3. AI keys: test the ones marked rejected or resting (in the background: Fix answers at once)
    def _keys_check():
      try:
          for p in keys.view()["providers"]:
              if not p["in_use"]:
                  continue
              for k in p["keys"]:
                  if k["status"] in ("invalid", "resting", "partly", "used_up"):
                      r = keys.test(k["kid"])
                      nm = p["name"].split(" (")[0]
                      if r.get("ok"):
                          tasks.log(f"[fix] {nm} key {k['n']} tested: working again")
                      elif k["status"] == "invalid":
                          you.append(f"{nm} key {k['n']} (…{k['last4']}) is rejected: re-enter it on the API keys page")
          X.STATE["ai_error_at"] = 0
          llm.AGENT["active_until"] = _t.time() + 90
      except Exception as e:
          tasks.log(f"[fix] key check failed: {str(e)[:80]}")
    tasks.submit("key_check", _keys_check)
    did.append("Re-testing your AI keys in the background")

    # 4. the batch: back on if today's batch was started and isn't finished
    from . import ramp
    if not STATE.get("bot_on") and db.get_settings().get("batch_day") == now().strftime("%Y-%m-%d") and ramp.remaining_today() > 0:
        start_bot(); did.append("Turned today's batch back on")
    # 5. nothing that may go now: find more (company boards have no daily limit), right away
    why = X._why_none()
    nothing = "none can go now" in why or "no jobs in line" in why
    if nothing:
        you.append("Nothing is broken: " + why + ". Those go out tomorrow; more jobs are needed for today")
        if not tasks.running("search") and not tasks.running("boards_now"):
            def boards_now():
                from .discovery import directory
                with db.conn() as c:                 # re-read every board that has had roles for you, now
                    c.execute("UPDATE boards SET checked_at=NULL WHERE matches > 0")
                r = directory.sweep(limit=1500, workers=8)
                scoring_run = __import__("autoapply.scoring", fromlist=["run"])
                try:
                    scoring_run.run()
                except Exception as e:
                    print("  ! scoring:", e)
                tasks.log(f"[fix] company boards re-read: {r['new_jobs']} new jobs for you")
                X.ring()
            tasks.submit("boards_now", boards_now)
            did.append("Searching all your company job boards now (no daily limit there): new matches start as soon as they're found")
        else:
            did.append("A job search is already running: new matches start as soon as they're found")
    # 6. wake the extension; if it doesn't answer, that part is yours
    X.ring()
    if CONFIG["apply"].get("mode", "extension") == "extension" and _t.time() - X.STATE.get("last_seen", 0) > 90:
        you.append("Edge isn't talking to AutoApply: open Microsoft Edge, go to edge://extensions and press Reload on "
                   "AutoApply (keep Edge open)")
    else:
        did.append("Woke the agent: the next job starts now")
    STATE["_told"] = {}
    tasks.log("[fix] " + "; ".join(did + [f"YOU: {y}" for y in you]))
    return {"ok": True, "did": did, "you": you}


def watchdog():
    """Runs every minute, like an employee checking in: wakes the extension if it should be working, and tells you (log +
    phone) about anything only you can fix, once per problem per 30 minutes."""
    import time as _t
    from . import extension_api as X
    # jobs waiting to be checked go into the line right away (a rule check: no AI unless scoring.ai_gate is on)
    if _t.time() - STATE.get("_cleaned", 0) > 600:         # every 10 min: the line re-checked against your rules
        STATE["_cleaned"] = _t.time()
        _safe(db.clean_queue, None)
    try:
        want = int(db.get_settings().get("upnext_size") or 50)
        if STATE.get("bot_on") and _t.time() - STATE.get("_refill", 0) > 900 and not tasks.running("search") \
                and not tasks.running("boards_now"):
            from . import admin, scheduler
            ready = admin.up_next(5)["total"]
            if ready < want:
                STATE["_refill"] = _t.time()
                if scheduler.busy_applying():          # while applying: only the light company-board sweep (no AI, no portals)
                    def boards_now():
                        from .discovery import directory
                        r = directory.sweep(limit=400, workers=4)
                        tasks.log(f"[search agent] Up next had {ready} of {want}: {r.get('new_jobs', 0)} new jobs from company boards")
                    tasks.submit("boards_now", boards_now)
                else:
                    tasks.log(f"[search agent] Up next has {ready} of {want}: searching for more")
                    tasks.submit("search", search_everything)
    except Exception as e:
        print("  ! refill:", e)
    waiting = db.rows("SELECT COUNT(*) n FROM jobs WHERE verdict='new' AND dup_of IS NULL")[0]["n"]
    if waiting and not tasks.running("score_now"):
        def score_now():
            from . import scoring
            r = scoring.run(limit=30 if CONFIG["scoring"].get("ai_gate") else 3000)
            if r.get("queued"):
                tasks.log(f"[agent] {r['queued']} more jobs in line (checked {r['queued'] + r['rejected']} waiting jobs)")
                X.ring()
        tasks.submit("score_now", score_now)
    if STATE.get("bot_on") and not X.SESSIONS:
        X.ring()
    seen = STATE.setdefault("_told", {})
    for b in blockers():
        if b["level"] == "error" and _t.time() - seen.get(b["key"], 0) > 1800:
            seen[b["key"]] = _t.time()
            tasks.log(f"[needs you] {b['title']}: {b['fix']}")
            try:
                notify.send(f"AutoApply needs you: {b['title']}. {b['fix']}")
            except Exception:
                pass


def _keys_state():
    try:
        from . import keys
        v = keys.view()
        return {"unseen": v["unseen"], "alerts": [a for a in v["alerts"] if not a.get("seen")][:3],
                "low": [p["name"] for p in v["providers"] if p["in_use"] and p["working"] == 0],
                "summary": {p["env"]: p["working"] for p in v["providers"]}}
    except Exception as e:
        return {"unseen": 0, "alerts": [], "low": [], "error": str(e)[:120]}


def _ext_state():
    import time as _t
    from . import extension_api as X, ramp, scheduler
    def card(c):
        return {"company": c["job"]["company"], "title": c["job"]["title"], "step": c["step"],
                "max_steps": CONFIG["apply"].get("max_steps", 30), "stage": c.get("stage"), "pct": c.get("pct", 0),
                "log": c.get("log", [])[-8:][::-1], "host": c.get("host"), "url": c.get("url"), "filled": c.get("filled", 0),
                "secs": int(_t.time() - c.get("started", _t.time())), "app_id": c["app_id"], "agent": c.get("agent", "Agent"),
                "lane": c.get("lane", "careers"), "waiting_for_you": c.get("ask") in X.ASKS, "roles": c.get("roles", {})}
    agents = sorted((card(c) for c in X.SESSIONS.values()), key=lambda a: (a["lane"] != "portal", a["agent"]))
    cur = next(iter(X.SESSIONS.values()), None)
    queued = db.rows("SELECT COUNT(*) n FROM applications WHERE status='approved'")[0]["n"]
    nxt = db.rows("""SELECT j.company, j.title, a.channel FROM applications a JOIN jobs j ON j.id=a.job_id
                     WHERE a.status='approved' ORDER BY COALESCE(j.score,0) DESC, a.id LIMIT 4""")
    sent, target = db.applied_today(), ramp.daily_target()
    if cur:
        idle = None
    elif CONFIG["apply"].get("mode", "extension") != "extension":
        idle = "Applying with the agent's own browser window (Settings)"
    elif not X.connected():
        idle = "Extension not connected: keep Edge open (edge://extensions > AutoApply agent > Reload)"
    elif not scheduler.AUTO_APPLY["on"] and not X.STATE["priority"]:
        idle = "Not running: press \"Apply to today's jobs\" (top right), or click Apply on a job"
    elif not queued and not X.STATE["priority"]:
        idle = "Nothing in line: new matches are added as the search finds them"
    elif ramp.remaining_today() <= 0 and not X.STATE["priority"]:
        idle = f"Today's limit reached ({sent} of {target} sent). It continues tomorrow"
    else:
        paused = [r["site"] for r in db.rows("SELECT site FROM site_state WHERE paused_until > ?", (db.ts(),))]
        chans = {r["channel"] for r in db.rows("SELECT DISTINCT channel FROM applications WHERE status='approved'")}
        if chans and chans <= set(paused):
            idle = "Waiting: every site with queued jobs is paused until tomorrow (" + ", ".join(sorted(chans)) + ")"
        else:
            lo, hi = CONFIG["ramp"]["delay_seconds"]
            wait = max(0, int(lo - (_t.time() - X.STATE["last_finish"])))
            idle = f"Next application starts in about {wait + 30}s" if wait else "Starting the next application within 30s"
    return {"mode": CONFIG["apply"].get("mode", "extension"), "connected": X.connected(), "version": X.STATE["version"],
            "current": {"company": cur["job"]["company"], "title": cur["job"]["title"], "step": cur["step"],
                        "max_steps": CONFIG["apply"].get("max_steps", 30), "stage": cur.get("stage"), "pct": cur.get("pct", 0),
                        "log": cur.get("log", [])[-8:][::-1], "host": cur.get("host"), "url": cur.get("url"),
                        "filled": cur.get("filled", 0), "secs": int(_t.time() - cur.get("started", _t.time())),
                        "app_id": cur["app_id"], "roles": cur.get("roles", {})} if cur else None,
            "agents": agents, "team": X.team(),
            "idle": idle, "priority": len(X.STATE["priority"]), "queued": queued, "next": nxt,
            "today": {"sent": sent, "target": target}, "recent": X.STATE["recent"][:6], "batch": _batch(sent, target, queued),
            "questions": {"waiting": db.rows("SELECT COUNT(*) n FROM questions WHERE answer IS NULL AND draft IS NULL")[0]["n"],
                          "drafted": db.rows("SELECT COUNT(*) n FROM questions WHERE answer IS NULL AND draft IS NOT NULL")[0]["n"]}}


def _batch(sent: int, target: int, queued: int) -> dict:
    """Today's batch for the big progress bar: sent / target, pace over the last hour, minutes left."""
    from datetime import timedelta
    from . import extension_api as X
    hour_ago = (now() - timedelta(hours=1)).isoformat()
    per_hour = db.rows("SELECT COUNT(*) n FROM applications WHERE applied_at >= ? AND note LIKE 'sent by agent%'", (hour_ago,))[0]["n"]
    left = max(0, target - sent)
    if per_hour >= 3:
        eta = round(60 * left / per_hour)
    else:                                         # no pace yet: careers-page forms in parallel, portal forms one by one, paced
        from .sources import SOURCES
        t = X.team()
        chans = [r["channel"] for r in db.rows("""SELECT a.channel FROM applications a JOIN jobs j ON j.id=a.job_id
                                                  WHERE a.status='approved' ORDER BY COALESCE(j.score,0) DESC LIMIT ?""", (left,))]
        n_portal = sum(SOURCES.get(c, {}).get("kind") == "portal" for c in chans)
        n_careers = max(0, left - n_portal)
        d = CONFIG["ramp"].get("delay_seconds") or [5, 20]; slow = CONFIG["ramp"].get("slow_sites_delay") or [60, 180]
        careers_s = n_careers * (60 + sum(d) / 2) / max(1, t.get("careers", 1))
        portal_s = n_portal * (60 + sum(slow) / 2) / max(1, t.get("portal", 1))
        eta = round(max(careers_s, portal_s) / 60)
    return {"sent": sent, "target": target, "left": left, "per_hour": per_hour, "eta_min": eta if left else 0,
            "short_of_jobs": max(0, left - queued)}


def _captcha_state():
    from .apply.agent import CAPTCHA_STATE
    import time as _t
    if not CAPTCHA_STATE:
        return None
    return {**{k: CAPTCHA_STATE.get(k) for k in ("company", "title")},
            "seconds_left": max(0, int(CAPTCHA_STATE.get("until", 0) - _t.time()))}


def accounts():
    from .inbox import gmail as G
    out = [{"key": k, "name": c["name"], "region": c.get("region", ""), "checkable": bool(c.get("check")),
            "login_url": c.get("login"), **db.connection(k)} for k, c in CONFIG.get("connections", {}).items()]
    try:
        have = G.connected()
    except Exception:
        have = []
    for email in sorted(set(G.wanted()) | set(have), key=lambda e: (e not in G.wanted(), e)):
        n = db.rows("SELECT COUNT(*) n FROM emails WHERE account=? AND category!='other'", (email,))[0]["n"]
        out.append({"key": "gmail", "email": email, "name": f"Gmail · {email}",
                    "status": "connected" if email in have else ("not_connected" if G.CREDS.exists() else "setup_needed"),
                    "detail": f"replies and sent job emails tracked · {n} so far" if email in have else
                              ("click Connect and sign in to this account" if G.CREDS.exists() else "needs a one-time Google Cloud setup"),
                    "checked_at": None})
    return out


def applications(q):
    where, args = ["1=1"], []
    if q.get("status"):
        sts = q["status"].split(",")
        where.append(f"a.status IN ({','.join('?' * len(sts))})"); args += sts
    if q.get("q"):
        where.append("(j.company LIKE ? OR j.title LIKE ?)"); args += [f"%{q['q']}%"] * 2
    if q.get("site"):
        where.append("a.channel=?"); args.append(q["site"])
    lim = min(int(q.get("limit", 300)), 2000)
    return db.rows(f"{APP_SQL} WHERE {' AND '.join(where)} ORDER BY a.updated_at DESC, a.id DESC LIMIT {lim}", tuple(args))


def application(app_id):
    r = db.rows(f"{APP_SQL} WHERE a.id=?", (app_id,))
    if not r:
        return None
    a = r[0]
    full = db.rows("SELECT answers FROM applications WHERE id=?", (app_id,))[0]["answers"]
    a["answers"] = json.loads(full) if full else []
    a["events"] = db.rows("SELECT ts, kind, detail FROM events WHERE application_id=? ORDER BY id", (app_id,))
    a["emails"] = db.rows("SELECT received_at, category, subject, summary, from_addr FROM emails WHERE application_id=? "
                          "ORDER BY received_at", (app_id,))
    a["description"] = db.rows("SELECT description FROM jobs WHERE id=?", (a["job_id"],))[0]["description"][:6000]
    a["screenshot_url"] = f"/shots/{Path(a['screenshot']).name}" if a.get("screenshot") else None
    cs = db.rows("SELECT careers_url FROM company_sites WHERE ckey=?", (db.norm(a["company"] or ""),))
    a["careers_url"] = cs[0]["careers_url"] if cs else None
    return a


JOB_VIEWS = {     # every view hides copies of the same opening (jobs.dup_of)
    "matched": "j.dup_of IS NULL AND j.verdict='queued' AND (a.status IS NULL OR a.status IN ('awaiting_approval','approved','needs_you'))",
    "inline": "j.dup_of IS NULL AND a.status='approved'",
    "new": "j.dup_of IS NULL AND j.verdict='new'",
    "applied": "a.status IN ('applied','acknowledged','assessment','interview','offer','rejected')",
    "rejected": "j.dup_of IS NULL AND j.verdict='rejected' AND a.id IS NULL",
    "all": "j.dup_of IS NULL",
}


SENT = "('applied','acknowledged','assessment','interview','offer','rejected')"


def insights() -> dict:
    """The numbers behind the Sent tracker charts: per day, per portal (which converts best), the funnel, role
    families, hour of day, and how the agent itself is doing."""
    from collections import Counter, defaultdict
    from datetime import timedelta
    from .filters import family_of
    from .quality import SENT
    today = now().date()
    q = ",".join("?" * len(SENT))
    sent = db.rows(f"""SELECT a.id, a.status, a.channel, a.applied_at, a.note, j.title, j.source,
        (SELECT GROUP_CONCAT(e.category) FROM emails e WHERE e.application_id=a.id AND e.direction='in') cats,
        (SELECT MIN(e.received_at) FROM emails e WHERE e.application_id=a.id AND e.direction='in' AND e.category!='other') first_reply
        FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status IN ({q}) AND a.applied_at IS NOT NULL""", SENT)
    def outcome(r):
        c = set((r["cats"] or "").split(",")) | {r["status"]}
        return {"replied": bool(c & {"acknowledged", "rejected", "assessment", "interview", "offer"}),
                "ack": "acknowledged" in c, "rej": "rejected" in c, "pos": bool(c & {"assessment", "interview", "offer"}),
                "offer": "offer" in c}
    # per day (14 days), agent vs you
    days = []
    for i in range(13, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        rs = [r for r in sent if (r["applied_at"] or "").startswith(d)]
        you = sum(1 for r in rs if (r["note"] or "").startswith("applied by you") or r["source"] == "your_email")
        days.append({"d": d, "agent": len(rs) - you, "you": you,
                     "target": ramp.daily_target(today - timedelta(days=i)) if hasattr(ramp, "daily_target") else None})
    while len(days) > 7 and not days[0]["agent"] and not days[0]["you"]:     # start at your first day
        days.pop(0)
    # per portal
    port = defaultdict(lambda: {"sent": 0, "replied": 0, "ack": 0, "rej": 0, "pos": 0, "offer": 0, "reply_days": []})
    fam = defaultdict(lambda: {"sent": 0, "replied": 0, "pos": 0})
    hours = defaultdict(lambda: {"sent": 0, "replied": 0})
    for r in sent:
        o, p = outcome(r), port[r["channel"] or "other"]
        p["sent"] += 1
        for k in ("replied", "ack", "rej", "pos", "offer"):
            p[k] += o[k]
        if r["first_reply"] and r["applied_at"]:
            try:
                from datetime import datetime as _dt
                gap = (_dt.fromisoformat(r["first_reply"][:19]) - _dt.fromisoformat(r["applied_at"][:19])).total_seconds() / 86400
                if gap >= 0:                         # a reply dated before the send = you applied yourself earlier
                    p["reply_days"].append(gap)
            except Exception:
                pass
        f = fam[family_of(r["title"]) or "Other"]; f["sent"] += 1; f["replied"] += o["replied"]; f["pos"] += o["pos"]
        h = hours[int((r["applied_at"] or "T00")[11:13] or 0)]; h["sent"] += 1; h["replied"] += o["replied"]
    portals = []
    for k, p in port.items():
        rd = p.pop("reply_days")
        portals.append({"site": k, **p, "reply_rate": round(100 * p["replied"] / p["sent"], 1) if p["sent"] else 0,
                        "interview_rate": round(100 * p["pos"] / p["sent"], 1) if p["sent"] else 0,
                        "days_to_reply": round(sum(rd) / len(rd), 1) if rd else None})
    portals.sort(key=lambda x: (-x["interview_rate"], -x["reply_rate"], -x["sent"]))
    # funnel
    jobs = {r["verdict"]: r["n"] for r in db.rows("SELECT verdict, COUNT(*) n FROM jobs WHERE dup_of IS NULL GROUP BY verdict")}
    tot = Counter()
    for r in sent:
        for k, v in outcome(r).items():
            tot[k] += v
    funnel = [("Found", sum(jobs.values())), ("Matched your roles", jobs.get("queued", 0)), ("Sent", len(sent)),
              ("Any reply", tot["replied"]), ("Test / interview", tot["pos"]), ("Offer", tot["offer"])]
    # the agent itself (last 7 days)
    since = (today - timedelta(days=7)).isoformat()
    att = db.rows("SELECT COUNT(DISTINCT application_id) n FROM events WHERE kind='attempt' AND ts >= ?", (since,))[0]["n"]
    ok = sum(1 for r in sent if (r["applied_at"] or "") >= since and not (r["note"] or "").startswith("applied by you"))
    stuck = db.rows("""SELECT detail FROM events WHERE kind='status' AND ts >= ? AND (detail LIKE 'needs_you:%' OR detail LIKE 'skipped:%')""", (since,))
    def reason(t):
        t = re.sub(r"^\w+: ", "", t or "").lower()
        for k, lab in [("sign in", "site wants you to sign in"), ("captcha", "CAPTCHA"), ("closed", "job closed"),
                       ("weak fit", "weak fit (Prepper)"), ("took over", "form took too long"), ("stopped changing", "page stopped changing"),
                       ("couldn't find a way", "no Apply button found"), ("lost the application", "tab lost"),
                       ("pays about", "pay below your floor"), ("question", "a question only you can answer"),
                       ("same job", "duplicate"), ("only on", "find-only site (WWR)"), ("by you", "skipped / removed by you"),
                       ("turned off", "site turned off (Shine)"), ("already applied to", "2-per-company limit"),
                       ("expired", "job closed"), ("password", "site wants you to sign in"), ("questions tab", "a question only you can answer"),
                       ("ai unavailable", "AI busy"), ("error", "agent error"), ("posted over", "old posting"), ("tab was closed", "tab lost"),
                       ("hidden goog", "bad link")]:
            if k in t:
                return lab
        return "other"
    secs = [r["secs"] for r in X_recent() if r.get("secs")]
    agent = {"attempted": att, "sent": ok, "success_rate": round(100 * ok / att) if att else None,
             "avg_secs": round(sum(secs) / len(secs)) if secs else None,
             "reasons": Counter(reason(r["detail"]) for r in stuck).most_common(8)}
    week0 = today - timedelta(days=today.weekday())
    wk = [r for r in sent if (r["applied_at"] or "") >= week0.isoformat()]
    goal = int((CONFIG.get("quality") or {}).get("interviews_per_week", 21))
    streak = 0
    for d in reversed(days[:-1]):
        if d["target"] and d["agent"] + d["you"] >= d["target"]:
            streak += 1
        else:
            break
    return {"days": days, "portals": portals, "funnel": funnel, "families": [{"family": k, **v} for k, v in
            sorted(fam.items(), key=lambda kv: -kv[1]["sent"])], "hours": [{"h": h, **hours[h]} for h in range(24)],
            "agent": agent, "week": {"sent": len(wk), "interviews": sum(outcome(r)["pos"] for r in wk), "goal": goal,
                                     "streak": streak}}


def X_recent():
    from . import extension_api as X
    return X.STATE.get("recent") or []


def tracker(q):
    """Everything you've sent: counts (today / week / all) by source + the list with proof."""
    from datetime import timedelta
    from .settings import now as _now
    today = _now().date()
    day = q.get("day") or ""
    week0 = (today - timedelta(days=today.weekday())).isoformat()
    where = f"a.status IN {SENT} AND a.applied_at IS NOT NULL"
    cnt = lambda extra="", args=(): db.rows(f"SELECT COUNT(*) n FROM applications a WHERE {where} {extra}", args)[0]["n"]
    by_src = db.rows(f"""SELECT a.channel, COUNT(*) n FROM applications a WHERE {where} AND a.applied_at LIKE ?
                         GROUP BY a.channel ORDER BY n DESC""", (f"{day or today.isoformat()}%",))
    days = db.rows(f"""SELECT substr(a.applied_at,1,10) d, COUNT(*) n,
                       SUM(CASE WHEN a.note LIKE 'applied by you%' THEN 1 ELSE 0 END) by_you
                       FROM applications a WHERE {where} GROUP BY d ORDER BY d DESC LIMIT 30""")
    rows = db.rows(f"""SELECT a.id, a.applied_at, a.status, a.channel, a.note, a.screenshot, j.company, j.title, j.location,
                       j.url, j.apply_url, j.source FROM applications a JOIN jobs j ON j.id=a.job_id
                       WHERE {where} {"AND a.applied_at LIKE ?" if day else ""} ORDER BY a.applied_at DESC LIMIT 1000""",
                   (f"{day}%",) if day else ())
    for r in rows:
        note = r["note"] or ""
        r["by"] = "you" if note.startswith("applied by you") or r["source"] == "your_email" else "agent"
        m = re.search(r"(confirmed by email to|emailed \S+ from) (\S+@\S+)", note)
        r["via"] = (f"email to {m.group(2)}" if m.group(1).startswith("confirmed") else f"you emailed from {m.group(2)}") if m else \
            ("I applied button" if note.startswith("applied by you") else "")
        mail = db.rows("SELECT account FROM emails WHERE application_id=? AND account IS NOT NULL ORDER BY received_at LIMIT 1", (r["id"],))
        r["inbox"] = mail[0]["account"] if mail else (m.group(2) if m else "")
        m = re.search(r'confirmation: "(.*)"', r["note"] or "")
        r["proof"] = m.group(1) if m else ""
        r["screenshot_url"] = f"/shots/{Path(r['screenshot']).name}" if r.get("screenshot") else None
        rep = (db.rows("""SELECT category, subject, from_addr, account, gmail_id, received_at FROM emails
                          WHERE application_id=? AND direction='in' ORDER BY received_at DESC LIMIT 1""", (r["id"],)) or [None])[0]
        if rep and rep.get("gmail_id") and rep.get("account"):
            rep["gmail_url"] = f"https://mail.google.com/mail/u/{rep['account']}/#all/{rep['gmail_id']}"
        r["reply"] = rep
    return {"today": cnt("AND a.applied_at LIKE ?", (f"{today.isoformat()}%",)), "week": cnt("AND a.applied_at >= ?", (week0,)),
            "all": cnt(), "by_source": by_src, "days": days, "rows": rows, "day": day,
            "attempts_today": db.rows("SELECT COUNT(*) n FROM events WHERE kind='attempt' AND ts LIKE ?",
                                      (f"{today.isoformat()}%",))[0]["n"]}


def jobs_list(q):
    if q.get("auto") == "1":
        maybe_auto_search()
    view = q.get("view") or q.get("verdict") or "matched"
    view = {"queued": "matched"}.get(view, view)
    where, args = [JOB_VIEWS.get(view, "1=1")], []
    if q.get("q"):
        where.append("(j.company LIKE ? OR j.title LIKE ? OR j.location LIKE ?)"); args += [f"%{q['q']}%"] * 3
    if q.get("source") == "careers":           # every job on a company's own careers page
        kinds = [k for k, v in SOURCES.items() if v["kind"] == "ats"]
        where.append(f"(j.ats IN ({','.join('?' * len(kinds))}) OR j.source='career_page')"); args.extend(kinds)
    elif q.get("source"):
        where.append("j.source=?"); args.append(q["source"])
    if q.get("remote") == "1":
        where.append("(j.is_remote=1 OR j.location LIKE '%remote%')")
    order = "j.score DESC, j.id DESC" if view == "matched" else "j.id DESC"
    rows = db.rows(f"""SELECT j.id, j.found_at, j.posted_at, j.verdict, j.score, j.company, j.title, j.location, j.is_remote,
                       j.source, j.ats, j.score_reason, j.url, j.apply_url, a.id AS app_id, a.status AS app_status, a.note AS app_note
                       FROM jobs j LEFT JOIN applications a ON a.job_id=j.id
                       WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 600""", tuple(args))
    sites = {r["ckey"]: r["careers_url"] for r in db.rows("SELECT ckey, careers_url FROM company_sites")}
    for r in rows:
        r["careers_url"] = sites.get(db.norm(r["company"] or ""))
    counts = {k: db.rows(f"SELECT COUNT(*) n FROM jobs j LEFT JOIN applications a ON a.job_id=j.id WHERE {w}")[0]["n"]
              for k, w in JOB_VIEWS.items()}
    sources = [r["source"] for r in db.rows("SELECT DISTINCT source FROM jobs WHERE source IS NOT NULL ORDER BY source")]
    import time as _t
    return {"jobs": rows, "counts": counts, "sources": sources, "view": view, "roles": watched(),
            "last_search": db.get_settings().get("last_search") or 0, "now": _t.time(),
            "searching": [t["name"] for t in tasks.running() if t["name"] in ("search", "discover", "career_pages", "portals", "score")
                          or t["name"].startswith("role-")]}


# ---------------------------------------------------------------- resume (asked once, then reused)
def resume_info():
    f = ROOT / CONFIG["apply"]["resume_pdf"]
    st = db.get_settings()
    return {"exists": f.exists(), "name": st.get("resume_name") or (f.name if f.exists() else None),
            "uploaded_at": st.get("resume_at"), "size_kb": round(f.stat().st_size / 1024) if f.exists() else 0,
            "confirmed": bool(st.get("resume_confirmed"))}


def save_resume(body):
    data = base64.b64decode(body.get("data_b64") or "", validate=False)
    if not data.startswith(b"%PDF"):
        raise ValueError("please upload a PDF file")
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("resume is larger than 8 MB")
    f = ROOT / CONFIG["apply"]["resume_pdf"]
    if f.exists():
        f.replace(f.with_name("resume.previous.pdf"))
    f.write_bytes(data)
    db.put_setting("resume_name", (body.get("name") or "resume.pdf")[:120])
    db.put_setting("resume_at", db.ts())
    db.put_setting("resume_confirmed", True)
    from . import profile
    tasks.submit("update-profile", profile.rebuild)
    tasks.log("New resume saved: every application from now on uses it. Updating your profile facts from it...")
    return resume_info()


def run_apply_now(body):
    """Run now > Apply. Edge mode: the next queued jobs go to the extension (opens them in your Edge)."""
    from .apply import runner
    if CONFIG["apply"].get("mode", "extension") != "extension":
        return runner.run(max_apps=body.get("limit"), dry_run=bool(body.get("dry_run")), ignore_hours=True)
    from . import extension_api as X
    if body.get("dry_run"):
        return {"note": "Test runs aren't available in Edge mode: the extension applies for real. Use Apply on one job to watch it."}
    ids = [j["app_id"] for j in runner._due(limit=int(body.get("limit") or 5))]
    for i in ids:
        X.prioritize(i)
    return {"queued_for_edge": len(ids), "extension_connected": X.connected(),
            "note": "They open one by one in your Edge" if X.connected() else "Open Edge with the AutoApply extension so they can go out"}


def apply_job(job_id: int, body):
    if not resume_info()["confirmed"]:
        return {"need_resume": True, "resume": resume_info()}
    from .ats_detect import channel_for
    from .apply import runner
    j = db.rows("SELECT id, ats FROM jobs WHERE id=?", (job_id,))
    if not j:
        return None
    app = db.rows("SELECT id, status FROM applications WHERE job_id=?", (job_id,))
    if app and app[0]["status"] in ("applied", "acknowledged", "assessment", "interview", "offer", "rejected"):
        raise ValueError("already applied to this job")
    if app:
        app_id = app[0]["id"]
        db.set_status(app_id, "approved", "you clicked Apply", force=True)
    else:
        with db.conn() as c:
            c.execute("""INSERT INTO applications (job_id, channel, status, note, created_at, updated_at)
                         VALUES (?,?,?,?,?,?)""", (job_id, channel_for(j[0]["ats"]), "approved", "you clicked Apply", db.ts(), db.ts()))
        app_id = db.rows("SELECT id FROM applications WHERE job_id=?", (job_id,))[0]["id"]
    if j[0]["ats"] not in CONFIG["apply"]["auto_sites"]:
        db.set_status(app_id, "needs_you", f"{j[0]['ats']} isn't auto-applied (Settings): open it and apply by hand", force=True,
                      need="manual")
        return {"ok": True, "application_id": app_id, "manual": True}
    if CONFIG["apply"].get("mode", "extension") == "extension":
        from . import extension_api as X
        X.prioritize(app_id)
        return {"ok": True, "application_id": app_id, "via": "extension", "extension_connected": X.connected()}
    tasks.submit(f"apply-{app_id}", runner.run, only_ids=[app_id], dry_run=bool(body.get("dry_run")), unique=False)
    return {"ok": True, "application_id": app_id}


# ---------------------------------------------------------------- actions
def start_bot():
    from . import scheduler
    from .apply import runner
    scheduler.AUTO_APPLY["on"] = True; STATE["bot_on"] = True; db.put_setting("bot_on", True)
    if CONFIG["apply"].get("mode", "extension") != "extension":
        tasks.submit("apply", runner.run, ignore_hours=True)  # agent window: start right away
    # extension mode: the extension picks up work within ~30 seconds
    h = CONFIG["ramp"]["working_hours"]
    tasks.log("Auto-apply ON: matching jobs are applied to automatically (within today's limits, "
              + ("any time" if list(h) == [0, 24] else f"{h[0]}:00-{h[1]}:00") + ").")


def _drop_off_sites():
    """Jobs already in line from a site you turned off are taken out (kept in Jobs with a note)."""
    from .settings import off_site
    n = 0
    for r in db.rows("""SELECT a.id, a.channel, j.source, j.ats, j.url, j.apply_url FROM applications a JOIN jobs j ON j.id=a.job_id
                        WHERE a.status IN ('approved','awaiting_approval','needs_you')"""):
        k = off_site(r)
        if k:
            db.set_status(r["id"], "skipped", f"{k} is turned off (Settings): not applied", force=True); n += 1
    if n:
        tasks.log(f"Took {n} job(s) out of the line: their site is turned off")


def start_batch():
    """The one button: apply to today's remaining limit in one go. Every match is approved, the agent team starts, a job
    with a hurdle (question, CAPTCHA, login) is set aside in Needs you and the next one goes, and it stops by itself when
    today's number is reached. Tomorrow you press it again for tomorrow's (bigger) number."""
    from . import ramp
    left = ramp.remaining_today()
    if left <= 0:
        return {"ok": False, "left": 0, "msg": f"Today's {ramp.daily_target()} are already sent. Tomorrow: {ramp.daily_target(_tomorrow())}."}
    ids = [r["id"] for r in db.rows(f"""SELECT a.id FROM jobs j JOIN applications a ON a.job_id=j.id WHERE {JOB_VIEWS['matched']}
                                        AND a.status IN ('awaiting_approval')""")]
    for i in ids:
        db.set_status(i, "approved", "approved by you (today's batch)", force=True)
    db.put_setting("batch_day", now().strftime("%Y-%m-%d"))
    db.lift_slip_pauses()
    start_bot()
    from . import extension_api as X
    X.ring()                                                    # the extension starts the first job this second
    queued = db.rows("SELECT COUNT(*) n FROM applications WHERE status='approved'")[0]["n"]
    tasks.log(f"Today's batch started: {left} applications to send ({queued} jobs in line; more are searched as it goes).")
    if queued == 0:                                   # only when there's nothing at all to send; otherwise apply first
        tasks.submit("search", lambda: search_everything(), )
    return {"ok": True, "left": left, "queued": queued}


def _tomorrow():
    from datetime import timedelta
    return (now() + timedelta(days=1)).date()


def batch_watch():
    """Called every ~30 s: today's batch stops itself when today's number is sent; a new day waits for your press."""
    from . import ramp
    st = db.get_settings()
    if not STATE.get("bot_on") or not st.get("batch_day"):
        return
    if st["batch_day"] != now().strftime("%Y-%m-%d") or ramp.remaining_today() <= 0:
        done = st["batch_day"] == now().strftime("%Y-%m-%d")
        stop_bot()
        tasks.log(f"Today's batch is done: {db.applied_today()} sent. Tomorrow's batch: {ramp.daily_target(_tomorrow())}."
                  if done else "New day: press 'Apply to today's jobs' to start today's batch.")


def stop_bot():
    from . import scheduler
    scheduler.AUTO_APPLY["on"] = False; STATE["bot_on"] = False; db.put_setting("bot_on", False)
    tasks.log("Auto-apply OFF: jobs keep appearing in Jobs; nothing is sent unless you click Apply.")


def run_action(name, body):
    from . import connections, scoring
    from .apply import runner
    from .discovery import ats, boards, career_pages
    acts = {
        "discover": search_everything,
        "search": search_everything,          # Jobs page "Refresh now" (same task as the automatic search)
        "career_pages": lambda: {"career_pages": career_pages.run(), "scoring": scoring.run()},
        "portals": lambda: __import__("autoapply.scheduler", fromlist=["portals_job"]).portals_job(),
        "score": lambda: scoring.run(),
        "apply": lambda: run_apply_now(body),
        "inbox": lambda: __import__("autoapply.inbox.gmail", fromlist=["run"]).run(),
        "role_search": search_everything,
        "find_companies": lambda: __import__("autoapply.discovery.search", fromlist=["find_companies"]).find_companies(),
        "posts": lambda: __import__("autoapply.discovery.search", fromlist=["hiring_posts"]).hiring_posts(),
        "check_accounts": lambda: __import__("autoapply.scheduler", fromlist=["check_accounts"]).check_accounts(),
        "grow_directory": lambda: (__import__("autoapply.discovery.directory", fromlist=["harvest"]).harvest(pages_per_system=5),
                                   __import__("autoapply.discovery.directory", fromlist=["sweep"]).sweep()),
    }
    if name not in acts:
        raise KeyError(name)
    task_name = "search" if acts[name] is search_everything else name   # one search at a time, whichever button started it
    return tasks.submit(task_name, acts[name])


def post(path, body):
    from . import connections
    from .discovery import career_pages
    m = re.fullmatch(r"/api/ext/watch/(\d+)", path)
    if m:                                       # "Watch the agent" (before the extension's own routes below)
        from . import extension_api as X
        return X.watch(int(m.group(1)))
    if path.startswith("/api/ext/"):
        from . import extension_api as X
        fn = {"hello": X.hello, "next": X.next_job, "step": X.step, "finish": X.finish, "logins": X.logins,
              "parked": X.parked, "wait": X.wait}.get(path.rsplit("/", 1)[1])
        if not fn:
            raise KeyError(path)
        return fn(body)
    m = re.fullmatch(r"/api/accounts/(\w+)/(connect|check|disconnect)", path)
    if m:
        site, act = m.groups()
        if site not in CONFIG.get("connections", {}):
            if site == "gmail" and act == "connect":
                from .inbox import gmail as G
                email = (body.get("email") or "").strip().lower() or None
                def go():
                    got = G.connect(email)
                    G.run_one(got)
                    return {"connected": got}
                return tasks.submit(f"gmail-connect", go)
            raise KeyError(site)
        if CONFIG["apply"].get("mode", "extension") == "extension":
            from . import extension_api as X
            if act == "connect":      # sign in in a normal tab of YOUR Edge; the extension confirms it
                if CONFIG["connections"][site].get("check"):
                    X.request_login_check([site]); db.set_connection(site, "connecting", "sign in in the new Edge tab; checked automatically")
                return {"ok": True, "open": X.login_url(site)}
            if act == "check":
                return X.request_login_check([site])
            db.set_connection(site, "not_connected", "sign out of the site in Edge to fully disconnect")
            return {"ok": True}
        if act == "connect":
            db.set_connection(site, "connecting", "opening Chrome...")
            return tasks.submit(f"connect-{site}", connections.connect, site)
        if act == "check":
            db.set_connection(site, "checking", "checking...")
            return tasks.submit(f"check-{site}", connections.check, [site])
        return tasks.submit(f"disconnect-{site}", connections.disconnect, site)
    if path == "/api/accounts/mark_all_signed_in":
        from . import extension_api as X
        return X.mark_all_signed_in()
    if path in ("/api/accounts/connect_all", "/api/accounts/check_all") and CONFIG["apply"].get("mode", "extension") == "extension":
        from . import extension_api as X
        return X.request_login_check()
    if path == "/api/accounts/check_all":
        return tasks.submit("check-accounts", connections.check)
    if path == "/api/accounts/connect_all":
        return tasks.submit("connect-all", connections.connect_in_chrome, list(CONFIG.get("connections", {})))
    m = re.fullmatch(r"/api/applications/(\d+)/(approve|skip|retry|mark_applied)", path)
    if m:
        app_id, act = int(m.group(1)), m.group(2)
        if act == "approve":
            db.set_status(app_id, "approved", "approved by you", force=True)
        elif act == "skip":
            db.set_status(app_id, "skipped", "skipped by you", force=True)
        elif act == "retry":
            db.set_status(app_id, "approved", "retry", force=True)
        else:
            db.set_status(app_id, "applied", "applied by you", force=True, applied_at=db.ts())
        if act in ("mark_applied", "skip"):
            from . import extension_api as X
            X.cancel(app_id, "applied" if act == "mark_applied" else "skipped", "applied by you" if act == "mark_applied" else "skipped by you")
        if body.get("now") and act in ("approve", "retry") and CONFIG["apply"].get("mode", "extension") == "extension":
            from . import extension_api as X
            X.prioritize(app_id)
            return {"ok": True, "via": "extension"}
        if body.get("now") and act in ("approve", "retry"):
            from .apply import runner
            return tasks.submit(f"apply-{app_id}", runner.run, only_ids=[app_id], dry_run=bool(body.get("dry_run")),
                                unique=False)
        return {"ok": True}
    m = re.fullmatch(r"/api/jobs/(\d+)/(apply|skip|mark_applied)", path)
    if m:
        jid, act = int(m.group(1)), m.group(2)
        if act == "apply":
            return apply_job(jid, body)
        if act == "mark_applied":
            from .ats_detect import channel_for
            from . import extension_api as X
            app = db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))
            if not app:
                ats = db.rows("SELECT ats FROM jobs WHERE id=?", (jid,))[0]["ats"]
                with db.conn() as c:
                    c.execute("INSERT INTO applications (job_id, channel, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                              (jid, channel_for(ats), "approved", db.ts(), db.ts()))
                app = db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))
            db.set_status(app[0]["id"], "applied", "applied by you", force=True, applied_at=db.ts())
            X.cancel(app[0]["id"], "applied", "applied by you")
            return {"ok": True, "application_id": app[0]["id"]}
        app = db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))
        from . import extension_api as X
        if app:
            db.set_status(app[0]["id"], "skipped", "removed by you", force=True)
            X.cancel(app[0]["id"], "skipped", "removed by you")
        else:
            from .ats_detect import channel_for
            ats = db.rows("SELECT ats FROM jobs WHERE id=?", (jid,))[0]["ats"]
            with db.conn() as c:
                c.execute("INSERT INTO applications (job_id, channel, status, note, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                          (jid, channel_for(ats), "skipped", "removed by you", db.ts(), db.ts()))
        return {"ok": True}
    if path == "/api/jobs/apply_matched":
        if not resume_info()["confirmed"]:
            return {"need_resume": True, "resume": resume_info()}
        ids = [r["id"] for r in db.rows(f"SELECT a.id FROM jobs j JOIN applications a ON a.job_id=j.id WHERE {JOB_VIEWS['matched']} "
                                         "AND a.status IN ('awaiting_approval')")]
        for i in ids:
            db.set_status(i, "approved", "approved by you", force=True)
        start_bot()
        if CONFIG["apply"].get("mode", "extension") == "extension":
            return {"ok": True, "approved": len(ids), "via": "extension"}
        from .apply import runner
        t = tasks.submit("apply", runner.run, ignore_hours=True)
        return {"ok": True, "approved": len(ids), "task": t}
    if path == "/api/roles":
        roles = body.get("roles")
        if not isinstance(roles, list) or not [r for r in roles if str(r).strip()]:
            raise ValueError("add at least one role, e.g. GTM engineer")
        set_roles([str(r) for r in roles])
        return {"ok": True, "roles": watched(), "task": tasks.submit("search", search_everything)}
    if path == "/api/search":
        return tasks.submit("search", search_everything)
    if path == "/api/resume":
        return save_resume(body)
    if path == "/api/resume/confirm":
        db.put_setting("resume_confirmed", True)
        db.put_setting("resume_at", db.get_settings().get("resume_at") or db.ts())
        return resume_info()
    if path == "/api/applications/approve_all":
        ids = [r["id"] for r in db.rows("SELECT id FROM applications WHERE status='awaiting_approval'")]
        for i in ids:
            db.set_status(i, "approved", "approved by you", force=True)
        return {"ok": True, "approved": len(ids)}
    m = re.fullmatch(r"/api/questions/(\d+)/answer", path)
    if m:
        ans = (body.get("answer") or "").strip()
        if not ans and body.get("keep_draft"):
            ans = (db.rows("SELECT draft FROM questions WHERE id=?", (int(m.group(1)),)) or [{}])[0].get("draft") or ""
        if not ans:
            raise ValueError("answer is empty")
        with db.conn() as c:
            c.execute("UPDATE questions SET answer=?, answered_at=? WHERE id=?", (ans, db.ts(), int(m.group(1))))
            c.execute("""UPDATE applications SET status='approved', need=NULL, note='your answer is saved: queued again', updated_at=?
                         WHERE status='needs_you' AND (need='question' OR note LIKE '%Questions%')""", (db.ts(),))
        return {"ok": True}
    m = re.fullmatch(r"/api/run/(\w+)", path)
    if m:
        return run_action(m.group(1), body)
    if path == "/api/admin":
        from . import admin
        return admin.act(body)
    if path == "/api/agent/fix":
        return fix_agent(body.get("key"))
    if path == "/api/batch/start":
        if not resume_info()["confirmed"]:
            return {"need_resume": True, "resume": resume_info()}
        return start_batch()
    if path == "/api/bot/start":
        start_bot(); return {"bot_on": True}
    if path == "/api/bot/stop":
        stop_bot(); return {"bot_on": False}
    if path == "/api/apply_url":
        url = (body.get("url") or "").strip()
        if not re.match(r"https?://", url):
            raise ValueError("paste a full link starting with https://")
        app_id = career_pages.add_job_from_url(url, body.get("title", ""), body.get("company", ""))
        if body.get("now", True):
            if CONFIG["apply"].get("mode", "extension") == "extension":
                from . import extension_api as X
                X.prioritize(app_id)
            else:
                from .apply import runner
                tasks.submit(f"apply-{app_id}", runner.run, only_ids=[app_id], dry_run=bool(body.get("dry_run")), unique=False)
        return {"ok": True, "application_id": app_id}
    if path == "/api/companies":
        c = load_companies()
        url = (body.get("url") or "").strip()
        from .ats_detect import detect
        ats, slug = detect(url)
        if ats in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee") and slug:
            c.setdefault(ats, []).append(slug); kind = f"{ats} board '{slug}'"
        elif re.match(r"https?://", url):
            c.setdefault("pages", []).append(url); kind = "career page"
        else:
            raise ValueError("paste a careers page link starting with https://")
        save_companies(c)
        return {"ok": True, "added": kind}
    if path == "/api/companies/remove":
        c = load_companies()
        for k in ("greenhouse", "lever", "ashby", "pages"):
            if body.get("value") in (c.get(k) or []):
                c[k].remove(body["value"])
        save_companies(c)
        return {"ok": True}
    if path == "/api/keys/add":
        from . import keys
        return keys.add(body.get("env", ""), body.get("value", ""))
    if path == "/api/keys/seen":
        from . import keys
        return keys.seen_alerts()
    m = re.fullmatch(r"/api/asks/([0-9a-f]{8})/(answer|open)", path)
    if m:
        from . import extension_api as X
        return X.answer_ask(m.group(1), body.get("values") or body.get("value")) if m.group(2) == "answer" else X.open_tab(m.group(1))
    m = re.fullmatch(r"/api/keys/([0-9a-f]{10})/(test|disable|enable)", path)
    if m:
        from . import keys
        return keys.test(m.group(1)) if m.group(2) == "test" else keys.set_disabled(m.group(1), m.group(2) == "disable")
    m = re.fullmatch(r"/api/sites/([\w.-]+)/unpause", path)
    if m:
        with db.conn() as c:
            c.execute("UPDATE site_state SET paused_until=NULL, fail_streak=0 WHERE site=?", (m.group(1),))
        return {"ok": True}
    if path == "/api/settings":
        for k, v in body.items():
            if k in SETTABLE:
                sec, key, typ = SETTABLE[k]
                v = typ(v) if typ is not list else list(v)
                CONFIG[sec][key] = v
                db.put_setting(k, v)
        return settings_view()
    raise KeyError(path)


def get(path, q):
    if path == "/api/upnext":
        from . import admin
        n = int(q.get("n") or db.get_settings().get("upnext_size") or 50)
        if q.get("n"):
            db.put_setting("upnext_size", n)
        return admin.up_next(max(5, min(200, n)))
    if path == "/api/admin":
        from . import admin
        return admin.view()
    if path.startswith("/api/admin/"):
        from . import admin
        part = path.split("/")[3]
        if part == "live":
            return admin.live()
        if part == "pipeline":
            return admin.pipeline()
        if part == "apps":
            return admin.apps(q.get("q", ""))
        if part == "app":
            return admin.app_detail(int(path.split("/")[4]))
        if part == "brain":
            return admin.brain()
        if part == "needs":
            return admin.needs_you()
        if part == "ai":
            return admin.ai_view()
    if path == "/api/overview":
        return overview()
    if path == "/api/accounts":
        return accounts()
    if path == "/api/applications":
        return applications(q)
    m = re.fullmatch(r"/api/applications/(\d+)", path)
    if m:
        return application(int(m.group(1)))
    if path == "/api/jobs":
        return jobs_list(q)
    if path == "/api/insights":
        return insights()
    if path == "/api/tracker":
        return tracker(q)
    if path == "/api/questions":
        return db.rows("""SELECT * FROM questions ORDER BY (answer IS NOT NULL), (draft IS NOT NULL), seen DESC,
                          COALESCE(updated_at, created_at) DESC""")
    if path == "/api/replies":
        return db.rows("""SELECT e.*, j.title FROM emails e LEFT JOIN applications a ON a.id=e.application_id
                          LEFT JOIN jobs j ON j.id=a.job_id WHERE e.category!='other'
                          AND (? = '' OR e.account = ?) ORDER BY received_at DESC LIMIT 500""", (q.get("account", ""),) * 2)
    if path == "/api/leads":
        return db.rows("SELECT * FROM leads ORDER BY id DESC LIMIT 1000")
    if path == "/api/companies":
        return load_companies()
    if path == "/api/logs":
        return tasks.logs_since(int(q.get("since", 0)))
    if path == "/api/settings":
        return settings_view()
    if path == "/api/sources":
        return sources_view()
    if path == "/api/careers":
        from .discovery import companies as _c
        return _c.directory()
    if path == "/api/keys":
        from . import keys
        return keys.view()
    if path == "/api/resume":
        return resume_info()
    if path == "/api/health":
        return health()
    raise KeyError(path)


# ---------------------------------------------------------------- HTTP plumbing
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self, fn):
        try:
            out = fn()
            if out is None:
                return self._send(404, {"error": "not found"})
            self._send(200, out)
        except KeyError as e:
            self._send(404, {"error": f"unknown: {e}"})
        except (ValueError, TypeError) as e:
            self._send(400, {"error": str(e)})
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            return                      # you refreshed / closed the tab mid-answer: nothing went wrong
        except Exception as e:
            tasks.log(f"portal error on {self.path}: {e}", "error")
            try:
                self._send(500, {"error": str(e)[:300]})
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path.startswith("/api/"):
            return self._guard(lambda: get(u.path, q))
        if u.path.startswith("/shots/"):
            f = SCREENSHOTS / Path(u.path).name
            return self._send(200, f.read_bytes(), "image/png") if f.exists() else self._send(404, {"error": "no screenshot"})
        if u.path in ("/resume.pdf",):
            f = ROOT / CONFIG["apply"]["resume_pdf"]
            return self._send(200, f.read_bytes(), "application/pdf") if f.exists() else self._send(404, {"error": "none"})
        f = (WEB / (u.path.lstrip("/") or "index.html")).resolve()
        if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
            f = WEB / "index.html"            # single-page app: every route serves the shell
        self._send(200, f.read_bytes(), mimetypes.guess_type(str(f))[0] or "text/html")

    def do_POST(self):
        u = urlparse(self.path)
        if self.headers.get("Origin") and not re.match(r"(https?://(localhost|127\.0\.0\.1)(:\d+)?|(chrome-)?extension://[a-z]{32})$",
                                                       self.headers["Origin"]):
            return self._send(403, {"error": "forbidden origin"})   # only this portal may press the buttons
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        self._guard(lambda: post(u.path, body))


def serve(port: int = 8600, open_browser: bool = True, with_bot: bool = True):
    tasks.capture_stdout()
    db.init()
    apply_overrides()
    n = db.lift_slip_pauses()
    if n:
        tasks.log(f"Lifted {n} site pause(s) caused by the agent's own slips (not by the sites)")
    db.repair()      # stale 'connecting' states, old CAPTCHA mix-ups, Indeed-hosted forms
    if not db.get_settings().get("roles_added_dec8"):
        # you asked (8 Dec) for more roles so there are enough fitting jobs each day
        have = watched()
        add = ["associate product manager", "growth intern", "revops intern", "GTM engineering intern"]
        set_roles(have + [r for r in add if r.lower() not in {h.lower() for h in have}])
        db.put_setting("roles_added_dec8", True)
        print("  roles now:", ", ".join(watched()))
    if not db.get_settings().get("recovered_hidden_links_v1"):
        # older searches kept jobs whose only link was a coded Google redirect: find their real pages once
        db.put_setting("recovered_hidden_links_v1", True)
        tasks.submit("recover_links", lambda: __import__("autoapply.discovery.search", fromlist=["recover_hidden"]).recover_hidden())
    if not db.get_settings().get("role_families_dec9"):
        # you asked (9 Dec, 21:42): AI engineering, GTM, data analyst, product and SDE roles (intern / fresher, every
        # common title), nothing paying under ₹35,000 a month. Jobs turned down for their title get a second look.
        set_roles(["AI engineer intern", "machine learning intern", "GTM engineer", "growth intern", "founder's office",
                   "data analyst intern", "business analyst intern", "product intern", "associate product manager",
                   "product analyst", "SDE intern", "software engineer intern", "full stack developer intern"])
        with db.conn() as c:
            n = c.execute("""UPDATE jobs SET verdict='new' WHERE verdict='rejected' AND
                             (score_reason LIKE 'title not a target role%' OR score_reason LIKE '%not your role%')""").rowcount
        db.put_setting("role_families_dec9", True)
        tasks.log(f"Roles now: AI engineering, GTM, data analyst, product, SDE (intern/fresher). {n} earlier jobs get a second look.")
    from .filters import any_eligibility
    if any_eligibility() and not db.get_settings().get("any_eligibility_reopened"):
        with db.conn() as c:                   # jobs turned down only for location / experience / fit get their chance
            n = c.execute("""UPDATE jobs SET verdict='new' WHERE verdict='rejected' AND (score_reason LIKE 'outside India%'
                             OR score_reason LIKE '%years of experience%' OR score_reason LIKE 'weak fit%')""").rowcount
            m = c.execute("""UPDATE applications SET status='approved', note='back in line: you apply even where not eligible'
                             WHERE status='skipped' AND applied_at IS NULL AND (note LIKE '%weak fit%' OR note LIKE '%years of experience%'
                             OR note LIKE '%remote only for people%' OR note LIKE '%not your level%' AND note NOT LIKE '%role%')""").rowcount
        db.put_setting("any_eligibility_reopened", True)
        tasks.log(f"Applying even where not eligible: {n} jobs get a second look, {m} back in line")
    if not db.get_settings().get("fix_email_matches_v1"):
        try:
            from .inbox.gmail import fix_wrong_matches
            n = fix_wrong_matches()
            db.put_setting("fix_email_matches_v1", True)
            if n:
                tasks.log(f"Fixed {n} email(s) that were matched to the wrong job (re-homed to the right company)")
        except Exception as e:
            print("  ! fix_email_matches:", e)
    try:                                           # your drag-and-drop order (Jobs > Up next) survives a restart
        from . import extension_api as _X
        _X.STATE["priority"] = [int(x) for x in json.loads(db.get_settings().get("your_order") or "[]")]
    except Exception:
        pass
    if not db.get_settings().get("closed_for_good_v1"):
        from . import extension_api as X           # jobs already found closed: closed for good, with every copy of them
        n = 0
        for r in db.rows("""SELECT DISTINCT job_id FROM applications WHERE status='skipped' AND (note LIKE 'closed%'
                            OR note LIKE 'job is closed%' OR note LIKE '%the job page says it is closed%')"""):
            n += X.mark_closed(r["job_id"], "closed (found earlier)")
        db.put_setting("closed_for_good_v1", True)
        if n:
            tasks.log(f"{n} copies of jobs already found closed were taken out of the line for good")
    from .filters import all_roles
    if all_roles() and not db.get_settings().get("all_roles_v1"):
        with db.conn() as c:
            n = c.execute("""UPDATE jobs SET verdict='new' WHERE verdict='rejected' AND (score_reason LIKE 'title not a target role%'
                             OR score_reason LIKE '%not one of your role%' OR score_reason LIKE '%not your role%')""").rowcount
        db.put_setting("all_roles_v1", True)
        tasks.log(f"Every role is on (no role family picked): {n} jobs turned down for their title get another look")
    if not db.get_settings().get("job_filters_v1"):
        from . import jobfilters                # 13 Dec: your filters (Admin) decide; the line is checked against them once now
        r = jobfilters.apply_to_line()
        db.put_setting("job_filters_v1", True)
        tasks.log(f"Your job filters are on: {r['set_aside']} jobs set aside (senior / manager / too many years), "
                  f"{r['back_in_line']} back in line. Change them in Admin.")
    if not db.get_settings().get("recover_stuck_and_stale_v1"):
        # 14 Dec: "It has to apply to 100 jobs a day somehow." Two big pools were parked for reasons that no longer
        # hold: jobs the agent got STUCK on (mostly bugs since fixed — ATS cap counting, closed-detection, resume box,
        # top-to-bottom filling), and jobs skipped for a pay floor you have since removed (₹0 now). Give them back,
        # except the account-only sites (iCIMS, SuccessFactors, Taleo), the ones you turned off, and find-only sites.
        off = (set(CONFIG["apply"].get("manual_sites", [])) | set(CONFIG["apply"].get("off_sites", []))
               | set(CONFIG["apply"].get("find_only_sites", [])))
        ph = ",".join("?" * len(off)) or "''"
        with db.conn() as c:
            s = c.execute(f"""UPDATE applications SET status='approved', need=NULL, updated_at=?,
                  note='back in line: the agent got stuck earlier (engine since fixed) — trying again'
                  WHERE status='needs_you' AND need='stuck' AND channel NOT IN ({ph})
                  AND (SELECT COUNT(*) FROM events e WHERE e.application_id=applications.id AND e.kind='attempt')<3""",
                  (db.ts(), *off)).rowcount
            p = c.execute("""UPDATE applications SET status='approved', updated_at=?,
                  note='back in line: no pay floor anymore (you removed the minimum stipend)'
                  WHERE status='skipped' AND applied_at IS NULL
                  AND (note LIKE '%pays about%' OR note LIKE '%pay below%') AND note NOT LIKE '%closed%'""",
                  (db.ts(),)).rowcount
        db.put_setting("recover_stuck_and_stale_v1", True)
        try:
            from . import jobfilters               # re-check the recovered jobs against your Admin filters
            jobfilters.apply_to_line()
        except Exception as e:
            print("  ! recover re-filter:", e)
        if s or p:
            tasks.log(f"Back in line for applying: {s} jobs the agent had got stuck on, {p} skipped over a pay floor "
                      f"you removed. They go out on their sites' own schedule.")
    _drop_off_sites()
    def _fold():                                # in the background: the dashboard opens at once
        n = db.dedupe_existing()
        if n:
            tasks.log(f"Folded {n} job(s) that were saved twice (same link, or same role at the same company)")
    threading.Thread(target=_fold, daemon=True, name="dedupe").start()
    if not db.get_settings().get("ramp_45_90_150"):
        # you asked (8 Dec, 14:52): today 45, tomorrow 90, then 150 a day from day 3 on (portal caps stay as they are)
        db.put_setting("daily_targets", [12, 45, 90, 150]); apply_overrides()
        db.put_setting("ramp_45_90_150", True)
        print("  daily targets: today 45, tomorrow 90, then 150 a day")
    if not db.get_settings().get("portals_confirmed_once"):
        # you told us (8 Dec, 01:21) you're signed in to every portal in Edge: mark them connected once
        from . import extension_api as X
        X.mark_all_signed_in()
        db.put_setting("portals_confirmed_once", True)
        print("  all job portals marked as connected (your Edge logins)")
    if with_bot:
        from . import scheduler
        scheduler.AUTO_APPLY["on"] = bool(db.get_settings().get("bot_on"))
        STATE["bot_on"] = scheduler.AUTO_APPLY["on"]
        STATE["scheduler"] = scheduler.background()     # starts the job search right away
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}"
    tasks.log(f"AutoApply portal running at {url}")
    print(f"\n  AutoApply portal: {url}\n  Keep this window open. Ctrl+C to stop.\n")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if STATE["scheduler"]:
            STATE["scheduler"].shutdown(wait=False)
