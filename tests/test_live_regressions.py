"""Regressions from the first live run (2026-12-07): Lever resume + location, Naukri chat, hCaptcha detection."""
import json

import pytest

from autoapply import db

LEVER = """<html><body><h2>Growth Intern</h2>
<label>Resume/CV</label><button type="button" id="att" onclick="document.getElementById('rf').click()">ATTACH RESUME/CV</button>
<input type="file" id="rf" name="resume" style="display:none" onchange="document.getElementById('fn').innerText=this.files[0].name">
<span id="fn"></span>
<label for="nm">Full name *</label><input id="nm" required>
<label for="loc">What is your location?</label>
<select id="loc"><option></option><option>British Indian Ocean Territory</option><option>India</option><option>Indonesia</option></select>
<button type="submit" onclick="if(!document.getElementById('rf').files.length){return false};document.body.innerHTML='<h1>Application submitted! Thank you for applying.</h1>'">Submit application</button>
</body></html>"""

NAUKRI = """<html><body><h2>Back Office Executive</h2>
<div id="chat"><p id="q">What is your current CTC in Lacs per annum?</p>
<div contenteditable="true" id="box" style="border:1px solid #000;min-height:20px"></div>
<div class="sendMsg" style="cursor:pointer" onclick="if(document.getElementById('box').innerText.trim()){document.body.innerHTML='<h1>You have successfully applied</h1>'}">Save</div></div>
</body></html>"""


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


def run_page(tmp_path, monkeypatch, html, decide, ats="lever"):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    f = tmp_path / "p.html"; f.write_text(html)
    job = {"title": "Growth Intern", "company": "Paytm", "location": "Noida", "ats": ats, "url": f.as_uri(),
           "apply_url": f.as_uri(), "description": ""}
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        try:
            return agent.run(page, job, 1, decide=decide), page
        finally:
            pass


def test_lever_resume_attached_and_india_not_british_territory(tmp_path, monkeypatch):
    seen = {}

    def decide(system, user, img):
        s = json.loads(user.split("SCREEN:\n", 1)[1])
        if "thank you for applying" in s["visible_text"].lower():
            return {"outcome": "submitted", "actions": []}
        acts = []
        for e in s["elements"]:
            if e["kind"] == "text" and "name" in e["label"].lower() and not e.get("value"):
                acts.append({"type": "fill", "id": e["id"], "value": "Kishorekumar Vishwanathan"})
            if e["kind"] == "select":
                acts.append({"type": "select", "id": e["id"], "value": "India"})
        btn = next(e["id"] for e in s["elements"] if e["kind"] == "button" and "submit" in e["label"].lower())
        seen["history"] = s["history"]
        return {"outcome": None, "actions": acts + [{"type": "click", "id": btn, "final_submit": True}]}
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    f = tmp_path / "lever.html"; f.write_text(LEVER)
    job = {"title": "Growth Intern", "company": "Paytm", "location": "", "ats": "lever", "url": f.as_uri(), "apply_url": f.as_uri()}
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        res = agent.run(page, job, 1, decide=decide)
        b.close()
    assert res["status"] == "applied"                           # only possible if the resume really got attached
    assert any(h.get("did") == "upload" for h in seen["history"])
    assert any(a["a"] == "India" or a["q"].startswith("What is your location") for a in res["answers"])


def test_pick_option_never_british_indian_ocean_territory():
    from autoapply.apply.agent import _pick_option
    opts = ["British Indian Ocean Territory", "India", "Indonesia"]
    assert _pick_option("India", opts, {"label": "What is your location?"}) == "India"
    assert _pick_option("Pune, India", ["Pune, Maharashtra, India", "Punerland, Pakistan"], {"label": "City"}) == "Pune, Maharashtra, India"


def test_review_blocks_wrong_country(tmp_path):
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    from autoapply.apply.form_filler import NeedsYou
    f = tmp_path / "r.html"
    f.write_text('<label for="c">What is your location?</label><select id="c"><option selected>British Indian Ocean Territory</option></select>')
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page(); page.goto(f.as_uri())
        with pytest.raises(NeedsYou):
            agent._review(page)
        b.close()


def test_naukri_chat_save_div_and_lpa(tmp_path, monkeypatch):
    def decide(system, user, img):
        s = json.loads(user.split("SCREEN:\n", 1)[1])
        if "successfully applied" in s["visible_text"].lower():
            return {"outcome": "submitted", "actions": []}
        box = next(e["id"] for e in s["elements"] if e["kind"] == "contenteditable")
        save = next(e["id"] for e in s["elements"] if e["kind"] == "button" and e["label"] == "Save")
        assert '"current_ctc_lpa"' in system or "Lacs per annum" in system
        return {"outcome": None, "actions": [{"type": "fill", "id": box, "value": "3.6"},
                                             {"type": "click", "id": save, "final_submit": True}]}
    from playwright.sync_api import sync_playwright
    from autoapply.apply import agent
    monkeypatch.setattr(agent, "SCREENSHOTS", tmp_path)
    f = tmp_path / "n.html"; f.write_text(NAUKRI)
    job = {"title": "Back Office Executive", "company": "Sandesh", "location": "", "ats": "naukri", "url": f.as_uri(), "apply_url": f.as_uri()}
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        res = agent.run(page, job, 2, decide=decide)
        b.close()
    assert res["status"] == "applied" and any(a["a"] == "3.6" for a in res["answers"])


def test_hcaptcha_iframe_title_detected(tmp_path):
    from playwright.sync_api import sync_playwright
    from autoapply.apply.form_filler import _visible_challenge
    f = tmp_path / "h.html"
    f.write_text('<iframe title="Main content of the hCaptcha challenge" style="width:400px;height:500px" srcdoc="<p>pick</p>"></iframe>')
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page(); page.goto(f.as_uri())
        assert _visible_challenge(page)
        b.close()
