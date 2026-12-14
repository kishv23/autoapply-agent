"""Engine side of the AutoApply Edge/Chrome extension.

The extension (extension/) runs inside YOUR browser with your logins. Each application opens in a new tab; every
step the extension sends what the page shows, and this module decides what to do next with the same rules and AI
as the agent's own browser window (apply/agent.py). One application at a time.
"""
import hashlib
import json
import random
import re
import threading
import time
import uuid
from urllib.parse import urlparse

from . import db, notify, ramp, tasks
from .apply import agent as A
from .apply.form_filler import CONFIRM_RE
from .apply.playbooks import for_site, for_url
from .llm import chat_json
from .settings import CONFIG, DATA, load_answers, load_profile

SESSIONS: dict[str, dict] = {}
NOT_ELIGIBLE = re.compile(r"not eligible|ineligible|profile (was |is |has been )?rejected|doesn'?t meet|do(es)? not meet|"
                          r"only (caters|for|accept\w*) .{0,30}(senior|experienced|leadership)|no longer accepting|"
                          r"position (has been )?(filled|closed)|not (hiring|accepting)", re.I)
CAPTCHA_LIKE = re.compile(r"captcha|security code|verification code|enter the (code|characters|text)|type the (code|characters|"
                          r"text)|characters (you see|shown)|one[- ]time|\botp\b|\bpin\b|code (shown|above|below|in the image)|"
                          r"i'?m not a robot|are you human|security check", re.I)
OUR_SLIP = re.compile(r"tab was closed|lost the application|AI (unavailable|busy)|time limit|stopped changing|agent stopped|"
                      r"took over|set aside|gave up|Navigate back|took too long|engine restarted|couldn.t find a way", re.I)
DEAD_PAGE = re.compile(r"you'?ve gone too far|page (you('| a)re looking for )?(was )?not found|\b404\b|doesn'?t exist|"
                       r"no longer (available|exists|open|active)|job (posting )?(has )?(expired|closed|been removed)|"
                       r"(this|the) (job|position|role|requisition) (is|has been) (no longer|closed|filled|removed)|"
                       r"applications? (are|is|have) (now )?(been )?closed|not currently accepting|no longer accepting|"
                       r"not accepting (new |any )?(applications|responses|candidates)|(is|are) no longer accepting responses|"
                       r"this form is (closed|no longer accepting)|hiring (is |has )?(paused|closed|on hold)|"
                       r"(position|role|job|vacancy|opening) (is |has been )?(filled|closed|expired|archived)|"
                       r"applications? (deadline )?(has )?passed|job (is )?(not|no longer) available|this job (is )?closed|"
                       r"(job|posting|listing|position|opening) (is )?(inactive|no longer active|not active)|no longer (hiring|recruiting)|"
                       r"(has|have) (been )?(closed|expired|deactivated)|is (now )?inactive|currently (closed|inactive)|"
                       r"no longer open|isn'?t (accepting|available)|not available any ?more|we('| a)re no longer|"
                       r"the job you('| a)re looking for|couldn'?t find (that|this|the) (job|page|position)|job not found|"
                       r"position (is )?no longer|this (opportunity|vacancy) (is|has) (closed|expired)", re.I)
CLOSED_URL = re.compile(r"[?&](error=true|gh_jid=&|job_closed|expired=)|/job-not-found|/jobs/?$|/careers/?$|/404\b", re.I)
STATE = {"last_seen": 0.0, "version": None, "last_finish": 0.0, "priority": [], "resume_at": None,
         "logins_checked": 0.0, "check_sites": None, "recent": []}


def _say(s, stage=None, line=None):
    """Live progress for the dashboard: stage text, % and a running log of what the agent did."""
    if stage:
        s["stage"] = stage
    if line:
        s["log"].append({"t": time.strftime("%H:%M:%S"), "text": line[:160]})
        s["log"] = s["log"][-40:]
    if s.get("final_clicked"):
        s["pct"] = max(s.get("pct", 0), 92)
    else:
        import math
        s["pct"] = max(s.get("pct", 0), min(88, int(6 + 82 * (1 - math.exp(-s["step"] / 5)))))


def _describe(a, el):
    lab = (el.get("question") or el.get("label") or a.get("id") or "")[:70]
    v = str(a.get("value", ""))
    short = v if len(v) <= 40 else v[:37] + "..."
    return {"fill": f"Filled '{lab}': {short}", "select": f"Chose '{short}' for '{lab}'",
            "check": f"Ticked '{el.get('label', lab)}'" + (f" for '{el.get('question')[:60]}'" if el.get("question") else ""),
            "uncheck": f"Unticked '{lab}'", "click": f"Clicked '{el.get('label', lab)}'", "upload": "Attached your resume",
            "press": "Pressed Enter", "wait": "Waiting for the page"}.get(a.get("type"), a.get("type", ""))
_LOCK = threading.Lock()


def login_url(site: str) -> str:
    return CONFIG["connections"][site]["login"]


def mode() -> str:
    return CONFIG["apply"].get("mode", "extension")


def connected() -> bool:
    return time.time() - STATE["last_seen"] < 90


RESUME_AFTER, GIVE_UP_AFTER = 45, 240      # seconds without a step from the extension


def one_tab() -> bool:
    """One agent tab: one application at a time, the five agents (Prepper, Filler, Writer, Reviewer, Tracker) all
    working on it together; the tab moves on to the next job as soon as one is done."""
    return bool(CONFIG["apply"].get("one_tab", True))


def team() -> dict:
    """How many agents work at once: careers pages in parallel (no account to flag), job portals one at a time."""
    t = CONFIG["apply"].get("team") or {}
    return {"careers": int(t.get("careers", 4)), "portal": int(t.get("portal", 1))}


def lane_of(job) -> str:
    from .sources import SOURCES
    return "portal" if SOURCES.get(job.get("channel") or job.get("ats"), {}).get("kind") == "portal" else "careers"


def busy_by_lane() -> dict:
    out = {"careers": 0, "portal": 0}
    for s in SESSIONS.values():
        out[s.get("lane", "careers")] += 1
    return out


def watchdog() -> list[dict]:
    """Edge may pause the extension's background mid-application. Ask it to pick those tabs up again; if one stays
    silent, free its slot so the next job goes (that one is retried later). Works for every agent of the team."""
    out = []
    for s in list(SESSIONS.values()):
        idle = time.time() - s["last_contact"]
        if s.get("ask") in ASKS:                    # waiting for your answer is not "silent"
            continue
        if s.get("cancelled") and idle > 20:        # you finished it yourself and the tab went quiet: free the slot
            SESSIONS.pop(s["sid"], None); STATE["last_finish"] = time.time()
            continue
        if idle > GIVE_UP_AFTER:
            _needs(s, "the agent lost the application tab (Edge paused it): retrying later", "error")
            continue
        if idle > RESUME_AFTER:
            out.append({"sid": s["sid"], "url": s["url"], "company": s["job"]["company"], "title": s["job"]["title"],
                        "max_steps": CONFIG["apply"].get("max_steps", 30)})
    return out


def cancel(app_id: int, status: str, note: str):
    """You applied yourself / skipped it while the agent was on it: stop, close its tab, go to the next job."""
    for s in list(SESSIONS.values()):
        if s["app_id"] == app_id:
            s["cancelled"] = (status, note)
    for k in [k for k, a in ASKS.items() if a["app_id"] == app_id]:
        ASKS.pop(k, None)


DOORBELL = threading.Event()


def ring():
    """Wake the Edge extension now (it is waiting on /api/ext/wait) instead of at its next 30-second check."""
    DOORBELL.set()


def wait(body: dict) -> dict:
    """The extension keeps this one request open; it answers at once when the button is pressed (or after 25 s)."""
    rang = DOORBELL.wait(25)
    DOORBELL.clear()
    return {"rang": rang}


def hello(body: dict) -> dict:
    from . import scheduler
    if STATE.get("version") != body.get("version") or time.time() - STATE.get("last_seen", 0) > 300:
        tasks.log(f"Edge extension connected (version {body.get('version')})")
    STATE["last_seen"], STATE["version"] = time.time(), body.get("version")
    try:
        from .web import batch_watch
        batch_watch()
    except Exception as e:
        tasks.log(f"[batch] {str(e)[:120]}")
    resumes = watchdog()
    expire_checks()
    queued = db.rows("SELECT COUNT(*) n FROM applications WHERE status='approved'")[0]["n"]
    can = mode() == "extension" and (STATE["priority"] or (scheduler.AUTO_APPLY["on"] and queued and ramp.in_working_hours()))
    busy, size = busy_by_lane(), team()
    if one_tab():
        slots = {"any": 0 if SESSIONS else 1} if can else {"any": 0}
    else:
        slots = {lane: max(0, size[lane] - busy[lane]) for lane in size} if can else {"careers": 0, "portal": 0}
    if can and not STATE["priority"] and not one_tab():
        lo, hi = CONFIG["ramp"]["delay_seconds"]
        if time.time() - STATE["last_finish"] < random.uniform(lo, hi) and SESSIONS:
            slots = {k: min(v, 1) for k, v in slots.items()}     # a short breath between starts
    if STATE["priority"] and not any(slots.values()) and not (one_tab() and SESSIONS):
        slots["any" if one_tab() else "careers"] = 1          # you clicked Apply: it goes even if the team is full
    work = any(slots.values())
    resume = resumes[0] if resumes else None
    st = db.get_settings().get("resume_at")
    changed = st != STATE["resume_at"]; STATE["resume_at"] = st
    _refill_queue(queued)
    focus = STATE.get("tabs", {}).get(STATE.pop("focus_app", None))
    return {"work": bool(work), "auto_apply": scheduler.AUTO_APPLY["on"], "queued": queued, "resume_changed": changed,
            "check_logins": _logins_due(), "resume": resume, "resumes": resumes, "focus_app": focus, "slots": slots,
            "cursor": bool(CONFIG["apply"].get("show_cursor", True)),
            "team": size}


def request_login_check(sites=None):
    """Accounts > Check: the extension checks these logins in your Edge on its next tick (<= 30 s)."""
    sites = [s for s in (sites or list(CONFIG.get("connections", {}))) if CONFIG["connections"].get(s, {}).get("check")]
    STATE["check_sites"] = sorted(set(STATE["check_sites"] or []) | set(sites))
    for s in sites:
        db.set_connection(s, "checking", "checking your Edge login...")
    return {"ok": True, "via": "extension", "extension_connected": connected()}


def expire_checks():
    """A check the extension never answered (Edge closed) goes back to a clear state after 2 minutes."""
    import datetime as _dt
    for r in db.rows("SELECT site, checked_at FROM connections WHERE status='checking'"):
        try:
            age = (_dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(r["checked_at"])).total_seconds()
        except Exception:
            age = 999
        if age > 120:
            db.set_connection(r["site"], "unconfirmed", "the Edge extension didn't answer: keep Edge open, then click Check")


