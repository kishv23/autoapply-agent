"""Admin: the control room. Everything the agent does and everything you can change about it, in one place, so you can
train, tune and fix it yourself: filters, the search agent (find -> approve -> apply), sites (daily limits, pause, off,
priority by drag and drop), the agent's weak spots with their reasons, what it has learned, and its settings."""
import json
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from . import db, jobfilters, tasks
from .settings import CONFIG
from .sources import SOURCES


def _s(k, default=None):
    v = db.get_settings().get(k)
    if v in (None, ""):
        return default
    try:
        return json.loads(v) if isinstance(v, str) else v
    except (TypeError, ValueError):
        return v


def apply_saved():
    """Your Admin changes win over config.yaml (called at startup and after every change)."""
    caps = _s("admin_caps", {}) or {}
    CONFIG["ramp"]["channel_caps"].update({k: int(v) for k, v in caps.items()})
    off = _s("admin_off_sites")
    if off is not None:
        CONFIG["apply"]["off_sites"] = off
        CONFIG["apply"]["auto_sites"] = [k for k in CONFIG["apply"]["auto_sites"] if k not in set(off)]
    for k, path in {"time_cap": ("apply", "max_seconds_per_application"), "portal_gap": ("ramp", "slow_sites_delay"),
                    "per_company_limit": ("apply", "per_company_limit")}.items():
        v = _s("admin_" + k)
        if v is not None:
            CONFIG[path[0]][path[1]] = v


def _secs_by_app(since: str) -> dict:
    """Seconds from the agent starting an application to its outcome."""
    starts, out = {}, {}
    for e in db.rows("SELECT application_id a, kind, ts, detail FROM events WHERE ts >= ? AND kind IN ('attempt','status') ORDER BY id",
                     (since,)):
        if e["kind"] == "attempt":
            starts[e["a"]] = e["ts"]
        elif e["a"] in starts and not (e["detail"] or "").startswith("approved"):
            try:
                d = (datetime.fromisoformat(e["ts"][:19]) - datetime.fromisoformat(starts.pop(e["a"])[:19])).total_seconds()
                if d < 1800:                            # longer = it waited on you (a CAPTCHA, a question): not agent time
                    out[e["a"]] = d
            except ValueError:
                pass
    return out


REASONS = [("sign in", "site wants you to sign in"), ("captcha", "CAPTCHA"), ("cloudflare", "bot check (Cloudflare)"),
           ("stopped changing", "page stopped changing (stuck on a field or button)"), ("lost the application", "tab lost / put to sleep"),
           ("took over", "too slow (over the time limit)"), ("couldn't find a way", "no Apply button found"),
           ("set aside by fix", "set aside by Fix"), ("question", "a question only you can answer"), ("document", "asked for a document"),
           ("closed", "job closed"), ("weak fit", "weak fit (Prepper)"), ("filtered", "your filters"), ("pays", "pay below your floor"),
           ("already appl", "2-per-company limit"), ("email", "apply by email only"), ("dialog", "a pop-up it couldn't close"),
           ("too many steps", "too many steps"), ("error", "agent error")]


def reason_of(t: str) -> str:
    t = (t or "").lower()
    return next((lab for k, lab in REASONS if k in t), "other")


