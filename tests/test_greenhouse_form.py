"""The forms from the 9 Dec screenshots, rebuilt: Greenhouse's react-select boxes that hide their options until opened
("What is your current state of residence?" with "Not in United States" at the end of 51 states), Yes/No boxes, and
LinkedIn's numbers-only salary box that shows "Invalid input" under it."""
from pathlib import Path

import pytest

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
STATES = ["Alabama", "Alaska", "Arizona", "California", "Colorado", "Florida", "Georgia", "Illinois", "New York", "Texas",
          "Washington"] + [f"State {i:02d}" for i in range(40)] + ["Not in United States"]

PAGE = """<html><body style="font-family:sans-serif"><form id="f">
<div class="field"><label id="l1" for="s1">What is your current state of residence?<span>*</span></label>
  <div class="select__container"><div class="select__control" id="c1" style="border:1px solid #999;width:400px;min-height:30px">
    <div class="select__value-container"><div class="select__placeholder" id="p1">Select...</div>
    <input id="s1" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-required="true" aria-labelledby="l1"
           class="select__input" style="width:2px;border:0"></div></div></div></div>
<div class="field"><label id="l2" for="s2">Are you legally authorized to work in the United States?<span>*</span></label>
  <div class="select__container"><div class="select__control" id="c2" style="border:1px solid #999;width:400px;min-height:30px">
    <div class="select__value-container"><div class="select__placeholder" id="p2">Select...</div>
    <input id="s2" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-required="true" aria-labelledby="l2"
           class="select__input" style="width:2px;border:0"></div></div></div></div>
<div class="field"><label for="single-line-text-form-component-ctc-numeric">What is your Current Fixed component?*</label>
  <div><input id="single-line-text-form-component-ctc-numeric" maxlength="20" aria-describedby="err1" style="width:300px">
  <div id="err1" class="artdeco-inline-feedback--error"></div></div></div>
</form>
<script>
function reactSelect(n, items) {
  const control = document.getElementById('c' + n), input = document.getElementById('s' + n), ph = document.getElementById('p' + n);
  let menu = null;
  function close() { if (menu) { menu.remove(); menu = null; input.setAttribute('aria-expanded', 'false'); } }
  function open() {
    if (menu) return; menu = document.createElement('div'); menu.className = 'select__menu'; menu.setAttribute('role', 'listbox');
    menu.style.cssText = 'border:1px solid #999;width:400px;max-height:200px;overflow-y:auto';
    control.parentElement.appendChild(menu); input.setAttribute('aria-expanded', 'true'); draw();
  }
  function draw() {
    const q = input.value.toLowerCase(); menu.innerHTML = '';
    items.filter(t => t.toLowerCase().includes(q)).forEach(t => { const o = document.createElement('div');
      o.className = 'select__option'; o.setAttribute('role', 'option'); o.textContent = t; o.style.padding = '4px';
      o.addEventListener('mousedown', e => e.preventDefault());
      o.addEventListener('click', () => { ph.textContent = t; ph.className = 'select__single-value'; input.value = ''; close(); });
      menu.appendChild(o); });
  }
  control.addEventListener('mousedown', e => { if (e.target !== input) e.preventDefault(); open(); input.focus(); });
  input.addEventListener('input', () => { open(); draw(); });
  input.addEventListener('keydown', e => { if (e.key === 'ArrowDown') open(); if (e.key === 'Escape') close(); });
}
reactSelect(1, __STATES__);
reactSelect(2, ["Yes", "No"]);
const ctc = document.getElementById('single-line-text-form-component-ctc-numeric'), err = document.getElementById('err1');
ctc.addEventListener('input', () => { const bad = ctc.value && !/^\\d+(\\.\\d+)?$/.test(ctc.value);
  err.textContent = bad ? 'Invalid input' : ''; ctc.setAttribute('aria-invalid', bad ? 'true' : 'false'); });
</script></body></html>"""


@pytest.fixture
def page(tmp_path):
    sp = pytest.importorskip("playwright.sync_api")
    f = tmp_path / "gh.html"
    import json
    f.write_text(PAGE.replace("__STATES__", json.dumps(STATES)))
    with sp.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            pytest.skip(f"no browser: {e}")
        pg = b.new_page()
        pg.goto(f.as_uri()); pg.add_script_tag(content=SHIM); pg.add_script_tag(content=CONTENT_JS)
        yield pg
        b.close()


def _obs(page):
    return page.evaluate("__aaSend({cmd: 'observe'})")["obs"]


def _act(page, actions):
    return page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})", [actions])["results"]


def _id(obs, start):
    return next(e["id"] for e in obs["elements"] if (e.get("label") or "").startswith(start))


def test_state_of_residence_picks_not_in_united_states_for_someone_in_india(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "What is your current state"), "value": "India"}])
    assert r[0]["ok"], r
    assert page.inner_text("#p1") == "Not in United States"


def test_yes_no_box_is_chosen_not_typed(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Are you legally authorized"), "value": "No"}])
    assert r[0]["ok"], r
    assert page.inner_text("#p2") == "No"


def test_numbers_only_box_is_seen_as_numeric_and_its_error_is_read(page):
    obs = _obs(page)
    e = next(x for x in obs["elements"] if x.get("label", "").startswith("What is your Current Fixed"))
    assert e.get("numeric") and e.get("maxlength") == 20
    _act(page, [{"type": "fill", "id": e["id"], "value": "INR 4.6 LPA"}])
    e2 = next(x for x in _obs(page)["elements"] if x.get("label", "").startswith("What is your Current Fixed"))
    assert e2.get("error") == "Invalid input"
    from autoapply.apply.quickfill import fit_value
    fixed = fit_value(e2, e2["value"])
    assert fixed == "460000"
    _act(page, [{"type": "fill", "id": e2["id"], "value": fixed}])
    e3 = next(x for x in _obs(page)["elements"] if x.get("label", "").startswith("What is your Current Fixed"))
    assert not e3.get("error") and e3.get("value") == "460000"
