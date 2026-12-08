"""The one button: today's remaining limit in one go, stops by itself when reached; a new day waits for your press."""
import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()
    from autoapply import web
    monkeypatch.setattr(web.tasks, "submit", lambda *a, **k: None)
    web.STATE["bot_on"] = False


def _job(i, status="awaiting_approval"):
    db.add_job({"source": "lever", "ats": "lever", "company": f"Co{i}", "title": "Product Intern", "url": f"https://jobs.lever.co/co{i}/1"})
    jid = db.rows("SELECT id FROM jobs ORDER BY id DESC LIMIT 1")[0]["id"]
    with db.conn() as c:
        c.execute("UPDATE jobs SET verdict='queued' WHERE id=?", (jid,))
        c.execute("INSERT INTO applications (job_id, channel, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                  (jid, "lever", status, db.ts(), db.ts()))


def test_batch_starts_and_stops_itself(monkeypatch):
    from autoapply import web, ramp
    for i in range(3):
        _job(i)
    monkeypatch.setattr(ramp, "remaining_today", lambda channel=None: 3)
    r = web.start_batch()
    assert r["ok"] and r["left"] == 3 and r["queued"] == 3 and web.STATE["bot_on"]
    web.batch_watch(); assert web.STATE["bot_on"]                  # still going
    monkeypatch.setattr(ramp, "remaining_today", lambda channel=None: 0)
    web.batch_watch(); assert not web.STATE["bot_on"]              # today's number reached: it stops by itself
    assert not web.start_batch()["ok"]                             # and says so if pressed again


def test_new_day_waits_for_your_press(monkeypatch):
    from autoapply import web, ramp
    monkeypatch.setattr(ramp, "remaining_today", lambda channel=None: 10)
    _job(9)
    web.start_batch(); assert web.STATE["bot_on"]
    db.put_setting("batch_day", "2026-01-01")                       # yesterday's batch
    web.batch_watch(); assert not web.STATE["bot_on"]


def test_ramp_45_90_150():
    from datetime import date
    from autoapply import ramp
    t = [12, 45, 90, 150]
    old = ramp.R["daily_targets"], ramp.R["start_date"]
    ramp.R["daily_targets"], ramp.R["start_date"] = t, "2026-12-07"
    try:
        assert [ramp.daily_target(date(2026, 12, d)) for d in (8, 9, 10, 20)] == [45, 90, 150, 150]
    finally:
        ramp.R["daily_targets"], ramp.R["start_date"] = old
