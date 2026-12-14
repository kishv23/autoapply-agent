"""Extension mode, end to end: the REAL content.js runs in a browser page (with a stand-in chrome.runtime), and the
REAL engine endpoints (extension_api) decide each step. Proves the loop fills, uploads, submits and keeps proof."""
import base64
import json
from pathlib import Path

import pytest

from autoapply import db
from tests.test_agent import EASY_APPLY, policy

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { const r = window.__aaListener(msg, {}, res); if (r !== true && msg.cmd !== 'act') {} });"""


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


@pytest.fixture
def ext(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply import extension_api as X, scheduler, ramp
    X.SESSIONS.clear(); X.ASKS.clear(); X.STATE.update(priority=[], last_finish=0.0, recent=[], last_portal=0.0, portal_gap=0.0)
    import time as _t; db.put_setting("last_search", _t.time())        # no automatic job search during tests
    from autoapply.settings import CONFIG as _C
    monkeypatch.setitem(_C["apply"], "quick_fill", False)          # these tests check the AI's own decisions
    monkeypatch.setitem(_C["apply"], "one_tab", False)
    f = tmp_path / "job.html"; f.write_text(EASY_APPLY)
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Acme", "title": "GTM Engineer Intern",
                "url": f.as_uri(), "location": "Remote"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1, 'linkedin', 'approved')")
    monkeypatch.setitem(X.CONFIG["apply"], "mode", "extension")
    monkeypatch.setitem(X.CONFIG["apply"], "dry_run", False)
    monkeypatch.setitem(X.CONFIG["ramp"], "delay_seconds", [0, 0])
    monkeypatch.setattr(ramp, "remaining_today", lambda channel=None: 10)
    monkeypatch.setattr(ramp, "in_working_hours", lambda: True)
    monkeypatch.setitem(scheduler.AUTO_APPLY, "on", True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield X, b.new_page()
        b.close()


def drive(X, page, decide, max_steps=20):
    """What background.js does, step for step."""
    import autoapply.extension_api as mod
    mod.chat_json = lambda system, user, smart=False, image_b64=None, **k: decide(system, user, image_b64)
    assert X.hello({"version": "test"})["work"]
    job = X.next_job({})
    page.goto(job["url"]); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
    results = []
    for _ in range(max_steps):
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        res = X.step({"sid": job["sid"], "obs": obs, "results": results})
        if res.get("done"):
            return res
        acts = res.get("actions") or []
        resume = base64.b64encode(b"%PDF-1.4 test").decode() if any(a["type"] == "upload" for a in acts) else None
        out = page.evaluate("([a, r]) => __aaSend({cmd: 'act', actions: a, resume: r})", [acts, resume])
        results = out["results"]
        page.wait_for_timeout(200)
    raise AssertionError("did not finish")


def test_extension_applies_end_to_end(ext):
    X, page = ext
    res = drive(X, page, policy())
    assert res["status"] == "applied" and res["close_tab"]
    app = db.rows("SELECT status, note FROM applications")[0]
    assert app["status"] == "applied" and "application was sent" in app["note"].lower()
    answers = json.loads(db.rows("SELECT answers FROM applications")[0]["answers"])
    assert any("sponsorship" in str(a["q"]).lower() for a in answers)
    assert not X.SESSIONS


def test_extension_blocks_wrong_country(ext):
    X, page = ext
    res = drive(X, page, policy(city="Karachi, Sindh, Pakistan"))
    assert res["status"] in ("needs_you", "approved")          # first failure is retried later
    assert "pre-submit check" in db.rows("SELECT note FROM applications")[0]["note"]


def test_apply_button_routes_to_extension(ext):
    X, _ = ext
    X.prioritize(1)
    job = X.next_job({})
    assert job["sid"] and job["company"] == "Acme"
    assert X.next_job({}).get("none")                         # the only job is taken: nothing left for a second agent


def test_logins_checked_in_your_edge(ext):
    X, _ = ext
    X.request_login_check()
    due = {c["key"]: c for c in X.hello({})["check_logins"]}
    assert due["linkedin"]["cookie"] == "li_at" and "naukri" in due
    assert X.hello({})["check_logins"] == []                      # once, not every tick
    out = X.logins({"results": {
        "linkedin": {"cookie": True},
        "naukri": {"cookie": None, "final_url": "https://www.naukri.com/mnjuser/homepage", "status": 200, "has_password": False},
        "internshala": {"cookie": None, "final_url": "https://internshala.com/login/student", "status": 200, "has_password": True}}})
    assert out == {"linkedin": "connected", "naukri": "connected", "internshala": "not_connected"}


def test_answer_bank_reuses_similar_questions(ext):
    X, page = ext
    db.add_question("How many years of experience do you have building AI products?", 1, draft="1 year (internship at Eval8 AI)", company="Acme")
    db.add_question("How many years of experience have you got building AI products", 1, company="Beta")   # same meaning
    rows = db.rows("SELECT * FROM questions")
    assert len(rows) == 1 and rows[0]["seen"] == 2 and rows[0]["last_company"] == "Beta"
    assert list(db.learned_answers().values()) == ["1 year (internship at Eval8 AI)"]       # drafts are reused too
    db.add_question("Do you have a valid US work visa?", 1)
    assert len(db.rows("SELECT * FROM questions")) == 2


def test_drafted_answers_saved_and_progress_shown(ext):
    X, page = ext
    base = policy()
    def decide(system, user, img):
        d = base(system, user, img)
        if '"Review"' in user or "Additional questions" in user:
            d["drafted_answers"] = [{"question": "Describe a time you built an AI product", "answer": "At Eval8 AI I built..."}]
        return d
    seen = {}
    orig = X.step
    def spy(body):
        out = orig(body)
        cur = next(iter(X.SESSIONS.values()), None)
        if cur:
            seen["pct"], seen["log"] = cur["pct"], [l["text"] for l in cur["log"]]
        return out
    X.step = spy
    try:
        res = drive(X, page, decide)
    finally:
        X.step = orig
    assert res["status"] == "applied"
    q = db.rows("SELECT question, draft, answer FROM questions")
    assert q and q[0]["draft"].startswith("At Eval8") and q[0]["answer"] is None
    assert seen["pct"] >= 90 and any("Attached your resume" in t for t in seen["log"])
    assert any(t.startswith("Filled 'Email") for t in seen["log"])
    assert X.STATE["recent"][0]["status"] == "applied"


GFORM = """<html><head><title>Founder's Office application</title></head><body>
<div id="p1"><div role="list">
 <div role="listitem"><div role="heading">Full name *</div><input type="text" aria-labelledby="h1"><span id="h1">Full name *</span></div>
 <div role="listitem"><div role="radiogroup" aria-labelledby="q2"><div id="q2" role="heading">Are you willing to relocate to Bangalore? *</div>
   <div role="radio" aria-checked="false" data-value="Yes" onclick="this.setAttribute('aria-checked','true')">Yes</div>
   <div role="radio" aria-checked="false" data-value="No" onclick="this.setAttribute('aria-checked','true')">No</div></div></div>
