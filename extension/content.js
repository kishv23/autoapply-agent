/* AutoApply agent: content script. Reads the page and carries out actions, only when the AutoApply background
   asks for it on a tab it opened for an application. It never acts on other tabs. */
(() => {
  if (window.__autoapplyLoaded) return;
  window.__autoapplyLoaded = true;

  const vis = el => { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && s.visibility !== "hidden" && s.display !== "none" && s.opacity !== "0"; };
  // a real <select> hidden behind a styled box (select2, chosen, bootstrap-select, nice-select): the box shows it
  const STYLED = ".select2, .select2-container, .chosen-container, .bootstrap-select, .nice-select, .selectize-control, .choices";
  const styledBox = el => { if (el.tagName !== "SELECT") return null;
    for (let s = el.nextElementSibling, i = 0; s && i < 3; s = s.nextElementSibling, i++) if (s.matches(STYLED) && vis(s)) return s;
    const p = el.closest(".bootstrap-select, .choices, .select2-wrapper"); return p && vis(p) ? p : null; };
  const optText = o => { const t = (o.text || "").replace(/\s+/g, " ").trim(), ti = (o.title || "").trim();
    return ti && !t.toLowerCase().includes(ti.toLowerCase()) ? `${t} (${ti})` : t; };
  const LOCAL = /india|\+91\b|\binr\b|pune|bengaluru|bangalore|mumbai|delhi|gurgaon|gurugram|hyderabad|chennai|immediate|fresher/i;
  const topOptions = sel => { const all = [...sel.options].map(optText).filter(Boolean);
    if (all.length <= 80) return all;
    const near = all.filter(t => LOCAL.test(t)); return [...new Set([...near, ...all.slice(0, 80 - Math.min(near.length, 40))])]; };
  const clean = t => (t || "").replace(/\s+/g, " ").trim();
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  const CONTROL = 'input:not([type="hidden"]), select, textarea, [contenteditable="true"], [role="radio"], [role="checkbox"], [role="listbox"], [role="combobox"]';
  // the text right before a field, without crossing another field (that text would be ITS label)
  function nearestText(el, maxUp = 4) {
    let node = el;
    for (let up = 0; up < maxUp && node && node !== document.body; up++) {
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.matches(CONTROL) || sib.querySelector(CONTROL)) return "";
        const t = clean(sib.innerText);
        if (t && t.length <= 200) return t;
        if (t) return "";
      }
      node = node.parentElement;
      if (node && node.matches("form, fieldset, [role='dialog'], [role='list']")) break;
    }
    return "";
  }
  function labelFor(el) {
    let t = "";
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t && el.getAttribute("aria-labelledby"))
      t = el.getAttribute("aria-labelledby").split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || "").join(" ");
    if (!t) t = el.getAttribute("aria-label") || "";
    if (!t) { const l = el.closest("label"); if (l) t = l.innerText; }
    if (!t) t = nearestText(el);
    if (!t && el.getAttribute("aria-describedby"))
      t = el.getAttribute("aria-describedby").split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || "").join(" ");
    if (!t) t = el.placeholder || el.getAttribute("title") || (el.name || el.id || "").replace(/[_\-\[\]]+/g, " ") || "";
    return clean(t).slice(0, 250);
  }
  function ariaGroupTitle(el) {
    const g = el.closest('[role="radiogroup"], [role="group"], [role="listitem"], [role="list"] > div, [data-params]');
    if (!g) return "";
    const lb = g.getAttribute("aria-labelledby");
    if (lb) { const t = lb.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || "").join(" "); if (clean(t)) return clean(t).slice(0, 250); }
    if (g.getAttribute("aria-label")) return clean(g.getAttribute("aria-label")).slice(0, 250);
    const h = g.querySelector('[role="heading"], h1, h2, h3, h4, legend');
    return h ? clean(h.innerText).slice(0, 250) : "";
  }
  function questionFor(el) {
    const ag = ariaGroupTitle(el); if (ag) return ag;
    const fs = el.closest("fieldset"); if (fs && fs.querySelector("legend")) return clean(fs.querySelector("legend").innerText).slice(0, 250);
    // radios/checkboxes of one group: the text before the group's first option
    const name = el.getAttribute("name");
    const first = name ? document.querySelector(`input[name="${CSS.escape(name)}"]`) : el;
    const start = (first && first.closest("label")) || first || el;
    return nearestText(start, 5).slice(0, 250);
  }

  const CHALLENGE = 'iframe[src*="recaptcha/api2/bframe"], iframe[src*="recaptcha/enterprise/bframe"], iframe[src*="hcaptcha.com"][src*="challenge"], ' +
    'iframe[src*="challenges.cloudflare.com"], iframe[title*="hCaptcha challenge" i], iframe[title*="recaptcha challenge" i], ' +
    'iframe[title*="Main content of the hCaptcha" i], iframe[src*="arkoselabs"], iframe[src*="funcaptcha"]';
  function challengeVisible() {
    if ([...document.querySelectorAll(CHALLENGE)].some(f => f.getBoundingClientRect().height > 80 && vis(f))) return true;
    return [...document.querySelectorAll('iframe[src*="recaptcha"][src*="anchor"]:not([src*="size=invisible"]), iframe[src*="hcaptcha.com"][src*="checkbox"]')]
      .some(f => f.getBoundingClientRect().height > 40 && vis(f));
  }

  const CAPTCHA_BOX = /captcha|security code|verification code|enter the (code|characters|text)|type the (characters|text)/i;
  function captchaPicture(input) {
    // the picture next to a "type the characters" box, as an image the dashboard can show you (no new picture is fetched)
    let p = input.parentElement;
    for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
      const pic = p.querySelector("img, canvas");
      if (!pic || !vis(pic)) continue;
      try {
        if (pic.tagName === "CANVAS") return pic.toDataURL("image/png");
        if (pic.src && pic.src.startsWith("data:image")) return pic.src;
        const c = document.createElement("canvas"); c.width = pic.naturalWidth || pic.width; c.height = pic.naturalHeight || pic.height;
        c.getContext("2d").drawImage(pic, 0, 0); return c.toDataURL("image/png");
      } catch (e) { return null; }     // picture from another site that can't be copied: the dashboard offers "Open the tab"
    }
    return null;
  }

  function observe() {
    // the open dialog / side drawer / chat panel (e.g. Naukri's chatbot drawer) is where the work is
    const panels = [...document.querySelectorAll('[role="dialog"], [aria-modal="true"], dialog[open], [class*="drawer" i], ' +
        '[class*="chatbot" i], [class*="chat-bot" i], [class*="sidepanel" i], [class*="side-panel" i], [class*="slideout" i], ' +
        '[class*="modal" i]:not(body), [class*="popup" i]')]
      .filter(d => vis(d) && d.querySelector("input, textarea, select, button, [contenteditable]") &&
        (d.matches('[role="dialog"], [aria-modal="true"], dialog') || ["fixed", "absolute"].includes(getComputedStyle(d).position)));
    const dialogs = panels.filter(d => !panels.some(o => o !== d && d.contains(o)));   // innermost panels
    const scope = dialogs.length ? dialogs[dialogs.length - 1] : document.body;
    document.querySelectorAll("[data-aa]").forEach(e => e.removeAttribute("data-aa"));
    const els = []; let n = 0;
    const groups = new Map();      // which form / dialog each field and button belongs to
    const groupOf = el => { const g = el.closest('form, [role="dialog"], [aria-modal="true"], [role="form"]');
      if (!g) return null; if (!groups.has(g)) groups.set(g, "f" + groups.size); return groups.get(g); };
    const add = (el, o) => { const id = "e" + (n++); el.setAttribute("data-aa", id); o.id = id; const g = groupOf(el); if (g) o.group = g; els.push(o); };
    scope.querySelectorAll('input, select, textarea, [contenteditable="true"]').forEach(el => {
      if (els.length > 140) return;
      const tag = el.tagName.toLowerCase();
      const type = el.isContentEditable && tag !== "input" && tag !== "textarea" ? "contenteditable"
        : (el.getAttribute("type") || (tag === "input" ? "text" : tag)).toLowerCase();
      if (["hidden", "submit", "button", "image", "reset"].includes(type)) return;
      const shown = vis(el) || !!styledBox(el) || ((type === "radio" || type === "checkbox") && el.closest("label") && vis(el.closest("label")))
        || ((type === "radio" || type === "checkbox") && el.id && vis(document.querySelector(`label[for="${CSS.escape(el.id)}"]`)));
      if (type !== "file" && !shown) return;
      const role = el.getAttribute("role");
      const kind = type === "file" ? "file" : tag === "select" ? "select"
        : (role === "combobox" || el.getAttribute("aria-autocomplete")) ? "combobox" : tag === "textarea" ? "textarea" : type;
      const o = {kind, label: labelFor(el), required: !!(el.required || el.getAttribute("aria-required") === "true")};
      const nm = `${el.name || ""} ${el.id || ""}`;
      if (tag === "select" && /country.?code|dial.?code|isd|calling.?code|phone.?code/i.test(nm)) o.label = `Phone country code (${o.label})`;
      else if (tag === "select" && /currency/i.test(nm)) o.label = `Currency for: ${o.label}`;
      else if (tag === "input" && /phone|mobile/i.test(nm + " " + o.label)) {
        const row = el.closest(".row, .input-group, .form-group, div");
        if (row && row.querySelector('select[name*="ode" i], select[id*="ode" i], .iti__flag-container, .react-tel-input .flag-dropdown'))
          o.label = `${o.label} (number only: the country code has its own box)`;
      }
      if (el.maxLength > 0 && el.maxLength < 200 && tag === "input") o.maxlength = el.maxLength;
      if (/\*\s*$/.test(o.label)) o.required = true;
      if (kind === "radio" || kind === "checkbox") { o.question = questionFor(el); o.checked = el.checked; }
      else if (kind === "file") { o.accept = el.accept || ""; o.has_file = !!(el.files && el.files.length); }
      else if (kind === "contenteditable") o.value = clean(el.innerText).slice(0, 80);
      else if (el.value) o.value = String(el.value).slice(0, 80);
      if (kind === "select") { o.options = topOptions(el);
        const so = el.selectedOptions[0]; o.selected_text = so && so.value !== "" ? optText(so).slice(0, 80) : ""; }
      if (el.placeholder) o.placeholder = el.placeholder.slice(0, 60);
      if ((kind === "text" || kind === "input") && CAPTCHA_BOX.test(`${o.label} ${el.placeholder || ""} ${el.name || ""} ${el.id || ""}`)) {
        const pic = captchaPicture(el); if (pic && pic.length < 300000) o.captcha_img = pic;
      }
      if (el.disabled) o.disabled = true;
      add(el, o);
    });
    // custom controls (Google Forms, Typeform, Microsoft Forms...): divs with ARIA roles instead of real inputs
    scope.querySelectorAll('[role="radio"], [role="checkbox"], [role="switch"], [role="listbox"], div[role="combobox"], [role="option"][aria-selected]')
      .forEach(el => {
        if (els.length > 160 || el.hasAttribute("data-aa") || el.querySelector("input, select") || !vis(el)) return;
        const role = el.getAttribute("role");
        if (role === "option" && el.closest('[role="listbox"]')) return;       // listed under its dropdown
        const q = ariaGroupTitle(el) || questionFor(el);
        const own = clean(el.getAttribute("aria-label") || el.getAttribute("data-value") || el.innerText).slice(0, 120);
        if (role === "listbox" || role === "combobox") {
          const optText = o => clean(o.hasAttribute("data-value") ? o.getAttribute("data-value") : o.innerText);   // "" = placeholder ("Choose")
          const opts = [...el.querySelectorAll('[role="option"]')].map(optText).filter(Boolean);
          const sel = [...el.querySelectorAll('[role="option"][aria-selected="true"]')].find(o => optText(o));
          add(el, {kind: "select", custom: true, label: q || own, options: [...new Set(opts)].slice(0, 80),
            value: sel ? optText(sel).slice(0, 80) : "",
            required: el.getAttribute("aria-required") === "true" || /\*\s*$/.test(q)});
        } else {
          add(el, {kind: role === "radio" ? "radio" : "checkbox", custom: true, label: own, question: q,
            checked: el.getAttribute("aria-checked") === "true", required: /\*\s*$/.test(q)});
        }
      });
    const FORWARD = /apply|next|continue|review|submit|proceed|send|save|register|start|done|close|dismiss|upload|attach|choose|select|yes|no\b/i;
    let nb = 0;
    scope.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"], a[href], [role="link"]').forEach(el => {
      if (nb >= 45 || !vis(el)) return;
      const txt = clean(el.innerText || el.value || el.getAttribute("aria-label") || "").slice(0, 80);
      if (!txt) return;
      const isLink = el.tagName.toLowerCase() === "a" || el.getAttribute("role") === "link";
      if (isLink && scope === document.body && !FORWARD.test(txt)) return;
      add(el, {kind: isLink ? "link" : "button", label: txt, disabled: !!(el.disabled || el.getAttribute("aria-disabled") === "true")});
      nb++;
    });
    const CLICKY = /^(save|submit|next|continue|send|apply|apply now|done|review|proceed|skip this question|upload|attach resume\/cv|attach resume|upload resume)$/i;
    scope.querySelectorAll("div, span, li, label").forEach(el => {
      if (nb >= 60 || el.hasAttribute("data-aa") || !vis(el)) return;
      const txt = clean(el.innerText || "");
      if (!txt || txt.length > 30 || !CLICKY.test(txt)) return;
      if (el.querySelector("[data-aa]") || el.closest("[data-aa]")) return;
      if (getComputedStyle(el).cursor !== "pointer" && !/btn|button|send|save|submit/i.test(el.className || "")) return;
      add(el, {kind: "button", label: txt}); nb++;
    });
    // choices shown as clickable text in panels / chats (suggestion lists, chips): "IT Software - ...", "Legal"
    if (scope !== document.body) {
      let no = 0;
      scope.querySelectorAll('li, [role="option"], [class*="chip" i], [class*="suggest" i] div, [class*="suggest" i] span, [class*="option" i]')
        .forEach(el => {
          if (no >= 40 || el.hasAttribute("data-aa") || el.closest("[data-aa]") || el.querySelector(CONTROL + ", [data-aa]") || !vis(el)) return;
          const txt = clean(el.innerText);
          if (!txt || txt.length > 90 || txt.includes("\n")) return;
          if (getComputedStyle(el).cursor !== "pointer" && !el.matches('[role="option"], [class*="chip" i], [class*="suggest" i] *')) return;
          add(el, {kind: "option", label: txt}); no++;
        });
    }
    const errs = [...scope.querySelectorAll('[role="alert"], [aria-live="assertive"], [class*="error"], [class*="invalid"], [class*="feedback"]')]
      .filter(vis).map(e => clean(e.innerText)).filter(t => t && t.length < 200);
    const review = [];
    document.querySelectorAll("input, select, textarea").forEach(el => {
      let lab = el.getAttribute("aria-label") || el.name || el.id || "";
      if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) lab = l.innerText; }
      const v = el.tagName === "SELECT" ? (el.selectedOptions[0] || {}).text : el.value;
      if (v && /city|location|country|address|resid|based|current/i.test(lab)) review.push({label: clean(lab), value: clean(v)});
    });
    const atsFrame = [...document.querySelectorAll("iframe[src]")].map(f => f.src)
      .find(s => /greenhouse\.io\/embed\/job_app|jobs\.lever\.co\/.+\/apply|jobs\.ashbyhq\.com\/.+\/embed|apply\.workable\.com/.test(s)) || null;
    return {url: location.href, title: document.title, in_dialog: scope !== document.body,
      text: clean(scope.innerText).slice(0, 3000), body_text: clean(document.body.innerText).slice(0, 20000),
      errors: [...new Set(errs)].slice(0, 8), elements: els, review, captcha: challengeVisible(), ats_frame: atsFrame};
  }

  function setNative(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, value);
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
  }
  function bestText(value, texts, label) {
    const v = String(value).trim().toLowerCase();
    let hit = texts.find(t => t.trim().toLowerCase() === v); if (hit) return hit;
    let pool = texts;
    if (/city|location|country|address|based|resid/i.test(label || "")) {
      const india = texts.filter(t => /\bindia\b/i.test(t)); if (india.length) pool = india;
      if (v === "india") { const ex = pool.find(t => t.trim().toLowerCase() === "india"); if (ex) return ex; }
    }
    const words = v.split(/[^a-z0-9]+/).filter(w => w.length > 1);
    const score = t => words.filter(w => new RegExp(`\\b${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`, "i").test(t)).length;
    return [...pool].sort((a, b) => score(b) - score(a))[0];
  }
  /* ---------------------------------------------------------------- the agent's visible pointer
     A pointer you can see on agent tabs: it glides to each field, outlines it, says what it's doing, and ripples on
     clicks. It lives in its own shadow DOM with pointer-events:none, so it never touches the page or its clicks,
     and the agent never reads it as part of the form. */
  const Cursor = (() => {
    let host, root, ptr, ring, tag, chip, x = innerWidth * 0.7, y = innerHeight * 0.3, on = true, hideT = null;
    function build() {
      if (host && document.documentElement.contains(host)) return;
      host = document.createElement("div"); host.id = "__autoapply_cursor"; host.setAttribute("aria-hidden", "true");
      host.style.cssText = "all:initial;position:fixed;inset:0;pointer-events:none;z-index:2147483647";
      root = host.attachShadow({mode: "closed"});
      root.innerHTML = `<style>
        .p{position:fixed;left:0;top:0;width:26px;height:26px;transition:transform .45s cubic-bezier(.22,.8,.3,1);will-change:transform;filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}
        .t{position:fixed;left:0;top:0;transition:transform .45s cubic-bezier(.22,.8,.3,1);font:600 12px/1.2 system-ui,Segoe UI,sans-serif;
           background:#4f46e5;color:#fff;padding:4px 8px;border-radius:999px;white-space:nowrap;max-width:320px;overflow:hidden;text-overflow:ellipsis;
           box-shadow:0 2px 8px rgba(79,70,229,.35)}
        .r{position:fixed;border:2px solid #6366f1;border-radius:8px;box-shadow:0 0 0 4px rgba(99,102,241,.18);transition:all .3s ease;opacity:0}
        .c{position:fixed;right:14px;bottom:14px;font:600 12px system-ui,Segoe UI,sans-serif;background:#111827;color:#fff;padding:8px 12px;border-radius:10px;
           display:flex;gap:8px;align-items:center;box-shadow:0 4px 14px rgba(0,0,0,.25)}
        .d{width:8px;height:8px;border-radius:50%;background:#22c55e;animation:b 1s infinite}
        @keyframes b{50%{opacity:.25}}
        .w{position:fixed;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;border:2px solid #6366f1;animation:w .6s ease-out forwards}
        @keyframes w{to{transform:scale(4);opacity:0}}
      </style>
      <div class="r"></div>
      <svg class="p" viewBox="0 0 24 24"><path d="M3 2l7.5 19 2.6-7.6L21 10.8z" fill="#4f46e5" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>
      <div class="t">AutoApply agent</div>
      <div class="c"><span class="d"></span><span class="s">AutoApply agent is working on this tab</span></div>`;
      ptr = root.querySelector(".p"); ring = root.querySelector(".r"); tag = root.querySelector(".t"); chip = root.querySelector(".s");
      document.documentElement.appendChild(host); place();
    }
    function place() { ptr.style.transform = `translate(${x}px,${y}px)`; tag.style.transform = `translate(${x + 22}px,${y + 20}px)`; }
    async function to(el, text) {
      if (!on) return; build(); clearTimeout(hideT); host.style.display = "";
      if (el) {
        const r0 = el.getBoundingClientRect();
        if (r0.top < 60 || r0.bottom > innerHeight - 60) { el.scrollIntoView({block: "center", behavior: "smooth"}); await sleep(350); }
        const r = el.getBoundingClientRect();
        x = Math.max(4, Math.min(innerWidth - 30, r.left + Math.min(r.width * 0.5, 60)));
        y = Math.max(4, Math.min(innerHeight - 30, r.top + r.height * 0.55));
        Object.assign(ring.style, {left: `${r.left - 4}px`, top: `${r.top - 4}px`, width: `${r.width + 8}px`, height: `${r.height + 8}px`, opacity: "1"});
      }
      if (text) { tag.textContent = text; chip.textContent = `AutoApply agent · ${text}`; }
      place(); await sleep(460);
    }
    function click() { if (!on || !root) return; const w = document.createElement("div"); w.className = "w";
      w.style.left = `${x + 3}px`; w.style.top = `${y + 2}px`; root.appendChild(w); setTimeout(() => w.remove(), 700); }
    function status(text) { if (!on) return; build(); chip.textContent = `AutoApply agent · ${text}`; ring.style.opacity = "0";
      tag.textContent = text; }
    function idle() { if (!root) return; ring.style.opacity = "0"; hideT = setTimeout(() => status("reading the page"), 1200); }
    function enable(v) { on = v !== false; if (!on && host) host.remove(); }
    return {to, click, status, idle, enable};
  })();
  const short = v => { v = clean(String(v ?? "")); return v.length > 28 ? v.slice(0, 26) + "…" : v; };
  function describe(a, el) {
    const what = short(el ? (labelFor(el) || el.getAttribute("aria-label") || el.innerText || "") : "").replace(/\s*\*\s*$/, "");
    if (a.type === "fill") return `Typing ${what ? `"${short(a.value)}" in ${what}` : short(a.value)}`;
    if (a.type === "select") return `Choosing "${short(a.value)}"${what ? ` for ${what}` : ""}`;
    if (a.type === "check") return `Ticking ${what || "an option"}`;
    if (a.type === "uncheck") return `Unticking ${what || "an option"}`;
    if (a.type === "upload") return "Attaching your resume";
    if (a.type === "click") return a.final_submit ? `Submitting: ${what || "Submit"}` : `Clicking ${what || "a button"}`;
    if (a.type === "press") return `Pressing ${a.value || "Enter"}`;
    return "Waiting for the page";
  }

  async function act(actions, resumeB64, showCursor) {
    const results = [];
    Cursor.enable(showCursor);
    for (const a of actions) {
      const el = a.id ? document.querySelector(`[data-aa="${a.id}"]`) : null;
      try {
        if (showCursor !== false) {
          const target = el && !vis(el) ? (styledBox(el) || el.closest("label") || el.parentElement) : el;
          await Cursor.to(target, describe(a, el));
          if (["click", "check", "uncheck", "select"].includes(a.type)) Cursor.click();
        }
        if (a.type === "wait") { await sleep(2000); }
        else if (a.type === "press") {
          const t = document.activeElement || document.body;
          for (const ev of ["keydown", "keypress", "keyup"]) t.dispatchEvent(new KeyboardEvent(ev, {key: a.value || "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true}));
        } else if (!el) { throw new Error(`element ${a.id} is gone`); }
        else if (a.type === "upload") {
          const bin = Uint8Array.from(atob(resumeB64), c => c.charCodeAt(0));
          const file = new File([bin], "Kishorekumar_Vishwanathan_Resume.pdf", {type: "application/pdf"});
          const dt = new DataTransfer(); dt.items.add(file); el.files = dt.files;
          el.dispatchEvent(new Event("input", {bubbles: true})); el.dispatchEvent(new Event("change", {bubbles: true}));
          await sleep(2500);
        } else if (a.type === "fill" || a.type === "select") {
          const v = String(a.value ?? "");
          if (el.isContentEditable && !["INPUT", "TEXTAREA"].includes(el.tagName)) {
            el.focus(); document.execCommand("selectAll", false); document.execCommand("insertText", false, v);
          } else if (["listbox", "combobox"].includes(el.getAttribute("role")) && el.tagName !== "INPUT") {
            el.scrollIntoView({block: "center"}); el.click(); await sleep(700);
            const pool = [...document.querySelectorAll('[role="option"]')].filter(o => vis(o) && clean(o.getAttribute("data-value") || o.innerText));
            const texts = pool.map(o => clean(o.getAttribute("data-value") || o.innerText));
            const pick = bestText(v, texts, labelFor(el));
            const opt = pool[texts.indexOf(pick)];
            if (!opt) { document.body.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true})); throw new Error(`no option like '${v}'`); }
            opt.click(); await sleep(400);
          } else if (el.tagName === "SELECT") {
            const texts = [...el.options].map(optText), lv = clean(v).toLowerCase();
            const same = o => [optText(o), o.text, o.value, o.title].some(t => clean(t).toLowerCase() === lv);
            let opt = [...el.options].find(same);       // exact text / value / country name first ("+91" is not "+191")
            const pick = opt ? optText(opt) : bestText(v, texts.filter(Boolean), labelFor(el));
            opt = opt || [...el.options].find(o => optText(o) === pick);
            if (!opt) throw new Error(`no option like '${v}'`);
            el.value = opt.value; opt.selected = true;
            el.dispatchEvent(new Event("input", {bubbles: true})); el.dispatchEvent(new Event("change", {bubbles: true}));
            await sleep(150);
            const box = styledBox(el);           // select2 & co. redraw from the change event; check it took
            if (box && !clean(box.innerText).includes(clean(opt.text)) && clean(opt.text)) {
              box.querySelector('[role="combobox"], .select2-selection, button, .chosen-single, .nice-select')?.click?.(); await sleep(500);
              const items = [...document.querySelectorAll('.select2-results__option, .chosen-results li, .dropdown-menu li a, .nice-select .option, [role="option"]')].filter(vis);
              const hit = items.find(i => clean(i.innerText) === clean(opt.text) || clean(i.innerText) === pick);
              if (hit) { hit.dispatchEvent(new MouseEvent("mouseup", {bubbles: true})); hit.click(); await sleep(300); }
              else document.body.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
            }
          } else if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete")) {
            el.focus(); setNative(el, v); await sleep(1300);
            const opts = [...document.querySelectorAll('[role="option"], [role="listbox"] li')].filter(vis);
            if (opts.length) { const pick = bestText(v, opts.map(o => clean(o.innerText)), labelFor(el));
              (opts.find(o => clean(o.innerText) === pick) || opts[0]).click(); }
            else el.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", keyCode: 13, bubbles: true}));
          } else { el.focus(); setNative(el, v); el.dispatchEvent(new Event("blur", {bubbles: true})); }
        } else if ((a.type === "check" || a.type === "uncheck") && el.getAttribute("aria-checked") !== null && el.tagName !== "INPUT") {
          const want = a.type === "check";
          if ((el.getAttribute("aria-checked") === "true") !== want) { el.scrollIntoView({block: "center"}); el.click(); await sleep(200); }
        } else if (a.type === "check" || a.type === "uncheck") {
          const want = a.type === "check";
          if (el.checked !== want) (el.closest("label") && !vis(el) ? el.closest("label") : el).click();
        } else if (a.type === "click") {
          if (el.disabled || el.getAttribute("aria-disabled") === "true") throw new Error("button is disabled (a required field is probably empty)");
          el.scrollIntoView({block: "center"}); await sleep(250); el.click();
        } else throw new Error(`unknown action ${a.type}`);
        results.push({id: a.id, type: a.type, ok: true});
      } catch (e) { results.push({id: a.id, type: a.type, ok: false, error: String(e.message || e).slice(0, 150)});
        if (a.type === "click") break; }
      await sleep(250 + Math.random() * 450);
    }
    Cursor.idle();
    return results;
  }

  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (msg.cmd === "observe") { try { reply({ok: true, obs: observe()}); } catch (e) { reply({ok: false, error: String(e)}); } return; }
    if (msg.cmd === "status") { if (msg.cursor !== false) Cursor.status(msg.text || "working"); reply({ok: true}); return; }
    if (msg.cmd === "act") { act(msg.actions || [], msg.resume, msg.cursor).then(r => reply({ok: true, results: r})).catch(e => reply({ok: false, error: String(e)})); return true; }
    if (msg.cmd === "ping") { reply({ok: true}); return; }
  });
})();
