"""Watches the application inbox, classifies replies, updates the tracker, sends alerts."""
import base64
import html
import re
from email.utils import parseaddr, parsedate_to_datetime

from .. import db, notify
from ..llm import chat_json
from ..settings import CONFIG, DATA

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CREDS = DATA / "gmail_credentials.json"   # downloaded from Google Cloud Console (Desktop app OAuth client)
TOKEN = DATA / "gmail_token.json"         # first account (older versions); moved into TOKENS on first run
TOKENS = DATA / "gmail_tokens"            # one sign-in per inbox: <email>.json

CLASSIFY_SYS = """You triage emails in a job seeker's inbox.
Categories: "acknowledged" (auto "we received your application"), "rejected", "assessment" (test/assignment/
coding challenge), "interview" (asks to schedule/attend an interview or call), "offer", "recruiter_outreach"
(recruiter reaching out about a role not tied to a known application), "other" (not job related, newsletters,
job alerts, OTPs, marketing).
APPLICATIONS (id | company | title):
{apps}
Return {{"category": "...", "application_id": <id from the list or null>, "company": "", "role": "",
"summary": "one short line, include any deadline or proposed time"}}
"company" = the hiring company (not the job portal); "role" = the job title the email is about.
Job ALERTS / newsletters advertising openings ("X is hiring", "jobs for you") are "other", not "recruiter_outreach"."""


def wanted() -> list[str]:
    """Inboxes to track (config inbox.accounts), e.g. the Gmail on your resume + the one your job portals use."""
    return [a.strip().lower() for a in CONFIG["inbox"].get("accounts", []) if a and "@" in a]


def _migrate():
    TOKENS.mkdir(exist_ok=True)
    if TOKEN.exists():
        try:
            email = _build(_creds(TOKEN)).users().getProfile(userId="me").execute()["emailAddress"].lower()
            (TOKENS / f"{email}.json").write_text(TOKEN.read_text(encoding="utf-8"), encoding="utf-8")
            TOKEN.rename(TOKEN.with_suffix(".json.moved"))
        except Exception as e:
            print(f"  ! gmail: couldn't move the old sign-in: {e}")


def connected() -> list[str]:
    _migrate()
    return sorted(p.stem.lower() for p in TOKENS.glob("*@*.json"))


