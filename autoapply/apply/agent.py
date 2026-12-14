"""Multi-step application agent: observe -> decide -> act, until submitted or handed to you.

Works on single-page ATS forms (Greenhouse/Lever/Ashby) and multi-step flows (LinkedIn Easy Apply dialog,
Naukri chat questions, Internshala, Wellfound, Unstop, Cutshort, employer career sites).

Each turn:
  observe  -> visible text, interactive elements (with ids), errors, screenshot
  decide   -> OpenAI returns a BATCH of actions for the whole screen (fill everything, then one click)
  act      -> human-paced typing and clicks
  guard    -> stuck detector, login/CAPTCHA/closed/already-applied stops, pre-submit review
"""
import base64
import hashlib
import json
import random
import re
import time
from urllib.parse import urlparse

from .. import db
from ..llm import chat_json
from ..settings import CONFIG, SCREENSHOTS, load_answers, load_profile
from .form_filler import CONFIRM_RE, NeedsYou, _best_option, _resume_path, _visible_challenge
from .playbooks import for_site

A = CONFIG["apply"]
MAX_STEPS = A.get("max_steps", 30)

OBSERVE_JS = r"""
() => {
  const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const dialogs = [...document.querySelectorAll('[role="dialog"], [aria-modal="true"], dialog[open]')]
                  .filter(d => vis(d) && d.querySelector('input, textarea, select, button'));
  const scope = dialogs.length ? dialogs[dialogs.length - 1] : document.body;
  const labelFor = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t) { let p = el.parentElement;
      for (let i = 0; i < 4 && p && !t; i++) {
        const l = p.querySelector('label, legend, [class*="label"], [class*="question"]');
        if (l && !l.contains(el)) t = l.innerText; p = p.parentElement; } }
    if (!t) t = el.placeholder || el.name || '';
    return clean(t).slice(0, 250);
  };
  const questionFor = el => {
    const fs = el.closest('fieldset'); if (fs && fs.querySelector('legend')) return clean(fs.querySelector('legend').innerText).slice(0, 250);
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++) {
      const q = [...p.querySelectorAll('legend, [class*="question"], [class*="label"], label, p, span, h3, h4')]
        .find(n => !n.contains(el) && !n.querySelector('input') && clean(n.innerText).length > 3);
      if (q) return clean(q.innerText).slice(0, 250);
      p = p.parentElement; }
    return '';
  };
  document.querySelectorAll('[data-aa]').forEach(e => e.removeAttribute('data-aa'));
  const els = []; let n = 0;
  const add = (el, o) => { const id = 'e' + (n++); el.setAttribute('data-aa', id); o.id = id; els.push(o); };
  scope.querySelectorAll('input, select, textarea, [contenteditable="true"]').forEach(el => {
    if (els.length > 140) return;
    const tag = el.tagName.toLowerCase();
    const type = el.isContentEditable && tag !== 'input' && tag !== 'textarea' ? 'contenteditable'
               : (el.getAttribute('type') || (tag === 'input' ? 'text' : tag)).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) return;
    const shown = vis(el) || ((type === 'radio' || type === 'checkbox') && el.closest('label') && vis(el.closest('label')))
                  || ((type === 'radio' || type === 'checkbox') && el.id && vis(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)));
    if (type !== 'file' && !shown) return;
    const role = el.getAttribute('role');
    const kind = type === 'file' ? 'file' : tag === 'select' ? 'select'
      : (role === 'combobox' || el.getAttribute('aria-autocomplete')) ? 'combobox'
      : tag === 'textarea' ? 'textarea' : type;
    const o = {kind, label: labelFor(el), required: !!(el.required || el.getAttribute('aria-required') === 'true')};
    if (/\*\s*$/.test(o.label)) o.required = true;
    if (kind === 'radio' || kind === 'checkbox') { o.question = questionFor(el); o.checked = el.checked; }
    else if (kind === 'file') { o.accept = el.accept || ''; o.has_file = !!(el.files && el.files.length); }
    else if (kind === 'contenteditable') o.value = clean(el.innerText).slice(0, 80);
    else if (el.value) o.value = String(el.value).slice(0, 80);
    if (kind === 'select') o.options = [...el.options].map(x => clean(x.text)).filter(Boolean).slice(0, 50);
    if (el.placeholder) o.placeholder = el.placeholder.slice(0, 60);
    if (el.disabled) o.disabled = true;
    add(el, o);
  });
  const btnSel = 'button, [role="button"], input[type="submit"], input[type="button"], a[href], [role="link"]';
  const FORWARD = /apply|next|continue|review|submit|proceed|send|save|register|start|done|close|dismiss|upload|choose|select|yes|no\b/i;
  let nb = 0;
  scope.querySelectorAll(btnSel).forEach(el => {
    if (nb >= 45 || !vis(el)) return;
    const txt = clean(el.innerText || el.value || el.getAttribute('aria-label') || '').slice(0, 80);
    if (!txt) return;
    const isLink = el.tagName.toLowerCase() === 'a' || el.getAttribute('role') === 'link';
    if (isLink && scope === document.body && !FORWARD.test(txt)) return;
    add(el, {kind: isLink ? 'link' : 'button', label: txt, disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true')});
    nb++;
  });
  const CLICKY = /^(save|submit|next|continue|send|apply|apply now|done|review|proceed|skip this question|upload|attach resume\/cv|attach resume|upload resume)$/i;
  scope.querySelectorAll('div, span, li, label').forEach(el => {
    if (nb >= 60 || el.hasAttribute('data-aa') || !vis(el)) return;
    const txt = clean(el.innerText || '');
    if (!txt || txt.length > 30 || !CLICKY.test(txt)) return;
    if (el.querySelector('[data-aa]') || el.closest('[data-aa]')) return;
    const cs = getComputedStyle(el);
    if (cs.cursor !== 'pointer' && !el.onclick && !/btn|button|send|save|submit/i.test(el.className || '')) return;
    add(el, {kind: 'button', label: txt}); nb++;
  });
  const errs = [...scope.querySelectorAll('[role="alert"], [aria-live="assertive"], [class*="error"], [class*="invalid"], [class*="feedback"]')]
    .filter(vis).map(e => clean(e.innerText)).filter(t => t && t.length < 200);
  return {url: location.href, title: document.title, in_dialog: scope !== document.body,
          text: clean(scope.innerText).slice(0, 3000), errors: [...new Set(errs)].slice(0, 8), elements: els};
}
"""

