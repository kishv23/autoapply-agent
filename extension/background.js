/* AutoApply agent: background. Asks the local engine (start.bat, localhost:8600) for the next application, opens it
   in a NEW TAB of your current window, and loops: read page -> engine decides -> fill/click -> until it's sent.
   Talks to nothing except your own engine on this computer. */
const ENGINE = "http://localhost:8600";
const VERSION = chrome.runtime.getManifest().version;
let ticking = false, tickingSince = 0, resumeB64 = null;
const running = new Map();          // sid -> {company, title, step, lane}: the team at work, one tab each

const sleep = ms => new Promise(r => setTimeout(r, ms));
async function post(path, body, timeoutMs = 45000) {
  // never wait forever: a request lost while AutoApply restarts must not freeze the agent
  const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), timeoutMs);
  let r;
  try { r = await fetch(ENGINE + path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {}), signal: ctl.signal}); }
  finally { clearTimeout(t); }
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
function waitComplete(tabId, timeout = 30000) {
  return new Promise(resolve => {
    const done = () => { chrome.tabs.onUpdated.removeListener(fn); clearTimeout(t); resolve(); };
    const fn = (id, info) => { if (id === tabId && info.status === "complete") done(); };
    const t = setTimeout(done, timeout);
    chrome.tabs.onUpdated.addListener(fn);
    chrome.tabs.get(tabId, tab => { if (!chrome.runtime.lastError && tab && tab.status === "complete") done(); });
  });
}
let showCursor = true;                 // the agent's visible pointer on its tabs (Settings > Show the agent's pointer)
async function send(tabId, msg) {
  for (let i = 0; i < 2; i++) {
    try { return await chrome.tabs.sendMessage(tabId, msg); }
    catch (e) {   // content script not there yet (page loaded before install, or a navigation): inject it
      try { await chrome.scripting.executeScript({target: {tabId}, files: ["content.js"]}); } catch (e2) { /* restricted page */ }
      await sleep(500);
    }
  }
  return null;
}
async function resume() {
  if (resumeB64) return resumeB64;
  const buf = await (await fetch(ENGINE + "/resume.pdf", {cache: "no-store"})).arrayBuffer();
  let s = ""; const b = new Uint8Array(buf);
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
  return (resumeB64 = btoa(s));
}

// one agent tab: every application opens in it, one after another (the five agents work on that one application)
let agentTab = null;
async function getAgentTab() {
  if (agentTab === null) agentTab = ((await chrome.storage.session.get("aa_agent_tab").catch(() => ({}))) || {}).aa_agent_tab || null;
  const t = agentTab ? await chrome.tabs.get(agentTab).catch(() => null) : null;
  return t;
}
function setAgentTab(id) { agentTab = id; chrome.storage.session.set({aa_agent_tab: id}).catch(() => {}); }
// wait until the page has stopped changing (instead of a fixed pause): faster on quick pages, patient on slow ones
async function settle(tabId, maxMs) {
  const r = await send(tabId, {cmd: "settle", max: maxMs}).catch(() => null);
  if (!r) await sleep(600);
}

