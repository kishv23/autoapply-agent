"""Your job filters, like LinkedIn's: role families, experience level, years asked, where, cities, work mode, how recent,
words, companies, pay. Set in Admin > Filters; nothing selected = everything. Every job is checked against them when it
is found AND again while it waits in line, so changing a filter takes effect at once (and loosening one brings back the
jobs it had set aside)."""
import json
import re
from datetime import datetime, timedelta

from . import db

LEVELS = ["internship", "entry", "associate", "mid", "senior"]
WHERE = ["india", "remote_india", "remote_anywhere", "abroad"]
DEFAULT = {"families": [], "levels": ["internship", "entry", "associate"], "max_years": 2, "where": [], "cities": [], "work_mode": [],
           "posted_days": 0, "include_words": [], "exclude_words": [], "exclude_companies": [], "min_pay_inr": 0,
           "auto_approve": True}
TAG = "filtered: "                 # notes of jobs a filter set aside (they come back when the filter is loosened)

_INTERN = re.compile(r"\b(intern|internship|trainee|apprentice|co-?op|summer (analyst|associate))\b", re.I)
_ENTRY = re.compile(r"\b(junior|jr\.?|graduate|grad|fresher|freshers|entry|new grad|campus|apm|associate product manager|"
                    r"0\s*-\s*[12]\s*(yrs?|years?)|early career|level i\b|level 1\b|i$)\b", re.I)
_SENIOR = re.compile(r"\b(senior|sr\.?|lead|principal|staff|head|director|vp|vice president|chief|architect|manager|"
                     r"expert|strategist|officer|partner)\b", re.I)
_MID = re.compile(r"\b(ii|iii|level 2|level 3|mid|experienced|specialist|consultant)\b", re.I)
_ASSOC = re.compile(r"\bassociate\b", re.I)


def get() -> dict:
    try:
        saved = json.loads(db.get_settings().get("job_filters") or "null") or {}
    except Exception:
        saved = {}
    if isinstance(saved, str):
        saved = json.loads(saved)
    return {**DEFAULT, **saved}


def save(f: dict) -> dict:
    clean = {k: f.get(k, DEFAULT[k]) for k in DEFAULT}
    for k in ("cities", "include_words", "exclude_words", "exclude_companies"):
        v = clean[k]
        clean[k] = [x.strip() for x in (v.split(",") if isinstance(v, str) else v) if str(x).strip()]
    clean["max_years"] = None if clean["max_years"] in (None, "", "any") else int(clean["max_years"])
    clean["posted_days"] = int(clean["posted_days"] or 0)
    clean["min_pay_inr"] = int(clean["min_pay_inr"] or 0)
    db.put_setting("job_filters", json.dumps(clean))
    return clean


def level_of(title: str) -> str:
    t = title or ""
    if _INTERN.search(t):
        return "internship"
    if _ENTRY.search(t):
        return "entry"
    if _SENIOR.search(t):
        return "senior"
    if _ASSOC.search(t):
        return "associate"
    if _MID.search(t):
        return "mid"
    return "entry"                 # no level word ("Software Engineer", "GTM Engineer"): treated as entry; years decide


def where_of(job: dict) -> str:
    from .filters import is_india, is_remote, location_ok, title_place_ok
    loc, rem = job.get("location") or "", job.get("is_remote")
    remote = is_remote(loc, rem, (job.get("description") or "")[:3000])
    if is_india(loc) or (is_india(job.get("title") or "") and not remote):
        return "india"
    if remote:
        open_india = location_ok(loc, rem) and title_place_ok(job.get("title") or "", rem)
        return "remote_india" if open_india else "remote_anywhere"
    return "abroad"


def mode_of(job: dict) -> str:
    t = f"{job.get('location') or ''} {job.get('title') or ''} {(job.get('description') or '')[:2000]}".lower()
    if job.get("is_remote") or re.search(r"\bremote\b|work from home|wfh", t):
        return "remote"
    if re.search(r"\bhybrid\b", t):
        return "hybrid"
    return "onsite"


