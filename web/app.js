/* page registry: declared first so any section of this file can add a page */
const PAGES = {};
const AFTER = {};

/* AutoApply portal: plain JavaScript, no build step. Talks to the local engine at /api/* */
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const safeUrl = u => /^https?:\/\//i.test(u || "") ? esc(u) : "#";
const when = ts => ts ? new Date(ts).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "";
const ago = ts => { if (!ts) return ""; const s = (Date.now() - new Date(ts)) / 1000;
  return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : when(ts); };

async function api(path, body) {
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const r = await fetch(path, opt);
  let data = null; try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error((data && data.error) || `${r.status} ${r.statusText}`);
  return data;
}
function toast(msg, bad = false) {
  const t = document.createElement("div"); t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg;
  $("#toasts").appendChild(t); setTimeout(() => t.remove(), 4200);
}
function toastLong(msg, bad = false) {          // stays up longer: what Fix did, and what's left for you
  const t = document.createElement("div"); t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg;
  $("#toasts").appendChild(t); setTimeout(() => t.remove(), bad ? 20000 : 9000);
}
async function act(path, body, okMsg) {
  try { const r = await api(path, body || {}); if (okMsg) toast(okMsg);
    const t = r && (r.task || (r.id && r.status ? r : null)); if (t && t.id) watching.add(t.id);
    refresh(); return r; }
  catch (e) { toast(e.message, true); }
}

/* ------------------------------------------------------------------ labels */
const STATUS = {
  awaiting_approval: ["Needs approval", "warn"], approved: ["Queued", "brand"], applied: ["Applied", "info"],
  needs_you: ["Needs you", "warn"], skipped: ["Skipped", ""], failed: ["Failed", "bad"],
  acknowledged: ["Received", "info"], assessment: ["Assessment", "brand"], interview: ["Interview", "good"],
  offer: ["Offer", "good"], rejected: ["Rejected", "bad"],
};
const ACC = {
  connected: ["Connected", "good"], expired: ["Logged out: reconnect", "bad"], not_connected: ["Not connected", ""],
  connecting: ["Waiting for you to sign in", "warn"], checking: ["Checking...", "info"], error: ["Error", "bad"],
  setup_needed: ["One-time setup needed", ""], unconfirmed: ["Not confirmed yet", "warn"],
};
const SITE_COLORS = {linkedin: "#0a66c2", naukri: "#4a90e2", internshala: "#00a5ec", wellfound: "#111", unstop: "#1c4980",
  cutshort: "#0b8457", gmail: "#d93025", greenhouse: "#24a47f", lever: "#3f3f46", ashby: "#5b5bd6"};
const chip = (map, k) => { const [l, c] = map[k] || [k, ""]; return `<span class="chip ${c}">${esc(l)}</span>`; };
const scoreTag = s => s == null ? "" : `<span class="score ${s >= 80 ? "hi" : s < 65 ? "lo" : ""}">${esc(s)}</span>`;
const siteName = s => (OV && OV.sources && OV.sources[s] ? OV.sources[s].name.replace(/ \(.*\)$/, "") : null) || ({linkedin: "LinkedIn", naukri: "Naukri", internshala: "Internshala", wellfound: "Wellfound", unstop: "Unstop",
  cutshort: "Cutshort", greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", other: "company site", indeed: "Indeed",
  google: "Google Jobs", career_page: "Career page", your_link: "Your link", workable: "Workable", smartrecruiters: "SmartRecruiters",
  workday: "Workday"}[s] || s);

/* where the job is posted: the board listing and/or the employer's own page */
const host = u => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return ""; } };
const BOARD_HOSTS = {"linkedin.com": "LinkedIn", "naukri.com": "Naukri", "indeed.com": "Indeed", "in.indeed.com": "Indeed",
  "internshala.com": "Internshala", "wellfound.com": "Wellfound", "unstop.com": "Unstop", "cutshort.io": "Cutshort",
  "glassdoor.com": "Glassdoor", "glassdoor.co.in": "Glassdoor", "google.com": "Google Jobs", "ziprecruiter.com": "ZipRecruiter"};
const ATS_NAMES = [[/greenhouse\.io$/, "Greenhouse"], [/lever\.co$/, "Lever"], [/ashbyhq\.com$/, "Ashby"], [/workable\.com$/, "Workable"],
  [/smartrecruiters\.com$/, "SmartRecruiters"], [/myworkdayjobs\.com$/, "Workday"], [/keka\.com$/, "Keka"], [/zohorecruit/, "Zoho Recruit"],
  [/darwinbox/, "Darwinbox"], [/freshteam/, "Freshteam"], [/recruitee\.com$/, "Recruitee"], [/teamtailor\.com$/, "Teamtailor"],
  [/bamboohr\.com$/, "BambooHR"], [/breezy\.hr$/, "Breezy"], [/jobvite\.com$/, "Jobvite"], [/applytojob\.com$/, "JazzHR"]];
function placeName(u, company) {
  const h = host(u); if (!h) return "";
  for (const [k, v] of Object.entries(BOARD_HOSTS)) if (h === k || h.endsWith("." + k)) return v;
  for (const v of Object.values((OV && OV.sources) || {}))
    if (v.kind !== "ats") { try { if (new RegExp(v.host, "i").test(h)) return v.name.replace(/ \(.*\)$/, ""); } catch (e) {} }
  const who = company ? `${company}'s` : "the company's";
  const ats = ATS_NAMES.find(([re]) => re.test(h));
  return ats ? `${who} official job board (${ats[1]})` : `${who} careers site`;
}
function viewLinks(j) {
  const out = [], seen = new Set();
  if (/^https?:\/\//i.test(j.careers_url || "")) {
    seen.add(host(j.careers_url) + new URL(j.careers_url).pathname);
    out.push(`<a href="${safeUrl(j.careers_url)}" target="_blank" rel="noopener" title="${esc(j.careers_url)}"><b>View on ${esc(j.company)} careers ↗</b></a>`);
  }
  for (const u of [j.url, j.apply_url]) {
    if (!/^https?:\/\//i.test(u || "") || seen.has(host(u) + new URL(u).pathname)) continue;
    seen.add(host(u) + new URL(u).pathname);
    const ats = ATS_NAMES.find(([re]) => re.test(host(u)));
    out.push(`<a href="${safeUrl(u)}" target="_blank" rel="noopener" title="${esc(u)}">${ats ? `Apply on official job board (${ats[1]})` : `View on ${esc(placeName(u, j.company))}`} ↗</a>`);
  }
  return out.join(" · ");
}

/* ------------------------------------------------------------------ state + polling */
let OV = null, route = "jobs", logN = 0, LOGS = [], pageTimer = null;
const filters = {apps: {status: "", q: "", site: ""}, jobs: {view: "next", q: "", source: "", remote: ""}, queue: "approve"};

async function loadOverview() {
  try {
    OV = await api("/api/overview");
    $("#b-queue").textContent = (OV.counts.awaiting_approval || 0) + (OV.counts.needs_you || 0) || "";
    $("#b-questions").textContent = OV.questions_pending || "";
    $("#b-keys").textContent = (OV.keys && (OV.keys.low.length ? "!" : OV.keys.unseen)) || "";
    const okAcc = OV.accounts.filter(a => a.status === "connected").length;
    $("#b-accounts").textContent = `${okAcc}/${OV.accounts.length}`;
    $("#b-replies").textContent = (OV.replies.interview || 0) + (OV.replies.offer || 0) || "";
    paintSuper();
    $("#b-jobs").textContent = OV.jobs.matches || "";   // same number as "Matches for you"
    $("#b-sent").textContent = OV.ramp.applied_today || "";
    captchaAlert(); keyAlert(); blockersBar(); askPopup(); paintTasks();
    $("#dry-pill").hidden = !OV.settings.dry_run;
    $("#side-foot").innerHTML = `Day ${OV.ramp.day} of warm-up<br>${OV.ramp.applied_today}/${OV.ramp.target} applied today<br>` +
      `<span style="color:${OV.bot_on ? "#4ade80" : "#fbbf24"}">● ${OV.bot_on ? "today's batch running" : "not running"}</span>` +
      (OV.searching.length ? `<br><span style="color:#8ab4ff">● searching for jobs...</span>` : "");
  } catch (e) { $("#side-foot").innerHTML = `<span style="color:#ff9b93">Engine not reachable. Is start.bat running?</span>`; }
}
async function loadLogs() {
  try {
    const rows = await api(`/api/logs?since=${logN}`);
    if (rows.length) { logN = rows[rows.length - 1].n; LOGS = LOGS.concat(rows).slice(-400); paintConsole(); }
  } catch (e) { /* engine down: overview shows it */ }
}
function paintConsole() {
  const el = $("#console"); if (!el) return;
  const stick = el.scrollTop + el.clientHeight >= el.scrollHeight - 20;
  el.innerHTML = LOGS.slice(-200).map(l => `<div class="${l.level === "error" ? "e" : ""}"><span class="tm">${esc(l.t)}</span> ` +
    `${l.task ? `<span class="tk">[${esc(l.task)}]</span> ` : ""}${esc(l.msg)}</div>`).join("") || `<span class="tm">Waiting for activity...</span>`;
  if (stick) el.scrollTop = el.scrollHeight;
}
async function refresh() { await loadOverview(); render(true); }

const TASK_LABEL = n => ({recover_links: "Finding the real pages of jobs that had a hidden Google link", grow_directory: "Finding more companies worldwide", ext: "Applying in your browser", search: "Searching for jobs worldwide", discover: "Searching for jobs", career_pages: "Scanning followed career pages",
  portals: "Searching Internshala, Wellfound, Unstop, Cutshort", score: "Scoring jobs against your resume", apply: "Applying to queued jobs",
  inbox: "Checking your inbox", check_accounts: "Checking portal logins", "update-profile": "Reading your new resume",
  "connect-all": "Waiting for you to sign in (Chrome window)"}[n] || (n.startsWith("apply-") ? "Applying to a job" :
  n.startsWith("connect-") ? `Waiting for you to sign in to ${n.slice(8)}` : n.startsWith("check-") ? `Checking ${n.slice(6)} login` : n));
const OUTCOME = {applied: ["Sent", "ok"], needs_you: ["Needs you", "bad"], skipped: ["Not going ahead", ""], approved: ["Retry later", "bad"]};
const ROLE_INFO = {Prepper: "reads the job, checks the fit, writes the cover note", Filler: "fills standard fields instantly",
  Writer: "answers the real questions (AI)", Reviewer: "checks nothing required is empty before Submit",
  Tracker: "confirms it went through"};
function roleChips(roles) {
  roles = roles || {};
  return `<div class="roles">${Object.keys(ROLE_INFO).map(n => `<div class="role ${roles[n] ? "on" : ""}" title="${esc(ROLE_INFO[n])}">
    <b>${n}</b><span>${esc(roles[n] || ROLE_INFO[n])}</span></div>`).join("")}</div>`;
}
function paintLive() {
  const x = OV.extension, el = $("#live");
  if (!x || x.mode !== "extension" || route === "admin" || (route === "jobs" && filters.jobs.view === "next")) { el.hidden = true; return; }
  el.hidden = false;
  const c = x.current, t = x.today, q = x.questions;
  const recent = (x.recent || []).slice(0, 4).map(r => `<span class="pill ${(OUTCOME[r.status] || [])[1] || ""}" title="${esc(r.note)}">
    ${esc((OUTCOME[r.status] || [r.status])[0])}: ${esc(r.company)} · ${Math.round(r.secs / 60) || "<1"} min</span>`).join("");
  const meta = `<div class="meta"><span class="pill">Today: <b>${t.sent}</b> of ${t.target} sent</span>
    <span class="pill">${x.queued} in line</span>
    ${q.waiting ? `<a class="pill bad" href="#/questions">${q.waiting} question${q.waiting > 1 ? "s" : ""} need your answer</a>` : ""}
    ${q.drafted ? `<a class="pill" href="#/questions">${q.drafted} answer${q.drafted > 1 ? "s" : ""} drafted from your resume: check</a>` : ""}
    ${recent}</div>`;
  const b = x.batch;
  const batch = b ? `<div class="batch"><div class="row"><b class="grow">Today's batch: ${b.sent} of ${b.target} sent</b>
      <span class="small muted">${b.left ? `${b.left} to go${b.eta_min ? ` · about ${b.eta_min < 60 ? b.eta_min + " min" : Math.floor(b.eta_min / 60) + " h " + (b.eta_min % 60) + " min"} left` : ""}${b.per_hour ? ` · ${b.per_hour} sent in the last hour` : ""}` : "done for today"}</span></div>
      <div class="bar big"><i style="width:${Math.min(100, Math.round(100 * b.sent / Math.max(1, b.target)))}%"></i><span>${Math.min(100, Math.round(100 * b.sent / Math.max(1, b.target)))}%</span></div>
      ${b.short_of_jobs ? `<div class="small muted">${b.short_of_jobs} more matching jobs are needed: the search is finding them</div>` : ""}</div>` : "";
  const team = x.agents || [];
  if (team.length > 1) {                     // the team at work: one row per agent
    const size = (x.team && (x.team.careers + x.team.portal)) || team.length;
    el.innerHTML = `${batch}<div class="top"><span class="spin"></span><div class="grow"><div class="ttl">${team.length} of ${size} agents applying now</div>
      <div class="small muted">Careers-page agents work in parallel; the portal agent goes one at a time, paced like a person.</div></div></div>
      ${team.map(a => `<div class="agent-row"><div class="row wrap"><b class="grow">${esc(a.agent)} · ${esc(a.title)} · ${esc(a.company)}</b>
          <span class="small muted">${esc(a.host || "")} · page ${a.step} · ${a.filled} filled · ${Math.floor(a.secs / 60)}m ${String(a.secs % 60).padStart(2, "0")}s</span>
          <button class="btn sm ghost" data-watch="${a.app_id}" title="Bring this agent's tab to the front: you'll see its pointer moving">Watch</button>
          <button class="btn sm link" data-app="${a.app_id}/mark_applied">I applied</button><button class="btn sm link" data-app="${a.app_id}/skip">Remove</button></div>
        <div class="bar"><i style="width:${a.pct}%"></i></div>
        <div class="small ${a.waiting_for_you ? "" : "muted"}" style="${a.waiting_for_you ? "color:var(--warn);font-weight:600" : ""}">${a.pct}% · ${esc(a.stage || "")}
          ${a.log[0] ? ` · <span class="muted">${esc(a.log[0].text)}</span>` : ""}</div></div>`).join("")}${meta}`;
    return;
  }
  if (c) {
    const mins = Math.floor(c.secs / 60), secs = c.secs % 60;
    el.innerHTML = `${batch}<div class="top"><span class="spin"></span><div class="grow"><div class="ttl">Applying now: ${esc(c.title)} · ${esc(c.company)}</div>
      <div class="small muted">${esc(c.host || "")} · page ${c.step} · ${c.filled} answers filled · ${mins}m ${String(secs).padStart(2, "0")}s ·
        in a background tab of your Edge</div></div>
      <button class="btn sm" data-watch="${c.app_id}" title="Bring the agent's tab to the front: you'll see its pointer moving">Watch the agent</button>
      <a class="btn sm ghost" href="${safeUrl(c.url)}" target="_blank" rel="noopener">View posting ↗</a>
      <button class="btn sm ghost" data-app="${c.app_id}/mark_applied" title="Finish it yourself in the tab, then click: the agent moves to the next job">I applied myself, next job</button>
      <button class="btn sm link" data-app="${c.app_id}/skip">Remove</button>
      <button class="btn sm link" data-open="${c.app_id}">details</button></div>
      <div class="bar"><i style="width:${c.pct}%"></i></div>
      <div class="stage"><b>${c.pct}%</b> · ${esc(c.stage || "")}</div>
      ${roleChips(c.roles)}
      <ul class="log">${c.log.map(l => `<li><b>${esc(l.t)}</b>${esc(l.text)}</li>`).join("")}</ul>${meta}`;
  } else {
    const nx = (x.next || [])[0];
    el.innerHTML = `${batch}<div class="top"><div class="grow"><div class="ttl">Agent: ${esc(x.idle || "idle")}</div>
      ${nx ? `<div class="small muted">Up next: ${esc(nx.title)} · ${esc(nx.company)}${x.next.length > 1 ? ` · then ${x.next.slice(1).map(n => esc(n.company)).join(", ")}` : ""}</div>` : ""}</div></div>
      <div class="bar idle"><i style="width:${Math.min(100, Math.round(100 * t.sent / Math.max(1, t.target)))}%"></i></div>
      <div class="stage">Today's progress: ${t.sent} of ${t.target}</div>${meta}`;
  }
}
const watching = new Set();            // task ids you started: you get a message when they finish
function paintTasks() {
  const run = (OV.tasks || []).filter(t => t.status === "running"), bar = $("#taskbar");
  paintLive();
  bar.hidden = !run.length;
  bar.innerHTML = run.map(t => `<div class="tk"><span class="spin"></span><b>${esc(TASK_LABEL(t.name))}</b>
    <span class="p">${esc(t.progress || t.last || "please wait...")}</span><span class="spacer"></span>
    <span class="small muted">${esc(ago(t.started))}</span></div>`).join("");
  for (const t of OV.tasks || []) if (watching.has(t.id) && t.status !== "running") {
    watching.delete(t.id);
    if (t.status === "done") toast(`Done: ${TASK_LABEL(t.name)}${t.summary ? ` · ${t.summary}` : ""}`);
    else toast(`${TASK_LABEL(t.name)} failed: ${t.error || "see Settings > System check"}`, true);
    render(true);
  }
  $$("[data-run]").forEach(b => { const busy = run.some(t => t.name === b.dataset.run || (b.dataset.run === "apply_dry" && t.name === "apply"));
    if (busy && !b.dataset.label) { b.dataset.label = b.innerHTML; b.innerHTML = `<span class="spin"></span>Please wait...`; b.disabled = true; }
    if (!busy && b.dataset.label) { b.innerHTML = b.dataset.label; delete b.dataset.label; b.disabled = false; } });
}

/* ------------------------------------------------------------------ router */
const TITLES = {keys: "API keys", sites: "Job sites", jobs: "Jobs", tracker: "Sent tracker", overview: "Overview", accounts: "Accounts", queue: "Queue", applications: "Applications", questions: "Questions",
  careers: "Career pages", replies: "Replies", leads: "Hiring posts", settings: "Settings", admin: "Admin: the control room"};
function go() {
  route = (location.hash.replace(/^#\/?/, "") || "jobs").split("?")[0];
  if (!TITLES[route]) route = "jobs";
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.r === route));
  $("#page-title").textContent = TITLES[route];
  render(false);
}
window.addEventListener("hashchange", () => { closeDrawer(); if ((location.hash || "#/jobs").startsWith("#/jobs")) jobsFirstLoad = true; go(); });

/* ---- the agent asks YOU (question / CAPTCHA code): pop-up with an input box; your answer goes straight into the form */
const askDismissed = new Set(); let askShown = null;
function askPopup() {
  const asks = (OV && OV.asks) || [], el = $("#ask-wrap");
  const open = asks.filter(a => !askDismissed.has(a.id));
  const pill = $("#ask-pill");
  if (!pill || !el) return;
  pill.onclick = () => { askDismissed.clear(); askShown = null; askPopup(); };
  pill.hidden = !asks.length; pill.textContent = asks.length ? `${asks.length} answer${asks.length > 1 ? "s" : ""} needed` : "";
  if (!open.length) { el.hidden = true; askShown = null; return; }
  const a = open[0];
  if (askShown === a.id) {                  // already on screen: only refresh the countdown
    const c = $("#ask-left"); if (c) c.textContent = a.secs_left != null ? `The agent waits ${a.secs_left}s, then moves on (your answer still finishes it later).` : "The agent moved on; your answer still finishes this one.";
    return;
  }
  askShown = a.id;
  const title = {question: "The agent needs an answer", captcha_text: "Type the CAPTCHA code", captcha_widget: "A CAPTCHA needs you in the tab",
                 file: "This job wants a document"}[a.kind];
  el.hidden = false;
  $("#ask-inner").innerHTML = `<h2>${title}</h2>
    <div class="small muted">${esc(a.title)} · ${esc(a.company)}</div>
    ${a.note ? `<p class="small" style="margin:10px 0 0">${esc(a.note)}</p>` : ""}
    ${a.image ? `<img src="${a.image}" alt="CAPTCHA" style="margin-top:12px;max-width:100%;border:1px solid var(--line);border-radius:8px;background:#fff;image-rendering:pixelated;min-height:50px">` : ""}
    ${a.fields.map((f, i) => `<label class="small" style="display:block;margin-top:12px;font-weight:600">${esc(f.label)}</label>
      ${a.kind === "file" ? `<input type="file" class="input" id="ask-file" style="width:100%">`
        : f.kind === "checkbox" && f.options && f.options.length ? `<div data-askf="${i}" data-multi="1">${f.options.map(o => `<label class="small" style="display:block;margin:4px 0"><input type="checkbox" value="${esc(o)}"> ${esc(o)}</label>`).join("")}</div>`
        : f.options && f.options.length ? `<select class="input" data-askf="${i}" style="width:100%">${f.options.map(o => `<option>${esc(o)}</option>`).join("")}</select>`
        : `<input class="input" data-askf="${i}" style="width:100%" autocomplete="off" spellcheck="false" ${a.kind === "captcha_text" ? 'placeholder="the characters in the picture"' : 'placeholder="your answer: saved and reused for similar questions"'}>`}`).join("")}
    <div class="small muted" id="ask-left" style="margin-top:10px">${a.secs_left != null ? `The agent waits ${a.secs_left}s, then moves on (your answer still finishes it later).` : "The agent moved on; your answer still finishes this one."}</div>
    <div class="acts">${a.fields.length ? `<button class="btn good" id="ask-send">${a.kind === "file" ? "Upload & continue" : "Send to the form"}</button>` : ""}
      <button class="btn ghost" id="ask-open">Open the tab</button>
      ${/captcha/.test(a.kind) ? `<button class="btn good" id="ask-verified">I've verified it, go ahead</button>` : ""}
      <button class="btn ghost" id="ask-skip" style="color:var(--bad)">Skip this job</button>
      <button class="btn link" id="ask-later">Later</button></div>`;
  const first = $("[data-askf]"); if (first) first.focus();
  const send = async () => {
    let values = {};
    if (a.kind === "file") {
      const f = $("#ask-file").files[0]; if (!f) return toast("Choose the file first", true);
      if (f.size > 8e6) return toast("That file is over 8 MB: most job sites refuse it", true);
      const b64 = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(",")[1]); r.onerror = rej; r.readAsDataURL(f); });
      values = {b64, name: f.name, mime: f.type || "application/octet-stream"};
    } else {
      $$("[data-askf]").forEach(x => values[x.dataset.askf] = x.dataset.multi ? [...x.querySelectorAll("input:checked")].map(c => c.value).join("; ") : x.value);
      if (Object.values(values).some(v => !v.trim())) return toast("Answer every box first", true);
    }
    try { await api(`/api/asks/${a.id}/answer`, {values}); toast(a.kind === "question" ? "Sent: the agent fills it in now (and remembers it)" : "Sent: the agent types it and submits");
      askDismissed.add(a.id); askShown = null; el.hidden = true; refresh(); } catch (e) { toast(e.message, true); }
  };
  if ($("#ask-send")) $("#ask-send").onclick = send;
  $$("[data-askf]").forEach(x => x.onkeydown = e => { if (e.key === "Enter") send(); });
  $("#ask-open").onclick = () => api(`/api/asks/${a.id}/open`, {}).then(() => toast("Bringing that tab to the front in Edge"));
  $("#ask-later").onclick = () => { askDismissed.add(a.id); askShown = null; el.hidden = true; };
  const ver = $("#ask-verified");
  if (ver) ver.onclick = async () => {             // you solved the CAPTCHA in the tab: the agent carries on at once
    try { await api(`/api/asks/${a.id}/answer`, {values: {_verified: "1"}}); toast("Thanks: the agent carries on");
      askDismissed.add(a.id); askShown = null; el.hidden = true; refresh(); } catch (e) { toast(e.message, true); }
  };
  $("#ask-skip").onclick = async () => {           // quit this job now: the agent goes straight to the next one
    try { await api(`/api/asks/${a.id}/answer`, {values: {_reject: "1"}}); toast("Skipped: on to the next job");
      askDismissed.add(a.id); askShown = null; el.hidden = true; refresh(); } catch (e) { toast(e.message, true); }
  };
  try { const ctx = new AudioContext(), o = ctx.createOscillator(); o.frequency.value = 660; o.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.25); } catch (e) { /* no audio */ }
  if ("Notification" in window && Notification.permission === "granted")
    new Notification(title, {body: `${a.company}: answer in the AutoApply dashboard`});
}
let toldBlockers = new Set();
function blockersBar() {          // "Agent needs you": anything that stops the agent, with what to do about it
  const el = $("#blockers"), b = (OV && OV.blockers) || [];
  if (!el) return;
  el.innerHTML = b.map(x => `<div class="blk ${x.level}"><span class="ic">${x.level === "error" ? "⛔" : x.level === "warn" ? "⚠" : "ℹ"}</span>
    <div><b>${x.level === "error" ? "Agent needs you: " : ""}${esc(x.title)}</b><div>${esc(x.fix)}</div></div>
    ${x.link === "fix" ? `<button class="btn sm ${x.level === "error" ? "" : "ghost"}" data-fix="${esc(x.key)}">Fix</button>`
      : x.link ? `<a class="btn sm ghost" href="${x.link}">Open</a>` : ""}</div>`).join("");
  $$("[data-fix]").forEach(btn => btn.onclick = async () => {
    btn.disabled = true; btn.textContent = "Fixing…";
    try {
      const r = await api("/api/agent/fix", {key: btn.dataset.fix});
      const msg = [...r.did.map(d => "✓ " + d), ...r.you.map(y => "→ You: " + y)].join("\n");
      toastLong(msg || "Nothing needed fixing", r.you.length > 0);
      await loadOverview(); blockersBar(); render(true);
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Fix"; }
  });
  for (const x of b.filter(x => x.level === "error" && !toldBlockers.has(x.key))) {
    toldBlockers.add(x.key);
    if ("Notification" in window && Notification.permission === "granted") new Notification("AutoApply needs you: " + x.title, {body: x.fix});
  }
}
let lastKeyAlert = null;
function keyAlert() {
  const k = OV && OV.keys, el = $("#key-bar");
  if (!k || (!k.alerts.length && !k.low.length)) { el.hidden = true; return; }
  const a = k.alerts[0], severe = k.low.length || (a && a.severe);
  el.hidden = false; el.className = "key-bar" + (severe ? " severe" : "");
  el.innerHTML = `<b>${k.low.length ? `No working ${esc(k.low.join(", "))} key left` : "API key update"}</b> · ${esc(a ? a.msg : "Add a new key to keep the agent running.")}
    <a class="btn sm ${severe ? "" : "ghost"}" href="#/keys">Open API keys</a> <button class="btn sm link" id="key-seen">Dismiss</button>`;
  $("#key-seen").onclick = () => api("/api/keys/seen", {}).then(loadOverview).then(keyAlert);
  const sig = a ? a.at + a.msg : k.low.join();
  if (lastKeyAlert !== sig) {
    lastKeyAlert = sig;
    if ("Notification" in window && Notification.permission === "granted")
      new Notification(severe ? "AutoApply: add a new API key" : "AutoApply switched API keys", {body: a ? a.msg : k.low.join(", ")});
  }
}
PAGES.keys = async () => {
  const d = await api("/api/keys"), K = {ok: ["Working", "good"], partly: ["Some models resting", "warn"], resting: ["Resting till reset", "warn"],
    used_up: ["Used up", "bad"], invalid: ["Rejected", "bad"], disabled: ["Off", ""]};
  const life = k => k.cap ? Math.max(0, Math.round(100 - 100 * k.used / k.cap)) : null;
  return `<div class="callout" style="margin-bottom:16px"><b>Your API keys.</b> Add several keys per service (for example from a second
    Google or Groq account). When one reaches its free limit the agent switches to the next key by itself, before falling back to a
    weaker model, and you get an alert here and on your desktop. Keys stay in your <code>.env</code> file on this laptop.</div>
  ${d.alerts.length ? `<div class="card" style="margin-bottom:16px"><h3>Recent alerts</h3>${d.alerts.map(a =>
    `<div class="small" style="padding:4px 0;${a.severe ? "color:#b42318" : ""}">${esc(when(a.at))} · ${esc(a.msg)}</div>`).join("")}</div>` : ""}
  ${d.providers.map(p => `<div class="card" style="margin-bottom:16px"><div class="row wrap"><div class="grow"><h3 style="margin:0">${esc(p.name)}
      <span class="sub">${p.working} of ${p.keys.length} working${p.in_use ? ` · used for ${esc(p.models.join(", "))}` : " · not used right now"}</span></h3>
      <div class="small muted">Free limit: ${p.per_day ? `${p.per_day.toLocaleString()} ${p.unit}/day per key` : p.lifetime ? `${p.lifetime.toLocaleString()} ${p.unit} per account` : "paid"}
        · resets ${esc(p.reset)}. ${esc(p.tip)}</div>
        ${p.shared_warning ? `<div class="callout warn" style="margin-top:8px">${esc(p.shared_warning)}</div>` : ""}</div>
      <a class="btn sm ghost" href="${p.get}" target="_blank" rel="noopener">Get a key ↗</a></div>
    ${p.keys.length ? `<table style="margin-top:10px"><thead><tr><th>Key</th><th>Status</th><th>Life left today</th><th>Last used</th><th></th></tr></thead><tbody>
      ${p.keys.map(k => `<tr><td><b>Key ${k.n}</b> <span class="muted">····${esc(k.last4)}</span><div class="small muted">${esc(k.slot)}</div></td>
        <td>${chip(K, k.status)}${Object.keys(k.out).length ? `<div class="small muted">${Object.entries(k.out).map(([m, u]) =>
          `${esc(m)} back ${esc(when(u))}`).join("<br>")}</div>` : ""}${k.last_error && k.status !== "ok" ? `<div class="small muted" title="${esc(k.last_error)}">${esc(k.last_error.slice(0, 90))}</div>` : ""}</td>
        <td style="min-width:170px">${life(k) == null ? `<span class="small muted">${k.total} uses</span>` :
          `<div class="bar" style="height:8px;background:#eef0f6;border-radius:5px;overflow:hidden"><i style="display:block;height:100%;width:${life(k)}%;background:${life(k) > 30 ? "#22c55e" : life(k) > 10 ? "#f59e0b" : "#ef4444"}"></i></div>
           <div class="small muted">${life(k)}% · ${k.used.toLocaleString()} of ${k.cap.toLocaleString()} ${p.unit}${p.lifetime ? " used" : " today"}</div>`}</td>
        <td class="small">${k.last_used ? esc(ago(k.last_used)) : "never"}</td>
        <td><button class="btn sm ghost" data-ktest="${k.kid}">Test</button>
          <button class="btn sm link" data-ktoggle="${k.kid}/${k.status === "disabled" ? "enable" : "disable"}">${k.status === "disabled" ? "Turn on" : "Turn off"}</button></td></tr>`).join("")}
      </tbody></table>` : `<div class="empty" style="padding:14px"><b>No key yet</b></div>`}
    <div class="row" style="margin-top:10px"><input class="input grow" id="k-${p.env}" placeholder="Paste a new ${esc(p.name)} key" autocomplete="off" spellcheck="false">
      <button class="btn sm" data-kadd="${p.env}">Add key</button></div></div>`).join("")}`;
};
AFTER.keys = () => {
  api("/api/keys/seen", {}).catch(() => {});
  $$("[data-kadd]").forEach(b => b.onclick = async () => {
    const inp = $(`#k-${b.dataset.kadd}`), v = inp.value.trim(); if (!v) return toast("Paste the key first", true);
    b.disabled = true; const r = await act("/api/keys/add", {env: b.dataset.kadd, value: v}, null);
    if (r && r.ok) toast(`Added as ${r.slot}: ${r.test.ok ? "works" : r.test.msg}`, !r.test.ok); inp.value = ""; render();
  });
  $$("[data-ktest]").forEach(b => b.onclick = async () => { b.disabled = true; const r = await api(`/api/keys/${b.dataset.ktest}/test`, {});
    toast(r.ok ? `Works: ${r.msg}` : r.msg, !r.ok); render(); });
  $$("[data-ktoggle]").forEach(b => b.onclick = () => act(`/api/keys/${b.dataset.ktoggle}`, {}, "Updated").then(() => render()));
};
let lastCaptcha = null;
function captchaAlert() {
  const c = OV && OV.captcha, el = $("#captcha-bar");
  if (!c) { el.hidden = true; lastCaptcha = null; return; }
  el.hidden = false;
  el.innerHTML = `<b>CAPTCHA waiting: ${esc(c.company)}</b> · ${esc(c.title)}. ${OV.extension && OV.extension.mode === "extension"
    ? "Its tab in your Edge has been brought to the front: solve it there" : "Switch to the agent's browser window (it's in front) and solve it"};
    the agent submits by itself. <span class="muted">${Math.floor(c.seconds_left / 60)}:${String(c.seconds_left % 60).padStart(2, "0")} left</span>`;
  const key = c.company + c.title;
  if (lastCaptcha !== key) {
    lastCaptcha = key;
    try { const ctx = new AudioContext(), o = ctx.createOscillator(); o.frequency.value = 880; o.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.35); } catch (e) { /* no audio */ }
    if ("Notification" in window && Notification.permission === "granted")
      new Notification("AutoApply needs you for 5 seconds", {body: `Solve the CAPTCHA for ${c.company} in the agent's browser window.`});
  }
}