def sites_view() -> list[dict]:
    from .apply import runner
    today = datetime.now().strftime("%Y-%m-%d")
    since = (datetime.now() - timedelta(days=7)).isoformat()
    secs = _secs_by_app(since)
    apps = db.rows("""SELECT a.id, a.channel, a.status, a.applied_at, a.note, a.updated_at FROM applications a
                      WHERE a.updated_at >= ? OR a.status IN ('approved','awaiting_approval')""", (since,))
    tried = {r["a"] for r in db.rows("SELECT DISTINCT application_id a FROM events WHERE kind='attempt' AND ts >= ?", (since,))}
    per = defaultdict(lambda: {"tried": 0, "sent": 0, "failed": 0, "secs": [], "reasons": Counter(), "in_line": 0, "sent_today": 0})
    for r in apps:
        p = per[r["channel"] or "other"]
        if r["status"] in ("approved", "awaiting_approval"):
            p["in_line"] += 1
        if r["id"] in tried:
            p["tried"] += 1
            if r["applied_at"] and r["applied_at"] >= since:
                p["sent"] += 1
                if r["id"] in secs:
                    p["secs"].append(secs[r["id"]])
            elif r["status"] in ("needs_you", "skipped"):
                p["failed"] += 1; p["reasons"][reason_of(r["note"])] += 1
        if (r["applied_at"] or "").startswith(today):
            p["sent_today"] += 1
    paused = {r["site"]: r for r in db.rows("SELECT * FROM site_state WHERE paused_until > ?", (db.ts(),))}
    prio = _s("admin_site_priority", []) or []
    off = set(CONFIG["apply"].get("off_sites") or [])
    find_only = set(CONFIG["apply"].get("find_only_sites") or ["weworkremotely"])
    out = []
    for k in set(per) | {k for k in SOURCES if SOURCES[k].get("kind") in ("portal", "ats")} :
        p = per[k]
        if not (p["tried"] or p["in_line"] or k in prio or k in paused) and k not in ("linkedin", "naukri", "indeed", "glassdoor",
                                                                                     "greenhouse", "lever", "ashby", "workday"):
            continue
        sp = [v for s, v in paused.items() if s == k or s.startswith(k + "/") or k in s]
        out.append({"site": k, "name": (SOURCES.get(k) or {}).get("name", k).split(" (")[0], "kind": (SOURCES.get(k) or {}).get("kind", "other"),
                    "cap": runner._cap(k), "used_today": db.attempts_today(k), "sent_today": p["sent_today"], "in_line": p["in_line"],
                    "tried_7d": p["tried"], "sent_7d": p["sent"], "success": round(100 * p["sent"] / p["tried"]) if p["tried"] else None,
                    "avg_secs": round(sum(p["secs"]) / len(p["secs"])) if p["secs"] else None,
                    "reasons": p["reasons"].most_common(3), "paused": sp[0]["reason"] if sp else None,
                    "state": "off" if k in off else "find_only" if k in find_only else "on",
                    "prio": prio.index(k) if k in prio else 999})
    out.sort(key=lambda x: (x["prio"], -x["in_line"], -x["tried_7d"]))
    return out


