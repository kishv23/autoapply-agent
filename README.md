# AutoApply

**Start:** double-click `start.bat`. It starts the engine and opens the portal at http://localhost:8600
(HTML/CSS/JavaScript in `web/`, served by `autoapply/web.py`). Everything (accounts, queue, applications,
questions, career pages, settings, live log) is in the portal.

Finds fresher GTM engineer, AI engineer intern, product intern and founder's office roles worldwide, scores each
one against your resume, applies through company career pages, and tracks every recruiter reply in one dashboard.

```
discover (job boards + company career pages + LinkedIn hiring posts)
  -> filter + AI score (0-100)  -> approve (days 1-3)  -> bot fills + submits  -> Gmail watcher sorts replies -> alerts
```

## One-time setup (about 30 minutes)

1. **Install** Python 3.11 or 3.12 from python.org (tick *Add python.exe to PATH*) and Google Chrome.
2. **Double-click `setup.bat`.** It creates a virtual environment, installs everything and the browser.
3. **Open `.env` in Notepad** and paste:
   - An AI key: by default `GEMINI_API_KEY` (free, aistudio.google.com) and `GROQ_API_KEY` (free, console.groq.com).
     To use OpenAI or others instead, change `config.yaml -> llm` (each provider's address is listed there).
   - `SERPER_API_KEY`: free at serper.dev. Needed to find company career pages and LinkedIn hiring posts.
   - `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`: optional phone alerts. Make a bot with @BotFather, then get your id from @userinfobot.
4. **Fill every `TODO` in `data/answers.yaml`** (stipend, availability, notice period...). The agent only uses facts
   from this file and `data/profile.json`. Anything missing sends that job to *Needs you* instead of guessing.
   `data/resume.pdf` is the resume that gets uploaded. Its email must be the inbox you connect in step 5.
5. **Connect Gmail** (for reply tracking):
   1. Go to console.cloud.google.com, create a project, then open *APIs & Services* and enable the **Gmail API**.
   2. Open the *OAuth consent screen*, choose External, and add your Gmail address as a **test user**.
   3. Under *Credentials*, create an OAuth client ID with type **Desktop app** and download the JSON.
   4. Save it as `data\gmail_credentials.json`, then run `.venv\Scripts\python -m autoapply inbox` once and log in.
6. **Connect your job portals** in the dashboard's **Accounts** tab (LinkedIn, Naukri, Internshala, Wellfound,
   Unstop, Cutshort). *Connect* opens a normal Chrome window on the agent's own profile at that portal's login page:
   sign in any way you like ("Continue with Google", other SSO, OTP, or password), then **close the Chrome window**.
   The tab turns green once the agent confirms the login. To do all portals at once:
   `.venv\Scripts\python -m autoapply login` (one Chrome window, one tab per portal).
   Your passwords never pass through AutoApply. Logins are checked every morning; if a portal logs you out, it
   turns red, pauses itself, alerts you, and *Reconnect* fixes it.

## First run: do a dry run before going live

Open a terminal in this folder:

```
.venv\Scripts\activate
python -m autoapply find-companies      # finds companies on Greenhouse/Lever/Ashby hiring for your roles
python -m autoapply discover            # pulls jobs (takes several minutes)
python -m autoapply score               # filters + AI scores; good jobs land in the dashboard
start.bat                               # opens the portal at http://localhost:8600; approve a few jobs in Queue
python -m autoapply apply --dry-run --limit 2   # fills forms but does NOT submit
```

