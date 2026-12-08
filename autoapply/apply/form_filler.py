"""Generic application-form filler.

Works on Greenhouse, Lever, Ashby and most plain HTML forms:
  1. open the form, upload the resume
  2. read every visible field (label, type, options)
  3. ask the LLM to map fields -> answers using ONLY profile.json + answers.yaml
  4. if a required question can't be answered from your facts -> stop, send to "Needs you"
  5. fill, screenshot, submit, confirm
CAPTCHAs are never solved by the agent: if one appears, it waits for you to solve it, otherwise "Needs you".
"""
import difflib
import json
import re
import time

from ..llm import chat_json
from ..settings import CONFIG, ROOT, SCREENSHOTS, load_answers, load_profile

EXTRACT_JS = r"""
() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  const labelFor = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' ');
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t) { let p = el.parentElement;
      for (let i = 0; i < 4 && p && !t; i++) {
        const l = p.querySelector('label, legend, [class*="label"], [class*="question"]');
        if (l && !l.contains(el)) t = l.innerText; p = p.parentElement; } }
    if (!t) t = el.placeholder || el.name || '';
    return clean(t);
  };
  const fields = [], groups = {}; let idx = 0;
  document.querySelectorAll('input, select, textarea').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'input' ? 'text' : tag)).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) return;
    if (type !== 'file' && type !== 'radio' && type !== 'checkbox' && !vis(el)) return;
    if ((type === 'radio' || type === 'checkbox') && el.name && document.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`).length > 1) {
      const key = type + ':' + el.name; let g = groups[key];
      if (!g) { g = {idx: idx++, kind: type + '_group', name: el.name, label: '', options: [], required: false};
                groups[key] = g; fields.push(g);
                const fs = el.closest('fieldset'); if (fs && fs.querySelector('legend')) g.label = clean(fs.querySelector('legend').innerText); }
      const opt = labelFor(el) || el.value;
      el.setAttribute('data-aa', g.idx + ':' + g.options.length); g.options.push(opt);
      if (!g.label) { let p = el.parentElement;
        for (let i = 0; i < 6 && p; i++) {
          const q = [...p.querySelectorAll('label, legend, [class*="question"], [class*="label"], p, span')]
                    .find(n => !n.contains(el) && !n.querySelector('input') && clean(n.innerText) && clean(n.innerText) !== opt);
          if (q) { g.label = clean(q.innerText); break; } p = p.parentElement; } }
      g.required = g.required || el.required;
      return;
    }
    if ((type === 'radio' || type === 'checkbox') && !vis(el) && !(el.closest('label') && vis(el.closest('label')))) return;
    const role = el.getAttribute('role');
    const kind = type === 'file' ? 'file' : tag === 'select' ? 'select' : role === 'combobox' ? 'combobox'
               : tag === 'textarea' ? 'textarea' : type;
    const f = {idx: idx++, kind, name: el.name || el.id || '', label: labelFor(el),
               required: el.required || el.getAttribute('aria-required') === 'true', options: []};
    if (tag === 'select') f.options = [...el.options].map(o => o.text.trim()).filter(Boolean).slice(0, 80);
    if (type !== 'file' && el.value) f.current = el.value.slice(0, 80);
    if (type === 'file') f.accept = el.accept || '';
    el.setAttribute('data-aa', String(f.idx));
    fields.push(f);
  });
  // A label ending with '*' usually means required
  fields.forEach(f => { if (/\*\s*$/.test(f.label)) f.required = true; });
  return fields;
}
"""

FILL_SYS = """You fill out a job application form for the candidate below.
Use ONLY facts from PROFILE and ANSWERS. Any ANSWERS value starting with "TODO" is UNKNOWN.
Rules:
- text/email/tel/url/number: return a string.
- select, radio_group, combobox: return the option text EXACTLY as listed when options are given.
- checkbox_group: return a list of option texts. single checkbox: true/false (true for privacy/consent/terms
  acknowledgements; false for marketing opt-ins).
- textarea / open questions ("why us", "tell us about a project", cover letter): write a specific, honest answer
  in first person, max 120 words, tailored to the job description, using only real facts from PROFILE.
- Never invent numbers, dates, employers, salaries, visa status or skills.
- If a field cannot be answered from the facts: required -> put it in "unknown"; optional -> skip it.
- Skip fields that already have a correct current value.
Return {"fields": [{"idx": <int>, "value": <string|bool|list>}], "unknown": [{"idx": <int>, "label": "<question>"}]}"""

