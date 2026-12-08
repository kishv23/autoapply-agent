# AutoApply: build progress (handoff file)

If a Claude session stops mid-build, start a new chat with this folder connected and say:
**"Resume the AutoApply build from PROGRESS.md."**

## Decisions so far
- Owner: Kishorekumar Vishwanathan (Pune). Windows laptop. OpenAI API for all AI steps.
- Targets: GTM engineer / GTM engineering intern, AI engineer intern, product intern / APM, founder's office,
  growth / RevOps / marketing automation intern. Fresher level (0-1 yrs), graduating 2027.
- Location rule: India onsite/hybrid/remote OK; outside India = remote only (and open to India).
- Warm-up ramp: 4, 8, 14, 25, 40, 60, 80, 100/day starting 2026-12-06. Days 1-3 need manual approval.
- LinkedIn/Naukri capped at 15/day; their jobs go to "Needs you" (manual) in v1. Bot auto-submits on
  Greenhouse, Lever, Ashby. CAPTCHAs: bot pauses for the human, never solves them.
- Stack: Python 3.11, JobSpy, Playwright, SQLite, Serper.dev, Gmail API, Streamlit, Telegram alerts.

## Status: version 1 COMPLETE (2026-12-05)
- [x] Config, profile (from resume), answer bank, company list
- [x] Discovery: JobSpy boards, Greenhouse/Lever/Ashby feeds, Serper company finder + LinkedIn hiring posts
- [x] Filters, AI scoring, queue, warm-up ramp with per-channel caps
- [x] Apply engine: generic LLM form filler, resume upload, CAPTCHA pause, confirmation check, screenshots
- [x] Gmail watcher: classify replies, match to application, update status, Telegram alerts
- [x] CLI, scheduler, Streamlit dashboard, setup.bat / start.bat, README
- [x] 8 offline tests pass (incl. browser end-to-end on a local form). Dashboard renders and approve works.
- [ ] NOT yet tested against live sites (Claude's workspace can't reach job sites). First real run = dry run on the laptop.

## What the user must do before day 1
1. setup.bat, then put keys in .env (OpenAI required; Serper strongly recommended)
2. Fill the TODOs in data/answers.yaml
3. Gmail OAuth (README step 5)
4. Dry run (README "First run"), then start.bat

## Phase 2 decision (2026-12-05 22:30): PATH B = our own clean-room build
Eval8's app (in Autonomous_Learning_Development) is Eval8 IP: do NOT copy or port its code. Same high-level
workflow (sign in once -> search -> observe/decide/act loop -> safety rules), our own design and code.
Phase 2 scope (in progress):
- [x] apply/agent.py: multi-step observe->decide->act loop (DOM + screenshot -> OpenAI -> batched actions),
      modal scoping (LinkedIn Easy Apply), new-tab follow, chat-style questions (Naukri), progress/stuck detector,
      pre-submit review (country check), login/CAPTCHA/closed/already-applied detection
- [x] apply/playbooks.py: short per-site hints (linkedin, naukri, internshala, wellfound, unstop, cutshort, ATS)
- [x] questions queue: unknown questions -> dashboard -> answered once -> reused (data/learned_answers.yaml)
- [x] site health: attempts cap per site, round-robin rotation, auto-pause a site for the day after 2 failures
- [x] discovery/portals.py: Internshala, Wellfound, Unstop, Cutshort search pages via signed-in browser + LLM card parsing
- [x] dashboard: Questions tab, site status; scheduler + config updates; tests; sync
Status 2026-12-05 22:45: phase 2 code COMPLETE, 14 offline tests pass (multi-step Easy Apply flow,
dry run, country check, stuck detector, question queue, rotation + site pause). Synced to folder.
NOT yet run on live sites. Next: user fills .env + answers.yaml, runs `login`, then live dry runs per site;
fix selectors/playbooks from screenshots. Portal search URLs in config.yaml are best guesses: verify on first run.
NOT doing: Naukri token/recaptcha workarounds, CAPTCHA solving, auto account creation.

