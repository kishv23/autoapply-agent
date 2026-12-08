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
from .settings import CONFIG, load_answers, load_profile

SESSIONS: dict[str, dict] = {}
NOT_ELIGIBLE = re.compile(r"not eligible|ineligible|profile (was |is |has been )?rejected|doesn'?t meet|do(es)? not meet|"
                          r"only (caters|for|accept\w*) .{0,30}(senior|experienced|leadership)|no longer accepting|"
                          r"position (has been )?(filled|closed)|not (hiring|accepting)", re.I)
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


def hello(body: dict) -> dict:
    from . import scheduler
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
    slots = {lane: max(0, size[lane] - busy[lane]) for lane in size} if can else {"careers": 0, "portal": 0}
    if can and not STATE["priority"]:
        lo, hi = CONFIG["ramp"]["delay_seconds"]
        if time.time() - STATE["last_finish"] < random.uniform(lo, hi) and SESSIONS:
            slots = {k: min(v, 1) for k, v in slots.items()}     # a short breath between starts
    if STATE["priority"] and not any(slots.values()):
        slots["careers"] = 1                                    # you clicked Apply: it goes even if the team is full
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
or work permit they can't meet (outside India and not remote-from-India), a core skill or language the job says is
required and PROFILE clearly lacks. A missing nice-to-have is not a blocker."""


def _prepare(sid: str):
    """The Prepper: reads the job description once, so every page of the form can be answered in one go."""
    s = SESSIONS.get(sid)
    if not s:
        return
    try:
        prep = chat_json(PREP_SYS, json.dumps({"PROFILE": s["facts"]["PROFILE"], "JOB": s["job_line"]}, ensure_ascii=False)[:9000])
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
        if not s.get("manual") and not s.get("final_clicked") and (blockers or (fit_score is not None and fit_score < min_fit)):
            why = "; ".join(blockers) or fit.get("why") or "weak match for your profile"
            note = f"weak fit ({fit_score if fit_score is not None else '?'}/100): {why[:200]}"
            s["cancelled"] = ("skipped", note)
            db.set_status(s["app_id"], "skipped", note)
            _say(s, line=f"Prepper: skipping, low chance of a shortlist ({why[:120]})")
            return
        if fit_score is not None:
            s["fit"] = fit_score
        s["facts"]["PREPARED_FOR_THIS_JOB"] = prep
        s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=s["play"]["hint"])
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
    from .apply import runner
    lane = body.get("lane")
    with _LOCK:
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
            job = next((j for j in picked if _portal_wait_ok(j) and free(j)), None)
            if picked and not job:
                return {"none": "pausing a few minutes between job-portal applications"}
        if not job:
            return {"none": "nothing queued"}
        sid = uuid.uuid4().hex[:12]
        play = for_site(job["ats"])
        facts = {"PROFILE": load_profile(), "ANSWERS": load_answers(), "LEARNED_ANSWERS": db.learned_answers()}
        facts["PHONE"] = phone_facts(facts["ANSWERS"], facts["PROFILE"])
        SESSIONS[sid] = {"sid": sid, "job": job, "app_id": job["app_id"], "step": 0, "history": [], "fps": [], "answers": [],
                         "final_clicked": False, "uploaded": set(), "captcha_since": None, "manual": manual, "play": play,
                         "system": A.DECIDE_SYS.format(facts=json.dumps(facts, ensure_ascii=False), hint=play["hint"]),
                         "job_line": f"JOB: {job['title']} at {job['company']} ({job.get('location') or ''})\n"
                                     f"{(job.get('description') or '')[:1500]}", "last_els": {},
                         "started": time.time(), "stage": "Opening the job in a new tab", "pct": 3, "log": [],
                         "url": job.get("apply_url") or job["url"], "host": "", "filled": 0,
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
        tasks.log(f"-> [{job['app_id']}] {job['title']} @ {job['company']} (in your browser, new tab)")
        return {"sid": sid, "url": job.get("apply_url") or job["url"], "company": job["company"], "title": job["title"],
                "max_steps": CONFIG["apply"].get("max_steps", 30)}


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


def _end(s, status, note, proof="", close_tab=True):
    app_id = s["app_id"]
    if status == "applied":
        db.set_status(app_id, "applied", f'sent by agent · confirmation: "{proof}"' if proof else "sent by agent",
                      applied_at=db.ts(), answers=json.dumps(s["answers"]))
        db.site_result(A.site_key(s["job"]), True)
        if s["job"]["channel"] in CONFIG.get("connections", {}):
            db.set_connection(s["job"]["channel"], "connected", "last application went through")
    else:
        db.set_status(app_id, status, note, force=True, answers=json.dumps(s["answers"]),
                      **({"need": s.get("need")} if status == "needs_you" and s.get("need") else {}))
    tasks.log(f"   [{app_id}] {status}: {note or proof}"[:300])
    STATE["recent"] = ([{"company": s["job"]["company"], "title": s["job"]["title"], "status": status, "app_id": app_id,
                         "note": (proof or note or "")[:160], "at": db.ts(), "secs": int(time.time() - s.get("started", time.time()))}]
                       + STATE["recent"])[:8]
    A.CAPTCHA_STATE.clear()
    for k in [k for k, a in ASKS.items() if a["app_id"] == app_id and not (a["parked"] or status == "needs_you" and s.get("need") == "captcha")]:
        ASKS.pop(k, None)                       # its pop-up is no longer needed (a parked CAPTCHA keeps its box)
    SESSIONS.pop(s["sid"], None)
    STATE["last_finish"] = time.time()
    from .sources import SOURCES
    if SOURCES.get(s["job"]["channel"], {}).get("kind") == "portal":
        lo, hi = CONFIG["ramp"].get("slow_sites_delay", [60, 180])
        STATE["last_portal"], STATE["portal_gap"] = time.time(), random.uniform(lo, hi)
    return {"done": True, "status": status, "close_tab": close_tab and status == "applied"}


# ------------------------------------------------------------------ asking YOU from the dashboard
ASKS: dict[str, dict] = {}       # open pop-ups: id -> {kind, company, title, fields, image, created, answer, app_id, sid}


def _ask(s, kind, fields, image=None, note=""):
    """Pause this application and pop a box up in your dashboard (question / CAPTCHA code / open the tab)."""
    if s.get("ask") in ASKS:
        return {"wait": 2000}
    aid = uuid.uuid4().hex[:8]
    ASKS[aid] = {"id": aid, "kind": kind, "app_id": s["app_id"], "sid": s["sid"], "company": s["job"]["company"],
                 "title": s["job"]["title"], "fields": fields, "image": image, "note": note, "created": time.time(),
                 "answer": None, "parked": False, "wait": CONFIG["apply"].get("ask_wait_seconds", 120)}
    s["ask"] = aid
    what = {"question": "a question only you can answer", "captcha_text": "the CAPTCHA code",
            "captcha_widget": "a CAPTCHA you tick in the tab"}[kind]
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
        if a["kind"] == "captcha_text":
            code = next(iter(a["answer"].values()))
            box = cfields[0] if cfields else None
            if not box:
                return None
            s["captcha_answered"] = True
            _say(s, "Typing the CAPTCHA code you gave", "Typed the CAPTCHA code you gave")
            return {"actions": [{"type": "fill", "id": box["id"], "value": code}]}
        if a["kind"] == "question":                    # the AI now sees your answer in the answer bank and fills it
            s["facts"]["LEARNED_ANSWERS"] = db.learned_answers()
            s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=s["play"]["hint"])
            s["fps"].clear()
            _say(s, "Filling in your answer", "Got your answer: filling it in")
            return None
        return None
    if time.time() - a["created"] > a["wait"]:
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
    if cfields:
        img = next((e.get("captcha_img") for e in cfields if e.get("captcha_img")), None)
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


def _needs(s, msg, kind="error"):
    """Hand this job to you (Queue > Needs you) and move straight on to the next one."""
    s["need"] = {"login": "login", "question": "question", "captcha": "captcha"}.get(kind, "stuck")
    site = A.site_key(s["job"])
    tries = db.rows("SELECT COUNT(*) n FROM events WHERE application_id=? AND kind='attempt'", (s["app_id"],))[0]["n"]
    if kind == "login":
        db.site_result(site, False, msg, max_streak=1)
        from . import connections
        connections.mark_expired(s["job"]["channel"], "an application hit a login page")
    elif kind in ("stuck", "error"):
        db.site_result(site, False, msg)
        if tries < 2:
            return _end(s, "approved", f"retrying later (first try: {msg[:150]})", close_tab=False)
    elif kind == "captcha":
        db.site_result(site, False, "CAPTCHA not solved", max_streak=3)
    return _end(s, "needs_you", msg, close_tab=False)


def watch(app_id: int) -> dict:
    """'Watch' in the dashboard: bring this agent's tab to the front of your Edge (on its next step, within seconds)."""
    STATE["watch"] = int(app_id)
    STATE["focus_app"] = int(app_id)             # parked / between steps: the next hello does it
    return {"ok": True}


