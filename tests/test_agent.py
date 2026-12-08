"""Agent tests on a local multi-step 'Easy Apply'-style flow. No internet / API key needed."""
import pytest

from autoapply import db

EASY_APPLY = """<html><body>
<h1>GTM Engineer Intern</h1><p>Acme · Remote</p>
<button id="ea" onclick="document.getElementById('dlg').style.display='block'">Easy Apply</button>
<div id="dlg" role="dialog" aria-modal="true" style="display:none;border:1px solid #000;padding:10px">
  <div id="s1"><h2>Contact info</h2>
    <label for="em">Email address *</label><input id="em" type="email" required>
    <label for="ph">Mobile phone number *</label><input id="ph" type="tel" required>
    <label for="city">Current city *</label><input id="city" required>
    <button onclick="if(em.value&&ph.value){s1.style.display='none';s2.style.display='block'}else{err.innerText='Please enter a valid answer'}">Next</button>
  </div>
  <div id="s2" style="display:none"><h2>Additional questions</h2>
    <label for="yrs">How many years of work experience do you have with Python? *</label><input id="yrs" type="number" required>
    <fieldset><legend>Will you require visa sponsorship? *</legend>
      <label><input type="radio" name="vs" value="y"> Yes</label><label><input type="radio" name="vs" value="n"> No</label></fieldset>
    <label for="cv">Upload resume *</label><input id="cv" type="file">
    <label><input type="checkbox" id="fol" checked> Follow Acme to stay up to date</label>
    <button onclick="s2.style.display='none';s3.style.display='block'">Review</button>
  </div>
  <div id="s3" style="display:none"><h2>Review your application</h2>
    <button onclick="dlg.innerHTML='<h2>Your application was sent to Acme!</h2>'">Submit application</button>
  </div>
  <div id="err" role="alert"></div>
</div></body></html>"""

VALUES = {"email": "you@example.com", "phone": "+91 9876543210", "city": "Pune, Maharashtra, India",
          "years": "1"}


def policy(city="Pune, Maharashtra, India", stuck=False, unknown=False):
    import json

    def decide(system, user, img):
        screen = json.loads(user.split("SCREEN:\n", 1)[1])
        text = screen["visible_text"].lower()
        if "application was sent" in text:
            return {"outcome": "submitted", "actions": []}
        if stuck:
            return {"outcome": None, "actions": []}
        acts = []
        for e in screen["elements"]:
            lab = (e.get("label") or "").lower()
            if e["kind"] in ("email", "tel", "text", "number") and not e.get("value"):
                if unknown and "years" in lab:
                    return {"outcome": "needs_human", "actions": [], "unknown_questions": [e["label"]]}
                key = next((k for k in ("email", "phone", "city", "years") if k in lab), None)
                v = city if key == "city" else VALUES.get(key)
                if v:
                    acts.append({"type": "fill", "id": e["id"], "value": v})
            if e["kind"] == "file" and not e.get("has_file"):
                acts.append({"type": "upload", "id": e["id"]})
            if e["kind"] == "radio" and "sponsorship" in (e.get("question") or "").lower() and lab == "no":
                acts.append({"type": "check", "id": e["id"]})
            if e["kind"] == "checkbox" and "follow" in lab and e.get("checked"):
                acts.append({"type": "uncheck", "id": e["id"]})
        buttons = {e["label"]: e["id"] for e in screen["elements"] if e["kind"] == "button"}
        for name in ("Submit application", "Review", "Next", "Easy Apply"):
            if name in buttons:
                acts.append({"type": "click", "id": buttons[name], "final_submit": name == "Submit application"})
                break
        return {"outcome": None, "actions": acts}
    return decide


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