const PAGE_CACHE = {};
const sleep = ms => new Promise(r => setTimeout(r, ms));
function senderName(a){ if(!a) return ''; const m=a.match(/^"?([^"<]+?)"?\s*</); return (m?m[1]:a.split('@')[0]).trim().slice(0,28); }
async function render(soft) {
  const view = $("#view");
  if (document.activeElement && view.contains(document.activeElement) && soft &&
      ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;   // don't wipe what you're typing
  if (!OV) { view.innerHTML = `<div class="empty"><b>Connecting to the engine...</b>Start it with start.bat</div>`; return; }
  const want = route;
  if (!soft) {                                    // a tab click shows at once: its last view, or an outline, then fresh data
    view.innerHTML = PAGE_CACHE[want] || `<div class="card skeleton" style="height:140px;margin-bottom:16px"></div><div class="card skeleton" style="height:320px"></div>`;
    view.scrollTop = 0;
  }
  try {
    const html = await PAGES[want]();
    if (route !== want) return;                   // you already clicked another tab
    PAGE_CACHE[want] = html; view.innerHTML = html;
  } catch (e) { view.innerHTML = `<div class="callout warn">${esc(e.message)}</div>`; }
  paintConsole();
  (AFTER[route] || (() => {}))();
}

/* ------------------------------------------------------------------ pages */
/* ================================================================== ADMIN: the control room */
let ADM = null;
const fchip = (on, label, attrs) => `<button class="chipbtn ${on ? "on" : ""}" ${attrs}>${esc(label)}</button>`;
const fmtSecs = s => s == null ? "–" : s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
const WHERE_LABEL = {india: "In India", remote_india: "Remote, open to India", remote_anywhere: "Remote, anywhere", abroad: "On-site abroad"};

let ADM_TAB = "live", ADM_TIMER = null, ADM_Q = "", ADM_APP = null;
const ADM_TABS = [["live", "● Live"], ["needs", "✋ Needs you"], ["pipeline", "⇢ Pipeline"], ["apps", "▤ Applications"], ["sites", "⌂ Sites"], ["weak", "⚠ Weak spots"],
                  ["brain", "✦ Brain"], ["filters", "⚲ Filters & search"], ["settings", "⚙ Settings & AI"]];
const agoT = iso => { if (!iso) return "–"; const s = (Date.now() - new Date(iso).getTime()) / 1000; return s < 60 ? `${Math.round(s)} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : iso.slice(5, 16).replace("T", " "); };
const byBadge = b => `<span class="badge ${b === "you" ? "good" : b.startsWith("Filler") || b === "memory" ? "info" : ""}">${esc(b)}</span>`;

function admLive(L) {
  const S = L.sessions[0];
  const head = `<div class="row small" style="gap:14px;margin-bottom:12px">
    <span>${L.batch_on ? "● batch running" : "○ batch off"}</span><span>Edge extension: ${L.extension_seen < 90 ? `connected (v${esc(L.version || "?")})` : `<b style="color:var(--bad)">not connected</b>`}</span>
    ${L.why_waiting && !S ? `<span class="muted">waiting: ${esc(L.why_waiting)}</span>` : ""}<span class="spacer"></span>
    <button class="btn sm ${L.batch_on ? "ghost" : "good"}" data-adm-batch="${L.batch_on ? 0 : 1}">${L.batch_on ? "Stop the batch" : "Start today's batch"}</button></div>`;
  if (!S) return head + `<div class="card"><div class="empty"><b>No application in progress</b>${esc(L.why_waiting || "The agent starts the next one within seconds when the batch is on.")}</div></div>` + admNext(L);
  const ROLES = ["Prepper", "Filler", "Writer", "Reviewer", "Tracker"];
  return head + `<div class="card" style="margin-bottom:16px">
    <div class="row" style="gap:12px;align-items:flex-start"><div style="flex:1"><div class="small muted">NOW APPLYING · ${esc(siteName(S.site))} · step ${S.step}</div>
      <h2 style="margin:4px 0">${esc(S.title)} <span class="muted" style="font-weight:400">at ${esc(S.company)}</span></h2>
      <div class="small muted" style="word-break:break-all">${esc(S.url || "")}</div></div>
      <div class="grid g3" style="gap:8px;min-width:360px"><div class="stat"><div class="n">${fmtSecs(S.elapsed)}</div><div class="l">so far</div></div>
        <div class="stat"><div class="n">${S.ai_secs}s</div><div class="l">AI thinking</div></div><div class="stat"><div class="n">${S.your_secs}s</div><div class="l">you in control</div></div></div></div>
    <div class="row" style="gap:8px;margin:10px 0"><button class="btn sm" data-adm-skip="${S.app_id}">Skip this job</button>
      <button class="btn sm ghost" data-didmyself="${S.app_id}" title="You applied to this one yourself: mark it sent, the agent stops and moves on">I applied</button>
      <button class="btn sm ghost" data-watch-app="${S.app_id}">Watch in Edge</button>
      <button class="btn sm ghost" data-adm-open="${S.app_id}">Full replay</button>${S.ask ? `<span class="badge warn">waiting for you: ${esc(S.ask.kind)}</span>` : ""}${S.final_clicked ? `<span class="badge good">submitted, checking it went through</span>` : ""}</div>
    <div class="grid g5" style="display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-bottom:12px">${ROLES.map(r => `<div class="stat" style="${S.actor && S.actor.startsWith(r) ? "outline:2px solid var(--brand)" : ""}"><div class="l"><b>${r}</b></div><div class="small">${esc((S.roles || {})[r] || "–")}</div></div>`).join("")}</div>
    ${S.thought ? `<div class="callout" style="margin-bottom:12px"><b>Why (the AI's reasoning):</b> ${esc(S.thought)}</div>` : ""}
    <div class="grid g2" style="display:grid;grid-template-columns:1.2fr 1fr;gap:16px">
      <div><h3>Fields on this form</h3><table><thead><tr><th>Question</th><th>Answer</th><th>By</th></tr></thead><tbody>
        ${S.fields.map(f => `<tr><td class="small">${esc(f.q.slice(0, 90))}</td><td class="small"><b>${esc(f.v)}</b></td><td>${byBadge(f.by)}</td></tr>`).join("") || `<tr><td colspan="3" class="muted">Nothing filled yet.</td></tr>`}</tbody></table></div>
      <div><h3>Timeline</h3><div style="max-height:380px;overflow:auto">${S.log.slice().reverse().map(l => `<div class="small" style="padding:4px 0;border-bottom:1px dashed var(--line)"><span class="muted">${esc(l.t)}</span> ${esc(l.text)}</div>`).join("")}</div>
        ${S.history.some(h => h.ok === false) ? `<h3 style="margin-top:12px">What didn't work</h3>` + S.history.filter(h => h.ok === false).map(h => `<div class="small" style="color:var(--bad)">step ${h.step}: ${esc(h.did || "")} ${esc(h.on || "")} — ${esc(h.error || "")}</div>`).join("") : ""}</div></div></div>` + admNext(L);
}
function admNext(L) {
  return `<div class="grid g3 top-grid"><div class="card" style="grid-column:span 2"><h3>Up next <span class="sub">in this order, and why</span></h3>
    ${L.next.map((n, i) => `<div class="row small" style="padding:6px 0;border-bottom:1px dashed var(--line)"><b style="width:22px">${i + 1}</b><span style="flex:1"><b>${esc(n.title)}</b> · ${esc(n.company)} <span class="muted">· ${esc(siteName(n.site))}</span>
      <div class="muted">${(Array.isArray(n.why) ? n.why : [n.why]).map(esc).join(" · ")}</div></span><span class="badge">${n.quality}</span></div>`).join("") || `<div class="muted small">Nothing in line.</div>`}</div>
    <div class="card"><h3>Just finished</h3>${(L.recent || []).slice().reverse().map(r => `<div class="small" style="padding:5px 0;border-bottom:1px dashed var(--line)"><b>${esc(r.company || "")}</b> <span class="muted">${esc(r.status || r.result || "")}</span><div class="muted">${esc((r.note || r.title || "").slice(0, 90))}</div></div>`).join("") || `<div class="muted small">–</div>`}</div></div>`;
}
function admNeeds(N) {
  const groups = {}; N.rows.forEach(r => (groups[r.reason] = groups[r.reason] || []).push(r));
  return `<div class="callout" style="margin-bottom:14px"><b>${N.rows.length} jobs wait for you.</b> Press <b>Retry</b>: the agent tries again, and if it gets stuck it brings the tab
    to the front for you and <b>watches</b>. Finish it your way: it keeps your answers and the buttons you pressed, and does it that way on that site from then on.</div>
    ${Object.entries(groups).sort((a, b) => b[1].length - a[1].length).map(([reason, rows]) => `<div class="card" style="margin-bottom:14px;padding:0">
      <div class="row" style="padding:14px 18px"><h3 style="margin:0">${esc(reason)} <span class="sub">${rows.length}</span></h3><span class="spacer"></span></div>
      <table><thead><tr><th>Job</th><th>Site</th><th>Why the agent couldn't</th><th>Tries</th><th></th></tr></thead><tbody>
      ${rows.slice(0, 60).map(r => `<tr><td><b>${esc(r.title)}</b><div class="muted small">${esc(r.company)} · ${agoT(r.updated_at)}</div></td><td>${esc(siteName(r.channel))}</td>
        <td class="small">${esc((r.note || "").slice(0, 160))}</td><td>${r.tries}</td>
        <td style="white-space:nowrap"><button class="btn sm good" data-retry="${r.id}">Retry</button> ${r.link ? `<a class="btn sm ghost" href="${esc(r.link)}" target="_blank">Open</a>` : ""}
        <button class="btn sm ghost" data-didmyself="${r.id}" title="You applied to this one yourself: mark it sent so the agent never tries it again">I applied</button>
        <button class="btn sm ghost" data-adm-open="${r.id}">Replay</button> <button class="btn sm ghost" data-skipjob="${r.id}">Remove</button></td></tr>`).join("")}</tbody></table></div>`).join("")
      || `<div class="card"><div class="empty"><b>Nothing waits for you.</b></div></div>`}`;
}
function admPipeline(P) {
  const stage = (n, l, sub, c) => `<div class="card kpi stage" style="flex:1;border-top:4px solid ${c}"><div class="v">${n}</div><div class="l">${l}</div><div class="d">${sub || ""}</div></div>`;
  const arrow = (a, b) => `<div class="stage-arrow"><span>→</span><small>${a ? Math.round(100 * b / a) + "%" : ""}</small></div>`;
  const reasons = (rows, empty) => { const max = Math.max(1, ...rows.map(r => r[1]));
    return rows.length ? rows.map(([r, n]) => `<div class="rbar"><div class="rbar-l"><span>${esc(r)}</span><b>${n}</b></div><div class="rbar-t"><i style="width:${Math.max(3, 100 * n / max)}%"></i></div></div>`).join("") : `<div class="muted small">${empty}</div>`; };
  const m = P.found - P.rejected;
  return `<div class="row" style="gap:6px;align-items:stretch;margin-bottom:16px">${stage(P.found, "Found today", "by the search agent", "#c7d2fe")}${arrow(P.found, m)}
    ${stage(m, "Matched your roles", `${P.rejected} turned down`, "#a5b4fc")}${arrow(0, 0)}${stage(P.in_line, "In line now", P.waiting_approval ? `${P.waiting_approval} wait for your approval` : "ready to go", "var(--brand)")}
    ${arrow(0, 0)}${stage(P.tried, "Tried today", "", "#34d399")}${arrow(P.tried, P.sent)}${stage(P.sent, "Sent today", "", "var(--good)")}</div>
  <div class="grid g3 top-grid"><div class="card"><h3>Turned down when found</h3>${reasons(P.rejected_why, "None today.")}</div>
    <div class="card"><h3>Taken out of the line</h3>${reasons(P.set_aside_why, "None today.")}</div>
    <div class="card"><h3>What happened to the ones tried</h3>${reasons(P.outcomes, "Nothing tried yet today.")}<div class="small muted" style="margin-top:8px">${P.needs_you} in Needs you overall.</div></div></div>`;
}
function admApps(rows) {
  return `<div class="card" style="padding:0"><div class="row" style="padding:14px 18px;gap:10px"><h3 style="margin:0">Every application the agent tried</h3><span class="spacer"></span>
    <input class="input" id="adm-q" placeholder="search company, role or site" value="${esc(ADM_Q)}" style="width:280px"></div>
    <table><thead><tr><th>When</th><th>Job</th><th>Site</th><th>Result</th><th>Time</th><th></th></tr></thead><tbody>
    ${rows.map(r => `<tr><td class="small">${agoT(r.updated_at)}</td><td><b>${esc(r.title)}</b><div class="muted small">${esc(r.company)}</div></td><td>${esc(siteName(r.channel))}</td>
      <td class="small"><span class="badge ${/applied|acknowledged|interview|offer|assessment/.test(r.status) ? "good" : r.status === "needs_you" ? "warn" : ""}">${esc(r.status)}</span> ${r.status === "skipped" || r.status === "needs_you" ? `<div class="muted">${esc(r.reason)}: ${esc((r.note || "").slice(0, 90))}</div>` : ""}</td>
      <td>${fmtSecs(r.secs)}</td><td><button class="btn sm" data-adm-open="${r.id}">Replay</button></td></tr>`).join("")}</tbody></table></div>`;
}
function admReplay(D) {
  const A = D.app || {};
  return `<div class="card"><div class="row"><div><div class="small muted">REPLAY · application #${A.id}</div><h2 style="margin:4px 0">${esc(A.title || "")} <span class="muted" style="font-weight:400">at ${esc(A.company || "")}</span></h2>
    <div class="small"><span class="badge">${esc(A.status || "")}</span> ${esc((A.note || "").slice(0, 200))}</div>
    <div class="small muted">${A.url ? `<a href="${esc(A.apply_url || A.url)}" target="_blank">open the job ↗</a>` : ""} · match ${A.score ?? "–"} · ${esc(A.score_reason || "")}</div></div><span class="spacer"></span>
    <button class="btn sm" data-adm-back="1">← All applications</button> <button class="btn sm good" data-retry="${A.id}">Retry</button></div>
    <h3 style="margin-top:16px">Step by step <span class="sub">${D.steps.length} steps</span></h3>
    ${D.steps.map(st => `<div class="card" style="margin:8px 0;padding:10px 14px;${st.human ? "border-left:4px solid var(--good)" : ""}">
      <div class="row small"><b>${esc(st.t || "")} · step ${st.step ?? "–"}</b>&nbsp;<span class="muted">${esc((st.url || "").slice(0, 90))}</span><span class="spacer"></span>
        ${st.actor ? byBadge(st.actor) : ""}${st.ai_s ? ` <span class="muted">AI ${st.ai_s}s</span>` : ""}${st.human ? ` <span class="badge good">you were in control</span>` : ""}</div>
      ${st.why ? `<div class="small" style="margin-top:4px"><b>Why:</b> ${esc(st.why)}</div>` : ""}
      ${(st.empty_required || []).length ? `<div class="small muted">Still empty: ${st.empty_required.map(esc).join(" · ")}</div>` : ""}
      ${(st.errors || []).length ? `<div class="small" style="color:var(--bad)">Site said: ${st.errors.map(esc).join(" · ")}</div>` : ""}
      <div class="small">Did: ${((st.reply || {}).actions || []).map(a => `${esc(a.type)}${a.value ? ` "${esc(String(a.value).slice(0, 40))}"` : ""}`).join(", ") || esc(JSON.stringify(st.reply || {}).slice(0, 160))}</div>
      ${(st.results || []).filter(r => r.ok === false || r.kept).map(r => `<div class="small" style="color:${r.ok === false ? "var(--bad)" : "var(--muted)"}">↳ ${esc(r.id || "")}: ${esc(r.error || r.kept || "")}</div>`).join("")}
    </div>`).join("") || `<div class="muted small">No step record for this one (older than the step recorder).</div>`}
    <h3>Events</h3>${D.events.map(e => `<div class="small" style="padding:3px 0"><span class="muted">${esc(e.ts.slice(5, 19).replace("T", " "))}</span> <b>${esc(e.kind)}</b> ${esc((e.detail || "").slice(0, 200))}</div>`).join("")}</div>`;
}
function admBrain(B, ADMv) {
  const R = B.rules || {};
  return `<div class="grid g3 top-grid" style="margin-bottom:16px"><div class="card" style="grid-column:span 2"><h3>Teach the agent <span class="sub">plain English: added to its instructions from its next step, and they override everything else</span></h3>
    <div class="fl"><b>Everywhere</b><div><textarea class="input" id="rule-_global" rows="4" placeholder="e.g. Notice period is always 0 days. For 'expected salary' write 6 LPA.">${esc(R._global || "")}</textarea></div></div>
    ${Object.keys(R).filter(k => k !== "_global").map(k => `<div class="fl"><b>${esc(siteName(k))}</b><div><textarea class="input" data-rule="${esc(k)}" rows="2">${esc(R[k])}</textarea></div></div>`).join("")}
    <div class="fl"><b>Add a rule for a site</b><div class="row" style="gap:8px"><input class="input" id="rule-site" placeholder="site, e.g. naukri / workday / greenhouse" style="width:220px"><input class="input" id="rule-text" placeholder="the rule"></div></div>
    <button class="btn good" id="rules-save" style="margin-top:10px">Save rules</button></div>
    <div class="card"><h3>How it decides</h3><div class="small">
      <p><b>1. Prepper</b> reads the job, checks the fit, writes a cover note.</p><p><b>2. Filler</b> fills what it knows instantly: your answers file, and everything you or it answered before (the memory below).</p>
      <p><b>3. Writer (AI)</b> answers only what's left, following the site's playbook + your rules.</p><p><b>4. Reviewer</b> checks nothing required is empty before Submit.</p>
      <p><b>5. Tracker</b> confirms it went through, records a lesson for that site, and saves every answer for next time.</p></div></div></div>
  <div class="card" style="margin-bottom:16px;padding:0"><h3 style="padding:16px 18px 0">Lessons per site <span class="sub">what the agent learned from every application there: its usual path to Submit, how long, what blocked it</span></h3>
    <table><thead><tr><th>Site</th><th>Tries</th><th>Worked</th><th>Typical</th><th>Its path to Submit</th><th>Last thing that blocked it</th><th></th></tr></thead><tbody>
    ${B.lessons.map(l => `<tr><td><b>${esc(l.site)}</b></td><td>${l.n}</td><td>${l.ok}</td><td>${fmtSecs(l.secs)} · ${l.steps} steps</td><td class="small">${esc(l.path || "–")}</td><td class="small muted">${esc((l.last_fail || "–").slice(0, 120))}</td>
      <td><button class="btn sm ghost" data-forget-site="${esc(l.site)}">Forget</button></td></tr>`).join("")}</tbody></table></div>
  ${ADMv.memory}
  <div class="card"><h3>Site playbooks <span class="sub">the built-in instructions per site (your rules above are added to these)</span></h3>
    ${B.playbooks.map(p => `<details style="padding:6px 0;border-bottom:1px dashed var(--line)"><summary><b>${esc(p.name)}</b></summary><div class="small" style="white-space:pre-wrap;margin-top:6px">${esc(p.hint)}</div></details>`).join("")}</div>`;
}
function admAI(X) {
  if (!X || X.error) return `<div class="card"><h3>AI</h3><div class="muted small">${esc((X && X.error) || "")}</div></div>`;
  return `<div class="card"><h3>AI keys and models <span class="sub">which keys the agent can use right now</span></h3>
    ${X.providers.map(p => `<div style="margin-bottom:10px"><b>${esc(p.name)}</b> <span class="muted small">${p.working} working</span>
      ${p.keys.map(k => `<div class="row small" style="padding:3px 0"><span>key ${k.n} …${esc(k.last4 || "")}</span><span class="spacer"></span><span class="badge ${k.status === "ok" || k.status === "working" ? "good" : "warn"}">${esc(k.status || "")}</span></div>`).join("")}</div>`).join("") || `<div class="muted small">No keys found.</div>`}
    <a class="btn sm" href="#/keys">Manage keys</a></div>`;
}

PAGES.admin = async () => {
  clearTimeout(ADM_TIMER);
  const tabs = `<div class="adm-tabs">${ADM_TABS.map(([k, l]) => `<button class="adm-tab ${ADM_TAB === k ? "on" : ""}" data-adm-tab="${k}">${l}</button>`).join("")}</div>`;
  let body = "";
  if (ADM_TAB === "live") body = admLive(await api("/api/admin/live"));
  else if (ADM_TAB === "pipeline") body = admPipeline(await api("/api/admin/pipeline"));
  else if (ADM_TAB === "needs") body = admNeeds(await api("/api/admin/needs"));
  else if (ADM_TAB === "apps") body = ADM_APP ? admReplay(await api(`/api/admin/app/${ADM_APP}`)) : admApps(await api(`/api/admin/apps?q=${encodeURIComponent(ADM_Q)}`));
  else {
    ADM = await api("/api/admin");
    const F = ADM.filters, W = ADM.weak, S = ADM.search, C = ADM.filter_counts;
    const parts = {filters: `  <div class="grid g3 top-grid" style="margin-bottom:16px">
   <div class="card" style="grid-column:span 2"><h3>Job filters <span class="sub">like LinkedIn's: nothing selected = everything. Saving re-checks the line at once.</span></h3>
    <div class="fl"><b>Role families</b><div>${ADM.families.map(f => fchip(F.families.includes(f), f, `data-fam="${esc(f)}"`)).join("")}<span class="muted small"> (none = all your roles)</span></div></div>
    <div class="fl"><b>Experience level</b><div>${ADM.levels.map(l => fchip(F.levels.includes(l), l, `data-lvl="${l}"`)).join("")}</div></div>
    <div class="fl"><b>Years asked, at most</b><div><select class="input" id="f-years" style="width:140px">${["any", 0, 1, 2, 3, 5].map(y => `<option ${String(F.max_years ?? "any") === String(y) ? "selected" : ""}>${y}</option>`).join("")}</select></div></div>
    <div class="fl"><b>Where</b><div>${ADM.where.map(w => fchip(F.where.includes(w), WHERE_LABEL[w], `data-where="${w}"`)).join("")}</div></div>
    <div class="fl"><b>Work mode</b><div>${["onsite", "hybrid", "remote"].map(m => fchip(F.work_mode.includes(m), m, `data-mode="${m}"`)).join("")}</div></div>
    <div class="fl"><b>Posted within</b><div><select class="input" id="f-days" style="width:140px">${[[0, "any time"], [1, "24 hours"], [3, "3 days"], [7, "a week"], [14, "2 weeks"], [30, "a month"]].map(([v, l]) => `<option value="${v}" ${+F.posted_days === v ? "selected" : ""}>${l}</option>`).join("")}</select></div></div>
    <div class="fl"><b>Cities</b><div><input class="input" id="f-cities" placeholder="e.g. Pune, Bengaluru (empty = any)" value="${esc(F.cities.join(", "))}"></div></div>
    <div class="fl"><b>Must include a word</b><div><input class="input" id="f-inc" placeholder="e.g. AI, SaaS (empty = no rule)" value="${esc(F.include_words.join(", "))}"></div></div>
    <div class="fl"><b>Never a title with</b><div><input class="input" id="f-exc" placeholder="e.g. sales executive, manager" value="${esc(F.exclude_words.join(", "))}"></div></div>
    <div class="fl"><b>Never these companies</b><div><input class="input" id="f-co" placeholder="company names" value="${esc(F.exclude_companies.join(", "))}"></div></div>
    <div class="fl"><b>Minimum pay</b><div><input class="input" id="f-pay" type="number" style="width:140px" value="${F.min_pay_inr || 0}"> <span class="muted small">₹ a month, only when a job states pay (0 = off)</span></div></div>
    <div class="fl"><b>New jobs</b><div>${fchip(F.auto_approve, "go straight into the line", `data-auto="1"`)}${fchip(!F.auto_approve, "wait for my approval here", `data-auto="0"`)}</div></div>
    <div class="row" style="margin-top:12px;gap:10px"><button class="btn good" id="f-save">Save filters</button>
      <span class="small muted">${C.passing} jobs fit now · not fitting: ${C.why_not.map(([w, n]) => `${esc(w)} ${n}`).join(" · ") || "–"}</span></div>
   </div>
   <div class="card"><h3>Search agent <span class="sub">finds jobs; waits while the agent applies</span></h3>
    <div class="small" style="margin-bottom:8px">${S.running ? "● searching now" : S.busy_applying ? "◌ waiting: the agent is applying" : "○ idle"} ·
      last search ${S.last_search ? new Date(S.last_search * 1000).toLocaleTimeString() : "never"} · ${S.found_today} found today</div>
    <div class="row" style="gap:8px;margin-bottom:10px"><button class="btn" id="s-now">Search now</button>
      ${S.waiting_approval ? `<button class="btn good" id="s-approve">Approve all ${S.waiting_approval}</button>` : ""}</div>
    ${S.recent.length ? `<div class="small muted">Waiting for your approval:</div>` + S.recent.map(r => `<div class="row small" style="padding:5px 0;border-bottom:1px dashed var(--line)">
      <span><b>${esc(r.title)}</b> · ${esc(r.company)} <span class="muted">${esc(r.location || "")} · ${esc(siteName(r.channel))}</span></span><span class="spacer"></span>
      <button class="btn sm" data-appr="${r.id}">Approve</button></div>`).join("")
      : `<div class="small muted">${F.auto_approve ? "New matches go straight into the line (change it in Filters > New jobs)." : "Nothing waiting."}</div>`}
   </div></div>

`, sites: `  <div class="card" style="margin-bottom:16px;padding:0"><h3 style="padding:16px 18px 0">Sites <span class="sub">drag ⠿ to set which go first · daily limits keep your accounts safe · 7-day results</span></h3>
   <table id="sites-t"><thead><tr><th></th><th>Site</th><th>Daily limit</th><th>Used today</th><th>Sent today</th><th>In line</th><th>Success (7d)</th><th>Typical time</th><th>Where it struggles</th><th>State</th></tr></thead><tbody>
   ${ADM.sites.map(s => `<tr draggable="true" data-site="${esc(s.site)}"><td class="drag" title="drag to reorder">⠿</td><td><b>${esc(s.name)}</b><div class="muted small">${s.kind}</div></td>
     <td><input class="input" type="number" min="0" max="200" value="${s.cap}" data-cap="${esc(s.site)}" style="width:70px"></td>
     <td>${s.used_today}${s.used_today >= s.cap ? ` <span class="badge warn">full</span>` : ""}</td><td>${s.sent_today}</td><td>${s.in_line}</td>
     <td>${s.success == null ? "–" : `<b style="color:${s.success >= 60 ? "var(--good)" : s.success >= 35 ? "var(--warn)" : "var(--bad)"}">${s.success}%</b> <span class="muted small">${s.sent_7d}/${s.tried_7d}</span>`}</td>
     <td>${fmtSecs(s.avg_secs)}</td><td class="small">${s.reasons.map(([r, n]) => `${esc(r)} <b>${n}</b>`).join("<br>") || "–"}</td>
     <td>${s.paused ? `<span class="badge warn" title="${esc(s.paused)}">paused</span> <button class="btn sm" data-site-act="resume" data-s="${esc(s.site)}">Resume</button>`
          : s.state === "off" ? `<span class="badge">off</span> <button class="btn sm" data-site-act="on" data-s="${esc(s.site)}">Turn on</button>`
          : `<button class="btn sm ghost" data-site-act="pause" data-s="${esc(s.site)}">Pause today</button> <button class="btn sm ghost" data-site-act="off" data-s="${esc(s.site)}">Turn off</button>`}</td></tr>`).join("")}
   </tbody></table></div>

`, weak: `  <div class="grid g3 top-grid" style="margin-bottom:16px">
   <div class="card" style="grid-column:span 2;padding:0"><h3 style="padding:16px 18px 0">Weak spots <span class="sub">every application the agent couldn't finish (7 days), with the reason: fix the top one first</span></h3>
    <div style="padding:0 18px 10px">${W.by_reason.map(([r, n]) => `<span class="badge" style="margin:3px 4px 0 0">${esc(r)} <b>${n}</b></span>`).join("")}</div>
    <table><thead><tr><th>When</th><th>Job</th><th>Site</th><th>Reason</th><th>Time</th><th></th></tr></thead><tbody>
    ${W.failures.slice(0, 40).map(f => `<tr><td class="small">${esc((f.updated_at || "").slice(5, 16).replace("T", " "))}</td><td><b>${esc(f.title)}</b><div class="muted small">${esc(f.company)}</div></td>
      <td>${esc(siteName(f.channel))}</td><td class="small"><b>${esc(f.reason)}</b><div class="muted">${esc((f.note || "").slice(0, 110))}</div></td><td>${fmtSecs(f.secs)}</td>
      <td style="white-space:nowrap"><button class="btn sm" data-retry="${f.id}">Retry</button> ${f.link ? `<a class="btn sm ghost" href="${esc(f.link)}" target="_blank">Open</a>` : ""}
        <button class="btn sm ghost" data-didmyself="${f.id}" title="You applied yourself: mark it sent, never tried again">I applied</button></td></tr>`).join("") || `<tr><td colspan="6" class="muted">Nothing failed this week.</td></tr>`}
    </tbody></table></div>
   <div class="card"><h3>Slowest applications <span class="sub">over 1½ min (7 days)</span></h3>
    ${W.slow.map(x => `<div class="row small" style="padding:5px 0;border-bottom:1px dashed var(--line)"><span>${esc(x.title || "")}<div class="muted">${esc(x.company || "")} · ${esc(siteName(x.channel || ""))}</div></span><span class="spacer"></span><b>${fmtSecs(x.secs)}</b></div>`).join("") || `<div class="muted small">None: every application took under 1½ min.</div>`}
    <h3 style="margin-top:18px">Agent settings</h3>
    <div class="fl"><b>Time limit per application</b><div><input class="input" id="a-cap" type="number" style="width:90px" value="${ADM.settings.time_cap}"> s</div></div>
    <div class="fl"><b>Pause between portal applications</b><div><input class="input" id="a-gap" style="width:90px" value="${ADM.settings.portal_gap.join("-")}"> s</div></div>
    <div class="fl"><b>Roles per company a month</b><div><input class="input" id="a-pcl" type="number" style="width:90px" value="${ADM.settings.per_company_limit}"></div></div>
    <button class="btn" id="a-save">Save settings</button></div></div>

`, memory: `  <div class="card" style="margin-bottom:16px"><h3>What the agent has learned <span class="sub">${ADM.memory.answers} answers confirmed by you · ${ADM.memory.drafts} drafted by the agent · ${ADM.memory.lessons} site lessons. Edit a wrong one and every future form gets it right.</span></h3>
   <table><thead><tr><th>Question</th><th>Answer it gives</th><th></th></tr></thead><tbody>
   ${ADM.memory.recent.map(m => `<tr><td class="small" style="max-width:420px">${esc(m.question.slice(0, 180))}</td>
     <td><input class="input" data-mem="${m.id}" value="${esc(m.value || "")}" style="width:100%"></td>
     <td style="white-space:nowrap">${m.confirmed ? `<span class="badge good">yours</span>` : `<span class="badge">agent</span>`} <button class="btn sm" data-memsave="${m.id}">Save</button> <button class="btn sm ghost" data-memdel="${m.id}">Forget</button></td></tr>`).join("")}
   </tbody></table><div class="small muted" style="margin-top:8px">All of them: the <a href="#/questions">Questions</a> page.</div></div>`};
    if (ADM_TAB === "filters") body = parts.filters;
    else if (ADM_TAB === "sites") body = parts.sites;
    else if (ADM_TAB === "weak") body = parts.weak;
    else if (ADM_TAB === "brain") body = admBrain(await api("/api/admin/brain"), parts);
    else if (ADM_TAB === "settings") body = parts.weak.slice(parts.weak.indexOf('<h3 style="margin-top:18px">Agent settings</h3>') >= 0 ? 0 : 0, 0) +
      `<div class="grid g2" style="display:grid;grid-template-columns:1fr 1fr;gap:16px"><div class="card"><h3>Agent settings</h3>
        <div class="fl"><b>Time limit per application</b><div><input class="input" id="a-cap" type="number" style="width:90px" value="${ADM.settings.time_cap}"> s</div></div>
        <div class="fl"><b>Pause between portal applications</b><div><input class="input" id="a-gap" style="width:90px" value="${ADM.settings.portal_gap.join("-")}"> s</div></div>
        <div class="fl"><b>Roles per company a month</b><div><input class="input" id="a-pcl" type="number" style="width:90px" value="${ADM.settings.per_company_limit}"></div></div>
        <button class="btn" id="a-save">Save settings</button></div>${admAI(await api("/api/admin/ai").catch(() => null))}</div>`;
  }
  return tabs + body;
};

AFTER.admin = () => {
  $$("[data-adm-tab]").forEach(b => b.onclick = () => { ADM_TAB = b.dataset.admTab; ADM_APP = null; render(); });
  $$("[data-adm-open]").forEach(b => b.onclick = () => { ADM_TAB = "apps"; ADM_APP = b.dataset.admOpen; render(); });
  $$("[data-adm-back]").forEach(b => b.onclick = () => { ADM_APP = null; render(); });
  const q = $("#adm-q"); if (q) q.onchange = () => { ADM_Q = q.value; render(); };
  const A = async (body, msg) => { try { const r = await api("/api/admin", body); if (msg) toast(typeof msg === "function" ? msg(r) : msg); render(true); } catch (e) { toast(e.message, true); } };
  $$("[data-adm-skip]").forEach(b => b.onclick = () => A({action: "skip_current", app_id: b.dataset.admSkip}, "Skipped: on to the next job"));
  $$("[data-adm-batch]").forEach(b => b.onclick = async () => { await api("/api/admin", {action: "batch", on: b.dataset.admBatch === "1"}); refresh(); });
  $$("[data-watch-app]").forEach(b => b.onclick = () => api(`/api/ext/watch/${b.dataset.watchApp}`, {}).then(() => toast("Bringing its tab to the front")));
  $$("[data-forget-site]").forEach(b => b.onclick = () => A({action: "forget_lessons", site: b.dataset.forgetSite}, "Forgotten"));
  const rs = $("#rules-save"); if (rs) rs.onclick = () => {
    const rules = {_global: $("#rule-_global").value}; $$("[data-rule]").forEach(t => rules[t.dataset.rule] = t.value);
    const site = $("#rule-site").value.trim().toLowerCase(), txt = $("#rule-text").value.trim();
    if (site && txt) rules[site] = ((rules[site] || "") + "\n" + txt).trim();
    A({action: "rules", rules}, "Taught: the agent follows this from its next step");
  };
  // filters
  $$("[data-fam],[data-lvl],[data-where],[data-mode]").forEach(b => b.onclick = () => b.classList.toggle("on"));
  $$("[data-auto]").forEach(b => b.onclick = () => { $$("[data-auto]").forEach(x => x.classList.remove("on")); b.classList.add("on"); });
  const vals = sel => $$(sel + ".on").map(b => Object.values(b.dataset)[0]);
  const list = id => ($(id) ? $(id).value : "").split(",").map(x => x.trim()).filter(Boolean);
  const fs = $("#f-save"); if (fs) fs.onclick = async () => {
    const filters = {families: vals("[data-fam]"), levels: vals("[data-lvl]"), where: vals("[data-where]"), work_mode: vals("[data-mode]"),
      max_years: $("#f-years").value, posted_days: +$("#f-days").value, cities: list("#f-cities"), include_words: list("#f-inc"),
      exclude_words: list("#f-exc"), exclude_companies: list("#f-co"), min_pay_inr: +$("#f-pay").value || 0,
      auto_approve: ($("[data-auto].on") || {dataset: {auto: "1"}}).dataset.auto === "1"};
    try { const r = await api("/api/admin", {action: "filters", filters});
      toast(`Saved: ${r.counts.passing} jobs fit · ${r.set_aside} set aside · ${r.back_in_line} back in line`); render(true); } catch (e) { toast(e.message, true); }
  };
  const sn = $("#s-now"); if (sn) sn.onclick = () => A({action: "search_now"}, "Searching now");
  const ap = $("#s-approve"); if (ap) ap.onclick = () => A({action: "approve_all"}, r => `${r.approved} approved: they go out next`);
  $$("[data-appr]").forEach(b => b.onclick = () => A({action: "approve", id: b.dataset.appr}, "Approved"));
  $$("[data-cap]").forEach(i => i.onchange = () => A({action: "cap", site: i.dataset.cap, value: i.value}, `${i.dataset.cap}: ${i.value} a day`));
  $$("[data-site-act]").forEach(b => b.onclick = () => A({action: b.dataset.siteAct, site: b.dataset.s}, `${b.dataset.s}: ${b.dataset.siteAct}`));
  $$("[data-retry]").forEach(b => b.onclick = () => A({action: "retry", id: b.dataset.retry}, "Retrying next: if it gets stuck, it hands you the tab and watches"));
  $$("[data-skipjob]").forEach(b => b.onclick = () => A({action: "skip", id: b.dataset.skipjob}, "Removed"));
  $$("[data-didmyself]").forEach(b => b.onclick = () => A({action: "mark_applied", id: b.dataset.didmyself}, "Marked as applied by you: it's in your Sent tracker and the agent won't try it again"));
  $$("[data-memsave]").forEach(b => b.onclick = () => A({action: "memory", id: b.dataset.memsave, value: $(`[data-mem="${b.dataset.memsave}"]`).value}, "Saved: used from now on"));
  $$("[data-memdel]").forEach(b => b.onclick = () => A({action: "memory", id: b.dataset.memdel, delete: true}, "Forgotten"));
  const as = $("#a-save"); if (as) as.onclick = () => A({action: "settings", time_cap: $("#a-cap").value, portal_gap: $("#a-gap").value, per_company_limit: $("#a-pcl").value}, "Settings saved");
  let dragged = null;                                  // sites: drag and drop sets which go first
  $$("#sites-t tbody tr").forEach(tr => {
    tr.ondragstart = () => { dragged = tr; tr.style.opacity = .4; };
    tr.ondragend = () => { tr.style.opacity = 1; };
    tr.ondragover = e => { e.preventDefault(); const r = tr.getBoundingClientRect(); tr.parentNode.insertBefore(dragged, e.clientY < r.top + r.height / 2 ? tr : tr.nextSibling); };
    tr.ondrop = e => { e.preventDefault(); A({action: "priority", order: $$("#sites-t tbody tr").map(x => x.dataset.site)}, "Order saved: top sites go first"); };
  });
  clearTimeout(ADM_TIMER);
  if (ADM_TAB === "live") ADM_TIMER = setTimeout(() => { if (route === "admin" && ADM_TAB === "live") render(true); }, 2000);   // live: every 2 s
};


function learningCard(l) {
  if (!l) return "";
  const faster = l.avg_secs_recent && l.avg_secs_before ? Math.round(100 * (l.avg_secs_before - l.avg_secs_recent) / l.avg_secs_before) : null;
  return `<div class="card" style="margin-bottom:16px"><h3>The agent is learning <span class="sub">every application makes the next one faster and better</span></h3>
    <div class="grid g4">
      <div class="stat"><div class="n">${l.answers_remembered}</div><div class="l">answers remembered: the same question gets the same answer instantly</div></div>
      <div class="stat"><div class="n">${l.sites_learned}</div><div class="l">job sites learned: the next agent there knows the way to Submit</div></div>
      <div class="stat"><div class="n">${l.avg_secs_recent ?? "–"}<span class="muted" style="font-size:15px"> s</span></div><div class="l">average per application (last 10)</div></div>
      <div class="stat"><div class="n">${faster === null ? "–" : (faster >= 0 ? faster + "%" : "+" + (-faster) + "%")}</div><div class="l">${faster === null ? "speed-up shows after 20 applications" : faster >= 0 ? "faster than the 10 before" : "slower than the 10 before"}</div></div>
    </div></div>`;
}
function resultsCard(q) {
  if (!q) return "";
  const pct = Math.min(100, Math.round(100 * q.positive_week / Math.max(1, q.goal_week)));
  const need = q.rate && q.total_sent >= 100 ? Math.ceil(q.goal_week / (q.rate / 100) / 7) : null;
  const rows = q.by_source.filter(s => s.sent).map(s => `<tr><td>${esc(s.source)}</td><td>${s.sent}</td><td>${s.positive}</td>
    <td>${s.sent >= 20 ? s.rate + "%" : `<span class="muted">${s.rate}% · early</span>`}</td></tr>`).join("");
  return `<div class="card" style="margin-bottom:16px">
    <h3>Interviews &amp; shortlists this week <span class="sub">goal ${q.goal_week} a week from about ${q.per_day} applications a day</span></h3>
    <div class="grid g4">
      <div class="stat"><div class="n">${q.positive_week}<span class="muted" style="font-size:16px"> / ${q.goal_week}</span></div><div class="l">interviews + tests, last 7 days</div>
        <div class="bar" style="margin-top:6px"><i style="width:${pct}%"></i></div></div>
      <div class="stat"><div class="n">${q.sent_week}</div><div class="l">applications sent, last 7 days</div></div>
      <div class="stat"><div class="n">${q.rate === null ? "–" : q.rate + "%"}</div><div class="l">of your applications got an interview or test so far</div></div>
      <div class="stat"><div class="n">${need ? need : "–"}</div><div class="l">${need ? `a day needed for ${q.goal_week} a week at that rate` : "applications a day needed: shown after 100 sent (too early to tell)"}</div></div>
    </div>
    <div class="small muted" style="margin:10px 0">Replies usually take 1–3 weeks, so the rate is low in the first days and rises.
      The agents apply in quality order: the company's own site, fresh postings, close role matches, and sources that reply to you;
      the Prepper skips jobs with a hard mismatch.</div>
    ${rows ? `<table class="table"><thead><tr><th>Where you applied</th><th>Sent</th><th>Interview / test</th><th>Rate</th></tr></thead><tbody>${rows}</tbody></table>` : ""}
  </div>`;
}

PAGES.overview = async () => {
  const r = OV.ramp, pct = Math.min(100, Math.round(100 * r.applied_today / Math.max(1, r.target)));
  const c = OV.counts, waiting = (c.awaiting_approval || 0) + (c.needs_you || 0);
  const interviews = (c.interview || 0) + (c.assessment || 0), offers = c.offer || 0;
  const accOk = OV.accounts.filter(a => a.status === "connected").length;
  const keysOk = OV.settings.keys.GEMINI_API_KEY || OV.settings.keys.OPENAI_API_KEY;
  const steps = [
    [keysOk, "AI keys added", "Gemini / Groq keys in .env"],
    [!OV.todos.length, "Your answers filled", OV.todos.length ? `${OV.todos.length} left in data/answers.yaml` : "used on every form"],
    [accOk >= 1, "Job portals connected", `${accOk} of ${OV.accounts.length} connected`, "#/accounts"],
    [(OV.jobs.queued || 0) + (OV.jobs.rejected || 0) > 0, "First job search done", "Run now > Find jobs"],
    [OV.total_applied > 0, "First application sent", "approve a few jobs, then Apply"],
    [OV.bot_on || OV.ramp.batch_day, "Today's batch started", "the purple button at the top right"],
  ];
  const bad = OV.health.filter(h => !h.ok && !h.warn_only);
  steps.unshift([!bad.length, bad.length ? `System check: ${bad.length} problem${bad.length > 1 ? "s" : ""}` : "System check passed",
    bad.length ? bad.map(h => h.fix).join(" · ") : "Python, browser, Chrome, keys, resume, database", "#/settings"]);
  const done = steps.filter(s => s[0]).length;
  const days = OV.week.length ? OV.week : [{d: new Date().toISOString().slice(0, 10), n: 0}];
  const max = Math.max(1, ...days.map(d => d.n));
  const sites = OV.sites.filter(s => s.attempts || s.applied || s.paused || ["linkedin", "naukri", "greenhouse", "lever", "internshala", "other"].includes(s.site));
  return `
  <div class="grid g4" style="margin-bottom:16px">
    <div class="card" style="grid-column:span 2"><div class="hero">
      <div class="ring" style="--p:${pct}"><div>${r.applied_today}/${r.target}<small>today</small></div></div>
      <div><div class="muted small">Warm-up day ${r.day}${r.approval_required ? " · you approve each job" : ""}</div>
        <div style="font-size:20px;font-weight:600;margin:4px 0 8px">${r.applied_today >= r.target ? "Today's target reached" : `${r.target - r.applied_today} applications to go today`}</div>
        <div class="muted small">${r.working_hours[0] === 0 && r.working_hours[1] === 24 ? "Applies any time of day" :
          `Applies between ${r.working_hours[0]}:00 and ${r.working_hours[1]}:00`}, a few minutes apart.
        ${OV.bot_on ? "<b>Today's batch is running.</b>" : "Press <b>Apply to today's jobs</b> (top right) to send today's batch."}</div></div></div></div>
    <div class="card kpi"><div class="v">${OV.total_applied}</div><div class="l">Applications sent</div><div class="d">${interviews} interview / test · ${offers} offer</div></div>
    <div class="card kpi"><a href="#/queue" style="color:inherit"><div class="v" style="color:${waiting ? "var(--warn)" : "inherit"}">${waiting}</div>
      <div class="l">Waiting on you</div><div class="d">${OV.questions_pending} new question${OV.questions_pending === 1 ? "" : "s"}</div></a></div>
  </div>
  ${resultsCard(OV.results)}
  ${learningCard(OV.learning)}
  <div class="grid g3 top-grid" style="margin-bottom:16px">
    <div class="card" style="grid-column:span 2">
      <h3>Apply to any job link <span class="sub">company career page, Greenhouse, Lever, LinkedIn, Naukri...</span></h3>
      <div class="inputrow"><input class="input" id="u-url" placeholder="https://company.com/careers/gtm-engineer-intern">
        <button class="btn" id="u-go">Apply now</button></div>
      <label class="row small muted" style="margin-top:10px"><input type="checkbox" id="u-dry"> Dry run (fill the form, don't submit) · the agent opens it in its browser and tells you here when done</label>
      <div class="grid g3" style="margin-top:18px">
        <a class="card" href="#/careers" style="box-shadow:none"><b>Career pages</b><div class="small muted">Watch any company's careers page; matching roles are applied to on their own site.</div></a>
        <a class="card" href="#/accounts" style="box-shadow:none"><b>Job portals</b><div class="small muted">LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort: sign in once.</div></a>
        <a class="card" href="#/questions" style="box-shadow:none"><b>Teach the agent</b><div class="small muted">Answer a new form question once; it's reused everywhere.</div></a>
      </div>
    </div>
    <div class="card"><h3>Setup <span class="sub">${done}/${steps.length}</span></h3>
      ${steps.map(s => `<div class="check ${s[0] ? "ok" : ""}"><span class="dot">${s[0] ? "✓" : ""}</span><div>
        ${s[3] ? `<a href="${s[3]}">${esc(s[1])}</a>` : esc(s[1])}<div class="small muted">${esc(s[2])}</div></div></div>`).join("")}</div>
  </div>
  <div class="grid g3" style="margin-bottom:16px">
    <div class="card"><h3>Applied per day <span class="sub">last ${days.length} days</span></h3>
      <div class="bars">${days.map((d, i) => `<div class="${i === days.length - 1 ? "today" : ""}" style="height:${Math.max(3, 100 * d.n / max)}%" title="${esc(d.d)}: ${d.n}"></div>`).join("")}</div>
      <div class="bars-l">${days.map(d => `<span>${esc(d.d.slice(8))}</span>`).join("")}</div></div>
    <div class="card"><h3>Sites today <span class="sub">attempts / daily cap</span></h3>
      ${sites.map(s => `<div style="margin-bottom:10px"><div class="row small"><span>${esc(siteName(s.site))}</span><span class="spacer"></span>
        ${s.paused ? `<span class="chip bad" title="${esc(s.paused)}">paused</span>` : `<span class="muted">${s.attempts}/${s.cap}</span>`}</div>
        <div class="meter"><span style="width:${Math.min(100, 100 * s.attempts / s.cap)}%"></span></div></div>`).join("")}</div>
    <div class="card"><h3>Recent activity</h3><div class="feed">
      ${OV.feed.slice(0, 9).map(f => `<div><span class="muted small">${esc(ago(f.ts))}</span> · ${f.app_id ? `<a href="#" data-open="${f.app_id}">${esc(f.company || "")}</a> ` : ""}
        ${esc((f.detail || f.kind || "").slice(0, 90))}</div>`).join("") || `<div class="muted">Nothing yet.</div>`}</div></div>
  </div>
  <div class="card"><h3>Live engine log <span class="sub">${OV.tasks.filter(t => t.status === "running").map(t => esc(t.name)).join(", ") || "idle"}</span></h3>
    <div class="console" id="console"></div></div>`;
};
AFTER.overview = () => {
  const go = async () => {
    const url = $("#u-url").value.trim();
    if (!/^https?:\/\//.test(url)) return toast("Paste a full job link starting with https://", true);
    if (!(await ensureResume())) return;
    const r = await act("/api/apply_url", {url, dry_run: $("#u-dry").checked}, "Applying now: progress is shown at the top of the page.");
    if (r) $("#u-url").value = "";
  };
  $("#u-go").onclick = go; $("#u-url").onkeydown = e => e.key === "Enter" && go();
};

function extCard() {
  const x = OV.extension || {};
  if (x.mode !== "extension") return "";
  return `<div class="card" style="margin-bottom:16px;border-color:${x.connected ? "#a7e3cc" : "#fde0b0"}"><div class="row wrap">
    <div class="logo" style="background:#0f6cbd">E</div>
    <div class="grow"><div style="font-weight:600">AutoApply extension in your Edge ${x.connected ? `<span class="chip good">Connected</span>` : `<span class="chip warn">Not installed yet</span>`}</div>
      <div class="small muted">${x.connected ? (x.current ? `Applying now: <b>${esc(x.current.title)}</b> at ${esc(x.current.company)} (step ${x.current.step}) in a new tab`
        : "Applications open as new tabs in your own Edge window, using the logins you already have.") :
        `Install once (30 s): open <b>edge://extensions</b> · turn on <b>Developer mode</b> · <b>Load unpacked</b> · choose the folder
         <code>My_Auto_Apply\\extension</code>. Then keep Edge open.`}</div></div></div></div>`;
}
PAGES.accounts = async () => {
  const accs = OV.accounts, xm = OV.extension && OV.extension.mode === "extension";
  if (xm) return `${extCard()}<div class="callout" style="margin-bottom:16px"><b>Your Edge logins are used.</b> Applications open as tabs in
    your own Edge, so whatever you're signed in to there just works. <i>Connect</i> opens the portal's sign-in page in a new Edge tab
    (sign in any way you like); the extension confirms it within a minute. <i>Check</i> re-reads your Edge login. Your passwords never pass through AutoApply.</div>
  <div class="row wrap" style="margin-bottom:16px"><button class="btn" id="mark-all">I'm signed in to all of these</button>
    <button class="btn ghost" data-run="check_accounts">Check all logins</button>
    <span class="muted small">Checks run in your Edge by the extension (results within ~30 s), and again every 6 hours.
      If a site ever asks you to sign in during an application, only that job waits in Needs you.</span></div>
  ${[["India", a => a.region === "India"], ["Worldwide", a => a.key !== "gmail" && a.region !== "India"], ["Email tracking", a => a.key === "gmail"]]
    .map(([t, f]) => `<h3 style="margin:18px 0 10px">${t}</h3><div class="grid g3">${accs.filter(f).map(accCard).join("")}</div>`).join("")}`;
  return `${extCard()}<div class="callout" style="margin-bottom:16px"><b>How connecting works.</b> <i>Connect</i> opens a normal ${OV.settings.browser === "msedge" ? "Edge" : "Chrome"} window at that portal's
    own sign-in page. Sign in any way you like: Continue with Google, other SSO, OTP or password. Then <b>close that window</b>;
    the status turns green once the login is confirmed. Your passwords never pass through AutoApply. Logins are re-checked every morning.</div>
  <div class="row" style="margin-bottom:16px"><button class="btn" id="conn-all">Connect all portals in one window</button>
    <button class="btn ghost" data-run="check_accounts">Check all logins</button>
    <span class="muted small">One window opens with a tab per portal.</span></div>
  <div class="grid g3">${accs.map(accCard).join("")}</div>`;
};
function accCard(a) {
    const busy = ["connecting", "checking"].includes(a.status), gm = a.key === "gmail";
    if (!gm && OV.extension && OV.extension.mode === "extension" && ["not_connected", "unconfirmed"].includes(a.status))
      return `<div class="card acc"><div class="head"><div class="logo" style="background:${SITE_COLORS[a.key] || "#555"}">${esc(a.name[0])}</div>
        <div><div style="font-weight:600">${esc(a.name)}</div><span class="chip ${a.status === "unconfirmed" ? "warn" : ""}">${a.status === "unconfirmed" ? "Not confirmed yet" : "Not signed in"}</span></div></div>
        <div class="small muted" style="min-height:34px">${esc(a.detail || "Sign in once in Edge (Continue with Google is fine).")}</div>
        <div class="row"><button class="btn sm ghost" data-acc="${a.key}/connect">Open sign-in page</button>
          <button class="btn sm ghost" data-acc="${a.key}/check">Check</button></div></div>`;
    return `<div class="card acc"><div class="head"><div class="logo" style="background:${SITE_COLORS[a.key] || "#555"}">${esc(a.name[0])}</div>
      <div><div style="font-weight:600">${esc(a.name)}</div>${chip(ACC, a.status)}</div></div>
      <div class="small muted" style="min-height:34px">${esc(a.detail || "")}${a.checked_at ? ` · ${esc(ago(a.checked_at))}` : ""}</div>
      <div class="row">${gm ? (a.status === "connected" ? `<a class="btn sm ghost" href="#/replies" data-acct="${esc(a.email || "")}">See its emails</a>` : `<button class="btn sm" data-acc="gmail/connect" data-email="${esc(a.email || "")}" ${a.status === "setup_needed" ? "disabled" : ""}>Connect</button>
        ${a.status === "setup_needed" ? `<span class="small muted">Ask Claude to do the Google Cloud step with you</span>` : ""}`)
        : `<button class="btn sm ${a.status === "connected" ? "ghost" : ""}" data-acc="${a.key}/connect" ${busy ? "disabled" : ""}>${["connected", "expired"].includes(a.status) ? "Reconnect" : "Connect"}</button>
        <button class="btn sm ghost" data-acc="${a.key}/check" ${busy ? "disabled" : ""}>Check</button>
        <button class="btn sm link" data-acc="${a.key}/disconnect" ${busy || a.status === "not_connected" ? "disabled" : ""}>Disconnect</button>`}</div></div>`;
}
AFTER.accounts = () => {
  $$("[data-acct]").forEach(a => a.onclick = () => { replyAcct = a.dataset.acct; });
  if ($("#mark-all")) $("#mark-all").onclick = () => act("/api/accounts/mark_all_signed_in", {}, "All portals marked as connected. If one ever asks you to sign in, that job waits in Needs you.");
  if ($("#conn-all")) $("#conn-all").onclick = () => act("/api/accounts/connect_all", {}, "Chrome is opening with every portal. Sign in, then close the window.");
};

const KIND = {portal: ["Job portals", "Applied in your Edge with your login"],
  ats: ["Company careers-page systems", "The software behind companies' own careers pages: one row = thousands of employers"],
  feed: ["Remote-job boards", "Free public feeds, read automatically; you apply on the employer's site"]};
const SEARCH_HOW = {google: "Google search", jobspy: "direct search", browser: "read in your browser", feed: "public feed"};
PAGES.sites = async () => {
  const rows = await api("/api/sources");
  const total = rows.reduce((a, r) => a + r.jobs, 0), sent = rows.reduce((a, r) => a + r.sent, 0);
  return `<div class="callout" style="margin-bottom:16px"><b>${rows.length} job sites worldwide</b> are searched for your roles
    (${esc((OV.roles || []).join(", "))}). They've found <b>${total}</b> jobs so far and <b>${sent}</b> applications went out.
    Matches show up in Jobs and are applied to automatically, within each site's daily safety limit.</div>
  ${Object.entries(KIND).map(([k, [t, sub]]) => `<div class="card" style="margin-bottom:16px"><h3>${t} <span class="sub">${sub}</span></h3>
    <table><thead><tr><th>Site</th><th>Region</th><th>Found by</th><th>Jobs found</th><th>Sent</th><th>${k === "feed" ? "" : "Agent applies"}</th></tr></thead><tbody>
    ${rows.filter(r => r.kind === k).sort((a, b) => b.jobs - a.jobs || a.name.localeCompare(b.name)).map(r => `<tr>
      <td><b>${esc(r.name)}</b>${r.login ? ` ${chip(ACC, r.login)}` : ""}</td><td class="small">${esc(r.region)}</td>
      <td class="small muted">${r.search.map(s => SEARCH_HOW[s] || s).join(" + ")}</td><td>${r.jobs}</td><td>${r.sent}</td>
      <td>${k === "feed" ? "" : r.account ? `<span class="small muted">needs an account per company: Needs you</span>` :
        `<label class="switch"><input type="checkbox" data-srcsite="${r.key}" ${r.auto ? "checked" : ""}><span></span></label>`}</td></tr>`).join("")}
    </tbody></table></div>`).join("")}`;
};
AFTER.sites = () => $$("[data-srcsite]").forEach(i => i.onchange = async () => {
  const on = new Set(OV.settings.auto_sites); i.checked ? on.add(i.dataset.srcsite) : on.delete(i.dataset.srcsite);
  await act("/api/settings", {auto_sites: [...on]}, i.checked ? `${siteName(i.dataset.srcsite)}: the agent applies there` :
    `${siteName(i.dataset.srcsite)}: those jobs go to Needs you`);
});

PAGES.queue = async () => {
  const approve = await api("/api/applications?status=awaiting_approval"), needs = await api("/api/applications?status=needs_you");
  const tab = filters.queue;
  const head = `<div class="filters"><button class="fchip ${tab === "approve" ? "on" : ""}" data-qtab="approve">Approve (${approve.length})</button>
    <button class="fchip ${tab === "needs" ? "on" : ""}" data-qtab="needs">Needs you (${needs.length})</button><span class="spacer"></span>
    ${tab === "approve" && approve.length ? `<button class="btn good sm" id="appr-all">Approve all ${approve.length}</button>` : ""}</div>`;
  if (tab === "approve") {
    if (!approve.length) return head + `<div class="card empty"><b>Nothing to approve</b>${OV.ramp.approval_required ? "New matches land here during warm-up days." : "After warm-up, good matches are approved automatically."}</div>`;
    return head + `<div class="card">${approve.map(a => `<div class="list-item">${scoreTag(a.score)}<div class="grow">
      <div class="t"><a href="#" data-open="${a.id}">${esc(a.title)}</a> · ${esc(a.company)}</div>
      <div class="small muted">${esc(a.location || "")} · ${esc(siteName(a.channel))} · <a href="${safeUrl(a.url)}" target="_blank" rel="noopener">view job ↗</a></div>
      <div class="small" style="margin-top:4px">${esc(a.score_reason || "")}</div></div>
      <div class="acts"><button class="btn sm good" data-app="${a.id}/approve">Approve</button>
      <button class="btn sm ghost" data-app="${a.id}/approve" data-now="1">Approve & apply now</button>
      <button class="btn sm link" data-app="${a.id}/skip">Skip</button></div></div>`).join("")}</div>`;
  }
  if (!needs.length) return head + `<div class="card empty"><b>All clear</b>Jobs the agent can't finish alone show up here with the reason.
    They never hold up the others and don't count against your daily limits.</div>`;
  const NEED = [
    ["question", "Answer a question", "A form asked something only you know. Answer once in Questions: these jobs go out again by themselves, and every similar question later gets the same answer."],
    ["login", "Sign in needed", "The site asked you to sign in. Sign in once in Edge: these jobs go out again by themselves."],
    ["captcha", "CAPTCHA: finish in the open tab", "The form is already filled in and its tab is still open in your Edge. Solve the check, press Submit, then click I applied."],
    ["manual", "Apply by hand", "Sites the agent doesn't apply on (they need an account per company, or you switched them off in Job sites)."],
    ["stuck", "The agent couldn't finish", "Something unusual on the page. Open it to apply yourself, or let the agent try again."]];
  const card = a => `<div class="list-item"><div class="grow">
    <div class="t"><a href="#" data-open="${a.id}">${esc(a.title)}</a> · ${esc(a.company)} ${scoreTag(a.score)}</div>
    <div class="small" style="margin-top:4px;color:var(--warn)">${esc(a.note || "")}</div>
    <div class="small muted" style="margin-top:2px">${esc(siteName(a.channel))} · ${esc(ago(a.updated_at))}</div></div>
    <div class="acts">${(a.need || "stuck") === "question" ? `<a class="btn sm" href="#/questions">Answer in Questions</a>` :
      a.need === "login" ? `<button class="btn sm" data-acc="${a.channel}/connect">Open sign-in page</button>` : ""}
    <a class="btn sm ghost" href="${safeUrl(a.apply_url || a.url)}" target="_blank" rel="noopener">Open application ↗</a>
    <button class="btn sm good" data-app="${a.id}/mark_applied">I applied</button>
    ${["stuck", "captcha", "login"].includes(a.need || "stuck") ? `<button class="btn sm ghost" data-app="${a.id}/retry" data-now="1">Let the agent retry</button>` : ""}
    <button class="btn sm link" data-app="${a.id}/skip">Remove</button></div></div>`;
  return head + `<div class="callout" style="margin-bottom:14px">These are waiting for <b>you</b>. The agent keeps applying to everything else meanwhile;
    these don't count against today's limits.</div>` + NEED.map(([k, t, sub]) => {
      const rows = needs.filter(a => (a.need || "stuck") === k);
      return rows.length ? `<div class="card" style="margin-bottom:14px"><h3>${t} <span class="sub">${rows.length}</span></h3>
        <p class="small muted" style="margin:-4px 0 8px">${sub}</p>${rows.map(card).join("")}</div>` : "";
    }).join("");
};
AFTER.queue = () => {
  $$("[data-qtab]").forEach(b => b.onclick = () => { filters.queue = b.dataset.qtab; render(false); });
  const all = $("#appr-all"); if (all) all.onclick = () => act("/api/applications/approve_all", {}, "All approved. They go out on the agent's schedule.");
};

let trackerDay = "";
const localDay = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
/* ---- insights: small hand-drawn SVG charts (no library) */
function barsChart(days) {
  const W = 640, H = 190, pad = 28, n = days.length, bw = Math.max(8, (W - pad * 2) / n - 8);
  const max = Math.max(1, ...days.map(d => Math.max(d.agent + d.you, d.target || 0)));
  const y = v => H - 24 - (H - 50) * v / max;
  const xs = i => pad + i * ((W - pad * 2) / n) + 4;
  const bars = days.map((d, i) => {
    const a = d.agent, u = d.you, x = xs(i);
    return `<g><title>${d.d}: ${a + u} sent (${u} by you) · target ${d.target ?? "–"}</title>
      <rect x="${x}" y="${y(a)}" width="${bw}" height="${H - 24 - y(a)}" rx="3" fill="var(--brand)"/>
      <rect x="${x}" y="${y(a + u)}" width="${bw}" height="${y(a) - y(a + u)}" rx="3" fill="#a5b4fc"/>
      ${a + u ? `<text x="${x + bw / 2}" y="${y(a + u) - 4}" font-size="10" text-anchor="middle" fill="var(--ink)">${a + u}</text>` : ""}
      ${d.target ? `<line x1="${x - 2}" x2="${x + bw + 2}" y1="${y(d.target)}" y2="${y(d.target)}" stroke="var(--warn)" stroke-width="2" stroke-dasharray="3 2"/>` : ""}
      <text x="${x + bw / 2}" y="${H - 8}" font-size="10" text-anchor="middle" fill="var(--muted)">${d.d.slice(8)}/${d.d.slice(5, 7)}</text></g>`;
  }).join("");
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">${bars}</svg>
    <div class="small muted"><span style="color:var(--brand)">■</span> by the agent &nbsp; <span style="color:#a5b4fc">■</span> by you &nbsp;
    <span style="color:var(--warn)">- -</span> that day's target</div>`;
}
function funnelChart(f) {
  const max = Math.max(1, f[0][1]);
  return f.map(([l, v], i) => `<div class="row small" style="margin:6px 0;gap:10px"><span style="width:130px">${esc(l)}</span>
    <div style="flex:1;background:var(--soft);border-radius:6px;height:18px;overflow:hidden"><div style="width:${Math.max(1.5, 100 * v / max)}%;height:100%;background:${["#c7d2fe", "#a5b4fc", "var(--brand)", "#34d399", "var(--good)", "#065f46"][i]}"></div></div>
    <b style="width:52px;text-align:right">${v}</b><span class="muted" style="width:48px;text-align:right">${i ? (f[i - 1][1] ? Math.round(100 * v / f[i - 1][1]) + "%" : "–") : ""}</span></div>`).join("");
}
function hoursChart(hs) {
  const max = Math.max(1, ...hs.map(h => h.sent));
  return `<div style="display:flex;align-items:flex-end;gap:2px;height:80px">${hs.map(h => `<div title="${h.h}:00 · ${h.sent} sent · ${h.replied} replied"
    style="flex:1;background:${h.sent ? "var(--brand)" : "var(--soft)"};opacity:${h.sent ? 0.35 + 0.65 * (h.sent ? h.replied / h.sent : 0) : 1};height:${Math.max(3, 80 * h.sent / max)}px;border-radius:3px 3px 0 0"></div>`).join("")}</div>
    <div class="row small muted" style="justify-content:space-between"><span>0:00</span><span>6:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div>
    <div class="small muted">Bar height = applications sent at that hour; darker = more of them got a reply.</div>`;
}
function insightsCards(I) {
  if (!I) return "";
  const best = I.portals.filter(p => p.sent >= 5)[0];
  const A = I.agent, W = I.week;
  return `<div class="grid g4" style="margin-bottom:16px">
    <div class="card kpi"><div class="v">${W.interviews}<span class="muted" style="font-size:16px"> / ${W.goal}</span></div><div class="l">Tests + interviews this week</div><div class="d">${W.sent} sent this week</div></div>
    <div class="card kpi"><div class="v">${best ? esc(siteName(best.site)) : "–"}</div><div class="l">Best converting site</div><div class="d">${best ? `${best.interview_rate}% interviews · ${best.reply_rate}% reply (${best.sent} sent)` : "shows after 5 sent on one site"}</div></div>
    <div class="card kpi"><div class="v">${A.success_rate ?? "–"}${A.success_rate != null ? "%" : ""}</div><div class="l">Agent success (7 days)</div><div class="d">${A.sent} sent of ${A.attempted} tried${A.avg_secs ? ` · ${A.avg_secs} s each` : ""}</div></div>
    <div class="card kpi"><div class="v">${W.streak}</div><div class="l">Days in a row at target</div><div class="d">today's target ${OV.ramp.target}</div></div></div>
  <div class="grid g3 top-grid" style="margin-bottom:16px">
    <div class="card" style="grid-column:span 2"><h3>Applications per day <span class="sub">last ${I.days.length} days</span></h3>${barsChart(I.days)}</div>
    <div class="card"><h3>The funnel <span class="sub">from found to offer</span></h3>${funnelChart(I.funnel)}
      <div class="small muted" style="margin-top:8px">The % is the step from the line above. Replies take 1–3 weeks, so recent days fill in later.</div></div></div>
  <div class="grid g3 top-grid" style="margin-bottom:16px">
    <div class="card" style="grid-column:span 2;padding:0"><h3 style="padding:16px 18px 0">Which site converts best <span class="sub">ranked by interview rate</span></h3>
      <table><thead><tr><th>Site</th><th>Sent</th><th>Any reply</th><th>Received</th><th>Rejected</th><th>Test / interview</th><th>Offer</th><th>Reply rate</th><th>Interview rate</th><th>Days to reply</th></tr></thead><tbody>
      ${I.portals.map(p => `<tr><td>${esc(siteName(p.site))}</td><td>${p.sent}</td><td>${p.replied}</td><td>${p.ack}</td><td>${p.rej}</td><td><b>${p.pos}</b></td><td>${p.offer}</td>
        <td><div style="background:var(--soft);border-radius:4px;width:70px;height:8px;display:inline-block;vertical-align:middle"><div style="width:${p.reply_rate}%;height:100%;background:var(--info);border-radius:4px"></div></div> ${p.reply_rate}%</td>
        <td><b style="color:${p.interview_rate ? "var(--good)" : "inherit"}">${p.interview_rate}%</b>${p.sent < 20 ? ` <span class="muted small">early</span>` : ""}</td><td>${p.days_to_reply ?? "–"}</td></tr>`).join("")}</tbody></table></div>
    <div class="card"><h3>By role family</h3>${I.families.map(f => `<div class="row small" style="padding:6px 0;border-bottom:1px dashed var(--line)">
        <span>${esc(f.family)}</span><span class="spacer"></span><span class="muted">${f.sent} sent · ${f.replied} replies ·</span>&nbsp;<b>${f.pos} interview${f.pos === 1 ? "" : "s"}</b></div>`).join("") || `<div class="muted small">Shows after the first applications.</div>`}
      <h3 style="margin-top:18px">Best time to apply</h3>${hoursChart(I.hours)}</div></div>
  <div class="card" style="margin-bottom:16px"><h3>Why applications didn't go out <span class="sub">last 7 days: the top reasons, so the next fix is obvious</span></h3>
    <div class="grid g4">${A.reasons.map(([r, n]) => `<div class="stat"><div class="n">${n}</div><div class="l">${esc(r)}</div></div>`).join("") || `<div class="muted small">Nothing went wrong this week.</div>`}</div></div>`;
}

PAGES.tracker = async () => {
  const [t, I] = await Promise.all([api(`/api/tracker${trackerDay ? `?day=${trackerDay}` : ""}`), api("/api/insights").catch(() => null)]);
  const today = localDay();
  return `${trackerDay ? "" : insightsCards(I)}<div class="grid g4" style="margin-bottom:16px">
    <div class="card kpi"><div class="v">${t.today}</div><div class="l">Sent today</div><div class="d">${t.attempts_today} attempts today · target ${OV.ramp.target}</div></div>
    <div class="card kpi"><div class="v">${t.week}</div><div class="l">Sent this week</div></div>
    <div class="card kpi"><div class="v">${t.all}</div><div class="l">Sent in total</div></div>
    <div class="card"><h3>${trackerDay ? esc(trackerDay) : "Today"} by source</h3>${t.by_source.map(s => `<div class="row small" style="margin-bottom:6px">
      <span>${esc(siteName(s.channel))}</span><span class="spacer"></span><b>${s.n}</b></div>`).join("") || `<div class="muted small">Nothing sent yet</div>`}</div></div>
  <div class="grid g3 top-grid">
    <div class="card" style="grid-column:span 2;padding:0">
      <div class="row" style="padding:16px 18px 6px"><h3 style="margin:0">${trackerDay ? `Sent on ${esc(trackerDay)}` : "Every application sent"}</h3><span class="spacer"></span>
        ${trackerDay ? `<button class="btn link sm" id="t-all">show all days</button>` : ""}<button class="btn ghost sm" id="t-csv">Export CSV</button></div>
      ${t.rows.length ? `<table><thead><tr><th>Sent</th><th>Role</th><th>Where</th><th>Proof</th><th>Reply</th></tr></thead><tbody>
      ${t.rows.map(r => `<tr class="click" data-open="${r.id}"><td class="small">${esc(when(r.applied_at))}<div class="muted">by ${r.by}${r.via ? ` · ${esc(r.via)}` : ""}</div></td>
        <td><div class="t">${esc(r.title)}</div><div class="s">${esc(r.company)}</div></td>
        <td class="small">${esc(placeName(r.apply_url || r.url, r.company) || siteName(r.channel))}</td>
        <td class="small" style="max-width:280px">${r.proof ? `“${esc(r.proof)}”` : r.by === "you" ? `<span class="muted">${r.via && r.via.includes("@") ? `confirmed by email (${esc(r.inbox)})` : "marked by you"}</span>` : `<span class="muted">confirmation seen</span>`}
          ${r.screenshot_url ? `<div><a href="${r.screenshot_url}" target="_blank" onclick="event.stopPropagation()">screenshot ↗</a></div>` : ""}</td>
        <td>${r.reply ? (r.reply.gmail_url
              ? `<a href="${esc(r.reply.gmail_url)}" target="_blank" onclick="event.stopPropagation()" title="From ${esc(r.reply.from_addr || "")} · in ${esc(r.reply.account || "")} — click to open the email">${chip(STATUS, r.reply.category === "recruiter_outreach" ? "approved" : r.reply.category)} <span class="small">✉ view</span></a><div class="muted small">${esc((r.reply.account || "").split("@")[0])} · ${esc(senderName(r.reply.from_addr))}</div>`
              : chip(STATUS, r.reply.category === "recruiter_outreach" ? "approved" : r.reply.category))
            : chip(STATUS, r.status)}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty"><b>Nothing sent ${trackerDay ? "that day" : "yet"}</b>Turn on Auto-apply, or click Apply on a job.</div>`}</div>
    <div class="card"><h3>Per day</h3>${t.days.map(d => `<div class="row small" style="padding:7px 0;border-bottom:1px dashed var(--line);cursor:pointer" data-day="${esc(d.d)}">
      <span>${esc(d.d === today ? "Today" : d.d)}</span><span class="spacer"></span><b>${d.n}</b><span class="muted">${d.by_you ? `(${d.by_you} by you)` : ""}</span></div>`).join("") ||
      `<div class="muted small">Your daily totals appear here.</div>`}
      <p class="small muted" style="margin-top:12px">An application only counts after the site shows its confirmation; anything unconfirmed goes to Needs you.</p></div></div>`;
};
AFTER.tracker = () => {
  $$("[data-day]").forEach(d => d.onclick = () => { trackerDay = d.dataset.day; render(false); });
  const all = $("#t-all"); if (all) all.onclick = () => { trackerDay = ""; render(false); };
  $("#t-csv").onclick = async () => { const t = await api(`/api/tracker${trackerDay ? `?day=${trackerDay}` : ""}`);
    csv(`applications-sent${trackerDay ? "-" + trackerDay : ""}.csv`, t.rows.map(r => ({sent: r.applied_at, company: r.company, role: r.title,
      location: r.location, where: r.apply_url || r.url, by: r.by, proof: r.proof, status: r.status}))); };
};

PAGES.applications = async () => {
  const f = filters.apps;
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const rows = await api(`/api/applications?${qs}`);
  const groups = [["", "All"], ["applied,acknowledged", "Sent"], ["assessment,interview,offer", "Interviews & offers"],
    ["rejected", "Rejected"], ["approved", "Queued"], ["needs_you,awaiting_approval", "Waiting on you"], ["skipped", "Skipped"]];
  return `<div class="filters">${groups.map(([v, l]) => `<button class="fchip ${f.status === v ? "on" : ""}" data-st="${v}">${l}</button>`).join("")}
    <span class="spacer"></span><input class="input" id="a-q" placeholder="Search company or role" value="${esc(f.q)}" style="width:220px">
    <button class="btn ghost sm" id="a-csv">Export CSV</button></div>
  <div class="card" style="padding:0">${rows.length ? `<table><thead><tr><th>Role</th><th>Status</th><th>Site</th><th>Score</th><th>Applied</th><th>Last update</th></tr></thead><tbody>
    ${rows.map(a => `<tr class="click" data-open="${a.id}"><td><div class="t">${esc(a.title)}</div><div class="s">${esc(a.company)} · ${esc(a.location || "")}</div></td>
      <td>${chip(STATUS, a.status)}</td><td>${esc(siteName(a.channel))}</td><td>${scoreTag(a.score)}</td>
      <td class="small">${esc(when(a.applied_at))}</td><td class="small muted">${esc((a.note || "").slice(0, 60))}<div>${esc(ago(a.updated_at))}</div></td></tr>`).join("")}
    </tbody></table>` : `<div class="empty"><b>No applications here yet</b>Run now > Find jobs, approve a few, and they appear here.</div>`}</div>`;
};
AFTER.applications = () => {
  $$("[data-st]").forEach(b => b.onclick = () => { filters.apps.status = b.dataset.st; render(false); });
  let t; $("#a-q").oninput = e => { clearTimeout(t); t = setTimeout(() => { filters.apps.q = e.target.value; render(false); $("#a-q").focus(); }, 350); };
  $("#a-csv").onclick = async () => csv("applications.csv", await api("/api/applications?limit=2000"));
};

PAGES.questions = async () => {
  const qs = await api("/api/questions"), ask = qs.filter(q => !q.answer && !q.draft), draft = qs.filter(q => !q.answer && q.draft),
    bank = qs.filter(q => q.answer);
  const meta = q => `<div class="small muted">seen ${q.seen}×${q.last_company ? ` · last at ${esc(q.last_company)}` : ""} · first ${esc(ago(q.created_at))}</div>`;
  return `<div class="callout" style="margin-bottom:16px"><b>Your answer bank.</b> Every new question the agent meets on a form lands here.
    When it can answer from your resume, it writes the answer, uses it, and lists it under <i>Drafted</i> for you to check.
    Whatever you save here is reused on every similar question (same facts, wording adapted), so all companies get consistent answers.
    Jobs waiting on a question go out again automatically once you answer.</div>
  <div class="card"><h3>Needs your answer <span class="sub">${ask.length} · jobs wait for these</span></h3>
    ${ask.length ? ask.map(q => `<div class="qcard"><div class="t">${esc(q.question)}</div>${meta(q)}
      <textarea class="input" id="q-${q.id}" placeholder="Your answer: the agent reuses it for every similar question"></textarea>
      <div class="row" style="margin-top:6px"><button class="btn sm" data-q="${q.id}">Save answer</button></div></div>`).join("")
      : `<div class="empty"><b>Nothing waiting</b>New ones appear here as the agent applies.</div>`}</div>
  <div class="card" style="margin-top:16px"><h3>Drafted by the agent from your resume <span class="sub">${draft.length} · already used, edit or keep</span></h3>
    ${draft.length ? draft.map(q => `<div class="qcard"><div class="t">${esc(q.question)}</div>${meta(q)}
      <textarea class="input" id="q-${q.id}">${esc(q.draft)}</textarea>
      <div class="row" style="margin-top:6px"><button class="btn sm" data-q="${q.id}">Save my version</button>
        <button class="btn sm ghost" data-qkeep="${q.id}">Looks good, keep it</button></div></div>`).join("")
      : `<div class="empty"><b>No drafts</b>When a form asks something new, the agent's answer shows here.</div>`}</div>
  <div class="card" style="margin-top:16px"><h3>Saved answers <span class="sub">${bank.length} · reused everywhere</span></h3>
    ${bank.length ? bank.map(q => `<div class="qcard"><div class="t">${esc(q.question)}</div>${meta(q)}
      <textarea class="input" id="q-${q.id}">${esc(q.answer)}</textarea>
      <div class="row" style="margin-top:6px"><button class="btn sm ghost" data-q="${q.id}">Update</button></div></div>`).join("")
      : `<div class="empty"><b>None yet</b></div>`}</div>`;
};
AFTER.questions = () => {
  $$("[data-q]").forEach(b => b.onclick = () => {
    const v = $(`#q-${b.dataset.q}`).value.trim(); if (!v) return toast("Type an answer first", true);
    act(`/api/questions/${b.dataset.q}/answer`, {answer: v}, "Saved to your answer bank. Similar questions will get this answer.");
  });
  $$("[data-qkeep]").forEach(b => b.onclick = () =>
    act(`/api/questions/${b.dataset.qkeep}/answer`, {keep_draft: true}, "Kept. It's now a saved answer."));
};

let careersQ = "", careersOnlyOpen = true;
PAGES.careers = async () => {
  const d = await api("/api/careers");
  const ql = careersQ.toLowerCase();
  const rows = d.companies.filter(c => (!careersOnlyOpen || c.open || c.applied) && (!ql || c.company.toLowerCase().includes(ql)));
  return `${roleBar()}
  <div class="callout" style="margin-bottom:16px"><b>Hands-off.</b> Every opening found here is listed in <a href="#/jobs">Jobs</a> with all
    other jobs, and the agents apply to it. The company directory grows every day from Common Crawl (a free public archive of the web
    that lists company job boards worldwide); boards are read through their free public job lists, several at a time. It also follows by itself: every careers-page search hit, and every LinkedIn / Indeed / Naukri job whose application lives on the company's own
    board (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Keka, Darwinbox, Zoho Recruit, Freshteam). Their open roles are
    read every few hours; the ones that fit you show up in Jobs and are applied to on the company's own site.</div>
  <div class="grid g4" style="margin-bottom:16px">
    <div class="card stat"><div class="n">${d.followed.toLocaleString()}</div><div class="l">company job boards in the directory
      <span class="small">(${(d.directory.checked || 0).toLocaleString()} checked so far)</span></div></div>
    <div class="card stat"><div class="n">${d.hiring_for_you}</div><div class="l">hiring for your roles now</div></div>
    <div class="card stat"><div class="n">${d.open_roles}</div><div class="l">open roles for you</div></div>
    <div class="card stat"><div class="n">${d.applied}</div><div class="l">applications sent there</div></div></div>
  <div class="filters"><input class="input" id="cq" placeholder="Search company" value="${esc(careersQ)}" style="max-width:280px">
    <label class="small"><input type="checkbox" id="c-open" ${careersOnlyOpen ? "checked" : ""}> only companies with roles for you</label>
    <span class="spacer"></span><button class="btn ghost sm" data-run="grow_directory">Find more companies now</button>
    <button class="btn ghost sm" data-run="discover">Check careers pages now</button></div>
  <div class="card" style="padding:0"><table><thead><tr><th>Company</th><th>Careers system</th><th>Open for you</th><th>Sent</th><th>Last new role</th><th></th></tr></thead><tbody>
    ${rows.slice(0, 400).map(c => `<tr><td><b>${esc(c.company)}</b></td><td class="small">${esc(siteName(c.ats) || c.ats || "")}</td>
      <td>${c.open ? `<a href="#" data-cjobs="${esc(c.company)}">${c.open} role${c.open > 1 ? "s" : ""}</a>${c.in_line ? ` <span class="small muted">(${c.in_line} in line)</span>` : ""}` : `<span class="muted">0</span>`}</td>
      <td>${c.applied || ""}</td><td class="small muted">${c.last_found ? esc(ago(c.last_found)) : ""}</td>
      <td class="small">${c.careers ? `<a href="${safeUrl(c.careers)}" target="_blank" rel="noopener">Careers page ↗</a>` : ""}
        ${c.board ? ` · <a href="${safeUrl(c.board)}" target="_blank" rel="noopener">Job board ↗</a>` : ""}</td></tr>`).join("") ||
      `<tr><td colspan="6"><div class="empty"><b>Nothing here yet</b>Companies appear as the agent finds them (it checks every few hours).</div></td></tr>`}
  </tbody></table></div>
  <details style="margin-top:16px"><summary class="small muted">Add a company yourself (optional)</summary>
    <div class="inputrow" style="margin-top:8px"><input class="input" id="c-url" placeholder="https://company.com/careers  or  https://jobs.lever.co/company">
    <button class="btn" id="c-add">Follow</button></div></details>`;
};
AFTER.careers = () => {
  $$("[data-rolefilter]").forEach(c => c.onclick = () => { filters.jobs.q = c.dataset.rolefilter; filters.jobs.view = "all"; location.hash = "#/jobs"; });
  $$("[data-cjobs]").forEach(a => a.onclick = e => { e.preventDefault(); filters.jobs.q = a.dataset.cjobs; filters.jobs.view = "all"; location.hash = "#/jobs"; });
  const cq = $("#cq"); cq.oninput = () => { careersQ = cq.value; clearTimeout(cq._t); cq._t = setTimeout(() => render(), 300); };
  $("#c-open").onchange = e => { careersOnlyOpen = e.target.checked; render(); };
  const add = async () => { const url = $("#c-url").value.trim();
    const r = await act("/api/companies", {url}); if (r) toast(`Following ${r.added}`); };
  $("#c-add").onclick = add; $("#c-url").onkeydown = e => e.key === "Enter" && add();
};

/* ---- Up next: the job being applied right now, and the next ones in the exact order the agent takes them */
let UN_PREV = {cur: null, keys: []}, UN_TIMER = null, UN_SIZE = 0;
const STAGES = ["Opening the job", "Filling the form", "Checking it went through"];
function upNextView(d) {
  const C = d.current, med = d.median_secs || 60;
  const stIdx = C ? Math.max(0, STAGES.indexOf(C.stage)) : 0;
  const pct = C ? Math.min(96, Math.round(100 * (stIdx / STAGES.length + Math.min(1, C.elapsed / Math.max(30, med)) / STAGES.length))) : 0;
  const isNew = C && UN_PREV.cur !== C.app_id;
  const now = C ? `<div class="un-now ${isNew ? "un-promote" : ""}" data-key="${C.app_id}">
      <div class="un-now-head"><span class="un-pulse"></span><span class="un-label">NOW APPLYING</span><span class="spacer"></span>
        <span class="small muted">${fmtSecs(C.elapsed)} · step ${C.step}</span></div>
      <div class="un-title">${esc(C.title)}</div>
      <div class="un-sub">${esc(C.company)} · ${esc(siteName(C.site))}${C.location ? " · " + esc(C.location) : ""}</div>
      <div class="un-stages">${STAGES.map((s, i) => `<div class="un-stage ${i < stIdx ? "done" : i === stIdx ? "on" : ""}"><i></i><span>${s}</span></div>`).join("")}</div>
      <div class="un-bar"><i style="width:${pct}%"></i></div>
      <div class="un-last">${esc(C.last || "")}</div>
      ${C.fields.length ? `<div class="un-fields">${C.fields.map(f => `<span class="un-field ${f.you ? "you" : ""}"><b>${esc(f.q)}</b> ${esc(f.v)}</span>`).join("")}</div>` : ""}
      <div class="row" style="gap:8px;margin-top:12px"><button class="btn sm ghost" data-watch-app="${C.app_id}">Watch in Edge</button>
        <button class="btn sm ghost" data-un-didmyself="${C.app_id}">I applied myself</button>
        <button class="btn sm ghost" data-un-skipnow="${C.app_id}">Skip this one</button></div></div>`
    : `<div class="un-now idle"><div class="un-now-head"><span class="un-label">${d.batch_on ? "STARTING THE NEXT ONE" : "AGENT IS OFF"}</span></div>
      <div class="un-title" style="font-size:18px">${d.batch_on ? esc(d.why_waiting && !/^pausing/.test(d.why_waiting) ? d.why_waiting : "The next job below starts in a moment") : "Press <b>Apply to today's jobs</b> to start: it takes the jobs below, top first"}</div></div>`;
  const unCard = (j, i, later) => `<div class="un-card ${!later && !UN_PREV.keys.includes(j.app_id) ? "un-enter" : ""} ${i === 0 && !later ? "un-first" : ""} ${later ? "un-later" : ""}" data-key="${j.app_id}" draggable="${!later}" style="animation-delay:${Math.min(i, 6) * 40}ms">
      <div class="un-grip" title="${later ? "" : "Drag to change the order"}">${later ? "🕐" : "⠿"}</div><div class="un-n">${later ? "–" : i + 1}</div>
      <div class="logo" style="background:${SITE_COLORS[j.site] || "#6366f1"}">${esc((j.company || "?")[0].toUpperCase())}</div>
      <div class="grow"><div class="t"><a href="${safeUrl(j.url)}" target="_blank" rel="noopener" draggable="false" style="color:inherit">${esc(j.title)}</a>
          ${i === 0 && !later ? `<span class="chip info" style="margin-left:6px">next</span>` : ""}${j.yours ? `<span class="chip good" style="margin-left:6px">your order</span>` : ""}${j.when ? `<span class="chip" style="margin-left:6px">${esc(j.when)}</span>` : ""}</div>
        <div class="meta">${esc(j.company)} · ${esc(j.location || "Location not listed")}${j.remote ? " · Remote" : ""} · ${esc(siteName(j.site))}</div>
        <div class="why">${(j.why || []).slice(0, 3).map(esc).join(" · ")}</div></div>
      <div class="un-act">${i && !later ? `<button class="btn sm ghost" data-un-next="${j.app_id}" title="Put it at the top">Do this next</button>` : ""}
        <button class="btn sm un-remove" data-un-remove="${j.app_id}" title="Not for you: it won't be applied to">✕ Remove</button></div></div>`;
  const list = d.next.map((j, i) => unCard(j, i)).join("");
  const laterHtml = (d.later || []).length ? `<div class="un-head" style="margin-top:22px"><h3>🕐 Waiting for tomorrow <span class="sub">${d.later_total} ready, but their site hit today's safety limit · they go out tomorrow</span></h3></div>
      <div class="un-list">${d.later.map((j, i) => unCard(j, i, true)).join("")}</div>` : "";
  return `<div class="un-wrap">${now}
    <div class="un-head"><h3>Up next <span class="sub">the next ${d.next.length} of ${d.total} ready, in the order the agent takes them · drag to reorder · remove any before it gets there</span></h3>
      <span class="spacer"></span><label class="small muted">keep ready <select class="input" id="un-size" style="width:90px;padding:4px 8px">${[25, 50, 100, 200].map(n =>
        `<option ${n === (UN_SIZE || d.size) ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      ${d.held.length ? `<span class="small muted">held back: ${d.held.map(([k, n]) => `${esc(k)} ${n}`).join(" · ")}</span>` : ""}</div>
    <div class="un-list" id="un-list">${list || `<div class="card"><div class="empty"><b>${laterHtml ? "Nothing can go right now" : "Nothing in line yet"}</b>${laterHtml ? "Everything ready is on a site at today's limit (below). They go out tomorrow; meanwhile the search agent finds more worldwide." : "The search agent is finding more jobs worldwide."}</div></div>`}</div>
    ${laterHtml}
    <div class="un-trash" id="un-trash">✕ Drop here to remove it: it won't be applied to</div></div>`;
}

PAGES.jobs = async () => {
  if (filters.jobs.view === "next") {
    const d = await api(`/api/upnext${UN_SIZE ? `?n=${UN_SIZE}` : ""}`);
    const views = [["next", "Up next"], ["matched", "Matches for you"], ["inline", "In line to send"], ["new", "Being scored"], ["applied", "Applied"], ["rejected", "Not a fit"], ["all", "All jobs"]];
    const html = `<div class="filters">${views.map(([v, l]) => `<button class="fchip ${filters.jobs.view === v ? "on" : ""}" data-view="${v}">${l}${v === "next" ? ` <b>${d.total}</b>` : ""}</button>`).join("")}</div>${upNextView(d)}`;
    UN_PREV = {cur: d.current ? d.current.app_id : null, keys: d.next.map(j => j.app_id)};
    return html;
  }
  const f = filters.jobs, qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const auto = jobsFirstLoad ? "&auto=1" : ""; jobsFirstLoad = false;
  const d = await api(`/api/jobs?${qs}${auto}`), rows = d.jobs, c = d.counts;
  const views = [["next", "Up next"], ["matched", "Matches for you"], ["inline", "In line to send"], ["new", "Being scored"], ["applied", "Applied"], ["rejected", "Not a fit"], ["all", "All jobs"]];
  const searching = d.searching.length ? `<span class="searching">New jobs appear here as they're found</span>` : "";
  const banner = f.view === "matched" && rows.length ? `<div class="callout" style="margin-bottom:14px;display:flex;gap:12px;align-items:center">
      <div class="grow">${OV.bot_on ? "<b>Auto-apply is ON.</b> These go out automatically, best match first, within today's limit." :
      "Press the purple button to send today's whole batch in one go, or click <b>Apply</b> on any job."}</div>
      ${OV.bot_on ? "" : `<button class="btn good sm" id="j-all">Apply to all ${c.matched} matches</button>`}
      <button class="btn super" data-super="1">${superText().t}</button></div>` : "";
  const item = j => {
    const st = j.app_status, done = ["applied", "acknowledged", "assessment", "interview", "offer", "rejected"].includes(st);
    const where = siteName(j.source) + (j.ats && j.ats !== j.source && !(j.source === "career_page" && j.ats === "other") ?
      ` → applies on ${["greenhouse", "lever", "ashby", "workable", "smartrecruiters", "other"].includes(j.ats) ? `${j.company}'s official job board` : siteName(j.ats)}` : "");
    return `<div class="job"><div class="logo" style="background:${SITE_COLORS[j.source] || "#6366f1"}">${esc((j.company || "?")[0].toUpperCase())}</div>
      <div class="grow"><div class="t"><a href="${safeUrl(j.url)}" target="_blank" rel="noopener" style="color:inherit">${esc(j.title)}</a></div>
        <div class="meta">${esc(j.company)} · ${esc(j.location || "Location not listed")}${j.is_remote ? " · Remote" : ""} · ${esc(where)} · found ${esc(ago(j.found_at))}</div>
        ${j.score_reason ? `<div class="why">${esc(j.score_reason.slice(0, 260))}</div>` : ""}
        <div class="small" style="margin-top:6px">${viewLinks(j)}</div>
        ${(st === "needs_you" || st === "skipped") && j.app_note ? `<div class="why" style="color:var(--warn)">${esc(j.app_note)}${st === "skipped" ? " · click Apply to send it anyway" : ""}</div>` : ""}</div>
      <div class="jside">${j.score != null && j.verdict !== "new" ? scoreTag(j.score) : j.app_status ? "" : `<span class="chip info">being checked</span>`}
        ${done ? chip(STATUS, st) + (j.app_id ? `<button class="btn sm link" data-open="${j.app_id}">details</button>` : "")
        : st === "approved" ? `${""}${(OV.extension && OV.extension.current && OV.extension.current.title === j.title && OV.extension.current.company === j.company)
            ? `<span class="chip info"><span class="spin"></span> Applying now in your Edge</span>` : chip(STATUS, st)}
            ${j.app_note ? `<div class="small muted" style="max-width:220px;text-align:right">${esc(j.app_note.slice(0, 140))}</div>` : ""}
            <div class="row"><button class="btn sm ghost" data-jdone="${j.id}">I applied myself</button>
            <button class="btn sm link" data-jskip="${j.id}" title="Not for you, closed, or not going ahead: take it out of the loop">Remove</button>
            <button class="btn sm link" data-open="${j.app_id}">details</button></div>`
        : `<div class="row"><button class="btn sm" data-japply="${j.id}"${j.verdict === "rejected" ? ` data-unfit="${esc(j.score_reason || "marked not a fit")}"` : ""}>Apply</button>
           <button class="btn sm ghost" data-jdone="${j.id}" title="You applied on your own: mark it sent and move on">I applied</button>
           <button class="btn sm link" data-jskip="${j.id}" title="Not for you, closed, or not going ahead: take it out of the loop">Remove</button></div>`}</div></div>`;
  };
  return `${roleBar(d)}${OV.extension && OV.extension.mode === "extension" && !OV.extension.connected ? extCard() : ""}<div class="filters">${views.map(([v, l]) => `<button class="fchip ${f.view === v ? "on" : ""}" data-view="${v}">${l} <b>${c[v] ?? ""}</b></button>`).join("")}
      <span class="spacer"></span>${searching}</div>
    <div class="filters"><input class="input" id="j-q" placeholder="Search role, company or city" value="${esc(f.q)}" style="width:260px">
      <select class="input" id="j-src"><option value="">All sources</option><option value="careers" ${f.source === "careers" ? "selected" : ""}>Company careers pages (all)</option>${d.sources.map(x => `<option value="${esc(x)}" ${f.source === x ? "selected" : ""}>${esc(siteName(x))}</option>`).join("")}</select>
      <label class="row small"><input type="checkbox" id="j-rem" ${f.remote ? "checked" : ""}> Remote only</label>
      <span class="spacer"></span></div>
    ${banner}
    <div class="card" style="padding:0">${rows.length ? rows.map(item).join("") :
      `<div class="empty"><b>${d.searching.length ? "Searching right now..." : f.view === "matched" ? "No matches yet" : "Nothing here"}</b>
      ${d.searching.length ? "The first jobs usually appear within a few minutes." : "The search runs automatically every few hours. Add company career pages to find more."}</div>`}</div>`;
};
let jobsFirstLoad = true;
function roleBar(d) {
  const key = OV.settings.keys.SERPER_API_KEY, roles = (d && d.roles) || OV.roles;
  const last = d && d.last_search ? ago(new Date(d.last_search * 1000).toISOString()) : "never";
  const busy = (d && d.searching.length) || (OV.searching || []).length;
  return `<div class="card" style="margin-bottom:16px"><div class="row wrap">
      <div class="grow"><div class="small muted">Searching worldwide for</div>
        <div class="row wrap" style="gap:6px;margin-top:6px">${roles.map(r => `<span class="chip brand" style="cursor:pointer;font-size:13px" data-rolefilter="${esc(r)}">${esc(r)}</span>`).join("")}
        <a href="#/settings" class="small">edit roles</a></div>
        <div class="small muted" style="margin-top:8px">Company career pages${key ? "" : " (needs Serper key)"} · LinkedIn · Naukri · Indeed · Google Jobs ·
          ${busy ? "<b>searching now...</b>" : `last searched ${esc(last)}, refreshes by itself`}</div></div>
      <button class="btn ghost" data-run="search">Refresh now</button></div>
    ${key ? "" : `<div class="callout warn" style="margin-top:10px">Company career pages worldwide need the free <b>SERPER_API_KEY</b>. Until then: LinkedIn, Naukri, Indeed, Google Jobs.</div>`}</div>`;
}
AFTER.jobs = () => {
  $$("[data-view]").forEach(b => b.onclick = () => { filters.jobs.view = b.dataset.view; render(false); });
  clearTimeout(UN_TIMER);
  if (filters.jobs.view === "next") {
    const go = async (body, el, msg) => {
      if (el) { el.classList.add("un-leave"); await sleep(280); }            // the card slides away, the rest move up
      try { await api("/api/admin", body); if (msg) toast(msg); } catch (e) { toast(e.message, true); }
      render(true);
    };
    $$("[data-un-remove]").forEach(b => b.onclick = () => go({action: "skip", id: b.dataset.unRemove}, b.closest(".un-card"), "Removed: it won't be applied to"));
    $$("[data-un-next]").forEach(b => b.onclick = () => go({action: "next", id: b.dataset.unNext}, null, "Moved to the top: it goes next"));
    $$("[data-un-skipnow]").forEach(b => b.onclick = () => go({action: "skip_current", app_id: b.dataset.unSkipnow}, b.closest(".un-now"), "Skipped: on to the next one"));
    $$("[data-un-didmyself]").forEach(b => b.onclick = () => go({action: "mark_applied", id: b.dataset.unDidmyself}, b.closest(".un-now"), "Marked as applied by you: it's in your Sent tracker, on to the next one"));
    $$("[data-watch-app]").forEach(b => b.onclick = () => api(`/api/ext/watch/${b.dataset.watchApp}`, {}).then(() => toast("Bringing its tab to the front")));
    // drag and drop: reorder (the agent takes them in exactly this order), drop on "Now applying" = next, drop on the bin = remove
    let drag = null;
    const list = $("#un-list"), trash = $("#un-trash"), now = $(".un-now");
    $$(".un-card").forEach(c => {
      c.ondragstart = e => { drag = c; c.classList.add("dragging"); document.body.classList.add("un-dragging"); clearTimeout(UN_TIMER);
                             e.dataTransfer.effectAllowed = "move"; };
      c.ondragend = () => { c.classList.remove("dragging"); document.body.classList.remove("un-dragging"); drag = null; };
      c.ondragover = e => { e.preventDefault(); if (!drag || drag === c) return; const r = c.getBoundingClientRect();
                            list.insertBefore(drag, e.clientY < r.top + r.height / 2 ? c : c.nextSibling);
                            $$(".un-card .un-n").forEach((n, i) => n.textContent = i + 1); };
    });
    const sz = $("#un-size"); if (sz) sz.onchange = () => { UN_SIZE = +sz.value; render(true); };
    if (list) list.ondrop = e => { e.preventDefault(); go({action: "order", ids: $$(".un-card").map(x => +x.dataset.key)}, null, "Order saved: the agent takes them top to bottom"); };
    if (trash) { trash.ondragover = e => { e.preventDefault(); trash.classList.add("hot"); }; trash.ondragleave = () => trash.classList.remove("hot");
                 trash.ondrop = e => { e.preventDefault(); trash.classList.remove("hot"); if (drag) go({action: "skip", id: drag.dataset.key}, drag, "Removed: it won't be applied to"); }; }
    if (now) { now.ondragover = e => { e.preventDefault(); now.classList.add("hot"); }; now.ondragleave = () => now.classList.remove("hot");
               now.ondrop = e => { e.preventDefault(); now.classList.remove("hot"); if (drag) go({action: "next", id: drag.dataset.key}, drag, "It goes next"); }; }
    UN_TIMER = setTimeout(() => { if (route === "jobs" && filters.jobs.view === "next" && !document.body.classList.contains("un-dragging")) render(true); }, 2000);
    return;
  }
  $$("[data-rolefilter]").forEach(c => c.onclick = () => { filters.jobs.q = filters.jobs.q === c.dataset.rolefilter ? "" : c.dataset.rolefilter; render(false); });
  let t; $("#j-q").oninput = e => { clearTimeout(t); t = setTimeout(() => { filters.jobs.q = e.target.value; render(false).then(() => $("#j-q").focus()); }, 350); };
  $("#j-src").onchange = e => { filters.jobs.source = e.target.value; render(false); };
  $("#j-rem").onchange = e => { filters.jobs.remote = e.target.checked ? "1" : ""; render(false); };
  const all = $("#j-all"); if (all) all.onclick = async () => {
    if (!(await ensureResume())) return;
    await act("/api/jobs/apply_matched", {}, "Auto-apply is ON: your matches go out one by one, like a human.");
  };
};

let replyAcct = "", replyDir = "";
PAGES.replies = async () => {
  const all = await api(`/api/replies?account=${encodeURIComponent(replyAcct)}`), rows = all.filter(e => !replyDir || (e.direction || "in") === replyDir);
  const gms = OV.accounts.filter(a => a.key === "gmail");
  const bar = `<div class="filters"><button class="fchip ${!replyAcct ? "on" : ""}" data-racct="">All inboxes</button>
    ${gms.map(g => `<button class="fchip ${replyAcct === g.email ? "on" : ""}" data-racct="${esc(g.email)}">${esc(g.email)}
      ${g.status === "connected" ? "" : " (not connected)"}</button>`).join("")}<span class="spacer"></span>
    ${[["", "In + out"], ["in", "Replies to you"], ["out", "Sent by you"]].map(([v, l]) => `<button class="fchip ${replyDir === v ? "on" : ""}" data-rdir="${v}">${l}</button>`).join("")}</div>`;
  if (!rows.length) return `${bar}<div class="card empty"><b>No job emails yet</b>${gms.some(a => a.status === "connected") ?
    "Every connected inbox is checked every 30 minutes." : "Connect your Gmail accounts in Accounts to track replies automatically."}</div>`;
  return `${bar}<div class="card" style="padding:0"><table><thead><tr><th>When</th><th>Type</th><th>Company</th><th>Subject</th><th>Summary</th><th>Inbox</th></tr></thead><tbody>
    ${rows.map(e => `<tr ${e.application_id ? `class="click" data-open="${e.application_id}"` : ""}><td class="small">${esc(when(e.received_at))}</td>
      <td>${e.direction === "out" ? `<span class="chip">You sent</span>` : chip(STATUS, e.category === "recruiter_outreach" ? "approved" : e.category).replace("Queued", "Recruiter")}</td><td>${esc(e.company || "")}</td>
      <td>${esc(e.subject)}</td><td class="small muted">${esc(e.summary || "")}</td><td class="small muted">${esc(e.account || "")}</td></tr>`).join("")}</tbody></table></div>`;
};
AFTER.replies = () => {
  $$("[data-racct]").forEach(b => b.onclick = () => { replyAcct = b.dataset.racct; render(); });
  $$("[data-rdir]").forEach(b => b.onclick = () => { replyDir = b.dataset.rdir; render(); });
};

PAGES.leads = async () => {
  const rows = await api("/api/leads");
  return `<div class="row" style="margin-bottom:14px"><span class="muted">People posting "we're hiring" on LinkedIn. Feed them to your cold email / calling system.</span>
    <span class="spacer"></span>${OV.settings.keys.SERPER_API_KEY ? `<button class="btn ghost sm" data-run="posts">Find posts now</button>` : ""}
    <button class="btn ghost sm" id="l-csv">Export CSV</button></div>
  <div class="card" style="padding:0">${rows.length ? `<table><thead><tr><th>Person</th><th>Company</th><th>Role</th><th>Post</th><th>Found</th></tr></thead><tbody>
    ${rows.map(l => `<tr><td><div class="t">${esc(l.author)}</div><div class="s">${esc(l.author_title || "")}</div></td><td>${esc(l.company || "")}</td>
      <td>${esc(l.role || "")}</td><td class="small"><a href="${safeUrl(l.post_url)}" target="_blank" rel="noopener">open ↗</a><div class="muted">${esc((l.snippet || "").slice(0, 120))}</div></td>
      <td class="small muted">${esc(ago(l.found_at))}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty"><b>No hiring posts yet</b>${OV.settings.keys.SERPER_API_KEY ? "Searched twice a day." : "Needs a free SERPER_API_KEY in .env."}</div>`}</div>`;
};
AFTER.leads = () => { $("#l-csv").onclick = async () => csv("hiring_post_leads.csv", await api("/api/leads")); };

PAGES.settings = async () => {
  const s = OV.settings;
  const roles = OV.roles || [];
  return `<div class="card" style="margin-bottom:16px"><h3>Your target roles <span class="sub">2-3 keywords · they replace every search</span></h3>
    <div class="row wrap" id="roles-box" style="gap:8px">${roles.map(r => `<span class="rolechip">${esc(r)}<button data-rmrole="${esc(r)}" title="remove">✕</button></span>`).join("")}</div>
    <div class="inputrow" style="margin-top:12px"><input class="input" id="role-new" placeholder="Add a role, e.g. GTM engineer, AI engineer intern, founder's office">
      <button class="btn ghost" id="role-add">Add</button><button class="btn" id="role-save">Save & search now</button></div>
    <p class="small muted" style="margin:8px 0 0">Used for company career pages worldwide, LinkedIn, Naukri, Indeed, Google Jobs and the portals. A job matches when its title has all
      the words of one role (GTM also matches Go-To-Market).</p></div>
  <div class="grid g2"><div class="card"><h3>Applying</h3>
    <div class="setting"><div class="grow"><div class="t">Dry run</div><div class="small muted">Fill forms and take screenshots, but never press submit. Use for testing.</div></div>
      <label class="switch"><input type="checkbox" id="s-dry" ${s.dry_run ? "checked" : ""}><span></span></label></div>
    <div class="setting"><div class="grow"><div class="t">Show the agent's pointer</div><div class="small muted">A purple pointer moves on the agent's tabs, outlines each field and says what it's typing or clicking. Click "Watch" on a running agent to see it.</div></div>
      <label class="switch"><input type="checkbox" id="s-cursor" ${s.show_cursor !== false ? "checked" : ""}><span></span></label></div>
    <div class="setting"><div class="grow"><div class="t">Minimum match score: <b id="s-min-v">${s.min_score}</b></div><div class="small muted">Jobs below this are filtered out.</div></div>
      <input type="range" min="40" max="95" step="5" value="${s.min_score}" id="s-min"></div>
    <div class="setting"><div class="grow"><div class="t">Approve manually for the first</div><div class="small muted">days of the warm-up</div></div>
      <input class="input" type="number" min="0" max="30" id="s-appr" value="${s.approval_days}" style="width:80px"></div>
    <div class="setting"><div class="grow"><div class="t">Where applications happen</div><div class="small muted">Your Edge (new tab per job, your logins) or the agent's own window</div></div>
      <select class="input" id="s-mode"><option value="extension" ${s.mode !== "browser" ? "selected" : ""}>My Edge window (extension)</option>
        <option value="browser" ${s.mode === "browser" ? "selected" : ""}>Agent's own browser window</option></select></div>
    <div class="setting"><div class="grow"><div class="t">Browser</div><div class="small muted">The agent's own separate window (switching means connecting the portals again)</div></div>
      <select class="input" id="s-browser"><option value="msedge" ${s.browser === "msedge" ? "selected" : ""}>Microsoft Edge</option>
        <option value="chrome" ${s.browser !== "msedge" ? "selected" : ""}>Google Chrome</option></select></div>
    <div class="setting"><div class="grow"><div class="t">Speed</div><div class="small muted">One window applies one job at a time in new tabs; fast mode opens 3 windows for company career pages</div></div>
      <select class="input" id="s-par"><option value="1" ${s.parallel <= 1 ? "selected" : ""}>One window, new tab per job</option>
        <option value="3" ${s.parallel > 1 ? "selected" : ""}>Fast: 3 at a time</option></select></div>
    <div class="setting"><div class="grow"><div class="t">Applying hours</div><div class="small muted">When Auto-apply may send applications</div></div>
      <select class="input" id="s-hours">${[[0, 24, "Any time (24 hours)"], [9, 21, "09:00-21:00"], [10, 20, "10:00-20:00"], [8, 23, "08:00-23:00"]].map(([a, b, l]) =>
        `<option value="${a}-${b}" ${s.working_hours[0] === a && s.working_hours[1] === b ? "selected" : ""}>${l}</option>`).join("")}</select></div>
    <div class="setting"><div class="grow"><div class="t">Warm-up ramp</div><div class="small muted">applications per day, day 1, 2, 3... (last number repeats)</div></div>
      <input class="input" id="s-ramp" value="${esc(s.daily_targets.join(", "))}" style="width:230px"></div>
    <button class="btn" id="s-save">Save</button></div>
    <div class="card"><h3>Where the agent applies by itself</h3>
      ${s.all_sites.map(k => `<label class="setting" style="padding:9px 0"><div class="grow">${esc(siteName(k))}</div>
        <label class="switch"><input type="checkbox" data-site="${k}" ${s.auto_sites.includes(k) ? "checked" : ""}><span></span></label></label>`).join("")}
      <p class="small muted">Off = those jobs go to Needs you, for you to apply by hand.</p></div>
    <div class="card"><h3>System check</h3>
      ${OV.health.map(h => `<div class="check ${h.ok ? "ok" : ""}"><span class="dot" style="${!h.ok && h.warn_only ? "background:var(--warn)" : ""}">${h.ok ? "✓" : "!"}</span>
        <div>${esc(h.name)}${h.fix ? `<div class="small" style="color:${h.warn_only ? "var(--warn)" : "var(--bad)"}">${esc(h.fix)}</div>` : ""}</div></div>`).join("")}
      <div class="row" style="margin-top:10px"><button class="btn ghost sm" id="s-notify">Turn on desktop alerts for CAPTCHAs</button></div></div>
    <div class="card"><h3>Keys & models</h3>
      ${Object.entries(s.keys).map(([k, v]) => `<div class="setting" style="padding:8px 0"><div class="grow"><code>${esc(k)}</code></div>${v ? `<span class="chip good">set</span>` : `<span class="chip">not set</span>`}</div>`).join("")}
      <p class="small muted">Scoring: <b>${esc(s.models.fast)}</b> · Applying agent: <b>${esc(s.models.smart)}</b>. Keys live in <code>.env</code>; models in <code>config.yaml</code>.</p></div>
    <div class="card"><h3>Your resume</h3>
      <div class="row"><div class="grow"><b>${esc(OV.resume.name || "none")}</b><div class="small muted">${OV.resume.uploaded_at ? "uploaded " + esc(ago(OV.resume.uploaded_at)) : "from setup"} · ${OV.resume.size_kb} KB
        · ${OV.resume.confirmed ? "used for every application" : "you'll be asked on your first Apply"}</div></div>
        <a class="btn ghost sm" href="/resume.pdf" target="_blank">Preview</a><button class="btn sm" id="s-resume">Replace resume</button></div>
      <p class="small">The agent uploads <a href="/resume.pdf" target="_blank">this resume</a> and only uses facts from
      <code>data/profile.json</code>, <code>data/answers.yaml</code> and your answered Questions.</p>
      ${OV.todos.length ? `<div class="callout warn">Still to fill in answers.yaml: ${OV.todos.map(esc).join(", ")}</div>` : `<span class="chip good">answers complete</span>`}</div></div>`;
};
let draftRoles = null;
AFTER.settings = () => {
  draftRoles = draftRoles || [...(OV.roles || [])];
  const paintRoles = () => { $("#roles-box").innerHTML = draftRoles.map(r => `<span class="rolechip">${esc(r)}<button data-rmrole="${esc(r)}">✕</button></span>`).join("") ||
    `<span class="small muted">No roles yet</span>`; $$("[data-rmrole]").forEach(b => b.onclick = () => { draftRoles = draftRoles.filter(x => x !== b.dataset.rmrole); paintRoles(); }); };
  paintRoles();
  const add = () => { const v = $("#role-new").value.trim(); if (v.length < 2) return; if (!draftRoles.some(x => x.toLowerCase() === v.toLowerCase())) draftRoles.push(v);
    $("#role-new").value = ""; paintRoles(); };
  $("#role-add").onclick = add; $("#role-new").onkeydown = e => e.key === "Enter" && add();
  $("#role-save").onclick = async () => { add(); if (!draftRoles.length) return toast("Add at least one role", true);
    const r = await act("/api/roles", {roles: draftRoles}, "Roles saved. Searching worldwide now: please wait, progress is shown at the top.");
    if (r) { draftRoles = null; filters.jobs = {view: "all", q: "", source: "", remote: ""}; location.hash = "#/jobs"; } };
  $("#s-notify").onclick = async () => { if (!("Notification" in window)) return toast("This browser has no desktop alerts", true);
    const p = await Notification.requestPermission(); toast(p === "granted" ? "Desktop alerts on" : "Alerts were not allowed", p !== "granted"); };
  $("#s-resume").onclick = async () => { if (await pickResume()) refresh(); };
  $("#s-min").oninput = e => $("#s-min-v").textContent = e.target.value;
  const save = (body, msg) => act("/api/settings", body, msg || "Saved");
  $("#s-cursor").onchange = e => save({show_cursor: e.target.checked}, e.target.checked ? "The agent's pointer is shown on its tabs" : "Pointer hidden");
  $("#s-dry").onchange = e => save({dry_run: e.target.checked}, e.target.checked ? "Dry run on: nothing will be submitted" : "Dry run off: the agent will submit");
  $$("[data-site]").forEach(i => i.onchange = () => save({auto_sites: $$("[data-site]").filter(x => x.checked).map(x => x.dataset.site)}));
  $("#s-save").onclick = () => {
    const ramp = $("#s-ramp").value.split(/[ ,]+/).map(Number).filter(n => n > 0);
    if (!ramp.length) return toast("Ramp needs at least one number", true);
    save({min_score: +$("#s-min").value, approval_days: +$("#s-appr").value, daily_targets: ramp,
      working_hours: $("#s-hours").value.split("-").map(Number), parallel: +$("#s-par").value, browser: $("#s-browser").value,
      mode: $("#s-mode").value});
  };
};

/* ------------------------------------------------------------------ resume: asked once, reused */
function modal(html) { $("#modal-inner").innerHTML = html; $("#modal").hidden = false; }
function closeModal() { $("#modal").hidden = true; }
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

function pickResume() {
  return new Promise(resolve => {
    const inp = $("#resume-file"); inp.value = "";
    inp.onchange = () => {
      const file = inp.files[0]; if (!file) return resolve(false);
      if (file.type !== "application/pdf" && !/\.pdf$/i.test(file.name)) { toast("Please choose a PDF", true); return resolve(false); }
      const rd = new FileReader();
      rd.onload = async () => {
        try { await api("/api/resume", {name: file.name, data_b64: rd.result.split(",")[1]});
          toast(`Resume saved: ${file.name}. All applications now use it.`); await loadOverview(); resolve(true); }
        catch (e) { toast(e.message, true); resolve(false); }
      };
      rd.readAsDataURL(file);
    };
    inp.click();
  });
}
function ensureResume() {
  if (OV && OV.resume.confirmed) return Promise.resolve(true);
  const r = OV.resume;
  return new Promise(resolve => {
    modal(`<h2>Which resume should we send?</h2>
      <p class="muted">You're asked this once. Every application after this uses the same resume until you change it in Settings.</p>
      ${r.exists ? `<div class="card" style="box-shadow:none;margin-top:12px"><div class="row"><b>${esc(r.name)}</b><span class="muted small">${r.size_kb} KB</span>
        <span class="spacer"></span><a href="/resume.pdf" target="_blank">preview ↗</a></div></div>` : ""}
      <div class="drop" id="m-up"><b>Upload my updated resume</b><div class="small muted">PDF, up to 8 MB · the agent also refreshes your profile facts from it</div></div>
      <div class="acts">${r.exists ? `<button class="btn" id="m-keep">Use ${esc(r.name)}</button>` : ""}<button class="btn link" id="m-cancel">Cancel</button></div>`);
    $("#m-up").onclick = async () => { const ok = await pickResume(); if (ok) { closeModal(); resolve(true); } };
    $("#m-cancel").onclick = () => { closeModal(); resolve(false); };
    const keep = $("#m-keep"); if (keep) keep.onclick = async () => {
      try { await api("/api/resume/confirm", {}); await loadOverview(); closeModal(); resolve(true); } catch (e) { toast(e.message, true); }
    };
  });
}
async function applyJob(id, btn) {
  if (!(await ensureResume())) return;
  if (btn) btn.disabled = true;
  try {
    const r = await api(`/api/jobs/${id}/apply`, {});
    if (r.need_resume) { await loadOverview(); return applyJob(id, btn); }
    toast(r.manual ? "This site isn't auto-applied: it's in Queue > Needs you with a link." :
      r.via === "extension" ? (r.extension_connected ? "Opening it in a new tab of your Edge window: the agent fills it there." :
        "Queued. Install the AutoApply extension (Accounts) so it can open in your Edge.") :
      "Applying now: the agent is filling the form. Progress is shown at the top.");
  } catch (e) { toast(e.message, true); }
  refresh();
}

/* ------------------------------------------------------------------ application drawer */
async function openApp(id) {
  let a; try { a = await api(`/api/applications/${id}`); } catch (e) { return toast(e.message, true); }
  $("#drawer-inner").innerHTML = `<div class="row"><div class="grow"><div class="muted small">${esc(a.company)} · ${esc(siteName(a.channel))}</div>
      <h2 style="margin:4px 0 8px;font-size:20px">${esc(a.title)}</h2>${chip(STATUS, a.status)} ${scoreTag(a.score)}</div>
      <button class="btn ghost sm" id="d-close">Close ✕</button></div>
    <div class="row wrap" style="margin:14px 0">${a.careers_url ? `<a class="btn ghost sm" href="${safeUrl(a.careers_url)}" target="_blank" rel="noopener"><b>View on ${esc(a.company)} careers ↗</b></a>` : ""}${[a.url, a.apply_url].filter((u, i, arr) => /^https?:/.test(u || "") && arr.indexOf(u) === i)
      .map(u => `<a class="btn ghost sm" href="${safeUrl(u)}" target="_blank" rel="noopener">View on ${esc(placeName(u, a.company))} ↗</a>`).join("")}
      ${["awaiting_approval"].includes(a.status) ? `<button class="btn sm good" data-app="${a.id}/approve">Approve</button>` : ""}
      ${["needs_you", "approved"].includes(a.status) ? `<button class="btn sm" data-app="${a.id}/retry" data-now="1">Apply now</button>` : ""}
      ${["needs_you", "awaiting_approval", "approved"].includes(a.status) ? `<button class="btn sm ghost" data-app="${a.id}/mark_applied">I applied myself</button>
        <button class="btn sm link" data-app="${a.id}/skip">Remove</button>` : ""}</div>
    ${a.note ? `<div class="callout ${a.status === "needs_you" ? "warn" : ""}" style="margin-bottom:14px">${esc(a.note)}</div>` : ""}
    ${a.score_reason ? `<p class="small"><b>Why it matched:</b> ${esc(a.score_reason)}</p>` : ""}
    <h3 style="font-size:14px">Timeline</h3><div class="timeline">${a.events.map(e => `<div><span class="muted small">${esc(when(e.ts))}</span><br>${esc(e.detail || e.kind)}</div>`).join("") || `<div>Created</div>`}</div>
    ${a.emails.length ? `<h3 style="font-size:14px">Replies</h3>${a.emails.map(m => `<div class="qa"><div class="q">${esc(when(m.received_at))} · ${esc(m.category)}</div>
      <div class="a"><b>${esc(m.subject)}</b><br>${esc(m.summary || "")}</div></div>`).join("")}` : ""}
    ${a.screenshot_url ? `<h3 style="font-size:14px">Proof: the form as submitted</h3><a href="${a.screenshot_url}" target="_blank"><img class="shot" src="${a.screenshot_url}" alt="form screenshot"></a>` : ""}
    ${a.answers.length ? `<h3 style="font-size:14px">Answers the agent gave</h3>${a.answers.map(x => `<div class="qa"><div class="q">${esc(x.q)}</div><div class="a">${esc(typeof x.a === "string" ? x.a : JSON.stringify(x.a))}</div></div>`).join("")}` : ""}
    ${a.description ? `<h3 style="font-size:14px">Job description</h3><div class="small" style="white-space:pre-wrap;color:var(--muted)">${esc(a.description)}</div>` : ""}`;
  $("#drawer").hidden = $("#scrim").hidden = false;
  $("#d-close").onclick = closeDrawer;
}
function closeDrawer() { const d = $("#drawer"), sc = $("#scrim"); if (d) d.hidden = true; if (sc) sc.hidden = true; }
$("#scrim").onclick = closeDrawer; document.addEventListener("keydown", e => e.key === "Escape" && closeDrawer());

/* ------------------------------------------------------------------ global clicks (event delegation) */
document.addEventListener("click", async e => {
  if (e.target.closest("[data-super]")) { superClick(); return; }
  const wt = e.target.closest("[data-watch]");
  if (wt) { api(`/api/ext/watch/${wt.dataset.watch}`, {}).then(() => toast("Switching to the agent's tab in Edge: watch its purple pointer.")).catch(er => toast(er.message, true)); return; }
  const t = e.target.closest("[data-open],[data-app],[data-acc],[data-run],[data-japply],[data-jskip],[data-jdone]");
  if (!t) { if (!e.target.closest(".menu")) $("#run-menu").hidden = true; return; }
  if (t.dataset.open) { e.preventDefault(); return openApp(t.dataset.open); }
  if (t.dataset.japply) {
    if (t.dataset.unfit && !confirm(`This job was marked not a fit for you:\n${t.dataset.unfit}\n\nApply anyway?`)) return;
    return applyJob(t.dataset.japply, t);
  }
  if (t.dataset.jdone) { t.disabled = true;
    return act(`/api/jobs/${t.dataset.jdone}/mark_applied`, {}, "Marked as applied (it's in your Sent tracker). On to the next job."); }
  if (t.dataset.jskip) { t.disabled = true; return act(`/api/jobs/${t.dataset.jskip}/skip`, {}, "Removed: it's out of the loop and won't be applied to"); }
  if (t.dataset.app) {
    const [id, a] = t.dataset.app.split("/"), now = !!t.dataset.now;
    const msg = {approve: now ? "Approved: applying now, progress is shown at the top." : "Approved", skip: "Removed: it's out of the loop",
      retry: "Retrying now: progress is shown at the top.", mark_applied: "Marked as applied. On to the next job."}[a];
    t.disabled = true; await act(`/api/applications/${id}/${a}`, {now}, msg);
    if (!$("#drawer").hidden) openApp(id);
    return;
  }
  if (t.dataset.acc) {
    const [site, a] = t.dataset.acc.split("/");
    const xm = OV.extension && OV.extension.mode === "extension" && site !== "gmail";
    if (site === "gmail") { t.disabled = true;
      return act("/api/accounts/gmail/connect", {email: t.dataset.email || ""}, `Google's sign-in is opening in your browser: choose ${t.dataset.email || "the account"} and allow read-only access.`); }
    const msg = xm ? {connect: "Sign in in the new Edge tab; the agent confirms it within a minute.", check: "Checking your Edge login...",
      disconnect: "Marked disconnected"}[a] : {connect: "Chrome is opening. Sign in there, then close the window.", check: "Checking...", disconnect: "Disconnected"}[a];
    const win = xm && a === "connect" ? window.open("about:blank", "_blank") : null;   // open now, so pop-up blockers allow it
    t.disabled = true; const r = await act(`/api/accounts/${site}/${a}`, {}, msg);
    if (win) { if (r && r.open) win.location = r.open; else win.close(); }
    return r;
  }
  if (t.dataset.run) {
    $("#run-menu").hidden = true;
    const name = t.dataset.run === "apply_dry" ? "apply" : t.dataset.run;
    const body = t.dataset.run === "apply_dry" ? {dry_run: true, limit: 2} : {};
    return act(`/api/run/${name}`, body, `${TASK_LABEL(name)}: please wait, progress is shown at the top.`);
  }
});
$("#run-btn").onclick = () => { $("#run-menu").hidden = !$("#run-menu").hidden; };
function superText() {
  const r = OV.ramp, left = Math.max(0, r.target - r.applied_today);
  if (OV.bot_on) return {t: `Applying · ${r.applied_today}/${r.target} · Stop`, cls: "running"};
  if (!left) return {t: `Today's ${r.target} sent ✓ · tomorrow ${r.tomorrow}`, cls: "done"};
  return {t: `Apply to today's ${left} jobs`, cls: ""};
}
function paintSuper() {
  $$("[data-super]").concat([$("#super-btn")]).filter(Boolean).forEach(b => {
    const s = superText(); b.textContent = s.t; b.className = `btn super ${s.cls}`; b.disabled = s.cls === "done";
  });
}
async function superClick() {
  if (OV.bot_on) return act("/api/bot/stop", {}, "Stopped. Press the button again to carry on with today's batch.");
  if (!(await ensureResume())) return;
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
  try {
    const r = await api("/api/batch/start", {});
    if (r.need_resume) { await loadOverview(); return superClick(); }
    toast(r.ok ? `Today's batch started: ${r.left} applications. The agents work in parallel; anything that needs you is set aside and the next job goes.`
      : r.msg, !r.ok);
  } catch (e) { toast(e.message, true); }
  refresh();
}
$("#super-btn").onclick = superClick;

function csv(name, rows) {
  if (!rows.length) return toast("Nothing to export", true);
  const cols = Object.keys(rows[0]), q = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const blob = new Blob([[cols.join(","), ...rows.map(r => cols.map(c => q(r[c])).join(","))].join("\n")], {type: "text/csv"});
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
}

/* ------------------------------------------------------------------ boot */
(async () => {
  await loadOverview(); go(); loadLogs();
  setInterval(loadLogs, 2000);   // overview below: every 2 s while an application runs, else every 6 s
  let tick = 0;
  // every 2 s while the agent works or waits for you; otherwise every 6 s (also while this tab is in the background,
  // so the "AutoApply needs you" desktop alert still fires)
  setInterval(async () => { tick++; const live = OV && OV.extension && (OV.extension.current || (OV.asks && OV.asks.length));
    if (!live && tick % 3) return; await loadOverview();
    if ((!live || tick % 3 === 0) && (["overview", "accounts", "queue", "tracker"].includes(route) ||
        (route === "jobs" && (OV.searching.length || filters.jobs.view !== "all")))) render(true); }, 2000);
})();
