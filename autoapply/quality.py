"""Quality first: which queued job the agents apply to next, and how many interviews / shortlists come back.

What raises the interview rate (Huntr job-search data 2026 and similar):
  * applying on the employer's own careers site instead of a job board (about 1.7x the interview rate),
  * applying early, while a posting is fresh (fewer applicants ahead of you),
  * close fit: the exact role and early-career level, nothing that needs years you don't have,
  * not applying many times to one company (the 2-per-company limit),
  * a note and answers written for this job (the Prepper does that).
Every queued job gets points for these, and the agents take the best first. Your own results feed back: once a source
(LinkedIn, Naukri, company sites...) has 20+ applications, sources that reply more get more weight, those that never
reply get less. Postings older than 45 days are skipped.
"""
import re
import time
from datetime import datetime, timedelta

from . import db
from .settings import CONFIG, now

EMPLOYER_ATS = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "keka", "darwinbox",
                "zohorecruit", "freshteam", "workday", "icims", "successfactors", "taleo", "bamboohr", "jobvite"}
EMPLOYER_SOURCES = {"career_page", "your_link", "careers"} | EMPLOYER_ATS
SENT = ("applied", "acknowledged", "assessment", "interview", "offer", "rejected")
POSITIVE = ("assessment", "interview", "offer")
EARLY = re.compile(r"\b(intern(ship)?|fresher|graduate|new[ -]?grad|entry[ -]?level|junior|trainee|associate|apprentice|"
                   r"0\s*[-–to]+\s*1|campus)\b", re.I)
_cache = {"t": 0, "rates": {}}


def source_of(j: dict) -> str:
    """Where the application goes: the company's own site, or the job board it came from."""
    if (j.get("ats") or "") in EMPLOYER_ATS or (j.get("source") or "") in EMPLOYER_SOURCES:
        return "company site"
    return j.get("source") or j.get("ats") or "other"


def _age_days(j: dict) -> float | None:
    for k in ("posted_at", "found_at"):
        v = j.get(k)
        if not v:
            continue
        try:
            d = datetime.fromisoformat(str(v)[:19].replace("Z", ""))
            return max(0.0, (now().replace(tzinfo=None) - d.replace(tzinfo=None)).total_seconds() / 86400) + (
                0 if k == "posted_at" else 1)          # found date is a day later than posting, on average
        except Exception:
            continue
    return None


def rates() -> dict:
    """{source: {"sent": n, "positive": n, "rate": 0..1}} from your own applications (cached 10 minutes)."""
    if time.time() - _cache["t"] < 600:
        return _cache["rates"]
    q = ",".join("?" * len(SENT))
    rows = db.rows(f"""SELECT a.id, a.status, j.source, j.ats,
                       EXISTS(SELECT 1 FROM emails e WHERE e.application_id=a.id AND e.category IN ('interview','assessment'))
                       AS mail_pos FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.status IN ({q})""", SENT)
    out = {}
    for r in rows:
        s = out.setdefault(source_of(r), {"sent": 0, "positive": 0})
        s["sent"] += 1
        s["positive"] += int(r["status"] in POSITIVE or bool(r["mail_pos"]))
    for s in out.values():
        s["rate"] = s["positive"] / s["sent"] if s["sent"] else 0
    _cache.update(t=time.time(), rates=out)
    return out


def score(j: dict, rate_map: dict | None = None) -> tuple[int, list[str]]:
    """Points for how likely this application is to get a reply, and the reasons (shown on the dashboard)."""
    pts, why = 0, []
    src = source_of(j)
    if src == "company site":
        pts += 30; why.append("on the company's own site")
    elif src in ("google", "google_jobs"):
        pts += 10
    age = _age_days(j)
    if age is not None:
        if age <= 2:
            pts += 25; why.append("posted in the last 2 days")
        elif age <= 7:
            pts += 15; why.append("posted this week")
        elif age <= 14:
            pts += 5
        elif age > 30:
            pts -= 25; why.append("over a month old")
    title = (j.get("title") or "").lower()
    roles = [r.lower() for r in (CONFIG.get("search", {}).get("default_roles") or [])]
    if any(r in title for r in roles):
        pts += 15; why.append("exact role match")
    if EARLY.search(title):
        pts += 10; why.append("early-career role")
    if j.get("score") is not None:
        pts += (int(j["score"]) - 60) // 2
    r = (rate_map if rate_map is not None else rates()).get(src)
    if r and r["sent"] >= 20:
        if r["positive"]:
            pts += min(25, round(r["rate"] * 250)); why.append(f"{src} replies to you {round(r['rate'] * 100)}% of the time")
        elif r["sent"] >= 40:
            pts -= 10
    return pts, why


def too_old(j: dict) -> bool:
    age = _age_days(j)
    return age is not None and age > int((CONFIG.get("quality") or {}).get("max_age_days", 45))


def rank(jobs: list[dict]) -> list[dict]:
    """Best chance of an interview first; postings past the age limit are skipped with a note."""
    rm, keep = rates(), []
    for j in jobs:
        if j.get("app_id") and too_old(j):
            db.set_status(j["app_id"], "skipped", f"posted over {int((CONFIG.get('quality') or {}).get('max_age_days', 45))}"
                                                  " days ago: old postings rarely reply")
            continue
        j["quality"], j["quality_why"] = score(j, rm)
        keep.append(j)
    return sorted(keep, key=lambda j: -j["quality"])


def results() -> dict:
    """This week's applications vs interviews/shortlists, against your weekly goal."""
    goal = CONFIG.get("quality") or {}
    since = (now() - timedelta(days=7)).isoformat()
    sent_week = db.rows(f"""SELECT COUNT(*) n FROM applications WHERE applied_at >= ? AND status IN
                            ({','.join('?' * len(SENT))})""", (since, *SENT))[0]["n"]
    pos = db.rows("""SELECT COUNT(DISTINCT COALESCE(application_id, id)) n FROM emails
                     WHERE category IN ('interview','assessment') AND received_at >= ?""", (since,))[0]["n"]
    pos = max(pos, db.rows("""SELECT COUNT(*) n FROM applications WHERE status IN ('assessment','interview','offer')
                              AND updated_at >= ?""", (since,))[0]["n"])
    rm = rates()
    total_sent = sum(r["sent"] for r in rm.values())
    total_pos = sum(r["positive"] for r in rm.values())
    days = db.rows("""SELECT substr(applied_at,1,10) d, COUNT(*) n FROM applications WHERE applied_at >= ?
                      GROUP BY d ORDER BY d""", (since,))
    return {"goal_week": int(goal.get("interviews_per_week", 21)), "per_day": int(goal.get("applications_per_day", 45)),
            "sent_week": sent_week, "positive_week": pos,
            "rate": round(100 * total_pos / total_sent, 1) if total_sent else None,
            "total_sent": total_sent, "total_positive": total_pos, "days": days,
            "by_source": sorted(({"source": k, **v, "rate": round(100 * v["rate"], 1)} for k, v in rm.items()),
                                key=lambda x: -x["sent"])}