def weak_spots(limit: int = 60) -> dict:
    since = (datetime.now() - timedelta(days=7)).isoformat()
    secs = _secs_by_app(since)
    rows = db.rows("""SELECT a.id, a.channel, a.status, a.note, a.updated_at, j.company, j.title, COALESCE(j.apply_url, j.url) link
                      FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.updated_at >= ? AND a.applied_at IS NULL
                      AND (a.status='needs_you' OR (a.status='skipped' AND a.note NOT LIKE ? AND a.note NOT LIKE '%by you%'
                      AND a.note NOT LIKE '%already appl%' AND a.note NOT LIKE '%same job%'))
                      AND EXISTS (SELECT 1 FROM events e WHERE e.application_id=a.id AND e.kind='attempt')
                      ORDER BY a.updated_at DESC LIMIT ?""", (since, jobfilters.TAG + "%", limit))
    slow = [{"id": a, "secs": round(v)} for a, v in secs.items() if v > 90]
    slow_rows = {r["id"]: r for r in db.rows(f"""SELECT a.id, a.channel, j.company, j.title FROM applications a JOIN jobs j ON
                 j.id=a.job_id WHERE a.id IN ({",".join(str(x["id"]) for x in slow) or 0})""")}
    by = Counter(reason_of(r["note"]) for r in rows)
    return {"failures": [{**r, "reason": reason_of(r["note"]), "secs": round(secs[r["id"]]) if r["id"] in secs else None} for r in rows],
            "by_reason": by.most_common(), "slow": sorted([{**x, **slow_rows.get(x["id"], {})} for x in slow],
                                                          key=lambda x: -x["secs"])[:15],
            "avg_secs": round(sum(secs.values()) / len(secs)) if secs else None,
            "median_secs": sorted(secs.values())[len(secs) // 2] if secs else None}


def search_agent() -> dict:
    t = [x for x in tasks.running() if x["name"] in ("search", "boards_now")] if hasattr(tasks, "running") else []
    from . import scheduler
    today = datetime.now().strftime("%Y-%m-%d")
    return {"running": bool(t), "busy_applying": scheduler.busy_applying(),
            "last_search": float(db.get_settings().get("last_search") or 0),
            "found_today": db.rows("SELECT COUNT(*) n FROM jobs WHERE found_at >= ? AND dup_of IS NULL", (today,))[0]["n"],
            "waiting_approval": db.rows("SELECT COUNT(*) n FROM applications WHERE status='awaiting_approval'")[0]["n"],
            "to_check": db.rows("SELECT COUNT(*) n FROM jobs WHERE verdict='new' AND dup_of IS NULL")[0]["n"],
            "auto_approve": jobfilters.get().get("auto_approve", True),
            "recent": db.rows("""SELECT a.id, j.company, j.title, j.location, a.channel, a.status FROM applications a JOIN jobs j ON
                                 j.id=a.job_id WHERE a.status='awaiting_approval' ORDER BY a.id DESC LIMIT 30""")}


def view() -> dict:
    jf = jobfilters.get()
    return {"filters": jf, "filter_counts": jobfilters.counts(), "families": list(__import__("autoapply.filters", fromlist=["FAMILIES"]).FAMILIES),
            "levels": jobfilters.LEVELS, "where": jobfilters.WHERE, "sites": sites_view(), "weak": weak_spots(),
            "search": search_agent(), "memory": {
                "answers": db.rows("SELECT COUNT(*) n FROM questions WHERE answer IS NOT NULL")[0]["n"],
                "drafts": db.rows("SELECT COUNT(*) n FROM questions WHERE answer IS NULL AND draft IS NOT NULL")[0]["n"],
                "lessons": db.rows("SELECT COUNT(*) n FROM site_lessons")[0]["n"] if db.rows(
                    "SELECT name FROM sqlite_master WHERE name='site_lessons'") else 0,
                "recent": db.rows("""SELECT id, question, COALESCE(answer, draft) value, answer IS NOT NULL confirmed FROM questions
                                     WHERE COALESCE(answer, draft) IS NOT NULL ORDER BY COALESCE(answered_at, updated_at, created_at) DESC LIMIT 40""")},
            "settings": {"time_cap": CONFIG["apply"].get("max_seconds_per_application", 150),
                         "portal_gap": CONFIG["ramp"].get("slow_sites_delay", [30, 90]),
                         "per_company_limit": CONFIG["apply"].get("per_company_limit", 2)}}


def act(body: dict) -> dict:
    r = act2(body)
    if r is not None:
        return r
    a = body.get("action")
    if a == "filters":
        f = jobfilters.save(body.get("filters") or {})
        r = jobfilters.apply_to_line()
        tasks.log(f"[admin] filters saved: {r['set_aside']} set aside, {r['back_in_line']} back in line")
        return {"ok": True, "filters": f, **r, "counts": jobfilters.counts()}
    if a == "cap":
        caps = _s("admin_caps", {}) or {}
        caps[body["site"]] = max(0, min(200, int(body["value"])))
        db.put_setting("admin_caps", json.dumps(caps)); apply_saved()
        tasks.log(f"[admin] {body['site']} daily limit = {caps[body['site']]}")
        return {"ok": True}
    if a in ("pause", "resume"):
        with db.conn() as c:
            if a == "pause":
                c.execute("""INSERT INTO site_state (site, paused_until, reason, fail_streak) VALUES (?,?,?,0)
                             ON CONFLICT(site) DO UPDATE SET paused_until=excluded.paused_until, reason=excluded.reason""",
                          (body["site"], (datetime.now() + timedelta(days=1)).astimezone().isoformat(timespec="seconds"),
                           "paused by you in Admin"))
            else:
                c.execute("UPDATE site_state SET paused_until=NULL, fail_streak=0 WHERE site=? OR site LIKE ?",
                          (body["site"], body["site"] + "/%"))
        return {"ok": True}
    if a in ("off", "on"):
        off = set(_s("admin_off_sites", CONFIG["apply"].get("off_sites") or []) or [])
        (off.add if a == "off" else off.discard)(body["site"])
        db.put_setting("admin_off_sites", json.dumps(sorted(off)))
        CONFIG["apply"]["auto_sites"] = sorted(set(CONFIG["apply"]["auto_sites"]) | ({body["site"]} if a == "on" else set()))
        apply_saved()
        return {"ok": True}
    if a == "priority":
        db.put_setting("admin_site_priority", json.dumps(body.get("order") or []))
        return {"ok": True}
    if a == "settings":
        for k in ("time_cap", "per_company_limit"):
            if body.get(k) not in (None, ""):
                db.put_setting("admin_" + k, json.dumps(int(body[k])))
        if body.get("portal_gap"):
            lo, hi = [int(x) for x in str(body["portal_gap"]).replace(" ", "").split("-")[:2]]
            db.put_setting("admin_portal_gap", json.dumps([lo, max(lo, hi)]))
        apply_saved()
        return {"ok": True}
    if a == "approve_all":
        with db.conn() as c:
            n = c.execute("UPDATE applications SET status='approved', note='approved by you in Admin', updated_at=? WHERE status='awaiting_approval'",
                          (db.ts(),)).rowcount
        from . import extension_api as X
        X.ring()
        return {"ok": True, "approved": n}
    if a == "approve":
        db.set_status(int(body["id"]), "approved", "approved by you in Admin", force=True)
        return {"ok": True}
    if a == "search_now":
        from .web import search_everything
        return {"ok": True, "task": tasks.submit("search", search_everything)}
    if a == "memory":
        with db.conn() as c:
            if body.get("delete"):
                c.execute("DELETE FROM questions WHERE id=?", (int(body["id"]),))
            else:
                c.execute("UPDATE questions SET answer=?, answered_at=? WHERE id=?", (body.get("value", ""), db.ts(), int(body["id"])))
        return {"ok": True}
    if a == "retry":
        db.set_status(int(body["id"]), "approved", "retry from Admin", force=True)
        from . import extension_api as X
        X.prioritize(int(body["id"]))                  # next up
        X.ring()
        return {"ok": True}
    raise ValueError("unknown admin action")


# ======================================================================= the agent's brain, end to end
def live() -> dict:
    """The application being worked on right now: who's doing what, every field and who filled it, why, how long."""
    from . import extension_api as X
    out = []
    for s in list(X.SESSIONS.values()):
        el = time.time() - s.get("started", time.time())
        seen = s.get("seen_vals") or {}
        filled_by = {}
        for a in s.get("answers") or []:
            filled_by[str(a.get("q"))] = a.get("by") or "agent"
        out.append({
            "app_id": s["app_id"], "company": s["job"].get("company"), "title": s["job"].get("title"),
            "site": s["job"].get("channel"), "url": s.get("url"), "host": s.get("host"), "step": s.get("step"),
            "elapsed": round(el), "ai_secs": round(s.get("ai_total", 0), 1), "your_secs": round(s.get("human_secs", 0)),
            "roles": s.get("roles", {}), "actor": s.get("actor"), "thought": s.get("thought"),
            "log": (s.get("log") or [])[-40:], "history": (s.get("history") or [])[-12:],
            "fields": [{"q": q, "v": x["v"], "by": "you" if x.get("by_you") else filled_by.get(q, "agent")} for q, x in seen.items()][:60],
            "ask": X.ASKS.get(s.get("ask")) and {k: X.ASKS[s["ask"]][k] for k in ("kind", "fields")} if s.get("ask") else None,
            "final_clicked": s.get("final_clicked"), "fit": (s.get("facts", {}).get("PREPARED_FOR_THIS_JOB") or {}).get("fit_score")})
    nxt = []
    try:
        from .apply import runner
        from . import quality
        due = quality.rank([j for j in runner._due() if j["app_id"] not in {s["app_id"] for s in X.SESSIONS.values()}])[:6]
        nxt = [{"company": j["company"], "title": j["title"], "site": j["channel"], "quality": round(j.get("quality", 0), 1),
                "why": j.get("quality_why") or ""} for j in due]
    except Exception:
        pass
    return {"sessions": out, "next": nxt, "why_waiting": X.STATE.get("why"), "extension_seen": round(time.time() - X.STATE.get("last_seen", 0)),
            "version": X.STATE.get("version"), "batch_on": bool(__import__("autoapply.scheduler", fromlist=["AUTO_APPLY"]).AUTO_APPLY.get("on")),
            "recent": (X.STATE.get("recent") or [])[-12:]}


def pipeline() -> dict:
    """Today, stage by stage, with the reason for every job that dropped out."""
    day = datetime.now().strftime("%Y-%m-%d")
    q = lambda sql, *a: db.rows(sql, a)[0]["n"]
    found = q("SELECT COUNT(*) n FROM jobs WHERE found_at >= ? AND dup_of IS NULL", day)
    rej = db.rows("""SELECT score_reason r, COUNT(*) n FROM jobs WHERE found_at >= ? AND verdict='rejected' AND dup_of IS NULL
                     GROUP BY 1 ORDER BY 2 DESC LIMIT 8""", (day,))
    att = {r["a"] for r in db.rows("SELECT DISTINCT application_id a FROM events WHERE kind='attempt' AND ts >= ?", (day,))}
    outc = Counter()
    for r in db.rows(f"SELECT status, note FROM applications WHERE id IN ({','.join(map(str, att)) or 0})"):
        outc["sent" if r["status"] in ("applied", "acknowledged", "interview", "assessment", "offer", "rejected") else
             f"{r['status']}: {reason_of(r['note'])}"] += 1
    aside = db.rows("""SELECT note r, COUNT(*) n FROM applications WHERE status='skipped' AND updated_at >= ? AND
                       (note LIKE ? OR note LIKE 'not going ahead%' OR note LIKE 'closed%') GROUP BY 1 ORDER BY 2 DESC LIMIT 8""",
                    (day, jobfilters.TAG + "%"))
    def merge(rows):
        c = Counter()
        for r in rows:
            k = re.sub(r"₹[\d,]+", "₹…", r["r"] or "other")
            k = re.sub(r"\b\d+\+? years", "N+ years", re.sub(r"\(.*?\)", "", k)).strip(" :")
            k = re.sub(r"^(filtered|not going ahead): ", "", k)
            c[k[:90]] += r["n"]
        return c.most_common(8)
    rej = db.rows("""SELECT score_reason r, COUNT(*) n FROM jobs WHERE found_at >= ? AND verdict='rejected' AND dup_of IS NULL
                     GROUP BY 1""", (day,))
    aside = db.rows("""SELECT note r, COUNT(*) n FROM applications WHERE status='skipped' AND updated_at >= ? AND
                       (note LIKE ? OR note LIKE 'not going ahead%' OR note LIKE 'closed%') GROUP BY 1""", (day, jobfilters.TAG + "%"))
    return {"found": found, "rejected": sum(r["n"] for r in rej), "rejected_why": merge(rej),
            "in_line": q("SELECT COUNT(*) n FROM applications WHERE status='approved'"),
            "waiting_approval": q("SELECT COUNT(*) n FROM applications WHERE status='awaiting_approval'"),
            "set_aside_why": merge(aside),
            "tried": len(att), "outcomes": outc.most_common(), "sent": outc.get("sent", 0),
            "needs_you": q("SELECT COUNT(*) n FROM applications WHERE status='needs_you'")}


def apps(qs: str = "", limit: int = 150) -> list:
    rows = db.rows("""SELECT a.id, a.status, a.channel, a.note, a.updated_at, a.applied_at, j.company, j.title,
                      (SELECT MIN(ts) FROM events e WHERE e.application_id=a.id AND e.kind='attempt') started
                      FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE EXISTS (SELECT 1 FROM events e WHERE e.application_id=a.id AND e.kind='attempt')
                      AND (? = '' OR j.company LIKE ? OR j.title LIKE ? OR a.channel LIKE ?)
                      ORDER BY a.updated_at DESC LIMIT ?""", (qs, f"%{qs}%", f"%{qs}%", f"%{qs}%", limit))
    secs = _secs_by_app((datetime.now() - timedelta(days=30)).isoformat())
    return [{**r, "secs": round(secs[r["id"]]) if r["id"] in secs else None, "reason": reason_of(r["note"])} for r in rows]


def app_detail(app_id: int) -> dict:
    """Replay of one application: every step, what the agent saw, why it acted, what it did, what came back."""
    from pathlib import Path
    from .settings import DATA
    a = db.rows("""SELECT a.*, j.company, j.title, j.location, j.url, j.apply_url, j.score, j.score_reason FROM applications a
                   JOIN jobs j ON j.id=a.job_id WHERE a.id=?""", (app_id,))
    steps = []
    f = Path(DATA) / "traces" / f"app_{app_id}.jsonl"
    if f.exists():
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines()[-200:]:
            try:
                steps.append(json.loads(line))
            except ValueError:
                pass
    try:
        answers = json.loads((a[0]["answers"] if a else None) or "[]")
    except (TypeError, ValueError):
        answers = []
    return {"app": a[0] if a else None, "steps": steps, "answers": answers,
            "events": db.rows("SELECT ts, kind, detail FROM events WHERE application_id=? ORDER BY id", (app_id,))}


def brain() -> dict:
    from .apply import playbooks
    try:
        rules = json.loads(db.get_settings().get("admin_rules") or "{}")
    except ValueError:
        rules = {}
    lessons = []
    if db.rows("SELECT name FROM sqlite_master WHERE name='site_lessons'"):
        lessons = db.rows("""SELECT site, COUNT(*) n, SUM(ok) ok, ROUND(AVG(secs)) secs, ROUND(AVG(steps),1) steps, MAX(at) last,
                             (SELECT path FROM site_lessons l2 WHERE l2.site=l.site AND l2.ok=1 ORDER BY at DESC LIMIT 1) path,
                             (SELECT note FROM site_lessons l3 WHERE l3.site=l.site AND l3.ok=0 ORDER BY at DESC LIMIT 1) last_fail
                             FROM site_lessons l GROUP BY site ORDER BY n DESC LIMIT 60""")
    books = [{"name": k, "hint": (b.get("hint") or "")[:700]} for k, b in playbooks.PLAYBOOKS.items()] + \
            [{"name": n, "hint": (b.get("hint") or "")[:700]} for _, n, b in getattr(playbooks, "FORM_PLAYBOOKS", [])]
    return {"rules": rules, "lessons": lessons, "playbooks": books}


def ai_view() -> dict:
    from . import keys
    try:
        v = keys.view()
    except Exception as e:
        return {"error": str(e)[:200]}
    return {"providers": [{"name": p["name"], "in_use": p["in_use"], "working": p["working"],
                           "keys": [{k2: k.get(k2) for k2 in ("n", "last4", "status", "out", "org")} for k in p["keys"]]}
                          for p in v["providers"] if p["keys"]],
            "models": CONFIG["llm"].get("chain") or CONFIG["llm"].get("models")}


def needs_you() -> dict:
    """Every job waiting for you, with why the agent couldn't do it and how many times it tried."""
    rows = db.rows("""SELECT a.id, a.channel, a.note, a.need, a.updated_at, j.company, j.title, COALESCE(j.apply_url, j.url) link,
                      (SELECT COUNT(*) FROM events e WHERE e.application_id=a.id AND e.kind='attempt') tries
                      FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status='needs_you' ORDER BY a.updated_at DESC LIMIT 400""")
    for r in rows:
        r["reason"] = reason_of(r["note"])
    return {"rows": rows, "by_reason": Counter(r["reason"] for r in rows).most_common()}


def act2(body: dict):
    """Actions of the new Admin tabs."""
    from . import extension_api as X
    a = body.get("action")
    if a == "rules":
        db.put_setting("admin_rules", json.dumps({k: v for k, v in (body.get("rules") or {}).items() if v is not None}))
        tasks.log("[admin] you taught the agent new rules: used from its next step")
        return {"ok": True}
    if a == "forget_lessons":
        with db.conn() as c:
            c.execute("DELETE FROM site_lessons WHERE site=?", (body["site"],))
        return {"ok": True}
    if a == "skip_current":
        for s in list(X.SESSIONS.values()):
            if not body.get("app_id") or s["app_id"] == int(body["app_id"]):
                s["cancelled"] = ("skipped", "skipped by you in Admin")
        return {"ok": True}
    if a == "skip":
        db.set_status(int(body["id"]), "skipped", "removed by you before the agent tried it", force=True)
        return {"ok": True}
    if a == "mark_applied":                          # "I applied myself": never tried again, counts in Sent tracker
        i = int(body["id"])
        db.set_status(i, "applied", "applied by you", force=True, applied_at=db.ts())
        X.cancel(i, "applied", "applied by you")
        return {"ok": True}
    if a == "next":                                  # "Do this next" / dropped on Now applying
        i = int(body["id"])
        X.STATE["priority"] = [i] + [x for x in X.STATE.get("priority") or [] if x != i]
        db.put_setting("your_order", json.dumps(X.STATE["priority"]))
        return {"ok": True}
    if a == "order":                                 # drag and drop: this exact order, top first
        ids = [int(x) for x in body.get("ids") or []]
        X.STATE["priority"] = ids
        db.put_setting("your_order", json.dumps(ids))
        return {"ok": True}
    if a == "batch":
        from .web import start_batch, stop_bot
        return start_batch() if body.get("on") else (stop_bot() or {"ok": True})
    return None


def siteName(k: str) -> str:
    return (SOURCES.get(k) or {}).get("name", (k or "other").title()).split(" (")[0]


def up_next(limit: int = 12) -> dict:
    """What the agent is doing now, and the next jobs in the exact order it will take them (so you can remove one first)."""
    from . import extension_api as X, quality
    from .apply import agent as A, runner
    from .settings import find_only
    cur = None
    for s in list(X.SESSIONS.values())[:1]:
        stage = ("Checking it went through" if s.get("final_clicked") else "Waiting for you" if s.get("ask") or s.get("handed")
                 else "Filling the form" if s.get("step", 0) > 1 else "Opening the job")
        cur = {"app_id": s["app_id"], "company": s["job"].get("company"), "title": s["job"].get("title"), "site": s["job"].get("channel"),
               "location": s["job"].get("location"), "step": s.get("step"), "elapsed": round(time.time() - s.get("started", time.time())),
               "stage": stage, "roles": s.get("roles", {}), "last": ((s.get("log") or [{}])[-1] or {}).get("text", ""),
               "filled": len(s.get("seen_vals") or {}), "fields": [{"q": q[:60], "v": x["v"][:40], "you": x.get("by_you")}
                                                                   for q, x in list((s.get("seen_vals") or {}).items())[-6:]]}
    busy = {s["app_id"] for s in X.SESSIONS.values()}
    due = [j for j in runner._due() if j["app_id"] not in busy]
    due = quality.rank(due)
    prio_sites = _s("admin_site_priority", []) or []
    first = list(X.STATE.get("priority") or [])
    off = set(CONFIG["apply"].get("off_sites") or [])
    import re as _re
    seen_keys = set()                                 # NO repeats: one row per opening (same company + same role = one)
    if cur:
        seen_keys.add((_re.sub(r"[^a-z0-9]", "", (cur["company"] or "").lower())[:20], _re.sub(r"\s+", " ", (cur["title"] or "").lower()).strip()[:40]))
    out, later, held = [], [], Counter()
    for j in due:
        site = A.site_key(j)
        if j["channel"] in off or find_only(j):
            continue
        key = (_re.sub(r"[^a-z0-9]", "", (j["company"] or "").lower())[:20], _re.sub(r"\s+", " ", (j["title"] or "").lower()).strip()[:40])
        if key in seen_keys:                          # already in the list (any site): never show the same job/role twice
            continue
        seen_keys.add(key)
        why_later = None
        if db.site_paused(site):
            held[f"{j['channel']} paused"] += 1; why_later = f"{siteName(j['channel'])} paused (goes tomorrow)"
        elif runner.at_cap(j):
            held[f"{j['channel']} at today's limit"] += 1; why_later = f"{siteName(j['channel'])} at today's safety limit (goes tomorrow)"
        (later if why_later else out).append((j, why_later))
    out.sort(key=lambda t: (first.index(t[0]["app_id"]) if t[0]["app_id"] in first else len(first),
                            prio_sites.index(t[0]["channel"]) if t[0]["channel"] in prio_sites else 99, -t[0].get("quality", 0)))
    later.sort(key=lambda t: -t[0].get("quality", 0))
    def row(j, when=None):
        return {"app_id": j["app_id"], "job_id": j["id"], "title": j["title"], "company": j["company"], "site": j["channel"],
                "location": j.get("location"), "remote": j.get("is_remote"), "quality": round(j.get("quality", 0)),
                "why": j.get("quality_why") or [], "url": j.get("apply_url") or j.get("url"), "yours": j["app_id"] in first, "when": when}
    nxt = [row(j) for j, _ in out[:limit]]
    later_rows = [row(j, w) for j, w in later[:max(10, limit - len(nxt))]]
    return {"current": cur, "next": nxt, "later": later_rows, "total": len(out), "later_total": len(later), "size": limit,
            "held": held.most_common(4), "batch_on": bool(__import__("autoapply.scheduler", fromlist=["AUTO_APPLY"]).AUTO_APPLY.get("on")),
            "why_waiting": X.STATE.get("why"), "median_secs": weak_spots().get("median_secs")}