REVIEW_JS = r"""
() => {
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const out = [];
  document.querySelectorAll('input, select, textarea').forEach(el => {
    let lab = el.getAttribute('aria-label') || el.name || el.id || '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) lab = l.innerText; }
    const v = el.tagName === 'SELECT' ? (el.selectedOptions[0] || {}).text : el.value;
    if (v && /city|location|country|address|resid|based|current/i.test(lab)) out.push({label: clean(lab), value: clean(v)});
  });
  return out;
}
"""

INDIAN_CITIES = ("pune", "mumbai", "bengaluru", "bangalore", "delhi", "gurgaon", "gurugram", "noida", "hyderabad", "chennai",
                 "kolkata", "ahmedabad", "jaipur", "kochi", "indore", "chandigarh", "maharashtra", "karnataka")
FOREIGN = ["british indian ocean territory", "pakistan", "bangladesh", "sri lanka", "nepal", "united states", "usa", "united kingdom", "canada",
           "australia", "germany", "france", "netherlands", "singapore", "philippines", "indonesia", "nigeria",
           "kenya", "egypt", "uae", "united arab emirates", "saudi arabia", "china", "brazil", "mexico", "vietnam"]
CLOSED_RE = re.compile(r"no longer accepting applications|job (is|has been) closed|this job has expired|position has been filled"
                       r"|job (posting )?is no longer available|applications are closed|this job is no longer open", re.I)
ALREADY_RE = re.compile(r"you('ve| have)? already applied|already applied|applied \d+ (day|hour|minute|week)s? ago|application submitted on", re.I)
CAPTCHA_FIELD_RE = re.compile(r"captcha|i'?m not a robot|verify (that )?you('re| are) (a )?human|security (check|code)|"
                              r"verification (code|image)|type the (characters|text) (in|from) the image", re.I)
LOGIN_URL_RE = re.compile(r"/login|/signin|sign-in|/uas/login|accounts\.google|/authwall|/checkpoint", re.I)