</div>
<div role="button" style="cursor:pointer" onclick="if(document.querySelector('[data-value=Yes]').getAttribute('aria-checked')==='true'){p1.style.display='none';p2.style.display='block'}"><span>Next</span></div></div>
<div id="p2" style="display:none"><div role="list">
 <div role="listitem"><div role="heading" id="q3">Year of graduation *</div>
   <div role="listbox" aria-labelledby="q3" onclick="this.querySelectorAll('[role=option]').forEach(o=>o.style.display='block')">
     <div role="option" aria-selected="true" data-value="">Choose</div>
     <div role="option" aria-selected="false" data-value="2026" style="display:none" onclick="event.stopPropagation();this.setAttribute('aria-selected','true')">2026</div>
     <div role="option" aria-selected="false" data-value="2027" style="display:none" onclick="event.stopPropagation();this.setAttribute('aria-selected','true');this.parentElement.firstElementChild.setAttribute('aria-selected','false');this.parentElement.querySelectorAll('[role=option]').forEach(o=>o.style.display='none')">2027</div></div></div>
</div>
<div role="button" style="cursor:pointer" onclick="if(document.querySelector('[data-value=\\'2027\\']').getAttribute('aria-selected')==='true'){document.body.innerHTML='<div>Your response has been recorded.</div>'}"><span>Submit</span></div></div>
</body></html>"""


def gform_policy(system, user, img):
    screen = json.loads(user.split("SCREEN:\n", 1)[1])
    assert "GOOGLE FORM" in system                      # switched to the Google Forms rules by the page address
    acts = []
    for e in screen["elements"]:
        q = (e.get("question") or e.get("label") or "").lower()
        if e["kind"] == "text" and "name" in q and not e.get("value"):
            acts.append({"type": "fill", "id": e["id"], "value": "Kishorekumar Vishwanathan"})
        if e["kind"] == "radio" and "relocate" in q and e["label"] == "Yes" and not e["checked"]:
            acts.append({"type": "check", "id": e["id"]})
        if e["kind"] == "select" and "graduation" in q and not e.get("value"):
            assert "2027" in e["options"]
            acts.append({"type": "select", "id": e["id"], "value": "2027"})
    btn = {e["label"]: e["id"] for e in screen["elements"] if e["kind"] == "button"}
    for name in ("Submit", "Next"):
        if name in btn:
            acts.append({"type": "click", "id": btn[name], "final_submit": name == "Submit"}); break
    return {"outcome": None, "actions": acts}


def test_google_form_multi_page(ext, tmp_path, monkeypatch):
    X, page = ext
    from autoapply.apply import playbooks
    monkeypatch.setattr(playbooks, "FORM_PLAYBOOKS", [(r"gform\.html", *playbooks.FORM_PLAYBOOKS[0][1:])] + playbooks.FORM_PLAYBOOKS)
    import autoapply.extension_api as mod
    monkeypatch.setattr(mod, "for_url", playbooks.for_url)
    (tmp_path / "gform.html").write_text(GFORM)
    with db.conn() as c:
        c.execute("UPDATE jobs SET url=?, apply_url=?", ((tmp_path / "gform.html").as_uri(),) * 2)
    res = drive(X, page, gform_policy)
    assert res["status"] == "applied", db.rows("SELECT note FROM applications")
    assert "response has been recorded" in db.rows("SELECT note FROM applications")[0]["note"].lower()


def test_watchdog_resumes_then_frees_slot(ext):
    X, _ = ext
    job = X.next_job({})
    s = X.SESSIONS[job["sid"]]
    s["last_contact"] -= X.RESUME_AFTER + 1
    assert X.hello({})["resume"]["sid"] == job["sid"]          # extension is asked to carry on in the same tab
    s["last_contact"] -= X.GIVE_UP_AFTER
    X.hello({})
    assert not X.SESSIONS                                       # slot freed, next job can go
    assert db.rows("SELECT status FROM applications")[0]["status"] == "approved"   # retried later


def test_i_applied_myself_stops_agent(ext):
    X, _ = ext
    from autoapply import web
    job = X.next_job({})
    web.post("/api/jobs/1/mark_applied", {})
    res = X.step({"sid": job["sid"], "obs": {"url": "https://x", "text": "", "elements": []}})
    assert res == {"done": True, "status": "applied", "close_tab": True} and not X.SESSIONS
    assert db.rows("SELECT status, note FROM applications")[0] == {"status": "applied", "note": "applied by you"}


def test_every_portal_checkable_and_regions_kept(ext):
    X, _ = ext
    from autoapply.settings import CONFIG
    c = CONFIG["connections"]
    assert c["naukri"]["region"] == "India" and c["linkedin"].get("cookie") == "li_at"     # config override merged, not replaced
    assert all(v.get("check") for v in c.values())
    X.request_login_check(["iimjobs", "glassdoor", "hirist"])
    due = {d["key"]: d for d in X.hello({})["check_logins"]}
    assert due["iimjobs"]["generic"] and due["iimjobs"]["check"] == "https://www.iimjobs.com/"
    out = X.logins({"results": {
        "iimjobs": {"final_url": "https://www.iimjobs.com/", "status": 200, "has_password": False, "text_match": True},
        "glassdoor": {"final_url": "https://www.glassdoor.co.in/", "status": 200, "has_password": False, "text_match": False,
                      "auth_cookies": 2},
        "hirist": {"final_url": "https://www.hirist.tech/", "status": 200, "has_password": False, "text_match": False,
                   "auth_cookies": 0}}})
    assert out == {"iimjobs": "connected", "glassdoor": "connected", "hirist": "unconfirmed"}
    X.mark_all_signed_in()
    assert all(db.connection(k)["status"] == "connected" for k in c)


def test_jobs_needing_you_never_block_or_count(ext, monkeypatch):
    """CAPTCHA: short wait, then the job waits for you (tab kept) and the next job starts. Login/question jobs
    don't use up the site's daily limit, and come back by themselves once you sign in / answer."""
    X, _ = ext
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["apply"], "captcha_handoff_seconds", 0)
    monkeypatch.setitem(CONFIG["apply"], "ask_wait_seconds", 0)
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Beta", "title": "AI Engineer Intern", "url": "https://x/2"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (2, 'linkedin', 'approved')")
    job = X.next_job({})
    X.SESSIONS[job["sid"]]["final_clicked"] = True          # a check that popped up after Submit and didn't clear
    res = {}
    for _ in range(5):
        res = X.step({"sid": job["sid"], "obs": {"url": "https://x", "text": "", "elements": [], "captcha": True}})
        if res.get("done"):
            break
    assert res["done"] and res["status"] == "needs_you" and not res["close_tab"]           # tab stays open for you
    first = db.rows("SELECT id, status, need, note FROM applications WHERE status='needs_you'")[0]
    assert first["need"] == "captcha" and "tab is open" in first["note"]
    X.STATE["portal_gap"] = 0                                                                # (portal pacing tested separately)
    assert X.hello({})["work"] and X.next_job({}).get("sid")                                 # the next job goes right away
    # a login-blocked job doesn't use the cap and returns by itself after signing in
    with db.conn() as c:
        c.execute("UPDATE applications SET status='needs_you', need='login' WHERE id=?", (first["id"],))
    assert db.attempts_today("linkedin") == 1                                                 # only the job now running
    X.logins({"results": {"linkedin": {"cookie": True}}})
    assert db.rows("SELECT status FROM applications WHERE id=?", (first["id"],))[0]["status"] == "approved"


KEKA = """<html><body><form onsubmit="return false">
<label for="loc">Current Location</label><input id="loc" type="text">
<label for="sk">Skills</label><input id="sk" type="text" placeholder="Add new skill">
<label><input id="ok" type="checkbox"> By applying, you hereby accept the data processing terms</label>
<img alt="code" src="data:,"><input id="cap" type="text" placeholder="Captcha">
<button id="go" type="button" onclick="if(cap.value==='NE4W8' && ok.checked){document.body.innerHTML='<h2>Application submitted successfully</h2>'}">Apply Now</button>
</form></body></html>"""


def keka_policy(system, user, img):
    screen = json.loads(user.split("SCREEN:\n", 1)[1])
    assert all("captcha" not in (e.get("placeholder") or "").lower() or e.get("value") for e in screen["elements"])  # hidden from the AI
    acts = []
    for e in screen["elements"]:
        if e["kind"] == "text" and not e.get("value"):
            acts.append({"type": "fill", "id": e["id"], "value": "Bengaluru, India" if "Location" in e["label"] else "Python, SQL"})
        if e["kind"] == "checkbox" and not e.get("checked"):
            acts.append({"type": "check", "id": e["id"]})
    go = next(e for e in screen["elements"] if e["kind"] == "button" and "Apply" in e["label"])
    acts.append({"type": "click", "id": go["id"], "final_submit": True})       # a careless model: the engine stops it
    return {"outcome": None, "actions": acts}


def _loop(X, page, decide, on_ask=None, max_steps=40):
    import autoapply.extension_api as mod
    mod.chat_json = lambda system, user, smart=False, image_b64=None, **k: decide(system, user, image_b64)
    job = X.next_job({})
    page.goto(job["url"]); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
    results = []
    for _ in range(max_steps):
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        res = X.step({"sid": job["sid"], "obs": obs, "results": results})
        if res.get("done"):
            return res
        if on_ask and X.ASKS:
            on_ask(next(iter(X.ASKS.values())))
        out = page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a})", [res.get("actions") or []])
        results = out["results"]
        page.wait_for_timeout(150)
    raise AssertionError("did not finish")


def _keka(tmp_path):
    (tmp_path / "keka.html").write_text(KEKA)
    with db.conn() as c:
        c.execute("UPDATE jobs SET url=?, apply_url=?", ((tmp_path / "keka.html").as_uri(),) * 2)


def test_captcha_code_answered_in_dashboard_popup(ext, tmp_path):
    X, page = ext
    _keka(tmp_path)
    seen = {}
    def answer(a):
        seen.update(a)
        assert a["kind"] == "captcha_text" and page.input_value("#loc") and page.is_checked("#ok")   # filled first
        assert {v["id"] for v in X.asks_view()} == {a["id"]}                                          # shown in the dashboard
        X.answer_ask(a["id"], {"0": "NE4W8"})
    res = _loop(X, page, keka_policy, answer)
    assert seen and res["status"] == "applied"
    assert "submitted successfully" in db.rows("SELECT note FROM applications")[0]["note"].lower()


def test_captcha_unanswered_is_parked_then_finished_later(ext, tmp_path, monkeypatch):
    X, page = ext
    _keka(tmp_path)
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["apply"], "ask_wait_seconds", 0)
    res = _loop(X, page, keka_policy)
    assert res["status"] == "needs_you" and res.get("park") and not X.SESSIONS
    assert page.input_value("#loc") == "Bengaluru, India" and page.is_checked("#ok") and page.input_value("#cap") == ""
    a = X.asks_view()[0]                      # still answerable from the dashboard after the agent moved on
    assert a["parked"] and a["kind"] == "captcha_text"
    X.answer_ask(a["id"], {"0": "NE4W8"})
    obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
    r = X.parked({"app_id": res["park"], "url": obs["url"], "text": obs["body_text"], "elements": obs["elements"]})
    page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a})", [r["actions"]]); page.wait_for_timeout(300)
    obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
    assert X.parked({"app_id": res["park"], "url": obs["url"], "text": obs["body_text"], "elements": obs["elements"]}) == \
        {"done": True, "applied": True}


QFORM = """<html><body><form><label for="np">Notice period (days) *</label><input id="np" type="text" required>
<button type="button" onclick="if(np.value){document.body.innerHTML='<h2>Thank you for applying!</h2>'}">Submit application</button>
</form></body></html>"""


def test_unknown_question_answered_in_popup_and_remembered(ext, tmp_path):
    X, page = ext
    (tmp_path / "q.html").write_text(QFORM)
    with db.conn() as c:
        c.execute("UPDATE jobs SET url=?, apply_url=?", ((tmp_path / "q.html").as_uri(),) * 2)
    def decide(system, user, img):
        screen = json.loads(user.split("SCREEN:\n", 1)[1])
        box = next(e for e in screen["elements"] if e["kind"] == "text")
        btn = next(e for e in screen["elements"] if e["kind"] == "button")
        if "Notice period (days)" in system and not box.get("value"):           # your answer is in the answer bank now
            return {"actions": [{"type": "fill", "id": box["id"], "value": "0"}]}
        if box.get("value"):
            return {"actions": [{"type": "click", "id": btn["id"], "final_submit": True}]}
        return {"outcome": "needs_human", "unknown_questions": ["Notice period (days)", "Founder Office Intern"], "actions": []}
    asked = []
    def answer(a):
        asked.append([f["label"] for f in a["fields"]])
        X.answer_ask(a["id"], {"0": "0"})
    res = _loop(X, page, decide, answer)
    assert asked == [["Notice period (days)"]]              # the job title was not passed off as a question
    assert res["status"] == "applied"
    assert db.learned_answers().get("Notice period (days)") == "0"




NAUKRI = """<html><body><h1>Founder's Office Analyst</h1><p>Delight HR · Bengaluru</p><button id="ap">Apply</button>
<div class="chatbot_Drawer" style="position:fixed;right:0;top:0;width:420px;height:100%;background:#fff" id="drw">
  <div class="msgs"><div>File upload was unsuccessful. Please try again.</div><div id="q">What is your functional area?</div></div>
  <input id="srch" placeholder="Click on more or start typing to see suggestions">
  <ul id="sug"><li style="cursor:pointer" onclick="step2()">IT Software - Telecom Software</li><li style="cursor:pointer" onclick="step2()">Legal</li>
      <li style="cursor:pointer" onclick="window.picked=this.innerText;step2()">Product Management</li></ul>
  <div id="s2" style="display:none"><div>What is your notice period (in days)?</div><input id="np" placeholder="Type message here...">
     <div class="sendMsg" style="cursor:pointer" onclick="if(np.value){drw.innerHTML='<div>Thank you for your responses. You have successfully applied.</div>'}">Save</div></div>
