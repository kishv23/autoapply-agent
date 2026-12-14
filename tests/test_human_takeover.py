"""You can type into the agent's page: it keeps your answers, waits while you type, and carries on (never drops off)."""
import time
from pathlib import Path

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
PAGE = """<html><body><form>
<label for="em">Email *</label><input id="em"><label for="ph">Phone *</label><input id="ph">
<label for="why">Why this role? *</label><textarea id="why"></textarea>
<button type="button" onclick="document.body.innerHTML='<h1>Thank you for applying</h1>'">Submit</button></form></body></html>"""


def test_agent_keeps_your_answers_and_carries_on(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "h.html"; f.write_text(PAGE)
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        page.goto(f.as_uri()); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
        page.click("#why"); page.keyboard.type("I build GTM agents.")          # you type (real keystrokes)
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        why = next(e for e in obs["elements"] if e["label"].startswith("Why"))
        assert obs["human_active"] and why.get("by_you") and obs["human_fields"] == 1
        ids = {e["label"].rstrip(" *"): e["id"] for e in obs["elements"]}
        acts = [{"type": "fill", "id": ids["Email"], "value": "you@example.com"},
                {"type": "fill", "id": ids["Phone"], "value": "9876543210"},
                {"type": "fill", "id": ids["Why this role?"], "value": "agent's own text"}]
        out = page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})", [acts])
        assert all(r.get("kept") == "paused: you took over" for r in out["results"])     # you're in control: it stops
        assert page.input_value("#em") == ""
        page.mouse.move(0, 0); page.evaluate("document.documentElement.dispatchEvent(new MouseEvent('mouseleave'))")
        time.sleep(3.7)                                                    # you left the page and stopped typing
        out = page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})", [acts])
        assert page.input_value("#em") == "you@example.com" and page.input_value("#ph") == "9876543210"
        assert page.input_value("#why") == "I build GTM agents."            # your answer kept
        assert any(r.get("kept") for r in out["results"])
        obs2 = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        assert not obs2["human_active"]                                    # you paused: the agent is back on it
        page.mouse.move(10, 10); page.mouse.move(200, 120)                 # you move the mouse on the page: you are in control
        assert page.evaluate("__aaSend({cmd: 'observe'})")["obs"]["human_active"]
        b.close()


