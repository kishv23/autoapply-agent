"""Portal API smoke tests (no browser needed)."""
import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from autoapply import db


@pytest.fixture
def server(tmp_path, monkeypatch):
    from autoapply import web, settings
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db"); db.init()
    comp = tmp_path / "companies.yaml"
    monkeypatch.setattr(web, "load_companies", lambda: json.loads(comp.read_text()) if comp.exists() else {"greenhouse": [], "lever": [], "ashby": []})
    monkeypatch.setattr(web, "save_companies", lambda d: comp.write_text(json.dumps(d)))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def call(base, path, body=None, origin=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **({"Origin": origin} if origin else {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def test_pages_and_api(server):
    for p in ["/api/overview", "/api/accounts", "/api/applications", "/api/jobs", "/api/questions", "/api/replies",
              "/api/leads", "/api/companies", "/api/logs", "/api/settings"]:
        assert call(server, p)[0] == 200, p
    with urllib.request.urlopen(server + "/queue") as r:      # SPA route serves the shell
        assert b"AutoApply" in r.read()


def test_flow_approve_question_company(server):
    db.add_job({"source": "lever", "ats": "lever", "company": "Acme", "title": "GTM Engineer Intern", "url": "https://x/1"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1,'lever','awaiting_approval')")
    assert call(server, "/api/applications/1/approve", {})[0] == 200
    assert db.rows("SELECT status FROM applications")[0]["status"] == "approved"
    db.add_question("Expected CTC?", 1)
    assert call(server, "/api/questions/1/answer", {"answer": ""})[0] == 400
    assert call(server, "/api/questions/1/answer", {"answer": "INR 8 LPA"})[0] == 200
    s, r = call(server, "/api/companies", {"url": "https://jobs.lever.co/acme"})
    assert s == 200 and "lever" in r["added"]
    s, r = call(server, "/api/companies", {"url": "https://acme.com/careers"})
    assert s == 200 and r["added"] == "career page"


def test_apply_url_validation_and_origin_guard(server):
    assert call(server, "/api/apply_url", {"url": "javascript:alert(1)"})[0] == 400
    assert call(server, "/api/run/score", {}, origin="https://evil.example")[0] == 403
    assert call(server, "/api/apply_url", {"url": "https://acme.com/careers/gtm", "now": False})[0] == 200
    assert db.rows("SELECT status FROM applications")[0]["status"] == "approved"


def test_settings_roundtrip(server):
    from autoapply.settings import CONFIG
    before = CONFIG["apply"]["dry_run"]
    s, r = call(server, "/api/settings", {"dry_run": True, "min_score": 70})
    assert s == 200 and r["dry_run"] is True and r["min_score"] == 70
    assert db.get_settings()["min_score"] == 70
    CONFIG["apply"]["dry_run"] = before; CONFIG["scoring"]["min_score"] = 65


def test_health_and_repair(server):
    s, h = call(server, "/api/health")
    assert s == 200 and any("Database writable" in c["name"] and c["ok"] for c in h)
    db.add_question("Captcha", None)
    db.add_job({"source": "indeed", "ats": "other", "company": "X", "title": "Product Intern", "url": "https://in.indeed.com/viewjob?jk=1",
                "apply_url": "https://in.indeed.com/viewjob?jk=1"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1,'other','approved')")
    db.repair()
    assert not db.rows("SELECT * FROM questions")
    assert db.rows("SELECT ats FROM jobs")[0]["ats"] == "indeed"
    assert db.rows("SELECT status FROM applications")[0]["status"] == "approved"   # in your Edge, Indeed goes out like any site


def test_role_search_worldwide(server, monkeypatch):
    from autoapply.discovery import search, ats
    fake = {
        "jobs.lever.co": [{"link": "https://jobs.lever.co/clayco/abc", "title": "GTM Engineer - Clay Co"}],
        "keka.com/careers": [{"link": "https://fdm.keka.com/careers/jobdetails/9", "title": "GTM Engineer Intern | FDM Digital",
                              "snippet": "Gurgaon, 0-1 years"}],
        "jobs.ashbyhq.com": [{"link": "https://jobs.ashbyhq.com/x/1", "title": "Senior Accountant - X"}],
    }
    monkeypatch.setattr(search, "serper", lambda q, num=20, tbs=None: next((v for k, v in fake.items() if f"site:{k} " in q), []))
    monkeypatch.setattr(search, "load_companies", lambda: {"greenhouse": [], "lever": [], "ashby": []})
    monkeypatch.setattr(search, "save_companies", lambda d: None)
    monkeypatch.setitem(ats.FETCHERS, "lever", lambda slug: iter([
        {"source": "lever", "ats": "lever", "company": "Clayco", "title": "GTM Engineer", "url": "https://jobs.lever.co/clayco/abc",
         "apply_url": "https://jobs.lever.co/clayco/abc/apply", "description": "full JD"},
        {"source": "lever", "ats": "lever", "company": "Clayco", "title": "Office Manager", "url": "https://jobs.lever.co/clayco/z"}]))
    out = search.role_search("GTM engineer")
    titles = {r["title"]: r for r in db.rows("SELECT title, company, ats, source FROM jobs")}
    assert out["new"] == 2 and set(titles) == {"GTM Engineer", "GTM Engineer Intern"}
    assert titles["GTM Engineer Intern"]["company"] == "Fdm" and titles["GTM Engineer"]["ats"] == "lever"
    assert titles["GTM Engineer"]["source"] == "career_page" and titles["GTM Engineer Intern"]["source"] == "keka"


def test_tracker_counts_and_proof(server):
    for i, (note, by) in enumerate([('sent by agent · confirmation: "Thank you for applying!"', "bot"), ("applied by you", "you")], 1):
        db.add_job({"source": "lever", "ats": "lever", "company": f"C{i}", "title": f"GTM Engineer {i}", "url": f"https://x/{i}"})
        with db.conn() as c:
            c.execute("INSERT INTO applications (job_id, channel, status, note, applied_at) VALUES (?,?,?,?,?)",
                      (i, "lever", "applied", note, db.ts()))
    s, t = call(server, "/api/tracker")
    assert s == 200 and t["today"] == 2 and t["all"] == 2
    assert {r["by"] for r in t["rows"]} == {"agent", "you"}
    assert any(r["proof"] == "Thank you for applying!" for r in t["rows"])