Check `data\screenshots\` and the *All applications* tab (the proof viewer shows every answer the agent gave).
Go live from the portal: press **Start bot** (top right). Keep the `start.bat` window open; the agent runs on its own:

| What | When |
|---|---|
| Search job boards + career pages, then score | every 4 hours |
| Apply (spread evenly from 10:00 to 20:00, 1.5-5 min apart) | every 20 minutes |
| Check Gmail for replies | every 10 minutes |
| Search Internshala, Wellfound, Unstop, Cutshort (logged-in browser) | 08:40, 13:40, 18:40 |
| Find new companies, collect LinkedIn hiring posts | daily at 09:05, posts at 09:30 and 17:30 |
| Summary on Telegram | 21:00 |

## Warm-up ramp

`config.yaml -> ramp`: 4, 8, 14, 25, 40, 60, 80, then 100 a day. Days 1-3 need your click in **Approve**.
LinkedIn and Naukri are capped at 15 a day. You can change any number there.

## Your daily 10 minutes

- **Approve** tab (days 1-3 only): approve or skip queued jobs.
- **Questions** tab: answer new questions once; waiting jobs retry automatically.
- **Needs you** tab: CAPTCHAs, logins, stuck runs, and sites the agent doesn't handle (e.g. Workday).
  Click *Open application*, apply by hand, then click **I applied** so it's tracked.
  If the reason says "add these to answers.yaml", add the answer once and click *Retry agent*. It won't ask again.
- **Replies** tab and Telegram alerts: interviews, assessments, offers, rejections.
- **Hiring posts** tab: download the CSV and feed it to your cold email / calling system
  (or run `python -m autoapply export-leads`).

## All commands

`python -m autoapply <command>`: `web` (the portal), `init`, `status`, `login`, `find-companies`, `discover [--only boards|careers]`,
`portals [--site internshala]`, `connect --site linkedin`, `check [--site naukri]`, `disconnect --site unstop`,
`score`, `apply [--limit N] [--dry-run]`, `inbox`, `posts`, `export-leads`, `run` (the scheduler).

## How it decides

1. **Rule filter (free):** the title must match a target role. Senior, lead and director titles are dropped.
   Outside India, remote only. Jobs asking for 3+ years are dropped.
2. **AI score:** OpenAI scores the fit against your profile and checks work authorization for remote roles abroad.
   Score >= `scoring.min_score` (65) gets queued.
3. **Where it applies:** every site in `apply.auto_sites`: LinkedIn (Easy Apply and external), Naukri,
   Internshala, Wellfound, Unstop, Cutshort, Greenhouse, Lever, Ashby and plain employer career pages.
   Workday and anything needing a new account go to *Needs you*.

## How the applying agent works

Each screen: it reads the page (fields, buttons, errors, a small screenshot), OpenAI returns a batch of actions
for the whole screen (fill everything, then one Next/Submit click), the agent types and clicks at human speed,
and checks the page moved on. Per-site hints live in `autoapply/apply/playbooks.py` (plain English, edit freely).

Safety rules:
- Stuck detector: same screen 3 times means stop and hand it to you.
- Pre-submit review: refuses to send if a location field names a country other than India.
- Closed or already-applied jobs are skipped automatically.
- Daily attempt caps per site (failures count too) and round-robin across sites.
- A site that fails twice in a row, or logs you out, pauses itself until tomorrow (*Sites* tab to unpause).
- Questions it can't answer go to the *Questions* tab. Answer once and it reuses the answer forever and retries the waiting jobs.

## Safety rules built in

- Never invents facts: unknown required question means *Needs you*.
- Never solves CAPTCHAs: it pauses 2 minutes and alerts you so you can solve it, otherwise *Needs you*.
- Never applies twice to the same company + title.
- A screenshot and the full answer list are kept for every submission.

## Troubleshooting

- `429` / blocked while discovering: job boards rate-limit. The agent waits and retries next cycle. Lower
  `results_per_search` if it keeps happening.
- Form errors on one ATS: set `apply.dry_run: true`, run `apply --limit 1`, look at the screenshot, send it to Claude.
- Model name / rate-limit errors: change `llm.fast.model` / `llm.smart.model` in config.yaml, or lower
  `llm.max_calls_per_minute`. Free tiers have daily caps: if you hit them, move just `smart` to a paid model.
- Tests: `pip install pytest` then `python -m pytest -q tests`.

Build status and next phases: see `PROGRESS.md`.
