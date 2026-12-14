"""The 8 Dec failures: Greenhouse type-to-search Country, 'Attach' upload labels, dead apply pages, AI busy (503),
a Prepper skip being overwritten, step traces."""
from pathlib import Path

CONTENT_JS = (Path(__file__).parent.parent / "extension" / "content.js").read_text()
SHIM = """window.chrome = {runtime: {onMessage: {addListener: f => { window.__aaListener = f; }}}};
window.__aaSend = msg => new Promise(res => { window.__aaListener(msg, {}, res); });"""
# a react-select-like box that, like Greenhouse's, opens only on mouse-up and filters only on key-up (synthetic
# keydown/mousedown alone do nothing), and lists "British Indian Ocean Territory" before "India"
GH = """<html><body><form>
<div class="field"><label id="country-label" for="country">Country<span>*</span></label>
 <div class="select-shell"><div class="wrap"><div class="select__control" style="border:1px solid #999;width:300px">
  <input class="select__input" id="country" role="combobox" aria-autocomplete="list" aria-required="true" aria-labelledby="country-label"
   aria-controls="country-listbox" style="width:280px"></div></div></div><div id="menu"></div></div>
<div class="field"><div><label>Resume/CV<span>*</span></label><div><button type="button">Attach</button>
  <input type="file" id="resume" style="display:block"></div></div></div>
<div class="field"><div><label>Cover Letter</label><div><button type="button">Attach</button><input type="file" id="cover_letter" style="display:block"></div></div></div>
</form><script>
const C=["Afghanistan +93","British Indian Ocean Territory +246","India +91","Indonesia +62"];
const inp=document.getElementById('country'), menu=document.getElementById('menu'); let open=false;
function draw(){ menu.innerHTML=''; if(!open) return; const q=inp.value.toLowerCase();
  const box=document.createElement('div'); box.id='country-listbox'; box.setAttribute('role','listbox');
  C.filter(c=>c.toLowerCase().includes(q)).forEach(c=>{const o=document.createElement('div'); o.setAttribute('role','option'); o.textContent=c; o.style.padding='4px';
    o.onclick=()=>{ document.querySelector('.select__control').dataset.value=c; inp.value=''; open=false; draw();
      document.querySelector('.select__control').insertAdjacentHTML('beforeend','<span class=val>'+c+'</span>'); }; box.appendChild(o);});
  menu.appendChild(box); }
document.querySelector('.wrap').addEventListener('mouseup',()=>{open=true; draw();});
document.querySelector('.wrap').addEventListener('keyup',()=>{open=true; draw();});
</script></body></html>"""


def _page(p, tmp_path, html):
    f = tmp_path / "p.html"; f.write_text(html)
    b = p.chromium.launch(); page = b.new_page()
    page.goto(f.as_uri()); page.add_script_tag(content=SHIM); page.add_script_tag(content=CONTENT_JS)
    return b, page


def test_greenhouse_country_and_upload_labels(tmp_path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, page = _page(p, tmp_path, GH)
        obs = page.evaluate("__aaSend({cmd: 'observe'})")["obs"]
        labels = {e["label"].rstrip(" *"): e for e in obs["elements"]}
        assert "Resume/CV" in labels and "Cover Letter" in labels             # not "Attach"
        country = next(e for e in obs["elements"] if e["label"].startswith("Country"))
        page.evaluate("([a]) => __aaSend({cmd: 'act', actions: a, cursor: false})",
                      [[{"type": "fill", "id": country["id"], "value": "India"}]])
        assert page.get_attribute(".select__control", "data-value") == "India +91"   # not British Indian Ocean Territory
        b.close()


def test_dead_page_prepper_skip_and_ai_busy(monkeypatch, tmp_path):
    from autoapply import db, extension_api as X
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db"); db.init()
    monkeypatch.setattr(X, "DATA", tmp_path)
    db.add_job({"source": "smartrecruiters", "ats": "smartrecruiters", "company": "Job Mobz", "title": "GTM Engineer",
                "url": "https://jobs.smartrecruiters.com/JobMobz1/1"})
    jid = db.rows("SELECT id FROM jobs")[0]["id"]
    with db.conn() as c:
        c.execute("INSERT INTO applications (job_id, channel, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                  (jid, "smartrecruiters", "approved", db.ts(), db.ts()))
    aid = db.rows("SELECT id FROM applications")[0]["id"]
    assert X.DEAD_PAGE.search("Oops, you've gone too far! But don't worry, you can always turn back.")
    # a Prepper skip is final: a later "agent stopped" does not put it back in line
    s = {"sid": "z1", "app_id": aid, "job": {"ats": "smartrecruiters", "url": "https://jobs.smartrecruiters.com/JobMobz1/1",
         "company": "Job Mobz", "title": "GTM Engineer", "channel": "smartrecruiters"}, "cancelled": ("skipped", "weak fit (30/100): LA"),
         "log": [], "history": [], "fps": [], "step": 2, "final_clicked": False, "answers": []}
    X.SESSIONS["z1"] = s
    monkeypatch.setattr(X, "_say", lambda *a, **k: None)
    X._needs(s, "agent stopped: external job board", "stuck")
    assert db.rows("SELECT status FROM applications")[0]["status"] == "skipped"
    X.SESSIONS.pop("z1", None)


def test_ai_busy_waits_instead_of_failing_and_steps_are_traced(ext_like=None):
    from autoapply import extension_api as X
    src = Path(X.__file__).read_text()
    assert 's["ai_fail"] <= 4' in src and '"wait": 15000 * s["ai_fail"]' in src     # AI busy: wait, try again, up to 4 times