CONFIRM_RE = re.compile(
    r"thank(s| you)[^.]{0,40}(apply|application|interest)|application (has been |was )?(received|submitted|sent)"
    r"|we('ve| have) received your application|successfully (applied|submitted)", re.I)
ERROR_RE = re.compile(r"(this field is required|is required|please (fill|complete|enter|select)|invalid)", re.I)


class NeedsYou(Exception):
    """Stop and hand this job to the human, with a reason. kind: question / login / captcha / stuck / error."""

    def __init__(self, msg, kind="error"):
        super().__init__(msg)
        self.kind = kind


def _resume_path():
    p = ROOT / CONFIG["apply"]["resume_pdf"]
    if not p.exists():
        raise NeedsYou(f"resume file missing: put your PDF at {CONFIG['apply']['resume_pdf']}")
    return str(p)


def _best_option(value, options):
    if not options:
        return None
    v = str(value).strip().lower()
    for o in options:
        if o.strip().lower() == v:
            return o
    for o in options:
        if v and (v in o.lower() or o.lower() in v):
            return o
    m = difflib.get_close_matches(str(value), options, n=1, cutoff=0.4)
    return m[0] if m else None


def _open_form(page, url: str, ats: str):
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    # Company site embedding a Greenhouse form in an iframe -> open the iframe directly
    for fr in page.frames:
        if "greenhouse.io/embed/job_app" in (fr.url or ""):
            page.goto(fr.url, wait_until="domcontentloaded"); page.wait_for_timeout(2000); break
    if not page.locator("input[type=file], input[type=email], form input[type=text]").count():
        for text in ("Apply for this job", "Apply now", "Apply", "I'm interested"):
            btn = page.get_by_role("link", name=re.compile(rf"^\s*{re.escape(text)}\s*$", re.I)).or_(
                page.get_by_role("button", name=re.compile(rf"^\s*{re.escape(text)}\s*$", re.I)))
            if btn.count():
                btn.first.click(); page.wait_for_timeout(3000); break
    if re.search(r"/login|/signin|sign-in|accounts\.google", page.url, re.I):
        raise NeedsYou("site asks you to log in first")


def _visible_challenge(page) -> bool:
    sel = ('iframe[src*="recaptcha/api2/bframe"], iframe[src*="recaptcha/enterprise/bframe"], '
           'iframe[src*="hcaptcha.com"][src*="challenge"], iframe[src*="challenges.cloudflare.com"], '
           'iframe[title*="hCaptcha challenge" i], iframe[title*="recaptcha challenge" i], iframe[title*="Main content of the hCaptcha" i], '
           'iframe[src*="arkoselabs"], iframe[src*="funcaptcha"], iframe[title*="verification" i]')
    for fr in page.locator(sel).all():
        try:
            box = fr.bounding_box()
            if box and box["height"] > 80:
                return True
        except Exception:
            pass
    anchor = page.locator('iframe[src*="recaptcha"][src*="anchor"]:not([src*="size=invisible"]), iframe[src*="hcaptcha.com"][src*="checkbox"]')
    return any((a.bounding_box() or {}).get("height", 0) > 40 for a in anchor.all())


def _upload_files(page, fields):
    resume, uploaded = _resume_path(), False
    files = [f for f in fields if f["kind"] == "file"]
    for f in files:
        lab = f"{f['label']} {f['name']}".lower()
        is_resume = bool(re.search(r"resume|cv\b|curriculum", lab)) or (len(files) == 1 and "cover" not in lab)
        if is_resume and not uploaded:
            page.locator(f'[data-aa="{f["idx"]}"]').set_input_files(resume)
            uploaded = True
        elif f["required"]:
            raise NeedsYou(f"form needs an extra file: {f['label'] or f['name']}")
    if files and not uploaded:
        raise NeedsYou("couldn't find where to upload the resume")
    if uploaded:
        page.wait_for_timeout(3500)  # Lever/Ashby parse the resume and pre-fill fields


