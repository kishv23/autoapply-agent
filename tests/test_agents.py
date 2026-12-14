"""Per-portal agents: registry, caps, enable/disable, round-robin order, and status scorecards."""
import pytest

from autoapply import db


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init()


def test_registry_covers_phase1_portals():
    from autoapply import agents
    keys = {a["key"] for a in agents.registry()}
    assert {"linkedin", "naukri", "indeed", "internshala", "unstop", "workatastartup"} <= keys


def test_engine_mapping():
    from autoapply import agents
    assert agents.engine_of("linkedin") == "jobspy"
    assert agents.engine_of("naukri") == "jobspy"
    assert agents.engine_of("indeed") == "jobspy"
    assert agents.engine_of("workatastartup") == "google"
    assert agents.engine_of("internshala") == "google"
    assert agents.engine_of("unstop") == "google"


def test_safe_caps_for_risky_portals(monkeypatch):
    from autoapply import agents
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["ramp"], "channel_caps", {})   # no admin overrides -> safe defaults apply
    assert agents.cap("linkedin") == agents.SAFE_CAP["linkedin"]
    assert agents.cap("naukri") == agents.SAFE_CAP["naukri"]
    assert agents.cap("unstop") == agents.DEFAULT_CAP          # non-risky portal gets the higher default


def test_admin_cap_override_wins(monkeypatch):
    from autoapply import agents
    from autoapply.settings import CONFIG
    monkeypatch.setitem(CONFIG["ramp"], "channel_caps", {"linkedin": 9})
    assert agents.cap("linkedin") == 9


def test_enable_disable_persists():
    from autoapply import agents
    assert agents.enabled("unstop")
    agents.set_enabled("unstop", False)
    assert not agents.enabled("unstop")
    assert "unstop" not in [a["key"] for a in agents.registry() if a["enabled"]]
    agents.set_enabled("unstop", True)
    assert agents.enabled("unstop")


def test_due_order_puts_least_recent_first():
    from autoapply import agents
    import time
    now = time.time()
    db.put_setting("agent_last_discover", {k: now for k in agents.phase1()} | {"naukri": 1})  # naukri discovered long ago
    order = agents.due_order()
    assert order[0] == "naukri"                      # oldest goes next
    assert order.index("naukri") < order.index("linkedin")


def test_disabled_agent_not_in_due_order():
    from autoapply import agents
    agents.set_enabled("indeed", False)
    assert "indeed" not in agents.due_order()
    agents.set_enabled("indeed", True)


def test_status_counts(monkeypatch):
    from autoapply import agents
    # one found job + one applied application on naukri
    db.add_job({"source": "naukri", "ats": "naukri", "company": "Acme", "title": "AI Engineer Intern",
                "location": "Remote", "url": "https://naukri.com/job/1", "apply_url": "https://naukri.com/job/1",
                "description": "x"})
    st = agents.status("naukri")
    assert st["key"] == "naukri" and st["engine"] == "jobspy"
    assert st["found_today"] >= 1
    assert "cap" in st and st["cap"] >= 1