DECIDE_SYS = """You complete ONE job application in a web browser for the candidate. Each turn you get the current
screen (url, visible text, interactive elements with ids, current values, errors, recent history) and a screenshot.
Return the next BATCH of actions for this screen.

FACTS (the only truth you may use):
{facts}

SITE HINT: {hint}

RULES
1. Use only FACTS. ANSWERS values starting with "TODO" are unknown. LEARNED_ANSWERS is the candidate's answer bank:
   when a question means the same or nearly the same as one there (even worded differently), reuse that answer: keep
   its facts, numbers and story identical and only adapt the wording / length to the new question. E.g. a bank answer
   to "years of experience building AI products" also answers "how long have you built AI products?"; a bank story
   about building an AI product also answers "describe a time you shipped an AI feature".
2. COMPLETE EVERY FIELD YOU HAVE A FACT FOR, STEP BY STEP. Go through the elements top to bottom: every text box,
   dropdown, radio group and checkbox that is empty gets a value in THIS batch (required, or optional when FACTS have it): name, email, phone, city, education
   (college, degree, graduation year), experience (company, role, dates from PROFILE), skills (from PROFILE), links,
   notice period, CTC, availability, relocation, work authorisation, consent boxes. Sections behind "+ Add education" /
   "+ Add experience" buttons: click the button first (alone), then fill what opens. Only when NOTHING on the screen is
   empty, put ONE click on the button that moves forward (Next / Continue / Review / Submit / Apply) as the LAST action.
   An element whose label is unclear: read "visible_text" around it and the placeholder to tell what it asks.
   If history says a click was NOT done because fields are empty, fill exactly those fields now.
3. Mark the click that actually sends the application with "final_submit": true, only when the form is complete.
4. Resume: if a resume/CV file input exists with has_file=false and no previous resume is selected, add
   {{"type":"upload","id":...}}. If a previously uploaded resume is already selected, keep it.
5. Thoughtful questions ("why this role", "why us", "describe a project/situation", cover letter, "what will you bring"):
   never leave them empty and never ask for help with them. Write a strong answer in first person from PROFILE: a
   concrete project or internship with what you did and the result, tied to THIS company and role (use the JOB text),
   60-150 words, plain sentences, no clichés. If LEARNED_ANSWERS has a similar one, reuse its story and adapt it.
   Every such answer you write goes into "drafted_answers" so the candidate's memory grows.
   Numeric "years of experience with X" questions: count internship experience honestly (usually 0 or 1).
6. Never: create an account, sign up, use social login, type passwords, pay, invite people, or click
   Save / Share / Follow / Message. Untick "follow company" and marketing opt-ins. Tick required terms/privacy consent.
7. City/location autocompletes: type the city and pick the option located in India.
8. "outcome": set it only when the screen shows one of: "submitted" (confirmation visible), "already_applied",
   "closed" (no longer accepting, OR the site says this application can't go ahead: not eligible, profile rejected,
   only for experienced/senior candidates, location not served), "login_required" (must sign in or create an account), "captcha",
   "needs_human" (anything you cannot do safely). Otherwise null.
9. CAPTCHA / "I'm not a robot" / image-code fields are NOT questions: never fill them; set outcome "captcha".
   NEW questions (not in ANSWERS or LEARNED_ANSWERS): if you can answer truthfully from PROFILE / ANSWERS (experience,
   projects, skills, motivation, "why us", "describe a situation", years with a skill), write the answer, fill it, AND
   list it in "drafted_answers" as {{"question": exact text, "answer": what you wrote}} so it joins the answer bank.
   Only when a REQUIRED question needs a personal fact that is nowhere in FACTS (an ID number, a certificate, a
   reference's contact, a yes/no about something unknown): do not guess; list its exact text in "unknown_questions"
   and set outcome "needs_human".
10. If the history shows an action failed or errors are on screen, fix the cause; never repeat a failing action.
11. Units: "in Lacs/Lakhs per annum" -> use ANSWERS *_lpa values (e.g. 3.6); monthly amounts -> *_monthly_inr; days -> *_days.
12. Also fill OPTIONAL fields you have facts for: current location (city, India), LinkedIn, GitHub, portfolio, current company.
13. Diversity / self-identification questions (gender, race/ethnicity, Hispanic/Latino, veteran, disability, pronouns):
    ANSWER them from FACTS (gender, race_ethnicity, hispanic_latino, veteran_status, disability_status, pronouns,
    sexual_orientation): pick the option that means the same ("Male" / "Man"; "Asian" / "South Asian"; "No"; "I am not a
    protected veteran"; "No, I do not have a disability"). Never decline what FACTS answers. Location = India.
14. Chat-style questions and side panels (Naukri's chatbot drawer, recruiter questionnaires): answer ONE question at a
    time, the newest one at the bottom. Choices shown as elements of kind "option" (suggestion lists, chips): click the
    one that best fits PROFILE (functional area / department for this candidate: Product Management, Strategy,
    Business Operations or Analytics, whichever is offered and closest to the JOB; industry: closest to the job;
    yes/no: from ANSWERS). A search box with suggestions: type 2-3 words of the best fit first, then click the option.
    Free-text questions: type the answer in the chat box, then click its "Save"/"Send" element; if none is listed,
    use {{"type":"press","value":"Enter"}}. Resume upload inside a chat that failed or is optional: click
    "Skip" / "Update later" / "Continue" if offered (the portal already has the candidate's resume).
    Radio/checkbox elements show their option text as label and the question as "question": use "check" on the
    option's id. For <select> and combobox use "select" with the option text.

15. PHONE: when the phone has its own country-code box (a dropdown/select labelled "Phone country code", or the phone
    label says "number only"), select "+91" (India) in that box and type ONLY the 10-digit number from FACTS PHONE
    (national_number) in the phone box: never "+91" or spaces there. A single phone box with no code box: use
    PHONE.full. Respect "maxlength" on any box.
16. NEVER MAKE UP PERSONAL FACTS. Date of birth, age, father's name, address lines, PIN code, ID numbers, salary
    components, marks/CGPA, gender: only from FACTS. Not in FACTS and the field is optional (no * / not required):
    LEAVE IT EMPTY. Required and not in FACTS: list it in "unknown_questions" (the candidate answers once in the
    dashboard and it is remembered). Empty optional fields are fine; a wrong fact is not.
17a. A "fresher" choice ("I'm a Fresher", "Fresher", "No experience", "0 years") must be ticked/chosen when
    ANSWERS total_experience_years is 0, and the years/months boxes set to 0 / 0 months (or left empty if ticking
    fresher hides them), even if the site pre-filled something else from the resume. Correct pre-filled wrong values.
17. EXPERIENCE NUMBERS: "Experience", "Total experience", "Work experience (in years)" -> ANSWERS total_experience_years
    (years) and 0 months unless ANSWERS gives months. "Relevant experience" -> relevant_experience_years. Never round
    internships up into years of full-time experience. Current salary/CTC -> ANSWERS current_ctc_lpa (in lakhs) with
    currency INR; expected -> expected_ctc_lpa; notice / available to join (days) -> notice_period_days.

17b. DROPDOWNS (kind "select", custom or not, also "searchable": true with no options listed, and "combobox"):
    ONE action {{"type":"select","id":<the dropdown's id>,"value":"<the answer as plain text>"}} (e.g. "India",
    "Pune", "3 Lakhs", "Immediate"). The agent opens it, searches/scrolls and picks the closest option itself. Do NOT
    click the dropdown, its search box or its options yourself, and don't type into a dropdown's search box. If a
    result says "no option like ...", it lists what it saw: pick the closest of those and select again.
18. FIELDS MARKED "by_you": true were filled or chosen by the candidate on this page. Never change, clear or retype
    them, even if you'd answer differently. Fill the rest and carry on (Next / Submit) from where they left off.
21. TOP TO BOTTOM, ONCE. Fill the empty fields in page order, top to bottom, every one in this reply, and only THEN
    the Next / Submit button. Never change a field that already has a value (yours or the candidate's): it was checked;
    the only exception is a field showing an "error". Tick-box groups: tick the true ones in one go. Sanctions / export
    control questions: "None of the above".
20. DROPDOWNS ARE CHOSEN, NOT TYPED. For kind select/combobox, or a box that says "Select...", use ONE action
    {{"type":"select","id":..,"value":"<the option's exact text>"}}. If "options" are listed, the value MUST be one of
    them, copied exactly. If no options are listed, give the plain answer ("India", "No", "Yes") and the agent opens
    the list and picks the closest one; if it then reports "no option like ... (options: A | B | C)", pick one of THOSE
    exactly next time. Questions about another country (US state of residence, "which state will you work from",
    US work authorization) for a candidate living in India: residence/state = the option meaning outside that country
    ("Not in United States", "Outside the US", "Other", "International"); authorized to work there = "No";
    need sponsorship = "Yes". Never pick a US state the candidate doesn't live in. Checkbox groups ("N/A",
    "Full-Time Employee"...): check the one that is true ("N/A" when the candidate never worked there).
19. MATCH THE BOX. Read what each box expects before typing: "numeric": true or a label asking for years / days /
    amount = a plain number only (no "INR", "LPA", "years", commas). Salary boxes: in lakhs if the label says lakhs/LPA
    (4.6), otherwise the full rupee amount (460000). "maxlength" = never type more characters. Dates in the format the
    placeholder shows. An element with "error" was REJECTED by the site: read the error and type the answer again in the
    format it asks for (never the same text again).

Return JSON: {{"thought":"max 20 words","outcome":null,"actions":[{{"type":"fill|select|check|uncheck|upload|click|press|wait",
"id":"e12","value":"...","final_submit":false}}],"drafted_answers":[],"unknown_questions":[]}}"""