def step(body: dict) -> dict:
    res = _step(body)
    s = SESSIONS.get(body.get("sid") or "")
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
        s["system"] = A.DECIDE_SYS.format(facts=json.dumps(s["facts"], ensure_ascii=False), hint=pb["hint"])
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
    if A.LOGIN_URL_RE.search(url) or any(e.get("kind") == "password" for e in obs.get("elements", [])):
        return _needs(s, f"{A.site_key(job)} wants you to sign in: sign in once in this browser, then click Retry", "login")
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
    # 4) stuck detector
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
        pick = [e for e in files if A.RESUME_WORDS.search(f"{e.get('label','')} {e.get('accept','')}")] or files[:1]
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
    try:
        d = chat_json(s["system"], s["job_line"] + "\n\nSCREEN:\n" + json.dumps(state, ensure_ascii=False),
                      smart=CONFIG["apply"].get("agent_smart_model", True) or s.get("rescued"),
                      image_b64=shot if CONFIG["apply"].get("use_vision", True) or s.get("rescued") else None)
    except Exception as e:
        return _needs(s, f"AI unavailable: {str(e)[:150]}", "error")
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
    if out == "closed":
        return _end(s, "skipped", "not going ahead: " + (d.get("thought") or "job is closed")[:160], close_tab=True)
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
        if NOT_ELIGIBLE.search(d.get("thought", "") + " " + text[:3000]):
            return _end(s, "skipped", "not going ahead: " + (d.get("thought") or "the site turned it down")[:160], close_tab=True)
        return _needs(s, f"agent stopped: {d.get('thought', '')}", "stuck")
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