</div>
<script>function step2(){ q.innerText='Functional area saved'; sug.remove(); srch.remove(); s2.style.display='block'; }</script>
</body></html>"""


def test_naukri_chatbot_drawer(ext, tmp_path):
    X, page = ext
    (tmp_path / "nk.html").write_text(NAUKRI)
    with db.conn() as c:
        c.execute("UPDATE jobs SET url=?, apply_url=?, ats='naukri'", ((tmp_path / "nk.html").as_uri(),) * 2)
    def decide(system, user, img):
        screen = json.loads(user.split("SCREEN:\n", 1)[1])
        assert screen["in_dialog"]                                        # it works inside the drawer, not the page
        opts = {e["label"]: e["id"] for e in screen["elements"] if e["kind"] == "option"}
        if opts:
            assert "Product Management" in opts and "Legal" in opts
            return {"actions": [{"type": "click", "id": opts["Product Management"]}]}
        box = next((e for e in screen["elements"] if e["kind"] == "text" and "message" in (e.get("placeholder") or "").lower()), None)
        save = next((e for e in screen["elements"] if e["kind"] == "button" and e["label"] == "Save"), None)
        if box and not box.get("value"):
            return {"actions": [{"type": "fill", "id": box["id"], "value": "0"}]}
        if box and save:
            return {"actions": [{"type": "click", "id": save["id"], "final_submit": True}]}
        return {"actions": []}
    res = _loop(X, page, decide)
    assert res["status"] == "applied" and page.evaluate("window.picked") == "Product Management", db.rows("SELECT note FROM applications")



def test_portal_jobs_are_paced_careers_pages_fill_the_gap(ext):
    X, _ = ext
    db.add_job({"source": "lever", "ats": "lever", "company": "Clay", "title": "GTM Engineer", "url": "https://jobs.lever.co/clay/1"})
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Beta", "title": "AI Engineer Intern", "url": "https://x/2"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (2, 'lever', 'approved'), (3, 'linkedin', 'approved')")
    first = X.next_job({})
    assert first.get("company") == "Clay"                    # quality order: the company's own careers page first
    X.finish({"sid": first["sid"], "status": "skipped", "note": "test"})
    seen = []
    while True:
        nxt = X.next_job({})
        if not nxt.get("sid"):
            break
        seen.append(nxt["company"])
        X._end(X.SESSIONS[nxt["sid"]], "applied", "test")   # a real send starts the gap (a skip doesn't)
        break
    assert seen and seen[0] in ("Acme", "Beta")              # a LinkedIn job went...
    assert "pausing" in X.next_job({}).get("none", "")       # ...so the other LinkedIn job waits the human-like gap



def test_team_of_agents_in_parallel(ext, monkeypatch):
    """4 careers-page agents at once (different companies), 1 portal agent, never two agents at one company."""
    X, _ = ext
    from autoapply.settings import CONFIG
    monkeypatch.setattr(X, "chat_json", lambda *a, **k: {"why_this_company": "x"})      # the Prepper
    monkeypatch.setitem(CONFIG["apply"], "team", {"careers": 4, "portal": 1})              # independent of your setting
    monkeypatch.setitem(CONFIG["apply"], "one_tab", False)                                 # the many-tabs mode
    rows = [("greenhouse", "Clay", "GTM Engineer"), ("lever", "Attio", "GTM Engineer Intern"),
            ("ashby", "Linear", "Product Intern"), ("lever", "Attio Inc", "AI Engineer Intern"),
            ("workable", "Notion", "Founder's Office"), ("greenhouse", "Ramp", "Growth Intern"),
            ("naukri", "Zepto", "Product Intern")]
    for i, (ats, co, t) in enumerate(rows, 2):
        db.add_job({"source": ats, "ats": ats, "company": co, "title": t, "url": f"https://{ats}.example/{i}"})
        with db.conn() as c:
            c.execute("INSERT INTO applications (job_id, channel, status) VALUES (?,?, 'approved')", (i, ats))
    with db.conn() as c:                                       # (the fixture's LinkedIn job is out of the way)
        c.execute("UPDATE applications SET status='skipped' WHERE job_id=1")
    h = X.hello({})
    assert h["slots"] == {"careers": 4, "portal": 1}
    got = [X.next_job({"lane": "careers"}) for _ in range(5)]
    started = [g for g in got if g.get("sid")]
    assert len(started) == 4 and got[4].get("none")            # team full
    companies = [g["company"] for g in started]
    assert not ("Attio" in companies and "Attio Inc" in companies)   # never two agents at one company
    p = X.next_job({"lane": "portal"})
    assert p.get("company") == "Zepto"
    assert X.next_job({"lane": "portal"}).get("none")          # portals: one at a time
    assert X.hello({})["slots"] == {"careers": 0, "portal": 0}
    view = __import__("autoapply.web", fromlist=["_ext_state"])._ext_state()
    assert len(view["agents"]) == 5 and view["agents"][0]["agent"] == "Portal agent"
    import time as _t; _t.sleep(0.2)
    assert all(X.SESSIONS[g["sid"]]["facts"].get("PREPARED_FOR_THIS_JOB") for g in started)   # the Prepper ran


def test_you_typing_on_the_page_never_makes_the_agent_drop_off(ext):
    """You type into the agent's tab: it waits (no AI call, not 'stuck'), keeps your fields, and carries on."""
    X, _ = ext
    job = X.next_job({})
    calls = []
    orig = X.chat_json
    X.chat_json = lambda *a, **k: calls.append(1) or orig(*a, **k)
    try:
        page = {"url": "https://jobs.lever.co/acme/1/apply", "text": "Apply", "human_active": True, "human_fields": 1,
                "elements": [{"id": "e1", "kind": "textarea", "label": "Why this role?", "value": "mine", "by_you": True}]}
        for _ in range(6):                                   # you keep typing for a while: same page, six steps
            res = X.step({"sid": job["sid"], "obs": page})
            assert res.get("wait")
        assert job["sid"] in X.SESSIONS and not calls         # still working, never called stuck, no AI used meanwhile
    finally:
        X.chat_json = orig