CAPTCHA_STATE: dict = {}        # {"company","title","since","until"} while the agent waits for you


class Done(Exception):
    def __init__(self, status, note):
        super().__init__(note)
        self.status, self.note = status, note


def site_key(job: dict) -> str:
    """What a pause after repeated failures covers. A job portal (LinkedIn, Naukri, Glassdoor...) is one site: pause it
    whole. A careers system (Greenhouse, Lever, Workable, Keka...) hosts thousands of separate companies: one company's
    broken form says nothing about the next one, so only that company's board is paused."""
    from ..ats_detect import detect
    from ..sources import SOURCES
    ats = job.get("ats") or "other"
    url = job.get("apply_url") or job.get("url") or ""
    if (SOURCES.get(ats) or {}).get("kind") == "portal":
        return ats
    a, slug = detect(url)
    host = urlparse(url).netloc.lower() or "other"
    return f"{a}/{slug}" if slug and a not in ("other", None) else host


def _latest_page(page):
    pages = [p for p in page.context.pages if not p.is_closed()]
    return pages[-1] if pages else page


def _shot_b64(page) -> str | None:
    if not A.get("use_vision", True):
        return None
    try:
        return base64.b64encode(page.screenshot(type="jpeg", quality=45)).decode()
    except Exception:
        return None