def mark_all_signed_in():
    """You told us you're signed in everywhere: trust it. A login page during an application flips that site back."""
    for k in CONFIG.get("connections", {}):
        if db.connection(k)["status"] != "connected":
            db.set_connection(k, "connected", "you confirmed you're signed in in Edge")
        db.requeue_need("login", k, "you're signed in now: queued again")
    return {"ok": True, "count": len(CONFIG.get("connections", {}))}


def _logins_due():
    conns = CONFIG.get("connections", {})
    sites = STATE["check_sites"]
    if sites is None and time.time() - STATE["logins_checked"] > 6 * 3600:
        sites = list(conns)
    if not sites:
        return []
    STATE["check_sites"], STATE["logins_checked"] = None, time.time()
    return [{"key": k, "check": conns[k]["check"], "domain": conns[k].get("domain", ""), "cookie": conns[k].get("cookie"),
             "signed_in_text": conns[k].get("signed_in_text") or (SIGNED_IN_SIGNS if conns[k].get("generic") else None),
             "generic": bool(conns[k].get("generic"))} for k in sites if k in conns and conns[k].get("check")]


SIGNED_IN_SIGNS = r"log ?out|sign ?out|my profile|my account|my applications|applied jobs|edit profile"


def logins(body: dict) -> dict:
    out = {}
    for site, r in (body.get("results") or {}).items():
        if site not in CONFIG.get("connections", {}):
            continue
        final = r.get("final_url") or ""
        bounced = bool(A.LOGIN_URL_RE.search(urlparse(final).path + "?" + urlparse(final).query)) if final else False
        if r.get("cookie") is True:
            ok, why = True, "signed in in your Edge (sign-in cookie present)"
        elif r.get("cookie") is False:
            ok, why = False, "not signed in in your Edge"
        elif r.get("error"):
            ok, why = False, f"couldn't check: {r['error']}"
        elif bounced or (r.get("has_password") and not r.get("text_match")):
            ok, why = False, "not signed in in your Edge (site showed its login page)"
        elif (r.get("status") or 0) < 400 and r.get("text_match") is not False:
            ok, why = True, "signed in in your Edge"
        else:
            ok, why = False, f"not signed in in your Edge (HTTP {r.get('status')})"
        if CONFIG["connections"][site].get("generic") and not ok:
            # a homepage alone can't always prove it; trust a sign-in cookie or a "Log out" link, else say so plainly
            if r.get("auth_cookies"):
                ok, why = True, "signed in in your Edge (sign-in cookie found)"
            elif not (bounced or r.get("has_password")) and not r.get("error"):
                ok, why = None, "couldn't confirm from its homepage: if you're signed in in Edge, click 'I'm signed in'"
        elif CONFIG["connections"][site].get("generic") and ok and r.get("text_match"):
            why = "signed in in your Edge (its page shows your account)"
        before = db.connection(site)["status"]
        if ok is None:
            if before != "connected":
                db.set_connection(site, "unconfirmed", why)
            out[site] = db.connection(site)["status"]
            continue
        status = "connected" if ok else ("expired" if before in ("connected", "expired") else "not_connected")
        db.set_connection(site, status, why)
        if status == "connected":
            n = db.requeue_need("login", site, "you're signed in now: queued again")
            if n:
                tasks.log(f"[accounts] {site}: signed in, {n} job(s) that needed a login are back in line")
        out[site] = status
    return out


def _refill_queue(queued: int):
    """Only SENT applications count toward today's target, so when the line gets short the agent looks for more jobs
    by itself (at most every 30 minutes) instead of stopping early."""
    from . import scheduler
    if not scheduler.AUTO_APPLY["on"] or queued >= 25 or ramp.remaining_today() <= 0 or tasks.running("search"):
        return
    if time.time() - (db.get_settings().get("last_search") or 0) < 1800:
        return
    from .web import search_everything
    tasks.log("[agent] fewer than 25 jobs in line: searching for more")
    tasks.submit("search", search_everything)


def _portal_wait_ok(job) -> bool:
    """Job portals (LinkedIn, Naukri, Indeed...) get a person-like gap between two applications; company careers pages
    don't need one. Meanwhile careers-page jobs go first."""
    from .sources import SOURCES
    if SOURCES.get(job["channel"], {}).get("kind") != "portal":
        return True
    return time.time() - STATE.get("last_portal", 0) > STATE.get("portal_gap", 0)


def _agent_name(lane: str) -> str:
    used = {s.get("agent") for s in SESSIONS.values()}
    names = ["Portal agent"] if lane == "portal" else [f"Careers agent {i}" for i in range(1, 9)]
    return next((n for n in names if n not in used), names[0])


PREP_SYS = """You prepare a job application for the candidate BEFORE the form is opened, so the form is filled fast and
well. From PROFILE (the candidate's resume) and the JOB, write JSON:
{"why_this_company": "2-3 sentences, specific to this company and what it does",
 "why_this_role": "2-3 sentences linking the candidate's real experience to this role",
 "cover_note": "90-130 words, first person, a concrete project/internship and its result, tied to this job",
 "relevant_projects": ["one line each, 2-3 most relevant real projects/internships"],
 "key_skills_for_this_job": ["5-8 of the candidate's real skills that this job asks for"],
 "expected_questions": {"short question text": "answer"},
 "fit": {"score": 0-100, "blockers": ["short; ONLY hard mismatches"], "why": "one line"}}
Only facts from PROFILE: never invent employers, numbers or skills.
fit = how likely a recruiter shortlists THIS candidate for THIS job. blockers are only hard mismatches the candidate
cannot meet: needs 2+ years of full-time experience, a graduation year / degree the candidate doesn't have, a location
or work permit they can't meet (outside India and not remote-from-India; ANY city in India, on-site or hybrid, is fine:
never a blocker), a core skill or language the job says is
required and PROFILE clearly lacks. Pay is never a blocker (the candidate's own filters handle pay).
A missing nice-to-have is not a blocker."""


def _prepare(sid: str):
    """The Prepper: reads the job description once, so every page of the form can be answered in one go."""
    s = SESSIONS.get(sid)
    if not s:
        return
    try:
        prep = chat_json(PREP_SYS, json.dumps({"PROFILE": s["facts"]["PROFILE"], "JOB": s["job_line"]}, ensure_ascii=False)[:9000],
                         priority=True)
    except Exception as e:
        tasks.log(f"   [prepper] skipped for {s['job']['company']}: {str(e)[:100]}")
        return
    s = SESSIONS.get(sid)
    if s and isinstance(prep, dict) and prep:
        fit = prep.pop("fit", None) or {}
        try:
            fit_score = int(fit.get("score"))
        except Exception:
            fit_score = None
        blockers = [b for b in (fit.get("blockers") or []) if isinstance(b, str) and b.strip()]
        min_fit = int((CONFIG.get("quality") or {}).get("min_fit", 45))
        from .filters import any_eligibility
        if any_eligibility():
            blockers = []                                  # your filters decided already
            min_fit = 0
        if not s.get("manual") and not s.get("final_clicked") and (blockers or (fit_score is not None and fit_score < min_fit)):
            why = "; ".join(blockers) or fit.get("why") or "weak match for your profile"
            note = f"weak fit ({fit_score if fit_score is not None else '?'}/100): {why[:200]}"
            s["cancelled"] = ("skipped", note)
            db.set_status(s["app_id"], "skipped", note)
            _say(s, line=f"Prepper: skipping, low chance of a shortlist ({why[:120]})")
            return
        if fit_score is not None:
            s["fit"] = fit_score
        _role(s, "Prepper", f"read the job: fit {fit_score if fit_score is not None else '?'}/100, cover note ready")
        s["facts"]["PREPARED_FOR_THIS_JOB"] = prep
        s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=_hint(s["play"], s["job"]))
        _say(s, line="Prepper: answers for this job are ready (why this company, cover note, matching projects)")


def prioritize(app_id: int):
    """You clicked Apply: this one goes next."""
    if app_id not in STATE["priority"]:
        STATE["priority"].append(app_id)


def phone_facts(answers: dict, profile: dict) -> dict:
    """'+91 9876543210' -> {'country_code': '+91', 'national_number': '9876543210', 'full': '+91 9876543210'}."""
    raw = str(answers.get("phone") or (profile.get("contact") or {}).get("phone") or profile.get("phone") or "")
    code = str(answers.get("phone_country_code") or "+91").strip()
    digits = re.sub(r"\D", "", raw)
    cd = re.sub(r"\D", "", code)
    if cd and digits.startswith(cd) and len(digits) > 10:
        digits = digits[len(cd):]
    digits = digits.lstrip("0")
    return {"country_code": code, "country": "India", "national_number": digits, "full": f"{code} {digits}".strip()}


def next_job(body: dict) -> dict:
    res = _next_job(body)
    STATE["why"], STATE["why_at"] = (res.get("none"), time.time()) if res.get("none") else (None, time.time())
    if res.get("none") and time.time() - STATE.get("why_logged", 0) > 120:      # say why nothing starts (every 2 min)
        STATE["why_logged"] = time.time()
        tasks.log(f"[agent] not starting a job yet: {res['none']}")
    return res


