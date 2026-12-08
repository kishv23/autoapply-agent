"""The agent's visible pointer: moves to each field, says what it's doing, never becomes part of the form."""
from pathlib import Path

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
PAGE = """<html><body style="font-family:sans-serif;padding:40px"><h2>Apply: Product Intern</h2><form>
<label for="em">Email *</label><br><input id="em" style="width:320px;padding:8px"><br><br>
<label for="ph">Mobile phone *</label><br><input id="ph" style="width:320px;padding:8px"><br><br>
<button type="button" id="go" onclick="window.sent=1">Submit application</button></form></body></html>"""


def _page(p, tmp_path):
    f = tmp_path / "c.html"; f.write_text(PAGE)
    b = p.chromium.launch(); page = b.new_page(viewport={"width": 900, "height": 600})
    page.goto(f.as_uri()); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
    return b, page


def test_pointer_moves_says_what_it_does_and_stays_out_of_the_form(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, page = _page(p, tmp_path)
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        ids = {e["label"].rstrip(" *"): e["id"] for e in obs["elements"]}
        n_before = len(obs["elements"])
        page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: true})",
                      [[{"type": "fill", "id": ids["Email"], "value": "you@example.com"},
                        {"type": "fill", "id": ids["Mobile phone"], "value": "9876543210"}]])
        assert page.input_value("#em") == "you@example.com" and page.input_value("#ph") == "9876543210"
        assert page.locator("#__autoapply_cursor").count() == 1
        page.screenshot(path=str(tmp_path / "cursor.png"))
        obs2 = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        assert len(obs2["elements"]) == n_before and "AutoApply agent" not in obs2["body_text"]
        # the pointer never blocks a click on the page
        box = page.locator("#go").bounding_box()
        assert page.evaluate(f"document.elementFromPoint({box['x'] + 5}, {box['y'] + 5}).id") == "go"
        b.close()


def test_pointer_can_be_switched_off(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, page = _page(p, tmp_path)
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})",
                      [[{"type": "fill", "id": obs["elements"][0]["id"], "value": "x@y.com"}]])
        assert page.locator("#__autoapply_cursor").count() == 0 and page.input_value("#em") == "x@y.com"
        b.close()


def test_watch_brings_the_tab_forward():
    from autoapply import extension_api as X
    X.SESSIONS["w1"] = {"sid": "w1", "app_id": 7}
    X.watch(7)
    orig = X._step
    X._step = lambda body: {"actions": []}
    try:
        assert X.step({"sid": "w1"}).get("focus") is True and not X.step({"sid": "w1"}).get("focus")
    finally:
        X._step = orig; X.SESSIONS.pop("w1", None)


def test_watch_route_reaches_the_agent():
    """Through the dashboard's real route (the earlier bug: /api/ext/* swallowed it)."""
    from autoapply import web, extension_api as X
    assert web.post("/api/ext/watch/166", {}) == {"ok": True} and X.STATE.get("watch") == 166
    X.STATE.pop("watch", None); X.STATE.pop("focus_app", None)
