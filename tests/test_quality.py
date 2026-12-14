"""Quality order (company site, fresh, exact role, sources that reply) and the weekly results card."""
from datetime import timedelta

import pytest

from autoapply import db, quality
from autoapply.settings import now


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    quality._cache["t"] = 0


def d(days): return (now() - timedelta(days=days)).strftime("%Y-%m-%d")


def test_rank_prefers_company_site_fresh_exact_role():
    jobs = [
        {"app_id": None, "source": "linkedin", "ats": "linkedin", "title": "Business Analyst", "posted_at": d(10)},
        {"app_id": None, "source": "lever", "ats": "lever", "title": "Product Intern", "posted_at": d(1)},
        {"app_id": None, "source": "naukri", "ats": "naukri", "title": "Growth Intern", "posted_at": d(3)},
    ]
    out = quality.rank(jobs)
    assert [j["title"] for j in out] == ["Product Intern", "Growth Intern", "Business Analyst"]
    assert "on the company's own site" in out[0]["quality_why"]


def test_old_postings_skipped_and_results():
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Old Co", "title": "Product Intern",
                "url": "https://x/1", "posted_at": d(60)})
    jid = db.rows("SELECT id FROM jobs")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                  (jid, "linkedin", "approved", db.ts(), db.ts()))
    due = db.rows("SELECT a.id app_id, a.channel, j.* FROM applications a JOIN jobs j ON j.id=a.job_id")
    assert quality.rank(due) == []
    assert db.rows("SELECT status FROM applications")[0]["status"] == "skipped"
    r = quality.results()
    assert r["goal_week"] == 21 and r["sent_week"] == 0 and r["rate"] is None


def test_prepper_skips_hard_mismatch(monkeypatch):
    from autoapply import extension_api as X
    db.add_job({"source": "lever", "ats": "lever", "company": "Acme", "title": "Product Intern", "url": "https://jobs.lever.co/acme/1"})
    jid = db.rows("SELECT id FROM jobs")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                  (jid, "lever", "approved", db.ts(), db.ts()))
    aid = db.rows("SELECT id FROM applications")[0]["id"]
    X.SESSIONS["s1"] = {"sid": "s1", "app_id": aid, "job": {"company": "Acme", "title": "Product Intern"}, "manual": False,
                        "facts": {"PROFILE": {}}, "job_line": "JOB", "log": [], "play": {"hint": ""}}
    monkeypatch.setattr(X, "chat_json", lambda *a, **k: {"cover_note": "x", "fit": {"score": 30, "blockers": ["needs 3 years"]}})
    monkeypatch.setattr(X, "_say", lambda *a, **k: None)
    try:
        X._prepare("s1")
        assert X.SESSIONS["s1"]["cancelled"][0] == "skipped"
        assert db.rows("SELECT status, note FROM applications")[0]["status"] == "skipped"
    finally:
        X.SESSIONS.pop("s1", None)


def test_keka_listing_split_and_your_click_beats_company_limit():
    from autoapply.discovery.career_pages import split_listing
    p = split_listing("Product Intern 5 days ago Office - Sector 58 - Gurgaon 0.6 Years Full Time")
    assert p == {"title": "Product Intern", "location": "Office - Sector 58 - Gurgaon", "experience": "0.6 Years", "days_ago": 5}
    from autoapply.apply import runner
    for i in range(3):
        db.add_job({"source": "career_page", "ats": "keka", "company": "Nutrabay", "title": f"Product Intern {i}",
                    "url": f"https://nutrabay.keka.com/careers/jobdetails/{i}"})
    ids = [r["id"] for r in db.rows("SELECT id FROM jobs ORDER BY id")]
    with db.conn() as c:
        for n, jid in enumerate(ids):
            st, at = ("applied", db.ts()) if n < 2 else ("approved", None)
            c.execute("INSERT INTO applications (job_id, channel, status, note, applied_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                      (jid, "keka", st, "you clicked Apply" if n == 2 else "", at, db.ts(), db.ts()))
    aid = db.rows("SELECT id FROM applications WHERE status='approved'")[0]["id"]
    picked = runner._select(runner._due(only_ids=[aid]), 1, False, [aid], {"paused_sites": []})
    assert picked and picked[0]["app_id"] == aid                 # 2 already sent there, but you chose it: it goes
    db.clean_queue()
    assert db.rows("SELECT status FROM applications WHERE id=?", (aid,))[0]["status"] == "approved"


def test_one_company_failing_does_not_pause_all_of_greenhouse():
    from autoapply.apply.agent import site_key
    a = {"ats": "greenhouse", "url": "https://job-boards.greenhouse.io/zinier/jobs/1"}
    b = {"ats": "greenhouse", "url": "https://job-boards.greenhouse.io/karya/jobs/2"}
    for _ in range(2):
        db.site_result(site_key(a), False, "stuck")
    assert db.site_paused(site_key(a)) and not db.site_paused(site_key(b))
    assert site_key({"ats": "linkedin", "url": "https://www.linkedin.com/jobs/view/1"}) == "linkedin"   # portals: whole site
    with db.conn() as c:                                       # an old whole-Greenhouse pause is lifted at start
        c.execute("INSERT OR REPLACE INTO site_state (site, fail_streak, paused_until, reason) VALUES ('greenhouse', 0, '2999-01-01', 'x')")
    db.repair()
    assert not db.site_paused("greenhouse")