def _next_job(body: dict) -> dict:
    from .apply import runner
    lane = body.get("lane")
    if lane == "any":
        lane = None
    with _LOCK:
        if one_tab() and SESSIONS:
            return {"none": "busy: one application at a time"}
        busy, size = busy_by_lane(), team()
        if lane and busy.get(lane, 0) >= size.get(lane, 1) and not STATE["priority"]:
            return {"none": "busy"}
        if not lane and SESSIONS and sum(busy.values()) >= sum(size.values()):
            return {"none": "busy"}
        working_on = [s["job"] for s in SESSIONS.values()]
        def free(j):                       # never two agents at the same company at once
            return not any(db.same_company(db.company_keys(j["company"], j.get("apply_url") or j.get("url") or ""),
                                           db.company_keys(w["company"], w.get("apply_url") or w.get("url") or ""))
                           for w in working_on)
        stats = {"paused_sites": []}
        job = None
        while STATE["priority"] and not job:
            app_id = STATE["priority"].pop(0)
            db.put_setting("your_order", json.dumps(STATE["priority"]))   # your drag-and-drop order, kept across restarts
            picked = runner._select(runner._due(only_ids=[app_id]), 1, False, [app_id], stats)
            job = picked[0] if picked else None
            manual = True
        if not job:
            manual = False
            if ramp.remaining_today() - len(SESSIONS) <= 0:
                return {"none": "today's limit reached"}
            from . import quality
            due = [j for j in runner._due() if j["app_id"] not in {s["app_id"] for s in SESSIONS.values()}]
            if lane:
                due = [j for j in due if lane_of(j) == lane]
            due = quality.rank(due)                  # best chance of an interview first
            picked = runner._select(runner.round_robin(due, lambda j: j["channel"]), 30, False, None, stats)
            picked.sort(key=lambda j: -j.get("quality", 0))
            prio = json.loads(db.get_settings().get("admin_site_priority") or "[]")
            if prio:                                  # your drag-and-drop order in Admin: those sites first
                picked.sort(key=lambda j: prio.index(j["channel"]) if j["channel"] in prio else len(prio))
            job = next((j for j in picked if _portal_wait_ok(j) and free(j)), None)
            if picked and not job:
                left = max(1, int(STATE.get("portal_gap", 0) - (time.time() - STATE.get("last_portal", 0))))
                return {"none": f"pausing {left} s between job-portal applications", "retry_in": left}
        if not job:
            return {"none": _why_none(lane)}
        sid = uuid.uuid4().hex[:12]
        play = for_site(job["ats"])
        facts = {"PROFILE": load_profile(), "ANSWERS": load_answers(), "LEARNED_ANSWERS": db.learned_answers()}
        facts["PHONE"] = phone_facts(facts["ANSWERS"], facts["PROFILE"])
        SESSIONS[sid] = {"sid": sid, "job": job, "app_id": job["app_id"], "step": 0, "history": [], "fps": [], "answers": [],
                         "final_clicked": False, "uploaded": set(), "captcha_since": None, "manual": manual, "play": play,
                         "retry_by_you": (job.get("app_note") or "").startswith("retry from Admin"),
                         "system": A.DECIDE_SYS.format(facts=json.dumps(facts, ensure_ascii=False), hint=_hint(play, job)),
                         "job_line": f"JOB: {job['title']} at {job['company']} ({job.get('location') or ''})\n"
                                     f"{(job.get('description') or '')[:1500]}"
                                     + (f"\n\nLESSONS FROM EARLIER APPLICATIONS ON THIS SITE: {db.lessons_for(A.site_key(job))}"
                                        if db.lessons_for(A.site_key(job)) else ""), "last_els": {},
                         "started": time.time(), "stage": "Opening the job in a new tab", "pct": 3, "log": [],
                         "url": job_page(job.get("apply_url") or job["url"]), "host": "", "filled": 0,
                         "last_contact": time.time(), "facts": facts, "play_key": job["ats"], "lane": lane_of(job),
                         "agent": _agent_name(lane_of(job))}
        prev = db.rows("""SELECT detail FROM events WHERE application_id=? AND kind='status' AND detail LIKE '%retrying later%'
                          ORDER BY id DESC LIMIT 1""", (job["app_id"],))
        if prev:                                  # another agent got stuck on this one: a fresh agent takes over,
            s_new = SESSIONS[sid]                 # with the stronger model and the screenshot from the first page
            s_new["rescued"] = True; s_new["takeover"] = True
            s_new["history"].append({"step": 0, "did": "note", "ok": False,
                                     "error": "A previous agent got stuck on this form: " + prev[0]["detail"][:200]
                                              + ". Read the screen carefully and try a different way."})
            _say(s_new, "Taking over from the first agent", "Second agent took over (stronger model + screenshot)")
        threading.Thread(target=_prepare, args=(sid,), daemon=True).start()      # the Prepper starts right away
        _say(SESSIONS[sid], line=f"Opening {job['title']} at {job['company']}")
        db.log(job["app_id"], "attempt", A.site_key(job))
        db.set_status(job["app_id"], "approved", "applying now in your browser", force=True)
        tasks.log(f"-> [{job['app_id']}] {job['title']} @ {job['company']} (in your browser, {'the agent tab' if one_tab() else 'new tab'})")
        return {"sid": sid, "url": job_page(job.get("apply_url") or job["url"]), "company": job["company"], "title": job["title"],
                "max_steps": CONFIG["apply"].get("max_steps", 30), "one_tab": one_tab()}


def _why_none(lane=None) -> str:
    """Count why each job in line can't go right now, so the dashboard never just says 'nothing queued'."""
    from .apply import runner
    due = runner._due()
    if not due:
        return "no jobs in line: searching for more"
    paused, capped, other = {}, {}, 0
    for j in due:
        site = A.site_key(j)
        if db.site_paused(site):
            paused[site] = paused.get(site, 0) + 1
        elif runner.at_cap(j):
            capped[j["channel"]] = capped.get(j["channel"], 0) + 1
        else:
            other += 1
    parts = []
    if paused:
        parts.append(f"{sum(paused.values())} on sites paused until tomorrow ("
                     + ", ".join(f"{k} {v}" for k, v in sorted(paused.items(), key=lambda x: -x[1])) + ")")
    if capped:
        parts.append(f"{sum(capped.values())} on sites at today's safety limit (" + ", ".join(f"{k} {v}" for k, v in capped.items()) + ")")
    if other:
        parts.append(f"{other} waiting for the next free slot")
    return f"{len(due)} in line, none can go now: " + "; ".join(parts)


def _confirmed(text: str, play) -> str | None:
    m = CONFIRM_RE.search(text or "")
    if m:
        a, b = m.start(), m.end()
        return re.sub(r"\s+", " ", text[max(0, a - 60): b + 80]).strip()[:200]
    low = (text or "").lower()
    for p in play.get("done", []):
        if len(p) > 8 and p in low:
            i = low.index(p)
            return text[max(0, i - 40): i + len(p) + 60].strip()[:200]
    return None


def _learn(s, status, note):
    """Every application teaches the next one: answers that went out are remembered (same question -> same answer,
    no AI wait), and the site's lesson (how Submit was reached, time, what blocked it) is kept for the next agent."""
    try:
        from .apply import quickfill
        secs, steps = int(time.time() - s.get("started", time.time())), s.get("step", 0)
        path = " -> ".join(dict.fromkeys(h.get("on", "") for h in s.get("history", [])
                                         if h.get("did") == "click" and h.get("ok") and h.get("on")))[:300]
        db.add_lesson(A.site_key(s["job"]), status == "applied", secs, steps, path, "" if status == "applied" else note)
        if status != "applied":
            return
        clicks = [c for c in (s.get("your_clicks") or []) if not re.fullmatch(r"(back|cancel|close|x|×|ok)", c, re.I)][:10]
        if len(clicks) >= 2:
            site = A.site_key(s["job"]).split("/")[0]
            try:
                rules = json.loads(db.get_settings().get("admin_rules") or "{}")
            except ValueError:
                rules = {}
            path = " → ".join(clicks)
            if path not in rules.get(site, ""):
                rules[site] = (rules.get(site, "") + f"\nWhen stuck here, the candidate did: {path}").strip()
                db.put_setting("admin_rules", json.dumps(rules))
                tasks.log(f"[learned] your way on {site}: {path} (Admin > Brain)")
        std = [re.compile(p) for p, _ in quickfill.RULES]
        # everything in the boxes of a form that WENT THROUGH is known-good: yours are kept as confirmed answers
        for q, x in (s.get("seen_vals") or {}).items():
            lab = quickfill._label({"label": q})
            if CAPTCHA_LIKE.search(q) or x.get("kind") == "captcha":
                continue                                  # a CAPTCHA / OTP code is new every time: never remembered
            if len(q) < 3 or quickfill.COMPANY_SPECIFIC.search(q) or s["job"]["company"].lower() in q.lower() or \
                    (any(p.search(lab) for p in std) and not x["by_you"]):
                continue
            db.add_question(q, s["app_id"], draft=x["v"], company=s["job"]["company"])
            if x["by_you"]:
                with db.conn() as c:
                    c.execute("UPDATE questions SET answer=?, answered_at=? WHERE qkey=? OR question=?",
                              (x["v"], db.ts(), db.norm(q)[:200], q[:500]))
        for x in s.get("answers", []):
            q, a = (x.get("q") or "").strip(), x.get("a")
            if not q or not isinstance(a, str) or not a.strip() or len(q) < 6:
                continue
            lab = quickfill._label({"label": q})
            if any(p.search(lab) for p in std) or quickfill.COMPANY_SPECIFIC.search(q) or \
                    s["job"]["company"].lower() in q.lower():
                continue                                # standard fields come from your answers; "why us" stays fresh
            db.add_question(q, s["app_id"], draft=a, company=s["job"]["company"])
    except Exception as e:
        tasks.log(f"[learn] {str(e)[:120]}")


def job_page(url: str) -> str:
    """A search-results link that shows the job on the side (Indeed ?vjk=, LinkedIn ?currentJobId=, Glassdoor jl=) becomes
    the job's own page: no search boxes, one Apply button, nothing to get lost in."""
    from urllib.parse import parse_qs, urlparse
    try:
        u = urlparse(url or "")
        q = parse_qs(u.query)
        if "indeed." in u.netloc and (q.get("vjk") or q.get("jk")) and "/viewjob" not in u.path:
            return f"{u.scheme}://{u.netloc}/viewjob?jk={(q.get('vjk') or q.get('jk'))[0]}"
        if "linkedin.com" in u.netloc and q.get("currentJobId") and "/jobs/view/" not in u.path:
            return f"https://www.linkedin.com/jobs/view/{q['currentJobId'][0]}/"
        if "glassdoor." in u.netloc and q.get("jl") and "job-listing" not in u.path:
            return f"{u.scheme}://{u.netloc}/job-listing/?jl={q['jl'][0]}"
    except Exception:
        pass
    return url


def mark_closed(job_id: int, why: str) -> int:
    """A closed job is closed for good: this job, every copy of it from other sites, and none of them comes back."""
    root = (db.rows("SELECT COALESCE(dup_of, id) r FROM jobs WHERE id=?", (job_id,)) or [{"r": job_id}])[0]["r"]
    ids = [r["id"] for r in db.rows("SELECT id FROM jobs WHERE id=? OR dup_of=?", (root, root))] or [job_id]
    q = ",".join("?" * len(ids))
    with db.conn() as c:
        c.execute(f"UPDATE jobs SET verdict='closed', score_reason=? WHERE id IN ({q})", (why[:200], *ids))
        n = c.execute(f"""UPDATE applications SET status='skipped', note=?, need=NULL, updated_at=? WHERE job_id IN ({q})
                          AND applied_at IS NULL AND status IN ('approved','awaiting_approval','needs_you')""",
                      (f"closed: {why}"[:300], db.ts(), *ids)).rowcount
    return n