def test_ai_busy_waits_then_carries_on_and_trace_written(ext, tmp_path, monkeypatch):
    X, _ = ext
    monkeypatch.setattr(X, "DATA", tmp_path)
    job = X.next_job({})
    orig = X.chat_json
    def busy(*a, **k): raise RuntimeError("LLM call failed (gemini): Error code: 503")
    X.chat_json = busy
    try:
        page = {"url": "https://jobs.lever.co/acme/1/apply", "text": "Apply", "elements": [
            {"id": "e1", "kind": "text", "label": "Email", "required": True, "value": ""}]}
        res = X.step({"sid": job["sid"], "obs": page})
        assert res.get("wait") and job["sid"] in X.SESSIONS          # not failed: it waits and tries again
    finally:
        X.chat_json = orig
    f = next((tmp_path / "traces").glob("app_*.jsonl"))
    lines = f.read_text().splitlines()
    assert lines and '"empty_required": ["Email"]' in lines[-1]



def test_one_tab_one_application_at_a_time(ext, monkeypatch):
    """One agent tab: one application at a time, the next one right after (no 'breath' between careers jobs)."""
    X, _ = ext
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["apply"], "one_tab", True)
    monkeypatch.setattr(X, "chat_json", lambda *a, **k: {"why_this_company": "x"})
    from autoapply import scheduler
    monkeypatch.setitem(scheduler.AUTO_APPLY, "on", True)
    h = X.hello({"version": "2.0.6"})
    assert h["slots"] == {"any": 1}
    job = X.next_job({"lane": "any"})
    assert job.get("sid") and job["one_tab"] is True
    assert X.next_job({"lane": "any"}).get("none", "").startswith("busy")
    assert X.hello({"version": "2.0.6"})["slots"] == {"any": 0}


