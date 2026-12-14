"""Every common kind of dropdown on job sites, rebuilt with the behaviour that trips agents up:
 A Indeed-style: a "Select an option" button opens a pop-up with its own search box; the long country list only
   draws ~12 rows at a time (virtualised); "British Indian Ocean Territory" comes before "India".
 B MUI-style: div role=button, opens on mousedown only, list in a portal at the end of the page; answer "Immediate"
   must pick "Immediate Joiner"; a salary list "0 Lakhs".."20 Lakhs" must take 3.6 -> "3 Lakhs".
 C Radix-style: button role=combobox, opens on pointerdown, picks on pointerup.
 D City suggestions (Google Places style): suggestions appear late, picked on mousedown.
 E Nothing matches: the agent must say so, never pick something random."""
from pathlib import Path

import pytest

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
COUNTRIES = ["Afghanistan", "Åland Islands", "Albania", "Algeria", "American Samoa"] + [f"Country {i:03d}" for i in range(90)] + \
            ["British Indian Ocean Territory", "India", "Indonesia"] + [f"Land {i:03d}" for i in range(140)]

PAGE = """<html><body style="font-family:sans-serif"><form>
<!-- A: Indeed-style -->
<div class="q"><label id="cl">Country *</label>
  <button type="button" id="ctry" class="trigger">Select an option</button>
  <input type="hidden" name="country" id="ctry_val"></div>
<!-- B: MUI-style -->
<div class="q"><label id="npl">Notice Period *</label>
  <div role="button" aria-haspopup="listbox" aria-expanded="false" aria-labelledby="npl np" id="np" tabindex="0" style="border:1px solid #888;min-height:20px;width:200px"></div>
  <input type="hidden" id="np_val"></div>
<div class="q"><label id="sl">Current Salary *</label>
  <div role="button" aria-haspopup="listbox" aria-expanded="false" aria-labelledby="sl sal" id="sal" tabindex="0" style="border:1px solid #888;min-height:20px;width:200px">Select Current Salary</div></div>
<!-- C: Radix-style -->
<div class="q"><label for="rx">Work authorization *</label>
  <button type="button" role="combobox" aria-expanded="false" id="rx" aria-controls="rx-list">Choose</button></div>
<!-- D: city suggestions -->
<div class="q"><label for="city">Location (City) *</label><input id="city" aria-autocomplete="list" autocomplete="off"></div>
<!-- E: nothing matches -->
<div class="q"><label id="tl">Team *</label>
  <div role="button" aria-haspopup="listbox" aria-expanded="false" aria-labelledby="tl tm" id="tm" tabindex="0" style="border:1px solid #888;min-height:20px;width:200px"></div></div>
</form>
<script>
const C = __COUNTRIES__;
// ---- A: pop-up with search box + virtualised list (draws 12 rows at a time)
const btn = document.getElementById('ctry'); let pop = null;
btn.addEventListener('click', () => {
  if (pop) return; pop = document.createElement('div'); pop.className = 'popover'; pop.style.cssText = 'position:absolute;background:#fff;border:1px solid #999;width:300px';
  pop.innerHTML = '<input placeholder="Search to select an option" style="width:280px"><div class="scroll" style="height:300px;overflow-y:auto"><div class="spacer" style="position:relative"><ul role="listbox" style="position:absolute;top:0;margin:0;padding:0;width:100%"></ul></div></div>';
  document.body.appendChild(pop);
  const inp = pop.querySelector('input'), sc = pop.querySelector('.scroll'), sp = pop.querySelector('.spacer'), ul = pop.querySelector('ul');
  const ROW = 25;
  function draw() { const q = inp.value.toLowerCase(); const list = C.filter(c => c.toLowerCase().includes(q));
    sp.style.height = (list.length * ROW) + 'px'; const first = Math.floor(sc.scrollTop / ROW);
    ul.style.top = (first * ROW) + 'px'; ul.innerHTML = '';
    list.slice(first, first + 12).forEach(c => { const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = c;
      li.style.cssText = 'height:' + ROW + 'px;list-style:none;cursor:pointer';
      li.addEventListener('click', () => { btn.textContent = c; document.getElementById('ctry_val').value = c; pop.remove(); pop = null; });
      ul.appendChild(li); }); }
  inp.addEventListener('input', () => { sc.scrollTop = 0; draw(); }); sc.addEventListener('scroll', draw); draw(); inp.focus();
});
// ---- B: MUI-style, opens on mousedown, portal menu, select on click
function mui(id, items, hidden) {
  const el = document.getElementById(id);
  el.addEventListener('mousedown', e => { if (e.button !== 0 || document.getElementById(id + '-menu')) return;
    el.setAttribute('aria-expanded', 'true');
    const m = document.createElement('ul'); m.id = id + '-menu'; m.setAttribute('role', 'listbox'); m.style.cssText = 'position:fixed;top:10px;left:400px;background:#fff;max-height:200px;overflow:auto';
    items.forEach(t => { const li = document.createElement('li'); li.setAttribute('role', 'option'); li.textContent = t;
      li.addEventListener('click', () => { el.textContent = t; if (hidden) document.getElementById(hidden).value = t; m.remove(); el.setAttribute('aria-expanded', 'false'); });
      m.appendChild(li); });
    document.body.appendChild(m); });
}
mui('np', ['Immediate Joiner', '15 Days', '1 Month', '2 Months', '3 Months'], 'np_val');
mui('sal', Array.from({length: 21}, (_, i) => i + ' Lakhs'));
mui('tm', ['Sales', 'Marketing', 'Finance']);
// ---- C: Radix-style, opens on pointerdown, picks on pointerup
const rx = document.getElementById('rx');
rx.addEventListener('pointerdown', () => { if (document.getElementById('rx-list')) return; rx.setAttribute('aria-expanded', 'true');
  const d = document.createElement('div'); d.id = 'rx-list'; d.setAttribute('role', 'listbox');
  ['Yes, I am authorised to work in India', 'No, I need sponsorship'].forEach(t => { const o = document.createElement('div'); o.setAttribute('role', 'option'); o.textContent = t;
    o.addEventListener('pointerup', () => { rx.textContent = t; d.remove(); rx.setAttribute('aria-expanded', 'false'); }); d.appendChild(o); });
  document.body.appendChild(d); });
// ---- D: city suggestions arrive late, picked on mousedown
const city = document.getElementById('city');
city.addEventListener('keyup', () => { setTimeout(() => { document.querySelectorAll('.pac-container').forEach(x => x.remove());
  const box = document.createElement('div'); box.className = 'pac-container';
  ['Pune, Maharashtra, India', 'Punei, Hawaii, USA'].forEach(t => { const it = document.createElement('div'); it.className = 'pac-item'; it.textContent = t;
    it.addEventListener('mousedown', () => { city.value = t; box.remove(); }); box.appendChild(it); });
  document.body.appendChild(box); }, 400); });
</script></body></html>""".replace("__COUNTRIES__", repr(COUNTRIES))