async function runApplication(job, resumeTabId = null) {
  if (running.has(job.sid)) return;
  const current = {company: job.company, title: job.title, step: 0, lane: job.lane};
  running.set(job.sid, current);
  let tabId = resumeTabId;
  if (!tabId && job.one_tab) {
    const t = await getAgentTab();
    if (t) { await chrome.tabs.update(t.id, {url: job.url, autoDiscardable: false}); tabId = t.id; }
  }
  if (!tabId) {
    const win = await chrome.windows.getLastFocused({windowTypes: ["normal"]}).catch(() => null);
    const tab = await chrome.tabs.create({url: job.url, active: false, ...(win ? {windowId: win.id} : {})});   // background tab: never steals your screen
    chrome.tabs.update(tab.id, {autoDiscardable: false}).catch(() => {});      // Edge must never put the agent's tab to sleep
    tabId = tab.id;
  }
  if (job.one_tab) setAgentTab(tabId);
  const remember = async id => {
    const r = ((await chrome.storage.session.get("aa_runs")) || {}).aa_runs || {};
    r[job.sid] = id; await chrome.storage.session.set({aa_runs: r}).catch(() => {});
  };
  remember(tabId);
  const keepAlive = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);   // keep Edge from pausing us mid-form
  let child = null, lastResults = [], framesVisited = new Set();
  const onCreated = t => { if (t.openerTabId === tabId) child = t.id; };
  chrome.tabs.onCreated.addListener(onCreated);
  const finish = async (status, note) => { try { await post("/api/ext/finish", {sid: job.sid, status, note}); } catch (e) { /* engine down */ } };
  try {
    for (let step = 1; step <= (job.max_steps || 30); step++) {
      current.step = step;
      await waitComplete(tabId); await settle(tabId, step === 1 ? 2500 : 1500);
      if (child) {                                         // "Apply" opened a new tab: work there (one tab: close the old one)
        const old = tabId; tabId = child; child = null; remember(tabId);
        if (job.one_tab) { setAgentTab(tabId); chrome.tabs.remove(old).catch(() => {}); }
        await waitComplete(tabId); await settle(tabId, 2500);
      }
      const tabNow = await chrome.tabs.get(tabId).catch(() => null);
      if (!tabNow) { await finish("needs_you", "the application tab was closed"); return; }
      const r = await send(tabId, {cmd: "observe"});
      if (!r || !r.ok) { await finish("needs_you", "couldn't read this page (browser-protected page?)"); return; }
      const obs = r.obs;
      if (obs.ats_frame && !framesVisited.has(obs.ats_frame)) {      // company page embedding the real form
        framesVisited.add(obs.ats_frame); await chrome.tabs.update(tabId, {url: obs.ats_frame}); continue;
      }
      let shot = null;
      try { if (tabNow.active) shot = (await chrome.tabs.captureVisibleTab(tabNow.windowId, {format: "jpeg", quality: 45})).split(",")[1]; }
      catch (e) { /* screenshots are optional */ }
      send(tabId, {cmd: "status", text: "thinking about this page", cursor: showCursor}).catch(() => {});
      const res = await post("/api/ext/step", {sid: job.sid, obs, shot, results: lastResults, tab: tabId});
      lastResults = [];
      if (res.focus) { chrome.tabs.update(tabId, {active: true}); chrome.windows.update(tabNow.windowId, {focused: true}); }   // "Watch" in the dashboard
      if (res.captcha) {
        chrome.tabs.update(tabId, {active: true}); chrome.windows.update(tabNow.windowId, {focused: true});
        chrome.notifications.create(`cap-${job.sid}-${step}`, {type: "basic", iconUrl: "icon.png", title: "AutoApply needs you for 5 seconds",
          message: `Solve the check on ${job.company}'s page. The agent continues by itself.`});
      }
      if (res.done) {
        if (job.one_tab && !res.park) {
          // one tab: it simply goes on to the next job (nothing to close); if no job comes, it rests on a blank page
          setTimeout(async () => { if (![...running.keys()].length) await chrome.tabs.update(tabId, {url: "about:blank"}).catch(() => {}); }, 4000);
        } else if (res.close_tab) setTimeout(() => chrome.tabs.remove(tabId).catch(() => {}), 2500);
        if (res.park && job.one_tab) setAgentTab(null);   // this tab now waits for you (CAPTCHA); the next job gets a fresh tab
        if (res.park) {        // only the CAPTCHA is left: keep the tab, watch it for the confirmation after you submit
          await park(tabId, res.park);
          chrome.notifications.create(`park-${tabId}`, {type: "basic", iconUrl: "icon.png", priority: 2,
            title: `${job.company}: only the CAPTCHA is left`,
            message: "Everything else is filled in. Click here, type the code and press Submit. The agent notices the confirmation by itself."});
        }
        return;
      }
      if (res.wait) { await sleep(res.wait); continue; }
      if (res.navigate) { await chrome.tabs.update(tabId, {url: res.navigate}); continue; }
      const actions = res.actions || [];
      if (!actions.length) continue;
      const needsFile = actions.some(a => a.type === "upload");
      const out = await send(tabId, {cmd: "act", actions, resume: needsFile ? await resume() : null, cursor: showCursor});
      lastResults = (out && out.results) || [{type: "act", ok: true, note: "page changed while acting"}];
    }
    await finish("needs_you", "gave up after too many steps");
  } catch (e) {
    await finish("needs_you", `agent error: ${String(e.message || e).slice(0, 200)}`);
  } finally {
    clearInterval(keepAlive);
    chrome.tabs.onCreated.removeListener(onCreated);
    const r = ((await chrome.storage.session.get("aa_runs").catch(() => ({}))) || {}).aa_runs || {};
    delete r[job.sid]; chrome.storage.session.set({aa_runs: r}).catch(() => {});
    running.delete(job.sid);
    setTimeout(tick, job.one_tab ? 300 : 1500);   // the next job straight away
  }
}