## 2026-12-05 22:55: free AI providers
llm.py now supports any OpenAI-compatible provider per slot (config.yaml -> llm.fast / llm.smart).
Default: fast = Groq free (openai/gpt-oss-120b), smart = Gemini free (gemini-2.5-flash, verify name in AI Studio).
Built-in per-minute throttle + JSON-mode fallback. Keys: GEMINI_API_KEY, GROQ_API_KEY in .env.

## 2026-12-07 14:30: keys set up
- GEMINI_API_KEY + GROQ_API_KEY are in .env (user's existing AI Studio key; new Groq key "AutoApply").
- Gemini free tier is small: 3.5 Flash Lite 500/day is the agent model; fallbacks gemma-4-31b-it, Groq qwen3.8-27b.
  fast = Groq gpt-oss-120b, fallback llama-3.1-8b-instant. llm.py auto-switches on quota / bad model name.
- Ramp start_date reset to 2026-12-07 (nothing was sent before).
- answers.yaml filled 2026-12-07 (edit it on the laptop, never overwrite from here). STILL TODO: `login`, dry run. SERPER key optional (not set).

## Next phases (in order)
1. Fix issues from the first live dry run (send screenshots/errors).
2. Tailored resume per job (LLM rewrites summary + bullet order, renders PDF).
3. LinkedIn Easy Apply filler (strict 15/day cap, human-like pacing).
4. Naukri, Wellfound, Internshala, Workday fillers.
5. Apollo lookup of hiring manager per application, then push to the cold email system.
6. Move portal to a proper web app + Supabase if needed.

- 2026-12-07 14:30: answers.yaml fully filled (0 TODOs); remote salary set to USD 1,000/month.
- 2026-12-07 15:00: ACCOUNTS hub built. Dashboard "Accounts" tab: Connect / Check / Disconnect per portal
  (LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort) + Gmail status. Connect opens a NORMAL Chrome
  window on the bot profile (SSO works; user signs in, closes window), then a quiet check confirms. Daily check 08:20,
  agent login walls mark a portal 'expired' + alert. Cross-process browser lock (data/browser.lock).
  User will use SSO on existing portal accounts (not the tracker Gmail). 18 tests pass.
- NEXT: user clicks Connect on each portal (or `python -m autoapply login`), then dry run.

## 2026-12-07 15:35: PORTAL REWRITE (Streamlit -> HTML/CSS/JS) - in progress
User found errors: Streamlit dashboard was run with system Python (no playwright) -> Connect crashed. Decision:
replace Streamlit with web/ (index.html, app.css, app.js) served by autoapply/web.py (stdlib HTTP server, JSON API,
scheduler + tasks in the same process, venv-only). start.bat -> starts server + opens http://localhost:8600.
Career pages auto-apply by default + "Apply to any job link" + career-page watcher (any company careers URL).
DONE 2026-12-07 16:00: tasks.py, web.py (JSON API + static), scheduler in-process (starts paused; Start bot button),
career_pages.py (watch any careers URL) + 'Apply to any job link', settings overrides (DB), web/ UI (10 pages:
Overview, Accounts, Queue, Applications+drawer, Questions, Career pages, Jobs, Replies, Hiring posts, Settings),
start.bat -> `python -m autoapply web`. Streamlit retired. 22 tests pass + headless UI check (no JS errors, XSS-safe).
User plans AutoApply as a product competing with Eval8: told to check internship IP/non-compete; clean-room only.
NEXT: user runs start.bat, Accounts -> Connect portals, Run now -> Find jobs, approve, dry run.

- 2026-12-07 16:20: JOBS-FIRST + HANDS-OFF. Home page = Jobs feed (all found jobs, live while searching; tabs Matches /
  Being scored / Applied / Not a fit / All; search, source, remote filters; Apply + Skip per job; Apply to all matches).
  Job search starts automatically when the portal starts and every 4 h (no button needed). Auto-apply switch in the top
  bar (ON = matches go out within daily limits; OFF = only your clicks). Resume asked ONCE on first Apply (keep current or
  upload PDF); reused until replaced in Settings; upload also rebuilds data/profile.json (autoapply/profile.py).
  approval_days default 0 (hands-off). Clicking Apply bypasses the daily ramp target (site safety caps still apply).
  Fixed: [hidden] overlay blocking clicks; job column class clash. Progress lines in search + scoring logs.

- 2026-12-07 18:25: CAPTCHA = HUMAN HAND-OFF ONLY (user asked for bypass/stealth: declined; never build CAPTCHA solving or
  bot-detection evasion). Bot detects CAPTCHA fields/iframes, brings window to front, beeps, desktop notification + portal
  banner, waits captcha_wait_seconds (300) for the user to solve, then continues and submits. Never filed as a Question.
  Also: one auto-retry for one-off failures; Indeed-hosted forms -> Needs you; SQLite WAL + daily backups (data/backups);
  startup repair (removes bad "Captcha" question, requeues those jobs); System check (Settings + Overview); LinkedIn
  login check also requires signed-in page text; "View on <LinkedIn / company careers> ↗" links on every job + details.
  26 tests pass. NEXT (user asked to do later): resume library (edit, multiple resumes, set default in Settings).
- 2026-12-07 18:30: ROLE SEARCH WORLDWIDE. Jobs + Career pages tabs: "Find a role on company career pages worldwide":
  Serper Google queries per career platform (Greenhouse, Lever, Ashby, Workable, Workday, SmartRecruiters, Recruitee,
  Teamtailor, BambooHR, Breezy, JazzHR, Jobvite, Keka, Zoho Recruit, Darwinbox, Freshteam, Pinpoint, Rippling).
  GH/Lever/Ashby hits -> company feed pulled for that role (full JD). Saved roles re-searched 09:05 & 21:05 (max every 20 h).
  Roles also feed job-board search + title filter. Needs SERPER_API_KEY (not set yet). Applying hours default 24h.
  Chrome sandbox on (no --no-sandbox banner). 26 tests pass. User's portal was still on 16:06 code -> must restart.
  NEXT: get Serper key with user; resume library (edit / multiple / default).
- 2026-12-07 19:00: HANDS-OFF V2. SERPER_API_KEY saved (works: real GTM roles on Lever/Greenhouse/Ashby; 2,336 credits).
  Roles in Settings REPLACE all searches (title match = all words of a role, GTM~go-to-market). Opening Jobs auto-runs
  "search everything" (career pages via Serper + boards + feeds + scoring) if last search > 6 h; progress panel with
  spinner at the top of every page (no "see the log"). ai_gate false: NO AI fit judgement; every fresher job matching
  roles is queued (old AI rejects requeued on start). Parallel applying: career pages 3 at once (Ephemeral browsers),
  portals sequential + slower. Start/Apply-all applies immediately; auto tick every 5 min. Today target 8.
  User asked "5 jobs in 5-10 s": explained impossible (page+form 30-90 s, free AI 15 calls/min) -> ~5 in 2-4 min.
  User asked to auto-solve Cloudflare/CAPTCHA again: declined. Advised against making extra Serper accounts (ToS).
  NEXT: resume library (edit/multiple/default); later: per-job resume tailoring on Apply.
- 2026-12-07 19:05: OFFICIAL CAREERS PAGES. company_sites table: each company's own careers page found once via Serper
  ("<company> careers", skipping ATS/job boards), cached; runs after each search (max 40 new/run). Jobs show
  "View on <Company> careers ↗" + "Apply on official job board (Lever/Greenhouse/...) ↗". Verified paytmpayments.com/careers
  Apply button opens the Paytm Payments Services Lever board (bot applies there = correct).
- 2026-12-07 19:10: Serper 400 on the laptop (bot sent num=20/8; verified shape is num=10). serper() now always num=10, retries without tbs, reports Serper's reason. 84 jobs queued, 0 applied, Auto-apply OFF -> user to restart, Refresh now, flip Auto-apply.
- 2026-12-07 19:20: EDGE. apply.browser msedge (own profile data/browser_profile_edge -> user must Connect portals again), apply.parallel 1 = one window, new tab per application (Settings: Browser + Speed). Gmail setup pending: user to close Lever popup; inbox = you@example.com. 28 tests pass.
- 2026-12-07 19:45: LIVE-RUN FIXES (from real failures): resume always attached first (hidden input / iframe / "Attach"
  file chooser); exact option picking (never "British Indian Ocean Territory" for India); pre-submit country check
  whole-word; optional fields filled, demographic surveys = prefer not to say; hCaptcha/recaptcha detected by iframe title,
  CAPTCHA turns never count as stuck; clickable non-button Save/Next (Naukri chat) + Enter fallback; LPA units in
  answers.yaml (current 3.6, expected 8.5); browser window closed -> reopen & continue; robust browser shutdown.
  "bot" renamed "agent" in UI. Sent tracker page (#/tracker) with confirmation proof. Gmail: Google Cloud project
  your-gcp-project, Gmail API on, consent screen (External/testing), test user you@example.com, desktop client saved
  to data/gmail_credentials.json -> user clicks Accounts > Gmail > Connect after restart. 34 tests pass.
- 2026-12-07 19:50: EDGE EXTENSION (in progress): user wants applications in his own Edge window with his logins.
  Plan: extension/ (MV3: background.js orchestrates tabs + screenshots, content.js observes/acts), engine endpoints
  /api/ext/{hello,next,step,finish} reuse agent rules + LLM decide; apply.mode "extension" | "browser".

## EDGE EXTENSION (done, 2026-12-07)
- extension/ (MV3): background.js polls localhost:8600/api/ext/{hello,next,step,finish} every 30 s, opens each job in a NEW TAB
  of the user's current Edge window (his logins), follows Apply-opened tabs and embedded ATS iframes; content.js observes/acts.
- autoapply/extension_api.py: same rules as apply/agent.py (proof on confirmation, closed/already/login, CAPTCHA wait + notify,
  stuck detector, resume-first upload, pre-submit country check, dry run, one retry). One application at a time.
- apply.mode: extension (default) | browser. In extension mode the scheduler does not launch Playwright; Apply buttons prioritise.
- Portal: Accounts shows extension status; Settings "Where applications happen"; taskbar shows the live tab.
- tests/test_extension.py drives the real content.js + engine end to end. 37 tests pass.
- Install: edge://extensions > Developer mode > Load unpacked > My_Auto_Apply\extension. Restart start.bat.
- v1.1 (20:10): Accounts in extension mode = the user's Edge logins. Connect opens the login page in a new Edge tab;
  the extension checks logins (cookie li_at for LinkedIn, else fetch of the members-only page) on request and every 6 h.
  /api/ext/logins. No Playwright profile used for accounts in extension mode (fixes "profile already in use").
- 20:30: startup repair clears site pauses earned in the old agent-browser mode (password/closed/stuck) when mode=extension;
  inbox classifier: keyword pre-filter, 2k body, stops on quota, every 30 min; Groq fallback llama-3.1-8b-instant (retired) ->
  openai/gpt-oss-20b; Jobs page "In line to send" tab + per-job note + "Applying now in your Edge" chip.
- 20:50: LIVE PANEL (web #live, paintLive): stage, %, per-action log, host, timer, today x/target, up next, recent outcomes;
  polls every 2 s while applying. Extension opens job tabs in the BACKGROUND (CAPTCHA brings to front). ext v1.2.0.
- ANSWER BANK: questions.draft/last_company/updated_at; similar questions merge (keyword Jaccard >= .75); agent writes
  answers from the resume for new questions -> drafted_answers (used at once, shown for review); only truly unknown facts
  block a job (unknown_questions). learned_answers = your answers + drafts; DECIDE_SYS rule 1 reuses meaning-alike answers.
- MULTI GMAIL: data/gmail_tokens/<email>.json (old gmail_token.json migrated), inbox.accounts in config, emails.account +
  direction (in/out: sent job emails), an ack email marks an unsent application as applied. Replies page filters by inbox.
  TODO user: add the portal Gmail as a Google OAuth TEST USER, then Accounts > Gmail · <email> > Connect.
- 21:50: WATCHDOG: hello() asks the extension to resume a session silent > 45 s (same tab via chrome.storage.session),
  frees it after 240 s (retry later). keepAlive ping while applying. ext v1.3.0.
  FORMS: content.js reads ARIA widgets (role radio/checkbox/listbox/option: Google Forms, MS Forms, Typeform...);
  playbooks.FORM_PLAYBOOKS picked by page URL each step (LinkedIn -> Google Form switches rules). ANSWERS.resume_link
  for Drive-picker uploads. "I applied myself" on job cards / drawer / live panel -> /api/jobs/<id>/mark_applied,
  cancels the running session and closes its tab.
- 23:50: JOB SITES: autoapply/sources.py = registry of 50+ sites (22 portals, 6 remote feeds, 24 careers-page systems):
  caps, Accounts entries, auto-apply, detection. discovery/feeds.py (Remotive, RemoteOK, WWR, Jobicy, Himalayas,
  Arbeitnow + Workable/SmartRecruiters/Recruitee company feeds; drops remote jobs closed to India). role_search groups
  6 sites per Serper query (48 sites, 8 queries per role). Job sites page (#/sites). Indeed re-enabled in Edge mode.
  Edge mode: browser portal scraping replaced by Google search.
- API KEYS: autoapply/keys.py + #/keys page. GEMINI/GROQ/SERPER/OPENAI_API_KEY(_2.._20) in .env; llm.chat_json tries
  every key of a model's service before the next model; Serper moves to the next account on "not enough credits".
  Per-key life bars, alerts (banner + desktop notification + Telegram if set), add key = append one .env line.
- FIX: gmail-connect crashed when the AI returned a JSON list; chat_json now always returns a dict.
- 00:20: NO DUPLICATES: db.title_sig (word order, synonyms, location/work-mode brackets ignored) + db.company_keys
  (legal/generic words dropped, careers-page slug) -> add_job refuses the same opening twice; repair() merges existing
  copies (jobs.dup_of, the twin's queued application -> skipped). Every Jobs view hides duplicates.
- YOUR OWN APPLICATIONS: "I applied" button; confirmation emails in EITHER inbox mark a queued job sent (agent cancelled);
  confirmations for jobs we never saw create a Sent-tracker entry (source your_email); emails you send with
  "Application for ..." are tracked too. Tracker shows via (button / email to <inbox> / emailed from <inbox>).
- 00:40 FULL E2E CHECK (real portal on a copy of the user's DB, every page in a browser, every main button):
  FIXED portal-wide blank page ("Cannot access 'PAGES' before initialization": registry now declared first);
  "Check all logins" / Run now items opened the agent's own browser in Edge mode -> apply/browser.Browser now refuses
  in Edge mode (allow=True only for `autoapply login`), every caller rerouted (run_apply_now -> extension queue,
  check_accounts -> extension, career pages -> invisible clean browser); drawer closes on navigation; Jobs badge =
  Matches count; tracker/Applied counts agree (applied_at backfilled); JobSpy: dead Google scraper dropped, a board
  answering 429 rests 6 h, JobSpy's raw ERROR lines replaced by one sentence.
  NEW GUARD TESTS: tests/test_ui.py (real browser, every page, no JS errors) and tests/test_edge_mode.py (no button
  or scheduled job opens the agent browser). Run before every sync: python -m pytest -q tests
- 01:35: Jobs "Refresh now" -> "unknown: 'search'" FIXED (run task 'search' added; all search buttons share one task).
  Every portal now has a login check (generic: homepage + sign-in cookie / "Log out" link); regions merged (config
  overrides no longer wipe them); "I'm signed in to all of these" button; all portals marked connected once at next
  start (user confirmed 8 Dec 01:21). Stale "Checking..." clears after 2 min. Harmless "connection aborted" (tab
  refreshed) no longer logged as an error. ext v1.4.0 (cookies for generic check).
  New test: every data-run button and /api path in app.js/index.html must exist in the engine; browser test clicks
  every Run button and fails on any red "unknown" toast.
- 02:05 NEEDS-YOU NEVER BLOCKS: applications.need (question/login/captcha/manual/stuck). CAPTCHA in Edge mode: 25 s for
  self-clearing checks, then Needs you with the filled tab left open; next job starts at once. Login/question/manual jobs
  don't use a site's daily attempt cap. Signing in (check or "I'm signed in") / answering a question re-queues those jobs.
  Queue > Needs you grouped by what you need to do, with the right button. INDEED: researched current Easily-apply flow
  (contact, phone verify -> Needs you, resume, experience, employer questions, review, submit; optional post-submit steps
  skipped); playbook rewritten; playbook follows the site the agent is on (for_url).
- 03:00 BIG FIXES (user saw old version: half-filled forms, "needs you for 5 seconds"):
  * DASHBOARD POP-UP (ASKS in extension_api, #ask-wrap in UI): questions the agent truly can't answer and CAPTCHA codes
    (picture copied from the page) are asked in the dashboard; answer -> filled into the live form (questions also saved
    to the answer bank). 120 s (ask_wait_seconds), then the job waits in Needs you; a parked CAPTCHA tab is watched and
    marked sent when the site confirms; a code answered later is typed + submitted by the extension. Agent never
    solves CAPTCHAs itself.
  * FILL EVERYTHING FIRST: CAPTCHA boxes hidden from the AI until the end; Next/Submit blocked while required/consent
    fields are empty (optional: one reminder); after 3 blocks -> pop-up. Field labels: nearest text before the field,
    never crossing another field (was: first label in the section -> wrong fields).
  * Naukri chatbot drawer: side panels detected; suggestion lists/chips = "option" elements; failed chat upload skipped.
  * Remove button everywhere; sites saying "not eligible / rejected / closed" -> skipped, not retried.
  * real_questions(): job title / page text never filed as a question; old bogus ones cleaned at start.
  * Only SENT counts toward the target; queue < 25 -> automatic search (every 30 min max). Portal applications paced
    (slow_sites_delay) while careers-page jobs fill the gaps. Per-key AI rate limits. Remote-board jobs auto-applied.
  ext v1.5.0. 67 tests incl. Keka CAPTCHA (pop-up + parked), Naukri chatbot, Google Form, browser UI pop-up.
- 11:40 QUEUE QUALITY: search.parse_portal_title (employer/role/location from job-site titles + shine/glassdoor addresses;
  site names / place names never used as employers; unknown employer -> skipped); Google redirect links dropped;
  filters.location_ok: remote jobs tied to another country rejected unless worldwide/anywhere/India;
  apply.per_company_limit 2 / 30 days (runner._select + db.clean_queue at start, best matches kept);
  title excludes design/UI-UX; "scoring..." label no longer shown on queued jobs.
  On the user's data: 14 renamed, 54 bad links, 35 other-country remote, 6 over company limit -> 77 genuine in line.
- 11:55 FIT TO LEVEL: filters.matches_role = role words in order & close (reverse only if adjacent); level_ok drops
  manager/lead/head/specialist/consultant... unless intern/associate/trainee/junior/APM; experience_ok uses the FEWEST
  years asked (ranges, "minimum", "2+", naukri URL) > 1 -> reject; a site's remote flag no longer overrides a named
  on-site location; foreign city / "(all genders)" in title -> on-site abroad. title_ok falls back to default_roles.
  clean_queue re-checks queued jobs with all rules. User's data: 182 -> 56 jobs in line.
- 12:40 AGENT TEAM (ext v2.0.0): apply.team {careers: 4, portal: 1}. hello() returns free slots per lane; next_job(lane)
  never puts two agents on one company, never overshoots today's target; background.js runs one runApplication per
  slot (Map running), per-sid tab memory, per-agent resume. Prepper (_prepare thread: PREP_SYS -> facts
  PREPARED_FOR_THIS_JOB), Rescuer (first stuck -> smart model + vision + RESCUE note), Reviewer line before submit.
  Live panel: one row per agent. Roles: +associate product manager, growth intern, revops intern, GTM engineering intern
  (added once at start; aliases apm/revops/growth). 68 tests.
  NEXT (user chose): careers pages on a cloud server while the laptop is off -> needs a VM the user creates.