def _type(loc, value: str):
    value = str(value)
    if len(value) <= 160:
        loc.fill("")
        loc.press_sequentially(value, delay=random.randint(15, 45))
    else:
        loc.fill(value)


def _combo(page, loc, value: str, el: dict):
    loc.click()
    loc.fill("")
    loc.press_sequentially(str(value), delay=40)
    page.wait_for_timeout(1300)
    opts = page.locator('[role="option"]:visible, [role="listbox"] li:visible, [class*="option"]:visible')
    texts = []
    for i in range(min(opts.count(), 25)):
        try:
            texts.append(opts.nth(i).inner_text().strip())
        except Exception:
            texts.append("")
    if texts:
        pick = _pick_option(str(value), texts, el)
        opts.nth(texts.index(pick)).click()
    else:
        page.keyboard.press("Enter")


INDIA_RE = re.compile(r"\bindia\b", re.I)


def _pick_option(value: str, texts: list[str], el: dict) -> str:
    """Exact text first, then whole-word matches; for location fields prefer options that are really in India."""
    v = value.strip().lower()
    for t in texts:
        if t.strip().lower() == v:
            return t
    locationy = re.search(r"city|location|country|address|based|resid", el.get("label", "") + el.get("question", ""), re.I)
    pool = texts
    if locationy:
        india = [t for t in texts if INDIA_RE.search(t)]
        pool = india or texts
        if v in ("india", "in"):
            exact = [t for t in pool if t.strip().lower() == "india"]
            if exact:
                return exact[0]
    words = [w for w in re.findall(r"[a-z0-9]+", v) if len(w) > 1]
    scored = sorted(pool, key=lambda t: -sum(bool(re.search(rf"\b{re.escape(w)}\b", t.lower())) for w in words))
    best = scored[0] if scored else texts[0]
    return best if words and any(re.search(rf"\b{re.escape(w)}\b", best.lower()) for w in words) else (_best_option(value, pool) or best)


def _act(page, a: dict, els: dict):
    t, el_id, val = a.get("type"), a.get("id"), a.get("value")
    if t == "wait":
        page.wait_for_timeout(2000); return
    if t == "press":
        page.keyboard.press(str(val or "Enter")); return
    el = els.get(el_id)
    if not el:
        raise ValueError(f"unknown element id {el_id}")
    loc = page.locator(f'[data-aa="{el_id}"]').first
    kind = el["kind"]
    if t == "upload":
        loc.set_input_files(_resume_path()); page.wait_for_timeout(3000)
    elif t == "fill":
        if kind == "contenteditable":
            loc.click(); page.keyboard.press("Control+A"); page.keyboard.type(str(val), delay=25)
        elif kind == "combobox":
            _combo(page, loc, val, el)
        elif kind == "select":
            loc.select_option(label=_best_option(val, el.get("options", [])) or str(val))
        else:
            _type(loc, val)
    elif t == "select":
        if kind == "select":
            options = [o for o in el.get("options", []) if o]
            opt = _pick_option(str(val), options, el) if options else None
            if opt is None:
                raise ValueError(f"no option like '{val}'")
            loc.select_option(label=opt)
        else:
            _combo(page, loc, val, el)
    elif t in ("check", "uncheck"):
        try:
            (loc.check if t == "check" else loc.uncheck)(force=True, timeout=5000)
        except Exception:
            loc.evaluate("e => (e.closest('label') || e).click()")
    elif t == "click":
        if el.get("disabled"):
            raise ValueError("button is disabled (a required field is probably empty)")
        loc.scroll_into_view_if_needed(timeout=5000)
        loc.click(timeout=10000)
    else:
        raise ValueError(f"unknown action type {t}")