def _end(s, status, note, proof="", close_tab=True):
    app_id = s["app_id"]
    if status == "skipped" and re.match(r"(closed|job is closed|not going ahead: the job page says it is closed)", note or "", re.I):
        jid = (db.rows("SELECT job_id FROM applications WHERE id=?", (app_id,)) or [{}])[0].get("job_id")
        if jid:
            mark_closed(jid, note)
    _learn(s, status, note or proof)
    if status == "applied":
        db.set_status(app_id, "applied", f'sent by agent · confirmation: "{proof}"' if proof else "sent by agent",
                      applied_at=db.ts(), answers=json.dumps(s["answers"]))
        db.site_result(A.site_key(s["job"]), True)
        if s["job"]["channel"] in CONFIG.get("connections", {}):
            db.set_connection(s["job"]["channel"], "connected", "last application went through")
    else:
        db.set_status(app_id, status, note, force=True, answers=json.dumps(s["answers"]),
                      **({"need": s.get("need")} if status == "needs_you" and s.get("need") else {}))
    tasks.log(f"   [{app_id}] {status}: {note or proof}"[:300] + f" ({int(time.time() - s.get('started', time.time()))} s)")
    STATE["recent"] = ([{"company": s["job"]["company"], "title": s["job"]["title"], "status": status, "app_id": app_id,
                         "note": (proof or note or "")[:160], "at": db.ts(), "secs": int(time.time() - s.get("started", time.time()))}]
                       + STATE["recent"])[:8]
    A.CAPTCHA_STATE.clear()
    for k in [k for k, a in ASKS.items() if a["app_id"] == app_id and not (a["parked"] or status == "needs_you" and s.get("need") == "captcha")]:
        ASKS.pop(k, None)                       # its pop-up is no longer needed (a parked CAPTCHA keeps its box)
    SESSIONS.pop(s["sid"], None)
    STATE["last_finish"] = time.time()
    from .sources import SOURCES
    on_portal = not s.get("site_started")         # sent on the portal itself (not on the employer's site it led to)
    if status == "applied" and on_portal and SOURCES.get(s["job"]["channel"], {}).get("kind") == "portal":   # gap only after a send ON the portal
        lo, hi = CONFIG["ramp"].get("slow_sites_delay", [60, 180])
        STATE["last_portal"], STATE["portal_gap"] = time.time(), random.uniform(lo, hi)
    return {"done": True, "status": status, "close_tab": close_tab and status == "applied"}


# ------------------------------------------------------------------ asking YOU from the dashboard
ASKS: dict[str, dict] = {}       # open pop-ups: id -> {kind, company, title, fields, image, created, answer, app_id, sid}


def _ask(s, kind, fields, image=None, note=""):
    """Pause this application and pop a box up in your dashboard (question / CAPTCHA code / open the tab)."""
    if s.get("ask") in ASKS:
        return {"wait": 2000}
    merged = {}
    for f in fields:
        k = db.norm(f.get("label") or "")[:200]
        g = [e for e in (s.get("last_els") or {}).values() if e.get("kind") in ("checkbox", "radio")
             and db.norm(e.get("question") or "")[:200] == k and e.get("label")]
        if g and not f.get("options"):
            f = {**f, "kind": "checkbox" if g[0]["kind"] == "checkbox" else "radio", "options": [e["label"] for e in g]}
        if k not in merged:
            merged[k] = f
    fields = list(merged.values())[:6]
    aid = uuid.uuid4().hex[:8]
    page_url = s.get("captcha_url") if kind == "captcha_text" else None
    ASKS[aid] = {"id": aid, "kind": kind, "url": page_url, "app_id": s["app_id"], "sid": s["sid"], "company": s["job"]["company"],
                 "title": s["job"]["title"], "fields": fields, "image": image, "note": note, "created": time.time(),
                 "answer": None, "parked": False, "wait": CONFIG["apply"].get("ask_wait_seconds", 120)}
    s["ask"] = aid
    what = {"question": "a question only you can answer", "captcha_text": "the CAPTCHA code",
            "captcha_widget": "a CAPTCHA you tick in the tab", "file": "a document (upload it, or skip this job)"}[kind]
    notify.send(f"AutoApply needs {what} for {s['job']['company']}: answer in the dashboard pop-up")
    _say(s, "Waiting for your answer in the dashboard", f"Asked you in the dashboard: {what}")
    return {"wait": 2000}


def asks_view() -> list[dict]:
    t = time.time()
    return [{k: a[k] for k in ("id", "kind", "company", "title", "fields", "image", "note", "parked", "app_id")}
            | {"secs_left": max(0, int(a["wait"] - (t - a["created"]))) if not a["parked"] else None}
            for a in ASKS.values() if a["answer"] is None]


def answer_ask(aid: str, values) -> dict:
    a = ASKS.get(aid)
    if not a:
        raise KeyError("that question was already handled")
    if isinstance(values, str):
        values = {"0": values}
    if (values or {}).get("_verified"):               # "I've verified the CAPTCHA, go ahead"
        a["answer"] = {"_verified": "1"}
        return {"ok": True}
    if (values or {}).get("_reject"):                 # "Skip this job": quit it now, next job
        a["answer"] = {"_reject": "1"}
        if a["parked"]:
            ASKS.pop(aid, None)
            db.set_status(a["app_id"], "skipped", "skipped by you (from the agent's question)", force=True)
        return {"ok": True}
    if a["kind"] == "file":
        f = values or {}
        if not f.get("b64"):
            raise ValueError("choose a file first")
        a["answer"] = {"b64": f["b64"], "name": f.get("name") or "document.pdf", "mime": f.get("mime") or "application/pdf"}
        return {"ok": True}
    vals = {str(k): str(v).strip() for k, v in (values or {}).items() if str(v).strip()}
    if not vals:
        raise ValueError("type the answer first")
    a["answer"] = vals
    if a["kind"] == "question":       # into the answer bank, so similar questions later are answered by themselves
        for f, (k, v) in zip(a["fields"], sorted(vals.items())):
            db.add_question(f["label"], a["app_id"], company=a["company"])
            with db.conn() as c:
                c.execute("UPDATE questions SET answer=?, answered_at=? WHERE qkey=? OR question=?",
                          (v, db.ts(), db.norm(f["label"])[:200], f["label"]))
    if a["parked"] and a["kind"] == "question":
        ASKS.pop(aid, None)
        db.requeue_need("question", None, "your answer is saved: queued again")
    return {"ok": True}


def open_tab(aid: str) -> dict:
    a = ASKS.get(aid)
    if a:
        STATE["focus_app"] = a["app_id"]
    return {"ok": True}


def _ask_step(s, obs, cfields):
    """While a pop-up is open: apply your answer when it arrives; after the wait, hand the job over and move on."""
    a = ASKS.get(s["ask"])
    if not a:
        s["ask"] = None; return None
    if a["kind"] == "captcha_widget" and not obs.get("captcha") and not cfields and time.time() - a["created"] > 4:
        ASKS.pop(a["id"], None); s["ask"] = None; s["captcha_answered"] = True      # you solved it in the tab
        _say(s, "Continuing", "CAPTCHA solved: continuing")
        return None
    if a["answer"] is not None:
        ASKS.pop(a["id"], None); s["ask"] = None
        if a["answer"].get("_reject"):
            return _end(s, "skipped", "skipped by you (from the agent's question)", close_tab=True)
        if a["answer"].get("_verified"):              # you solved it in the tab: carry on from here
            s["captcha_answered"] = True; s["captcha_since"] = None; s["fps"].clear(); A.CAPTCHA_STATE.clear()
            _say(s, "You verified the CAPTCHA: carrying on", "You verified the CAPTCHA: the agent carries on")
            return None
        if a["kind"] == "file":
            s["files_done"] = s.get("files_done", set()) | {a["fields"][0]["label"]}
            _say(s, "Uploading your document", f"Uploaded {a['answer']['name']}")
            return {"actions": [{"type": "upload", "id": a["fields"][0]["id"], "b64": a["answer"]["b64"],
                                 "name": a["answer"]["name"], "mime": a["answer"]["mime"]}]}
        if a["kind"] == "captcha_text":
            code = next(iter(a["answer"].values()))
            box = cfields[0] if cfields else None
            if not box or a.get("url") and a["url"].split("#")[0] != obs.get("url", "").split("#")[0]:
                return None                              # a different page now: that code is no good here, ask again
            s["captcha_answered"] = True
            _say(s, "Typing the CAPTCHA code you gave", "Typed the CAPTCHA code you gave")
            return {"actions": [{"type": "fill", "id": box["id"], "value": code}]}
        if a["kind"] == "question":                    # the AI now sees your answer in the answer bank and fills it
            s["facts"]["LEARNED_ANSWERS"] = db.learned_answers()
            s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=_hint(s["play"], s["job"]))
            s["fps"].clear()
            _say(s, "Filling in your answer", "Got your answer: filling it in")
            return None
        return None
    if time.time() - a["created"] > a["wait"]:
        if a["kind"] == "file":
            ASKS.pop(a["id"], None); s["ask"] = None
            return _needs(s, "a document only you have: " + a["fields"][0]["label"][:200], "question")
        if a["kind"] == "question":
            ASKS.pop(a["id"], None); s["ask"] = None
            for f in a["fields"]:
                db.add_question(f["label"], s["app_id"], company=s["job"]["company"])
            return _needs(s, "answer in Questions (or the dashboard pop-up): " + " | ".join(f["label"] for f in a["fields"])[:600],
                          "question")
        a["parked"], a["sid"], s["ask"] = True, None, None
        return _park(s)
    return {"wait": 2500}


def _ask_captcha(s, cfields, obs):
    if s.get("captcha_tries", 0) >= 3:
        return _park(s)
    s["captcha_tries"] = s.get("captcha_tries", 0) + 1
    s["history"] = [h for h in s.get("history", []) if "CAPTCHA" not in str(h.get("on", "")).upper()]   # old codes forgotten
    if cfields:
        img = next((e.get("captcha_img") for e in cfields if e.get("captcha_img")), None)
        s["captcha_url"] = obs.get("url", "")
        return _ask(s, "captcha_text", [{"label": cfields[0].get("label") or "CAPTCHA code", "kind": "text", "options": []}], img,
                    "Type the characters exactly as shown." + ("" if img else " (Click 'Open the tab' to see the picture.)"))
    return _ask(s, "captcha_widget", [], None, "This one needs a tick or picture puzzle in the tab itself.")


def _park(s):
    """Everything but the CAPTCHA is filled: the tab stays open for you; the extension watches it and marks the job
    sent when the site confirms. The agent moves on to the next job right away."""
    s["need"] = "captcha"
    site = A.site_key(s["job"])
    db.site_result(site, False, "CAPTCHA (handed to you)", max_streak=3)
    notify.send(f"AutoApply: {s['job']['company']} form is filled. Only its CAPTCHA is left: type it and press Submit "
                f"in the open tab. The agent notices the confirmation by itself.")
    _say(s, "Handed to you: only the CAPTCHA is left", "Everything filled in. Only the CAPTCHA is left: the tab stays open for you")
    out = _end(s, "needs_you", "Only the CAPTCHA is left: everything else is filled in and its tab is open in your Edge. "
                               "Type the code / tick the box and press Submit. The agent sees the confirmation and marks it "
                               "sent by itself (or click 'I applied').", close_tab=False)
    out["park"] = s["app_id"]
    return out