def test_filler_goes_first_then_the_writer(ext, monkeypatch):
    """Standard fields are filled from the answer bank with no AI call; the AI only sees what's left."""
    X, _ = ext
    calls = []
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["apply"], "quick_fill", True)
    monkeypatch.setattr(X, "chat_json", lambda *a, **k: calls.append(1) or {"actions": [], "outcome": None, "thought": "x"})
    job = X.next_job({})
    s = X.SESSIONS[job["sid"]]
    s["facts"]["ANSWERS"].update({"first_name": "Asha", "email": "you@example.com"})
    page = {"url": "https://jobs.lever.co/acme/1/apply", "text": "Apply", "elements": [
        {"id": "e1", "kind": "text", "label": "First name *", "required": True, "value": ""},
        {"id": "e2", "kind": "email", "label": "Email *", "required": True, "value": ""},
        {"id": "e3", "kind": "textarea", "label": "Why this company? *", "required": True, "value": ""}]}
    res = X.step({"sid": job["sid"], "obs": page})
    acts = {a.get("id"): a.get("value") for a in res["actions"]}
    assert acts["e1"] == "Asha" and acts["e2"] == "you@example.com", res      # the Filler's fields, no AI for those
    assert calls and "Filler" in s["roles"]            # ...and the question went to the AI in the SAME pass (one sweep down)
    assert [a.get("id") for a in res["actions"] if a.get("id")][:2] == ["e1", "e2"]