async function checkLogins(list) {
  const out = {};
  for (const c of list) {
    const r = {cookie: null};
    try {
      if (c.cookie) r.cookie = (await chrome.cookies.getAll({domain: c.domain, name: c.cookie})).some(k => k.value);
      if (c.generic) {   // sign-in cookies only (not analytics or anonymous visitor ids)
        const all = await chrome.cookies.getAll({domain: c.domain});
        r.auth_cookies = all.filter(k => k.value && k.value.length > 15 &&
          /(auth|token|jwt|login|logged|access|refresh|remember|_at$|^at$|uid|userid|user_id|member)/i.test(k.name) &&
          !/^(_ga|_gid|_gat|_fbp|_gcl|amp_|ajs_|__cf|cf_|_hj|optanon|awsalb|csrf|xsrf|_dd|intercom|mp_|__stripe)/i.test(k.name)).length;
      }
      const res = await fetch(c.check, {credentials: "include", redirect: "follow", cache: "no-store"});
      const html = (await res.text()).slice(0, 400000);
      Object.assign(r, {final_url: res.url, status: res.status, has_password: /type=["']?password/i.test(html),
        text_match: c.signed_in_text ? new RegExp(c.signed_in_text, "i").test(html) : null});
    } catch (e) { r.error = String(e.message || e).slice(0, 120); }
    out[c.key] = r;
  }
  await post("/api/ext/logins", {results: out});
}

// ---- tabs handed to you (CAPTCHA): watched until the site confirms, then marked sent automatically
async function parkedTabs() { return ((await chrome.storage.local.get("aa_parked")) || {}).aa_parked || {}; }
async function park(tabId, appId) { const p = await parkedTabs(); p[tabId] = appId; await chrome.storage.local.set({aa_parked: p}); }
async function unpark(tabId) { const p = await parkedTabs(); delete p[tabId]; await chrome.storage.local.set({aa_parked: p}); }
async function checkParked(tabId) {
  const p = await parkedTabs(), appId = p[tabId];
  if (!appId) return;
  const tab = await chrome.tabs.get(+tabId).catch(() => null);
  if (!tab) { await unpark(tabId); return; }
  const r = await send(+tabId, {cmd: "observe"});
  if (!r || !r.ok) return;
  try {
    const res = await post("/api/ext/parked", {app_id: appId, url: r.obs.url, text: r.obs.body_text || r.obs.text,
                                               elements: r.obs.elements});
    if (res.actions && res.actions.length) {          // you typed the CAPTCHA code in the dashboard: enter it + submit
      await send(+tabId, {cmd: "act", actions: res.actions, cursor: showCursor});
      setTimeout(() => checkParked(tabId), 4000);
      return;
    }
    if (res.done) {
      await unpark(tabId);
      if (res.applied) chrome.notifications.create(`sent-${tabId}`, {type: "basic", iconUrl: "icon.png",
        title: "Application sent", message: "The site confirmed it. It's in your Sent tracker."});
    }
  } catch (e) { /* engine down: try later */ }
}
chrome.tabs.onUpdated.addListener((id, info) => { if (info.status === "complete") setTimeout(() => checkParked(id), 1500); });
chrome.tabs.onRemoved.addListener(id => unpark(id));
chrome.notifications.onClicked.addListener(nid => {
  const m = /^park-(\d+)$/.exec(nid);
  if (m) chrome.tabs.get(+m[1]).then(t => { chrome.tabs.update(t.id, {active: true}); chrome.windows.update(t.windowId, {focused: true}); }).catch(() => {});
});

async function tick() {
  for (const id of Object.keys(await parkedTabs())) checkParked(id);      // (single-page sites: no reload after Submit)
  if (ticking && Date.now() - tickingSince < 90000) return;               // a check stuck > 90 s is abandoned, not waited on
  ticking = true; tickingSince = Date.now();
  try {
    const h = await post("/api/ext/hello", {version: VERSION}, 20000);
    if (h && h.resume_changed) resumeB64 = null;
    if (h && "cursor" in h) showCursor = h.cursor !== false;
    if (h && h.focus_app) {                              // "Open the tab" in the dashboard
      chrome.tabs.get(h.focus_app).then(t => { chrome.tabs.update(t.id, {active: true}); chrome.windows.update(t.windowId, {focused: true}); })
        .catch(() => {});
    }
    if (h && h.check_logins && h.check_logins.length) await checkLogins(h.check_logins);
    const saved = ((await chrome.storage.session.get("aa_runs")) || {}).aa_runs || {};
    for (const r of (h && h.resumes) || []) {     // an agent was paused mid-application: carry on in the same tab
      if (running.has(r.sid)) continue;
      const tab = saved[r.sid] ? await chrome.tabs.get(saved[r.sid]).catch(() => null) : null;
      runApplication(r, tab ? tab.id : null);
    }
    if (!h || !h.work) return;
    for (const [lane, free] of Object.entries(h.slots || {careers: 1})) {   // start an agent for every free slot
      for (let i = 0; i < free; i++) {
        const job = await post("/api/ext/next", {lane}, 20000);
        if (job && job.retry_in) setTimeout(tick, job.retry_in * 1000 + 300);   // the portal pause ends: start that second
        if (!job || !job.sid) break;
        runApplication({...job, lane});
        await sleep(1200);
      }
    }
  } catch (e) { /* engine not running: try again next tick */ }
  finally { ticking = false; }
}

// Doorbell: one request stays open to AutoApply; pressing "Apply to today's jobs" answers it and the first job starts
// in about a second. The 30-second check below stays as the safety net.
let listening = false;
async function doorbell() {
  if (listening) return;
  listening = true;
  try {
    for (;;) {
      try {
        const r = await post("/api/ext/wait", {}, 35000);
        if (r && r.rang) tick();
      } catch (e) { await sleep(5000); }          // AutoApply not running: try again shortly
    }
  } finally { listening = false; }
}
doorbell();

chrome.alarms.create("autoapply-tick", {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(a => { if (a.name === "autoapply-tick") { doorbell(); tick(); } });
chrome.runtime.onStartup.addListener(tick);
chrome.runtime.onInstalled.addListener(tick);
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg.cmd === "status") { reply({busy: running.size > 0, current: [...running.values()][0] || null, team: [...running.values()]}); return; }
  if (msg.cmd === "kick") { tick(); reply({ok: true}); return; }
});