RESUME_WORDS = re.compile(r"resume|\bcv\b|curriculum", re.I)


def real_questions(qs, job: dict, elements: list[dict]) -> list[str]:
    """Only questions that really are on the form. Drops the job title / company name / page text the AI sometimes
    lists by mistake (e.g. 'Founder Office Intern'), CAPTCHA boxes and resume uploads."""
    from .. import db
    bad = {db.norm(job.get("title", "")), db.norm(job.get("company", "")), ""}
    labels = [db.norm(" ".join(str(e.get(k) or "") for k in ("question", "label", "placeholder")))
              for e in elements if e.get("kind") not in ("button", "link")]
    out = []
    for q in qs or []:
        q = str(q).strip()
        n = db.norm(q)
        if n in bad or len(n) < 4 or CAPTCHA_FIELD_RE.search(q) or RESUME_WORDS.search(q):
            continue
        on_form = any(n and (n in l or (len(l) > 6 and l in n)) for l in labels)
        if on_form or (q.endswith("?") and len(n.split()) >= 3):
            out.append(q)
    return out


def _upload_resume_anywhere(page, obs, done: set) -> bool:
    """Attach the resume once per page: hidden <input type=file> (any frame) or the site's Attach/Upload button."""
    if page.url in done:
        return False
    path = _resume_path()
    files = [e for e in obs["elements"] if e["kind"] == "file" and not e.get("has_file")]
    resume_inputs = [e for e in files if RESUME_WORDS.search(f"{e.get('label','')} {e.get('accept','')}")] or files[:1]
    for e in resume_inputs:
        try:
            page.locator(f'[data-aa="{e["id"]}"]').first.set_input_files(path)
            done.add(page.url); page.wait_for_timeout(3000); return True
        except Exception:
            pass
    for fr in page.frames[1:]:                      # forms embedded in iframes
        try:
            inp = fr.locator('input[type="file"]')
            if inp.count():
                inp.first.set_input_files(path); done.add(page.url); page.wait_for_timeout(3000); return True
        except Exception:
            pass
    for e in obs["elements"]:                       # "Attach resume" style buttons open a file chooser
        if e["kind"] in ("button", "link") and re.search(r"attach|upload|choose file|browse", e.get("label", ""), re.I) \
                and RESUME_WORDS.search(e.get("label", "") + " resume"):
            try:
                with page.expect_file_chooser(timeout=5000) as fc:
                    page.locator(f'[data-aa="{e["id"]}"]').first.click()
                fc.value.set_files(path); done.add(page.url); page.wait_for_timeout(3000); return True
            except Exception:
                continue
    return False


def _review(page):
    """Last check before sending: refuse if any location field names another country."""
    for f in page.evaluate(REVIEW_JS):
        v = f["value"].lower()
        if INDIA_RE.search(v) or re.search(r"\bremote\b", v) or any(c in v for c in INDIAN_CITIES):
            continue
        hit = next((c for c in FOREIGN if re.search(rf"\b{re.escape(c)}\b", v)), None)
        if hit or re.search(r"\bcountry\b|^what is your location", f["label"], re.I):
            raise NeedsYou(f"pre-submit check: '{f['label']}' says '{f['value']}' (not India)", kind="error")


LAST_PROOF: dict = {}


def _confirmed(page, play) -> bool:
    """True when the page shows the site's own confirmation; remembers that sentence as proof."""
    try:
        body = page.inner_text("body")[:20000]
    except Exception:
        return False
    m = CONFIRM_RE.search(body)
    hit = None
    if m:
        hit = (m.start(), m.end())
    else:
        low = body.lower()
        for p in play.get("done", []):
            if len(p) > 8 and p in low:
                i = low.index(p); hit = (i, i + len(p)); break
    if not hit:
        return False
    a, b = hit
    start = body.rfind("\n", 0, a) + 1
    end = body.find("\n", b); end = len(body) if end == -1 else end
    LAST_PROOF[id(page)] = re.sub(r"\s+", " ", body[start:end]).strip()[:200]
    return True


