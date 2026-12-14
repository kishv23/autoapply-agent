"""The dashboard itself, in a real browser: every page renders with no JavaScript errors, and key buttons work.
(Catches what syntax checks can't, e.g. code that runs in the wrong order and blanks the whole portal.)"""
import pytest

from autoapply import db
from tests.test_web import server  # noqa: F401

ROUTES = ["jobs", "overview", "accounts", "sites", "queue", "tracker", "applications", "questions", "careers",
          "replies", "leads", "keys", "settings"]


@pytest.fixture
def seeded(server, monkeypatch):
    from autoapply.settings import CONFIG
    from autoapply import web
    monkeypatch.setitem(CONFIG["apply"], "mode", "extension")
    monkeypatch.setattr(web, "maybe_auto_search", lambda: None)      # no network searches from the test
    from autoapply.discovery import boards, feeds, search, ats, career_pages
    monkeypatch.setattr(boards, "run", lambda *a, **k: {"seen": 0, "new": 0, "errors": 0})
    monkeypatch.setattr(feeds, "run", lambda *a, **k: {"seen": 0, "new": 0})
    monkeypatch.setattr(ats, "run", lambda *a, **k: {"companies": 0, "seen": 0, "new": 0})
    monkeypatch.setattr(search, "serper", lambda *a, **k: [])
    monkeypatch.setattr(career_pages, "run", lambda *a, **k: {"pages": 0, "found": 0, "new": 0, "errors": 0})
    import autoapply.inbox.gmail as G
    monkeypatch.setattr(G, "run", lambda *a, **k: {"inboxes": {}})
    for i, (co, t, st) in enumerate([("Acme", "Product Intern", "approved"), ("Beta", "GTM Engineer", "applied"),
                                     ("Gamma", "Founder's Office", None)], 1):
        db.add_job({"source": "linkedin", "ats": "linkedin", "company": co, "title": t, "url": f"https://www.linkedin.com/jobs/view/{i}"})
        with db.conn() as c:
            c.execute("UPDATE jobs SET verdict='queued' WHERE id=?", (i,))
            if st:
                c.execute("INSERT INTO applications (job_id, channel, status, applied_at) VALUES (?,?,?,?)",
                          (i, "linkedin", st, "2026-12-07T20:00:00+05:30" if st == "applied" else None))
    db.add_question("Describe a time you built an AI product", 1, draft="At Eval8 AI I built...")
    db.put_setting("resume_confirmed", True)
    return server


def test_every_page_renders_without_errors(seeded):
    from playwright.sync_api import sync_playwright
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1400, "height": 900})
        where = {"r": "boot"}
        pg.on("pageerror", lambda e: errors.append((where["r"], str(e))))
        pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append((where["r"], m.text)))
        pg.goto(seeded + "/#/jobs"); pg.wait_for_timeout(1500)
        for r in ROUTES:
            where["r"] = r
            pg.goto(f"{seeded}/#/{r}"); pg.wait_for_timeout(700)
            body = pg.inner_text("#view")
            assert body.strip() and "Connecting to the engine" not in body, (r, body[:200])
        # key actions
        where["r"] = "actions"
        pg.goto(seeded + "/#/jobs"); pg.wait_for_timeout(1200)
        assert pg.locator(".un-now").count() == 1                # Up next opens first: now applying + the line
        pg.locator('[data-view="matched"]').click(); pg.wait_for_timeout(1200)
        assert pg.locator(".job").count() >= 2
        pg.locator("[data-jdone]").first.click(); pg.wait_for_timeout(1200)
        pg.locator("[data-open]").first.click(); pg.wait_for_timeout(800)
        assert pg.locator("#drawer").is_visible()
        pg.goto(seeded + "/#/tracker"); pg.wait_for_timeout(1000)
        assert not pg.locator("#drawer").is_visible() and not pg.locator("#scrim").is_visible()   # closes on navigation
        # every "Run now" menu item and the Jobs "Refresh now" button: no red error toast
        where["r"] = "run buttons"
        pg.goto(seeded + "/#/jobs"); pg.wait_for_timeout(1000)
        names = pg.eval_on_selector_all("[data-run]", "els => [...new Set(els.map(e => e.dataset.run))]")
        assert "search" in names
        for n in names:
            pg.evaluate("n => document.querySelector(`[data-run='${n}']`).click()", n); pg.wait_for_timeout(250)
        pg.wait_for_timeout(800)
        bad = [t for t in pg.eval_on_selector_all(".toast.bad", "els => els.map(e => e.innerText)") if "unknown" in t.lower()]
        assert not bad, bad
        pg.goto(seeded + "/#/questions"); pg.wait_for_timeout(800)
        pg.locator("[data-qkeep]").first.click(); pg.wait_for_timeout(800)
        # the agent asks you something: a pop-up with an input box appears on any page; Enter sends it
        where["r"] = "ask pop-up"
        from autoapply import extension_api as X
        import time as _t
        X.ASKS.clear()
        X.ASKS["ab12cd34"] = {"id": "ab12cd34", "kind": "captcha_text", "app_id": 1, "sid": None, "company": "Nutrabay",
                              "title": "Product Intern", "fields": [{"label": "Captcha", "kind": "text", "options": []}],
                              "image": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
                              "note": "Type the characters exactly as shown.", "created": _t.time(), "answer": None,
                              "parked": False, "wait": 120}
        pg.goto(seeded + "/#/overview"); pg.wait_for_timeout(6500)               # appears by itself on the next refresh
        assert pg.locator("#ask-wrap").is_visible() and "Type the CAPTCHA code" in pg.inner_text("#ask-inner")
        assert pg.locator("#ask-inner img").count() == 1                      # you see the picture in the dashboard
        pg.locator("[data-askf='0']").fill("L2N8K"); pg.keyboard.press("Enter"); pg.wait_for_timeout(800)
        assert X.ASKS["ab12cd34"]["answer"] == {"0": "L2N8K"} and not pg.locator("#ask-wrap").is_visible()
        b.close()
    assert not errors, errors
    assert db.rows("SELECT COUNT(*) n FROM applications WHERE status='applied'")[0]["n"] == 2       # "I applied" counted
    assert db.rows("SELECT answer FROM questions")[0]["answer"].startswith("At Eval8")              # draft kept