def parked(body: dict) -> dict:
    """A tab you were finishing (CAPTCHA): did the site confirm the application yet?"""
    app_id = int(body.get("app_id") or 0)
    a = db.rows("""SELECT a.status, j.ats, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id
                   WHERE a.id=?""", (app_id,))
    if not a or a[0]["status"] != "needs_you":
        return {"done": True}                         # you marked it / skipped it / it went out already
    _, play = for_url(body.get("url", ""), a[0]["ats"])
    pend = next((x for x in ASKS.values() if x["app_id"] == app_id and x["parked"] and x["answer"] is not None), None)
    if pend and pend["kind"] == "captcha_text":
        els = body.get("elements") or []
        box = next((e for e in els if e.get("kind") not in ("button", "link") and not e.get("value") and A.CAPTCHA_FIELD_RE.search(
            " ".join(str(e.get(k) or "") for k in ("label", "placeholder")))), None)
        btn = next((e for e in els if e.get("kind") == "button" and re.search(r"submit|apply|send", e.get("label", ""), re.I)), None)
        ASKS.pop(pend["id"], None)
        if box and btn:
            return {"done": False, "actions": [{"type": "fill", "id": box["id"], "value": next(iter(pend["answer"].values()))},
                                               {"type": "click", "id": btn["id"]}]}
    proof = _confirmed(body.get("text") or "", play)
    if proof:
        db.set_status(app_id, "applied", f'sent · you solved the CAPTCHA · confirmation: "{proof}"', force=True,
                      applied_at=db.ts())
        tasks.log(f"   [{app_id}] applied: you finished the CAPTCHA, the site confirmed")
        STATE["recent"] = ([{"company": a[0]["company"], "title": a[0]["title"], "status": "applied", "app_id": app_id, "note": proof,
                             "at": db.ts(), "secs": 0}] + STATE["recent"])[:8]
        return {"done": True, "applied": True}
    return {"done": False}


def _see(s, obs):
    """Remember what's in every box (yours and the agent's): kept for good once the application goes through."""
    seen = s.setdefault("seen_vals", {})
    for e in obs.get("elements", []):
        if e.get("kind") in ("password", "file", "button", "link") or not (e.get("question") or e.get("label")):
            continue
        v = (e.get("selected_text") or e.get("value") or "").strip()
        if e.get("kind") in ("radio", "checkbox"):
            v = (e.get("label") or "").strip() if e.get("checked") else ""
        if v and not re.fullmatch(r"select\.*|choose.*|--.*|please select.*", v, re.I):
            q = (e.get("question") or e.get("label") or "").strip()
            old = seen.get(q)
            if e.get("kind") == "checkbox" and old and v not in old["v"].split("; "):
                v = old["v"] + "; " + v
            seen[q] = {"v": v, "by_you": bool(e.get("by_you")) or bool(old and old.get("by_you")), "kind": e.get("kind")}


def _needs(s, msg, kind="error"):
    """Hand this job to you (Queue > Needs you) and move straight on to the next one."""
    if s.get("retry_by_you") and not s.get("handed_once") and kind not in ("login", "manual"):
        s["handed"] = s["handed_once"] = time.time()   # you pressed Retry: your turn now, the agent watches and learns
        STATE["focus_app"] = s["app_id"]
        _say(s, "Your turn: the tab is in front of you, the agent is watching",
             f"Stuck ({msg[:80]}): brought the tab to the front for you; the agent watches and learns what you do")
        return {"wait": 2000, "focus": True}
    if s.get("cancelled") and s["cancelled"][0] == "skipped":      # already decided: not a fit. Keep it skipped.
        return _end(s, "skipped", s["cancelled"][1], close_tab=True)
    s["need"] = {"login": "login", "question": "question", "captcha": "captcha"}.get(kind, "stuck")
    site = A.site_key(s["job"])
    tries = db.rows("SELECT COUNT(*) n FROM events WHERE application_id=? AND kind='attempt'", (s["app_id"],))[0]["n"]
    if kind == "login":
        db.site_result(site, False, msg, max_streak=1)
        from . import connections
        connections.mark_expired(s["job"]["channel"], "an application hit a login page")
    elif kind in ("stuck", "error"):
        if not OUR_SLIP.search(msg):              # our own slip (tab closed, lost the page, AI busy) never pauses a site
            db.site_result(site, False, msg)
        if tries < 2:
            return _end(s, "approved", f"retrying later (first try: {msg[:150]})", close_tab=False)
    elif kind == "captcha":
        db.site_result(site, False, "CAPTCHA not solved", max_streak=3)
    return _end(s, "needs_you", msg, close_tab=False)


ROLES = ("Prepper", "Filler", "Writer", "Reviewer", "Tracker")


def _hint(play: dict, job: dict) -> str:
    """The site's playbook + the rules YOU taught in Admin > Brain (everywhere, and for this site), word for word."""
    try:
        rules = json.loads(db.get_settings().get("admin_rules") or "{}")
    except ValueError:
        rules = {}
    site = A.site_key(job) if job else ""
    extra = [rules.get("_global", "").strip()] + [v.strip() for k, v in rules.items() if k != "_global" and v.strip()
                                                  and (k == job.get("channel") or k == job.get("ats") or site.startswith(k))]
    extra = [x for x in extra if x]
    return (play.get("hint") or "") + ("\n\nRULES FROM THE CANDIDATE (always follow these; they override anything above):\n- "
                                       + "\n- ".join(extra) if extra else "")


def _role(s, name, text):
    """What each of the five agents working on this application is doing (shown in the dashboard)."""
    s.setdefault("roles", {})[name] = text[:120]
    s["actor"], s["actor_note"] = name, text[:200]


def watch(app_id: int) -> dict:
    """'Watch' in the dashboard: bring this agent's tab to the front of your Edge (on its next step, within seconds)."""
    STATE["watch"] = int(app_id)
    STATE["focus_app"] = int(app_id)             # parked / between steps: the next hello does it
    return {"ok": True}


def _trace(sid: str, body: dict, res):
    """One line per agent step in data/traces/app_<id>.jsonl (what the page showed, what was done, what came back),
    so a stuck or failed job can be looked into afterwards. Kept small: no screenshots, page text cut short."""
    try:
        s = SESSIONS.get(sid) or _TRACE_IDS.get(sid)
        app_id = s["app_id"] if isinstance(s, dict) else s
        if not app_id:
            return
        if isinstance(s, dict):
            _TRACE_IDS[sid] = app_id
        obs = body.get("obs") or {}
        line = {"t": time.strftime("%H:%M:%S"), "step": (s or {}).get("step") if isinstance(s, dict) else None,
                "url": (obs.get("url") or "")[:200], "errors": (obs.get("errors") or [])[:4],
                "actor": (s or {}).get("actor") if isinstance(s, dict) else None,
                "why": ((s or {}).get("thought") or (s or {}).get("actor_note") or "")[:300] if isinstance(s, dict) else "",
                "human": bool(obs.get("human_active")),
                "fields": [{"q": (e.get("question") or e.get("label") or "")[:80], "v": str(e.get("selected_text") or e.get("value") or
                            ("✓" if e.get("checked") else ""))[:60], "you": bool(e.get("by_you"))}
                           for e in obs.get("elements", []) if e.get("kind") not in ("button", "link", "password")][:40],
                "empty_required": [e.get("label", "")[:60] for e in obs.get("elements", []) if e.get("required") and not e.get("value")
                                   and not e.get("checked") and not e.get("selected_text")][:8],
                "results": [{k: r.get(k) for k in ("id", "ok", "error", "kept")} for r in (body.get("results") or [])][:12],
                "reply": {k: (v if k != "actions" else [{x: a.get(x) for x in ("type", "id", "value")} for a in v][:12])
                          for k, v in (res or {}).items() if k in ("actions", "wait", "done", "status", "note", "ask")},
                "last_note": ((s or {}).get("log") or [{}])[-1].get("text", "")[:160] if isinstance(s, dict) else "",
                "ai_s": (s or {}).get("ai_secs") if isinstance(s, dict) else None}
        d = DATA / "traces"; d.mkdir(exist_ok=True)
        f = d / f"app_{app_id}.jsonl"
        if not f.exists() or f.stat().st_size < 400_000:
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


_TRACE_IDS: dict = {}


def step(body: dict) -> dict:
    sid = body.get("sid") or ""
    if sid in SESSIONS:
        _TRACE_IDS[sid] = SESSIONS[sid]["app_id"]
    res = _step(body)
    _trace(sid, body, res)
    s = SESSIONS.get(body.get("sid") or "")
    if s and isinstance(res, dict):                 # boxes a file went into are never asked about again
        s["uploaded_ids"] = s.get("uploaded_ids", set()) | {a.get("id") for a in res.get("actions") or [] if a.get("type") == "upload"}
    if s and STATE.get("watch") == s["app_id"] and isinstance(res, dict):
        STATE.pop("watch", None); STATE.pop("focus_app", None); res["focus"] = True
    return res


