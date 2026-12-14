"""Offline tests: no API keys or internet needed. Run:  python -m pytest -q tests"""
import base64
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from autoapply import db, filters, ramp
from autoapply.ats_detect import detect

FORM_HTML = """<html><body><form action="{thanks}" method="get">
<label for="first_name">First Name *</label><input id="first_name" name="first_name" required>
<label for="last_name">Last Name *</label><input id="last_name" name="last_name" required>
<label for="email">Email *</label><input id="email" type="email" name="email" required>
<label for="phone">Phone</label><input id="phone" type="tel" name="phone">
<label for="resume">Resume/CV *</label><input id="resume" type="file" name="resume" required>
<label for="li">LinkedIn Profile</label><input id="li" name="linkedin">
<fieldset><legend>Do you require visa sponsorship to work in the US?</legend>
  <label><input type="radio" name="visa" value="y"> Yes</label>
  <label><input type="radio" name="visa" value="n"> No</label></fieldset>
<label for="country">Country</label><select id="country" name="country"><option></option><option>United States</option><option>India</option></select>
<label for="why">Why do you want to work here? *</label><textarea id="why" name="why" required></textarea>
{extra}
<label><input type="checkbox" name="consent" required> I agree to the privacy policy</label>
<button type="submit">Submit application</button></form></body></html>"""
THANKS = "<html><body><h1>Thank you for applying!</h1><p>Your application has been received.</p></body></html>"


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    yield


def test_ats_detect():
    assert detect("https://job-boards.greenhouse.io/acme/jobs/123") == ("greenhouse", "acme")
    assert detect("https://boards.greenhouse.io/embed/job_app?for=acme&token=1") == ("greenhouse", "acme")
    assert detect("https://jobs.lever.co/acme/abc-123/apply") == ("lever", "acme")
    assert detect("https://jobs.ashbyhq.com/acme/uuid") == ("ashby", "acme")
    assert detect("https://www.linkedin.com/jobs/view/1")[0] == "linkedin"
    assert detect("https://example.com/careers")[0] == "other"


def test_filters():
    assert filters.title_ok("GTM Engineer Intern")
    assert filters.title_ok("Founder's Office Associate")
    assert not filters.title_ok("Senior GTM Engineer")
    assert not filters.title_ok("Accountant")
    assert filters.location_ok("Bengaluru, Karnataka, India")
    assert filters.location_ok("Remote - Worldwide")
    assert not filters.location_ok("San Francisco, CA")
    assert not filters.location_ok("San Francisco, CA", remote_flag=True)       # a site's remote flag isn't proof
    assert not filters.location_ok("Remote, United States")                      # remote only for US residents
    assert filters.location_ok("Remote, Anywhere in the World") and filters.location_ok("Remote, India")
    assert not filters.experience_ok("You have 5+ years of experience in sales")
    assert not filters.experience_ok("3-5 years of experience") and not filters.experience_ok("minimum 2 years")
    assert filters.experience_ok("0-1 years, freshers welcome") and filters.experience_ok("1-3 years")
    assert not filters.experience_ok("", "https://www.naukri.com/job-listings-x-2-to-5-years-0712")
    # your level: no senior / manager roles unless clearly entry level
    assert not filters.title_ok("Sales & Growth Manager (Founder's Office)") and not filters.title_ok("GTM Lead")
    assert filters.level_ok("Associate Product Manager") and filters.title_ok("Product Manager Intern")
    assert filters.family_of("Software Engineer - AEM Fullstack (GTM)") == "SDE"   # not GTM, but an SDE role (9 Dec)
    assert not filters.title_place_ok("Product Management Intern (2027) - Belgrade")


def test_ramp(monkeypatch):
    start = ramp.R["start_date"]
    start = date.fromisoformat(start) if isinstance(start, str) else start
    t = ramp.R["daily_targets"]
    assert ramp.day_number(start) == 1 and ramp.daily_target(start) == t[0]
    assert ramp.daily_target(start + timedelta(days=2)) == t[min(2, len(t) - 1)]
    assert ramp.daily_target(start + timedelta(days=30)) == t[-1]
    monkeypatch.setitem(ramp.R, "approval_days", 3)
    assert ramp.approval_required(start) and not ramp.approval_required(start + timedelta(days=5))
    monkeypatch.setitem(ramp.R, "approval_days", 0)      # hands-off default
    assert not ramp.approval_required(start)


def test_dedupe_and_status_precedence():
    j = {"source": "lever", "ats": "lever", "company": "Acme Inc", "title": "GTM Engineer", "url": "u1"}
    assert db.add_job(j) and not db.add_job({**j, "company": "ACME", "url": "u2"})
    jid = db.rows("SELECT id FROM jobs")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (?,?,?)", (jid, "lever", "applied"))
    db.set_status(1, "interview", "call on Monday")
    db.set_status(1, "acknowledged")          # late auto-reply must not downgrade
    assert db.rows("SELECT status FROM applications")[0]["status"] == "interview"


