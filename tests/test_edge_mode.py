"""Edge mode guarantee: no button, menu item or scheduled job may open the agent's separate browser
(that caused 'profile already in use' / 'Checking portal logins failed'). Every page's data loads."""
import time

import pytest

from autoapply import db, tasks
from tests.test_web import call, server  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def edge_mode(monkeypatch):
    from autoapply.settings import CONFIG
    from autoapply.apply import browser
    monkeypatch.setitem(CONFIG["apply"], "mode", "extension")
    opened = []
    real = browser.Browser.__init__
    def spy(self, *a, **k):
        opened.append(k)
        return real(self, *a, **k)
    monkeypatch.setattr(browser.Browser, "__init__", spy)
    # no network in tests: searches/inbox return quickly
    from autoapply.discovery import boards, feeds, search, ats
    monkeypatch.setattr(boards, "run", lambda *a, **k: {"seen": 0, "new": 0, "errors": 0})
    monkeypatch.setattr(feeds, "run", lambda *a, **k: {"seen": 0, "new": 0})
    monkeypatch.setattr(ats, "run", lambda *a, **k: {"companies": 0, "seen": 0, "new": 0})
    monkeypatch.setattr(search, "serper", lambda *a, **k: [])
    yield opened


def _wait_tasks():
    for _ in range(100):
        if not tasks.running():
            return
        time.sleep(0.1)


def test_no_button_opens_the_agent_browser(server, edge_mode):
    db.add_job({"source": "linkedin", "ats": "linkedin", "company": "Acme", "title": "Product Intern", "url": "https://x/1"})
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status) VALUES (1,'linkedin','approved')")
    db.put_setting("resume_confirmed", True)
    for path, body in [("/api/run/check_accounts", {}), ("/api/run/apply", {}), ("/api/run/apply", {"dry_run": True}),
                       ("/api/run/portals", {}), ("/api/run/career_pages", {}), ("/api/run/score", {}),
                       ("/api/accounts/check_all", {}), ("/api/accounts/connect_all", {}),
                       ("/api/accounts/linkedin/check", {}), ("/api/accounts/linkedin/connect", {}),
                       ("/api/accounts/iimjobs/connect", {}), ("/api/applications/1/retry", {"now": True}),
                       ("/api/applications/approve_all", {}), ("/api/bot/start", {}), ("/api/bot/stop", {}),
                       ("/api/jobs/1/apply", {})]:
        s, r = call(server, path, body)
        assert s == 200, (path, r)
    _wait_tasks()
    failed = [t for t in tasks.recent(50) if t["status"] == "failed"]
    assert not failed, failed
    assert edge_mode == [], f"agent browser was opened: {edge_mode}"
    from autoapply import scheduler
    scheduler.check_accounts(); scheduler.portals_job(); scheduler.apply_tick()
    assert edge_mode == []


def test_every_page_api_answers(server):
    for p in ["/api/overview", "/api/accounts", "/api/applications", "/api/jobs?view=matched", "/api/jobs?view=inline",
              "/api/jobs?view=applied", "/api/jobs?view=all", "/api/questions", "/api/replies", "/api/leads", "/api/companies",
              "/api/logs", "/api/settings", "/api/sources", "/api/keys", "/api/tracker", "/api/health"]:
        s, r = call(server, p)
        assert s == 200, (p, r)


def test_every_dashboard_button_is_known_to_the_engine(server, edge_mode):
    """Reads app.js/index.html: every data-run button and every fixed /api/ path must exist (no 'unknown: ...')."""
    import re
    from pathlib import Path
    web = Path(__file__).parent.parent / "web"
    src = (web / "app.js").read_text() + (web / "index.html").read_text()
    runs = set(re.findall(r'data-run="([a-z_]+)"', src)) - {"apply_dry"} | {"apply"}
    db.put_setting("resume_confirmed", True)
    for name in sorted(runs):
        s, r = call(server, f"/api/run/{name}", {})
        assert s == 200, (name, r)
    _wait_tasks()
    fixed = {p for p in re.findall(r'["`](/api/[a-z_/]+)["`?]', src) if "$" not in p}
    posts = {"/api/accounts/connect_all", "/api/accounts/mark_all_signed_in", "/api/applications/approve_all",
             "/api/jobs/apply_matched", "/api/keys/seen", "/api/resume/confirm", "/api/companies/remove",
             "/api/accounts/gmail/connect", "/api/apply_url", "/api/keys/add", "/api/roles", "/api/resume"}
    for p in sorted(fixed - {"/api/accounts/gmail/connect"}):      # (that one starts Google's sign-in)
        s, r = call(server, p, None)                                  # page data (GET) ...
        if s == 404:
            s, r = call(server, p, {})                                # ... or an action (POST)
        assert s != 404, (p, r)