@pytest.fixture()
def page(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "d.html"; f.write_text(PAGE)
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1200, "height": 900})
        pg.goto(f.as_uri()); pg.add_script_tag(content=SHIM); pg.add_script_tag(content=CONTENT_JS)
        yield pg
        b.close()


def _obs(page):
    return page.evaluate("__aaSend({cmd: 'observe'})")["obs"]


def _act(page, actions):
    return page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})", [actions])["results"]


def _id(obs, label_start):
    return next(e["id"] for e in obs["elements"] if (e.get("label") or "").startswith(label_start))


def test_agent_sees_every_dropdown_with_its_question(page):
    obs = _obs(page)
    kinds = {e["label"].split(" *")[0]: e["kind"] for e in obs["elements"] if e.get("label")}
    for q in ("Country", "Notice Period", "Current Salary", "Work authorization", "Team"):
        assert kinds.get(q) == "select", (q, kinds)
    assert not [e for e in obs["elements"] if e["kind"] == "button" and e["label"] in ("Select an option", "Choose")]


def test_indeed_search_box_virtualised_list_picks_india(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Country"), "value": "India"}])
    assert r[0]["ok"], r
    assert page.inner_text("#ctry") == "India" and page.input_value("#ctry_val") == "India"


def test_mui_portal_menu_closest_option_and_salary_number(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Notice Period"), "value": "Immediate"},
                    {"type": "select", "id": _id(obs, "Current Salary"), "value": "3.6"}])
    assert all(x["ok"] for x in r), r
    assert page.inner_text("#np") == "Immediate Joiner" and page.inner_text("#sal") == "3 Lakhs"


def test_radix_pointer_events(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Work authorization"), "value": "Yes"}])
    assert r[0]["ok"], r
    assert page.inner_text("#rx").startswith("Yes, I am authorised")


def test_city_suggestions_that_arrive_late(page):
    obs = _obs(page)
    r = _act(page, [{"type": "fill", "id": _id(obs, "Location (City)"), "value": "Pune"}])
    assert r[0]["ok"], r
    assert page.input_value("#city") == "Pune, Maharashtra, India"


def test_no_match_is_reported_never_a_random_pick(page):
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Team"), "value": "Product Operations"}])
    assert not r[0]["ok"] and "no option like" in r[0]["error"] and "Sales" in r[0]["error"]
    assert page.inner_text("#tm") == ""


def test_popup_already_open_when_the_agent_arrives(page):
    page.click("#ctry")                                     # like the screenshot: the list is open, search box empty
    page.wait_for_selector(".popover li")
    page.evaluate("document.documentElement.dispatchEvent(new MouseEvent('mouseleave'))")   # ...and you left the page
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Country"), "value": "India"}])
    assert r[0]["ok"], r
    assert page.inner_text("#ctry") == "India"


def test_aria_trigger_with_dialog_popup(page):
    page.evaluate("""() => { const b = document.getElementById('ctry'); b.setAttribute('aria-haspopup', 'listbox');
                     b.setAttribute('aria-expanded', 'false'); }""")
    obs = _obs(page)
    r = _act(page, [{"type": "select", "id": _id(obs, "Country"), "value": "Albania"}])
    assert r[0]["ok"] and page.inner_text("#ctry") == "Albania", r