def _step(body: dict) -> dict:
    s = SESSIONS.get(body.get("sid") or "")
    if not s:
        return {"done": True, "status": "unknown session"}
    obs, shot = body.get("obs") or {}, body.get("shot")
    s["last_contact"] = time.time()
    if body.get("tab"):
        STATE.setdefault("tabs", {})[s["app_id"]] = body["tab"]
    if s.get("cancelled"):
        st, note = s["cancelled"]
        SESSIONS.pop(s["sid"], None); STATE["last_finish"] = time.time(); A.CAPTCHA_STATE.clear()
        STATE["recent"] = ([{"company": s["job"]["company"], "title": s["job"]["title"], "status": st, "app_id": s["app_id"],
                             "note": note, "at": db.ts(), "secs": int(time.time() - s["started"])}] + STATE["recent"])[:8]
        return {"done": True, "status": st, "close_tab": True}
    key, pb = for_url(obs.get("url", ""), s["job"]["ats"])
    if key != s["play_key"]:                      # moved to another site (e.g. LinkedIn -> Google Form): new instructions
        s["play_key"], s["play"] = key, pb
        if s.get("host"):                         # left the first site (e.g. LinkedIn -> the employer's own form): full time there
            s["site_started"], s["ai_total_site"] = time.time(), 0
        s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=_hint(pb, s["job"]))
        s["fps"].clear()
        _say(s, line=f"Now on a {key.replace('googleforms', 'Google Form').replace('msforms', 'Microsoft Form')} page: following its rules")
    s["step"] += 1
    for r in body.get("results") or []:
        el = s["last_els"].get(r.get("id"), {})
        s["history"].append({"step": s["step"] - 1, "did": r.get("type"), "on": el.get("label", r.get("id")),
                             "ok": r.get("ok"), **({"error": r.get("error")} if r.get("error") else {})})
    play, job, text = s["play"], s["job"], obs.get("text", "")
    url = obs.get("url", "")
    s["url"], s["host"] = url, urlparse(url).netloc
    for r in body.get("results") or []:
        if r.get("ok") is False:
            _say(s, line=f"Couldn't do that ({r.get('error', '')[:80]}); trying another way")
            m = re.search(r"\((?:options|saw): (.+?)( \.\.\.)?\)$", r.get("error") or "")
            el = s["last_els"].get(r.get("id"), {})
            if m and el:                          # the dropdown's real choices: kept for this field
                s.setdefault("seen_options", {})[el.get("label") or r.get("id")] = [o.strip() for o in m.group(1).split(" | ") if o.strip()]
    if s["step"] > CONFIG["apply"].get("max_steps", 30):
        return _needs(s, "gave up after too many steps", "stuck")

    # 1) sent?
    if s["final_clicked"]:
        _say(s, "Checking the site's confirmation")
        proof = _confirmed(obs.get("body_text") or text, play)
        if proof:
            return _end(s, "applied", "", proof)
    # 2) hard stops
    if A.CLOSED_RE.search(text):
        return _end(s, "skipped", "job is closed", close_tab=True)
    if s["step"] <= 2 and A.ALREADY_RE.search(text):
        return _end(s, "applied", "already applied earlier", "already applied (site says so)")
    pw = [e for e in obs.get("elements", []) if e.get("kind") == "password"]
    if A.LOGIN_URL_RE.search(url) or pw:
        user = [e for e in obs.get("elements", []) if e.get("kind") in ("email", "text") and e.get("value")]
        btn = next((e for e in obs.get("elements", []) if e.get("kind") in ("button", "link") and not e.get("disabled")
                    and re.fullmatch(r"(sign ?in|log ?in|login|continue|next|submit)", (e.get("label") or "").strip(), re.I)), None)
        if pw and all(e.get("filled") for e in pw) and user and btn and s.get("signin_tries", 0) < 2 and \
                not any(re.search(r"confirm|verify|re-?enter", e.get("label") or "", re.I) for e in pw):
            s["signin_tries"] = s.get("signin_tries", 0) + 1     # Edge filled your saved sign-in: just press it
            _say(s, "Signing in with the details Edge saved", f"Clicked '{btn['label']}' (your saved sign-in)")
            return {"actions": [{"type": "click", "id": btn["id"]}]}
        who = urlparse(url).netloc.replace("www.", "") or A.site_key(job)
        if re.search(r"successfactors|sapsf\.com|taleo|icims|oraclecloud|myworkdayjobs|brassring|avature", url, re.I) and not pw:
            return _needs(s, f"{who} needs an account on that company's own careers site: create it / sign in once yourself, "
                             f"then Retry", "manual")
        why = ("save your sign-in in Edge once (it fills it in next time and the agent presses Sign In)"
               if pw else "sign in once in this browser")
        return _needs(s, f"{who} wants you to sign in: {why}, then click Retry", "login")
    # 3) CAPTCHA. The agent never solves one. It fills EVERYTHING ELSE first, then parks the tab for you (one code to
    #    type + Submit); the extension watches that tab and marks the job sent when the site confirms. A challenge that
    #    only pops up after the final click gets a few seconds to clear by itself first.
    cfields = [e for e in obs.get("elements", []) if e.get("kind") not in ("button", "link") and not e.get("value")
               and A.CAPTCHA_FIELD_RE.search(" ".join(str(e.get(k) or "") for k in ("label", "placeholder", "question")))]
    if s.get("ask"):
        r = _ask_step(s, obs, cfields)
        if r is not None:
            return r
    if cfields or obs.get("captcha"):
        if not s.get("captcha_seen"):
            _say(s, line="This form has a CAPTCHA: filling everything else first, then it's yours to finish")
        s["captcha_seen"] = True
    if obs.get("captcha") and s["final_clicked"]:
        wait = CONFIG["apply"].get("captcha_handoff_seconds", 25)   # then it's yours: the queue doesn't wait
        if not s["captcha_since"]:
            s["captcha_since"] = time.time()
            notify.send(f"CAPTCHA at {job['company']}: if it doesn't clear by itself in a few seconds, it waits for you in "
                        f"Queue > Needs you (tab left open) and the agent goes on with the next job")
        A.CAPTCHA_STATE.update({"company": job["company"], "title": job["title"], "since": s["captcha_since"],
                                "until": s["captcha_since"] + wait})
        _say(s, "Waiting for you to solve a CAPTCHA in the tab", None if s["log"] and "CAPTCHA" in s["log"][-1]["text"]
             else "Site showed a CAPTCHA: tab brought to the front for you")
        if time.time() - s["captcha_since"] > wait:
            return _ask_captcha(s, cfields, obs)
        return {"wait": 3000, "captcha": True}
    if s["captcha_since"]:
        s["captcha_since"] = None; A.CAPTCHA_STATE.clear()
    if obs.get("human_clicks"):
        s.setdefault("your_clicks", []).extend(obs["human_clicks"])
    _see(s, obs)                                     # every step, including while you're in control
    # your turn (after your Retry the agent got stuck): it only watches; your Submit is recognised and it learns your way
    if s.get("handed"):
        proof = _confirmed(obs.get("body_text") or text, play)
        if proof:
            return _end(s, "applied", "", f"{proof} (you finished it; the agent learned your way)")
        if obs.get("human_active") or time.time() - s["handed"] < 240:
            s["fps"].clear()
            return {"wait": 2000}
        s["handed"] = None
        return _needs(s, "you didn't take over within 4 min: left in Needs you", "stuck")
    # you're using the page: the agent stops and watches; that time never counts against it (no time limit, no "stuck")
    now_t = time.time()
    if obs.get("human_active"):
        s["human_secs"] = s.get("human_secs", 0) + (now_t - s.get("last_human_tick", now_t) if s.get("last_human_tick") else 2.5)
        s["last_human_tick"] = now_t
        s["fps"].clear()
        _say(s, "You're in control: the agent is watching and learning", None if s["log"] and "You're in control" in s["log"][-1]["text"]
             else "You took over: the agent stopped, keeps what you fill, and carries on when you leave the page")
        return {"wait": 1500}
    s["last_human_tick"] = None
    # 4b) time limit per application: never let one form hold up the line
    cap = int(CONFIG["apply"].get("max_seconds_per_application", 150))
    used = time.time() - s.get("site_started", s["started"]) - s.get("ai_total_site", 0) - s.get("human_secs", 0)
    if (used > cap or time.time() - s["started"] - s.get("human_secs", 0) > 3 * cap) and not s.get("final_clicked") and not s.get("manual"):
        return _needs(s, f"took over {cap // 60} min {cap % 60:02d} s: set aside so the next job could go", "stuck")
    # 4a) the page itself says the job is gone (404, "you've gone too far", "no longer available"): closed, not stuck
    head = (obs.get("title", "") + " " + text[:4000])
    m_dead = DEAD_PAGE.search(head)
    if not m_dead and s["step"] <= 2 and CLOSED_URL.search(url) and not CLOSED_URL.search(s["job"].get("url") or "") \
            and not [e for e in obs.get("elements", []) if e.get("kind") in ("email", "tel", "file", "textarea")]:
        return _end(s, "skipped", "closed: the site sent the job link back to its job list (the posting is gone)", close_tab=True)
    weak = m_dead and re.fullmatch(r"404|.*not found.*|.*doesn'?t exist.*|.*gone too far.*", m_dead.group(0), re.I)
    form = [e for e in obs.get("elements", []) if e.get("kind") in ("email", "tel", "file", "textarea")]
    if m_dead and (not weak or not form):         # "not accepting applications" etc.: leave at once; a bare 404 only without a form
        db.site_result(A.site_key(s["job"]), True)            # a closed job says nothing bad about the site
        return _end(s, "skipped", f"closed: the page says \"{m_dead.group(0)[:60]}\" (moved on to the next job)", close_tab=True)
    # 4) you're typing on the agent's page: wait (no AI call, not counted as stuck), then carry on from where you left off
    if obs.get("human_active"):
        _say(s, "You're filling the form: the agent waits, then carries on", None if s["log"] and "You're filling" in s["log"][-1]["text"]
             else "You took over a field: the agent keeps your answers and carries on when you pause")
        s["fps"].clear()
        return {"wait": 2500}
    if obs.get("human_fields", 0) > s.get("human_fields", 0):
        s["human_fields"] = obs["human_fields"]; s["fps"].clear()      # you changed something: that's progress, not stuck
        s["history"].append({"step": s["step"], "note": "The candidate filled some fields themselves (by_you: true). Keep "
                             "those exactly as they are and carry on with everything else."})
    # 5) stuck detector
    fp = hashlib.md5(json.dumps([urlparse(url).path, [(e.get("label"), e.get("value"), e.get("checked"))
                                                      for e in obs.get("elements", [])], text[:400]]).encode()).hexdigest()
    s["fps"].append(fp)
    if s["fps"][-3:].count(fp) >= 3:
        if s.get("captcha_seen") and not s.get("captcha_answered"):
            return _ask_captcha(s, cfields, obs)  # everything it could fill is filled; only the CAPTCHA is left
        if not s.get("rescued"):
            s["rescued"] = True; s["fps"].clear()
            s["history"].append({"step": s["step"], "note": "RESCUE: the last 3 tries changed nothing on this page. Look for "
                                 "what blocks it: an error message, an empty required field, a field further down "
                                 "(scroll), a consent box, a different button (Continue / Save / Next / Submit), or a "
                                 "pop-up to close. Try a DIFFERENT approach than before."})
            _say(s, "Rescuer took over", "Rescuer took over this form with the stronger model (the page stopped changing)")
        return _needs(s, "stuck: the page stopped changing after 3 tries", "stuck")
    els = {e["id"]: e for e in obs.get("elements", [])}
    s["last_els"] = els
    # 5) resume first, always
    if url not in s["uploaded"]:
        files = [e for e in obs.get("elements", []) if e.get("kind") == "file" and not e.get("has_file")]
        other = re.compile(r"cover|transcript|portfolio|certificate|sample|writing|id proof|identity|marksheet|photo|"
                           r"passport|aadhaar|pan card|degree|recommendation|reference|work sample|other", re.I)
        pick = [e for e in files if A.RESUME_WORDS.search(f"{e.get('label','')} {e.get('accept','')}")] or \
            [e for e in files if not other.search(f"{e.get('label','')} {e.get('question','')}")][:1]   # a plain "Attach" box
        if pick:
            s["uploaded"].add(url)
            _say(s, "Attaching your resume", "Attached your resume")
            return {"actions": [{"type": "upload", "id": pick[0]["id"]}]}
    # 6) ask the AI what to do on this screen
    nfields = sum(1 for e in obs.get("elements", []) if e.get("kind") not in ("button", "link"))
    _say(s, f"Reading page {s['step']} on {s['host']} ({nfields} fields)")
    cids = {e["id"] for e in cfields}
    state = {"step": s["step"], "url": url, "title": obs.get("title"), "in_dialog": obs.get("in_dialog"),
             "errors": obs.get("errors", []), "visible_text": text,
             "elements": [e for e in obs.get("elements", []) if e["id"] not in cids],
             **({"captcha_on_page": "This page has a CAPTCHA that the CANDIDATE will solve. Fill EVERY other field "
                 "(required and optional) and tick required consent boxes. Do NOT touch the CAPTCHA and do NOT click the "
                 "final submit button: when everything else is filled, return no actions and outcome 'captcha'."}
                if s.get("captcha_seen") and not (s.get("captcha_answered") and not cfields) else {}),
             "history": s["history"][-10:], "final_submit_already_clicked": s["final_clicked"]}
    for e in obs.get("elements", []):             # dropdowns that hide their choices until opened: the ones we saw
        seen = (s.get("seen_options") or {}).get(e.get("label"))
        if seen and not e.get("options"):
            e["options"] = seen[:40]
    _see(s, obs)
    # apply or leave: 5 steps on one page with nothing filled and no new page = it can't apply here, next job
    pg = s.setdefault("page_steps", {}); key_pg = url.split("?")[0].split("#")[0]
    pg[key_pg] = pg.get(key_pg, 0) + 1
    if pg[key_pg] > 5 and not s.get("filled") and not s.get("final_clicked") and not s.get("manual"):
        return _needs(s, "couldn't find a way to apply on this page after 5 tries: moved on to the next job", "stuck")
    # pay stated on the job page itself (top of the page, not the "similar jobs" list): below your floor -> leave now
    if s["step"] <= 2 and not s.get("pay_checked"):
        s["pay_checked"] = True
        from .filters import pay_ok
        from .jobfilters import get as _jf
        floor = int(_jf().get("min_pay_inr") or 0)
        ok_pay, why_pay = (True, "")
        if floor:
            from . import filters as _F
            old_floor = _F.S.get("min_monthly_pay_inr"); _F.S["min_monthly_pay_inr"] = floor
            try:
                ok_pay, why_pay = pay_ok({"title": job.get("title", ""), "description": (obs.get("text") or "")[:1800]})
            finally:
                _F.S["min_monthly_pay_inr"] = old_floor
        if not ok_pay:
            return _end(s, "skipped", f"not going ahead: {why_pay}", close_tab=True)
    # a button clicked twice with nothing changing is taken off the list (no loops on a badge / menu)
    clicks = s.setdefault("clicks", {})
    for r in body.get("results") or []:
        el = s["last_els"].get(r.get("id"), {})
        if r.get("type", "click") == "click" and el.get("kind") in ("button", "link"):
            k = f"{url.split('?')[0]}|{el.get('label')}"
            clicks[k] = clicks.get(k, 0) + 1
    dead = {k.split("|", 1)[1] for k, n in clicks.items() if n >= 2 and k.startswith(url.split("?")[0] + "|")}
    if dead:
        gone = lambda e: e.get("kind") in ("button", "link") and e.get("label") in dead
        obs["elements"] = [e for e in obs.get("elements", []) if not gone(e)]
        state["elements"] = [e for e in state["elements"] if not gone(e)]
        s["history"].append({"step": s["step"], "did": "note", "ok": False, "error": "Clicked twice with no progress, so "
                             "removed: " + "; ".join(sorted(dead))[:200] + ". Find the real Apply / Next / Submit button."})
    # documents: the resume goes in by itself; a cover letter box gets the Prepper's note as a file; any OTHER document
    # (transcript, portfolio, ID, certificate...) is asked from you at once: upload it, or skip this job
    import base64 as _b64
    from .apply import quickfill
    for e in obs.get("elements", []):
        if e.get("kind") != "file" or e.get("value") or e.get("disabled"):
            continue
        lab = (e.get("label") or e.get("question") or "").strip()
        labl = f"{e.get('label') or ''} | {e.get('question') or ''} | {e.get('name') or ''}".lower()
        own = (e.get("label") or "").lower()
        if (quickfill.RESUME.search(own) and not quickfill.NOT_RESUME.search(own)) or \
                (quickfill.RESUME.search(labl) and not re.search(r"cover|transcript|portfolio|certificate|sample|id proof|marksheet", own)):
            continue                                     # the Filler attaches your resume
        uploaded = {h.get("on") for h in s.get("history", []) if h.get("did") == "upload" and h.get("ok")}
        if lab in s.get("files_done", set()) or e.get("id") in s.get("uploaded_ids", set()) or \
                (e.get("label") or "") in uploaded or (e.get("question") or "") in uploaded:
            continue
        if re.search(r"cover", labl):
            note = ((s["facts"].get("PREPARED_FOR_THIS_JOB") or {}).get("cover_note") or "").strip()
            if note:
                s["files_done"] = s.get("files_done", set()) | {lab}
                body = f"{note}\n\n{(s['facts'].get('PROFILE') or {}).get('name') or ''}".strip()
                _say(s, "Attaching a cover letter", "Attached the cover letter written for this job")
                return {"actions": [{"type": "upload", "id": e["id"], "b64": _b64.b64encode(body.encode()).decode(),
                                     "name": "Cover_Letter.txt", "mime": "text/plain"}]}
            if not (e.get("required") or "*" in lab):
                continue
        elif not (e.get("required") or "*" in lab):
            continue                                     # optional extra document: left empty
        return _ask(s, "file", [{"label": lab[:300] or "Document", "kind": "file", "options": [], "id": e["id"]}],
                    note="This application wants a document the agent doesn't have. Upload it and the agent attaches it "
                         "and carries on, or skip this job.")
    # the Opener: a job page with a clear Apply button and nothing to fill -> click it, no AI needed
    SEARCHY = re.compile(r"search|keyword|job title|what|where|location|city, state|find jobs|^q$|^l$", re.I)
    fillable = [e for e in obs.get("elements", []) if e.get("kind") in TEXTY | {"file", "radio", "checkbox"} and not e.get("disabled")
                and not SEARCHY.search(" ".join(str(e.get(k) or "") for k in ("label", "placeholder", "name")))]
    ctas = [e for e in obs.get("elements", []) if e.get("cta") and not e.get("disabled") and re.match(r"(easy |quick )?apply|i'?m interested|start", e.get("label", ""), re.I)]
    if ctas and not fillable and not s.get("final_clicked"):
        e = sorted(ctas, key=lambda x: (not re.fullmatch(r"(easy |quick )?apply( now)?", x["label"], re.I), len(x["label"])))[0]
        k = f"{url.split('?')[0]}|{e['label']}"
        if clicks.get(k, 0) < 3:
            _role(s, "Filler", f"clicked '{e['label']}' on the job page")
            _say(s, "Opening the application", f"Clicked '{e['label']}'")
            s["last_els"] = {x.get("id"): x for x in obs.get("elements", [])}
            return {"actions": [{"type": "click", "id": e["id"]}]}
        # clicked the apply button 3x and still no form to fill: this posting's apply doesn't open a form here
        # (SmartRecruiters & co. sometimes send you to the company's own site). Don't flail at cookie/nav links —
        # hand it to you so the agent can WATCH your click path and learn it, instead of guessing.
        return _needs(s, f"clicked '{e['label']}' but no application form opened — this posting likely applies on the "
                         f"company's own site. Take over once and the agent learns the path.", "stuck")
    # the Filler: standard fields straight from your answer bank, no AI wait (each field once per page)
    from .apply import quickfill
    qdone = s.setdefault("quick_done", {}).setdefault(url.split("?")[0], set())
    qa, qn = quickfill.plan(obs.get("elements", []), s["facts"], qdone, s["job"]["company"]) \
        if CONFIG["apply"].get("quick_fill", True) else ([], [])
    for e in obs.get("elements", []):             # the site flagged a box ("Invalid input"): re-type it in the format it wants
        if e.get("error") and e.get("value") and not e.get("by_you"):
            fixed = quickfill.fit_value(e, e["value"])
            k = f"fix|{e.get('label')}|{fixed}"
            if fixed != e["value"] and k not in qdone:
                qdone.add(k); qa = [x for x in qa if x.get("id") != e["id"]] + [{"type": "fill", "id": e["id"], "value": fixed}]
                qn = qn + [f"fixed format: {str(e.get('label'))[:30]}"]
    by_id = {e.get("id"): e for e in obs.get("elements", [])}
    for x in qa:
        if x.get("type") == "fill":
            x["value"] = quickfill.fit_value(by_id.get(x["id"], {}), x["value"])
    if qa:
        _role(s, "Filler", f"filled {len(qn)} standard fields instantly ({', '.join(qn[:4])}{'...' if len(qn) > 4 else ''})")
        _say(s, f"Filler: {len(qn)} standard fields from your answers")
        covered = {a.get("id") for a in qa}
        rest = [e for e in obs.get("elements", []) if e.get("id") not in covered and e.get("kind") in TEXTY | {"select", "combobox"}
                and not (e.get("value") or e.get("selected_text")) and not e.get("disabled") and not e.get("by_you")
                and (e.get("required") or "*" in (e.get("label") or ""))]
        if not rest:
            return {"actions": qa}                       # the Filler knew every field: no AI needed
        # some fields only the AI can answer: ask it now, then fill ALL of them in one pass, top to bottom
        planned = {a["id"]: a.get("value") for a in qa if a.get("type") in ("fill", "select")}
        state["elements"] = [({**e, "value": planned[e["id"]], "note": "filled by the Filler: leave it"} if e.get("id") in planned
                              else e) for e in state.get("elements", [])]       # copies: the page itself is untouched
        s["filler_qa"] = qa
    else:
        s["filler_qa"] = []
    _role(s, "Writer", "answering the questions on this page")
    from . import llm as _llm
    _llm.AGENT["active_until"] = time.time() + 90
    t_ai = time.time()
    try:
        d = chat_json(s["system"], s["job_line"] + "\n\nSCREEN:\n" + json.dumps(state, ensure_ascii=False), priority=True,
                      smart=CONFIG["apply"].get("agent_smart_model", True) or s.get("rescued"),
                      image_b64=shot if CONFIG["apply"].get("use_vision", True) or s.get("rescued") else None)
    except Exception as e:
        s["ai_fail"] = s.get("ai_fail", 0) + 1
        STATE["ai_error"], STATE["ai_error_at"] = str(e)[:300], time.time()      # shown on the dashboard if it keeps happening
        fq = s.pop("filler_qa", None)
        if fq:                                       # the AI is busy: at least the known fields go in now
            return {"actions": fq}
        if s["ai_fail"] <= 4:                       # AI busy or all keys resting for a minute: wait and try again
            _say(s, "AI busy: waiting a moment, then carrying on",
                 None if s["log"] and "AI busy" in s["log"][-1]["text"] else f"AI was busy ({str(e)[:60]}): waiting, then carrying on")
            s["step"] -= 1
            return {"wait": 15000 * s["ai_fail"]}
        return _needs(s, f"AI unavailable: {str(e)[:150]}", "error")
    s["ai_fail"] = 0
    STATE["ai_ok_at"] = time.time()
    s["ai_secs"] = round(time.time() - t_ai, 1)                  # how long the AI took (in the trace)
    s["thought"] = (d.get("thought") or "")[:400]                # why it does what it does (Admin > Live, replay)
    s["actor"] = "Writer (AI)"
    s["ai_total"] = s.get("ai_total", 0) + s["ai_secs"]
    s["ai_total_site"] = s.get("ai_total_site", 0) + s["ai_secs"]
    fq = s.pop("filler_qa", None) or []
    if fq:                                           # the Filler's fields and the AI's, merged into one top-to-bottom pass
        mine = {a.get("id") for a in fq}
        d["actions"] = fq + [a for a in (d.get("actions") or []) if a.get("id") not in mine]
    qs = d.get("unknown_questions") or []
    if any(A.CAPTCHA_FIELD_RE.search(str(q)) for q in qs):
        return {"wait": 3000, "captcha": True}
    qs = A.real_questions(qs, job, obs.get("elements", []))
    for q in qs:
        db.add_question(q, s["app_id"], company=job["company"])
        _say(s, line=f"New question it can't answer from your facts: '{str(q)[:80]}'")
    for da in d.get("drafted_answers") or []:
        if isinstance(da, dict) and da.get("question") and da.get("answer"):
            db.add_question(da["question"], s["app_id"], draft=str(da["answer"]), company=job["company"])
            _say(s, line=f"New question, answered from your resume (saved to Questions): '{str(da['question'])[:70]}'")
    out = d.get("outcome")
    if out == "submitted" and (s["final_clicked"] or _confirmed(obs.get("body_text") or text, play)):
        return _end(s, "applied", "", _confirmed(obs.get("body_text") or text, play) or "site showed a confirmation")
    if out == "already_applied":
        return _end(s, "applied", "already applied earlier", "already applied (site says so)")
    page_text = (obs.get("body_text") or text or "")[:6000]
    if out == "closed":
        if A.CLOSED_RE.search(page_text) or DEAD_PAGE.search(page_text):
            return _end(s, "skipped", "not going ahead: the job page says it is closed", close_tab=True)
        out = None                                # the page doesn't say so: keep applying
        s["history"].append({"step": s["step"], "did": "note", "ok": False, "error": "The page does NOT say the job is "
                             "closed. Do not stop: fill the form and submit it."})
    if out == "login_required":
        return _needs(s, f"{A.site_key(job)} wants you to sign in or create an account", "login")
    if out == "captcha":
        if s.get("captcha_seen") and s["step"] >= 2:
            return _ask_captcha(s, cfields, obs)
        return {"wait": 3000}
    if out == "needs_human":
        if qs:
            byq = {(e.get("question") or e.get("label") or "").strip().lower(): e for e in obs.get("elements", [])}
            fields = []
            for q in qs[:5]:
                e = byq.get(str(q).strip().lower(), {})
                fields.append({"label": str(q)[:300], "kind": e.get("kind", "text"), "options": e.get("options") or []})
            return _ask(s, "question", fields)
        if NOT_ELIGIBLE.search(page_text):          # only what the SITE says, never the AI's own guess
            return _end(s, "skipped", "not going ahead: " + (d.get("thought") or "the site turned it down")[:160], close_tab=True)
        return _needs(s, f"agent stopped: {d.get('thought', '')}", "stuck")
    order = {e.get("id"): i for i, e in enumerate(obs.get("elements", []))}
    keep = []
    for a in (d.get("actions") or []):
        el = els.get(a.get("id"), {})
        if a.get("type") in ("fill", "select") and (A.CAPTCHA_FIELD_RE.search(" ".join(str(el.get(k) or "") for k in
                                                     ("label", "placeholder", "question"))) or CAPTCHA_LIKE.search(el.get("label") or "")):
            continue                                     # a CAPTCHA box: only the code YOU type for THIS one goes in
        has = (el.get("selected_text") or el.get("value") or "").strip()
        if a.get("type") in ("fill", "select") and has and not el.get("error") and \
                not re.fullmatch(r"select\.*|choose.*|--.*|please select.*", has, re.I):
            continue                                     # already filled (by you or the agent): never re-edited
        keep.append(a)
    fills = sorted([a for a in keep if a.get("type") in ("fill", "select", "check", "upload")], key=lambda a: order.get(a.get("id"), 9999))
    d["actions"] = fills + [a for a in keep if a.get("type") not in ("fill", "select", "check", "upload")]   # boxes first, then the button
    actions = []
    targeted = {a.get("id") for a in (d.get("actions") or []) if a.get("type") in ("fill", "select", "check", "upload")}
    for a in (d.get("actions") or [])[:30]:
        el = els.get(a.get("id"), {})
        if a.get("type") == "click" and el.get("group"):
            left = empty_fields(obs.get("elements", []), el["group"], skip_ids=targeted | cids)
            if left:
                s["blocked"] = s.get("blocked", 0) + 1
                names = [f.get("question") or f.get("label") or f.get("placeholder") or f["id"] for f in left][:12]
                must = [f for f in left if f.get("required") or "*" in str(f.get("label", "")) + str(f.get("question", ""))
                        or CONSENT.search(str(f.get("label", "")))]
                if s["blocked"] >= 3 and must:      # it really can't answer these: ask YOU in the dashboard
                    s["blocked"] = 0
                    return _ask(s, "question", [{"label": str(f.get("question") or f.get("label") or f.get("placeholder"))[:300],
                                                 "kind": "select" if f.get("options") else "text",
                                                 "options": f.get("options") or []} for f in must[:5]])
                _role(s, "Reviewer", f"held Submit: {len(names)} field{'s' if len(names) != 1 else ''} still empty")
                if must or s["blocked"] == 1:       # required ones: always; optional ones: one reminder, then it may go on
                    s["history"].append({"step": s["step"], "did": "click", "on": el.get("label"), "ok": False,
                                         "error": "NOT clicked: fill these empty fields first: " + "; ".join(map(str, names))
                                                  + ("" if must else " (optional: fill only what FACTS give you; leave the rest "
                                                                     "empty and click again)")})
                    _say(s, "Filling every field before moving on", f"Held back '{el.get('label')}': {len(left)} field(s) still empty")
                    break
            s["blocked"] = 0
        final = bool(a.get("final_submit")) or (a.get("type") == "click" and re.search(r"submit|send application", el.get("label", ""), re.I))
        if final and s.get("captcha_seen") and (cfields or obs.get("captcha")):
            return {"actions": actions} if actions else _ask_captcha(s, cfields, obs)
        if final:
            bad = _bad_location(obs.get("review") or [])
            if bad:
                return _needs(s, f"pre-submit check: '{bad['label']}' says '{bad['value']}' (not India)", "error")
            _say(s, "Reviewer: checking the form before Submit", "Reviewer: location, required fields and consent checked")
            if CONFIG["apply"].get("dry_run"):
                s["answers"] += [{"q": els.get(x.get("id"), {}).get("question") or els.get(x.get("id"), {}).get("label"),
                                  "a": x.get("value", True)} for x in actions if x.get("type") in ("fill", "select", "check")]
                return _end(s, "approved", "dry run OK: filled, not submitted")
            s["final_clicked"] = True
            _role(s, "Tracker", "Submit clicked: watching for the confirmation")
        if a.get("type") == "fill" and el:
            a["value"] = quickfill.fit_value(el, a.get("value"))      # the format the box accepts
        if a.get("type") in ("fill", "select", "check") and el:
            s["answers"].append({"q": el.get("question") or el.get("label"), "a": a.get("value", True)})
            s["filled"] += 1
        _say(s, "Submitting the application" if final else ("Moving to the next page" if a.get("type") == "click" else "Filling the form"),
             ("Submitting the application: " if final else "") + _describe(a, el))
        actions.append(a)
        if a.get("type") == "click":
            break
    return {"actions": actions or [{"type": "wait"}]}