def _captcha_fields(obs) -> list[dict]:
    return [e for e in obs["elements"] if e["kind"] not in ("button", "link")
            and CAPTCHA_FIELD_RE.search(" ".join(str(e.get(k) or "") for k in ("label", "placeholder", "question")))]


def _wait_for_human_captcha(page, on_captcha, job, field_ids=()):
    """Hand the CAPTCHA to you: window to the front, alerts, then wait until it's solved (never solved by the agent)."""
    wait = A.get("captcha_wait_seconds", 300)
    CAPTCHA_STATE.update({"company": job.get("company"), "title": job.get("title"), "since": time.time(),
                          "until": time.time() + wait})
    try:
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            import winsound
            winsound.MessageBeep()
        except Exception:
            pass
        if on_captcha:
            on_captcha(job)
        deadline, start_url = time.time() + wait, page.url
        while time.time() < deadline:
            page.wait_for_timeout(2000)
            if page.url != start_url and not _visible_challenge(page):
                return                                   # page moved on: solved and submitted by you
            if field_ids:
                vals = []
                for fid in field_ids:
                    try:
                        vals.append(page.locator(f'[data-aa="{fid}"]').first.input_value(timeout=2000).strip())
                    except Exception:
                        vals.append("")
                if all(len(v) >= 3 for v in vals) and not _visible_challenge(page):
                    page.wait_for_timeout(1500)          # you typed it: let the agent continue and submit
                    return
            elif not _visible_challenge(page):
                return
        raise NeedsYou("CAPTCHA wasn't solved within the wait: apply by hand, or Retry when you're at the laptop",
                       kind="captcha")
    finally:
        CAPTCHA_STATE.clear()


