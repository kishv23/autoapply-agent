"""No job twice: the same opening on two sites / under two company spellings is one job; applying yourself
(button or email to either inbox) lands in the Sent tracker and the agent never applies again."""
import pytest

from autoapply import db

INBOX = "portal.inbox@example.com"


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


def job(company, title, url="https://x/1", source="linkedin"):
    return {"source": source, "ats": "other", "company": company, "title": title, "url": url}


def test_same_job_other_site_is_not_added_twice():
    assert db.add_job(job("Paytmpayments", "Growth Intern - Noida/Gurgaon", "https://jobs.lever.co/paytmpayments/1"))
    assert not db.add_job(job("Paytm", "Growth Intern - Noida/Gurgaon", "https://www.naukri.com/j/2", "naukri"))
    assert db.add_job(job("Model N", "Associate Product Manager", "https://b"))
    assert not db.add_job(job("Modeln Inc", "Associate Product Manager", "https://jobs.lever.co/modeln/9"))
    assert db.add_job(job("Acme Pvt Ltd", "Intern - Product Management (Remote)", "https://c"))
    assert not db.add_job(job("ACME", "Product Management Intern", "https://d"))
    assert db.add_job(job("Fairdeal Market", "Product Analyst Intern", "https://fairdealmarket.keka.com/careers/1"))
    assert not db.add_job(job("FDM", "Product Analyst Intern", "https://fairdealmarket.keka.com/careers/1/apply"))
    assert db.add_job(job("Zycus", "Product Management Intern"))            # different company: a different job
    assert db.add_job(job("Paytm", "Founder's Office Intern"))              # different role at the same company


def test_existing_duplicates_merged_keeping_the_applied_one():
    with db.conn() as c:
        for i, (co, t) in enumerate([("Paytmpayments", "Product Intern"), ("Paytm", "Product Intern"), ("Other", "Product Intern")], 1):
            c.execute("INSERT INTO jobs (id, company, title, url, verdict, dedupe_key) VALUES (?,?,?,?,?,?)",
                      (i, co, t, f"https://x/{i}", "queued", f"k{i}"))
        c.execute("INSERT INTO applications (job_id, channel, status, applied_at) VALUES (1,'lever','acknowledged','2026-12-07')")
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (2,'naukri','approved')")
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (3,'other','approved')")
    db.repair()
    j = {r["id"]: r for r in db.rows("SELECT id, dup_of FROM jobs")}
    a = {r["job_id"]: r for r in db.rows("SELECT job_id, status, note FROM applications")}
    assert j[2]["dup_of"] == 1 and j[1]["dup_of"] is None and j[3]["dup_of"] is None
    assert a[2]["status"] == "skipped" and "already applied" in a[2]["note"] and a[3]["status"] == "approved"


def _classify(monkeypatch, out):
    from autoapply.inbox import gmail as G
    monkeypatch.setattr(G, "chat_json", lambda *a, **k: out)
    return G


def test_confirmation_email_for_queued_job_marks_it_sent(monkeypatch):
    from tests.test_gmail_multi import Fake, msg
    db.add_job(job("Acme", "Product Intern"))
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1,'other','approved')")
    G = _classify(monkeypatch, {"category": "acknowledged", "application_id": None, "company": "Acme", "role": "Product Intern"})
    box = Fake({"m": msg("Acme <careers@acme.example>", "Thank you for applying to Acme", "We received your application")}, {})
    monkeypatch.setattr(G, "connected", lambda: [INBOX]); monkeypatch.setattr(G, "service", lambda e=None: box)
    G.run()
    a = db.rows("SELECT status, note, applied_at FROM applications")[0]
    assert a["status"] == "acknowledged" and a["applied_at"]
    assert "confirmed by email to " + INBOX in str(db.rows("SELECT detail FROM events"))


def test_unknown_confirmation_and_application_email_are_tracked(monkeypatch):
    from tests.test_gmail_multi import Fake, msg
    from autoapply import web
    G = _classify(monkeypatch, {"category": "acknowledged", "application_id": None, "company": "Globex", "role": "APM Intern"})
    box = Fake({"m": msg("Globex Talent <jobs@globex.example>", "Your application to Globex", "Thanks for applying for APM Intern")},
               {"s": msg("me", "Application for Founder's Office Intern", "Please find my resume", to="founder@initech.example")})
    monkeypatch.setattr(G, "connected", lambda: [INBOX]); monkeypatch.setattr(G, "service", lambda e=None: box)
    G.run()
    t = {r["company"]: r for r in web.tracker({})["rows"]}
    assert set(t) == {"Globex", "Initech"}
    assert t["Globex"]["by"] == "you" and INBOX in t["Globex"]["via"]
    assert t["Initech"]["title"] == "Founder's Office Intern" and "you emailed from" in t["Initech"]["via"]
    G.run()                                                       # second run: nothing doubled
    assert len(web.tracker({})["rows"]) == 2