TEXTY = {"text", "email", "tel", "number", "url", "date", "textarea", "select", "combobox", "contenteditable", "input",
         "datetime-local", "month", "time"}
CONSENT = re.compile(r"agree|accept|consent|terms|privacy|i confirm|i certify|declar", re.I)


def empty_fields(elements, group, skip_ids=()):
    """Fields of this form that are still empty: text boxes, dropdowns still on 'Select', radio groups with nothing
    picked, unticked consent / required boxes. (CAPTCHA boxes and already-attached files don't count.)"""
    same = [e for e in elements if e.get("group") == group and not e.get("disabled")
            and (e["id"] not in skip_ids or e.get("kind") == "radio")]
    out, radios = [], {}
    for e in same:
        k = e.get("kind")
        if k in TEXTY:
            val = str(e.get("value") or "").strip()
            sel = str(e.get("selected_text") or "")
            if (not val or val in ("0", "-1") and k == "select" or re.match(r"^(select|choose|--|please)", sel, re.I) and k == "select") \
                    and not re.search(r"search", f"{e.get('label','')} {e.get('placeholder','')}", re.I):
                out.append(e)
        elif k == "radio":
            radios.setdefault(e.get("question") or e.get("label"), []).append(e)
        elif k == "checkbox" and not e.get("checked") and (e.get("required") or CONSENT.search(e.get("label", ""))):
            out.append(e)
    for q, opts in radios.items():
        if not any(o.get("checked") or o["id"] in skip_ids for o in opts):
            out.append({**opts[0], "label": q or opts[0].get("label"), "kind": "radio group"})
    return out


def _bad_location(review):
    for f in review:
        v = (f.get("value") or "").lower()
        if A.INDIA_RE.search(v) or re.search(r"\bremote\b", v) or any(c in v for c in A.INDIAN_CITIES):
            continue
        if any(re.search(rf"\b{re.escape(c)}\b", v) for c in A.FOREIGN) or re.search(r"\bcountry\b|^what is your location", f.get("label", ""), re.I):
            return f
    return None


def finish(body: dict) -> dict:
    s = SESSIONS.get(body.get("sid") or "")
    if not s:
        return {"ok": True}
    st = body.get("status") or "needs_you"
    if st == "needs_you":
        return _needs(s, body.get("note") or "stopped", "error")
    return _end(s, st, body.get("note") or "")