@pytest.fixture
def page_and_job(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    f = tmp_path / "job.html"; f.write_text(EASY_APPLY)
    job = {"title": "GTM Engineer Intern", "company": "Acme", "location": "Remote", "ats": "linkedin",
           "url": f.as_uri(), "apply_url": f.as_uri(), "description": "GTM automation"}
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page(), job
        b.close()


def test_multistep_easy_apply(page_and_job):
    from autoapply.apply import agent
    page, job = page_and_job
    res = agent.run(page, job, 1, decide=policy())
    assert res["status"] == "applied" and res["steps"] >= 4
    assert "application was sent" in res["proof"].lower()          # the site's own words, kept as proof
    qs = " ".join(str(a["q"]) for a in res["answers"])
    assert "Email" in qs and "sponsorship" in qs.lower()


def test_dry_run_stops_before_submit(page_and_job):
    from autoapply.apply import agent
    page, job = page_and_job
    res = agent.run(page, job, 2, dry_run=True, decide=policy())
    assert res["status"] == "dry_run"
    assert "application was sent" not in page.inner_text("body").lower()


def test_wrong_country_blocked(page_and_job):
    from autoapply.apply import agent
    from autoapply.apply.form_filler import NeedsYou
    page, job = page_and_job
    with pytest.raises(NeedsYou) as e:
        agent.run(page, job, 3, decide=policy(city="Karachi, Sindh, Pakistan"))
    assert "pre-submit check" in str(e.value)


def test_stuck_detector(page_and_job):
    from autoapply.apply import agent
    from autoapply.apply.form_filler import NeedsYou
    page, job = page_and_job
    with pytest.raises(NeedsYou) as e:
        agent.run(page, job, 4, decide=policy(stuck=True))
    assert e.value.kind == "stuck"


def test_unknown_question_goes_to_queue(page_and_job):
    from autoapply.apply import agent
    from autoapply.apply.form_filler import NeedsYou
    page, job = page_and_job
    with pytest.raises(NeedsYou) as e:
        agent.run(page, job, 5, decide=policy(unknown=True))
    assert e.value.kind == "question"
    qs = db.rows("SELECT question FROM questions")
    assert qs and "years" in qs[0]["question"].lower()
    with db.conn() as c:
        c.execute("UPDATE questions SET answer='1'")
    assert list(db.learned_answers().values()) == ["1"]


def test_parallel_runner_handles_many_jobs(monkeypatch, tmp_path):
    """3 career-page jobs + 1 portal job: all handled, career pages in parallel, statuses written."""
    from autoapply.apply import runner, agent, browser
    from autoapply import ramp
    for i, (ats, ch) in enumerate([("lever", "lever"), ("greenhouse", "greenhouse"), ("other", "other"), ("naukri", "naukri")], 1):
        db.add_job({"source": ats, "ats": ats, "company": f"C{i}", "title": f"GTM Engineer {i}", "url": f"https://x/{i}"})
        with db.conn() as c:
            c.execute("INSERT INTO applications (job_id, channel, status) VALUES (?,?, 'approved')", (i, ch))
    seen = []
    monkeypatch.setattr(agent, "run", lambda page, job, app_id, **k: (seen.append(job["company"]) or
                        {"status": "applied", "answers": [], "screenshot": "", "steps": 3}))
    class FakeB:
        def __init__(self, *a, **k): pass
        def __enter__(self):
            P = type("P", (), {"close": lambda s: None})
            C = type("C", (), {"new_page": lambda s: P(), "pages": []})
            self.ctx = C(); self.page = P(); return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(browser, "Browser", FakeB); monkeypatch.setattr(browser, "Ephemeral", FakeB)
    monkeypatch.setitem(runner.CONFIG["ramp"], "delay_seconds", [0, 0]); monkeypatch.setitem(runner.CONFIG["ramp"], "slow_sites_delay", [0, 0])
    monkeypatch.setattr(ramp, "remaining_today", lambda channel=None: 10)
    out = runner.run(max_apps=10, dry_run=False, ignore_hours=True)
    assert out["applied"] == 4 and sorted(seen) == ["C1", "C2", "C3", "C4"]
    assert {r["status"] for r in db.rows("SELECT status FROM applications")} == {"applied"}


def test_round_robin_and_site_pause():
    from autoapply.apply.runner import round_robin
    jobs = [{"c": "linkedin"}, {"c": "linkedin"}, {"c": "lever"}, {"c": "naukri"}, {"c": "linkedin"}]
    order = [j["c"] for j in round_robin(jobs, lambda j: j["c"])]
    assert order[:3] == ["linkedin", "lever", "naukri"] and all(a != b for a, b in zip(order, order[1:3]))
    db.site_result("naukri", False, "stuck")
    assert not db.site_paused("naukri")
    db.site_result("naukri", False, "stuck")
    assert db.site_paused("naukri")


CAPTCHA_FORM = """<html><body><h1>Apply</h1>
<label for="em">Email *</label><input id="em" type="email" required>
<label for="cap">Captcha *</label><img alt="code"><input id="cap" required>
<button onclick="if(cap.value.length>=3){document.body.innerHTML='<h1>Thank you for applying!</h1>'}">Submit application</button>
<script>{human}</script></body></html>"""


def captcha_policy():
    import json

    def decide(system, user, img):
        screen = json.loads(user.split("SCREEN:\n", 1)[1])
        if "thank you for applying" in screen["visible_text"].lower():
            return {"outcome": "submitted", "actions": []}
        acts = []
        for e in screen["elements"]:
            if e["kind"] == "email" and not e.get("value"):
                acts.append({"type": "fill", "id": e["id"], "value": "you@example.com"})
        # a sloppy model would call the CAPTCHA an unknown question; the agent must not file it as one
        if any("captcha" in (e.get("label") or "").lower() and not e.get("value") for e in screen["elements"]):
            return {"outcome": "needs_human", "actions": acts, "unknown_questions": ["Captcha"]}
        btn = next(e["id"] for e in screen["elements"] if e["kind"] == "button")
        return {"outcome": None, "actions": acts + [{"type": "click", "id": btn, "final_submit": True}]}
    return decide


def _captcha_page(tmp_path, human_js):
    f = tmp_path / "cap.html"; f.write_text(CAPTCHA_FORM.replace("{human}", human_js))
    return {"title": "Product Intern", "company": "Keka Co", "location": "", "ats": "other",
            "url": f.as_uri(), "apply_url": f.as_uri(), "description": ""}


def test_captcha_waits_for_human_then_submits(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    alerts = []
    job = _captcha_page(tmp_path, "setTimeout(() => document.getElementById('cap').value = 'X7K2P', 5000)")  # 'you' type it
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        res = agent.run(page, job, 7, decide=captcha_policy(), on_captcha=lambda j: alerts.append(j["company"]))
        b.close()
    assert res["status"] == "applied" and alerts == ["Keka Co"]
    assert not db.rows("SELECT * FROM questions")            # never filed as a question
    assert agent.CAPTCHA_STATE == {}                         # banner cleared


def test_captcha_timeout_hands_job_to_you(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    from autoapply.apply.form_filler import NeedsYou
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    monkeypatch.setitem(agent.A, "captcha_wait_seconds", 4)
    job = _captcha_page(tmp_path, "")
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        with pytest.raises(NeedsYou) as e:
            agent.run(page, job, 8, decide=captcha_policy())
        b.close()
    assert e.value.kind == "captcha" and not db.rows("SELECT * FROM questions")