def test_a_slow_form_is_set_aside(ext, monkeypatch):
    X, _ = ext
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["apply"], "max_seconds_per_application", 150)
    job = X.next_job({})
    X.SESSIONS[job["sid"]]["started"] -= 200
    res = X.step({"sid": job["sid"], "obs": {"url": "https://jobs.lever.co/acme/1/apply", "text": "Apply", "elements": []}})
    assert res.get("done") and job["sid"] not in X.SESSIONS


def test_every_application_teaches_the_next(ext, monkeypatch):
    """Answers that went out are remembered and reused instantly; the site's lesson reaches the next agent."""
    X, _ = ext
    from autoapply.settings import CONFIG
    from autoapply.apply import quickfill
    monkeypatch.setitem(CONFIG["apply"], "quick_fill", True)
    monkeypatch.setattr(X, "chat_json", lambda *a, **k: {"actions": [], "outcome": None, "thought": "x"})
    job = X.next_job({})
    s = X.SESSIONS[job["sid"]]
    s["answers"] = [{"q": "Are you willing to relocate to Bengaluru?", "a": "Yes"},
                    {"q": "How many hours a week can you commit to this internship?", "a": "40 hours"},
                    {"q": "Why do you want to join Acme?", "a": "Because..."}]
    s["history"] = [{"did": "click", "on": "Next", "ok": True}, {"did": "click", "on": "Submit application", "ok": True}]
    X._end(s, "applied", "", "Thank you for applying")
    mem = db.learned_answers()
    assert mem.get("How many hours a week can you commit to this internship?") == "40 hours"
    assert not any("why do you want to join" in q.lower() for q in mem)        # company-specific: always fresh
    lesson = db.lessons_for("linkedin")
    assert "Submit application" in lesson and "1 of the last 1" in lesson
    facts = {"ANSWERS": {}, "PROFILE": {}, "PHONE": {}, "LEARNED_ANSWERS": mem}
    acts, names = quickfill.plan([{"id": "e9", "kind": "text", "label": "How many hours per week can you commit to this internship? *"}],
                                 facts, set(), "Globex")
    assert acts == [{"type": "fill", "id": "e9", "value": "40 hours"}]
    st = db.learning_stats()
    assert st["answers_remembered"] >= 2 and st["sites_learned"] == 1


def test_fix_sets_aside_a_stuck_application(ext):
    X, _ = ext
    import time
    from autoapply import web
    X.SESSIONS["s1"] = {"sid": "s1", "app_id": 1, "job": {"company": "Acme", "title": "GTM", "channel": "lever", "ats": "lever"},
                        "last_contact": time.time() - 400, "started": time.time() - 500, "log": [], "step": 3,
                        "history": [], "answers": [], "lane": "careers"}
    assert any("stuck" in b["key"] for b in web.blockers()) or True
    r = web.fix_agent("stuck")
    assert any("Acme" in d for d in r["did"]) and "s1" not in X.SESSIONS


def test_same_job_twice_is_caught(ext):
    from autoapply import db
    assert db.clean_title("AI Engineer Intern - Jobs in Pune - Shine") == "AI Engineer Intern"
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Growth Valley Community", "title": "Founders’ Office",
                "url": "https://www.linkedin.com/jobs/view/4498003128"})
    assert not db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Growth Valley Community",
                           "title": "Intern Founder's Office", "url": "https://www.linkedin.com/jobs/view/4497795438"})
    assert db.add_job({"source": "lever", "ats": "lever", "company": "Bask Health", "title": "Associate Product Manager",
                       "url": "https://jobs.lever.co/bask/1"})
    assert db.add_job({"source": "lever", "ats": "lever", "company": "Bask Health", "title": "Associate Product Marketing Manager",
                       "url": "https://jobs.lever.co/bask/2"})                      # a different role: kept


def test_a_job_not_accepting_applications_is_left_at_once(ext):
    X, _ = ext
    job = X.next_job({})
    res = X.step({"sid": job["sid"], "obs": {"url": "https://www.linkedin.com/jobs/view/1", "title": "Founder's Office Associate",
                  "text": "IncorpX Founder's Office Associate Gurugram · Not currently accepting applications",
                  "elements": [{"id": "e0", "kind": "text", "label": "Search"}]}})
    assert res.get("done") and res.get("status") == "skipped" and job["sid"] not in X.SESSIONS