def test_scoring_queue(monkeypatch):
    from autoapply import scoring
    monkeypatch.setitem(scoring.CONFIG["scoring"], "ai_gate", True)
    monkeypatch.setattr(scoring, "chat_json", lambda *a, **k: {"score": 82, "verdict": "apply", "reasons": ["fit"]})
    db.add_job({"source": "greenhouse", "ats": "greenhouse", "company": "A", "title": "GTM Engineer Intern",
                "location": "Pune, India", "url": "x", "description": "freshers"})
    db.add_job({"source": "linkedin", "ats": "workday", "company": "B", "title": "Product Intern",
                "location": "Remote", "url": "y", "description": ""})
    db.add_job({"source": "lever", "ats": "lever", "company": "C", "title": "Senior Growth Engineer",
                "location": "India", "url": "z", "description": ""})
    out = scoring.run()
    assert out["queued"] == 2 and out["rejected"] == 1
    st = {r["company"]: r["status"] for r in db.rows("SELECT j.company, a.status FROM applications a JOIN jobs j ON j.id=a.job_id")}
    assert st["B"] == "approved"            # Workday: the agent applies with your saved Edge sign-in (10 Dec)
    assert st["A"] in ("awaiting_approval", "approved")


def _fake_fill(system, user, smart=False):
    """Stands in for OpenAI: answers by label, like the real prompt asks."""
    fields = json.loads(user.split("FORM FIELDS:\n", 1)[1])
    vals = {"first name": "Kishorekumar", "last name": "Vishwanathan", "email": "you@example.com",
            "phone": "+91 9876543210", "linkedin": "https://www.linkedin.com/in/kk3707",
            "sponsorship": "Yes", "country": "India", "why do you want": "I build autonomous GTM systems.",
            "privacy": True}
    out, unknown = [], []
    for f in fields:
        lab = f["label"].lower()
        hit = next((v for k, v in vals.items() if k in lab), None)
        if hit is None:
            if f["required"]:
                unknown.append({"idx": f["idx"], "label": f["label"]})
        else:
            out.append({"idx": f["idx"], "value": hit})
    return {"fields": out, "unknown": unknown}


def _make_form(tmp_path, extra=""):
    thanks = tmp_path / "thanks.html"; thanks.write_text(THANKS)
    form = tmp_path / "form.html"; form.write_text(FORM_HTML.format(thanks=thanks.as_uri(), extra=extra))
    return form.as_uri()


def _job(url):
    return {"title": "GTM Engineer Intern", "company": "Acme", "location": "Remote", "apply_url": url, "url": url,
            "ats": "greenhouse", "description": "Build GTM automations."}


def test_form_filler_end_to_end(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import form_filler
    monkeypatch.setattr(form_filler, "chat_json", _fake_fill)
    monkeypatch.setattr(form_filler, "SCREENSHOTS", tmp_path)
    url = _make_form(tmp_path)
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        res = form_filler.apply_to(page, _job(url), 1)
        b.close()
    assert res["status"] == "applied"
    assert Path(res["screenshot"]).exists()
    qs = {a["q"] for a in res["answers"]}
    assert any("Email" in q for q in qs) and any("sponsorship" in q for q in qs)


def test_form_filler_unknown_question_goes_to_human(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import form_filler
    monkeypatch.setattr(form_filler, "chat_json", _fake_fill)
    monkeypatch.setattr(form_filler, "SCREENSHOTS", tmp_path)
    url = _make_form(tmp_path, extra='<label for="ctc">Expected CTC *</label><input id="ctc" name="ctc" required>')
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        with pytest.raises(form_filler.NeedsYou) as e:
            form_filler.apply_to(page, _job(url), 2)
        b.close()
    assert "Expected CTC" in str(e.value)


def test_gmail_body_and_match():
    from autoapply.inbox import gmail
    data = base64.urlsafe_b64encode(b"Hi, thanks for applying to Acme. Let's schedule an interview.").decode()
    assert "schedule an interview" in gmail._body({"mimeType": "multipart/alternative",
                                                   "parts": [{"mimeType": "text/plain", "body": {"data": data}}]})
    db.add_job({"source": "lever", "ats": "lever", "company": "Acme", "title": "GTM Engineer", "url": "u"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1,'lever','applied')")
    assert gmail._fallback_match("no-reply@hire.lever.co", "Your application to Acme", "") == 1


def test_no_ai_gate_applies_to_every_role_match(monkeypatch):
    from autoapply import scoring
    monkeypatch.setitem(scoring.CONFIG["scoring"], "ai_gate", False)
    monkeypatch.setattr(scoring, "chat_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI must not be called")))
    db.add_job({"source": "lever", "ats": "lever", "company": "A", "title": "GTM Engineer", "location": "Remote", "url": "a"})
    db.add_job({"source": "lever", "ats": "lever", "company": "B", "title": "Senior GTM Engineer", "location": "Remote", "url": "b"})
    out = scoring.run()
    assert out["queued"] == 1 and out["rejected"] == 1