def _fill(page, f, value):
    kind, base = f["kind"], f'[data-aa="{f["idx"]}"]'
    if kind == "radio_group":
        opt = _best_option(value, f["options"])
        if opt is not None:
            page.locator(f'[data-aa="{f["idx"]}:{f["options"].index(opt)}"]').check(force=True)
    elif kind == "checkbox_group":
        for v in (value if isinstance(value, list) else [value]):
            opt = _best_option(v, f["options"])
            if opt is not None:
                page.locator(f'[data-aa="{f["idx"]}:{f["options"].index(opt)}"]').check(force=True)
    elif kind == "checkbox":
        if value in (True, "true", "True", "yes", "Yes"):
            page.locator(base).check(force=True)
    elif kind == "select":
        opt = _best_option(value, f["options"])
        if opt is not None:
            page.locator(base).select_option(label=opt)
    elif kind == "combobox":
        loc = page.locator(base)
        loc.click(); loc.fill(str(value)); page.wait_for_timeout(900)
        page.keyboard.press("Enter"); page.wait_for_timeout(300)
    else:
        page.locator(base).fill(str(value))


def _submit_button(page):
    cands = page.locator('button[type=submit], input[type=submit], button:has-text("Submit"), button:has-text("Apply")')
    best = None
    for b in cands.all():
        try:
            if not b.is_visible():
                continue
            txt = (b.inner_text() if b.evaluate("e => e.tagName") != "INPUT" else b.get_attribute("value")) or ""
            if re.search(r"submit", txt, re.I):
                return b
            best = best or b
        except Exception:
            continue
    return best


def _confirmed(page) -> bool:
    if re.search(r"confirm|thank|success|submitted|applied", page.url, re.I):
        return True
    try:
        return bool(CONFIRM_RE.search(page.inner_text("body")[:20000]))
    except Exception:
        return False


def apply_to(page, job: dict, app_id: int, dry_run: bool = False, on_captcha=None) -> dict:
    """Returns {'status': 'applied'|'dry_run', 'answers': ..., 'screenshot': path}. Raises NeedsYou."""
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    shot = str(SCREENSHOTS / f"app_{app_id}.png")

    _open_form(page, job["apply_url"] or job["url"], job["ats"])
    if _visible_challenge(page):
        raise NeedsYou("CAPTCHA on the form page")
    fields = page.evaluate(EXTRACT_JS)
    if not any(f["kind"] != "file" for f in fields):
        raise NeedsYou("couldn't find an application form on the page")
    _upload_files(page, fields)
    fields = [f for f in page.evaluate(EXTRACT_JS) if f["kind"] != "file"]

    facts = {"PROFILE": load_profile(), "ANSWERS": load_answers()}
    jd = (job.get("description") or "")[:4000]
    user = (f"{json.dumps(facts)}\n\nJOB: {job['title']} at {job['company']} ({job.get('location')})\n{jd}\n\n"
            f"FORM FIELDS:\n{json.dumps(fields)}")
    plan = chat_json(FILL_SYS, user, smart=True)

    by_idx = {f["idx"]: f for f in fields}
    unknown_required = [u.get("label") or by_idx.get(u.get("idx"), {}).get("label")
                        for u in plan.get("unknown", []) if by_idx.get(u.get("idx"), {}).get("required")]
    if unknown_required:
        raise NeedsYou("add these to answers.yaml: " + " | ".join(filter(None, unknown_required))[:900])

    answers = []
    for item in plan.get("fields", []):
        f = by_idx.get(item.get("idx"))
        if not f or item.get("value") in (None, ""):
            continue
        try:
            _fill(page, f, item["value"])
            answers.append({"q": f["label"], "a": item["value"]})
        except Exception as e:
            if f["required"]:
                raise NeedsYou(f"couldn't fill '{f['label']}': {str(e)[:120]}")
        time.sleep(0.2)

    page.screenshot(path=shot, full_page=True)
    if dry_run:
        return {"status": "dry_run", "answers": answers, "screenshot": shot}

    btn = _submit_button(page)
    if not btn:
        raise NeedsYou("no submit button found")
    btn.click()

    wait_captcha = CONFIG["apply"].get("captcha_wait_seconds", 120)
    deadline, warned = time.time() + 25, False
    while time.time() < deadline:
        page.wait_for_timeout(1500)
        if _confirmed(page):
            page.screenshot(path=shot, full_page=True)
            return {"status": "applied", "answers": answers, "screenshot": shot}
        if _visible_challenge(page) and not warned:
            warned = True
            if on_captcha:
                on_captcha(job)
            deadline = time.time() + wait_captcha   # give the human time to solve it
    page.screenshot(path=shot, full_page=True)
    body = ""
    try:
        body = page.inner_text("body")[:5000]
    except Exception:
        pass
    if warned:
        raise NeedsYou("CAPTCHA after submit was not solved in time")
    m = ERROR_RE.search(body)
    raise NeedsYou(f"form didn't confirm{': ' + body[max(0, m.start()-60): m.end()+40] if m else ''}")
