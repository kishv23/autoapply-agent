"""An interview email must attach to the right company, never fall onto an unrelated job whose company is a generic
portal name like 'LinkedIn'."""
from pathlib import Path

from autoapply import db
from autoapply.inbox.gmail import _company_matches, fix_wrong_matches


def _seed(tmp_path):
    db.DB_PATH = tmp_path / "t.db"
    db.init()
    # app A: company unknown at apply time -> stored as the portal name "LinkedIn", applied via SmartRecruiters
    db.add_job({"source": "linkedin", "ats": "smartrecruiters", "company": "LinkedIn", "title": "Software Engineer - Fullstack (GTM)",
                "url": "https://jobs.smartrecruiters.com/x/123"})
    jid = db.rows("SELECT id FROM jobs ORDER BY id DESC LIMIT 1")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status, applied_at) VALUES (?,?,?,?)", (jid, "smartrecruiters", "applied", db.ts()))
    return db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))[0]["id"]


def test_horrazon_interview_does_not_match_a_generic_linkedin_job(tmp_path):
    app = _seed(tmp_path)
    # a real interview invite from Horrazon must NOT match the generic-"LinkedIn" SmartRecruiters job
    assert not _company_matches(app, "careers@horrazon.in", "Horrazon | Round 1 Interview",
                                "the Founder's Office Internship at Horrazon AI", "Horrazon AI")
    # a LinkedIn confirmation about a different company must NOT match it either
    assert not _company_matches(app, "jobs-noreply@linkedin.com", "Your application to X at Krishna's Herbal", "", "Krishna's Herbal")


def test_cleanup_rehomes_a_wrongly_matched_interview(tmp_path):
    app = _seed(tmp_path)
    with db.conn() as c:
        c.execute("""INSERT INTO emails (gmail_id, application_id, from_addr, subject, snippet, received_at, category, company, account, direction)
                     VALUES ('g1', ?, 'Horrazon <careers@horrazon.in>', 'Horrazon | Round 1 Interview',
                             'Founder''s Office Internship at Horrazon AI, 30-minute Round 1', ?, 'interview', 'Horrazon AI', 'you@example.com', 'in')""",
                  (app, db.ts()))
        c.execute("UPDATE applications SET status='interview' WHERE id=?", (app,))
    assert fix_wrong_matches() == 1
    assert db.rows("SELECT status FROM applications WHERE id=?", (app,))[0]["status"] == "applied"   # reset
    horra = db.rows("SELECT a.status FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company LIKE '%Horrazon%'")
    assert horra and horra[0]["status"] == "interview"                                               # re-homed