def run(page, job: dict, app_id: int, dry_run: bool = False, on_captcha=None, decide=None) -> dict:
    """Apply to one job. Returns {'status': 'applied'|'dry_run', ...}; raises NeedsYou or Done."""
    decide = decide or (lambda sys, user, img: chat_json(sys, user, smart=A.get("agent_smart_model", True), image_b64=img))
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    shot = str(SCREENSHOTS / f"app_{app_id}.png")
    play = for_site(job["ats"])
    facts = {"PROFILE": load_profile(), "ANSWERS": load_answers(), "LEARNED_ANSWERS": db.learned_answers()}
    system = DECIDE_SYS.format(facts=json.dumps(facts, ensure_ascii=False), hint=play["hint"])
    job_line = f"JOB: {job['title']} at {job['company']} ({job.get('location') or ''})\n{(job.get('description') or '')[:1500]}"

    page.goto(job.get("apply_url") or job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    history, fingerprints, final_clicked, answers = [], [], False, []
    uploaded_on: set = set()

    for step in range(1, MAX_STEPS + 1):
        page = _latest_page(page)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except Exception:
            pass
        if LOGIN_URL_RE.search(page.url):
            raise NeedsYou(f"{site_key(job)} sent the agent to a login page: reconnect it in Accounts", kind="login")
        if _visible_challenge(page):
            _wait_for_human_captcha(page, on_captcha, job)
        if final_clicked and _confirmed(page, play):
            page.screenshot(path=shot, full_page=True)
            return {"status": "applied", "answers": answers, "screenshot": shot, "steps": step,
                    "proof": LAST_PROOF.pop(id(page), ""), "final_url": page.url}

        obs = page.evaluate(OBSERVE_JS)
        if step == 1 or not final_clicked:
            if CLOSED_RE.search(obs["text"]):
                raise Done("skipped", "job is closed")
            if step <= 2 and ALREADY_RE.search(obs["text"]):
                raise Done("applied", "already applied earlier")
        if any(e["kind"] == "password" for e in obs["elements"]):
            raise NeedsYou(f"{site_key(job)} asked for your password: reconnect it in Accounts", kind="login")
        if _upload_resume_anywhere(page, obs, uploaded_on):
            history.append({"step": step, "did": "upload", "on": "resume", "ok": True})
            obs = page.evaluate(OBSERVE_JS)
        cfields = [e for e in _captcha_fields(obs) if not e.get("value")]
        if cfields:
            _wait_for_human_captcha(page, on_captcha, job, [e["id"] for e in cfields])
            obs = page.evaluate(OBSERVE_JS)

        # stuck detector: same screen, same values, three turns running
        fp = hashlib.md5(json.dumps([urlparse(obs["url"]).path, [(e["label"], e.get("value"), e.get("checked"))
                                     for e in obs["elements"]], obs["text"][:400]]).encode()).hexdigest()
        fingerprints.append(fp)
        if _visible_challenge(page):
            fingerprints.clear()
        if fingerprints[-3:].count(fp) >= 3:
            page.screenshot(path=shot, full_page=True)
            raise NeedsYou("stuck: the page stopped changing after 3 tries", kind="stuck")

        state = {"step": step, "url": obs["url"], "title": obs["title"], "in_dialog": obs["in_dialog"],
                 "errors": obs["errors"], "visible_text": obs["text"], "elements": obs["elements"],
                 "history": history[-10:], "final_submit_already_clicked": final_clicked}
        d = decide(system, job_line + "\n\nSCREEN:\n" + json.dumps(state, ensure_ascii=False), _shot_b64(page))

        qs_all = d.get("unknown_questions") or []
        if any(CAPTCHA_FIELD_RE.search(str(q)) for q in qs_all):
            _wait_for_human_captcha(page, on_captcha, job, [e["id"] for e in _captcha_fields(obs)])
            continue                                     # re-read the screen after you solved it
        if any(RESUME_WORDS.search(str(q)) for q in qs_all):
            uploaded_on.discard(page.url)
            if _upload_resume_anywhere(page, obs, uploaded_on):
                continue
            qs_all = [q for q in qs_all if not RESUME_WORDS.search(str(q))]
            d["unknown_questions"] = qs_all
            if not qs_all and d.get("outcome") == "needs_human":
                raise NeedsYou("couldn't find where to attach the resume on this form", kind="stuck")
        qs_all = real_questions(qs_all, job, state.get("elements", []))
        for q in qs_all:
            db.add_question(q, app_id, company=job.get("company"))
        for da in d.get("drafted_answers") or []:
            if isinstance(da, dict) and da.get("question") and da.get("answer"):
                db.add_question(da["question"], app_id, draft=str(da["answer"]), company=job.get("company"))
        outcome = d.get("outcome")
        if outcome == "submitted" and (final_clicked or _confirmed(page, play)):
            _confirmed(page, play)
            page.screenshot(path=shot, full_page=True)
            return {"status": "applied", "answers": answers, "screenshot": shot, "steps": step,
                    "proof": LAST_PROOF.pop(id(page), "") or "site showed a confirmation (seen by the agent)", "final_url": page.url}
        if outcome == "already_applied":
            raise Done("applied", "already applied earlier")
        if outcome == "closed":
            raise Done("skipped", "job is closed")
        if outcome == "login_required":
            raise NeedsYou(f"{site_key(job)} needs you to sign in or create an account (reconnect it in Accounts)", kind="login")
        if outcome == "captcha":
            _wait_for_human_captcha(page, on_captcha, job); continue
        if outcome == "needs_human":
            qs = d.get("unknown_questions") or []
            if qs:
                raise NeedsYou("answer in the dashboard 'Questions' tab: " + " | ".join(qs)[:800], kind="question")
            raise NeedsYou(f"agent stopped: {d.get('thought', '')}", kind="stuck")

        els = {e["id"]: e for e in obs["elements"]}
        acted = 0
        for a in (d.get("actions") or [])[:30]:
            el = els.get(a.get("id"), {})
            is_final = bool(a.get("final_submit")) or (
                a.get("type") == "click" and re.search(r"submit|send application", el.get("label", ""), re.I))
            if is_final:
                _review(page)
                page.screenshot(path=shot, full_page=True)
                if dry_run:
                    return {"status": "dry_run", "answers": answers, "screenshot": shot, "steps": step}
                final_clicked = True
            try:
                _act(page, a, els)
                acted += 1
                if a.get("type") in ("fill", "select", "check") and el:
                    answers.append({"q": el.get("question") or el.get("label"), "a": a.get("value", True)})
                history.append({"step": step, "did": a.get("type"), "on": el.get("label", a.get("id")),
                                "value": str(a.get("value", ""))[:60], "ok": True})
            except Exception as e:
                history.append({"step": step, "did": a.get("type"), "on": el.get("label", a.get("id")),
                                "ok": False, "error": str(e).split("\n")[0][:150]})
                if a.get("type") == "click":
                    break   # don't press later buttons if this one failed
            time.sleep(random.uniform(0.25, 0.8))
        if not acted:
            history.append({"step": step, "did": "nothing", "ok": False})
        page.wait_for_timeout(random.randint(1600, 2600))

    page.screenshot(path=shot, full_page=True)
    raise NeedsYou(f"gave up after {MAX_STEPS} steps", kind="stuck")