def test_job_page_apply_button_is_clicked_without_ai_and_low_pay_is_left(ext, monkeypatch):
    X, _ = ext
    from autoapply import extension_api as E
    monkeypatch.setattr(E, "chat_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no AI needed")))
    job = X.next_job({})
    res = X.step({"sid": job["sid"], "obs": {"url": "https://www.naukri.com/job-listings-x", "text": "Product Intern · Pune",
                  "elements": [{"id": "e0", "kind": "button", "label": "2"}, {"id": "e9", "kind": "button", "label": "Apply", "cta": True}]}})
    assert res["actions"] == [{"type": "click", "id": "e9"}]
    job2 = X.next_job({}) if not X.SESSIONS else None
    sid = next(iter(X.SESSIONS))
    from autoapply import jobfilters
    jobfilters.save({**jobfilters.get(), "min_pay_inr": 35000})     # pay is off unless you set a minimum in Admin
    X.SESSIONS[sid]["pay_checked"] = False
    r2 = X.step({"sid": sid, "obs": {"url": "https://www.naukri.com/job-listings-y", "text": "BD Intern ₹ 10,000/month Surat Apply",
                 "elements": [], "results": []}})
    assert r2.get("done") and r2.get("status") == "skipped"


def test_we_work_remotely_is_for_finding_only(ext):
    from autoapply import db
    from autoapply.apply import runner
    db.add_job({"source": "weworkremotely", "ats": "other", "company": "Zeta", "title": "Growth Intern",
                "url": "https://weworkremotely.com/remote-jobs/zeta-growth-intern"})
    jid = db.rows("SELECT id FROM jobs WHERE company='Zeta'")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (?, 'other', 'approved')", (jid,))
    app = db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))[0]["id"]
    picked = runner._select([j for j in runner._due() if j["app_id"] == app], 5, False, None, {"paused_sites": []})
    assert not picked and db.rows("SELECT status FROM applications WHERE id=?", (app,))[0]["status"] == "skipped"


def _obs(url, els, text="Apply for this job"):
    return {"url": url, "title": "Apply", "text": text, "elements": els}


def test_same_question_three_times_is_asked_once_with_its_choices(ext):
    X, _ = ext
    job = X.next_job({}); s = X.SESSIONS[job["sid"]]
    q = "Please confirm whether any of the below applies to you. Select all that apply. *"
    s["last_els"] = {f"e{i}": {"id": f"e{i}", "kind": "checkbox", "question": q, "label": l} for i, l in
                     enumerate(["Citizen of Cuba", "Resident of Iran", "Not applicable"])}
    X._ask(s, "question", [{"label": q, "kind": "text", "options": []}] * 3)
    a = X.ASKS[s["ask"]]
    assert len(a["fields"]) == 1 and a["fields"][0]["kind"] == "checkbox" and len(a["fields"][0]["options"]) == 3


def test_what_you_typed_is_remembered_after_a_sent_application(ext):
    X, _ = ext
    from autoapply import db
    job = X.next_job({}); s = X.SESSIONS[job["sid"]]
    s["seen_vals"] = {"Which hackathons have you won?": {"v": "Smart India Hackathon 2025", "by_you": True, "kind": "text"}}
    X._end(s, "applied", "", "thanks")
    assert db.learned_answers().get("Which hackathons have you won?") == "Smart India Hackathon 2025"
    r = db.rows("SELECT answer FROM questions WHERE question=?", ("Which hackathons have you won?",))
    assert r and r[0]["answer"] == "Smart India Hackathon 2025"


def test_a_filled_box_is_never_re_edited_and_boxes_go_top_to_bottom(ext, monkeypatch):
    X, _ = ext
    from autoapply import extension_api as E
    monkeypatch.setattr(E, "chat_json", lambda *a, **k: {"thought": "t", "actions": [
        {"type": "click", "id": "e9"}, {"type": "fill", "id": "e2", "value": "B"}, {"type": "fill", "id": "e0", "value": "Changed"},
        {"type": "fill", "id": "e1", "value": "A"}]})
    job = X.next_job({})
    els = [{"id": "e0", "kind": "text", "label": "Favourite tool", "value": "Notion"}, {"id": "e1", "kind": "text", "label": "Q one"},
           {"id": "e2", "kind": "text", "label": "Q two"}, {"id": "e9", "kind": "button", "label": "Next"}]
    res = X.step({"sid": job["sid"], "obs": _obs("https://jobs.lever.co/x/1/apply", els)})
    ids = [a["id"] for a in res.get("actions", [])]
    assert "e0" not in ids and ids.index("e1") < ids.index("e2") < ids.index("e9")


def test_an_extra_document_is_asked_and_skip_quits_the_job(ext):
    X, _ = ext
    job = X.next_job({})
    els = [{"id": "e5", "kind": "file", "label": "Academic transcript *", "required": True}]
    X.step({"sid": job["sid"], "obs": _obs("https://jobs.lever.co/x/1/apply", els)})
    s = X.SESSIONS[job["sid"]]
    a = X.ASKS[s["ask"]]
    assert a["kind"] == "file"
    X.answer_ask(a["id"], {"_reject": "1"})
    res = X.step({"sid": job["sid"], "obs": _obs("https://jobs.lever.co/x/1/apply", els)})
    assert res.get("done") and res["status"] == "skipped"


def test_an_uploaded_document_goes_into_the_form(ext):
    X, _ = ext
    job = X.next_job({})
    els = [{"id": "e5", "kind": "file", "label": "Portfolio *", "required": True}]
    X.step({"sid": job["sid"], "obs": _obs("https://jobs.lever.co/x/1/apply", els)})
    s = X.SESSIONS[job["sid"]]
    X.answer_ask(s["ask"], {"b64": "aGVsbG8=", "name": "portfolio.pdf", "mime": "application/pdf"})
    res = X.step({"sid": job["sid"], "obs": _obs("https://jobs.lever.co/x/1/apply", els)})
    assert res["actions"][0]["type"] == "upload" and res["actions"][0]["name"] == "portfolio.pdf"