def _creds(path):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def _build(creds):
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def connect(email_hint: str | None = None) -> str:
    """Opens Google's sign-in in your browser; pick the account to track. Returns the email that was connected."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CREDS.exists():
        raise RuntimeError("Missing data/gmail_credentials.json (see README, step 5)")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDS), SCOPES)
    kw = {"login_hint": email_hint} if email_hint else {}
    creds = flow.run_local_server(port=0, prompt="select_account consent", **kw)
    email = _build(creds).users().getProfile(userId="me").execute()["emailAddress"].lower()
    TOKENS.mkdir(exist_ok=True)
    (TOKENS / f"{email}.json").write_text(creds.to_json(), encoding="utf-8")
    print(f"  Gmail connected: {email}")
    return email


def service(email: str | None = None):
    accs = connected()
    if not accs:
        connect(email)
        accs = connected()
    email = (email or accs[0]).lower()
    return _build(_creds(TOKENS / f"{email}.json"))


def _body(payload) -> str:
    texts, htmls = [], []

    def walk(p):
        mt, data = p.get("mimeType", ""), (p.get("body") or {}).get("data")
        if data:
            raw = base64.urlsafe_b64decode(data + "===").decode("utf-8", "ignore")
            (texts if mt == "text/plain" else htmls if mt == "text/html" else []).append(raw)
        for c in p.get("parts", []) or []:
            walk(c)
    walk(payload)
    if texts:
        return "\n".join(texts)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(" ".join(htmls))))


SENT_PROOF = ("acknowledged", "rejected", "assessment", "interview", "offer")   # only possible if you applied


def _app_list() -> str:
    apps = db.rows("""SELECT a.id, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE a.status NOT IN ('skipped') AND j.dup_of IS NULL ORDER BY a.id DESC LIMIT 400""")
    return "\n".join(f"{a['id']} | {a['company']} | {a['title']}" for a in apps) or "(none yet)"


GENERIC_CO = {"linkedin", "indeed", "naukri", "glassdoor", "shine", "www", "remote", "all", "india", "unstop",
              "monster", "foundit", "wellfound", "internshala", "", "other", "company", "careers"}


def _company_matches(app_id: int, sender: str, subject: str, body: str, email_company: str | None) -> bool:
    """True only if THIS email is really about the matched application's company (same guard the fallback uses).
    Stops an email from, say, Horrazon being pinned to an unrelated SmartRecruiters job."""
    a = db.rows("""SELECT j.company, j.url, j.apply_url FROM applications ap JOIN jobs j ON j.id=ap.job_id WHERE ap.id=?""", (app_id,))
    if not a:
        return False
    a = a[0]
    comp = db.norm(a["company"] or "")
    hay = db.norm(f"{sender} {subject} {body[:1500]} {email_company or ''}")
    squashed = hay.replace(" ", "")
    if comp and comp not in GENERIC_CO and len(comp) >= 3 and re.search(rf"\b{re.escape(comp)}\b", hay):
        return True
    keys = [k for k in db.company_keys(a["company"], a["apply_url"] or a["url"]) if k not in GENERIC_CO]
    if any(len(k) >= 5 and k in squashed for k in keys):   # a real company key (not "linkedin"/"indeed"/a portal name)
        return True
    ec = db.norm(email_company or "")
    if ec and len(ec) >= 4 and comp and comp not in GENERIC_CO and (ec in comp or comp in ec):
        return True
    # sender's domain matches the APPLICATION's company / apply domain (careers@horrazon.in -> a Horrazon job)
    dom = (sender.split("@")[-1].split(".")[0] if "@" in sender else "").lower()
    if dom and len(dom) >= 4 and dom not in GENERIC_CO:
        keys = [k for k in db.company_keys(a["company"], a["apply_url"] or a["url"]) if k not in GENERIC_CO]
        if (comp and comp not in GENERIC_CO and (dom in comp or comp in dom)) or any(dom == k or (len(k) >= 4 and (dom in k or k in dom)) for k in keys):
            return True
    return False


def fix_wrong_matches() -> int:
    """One-time cleanup: an email pinned to the wrong company is unlinked, re-homed to the right company, and the
    wrongly-flagged application is put back to how it was (e.g. a Horrazon interview wrongly shown under a SmartRecruiters job)."""
    bad = []
    for e in db.rows("""SELECT id, application_id, from_addr, subject, snippet, category, company, received_at
                        FROM emails WHERE application_id IS NOT NULL AND direction='in' AND category != 'other'"""):
        if not _company_matches(e["application_id"], parseaddr(e["from_addr"])[1], e["subject"] or "", e["snippet"] or "", e["company"]):
            bad.append(e)
    affected = set()
    for e in bad:                                  # phase 1: unlink every wrong email and re-home it to the right company
        affected.add(e["application_id"])
        right = record_own_application(e["company"], e["subject"], "applied by you · confirmed by email",
                                       e["received_at"]) if e["company"] and db.norm(e["company"]) not in GENERIC_CO else None
        with db.conn() as c:
            c.execute("UPDATE emails SET application_id=? WHERE id=?", (right, e["id"]))
        if right and e["category"] in ("acknowledged", "rejected", "assessment", "interview", "offer"):
            db.set_status(right, e["category"], (e["snippet"] or "")[:200] or None)
    for wrong in affected:                         # phase 2: a job that lost all its reply emails goes back to how it was
        if db.rows("""SELECT 1 FROM emails WHERE application_id=? AND category IN
                      ('acknowledged','rejected','assessment','interview','offer')""", (wrong,)):
            continue
        st = db.rows("SELECT status, applied_at FROM applications WHERE id=?", (wrong,))
        if st and st[0]["status"] in ("acknowledged", "rejected", "assessment", "interview", "offer"):
            db.set_status(wrong, "applied" if st[0]["applied_at"] else "approved",
                          "status corrected: an email had been matched to the wrong job", force=True)
    return len(bad)


def _fallback_match(sender: str, subject: str, body: str, include_queued: bool = False):
    """Application whose company this email is about (company name or careers-page name in sender/subject/body)."""
    hay = db.norm(f"{sender} {subject} {body[:1500]}")
    squashed = hay.replace(" ", "")
    skip = "('skipped')" if include_queued else "('awaiting_approval','approved','skipped')"
    for a in db.rows(f"""SELECT a.id, j.company, j.url, j.apply_url FROM applications a JOIN jobs j ON j.id=a.job_id
                         WHERE a.status NOT IN {skip} AND j.dup_of IS NULL ORDER BY a.id DESC"""):
        name = db.norm(a["company"])
        if len(name) >= 3 and re.search(rf"\b{re.escape(name)}\b", hay):
            return a["id"]
        if any(len(k) >= 5 and k in squashed for k in db.company_keys(a["company"], a["apply_url"] or a["url"])):
            return a["id"]
    return None


def record_own_application(company: str, title: str, note: str, when: str, url: str = "") -> int | None:
    """You applied somewhere yourself (an email proves it): put it in the Sent tracker, linked to the job if we have it."""
    company, title = (company or "").strip()[:80], (title or "").strip()[:200] or "Application"
    if not company:
        return None
    jid = db.find_duplicate(company, title, url)
    if not jid:
        db.add_job({"source": "your_email", "ats": "other", "company": company, "title": title, "url": url or "",
                    "description": ""})
        jid = db.find_duplicate(company, title, url)
    if not jid:
        return None
    app = db.rows("SELECT id, applied_at FROM applications WHERE job_id=?", (jid,))
    if not app:
        with db.conn() as c:
            c.execute("""INSERT INTO applications (job_id, channel, status, note, applied_at, created_at, updated_at)
                         VALUES (?,?,?,?,?,?,?)""", (jid, "other", "applied", note, when, db.ts(), db.ts()))
            c.execute("UPDATE jobs SET verdict='queued' WHERE id=? AND verdict!='queued'", (jid,))
        return db.rows("SELECT id FROM applications WHERE job_id=?", (jid,))[0]["id"]
    if not app[0]["applied_at"]:
        db.set_status(app[0]["id"], "applied", note, force=True, applied_at=when)
        from .. import extension_api as X
        X.cancel(app[0]["id"], "applied", note)          # the agent must not apply a second time
    return app[0]["id"]


APPLY_SUBJECT = re.compile(r"\b(application for|applying for|application[:\-–]|resume for|cv for|job application|"
                           r"interested in the .* (role|position|internship))", re.I)


def run(max_messages: int = 100) -> dict:
    """Every connected inbox: replies in (classified, matched to applications) and your job emails out."""
    total = {"inboxes": {}}
    for email in connected():
        try:
            total["inboxes"][email] = run_one(email, max_messages)
        except Exception as e:
            print(f"  ! gmail {email}: {str(e)[:160]}")
            total["inboxes"][email] = {"error": str(e)[:160]}
    return total


def _sent(svc, email, stats):
    """Outbound: job emails you sent from this inbox (follow-ups, applications by email)."""
    res = svc.users().messages().list(userId="me", q="in:sent newer_than:14d", maxResults=50).execute()
    for m in res.get("messages", []):
        if db.rows("SELECT 1 FROM emails WHERE gmail_id=?", (m["id"],)):
            continue
        msg = svc.users().messages().get(userId="me", id=m["id"], format="metadata",
                                         metadataHeaders=["To", "Subject", "Date"]).execute()
        h = {x["name"].lower(): x["value"] for x in msg["payload"].get("headers", [])}
        subj, to = h.get("subject", ""), h.get("to", "")
        if not re.search(r"applica|resume|cv\b|position|role|intern|opening|follow.?up|referral|job", f"{subj} {msg.get('snippet','')}", re.I):
            continue
        try:
            received = parsedate_to_datetime(h.get("date")).isoformat()
        except Exception:
            received = db.ts()
        app_id = _fallback_match(parseaddr(to)[1], subj, msg.get("snippet", ""), include_queued=True)
        if APPLY_SUBJECT.search(subj) and not re.match(r"\s*(re|fwd?|fw)\s*:", subj, re.I):
            company = parseaddr(to)[1].split("@")[-1].split(".")[0].title()
            role = re.sub(r"(?i).*?(application for|applying for|resume for|cv for|job application[:\-–]?)\s*", "", subj).strip(" -:–")
            note = f"applied by you · emailed {parseaddr(to)[1]} from {email}"
            if app_id:
                st = db.rows("SELECT applied_at FROM applications WHERE id=?", (app_id,))
                if st and not st[0]["applied_at"]:
                    db.set_status(app_id, "applied", note, force=True, applied_at=received)
                    from .. import extension_api as X
                    X.cancel(app_id, "applied", note)
            elif company.lower() not in ("gmail", "yahoo", "outlook", "hotmail"):
                app_id = record_own_application(company, role or subj, note, received)
            stats["applied_by_email"] = stats.get("applied_by_email", 0) + 1
        with db.conn() as c:
            c.execute("""INSERT OR IGNORE INTO emails (gmail_id, application_id, from_addr, subject, snippet, received_at,
                         category, company, summary, account, direction) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                      (m["id"], app_id, to, subj, msg.get("snippet", ""), received, "outbound",
                       parseaddr(to)[1].split("@")[-1].split(".")[0].title(), f"you emailed {to}"[:200], email, "out"))
        stats["sent"] = stats.get("sent", 0) + 1


