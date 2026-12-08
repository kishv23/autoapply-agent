"""Keka-style form: country code is a real <select> hidden behind a select2 box; the phone box takes the number only."""
from pathlib import Path

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
opts = "".join(f'<option title="{c}" value="{v}">{v}</option>' for c, v in
               [("Afghanistan", "+93")] + [(f"Country {i}", f"+{100 + i}") for i in range(120)] + [("India", "+91")])
PAGE = f"""<html><body><form>
<div class="form-group"><label for="phone">Mobile Phone <span>*</span></label>
 <div class="row"><div class="col-3">
   <select class="countryCode select2-hidden-accessible" name="mobilePhone.countryCode" id="mobilePhone.countryCode"
     style="position:absolute;width:1px;height:1px;clip:rect(0 0 0 0)" aria-hidden="true" tabindex="-1"><option></option>{opts}</select>
   <span class="select2 select2-container" style="display:inline-block;width:90px"><span class="select2-selection" role="combobox">
     <span class="select2-selection__rendered">Select</span></span></span></div>
  <input type="text" maxlength="13" class="mobilePhone" id="mobilePhone.number" name="mobilePhone.number" required placeholder="Mobile Phone"></div></div>
<label for="dob">Date of Birth</label><input id="dob" type="text">
<button type="submit">Submit</button></form>
<script>const s = document.getElementById('mobilePhone.countryCode');
s.addEventListener('change', () => document.querySelector('.select2-selection__rendered').textContent = s.selectedOptions[0].text);</script>
</body></html>"""


def test_hidden_select2_country_code_and_number_only(tmp_path):
    from playwright.sync_api import sync_playwright
    f = tmp_path / "k.html"; f.write_text(PAGE)
    with sync_playwright() as p:
        b = p.chromium.launch(); page = b.new_page()
        page.goto(f.as_uri()); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        code = next(e for e in obs["elements"] if e["kind"] == "select")
        phone = next(e for e in obs["elements"] if e.get("placeholder") == "Mobile Phone")
        assert code["label"].startswith("Phone country code") and "+91 (India)" in code["options"]
        assert "number only" in phone["label"] and phone["maxlength"] == 13
        assert not [e for e in obs["elements"] if e.get("label", "").startswith("Select")]     # no duplicate select2 box
        page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a})",
                      [[{"type": "select", "id": code["id"], "value": "+91"}, {"type": "fill", "id": phone["id"], "value": "9876543210"}]])
        assert page.input_value("#mobilePhone\\.countryCode") == "+91"
        assert page.inner_text(".select2-selection__rendered") == "+91"
        assert page.input_value("#mobilePhone\\.number") == "9876543210"
        b.close()


def test_phone_facts():
    from autoapply.extension_api import phone_facts
    assert phone_facts({"phone": "+91 9876543210", "phone_country_code": "+91"}, {}) == \
        {"country_code": "+91", "country": "India", "national_number": "9876543210", "full": "+91 9876543210"}
    assert phone_facts({"phone": "09876543210"}, {})["national_number"] == "9876543210"
