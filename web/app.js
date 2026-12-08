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
const filters = {apps: {status: "", q: "", site: ""}, jobs: {view: "matched", q: "", source: "", remote: ""}, queue: "approve"};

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
    captchaAlert(); keyAlert(); askPopup(); paintTasks();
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

const TASK_LABEL = n => ({grow_directory: "Finding more companies worldwide", ext: "Applying in your browser", search: "Searching for jobs worldwide", discover: "Searching for jobs", career_pages: "Scanning followed career pages",
  portals: "Searching Internshala, Wellfound, Unstop, Cutshort", score: "Scoring jobs against your resume", apply: "Applying to queued jobs",
  inbox: "Checking your inbox", check_accounts: "Checking portal logins", "update-profile": "Reading your new resume",
  "connect-all": "Waiting for you to sign in (Chrome window)"}[n] || (n.startsWith("apply-") ? "Applying to a job" :
  n.startsWith("connect-") ? `Waiting for you to sign in to ${n.slice(8)}` : n.startsWith("check-") ? `Checking ${n.slice(6)} login` : n));
const OUTCOME = {applied: ["Sent", "ok"], needs_you: ["Needs you", "bad"], skipped: ["Not going ahead", ""], approved: ["Retry later", "bad"]};
function paintLive() {
  const x = OV.extension, el = $("#live");
  if (!x || x.mode !== "extension") { el.hidden = true; return; }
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
  careers: "Career pages", replies: "Replies", leads: "Hiring posts", settings: "Settings"};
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
  const title = {question: "The agent needs an answer", captcha_text: "Type the CAPTCHA code", captcha_widget: "A CAPTCHA needs you in the tab"}[a.kind];
  el.hidden = false;
  $("#ask-inner").innerHTML = `<h2>${title}</h2>
    <div class="small muted">${esc(a.title)} · ${esc(a.company)}</div>
    ${a.note ? `<p class="small" style="margin:10px 0 0">${esc(a.note)}</p>` : ""}
    ${a.image ? `<img src="${a.image}" alt="CAPTCHA" style="margin-top:12px;max-width:100%;border:1px solid var(--line);border-radius:8px;background:#fff;image-rendering:pixelated;min-height:50px">` : ""}
    ${a.fields.map((f, i) => `<label class="small" style="display:block;margin-top:12px;font-weight:600">${esc(f.label)}</label>
      ${f.options && f.options.length ? `<select class="input" data-askf="${i}" style="width:100%">${f.options.map(o => `<option>${esc(o)}</option>`).join("")}</select>`
        : `<input class="input" data-askf="${i}" style="width:100%" autocomplete="off" spellcheck="false" ${a.kind === "captcha_text" ? 'placeholder="the characters in the picture"' : 'placeholder="your answer: saved and reused for similar questions"'}>`}`).join("")}
    <div class="small muted" id="ask-left" style="margin-top:10px">${a.secs_left != null ? `The agent waits ${a.secs_left}s, then moves on (your answer still finishes it later).` : "The agent moved on; your answer still finishes this one."}</div>
    <div class="acts">${a.fields.length ? `<button class="btn good" id="ask-send">Send to the form</button>` : ""}
      <button class="btn ghost" id="ask-open">Open the tab</button><button class="btn link" id="ask-later">Later</button></div>`;
  const first = $("[data-askf]"); if (first) first.focus();
  const send = async () => {
    const values = {}; $$("[data-askf]").forEach(x => values[x.dataset.askf] = x.value);
    if (Object.values(values).some(v => !v.trim())) return toast("Type the answer first", true);
    try { await api(`/api/asks/${a.id}/answer`, {values}); toast(a.kind === "question" ? "Sent: the agent fills it in now (and remembers it)" : "Sent: the agent types it and submits");
      askDismissed.add(a.id); askShown = null; el.hidden = true; refresh(); } catch (e) { toast(e.message, true); }
  };
  if ($("#ask-send")) $("#ask-send").onclick = send;
  $$("[data-askf]").forEach(x => x.onkeydown = e => { if (e.key === "Enter") send(); });
  $("#ask-open").onclick = () => api(`/api/asks/${a.id}/open`, {}).then(() => toast("Bringing that tab to the front in Edge"));
  $("#ask-later").onclick = () => { askDismissed.add(a.id); askShown = null; el.hidden = true; };
  try { const ctx = new AudioContext(), o = ctx.createOscillator(); o.frequency.value = 660; o.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.25); } catch (e) { /* no audio */ }
  if ("Notification" in window && Notification.permission === "granted")
    new Notification(title, {body: `${a.company}: answer in the AutoApply dashboard`});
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

async function render(soft) {
  const view = $("#view");
  if (document.activeElement && view.contains(document.activeElement) && soft &&
      ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;   // don't wipe what you're typing
  if (!OV) { view.innerHTML = `<div class="empty"><b>Connecting to the engine...</b>Start it with start.bat</div>`; return; }
  try { view.innerHTML = await PAGES[route](); } catch (e) { view.innerHTML = `<div class="callout warn">${esc(e.message)}</div>`; }
  paintConsole();
  (AFTER[route] || (() => {}))();
}

/* ------------------------------------------------------------------ pages */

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
PAGES.tracker = async () => {
  const t = await api(`/api/tracker${trackerDay ? `?day=${trackerDay}` : ""}`);
  const today = new Date().toISOString().slice(0, 10);
  return `<div class="grid g4" style="margin-bottom:16px">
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
        <td>${r.reply ? chip(STATUS, r.reply.category === "recruiter_outreach" ? "approved" : r.reply.category) : chip(STATUS, r.status)}</td></tr>`).join("")}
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

PAGES.jobs = async () => {
  const f = filters.jobs, qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const auto = jobsFirstLoad ? "&auto=1" : ""; jobsFirstLoad = false;
  const d = await api(`/api/jobs?${qs}${auto}`), rows = d.jobs, c = d.counts;
  const views = [["matched", "Matches for you"], ["inline", "In line to send"], ["new", "Being scored"], ["applied", "Applied"], ["rejected", "Not a fit"], ["all", "All jobs"]];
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
  $$("[data-rolefilter]").forEach(c => c.onclick = () => { filters.jobs.q = filters.jobs.q === c.dataset.rolefilter ? "" : c.dataset.rolefilter; render(false); });
  $$("[data-view]").forEach(b => b.onclick = () => { filters.jobs.view = b.dataset.view; render(false); });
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
