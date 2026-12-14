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
  const BUTTONISH = /^(attach|upload|upload file|browse|choose( a)? file|dropbox|google drive|enter manually|select file|add file)\b/i;
  function fileLabel(el) {
    let g = el;
    for (let i = 0; i < 7 && g; i++) {
      g = g.parentElement;
      const lab = g && [...g.querySelectorAll("label, legend, [class*='label' i], h3, h4, h5")].map(x => clean(x.innerText))
        .find(t => t && !BUTTONISH.test(t) && t.length < 200);
      if (lab) return lab;
    }
    return (el.name || el.id || "").replace(/[_\-\[\]]+/g, " ");
  }
  function labelFor(el) {
    if (el.type === "file") { const f = fileLabel(el); if (f) return clean(f).slice(0, 250); }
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

  /* ---------------------------------------------------------------- working alongside you
     You can type into the agent's page at any time. Real keystrokes/clicks from you (isTrusted) mark that field as yours:
     the agent never changes it, waits while you're typing, and carries on from where you left off. Moving the mouse,
     scrolling or switching tabs changes nothing: the agent keeps working. */
  const HUMAN = {typedAt: 0, focusEl: null, clicks: []};
  document.addEventListener("click", e => {          // your click path: the button labels you press, in order (learned per site)
    if (!e.isTrusted) return;
    const b = e.target && e.target.closest && e.target.closest('button, a, [role="button"], input[type="submit"], [class*="chip" i]');
    const t = b && clean(b.innerText || b.value || b.getAttribute("aria-label") || "").slice(0, 40);
    if (t && HUMAN.clicks[HUMAN.clicks.length - 1] !== t) HUMAN.clicks.push(t);
  }, true);
  const ownField = el => el && el.matches && el.matches("input, textarea, select, [contenteditable=''], [contenteditable='true'], [role='combobox'], [role='textbox']");
["pointerdown", "mousedown", "keydown", "touchstart"].forEach(t => document.addEventListener(t, e => { if (e.isTrusted) HUMAN.pressAt = Date.now(); }, true));
  const markHuman = e => {
    if (!e.isTrusted) return;                       // the agent's own events are not trusted events: only yours count
    // ...but a box the agent ticks reports its "input"/"change" as trusted too: those count only right after YOUR press
    if ((e.type === "input" || e.type === "change") && Date.now() - (HUMAN.pressAt || 0) > 1500) return;
    const el = e.target && e.target.closest ? (e.target.closest("input, textarea, select, [contenteditable], [role='combobox'], [role='textbox'], [role='radio'], [role='checkbox'], label") || e.target) : null;
    if (!el) return;
    const ctl = el.tagName === "LABEL" ? (el.control || el.querySelector("input")) : el;
    if (ownField(ctl) || (ctl && /radio|checkbox/.test(ctl.type || ctl.getAttribute?.("role") || ""))) {
      ctl.dataset.aaHuman = "1";
      if (ctl.name && (ctl.type === "radio" || ctl.type === "checkbox"))
        document.querySelectorAll(`input[name="${CSS.escape(ctl.name)}"]`).forEach(x => x.dataset.aaHuman = "1");
    }
    if (e.type === "keydown" || e.type === "input" || e.type === "paste") HUMAN.typedAt = Date.now();
  };
  ["keydown", "input", "change", "paste", "mousedown"].forEach(t => document.addEventListener(t, markHuman, true));
  // el.focus() by the agent ALSO fires a trusted focusin in Chrome: a field is "yours" only right after YOUR click / key

  document.addEventListener("focusin", e => {
    if (e.isTrusted && ownField(e.target) && Date.now() - (HUMAN.pressAt || 0) < 1500) HUMAN.focusEl = e.target;
  }, true);
  document.addEventListener("focusout", e => { if (HUMAN.focusEl === e.target) HUMAN.focusEl = null; }, true);
  // YOU take over the moment you move the mouse, click, scroll or type on the agent's page; the agent stops at once,
  // watches (what you fill is kept and learned) and carries on ~8 s after you stop, or as soon as your mouse leaves the
  // page or you switch tabs. The agent's own events are never "trusted" by the browser, so they never count as you.
  // (Chrome also fires a "trusted" mousemove when the page scrolls under a still pointer, e.g. when the agent scrolls to
  // a field: those have no movement, and the pointer's screen position doesn't change, so they don't count as you)
  ["mousemove", "pointerdown", "mousedown", "wheel", "keydown", "touchstart"].forEach(t =>
    document.addEventListener(t, e => {
      if (!e.isTrusted) return;
      if (e.type === "mousemove") {
        const moved = (e.movementX || e.movementY) && (e.screenX !== HUMAN.sx || e.screenY !== HUMAN.sy);
        HUMAN.sx = e.screenX; HUMAN.sy = e.screenY;
        if (!moved) return;
      }
      HUMAN.activeAt = Date.now(); HUMAN.left = false;
    }, {capture: true, passive: true}));
  document.documentElement.addEventListener("mouseleave", () => { HUMAN.left = true; });
  document.addEventListener("visibilitychange", () => { if (document.hidden) HUMAN.left = true; });
  const humanTyping = () => Date.now() - HUMAN.typedAt < 3500 ||
    (!HUMAN.left && !document.hidden && Date.now() - (HUMAN.activeAt || 0) < 8000);
  async function waitForHuman(maxMs = 120000) {
    const t0 = Date.now();
    while (humanTyping() && Date.now() - t0 < maxMs) { Cursor.status("you're in control: the agent is watching and learning"); await sleep(500); }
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
      if (el.dataset.aaHuman) o.by_you = true;      // you filled / chose this one yourself: the agent leaves it as it is
      const nm = `${el.name || ""} ${el.id || ""}`;
      if (tag === "select" && /country.?code|dial.?code|isd|calling.?code|phone.?code/i.test(nm)) o.label = `Phone country code (${o.label})`;
      else if (tag === "select" && /currency/i.test(nm)) o.label = `Currency for: ${o.label}`;
      else if (tag === "input" && /phone|mobile/i.test(nm + " " + o.label)) {
        const row = el.closest(".row, .input-group, .form-group, div");
        if (row && row.querySelector('select[name*="ode" i], select[id*="ode" i], .iti__flag-container, .react-tel-input .flag-dropdown'))
          o.label = `${o.label} (number only: the country code has its own box)`;
      }
      if (el.maxLength > 0 && el.maxLength < 200 && tag === "input") o.maxlength = el.maxLength;
      // what the box accepts: numbers only? (type=number, inputmode, digit pattern, LinkedIn's "-numeric" boxes)
      if (tag === "input" && (type === "number" || /numeric|decimal/.test(el.inputMode || el.getAttribute("inputmode") || "")
          || /^\^?\[?\\d|^\[0-9/.test(el.getAttribute("pattern") || "") || /numeric/i.test(el.id || ""))) o.numeric = true;
      { // the error the site shows under THIS box ("Invalid input", "Enter a whole number")
        let msg = "";
        for (const id of (el.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean)) {
          const d = document.getElementById(id); if (d && vis(d)) msg += " " + clean(d.innerText);
        }
        if (!msg) {
          let box = el.parentElement;
          for (let i = 0; i < 4 && box && !msg; i++, box = box.parentElement) {
            if (box.querySelectorAll("input, select, textarea").length > 1) break;
            const er = box.querySelector('[class*="error" i], [class*="invalid" i], [role="alert"]');
            if (er && vis(er) && clean(er.innerText)) msg = clean(er.innerText);
          }
        }
        if (msg && (el.getAttribute("aria-invalid") === "true" || /invalid|enter|must|required|number|digit|between|format/i.test(msg)))
          o.error = msg.trim().slice(0, 120);
      }
      if (/\*\s*$/.test(o.label)) o.required = true;
      if (kind === "radio" || kind === "checkbox") { o.question = questionFor(el); o.checked = el.checked; }
      else if (kind === "file") { o.accept = el.accept || ""; o.has_file = !!(el.files && el.files.length); }
      else if (kind === "contenteditable") o.value = clean(el.innerText).slice(0, 80);
      else if (type === "password") {               // never read: only whether Edge (or you) filled it in
        let auto = false; try { auto = el.matches(":autofill") || el.matches(":-webkit-autofill"); } catch (e) { /* old browser */ }
        o.filled = !!el.value || auto;
      }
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
    // dropdowns built from a button or div that opens a list: Indeed "Select an option", MUI, Headless UI, Radix...
    const PLACEHOLDER = /^(select|select an? option|select one|choose|choose an? option|please select|--\s*select\s*--|pick one|select\.\.\.|-- please select --|none selected)$/i;
    scope.querySelectorAll('button[aria-haspopup="listbox"], [role="button"][aria-haspopup="listbox"], button[role="combobox"], ' +
                           'button[aria-haspopup="true"][aria-expanded], [role="button"][aria-haspopup="true"][aria-expanded], ' +
                           'button[aria-haspopup="dialog"][aria-expanded], button, [role="button"]').forEach(el => {
      if (els.length > 160 || el.hasAttribute("data-aa") || !vis(el) || el.closest("[data-aa]")) return;
      const txt = clean(el.innerText || el.getAttribute("aria-label") || "");
      const aria = el.matches('[aria-haspopup="listbox"], [role="combobox"], [aria-haspopup="true"][aria-expanded], [aria-haspopup="dialog"][aria-expanded]');
      if (!aria && !PLACEHOLDER.test(txt)) return;                     // a normal button
      const q = questionFor(el) || ariaGroupTitle(el) || labelFor(el);
      if (!q || q === txt) return;
      el.dataset.aaDropdown = "1";
      add(el, {kind: "select", custom: true, searchable: true, label: q, options: [],
        value: PLACEHOLDER.test(txt) ? "" : txt.slice(0, 80),
        required: el.getAttribute("aria-required") === "true" || /\*\s*$/.test(q) || /\*/.test(q)});
    });
    const FORWARD = /apply|next|continue|review|submit|proceed|send|save|register|start|done|close|dismiss|upload|attach|choose|select|yes|no\b/i;
    let nb = 0;
    // buttons: the Apply-type ones first, never the site's header / menus / footer (profile badge "2", bell, hamburger)
    const CTA = /^(apply|apply now|easy apply|quick apply|apply with [\w .]+|apply on [\w .]+|apply on company (site|website)|apply on employer site|i'?m interested|apply for (this )?(job|role|position|internship)|apply to [\w .&-]+|continue to apply|start (your )?application|submit( application)?|next|continue|review)$/i;
    const CHROME = 'header, nav, footer, [role="banner"], [role="navigation"], [role="contentinfo"], [class*="header" i]:not([class*="job" i]):not([class*="jd" i]), [class*="navbar" i], [class*="footer" i]';
    const cands = [];
    // chat-style apply flows (Naukri's chatbot): answer chips and the send arrow are plain clickable shapes, not buttons
    const CHIPS = '[class*="chip" i], [class*="sendMsg" i], [class*="send-msg" i], [class*="sendbtn" i], [class*="send-btn" i], ' +
                  '[class*="chatbot" i] [class*="radio" i] label, [class*="chatbot" i] [class*="option" i], [class*="chatbot" i] [class*="send" i]';
    scope.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"], a[href], [role="link"], ' + CHIPS).forEach(el => {
      if (!vis(el) || el.hasAttribute("data-aa")) return;
      let txt = clean(el.innerText || el.value || el.getAttribute("aria-label") || el.getAttribute("title") || "").slice(0, 80);
      if (!txt && el.matches('[class*="send" i]')) txt = "Send";             // the chat's send arrow (an icon)
      if (!txt || (/^\d{1,3}$/.test(txt) && !el.matches('[class*="chip" i]'))) return;   // notification counters are not buttons
      if (/^(cookies?( settings| preferences| policy)?|manage cookies|privacy( settings| policy| choices| centre| center)?|your privacy choices|do not sell.*|ad ?choices|terms( of (use|service))?|legal)$/i.test(txt)) return;  // never the cookie / privacy / terms footer links (SmartRecruiters etc.) — not the Apply button
      if (el.matches(CHIPS) && el.parentElement && el.parentElement.closest(CHIPS)) return;  // one chip, not its inner parts
      const isLink = el.tagName.toLowerCase() === "a" || el.getAttribute("role") === "link";
      if (isLink && scope === document.body && !FORWARD.test(txt)) return;
      const cta = CTA.test(txt);
      if (!cta && scope === document.body && el.closest(CHROME)) return;
      cands.push({el, txt, isLink, rank: cta ? 0 : FORWARD.test(txt) ? 1 : 2});
    });
    cands.sort((a, b) => a.rank - b.rank).slice(0, 45).forEach(c => {
      add(c.el, {kind: c.isLink ? "link" : "button", label: c.txt, disabled: !!(c.el.disabled || c.el.getAttribute("aria-disabled") === "true"),
                 ...(c.rank === 0 ? {cta: true} : {})});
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
      errors: [...new Set(errs)].slice(0, 8), elements: els, review, captcha: challengeVisible(), ats_frame: atsFrame,
      human_active: humanTyping(), human_fields: els.filter(e => e.by_you).length, human_clicks: HUMAN.clicks.splice(0)};
  }

  const press = (t, el, init = {}) => el.dispatchEvent(new (t.startsWith("key") ? KeyboardEvent : MouseEvent)(t, {bubbles: true, cancelable: true, button: 0, ...init}));
  const listFor = el => { const id = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
    const box = id && document.getElementById(id);
    const opts = [...(box || document).querySelectorAll('[role="option"], [role="listbox"] li, [class*="__option"], .pac-item, [class*="suggestion" i] li, [class*="autocomplete" i] li')].filter(vis);
    return opts.length || !box ? opts : [...document.querySelectorAll('[role="option"]')].filter(vis); };
  /* Any custom dropdown: a button/div that opens a list (MUI, Headless UI, Radix, Indeed "Select an option"), with
     or without its own search box, with long lists that only draw what's on screen (it scrolls or types to find the
     answer), and city/location suggestion boxes. Real press sequence (some sites open on pointer/mouse down, others
     on mouse up or click), then the best matching option, then a check that it took. */
  const OPT_SEL = '[role="option"], [role="menuitemradio"], [role="menuitem"], [role="treeitem"], .pac-item, [class*="__option"], ' +
                  '[class*="-option" i]:not([class*="options" i]), [data-option-index], [data-value][class*="item" i]';
  const pressAll = el => { const r = el.getBoundingClientRect(), o = {clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, pointerId: 1, isPrimary: true};
    try { el.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true, cancelable: true, ...o})); } catch (e) {}
    press("mousedown", el, o);
    try { el.dispatchEvent(new PointerEvent("pointerup", {bubbles: true, cancelable: true, ...o})); } catch (e) {}
    press("mouseup", el, o); press("click", el, o); };
  function popupOf(trigger) {
    const ids = [trigger.getAttribute("aria-controls"), trigger.getAttribute("aria-owns"),
                 trigger.querySelector?.("[aria-controls]")?.getAttribute("aria-controls")].filter(Boolean);
    for (const id of ids) { const p = document.getElementById(id); if (p && vis(p)) return p; }
    const boxes = [...document.querySelectorAll('[role="listbox"], [role="menu"], [role="dialog"], [role="tree"], .pac-container, ' +
                   '[class*="menu" i], [class*="dropdown" i], [class*="popover" i], [class*="popper" i], [class*="listbox" i]')]
      .filter(b => vis(b) && b !== trigger && !b.contains(trigger) && b.querySelector(OPT_SEL + ", li"));
    return boxes.length ? boxes[boxes.length - 1] : null;               // the newest one (portals are added at the end)
  }
  function optionsIn(box) {
    const scope = box || document;
    let opts = [...scope.querySelectorAll(OPT_SEL)].filter(o => vis(o) && clean(o.innerText || o.getAttribute("data-value")));
    if (!opts.length && box) opts = [...box.querySelectorAll("li")].filter(o => vis(o) && clean(o.innerText) && !o.querySelector("li"));
    return opts.filter(o => !o.querySelector(OPT_SEL));                  // leaves only, not wrappers
  }
  const optTextOf = o => clean(o.getAttribute("aria-label") || o.innerText || o.getAttribute("data-value") || "");
  function searchBoxIn(box, trigger) {
    const inBox = box && [...box.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"])')].find(vis);
    if (inBox) return inBox;
    const a = document.activeElement;
    if (a && a !== trigger && a.tagName === "INPUT" && vis(a) && !a.dataset.aa) return a;
    return [...document.querySelectorAll('input[type="search"], input[placeholder*="search" i], input[aria-label*="search" i]')]
      .find(i => vis(i) && !i.dataset.aa) || null;
  }
  async function typeInto(inp, v) {
    inp.focus(); setNative(inp, ""); await sleep(60);
    setNative(inp, v);
    try { inp.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "insertText", data: v})); } catch (e) {}
    const last = String(v).slice(-1) || "a";
    press("keydown", inp, {key: last}); press("keyup", inp, {key: last});
  }
  async function waitOptions(trigger, ms = 1800) {
    let box = null, opts = [];
    for (let t = 0; t < ms && !opts.length; t += 150) { await sleep(150); box = popupOf(trigger); opts = optionsIn(box); }
    return {box, opts};
  }
  function scrollerOf(box) {
    for (let n = box; n && n !== document.body; n = n.parentElement)
      if (n.scrollHeight > n.clientHeight + 20 && /auto|scroll/.test(getComputedStyle(n).overflowY)) return n;
    return box && box.querySelector("*") ? [...box.querySelectorAll("*")].find(n => n.scrollHeight > n.clientHeight + 20 &&
      /auto|scroll/.test(getComputedStyle(n).overflowY)) : null;
  }
  async function choose(o) {
    o.scrollIntoView({block: "nearest"});
    if (o.getAttribute("aria-disabled") === "true") throw new Error(`option '${optTextOf(o)}' is disabled`);
    pressAll(o); await sleep(250);
  }
  function tookValue(trigger, want) {
    const w = norm(want);
    const shown = norm((trigger.innerText || trigger.value || "") + " " + (trigger.getAttribute("aria-label") || ""));
    const field = trigger.closest("[class*='field' i], [class*='question' i], fieldset, .form-group, label, div");
    const hidden = field && [...field.querySelectorAll('input[type="hidden"], input[aria-hidden="true"], select')]
      .map(i => norm(i.value || "")).join(" ");
    return (w && (shown.includes(w) || (hidden || "").includes(w))) || trigger.getAttribute("aria-expanded") === "false" && !!w && shown.includes(w.split(" ")[0]);
  }
  async function dropdownPick(trigger, v, label) {
    trigger.scrollIntoView({block: "center"});
    if (trigger.getAttribute("aria-expanded") !== "true") { trigger.focus?.(); pressAll(trigger); }
    let {box, opts} = await waitOptions(trigger);
    if (!opts.length) {                                                   // some open on keyboard only
      press("keydown", trigger, {key: "ArrowDown", keyCode: 40}); press("keyup", trigger, {key: "ArrowDown", keyCode: 40});
      ({box, opts} = await waitOptions(trigger, 900));
    }
    if (!opts.length && !popupOf(trigger)) throw new Error("the dropdown did not open");
    let texts = opts.map(optTextOf), k = matchOption(v, texts, label);
    const search = k < 0 || opts.length > 25 ? searchBoxIn(box, trigger) : null;
    if (search) {                                                         // its own search box: type the answer
      await typeInto(search, v);
      for (let t = 0; t < 1800; t += 150) { await sleep(150); opts = optionsIn(popupOf(trigger) || box); texts = opts.map(optTextOf);
        k = matchOption(v, texts, label); if (k >= 0) break; }
    }
    if (k < 0 && box) {                                                   // long list that only draws what's on screen: scroll
      const sc = scrollerOf(box);
      for (let step = 0; sc && step < 60 && k < 0; step++) {
        const before = sc.scrollTop; sc.scrollTop += Math.max(120, sc.clientHeight * 0.8); sc.dispatchEvent(new Event("scroll"));
        await sleep(90); opts = optionsIn(popupOf(trigger) || box); texts = opts.map(optTextOf); k = matchOption(v, texts, label);
        if (sc.scrollTop === before) break;
      }
    }
    if (k < 0 && !search) {                                               // type-to-select lists (Radix, native-like)
      for (const ch of String(v).slice(0, 12)) { press("keydown", popupOf(trigger) || trigger, {key: ch}); await sleep(30); }
      await sleep(300); opts = optionsIn(popupOf(trigger) || box); texts = opts.map(optTextOf); k = matchOption(v, texts, label);
    }
    if (k < 0) {
      press("keydown", document.activeElement || trigger, {key: "Escape", keyCode: 27});
      throw new Error(`no option like '${v}' (options: ${texts.slice(0, 40).join(" | ")}${texts.length > 40 ? " ..." : ""})`);
    }
    const pick = opts[k], picked = texts[k];
    await choose(pick);
    if (!tookValue(trigger, picked) && popupOf(trigger)) {                // keyboard fallback: arrow to it, Enter
      const all = optionsIn(popupOf(trigger)); const idx = all.indexOf(pick);
      const tgt = searchBoxIn(popupOf(trigger), trigger) || trigger;
      for (let i = 0; i <= Math.max(0, idx); i++) { press("keydown", tgt, {key: "ArrowDown", keyCode: 40}); await sleep(15); }
      press("keydown", tgt, {key: "Enter", keyCode: 13}); press("keyup", tgt, {key: "Enter", keyCode: 13}); await sleep(250);
    }
    if (popupOf(trigger) && trigger.getAttribute("aria-expanded") === "true")
      press("keydown", document.activeElement || trigger, {key: "Escape", keyCode: 27});
    return picked;
  }
  async function typeahead(el, v) {
    const control = el.closest('[class*="control"], [class*="select__"], [class*="combobox" i]') || el.parentElement || el;
    el.scrollIntoView({block: "center"}); el.focus();
    press("mousedown", control); press("mouseup", control); press("click", el);     // opens on mouse-up in some sites
    setNative(el, ""); await sleep(150);
    setNative(el, v);
    const last = String(v).slice(-1) || "a";
    press("keydown", el, {key: last}); press("keyup", el, {key: last});            // ...and filters on key-up
    let opts = [];
    for (let i = 0; i < 12 && !opts.length; i++) { await sleep(150); opts = listFor(el); }
    if (!opts.length) {                                                          // last try: open with the arrow key
      press("keydown", el, {key: "ArrowDown", keyCode: 40}); press("keyup", el, {key: "ArrowDown", keyCode: 40});
      await sleep(500); opts = listFor(el);
    }
    const label = labelFor(el), place = /city|location|address|town|where.*(live|based)/i.test(label) && !/state|country/i.test(label);
    let texts = opts.map(o => clean(o.innerText));
    let k = opts.length ? matchOption(v, texts, label) : -1;
    if (k < 0 && place && opts.length) k = 0;                                      // a place search: first suggestion
    if (k < 0 && !place) {
      // typing filtered the list to nothing useful ("India" in a list of US states): clear the search, open the FULL
      // list, read all of it (scrolling long lists) and pick the option that MEANS the answer ("Not in United States")
      setNative(el, ""); await sleep(200);
      press("keydown", el, {key: "ArrowDown", keyCode: 40}); press("keyup", el, {key: "ArrowDown", keyCode: 40});
      press("mousedown", control); press("mouseup", control);
      for (let i = 0; i < 10 && !(opts = listFor(el)).length; i++) await sleep(150);
      const seen = new Map(); opts.forEach(o => seen.set(clean(o.innerText), o));
      const box = opts[0] && (opts[0].closest('[role="listbox"], [class*="menu" i]') || opts[0].parentElement);
      const sc = box && scrollerOf(box);
      for (let step = 0; sc && step < 40; step++) {
        const before = sc.scrollTop; sc.scrollTop += Math.max(120, sc.clientHeight * 0.8); sc.dispatchEvent(new Event("scroll"));
        await sleep(80); listFor(el).forEach(o => seen.set(clean(o.innerText), o));
        if (sc.scrollTop === before) break;
      }
      texts = [...seen.keys()];
      k = matchOption(v, texts, label);
      if (k >= 0) {
        let target = seen.get(texts[k]);
        if (!target.isConnected) target = listFor(el).find(o => clean(o.innerText) === texts[k]);
        if (!target) {                                                            // scrolled out of a virtual list: type its own text
          setNative(el, texts[k]); press("keyup", el, {key: "a"}); await sleep(400);
          target = listFor(el).find(o => clean(o.innerText) === texts[k]);
        }
        if (target) { await choose(target); return texts[k]; }
      }
    }
    if (!opts.length && place) { press("keydown", el, {key: "Enter", keyCode: 13}); press("keyup", el, {key: "Enter", keyCode: 13}); return; }
    if (k < 0) {
      setNative(el, ""); press("keydown", el, {key: "Escape", keyCode: 27});
      throw new Error(`no option like '${v}' (options: ${texts.slice(0, 40).join(" | ")}${texts.length > 40 ? " ..." : ""})`);
    }
    await choose(opts[k]);
    return texts[k];
  }
  function setNative(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    setter.call(el, value);
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
  }
  /* Which option is the answer? Exact text first ("India"), then an option that starts with it ("India +91",
     "India (IN)"), then one containing it as whole words, then numbers ("3.6" lakhs -> "3 Lakhs" / "3-4 Lakhs",
     "0" years -> "0 years" / "Fresher"), then the best word overlap. Returns -1 when nothing really matches. */
  const norm = t => clean(t).toLowerCase().replace(/\s*\(?\+\d[\d\- ]*\)?\s*$/, "").replace(/[\u2019']/g, "'").trim();
  const esc = w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function matchOption(value, texts, label) {
    const v = norm(value); if (!v) return -1;
    const T = texts.map(norm);
    let i = T.findIndex(t => t === v); if (i >= 0) return i;
    const geo = /city|location|country|address|based|resid|nation/i.test(label || "");
    const starts = T.map((t, k) => new RegExp(`^${esc(v)}\\b`).test(t) ? k : -1).filter(k => k >= 0);
    const home = ks => ks.sort((a, b) => (/\bindia\b/.test(T[b]) - /\bindia\b/.test(T[a])) || T[a].length - T[b].length)[0];
    if (starts.length) return home(starts);             // several "Pune ..." places: the one in India first
    const inside = T.map((t, k) => new RegExp(`\\b${esc(v)}\\b`).test(t) ? k : -1).filter(k => k >= 0)
      .filter(k => !(geo && v === "india" && /indian ocean/.test(T[k])));
    if (inside.length) return home(inside);
    const num = parseFloat(String(value).replace(/,/g, "").match(/-?\d+(\.\d+)?/)?.[0]);
    if (!isNaN(num) && /^[\d.,\s]*(lpa|lakhs?|years?|yrs?|months?|days?|%|k)?[\s\w]*$/i.test(String(value).trim())) {
      if (num === 0) { const f = T.findIndex(t => /\bfresher\b|no experience|^0\b|^none\b/.test(t)); if (f >= 0) return f; }
      // buckets: "3-5 Lakhs" contains 3.6; a single number ("3 Lakhs", "1 year") is the bucket that starts there, so take
      // the largest start that is not above the answer (3.6 -> "3 Lakhs", 1.5 years -> "1 year"); else the smallest above
      const nums = T.map(t => (t.replace(/,/g, "").match(/\d+(\.\d+)?/g) || []).map(Number));
      let k = nums.findIndex(ns => ns.length > 1 && num >= ns[0] && num <= ns[1]);
      if (k < 0) {
        let lowK = -1, lowV = -Infinity, upK = -1, upV = Infinity;
        nums.forEach((ns, j) => { if (!ns.length) return; const lo = ns[0];
          if (lo <= num && lo > lowV) { lowV = lo; lowK = j; } if (lo > num && lo < upV) { upV = lo; upK = j; } });
        k = lowK >= 0 && num - lowV < Math.max(2, num * 0.5) ? lowK : (upK >= 0 && upV - num < Math.max(2, num * 0.5) ? upK : -1);
      }
      if (k >= 0) return k;
    }
    // the answer is "I'm outside that country" (India, outside US, other...): the option that says so
    if (/\b(india|outside|other|international|non[- ]?us|not in|none)\b/.test(v) || (geo && v.length > 2)) {
      const out = T.findIndex(t => /\b(not (in|located in|based in|residing in|a resident)|outside|non[- ]?(us|u\.s\.|resident)|international|i do not (live|reside)|other( country| location)?$|none of (the|these) above|n\/a|not applicable)\b/.test(t));
      if (out >= 0 && !T.some(t => t === v)) return out;
    }
    const words = v.split(/[^a-z0-9+]+/).filter(w => w.length > 1);
    if (!words.length) return -1;
    const score = t => words.filter(w => new RegExp(`\\b${esc(w)}\\b`, "i").test(t)).length;
    let top = -1, topS = 0;
    T.forEach((t, k) => { const s = score(t); if (s > topS || (s === topS && s > 0 && t.length < T[top].length)) { top = k; topS = s; } });
    return topS >= Math.ceil(words.length / 2) ? top : -1;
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
        .p{position:fixed;left:0;top:0;width:26px;height:26px;transition:transform .18s cubic-bezier(.22,.8,.3,1);will-change:transform;filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}
        .t{position:fixed;left:0;top:0;transition:transform .18s cubic-bezier(.22,.8,.3,1);font:600 12px/1.2 system-ui,Segoe UI,sans-serif;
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
        if (r0.top < 60 || r0.bottom > innerHeight - 60) { el.scrollIntoView({block: "center"}); await sleep(60); }
        const r = el.getBoundingClientRect();
        x = Math.max(4, Math.min(innerWidth - 30, r.left + Math.min(r.width * 0.5, 60)));
        y = Math.max(4, Math.min(innerHeight - 30, r.top + r.height * 0.55));
        Object.assign(ring.style, {left: `${r.left - 4}px`, top: `${r.top - 4}px`, width: `${r.width + 8}px`, height: `${r.height + 8}px`, opacity: "1"});
      }
      if (text) { tag.textContent = text; chip.textContent = `AutoApply agent · ${text}`; }
      place(); await sleep(190);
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
      if (humanTyping()) {                         // you took over mid-way: stop here, the rest waits for you
        actions.slice(actions.indexOf(a)).forEach(x => results.push({id: x.id, ok: true, kept: "paused: you took over"}));
        Cursor.status("you're in control: the agent is watching and learning");
        break;
      }
      const el = a.id ? document.querySelector(`[data-aa="${a.id}"]`) : null;
      if (el && el.dataset.aaHuman && ["fill", "select", "check", "uncheck"].includes(a.type)) {
        const filled = el.type === "checkbox" || el.type === "radio" ? true : !!clean(el.tagName === "SELECT" ? (el.selectedOptions[0] || {}).text || "" : el.value || el.innerText || "");
        if (filled) { results.push({id: a.id, ok: true, kept: "filled by you: left as it is"}); continue; }
      }
      if (el && HUMAN.focusEl === el && a.type === "fill") { results.push({id: a.id, ok: true, kept: "you are in this field"}); continue; }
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
          // your resume, or a document you uploaded in the dashboard / the cover letter written for this job
          const bin = Uint8Array.from(atob(a.b64 || resumeB64), c => c.charCodeAt(0));
          const file = a.b64 ? new File([bin], a.name || "document.pdf", {type: a.mime || "application/octet-stream"})
                             : new File([bin], "Kishorekumar_Vishwanathan_Resume.pdf", {type: "application/pdf"});
          const dt = new DataTransfer(); dt.items.add(file); el.files = dt.files;
          el.dispatchEvent(new Event("input", {bubbles: true})); el.dispatchEvent(new Event("change", {bubbles: true}));
          await sleep(2500);
        } else if (a.type === "fill" || a.type === "select") {
          const v = String(a.value ?? "");
          if (el.isContentEditable && !["INPUT", "TEXTAREA"].includes(el.tagName)) {
            el.focus(); document.execCommand("selectAll", false); document.execCommand("insertText", false, v);
          } else if (el.tagName !== "INPUT" && el.tagName !== "SELECT" && el.tagName !== "TEXTAREA" &&
                     (["listbox", "combobox"].includes(el.getAttribute("role")) || el.dataset.aaDropdown)) {
            const got = await dropdownPick(el, v, labelFor(el) + " " + (questionFor(el) || ""));
            results.push({id: a.id, ok: true, chose: got}); continue;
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
              const t = box.querySelector('[role="combobox"], .select2-selection, button, .chosen-single, .nice-select') || box;
              try { await dropdownPick(t, clean(opt.text), labelFor(el)); } catch (e) { /* the real <select> is set anyway */ }
            }
          } else if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete")) {
            await typeahead(el, v);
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
      await sleep(80 + Math.random() * 140);
    }
    Cursor.idle();
    return results;
  }

  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (msg.cmd === "observe") { try { reply({ok: true, obs: observe()}); } catch (e) { reply({ok: false, error: String(e)}); } return; }
    if (msg.cmd === "settle") {          // resolve once the page has stopped changing for 350 ms (or after max)
      const max = msg.max || 1500, t0 = Date.now(); let last = Date.now();
      const mo = new MutationObserver(() => { last = Date.now(); });
      mo.observe(document.documentElement, {childList: true, subtree: true, attributes: true, characterData: true});
      const iv = setInterval(() => { if (Date.now() - last > 350 || Date.now() - t0 > max) { clearInterval(iv); mo.disconnect(); reply({ok: true}); } }, 80);
      return true;
    }
    if (msg.cmd === "status") { if (msg.cursor !== false) Cursor.status(msg.text || "working"); reply({ok: true}); return; }
    if (msg.cmd === "act") { act(msg.actions || [], msg.resume, msg.cursor).then(r => reply({ok: true, results: r})).catch(e => reply({ok: false, error: String(e)})); return true; }
    if (msg.cmd === "ping") { reply({ok: true}); return; }
  });
})();
