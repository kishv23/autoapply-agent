"""Score new jobs: rule filters first, then an LLM fit score. Good jobs get an application row."""
import json

from . import db, ramp
from .ats_detect import channel_for
from .filters import prefilter
from .llm import chat_json
from .settings import CONFIG, load_profile

SYS = """You screen jobs for one candidate. Be strict and honest.
Candidate profile (JSON): {profile}

Hard rules:
- Candidate is a student/fresher graduating 2027 with ~21 months of internships. Roles must be internships,
  new-grad, entry-level or 0-1 years. Reject anything that really needs 2+ years of full-time experience.
- Candidate is in Pune, India. India-based roles: onsite, hybrid or remote all OK.
  Roles outside India: ONLY if fully remote AND open to candidates in India (reject if it requires US/EU/UK
  work authorization, residency, or a specific non-India time-zone location).
- Target roles: {targets}.

Return JSON: {{"score": 0-100, "verdict": "apply"|"skip", "role_type": "internship"|"full_time"|"contract",
"remote_ok_from_india": true|false|null, "years_required": number|null,
"reasons": ["max 3 short reasons"], "red_flags": ["short"]}}"""


def score_job(job: dict, profile: dict) -> dict:
    jd = (job.get("description") or "")[: CONFIG["scoring"]["max_jd_chars"]]
    user = (f"Title: {job['title']}\nCompany: {job['company']}\nLocation: {job.get('location')}\n"
            f"Remote flag: {bool(job.get('is_remote'))}\nSource: {job.get('source')}\n\nDescription:\n{jd}")
    return chat_json(SYS.format(profile=json.dumps(profile)[:6000], targets=", ".join(profile["target_roles"])), user)


def run(limit: int = 200) -> dict:
    profile = load_profile()
    min_score = CONFIG["scoring"]["min_score"]
    ai_gate = CONFIG["scoring"].get("ai_gate", False)
    stats = {"scored": 0, "queued": 0, "rejected": 0}
    jobs = db.rows("SELECT * FROM jobs WHERE verdict='new' ORDER BY id DESC LIMIT ?", (limit,))
    if jobs:
        print(f"  scoring {len(jobs)} new jobs against your profile...")
    for job in jobs:
        ok, why = prefilter(job)
        if not ok:
            _verdict(job["id"], "rejected", 0, why)
            stats["rejected"] += 1
            continue
        if not ai_gate:      # you decided: every fresher job for your roles is applied to; no AI fit check
            _verdict(job["id"], "queued", None, "matches your roles · fresher level")
            _queue(job)
            stats["queued"] += 1
            continue
        try:
            res = score_job(job, profile)
        except Exception as e:
            print(f"  ! scoring {job['company']} / {job['title']}: {e}")
            continue
        stats["scored"] += 1
        if stats["scored"] % 10 == 0:
            print(f"  scored {stats['scored']}/{len(jobs)} · {stats['queued']} matches so far")
        score = int(res.get("score") or 0)
        reason = "; ".join(res.get("reasons", []) + [f"flag: {f}" for f in res.get("red_flags", [])])
        if res.get("verdict") == "apply" and score >= min_score:
            _verdict(job["id"], "queued", score, reason)
            _queue(job)
            stats["queued"] += 1
        else:
            _verdict(job["id"], "rejected", score, reason)
            stats["rejected"] += 1
    return stats


def _verdict(job_id, verdict, score, reason):
    with db.conn() as c:
        c.execute("UPDATE jobs SET verdict=?, score=?, score_reason=? WHERE id=?", (verdict, score, reason, job_id))


def _queue(job: dict):
    auto = job["ats"] in CONFIG["apply"]["auto_sites"]
    if not auto:
        status, note = "needs_you", f"{job['ats']} isn't auto-applied: apply by hand from the dashboard (one click opens it)"
    elif ramp.approval_required() or not __import__("autoapply.jobfilters", fromlist=["get"]).get().get("auto_approve", True):
        status, note = "awaiting_approval", "found by the search agent: approve in Admin to send"
    else:
        status, note = "approved", ""
    with db.conn() as c:
        c.execute("""INSERT OR IGNORE INTO applications (job_id, channel, status, note, created_at, updated_at, need)
                     VALUES (?,?,?,?,?,?,?)""", (job["id"], channel_for(job["ats"]), status, note, db.ts(), db.ts(),
                                                "manual" if status == "needs_you" else None))