def run_one(email: str, max_messages: int = 100) -> dict:
    svc = service(email)
    stats = {"checked": 0, "new": 0, "matched": 0, "alerts": 0}
    try:
        _sent(svc, email, stats)
    except Exception as e:
        print(f"  ! gmail sent mail ({email}): {str(e)[:120]}")
    res = svc.users().messages().list(userId="me", q=CONFIG["inbox"]["gmail_query"], maxResults=max_messages).execute()
    apps_text = _app_list()
    for m in res.get("messages", []):
        stats["checked"] += 1
        if db.rows("SELECT 1 FROM emails WHERE gmail_id=?", (m["id"],)):
            continue
        msg = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
        headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
        sender, subject = headers.get("from", ""), headers.get("subject", "")
        body = _body(msg["payload"])
        try:
            received = parsedate_to_datetime(headers.get("date")).isoformat()
        except Exception:
            received = db.ts()
        jobby = re.search(r"applica|interview|assessment|offer|candida|position|role|hiring|recruit|thank you for|regret|shortlist|next step",
                          f"{subject} {body[:3000]}", re.I)
        if not jobby:
            out = {"category": "other", "summary": ""}          # not about a job: no AI call
        else:
            try:
                out = chat_json(CLASSIFY_SYS.format(apps=apps_text),
                                f"From: {sender}\nSubject: {subject}\n\n{body[:2000]}")
            except Exception as e:
                print(f"  ! reply check paused (AI quota): {str(e)[:120]}")
                break                                            # try the rest next round, don't burn the quota

        if not isinstance(out, dict):
            out = {"category": "other", "summary": ""}
        cat = out.get("category", "other")
        app_id = out.get("application_id")
        if not isinstance(app_id, int) or not db.rows("SELECT 1 FROM applications WHERE id=?", (app_id,)):
            app_id = _fallback_match(parseaddr(sender)[1], subject, body,
                                     include_queued=cat in SENT_PROOF) if cat != "other" else None
        # GUARD: never pin an email to an application whose company it isn't about (wrong-match protection)
        if app_id and cat != "other" and not _company_matches(app_id, parseaddr(sender)[1], subject, body, out.get("company")):
            print(f"  · ignored a wrong match: '{subject[:40]}' -> app {app_id} (company doesn't match)")
            app_id = None
        if not app_id and cat in SENT_PROOF and out.get("company"):
            # you applied somewhere yourself (or on a portal that sent its own confirmation): track it
            app_id = record_own_application(out.get("company"), out.get("role") or subject,
                                            f"applied by you · confirmed by email to {email}", received)
        with db.conn() as c:
            c.execute("""INSERT OR IGNORE INTO emails (gmail_id, application_id, from_addr, subject, snippet,
                         received_at, category, company, summary, account, direction) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                      (m["id"], app_id, sender, subject, msg.get("snippet", ""), received, cat,
                       out.get("company"), out.get("summary"), email, "in"))
        stats["new"] += 1
        if app_id and cat in ("acknowledged", "rejected", "assessment", "interview", "offer"):
            st = db.rows("SELECT status, applied_at FROM applications WHERE id=?", (app_id,))
            if st and not st[0]["applied_at"]:     # the company confirmed it: you applied yourself
                db.set_status(app_id, "applied", f"applied by you · confirmed by email to {email}", force=True, applied_at=received)
                from .. import extension_api as X
                X.cancel(app_id, "applied", "applied by you")
            db.set_status(app_id, cat, out.get("summary"))
            stats["matched"] += 1
        if cat in CONFIG["inbox"]["alert_on"]:
            notify.send(f"{cat.upper()}: {out.get('company') or sender}\n{subject}\n{out.get('summary','')}")
            stats["alerts"] += 1
    return stats