def check(job: dict, f: dict | None = None) -> tuple[bool, str]:
    """(passes, why not) for one job under your filters."""
    from .filters import family_of, min_years, pay_ok, title_ok
    f = f or get()
    title = job.get("title") or ""
    desc = job.get("description") or ""
    fam = family_of(title)
    if f["families"]:
        if fam not in f["families"]:
            return False, "not one of your role families" + (f" ({fam})" if fam else "")
    elif not (title or "").strip():                 # no family picked = every role
        return False, "no title"
    lvl = level_of(title)
    if f["levels"] and lvl not in f["levels"]:
        return False, f"{lvl} level (your filter: {', '.join(f['levels'])})"
    if f["max_years"] is not None:
        y = min_years(f"{desc} {job.get('url') or ''}")
        if y is not None and y > f["max_years"]:
            return False, f"asks for {y}+ years (your filter: up to {f['max_years']})"
    if f["where"]:
        w = where_of(job)
        if w not in f["where"]:
            return False, {"india": "in India", "remote_india": "remote, open to India", "remote_anywhere": "remote, not open to India",
                           "abroad": "on-site abroad"}[w] + " (not in your Where filter)"
    if f["cities"]:
        loc = f"{job.get('location') or ''} {title}".lower()
        if not any(c.lower() in loc for c in f["cities"]) and mode_of(job) != "remote":
            return False, f"not in {', '.join(f['cities'])}"
    if f["work_mode"] and mode_of(job) not in f["work_mode"]:
        return False, f"{mode_of(job)} (your filter: {', '.join(f['work_mode'])})"
    if f["posted_days"]:
        when = job.get("posted_at") or job.get("found_at") or ""
        try:
            if when and datetime.fromisoformat(when[:19]) < datetime.now() - timedelta(days=f["posted_days"]):
                return False, f"posted over {f['posted_days']} days ago"
        except ValueError:
            pass
    text = f"{title} {desc[:4000]}".lower()
    if f["include_words"] and not any(w.lower() in text for w in f["include_words"]):
        return False, "none of your must-have words"
    bad = next((w for w in f["exclude_words"] if re.search(rf"\b{re.escape(w.lower())}\b", title.lower())), None)
    if bad:
        return False, f"title has '{bad}' (excluded)"
    co = (job.get("company") or "").lower()
    if any(c.lower() and c.lower() in co for c in f["exclude_companies"]):
        return False, "company excluded"
    if f["min_pay_inr"]:
        from . import filters as F
        old = F.S.get("min_monthly_pay_inr")
        F.S["min_monthly_pay_inr"] = f["min_pay_inr"]
        try:
            ok, why = pay_ok(job)
        finally:
            F.S["min_monthly_pay_inr"] = old
        if not ok:
            return False, why
    return True, ""


def apply_to_line() -> dict:
    """Re-check the whole line (and the jobs a filter set aside) against your filters right now."""
    f = get()
    out, back = 0, 0
    for r in db.rows("""SELECT a.id, a.status, a.note, j.* FROM applications a JOIN jobs j ON j.id=a.job_id
                        WHERE j.dup_of IS NULL AND a.applied_at IS NULL AND (a.status IN ('approved','awaiting_approval')
                        OR (a.status='skipped' AND a.note LIKE ?))""", (TAG + "%",)):
        ok, why = check(dict(r), f)
        if not ok and r["status"] != "skipped":
            db.set_status(r["id"], "skipped", TAG + why, force=True); out += 1
        elif ok and r["status"] == "skipped":
            db.set_status(r["id"], "approved" if f["auto_approve"] else "awaiting_approval",
                          "back in line: fits your filters now", force=True); back += 1
    with db.conn() as c:            # jobs turned down at scoring only for a filter get a fresh look
        n = c.execute("UPDATE jobs SET verdict='new' WHERE verdict='rejected' AND score_reason LIKE ?", (TAG + "%",)).rowcount
    return {"set_aside": out, "back_in_line": back, "rechecked": n}


def counts() -> dict:
    """How many jobs in the dashboard pass now, and why the others don't (shown live as you change filters)."""
    from collections import Counter
    f = get()
    why = Counter()
    ok = 0
    for r in db.rows("""SELECT j.* FROM jobs j WHERE j.dup_of IS NULL AND NOT EXISTS (SELECT 1 FROM applications a WHERE
                        a.job_id=j.id AND a.applied_at IS NOT NULL)"""):
        p, w = check(dict(r), f)
        if p:
            ok += 1
        else:
            why[re.sub(r"\(.*", "", w).strip()] += 1
    return {"passing": ok, "why_not": why.most_common(8)}