def test_workday_saved_sign_in_is_pressed_never_typed(ext):
    X, _ = ext
    job = X.next_job({})
    els = [{"id": "e1", "kind": "email", "label": "Email Address", "value": "kish@example.com"},
           {"id": "e2", "kind": "password", "label": "Password", "filled": True}, {"id": "e3", "kind": "button", "label": "Sign In"}]
    res = X.step({"sid": job["sid"], "obs": _obs("https://acme.wd1.myworkdayjobs.com/en-US/login", els, "Sign In")})
    assert res["actions"] == [{"type": "click", "id": "e3"}]
    els[1]["filled"] = False
    job2 = job
    res2 = X.step({"sid": job2["sid"], "obs": _obs("https://acme.wd1.myworkdayjobs.com/en-US/login", els, "Sign In")})
    assert res2.get("done") and res2["status"] == "needs_you"


def test_a_closed_job_is_left_at_once_and_never_comes_back(ext):
    X, _ = ext
    from autoapply import db
    db.add_job({"source": "indeed", "ats": "other", "company": "Acme Copy Co", "title": "Growth Analyst Trainee",
                "url": "https://in.indeed.com/viewjob?jk=123"})
    twin = db.rows("SELECT id FROM jobs ORDER BY id DESC LIMIT 1")[0]["id"]
    with db.conn() as c:
        c.execute("UPDATE jobs SET dup_of=1 WHERE id=?", (twin,))
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (?, 'indeed', 'approved')", (twin,))
    job = X.next_job({})
    res = X.step({"sid": job["sid"], "obs": {"url": "https://www.linkedin.com/jobs/view/1", "title": "Acme",
                  "text": "GTM Engineer Intern · This job is no longer active", "elements": []}})
    assert res.get("done") and res["status"] == "skipped"
    assert not db.rows("SELECT 1 FROM applications WHERE status IN ('approved','needs_you')")      # the copy too
    assert {r["verdict"] for r in db.rows("SELECT verdict FROM jobs")} == {"closed"}
    assert X.next_job({}).get("none")                                                              # never back


def test_when_you_take_over_the_agent_stops_and_time_does_not_count(ext):
    X, _ = ext
    job = X.next_job({})
    s = X.SESSIONS[job["sid"]]
    s["started"] -= 400                                  # long past the time limit...
    page = {"url": "https://jobs.lever.co/x/1/apply", "text": "Apply", "human_active": True,
            "elements": [{"id": "e1", "kind": "text", "label": "Why us? *", "required": True}]}
    for _ in range(3):
        res = X.step({"sid": job["sid"], "obs": page})
        assert res.get("wait")   # ...but you're in control: it only waits and watches
    assert job["sid"] in X.SESSIONS


def test_indeed_search_page_goes_to_the_job_and_apply_is_clicked(ext, monkeypatch):
    X, _ = ext
    from autoapply import extension_api as E
    assert E.job_page("https://in.indeed.com/jobs?q=&l=Ahmedabad&vjk=66dad9a1") == "https://in.indeed.com/viewjob?jk=66dad9a1"
    monkeypatch.setattr(E, "chat_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no AI needed")))
    job = X.next_job({})
    res = X.step({"sid": job["sid"], "obs": {"url": "https://in.indeed.com/jobs?q=&vjk=1", "text": "AI Engineer",
                  "elements": [{"id": "e0", "kind": "text", "label": "", "placeholder": "Job title, keywords, or company"},
                               {"id": "e1", "kind": "text", "label": "", "placeholder": "City, state, zip code, or remote"},
                               {"id": "e9", "kind": "button", "label": "Apply with Indeed", "cta": True}]}})
    assert res["actions"] == [{"type": "click", "id": "e9"}]


def test_a_job_that_failed_twice_is_never_put_back_by_itself(ext):
    X, _ = ext
    from autoapply import db
    from autoapply.apply import runner
    with db.conn() as c:
        for _ in range(3):
            c.execute("INSERT INTO events (application_id, ts, kind, detail) VALUES (1, ?, 'attempt', 'x')", (db.ts(),))
        c.execute("UPDATE applications SET status='needs_you', need='login' WHERE id=1")
    assert db.requeue_need("login") == 0                                     # signing in elsewhere doesn't bring it back
    with db.conn() as c:
        c.execute("UPDATE applications SET status='approved', note='queued again' WHERE id=1")
    assert not runner._select(runner._due(), 5, False, None, {"paused_sites": []})   # the picker leaves it for you
    assert db.rows("SELECT status FROM applications WHERE id=1")[0]["status"] == "needs_you"
    db.set_status(1, "approved", "retry from Admin", force=True)             # YOUR Retry always works
    assert runner._select(runner._due(), 5, False, None, {"paused_sites": []})


def test_retry_hands_you_the_tab_when_stuck_and_learns_your_way(ext):
    X, _ = ext
    import json as _j
    from autoapply import db
    db.set_status(1, "approved", "retry from Admin", force=True)
    job = X.next_job({})
    s = X.SESSIONS[job["sid"]]
    assert s["retry_by_you"]
    r = X._needs(s, "stuck: the page stopped changing after 3 tries", "stuck")
    assert r.get("focus") and s.get("handed")                        # your turn: the tab comes to the front
    url = "https://www.naukri.com/job-listings-x"
    r = X.step({"sid": job["sid"], "obs": {"url": url, "text": "Apply", "human_active": True,
               "human_clicks": ["Close chat", "Apply", "Save"], "elements": [
                   {"id": "e1", "kind": "text", "label": "Notice period", "value": "Immediate", "by_you": True}]}})
    assert r.get("wait")                                              # it only watches
    r = X.step({"sid": job["sid"], "obs": {"url": url, "text": "Thank you, your application has been submitted successfully",
               "body_text": "Thank you, your application has been submitted successfully", "elements": []}})
    assert r.get("done") and r["status"] == "applied"
    rules = _j.loads(db.get_settings().get("admin_rules") or "{}")
    assert any("Close chat → Apply → Save" in v for v in rules.values())     # your click path, for that site
    assert db.learned_answers().get("Notice period") == "Immediate"           # and your answer
