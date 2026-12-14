"""Picks queued applications and runs the agent.

Speed + safety:
- company career pages (no login): up to `apply.parallel` at once, each in its own clean browser window,
  a few seconds apart
- login portals (LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort): one at a time on your signed-in profile,
  with a slower pace (`ramp.slow_sites_delay`)
- never more than today's ramp target (unless you clicked Apply yourself) and never more than each site's daily
  ATTEMPT cap; round-robin across sites; a site that fails twice in a row pauses until tomorrow
"""
import json
import random
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from .. import db, notify, ramp
from ..settings import CONFIG

DONE_STATES = ("applied", "acknowledged", "assessment", "interview", "offer", "rejected", "skipped")


def _due(limit=300, only_ids=None):
    if only_ids:
        q = ",".join("?" * len(only_ids))
        return db.rows(f"""SELECT a.id AS app_id, a.channel, a.note AS app_note, j.* FROM applications a JOIN jobs j ON j.id=a.job_id
                           WHERE a.id IN ({q})""", tuple(only_ids))
    return db.rows("""SELECT a.id AS app_id, a.channel, a.note AS app_note, j.* FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE a.status='approved' AND j.dup_of IS NULL ORDER BY COALESCE(j.score, 0) DESC, a.id LIMIT ?""", (limit,))


def _cap(site: str) -> int:
    caps = CONFIG["ramp"]["channel_caps"]
    return caps.get(site, caps.get("other", 20))


def at_cap(job: dict, extra: int = 0) -> bool:
    """A daily safety cap protects a single login from looking spammy / getting banned. That's only true of job PORTALS
    (one account: LinkedIn, Naukri, Indeed...). A careers system (Greenhouse, Lever, Ashby, Workable, SmartRecruiters...)
    is thousands of DIFFERENT companies with no shared account, so it is never capped as a whole — the 2-roles-per-company
    limit stops spam there."""
    from ..sources import SOURCES
    ch = job.get("channel") or ""
    if (SOURCES.get(ch) or {}).get("kind") != "portal":
        return False
    return db.attempts_today(ch) + extra >= _cap(ch)


def round_robin(jobs: list[dict], key) -> list[dict]:
    """Interleave jobs by site (best first within each site)."""
    buckets = OrderedDict()
    for j in jobs:
        buckets.setdefault(key(j), []).append(j)
    out = []
    while any(buckets.values()):
        for k in list(buckets):
            if buckets[k]:
                out.append(buckets[k].pop(0))
    return out


def _login_sites() -> set:
    return set(CONFIG.get("connections", {}))


def _select(due, max_apps, dry_run, only_ids, stats):
    """Pick which jobs go now, respecting site pauses and daily attempt caps."""
    from . import agent
    picked, per_site = [], {}
    for job in due:
        if len(picked) >= max_apps:
            break
        if job.get("status_now") in DONE_STATES:
            continue
        tries = db.rows("SELECT COUNT(*) n FROM events WHERE application_id=? AND kind='attempt'", (job["app_id"],))[0]["n"]
        if tries >= 3 and not (job.get("app_note") or "").startswith(("retry from Admin", "you clicked Apply")):
            db.set_status(job["app_id"], "needs_you", f"tried {tries} times without success: left for you (Retry in Admin)", force=True)
            continue
        from ..settings import find_only
        fo = find_only(job)
        if fo:                                     # e.g. We Work Remotely: found there, never applied there
            twin = db.find_duplicate(job["company"], job["title"], "", exclude=job["id"])
            db.set_status(job["app_id"], "skipped", f"only on {fo} (applying there needs a paid account)"
                          + (f": the same job from another site (#{twin}) goes instead" if twin else ""), force=True)
            continue
        site = agent.site_key(job)
        why = db.site_paused(site)
        if why:
            if site not in stats["paused_sites"]:
                stats["paused_sites"].append(site)
            if only_ids:
                db.set_status(job["app_id"], "approved", f"{site} is paused today ({why[:80]}): it goes out tomorrow", force=True)
            continue
        if not dry_run and at_cap(job, per_site.get(job["channel"], 0)):
            if only_ids:
                db.set_status(job["app_id"], "approved", f"{job['channel']} daily safety cap reached: it goes out tomorrow", force=True)
            continue
        limit = int(CONFIG["apply"].get("per_company_limit", 2) or 0)
        mine = bool(only_ids) or (job.get("app_note") or "").startswith("you clicked Apply")
        if limit and not mine and db.company_sent(job["company"], job.get("apply_url") or job.get("url") or "", exclude_app=job["app_id"]) >= limit:
            db.set_status(job["app_id"], "skipped", f"not going ahead: already applied to {limit} roles at {job['company']} "
                                                    f"this month (more looks like spam to recruiters)", force=True)
            continue
        per_site[job["channel"]] = per_site.get(job["channel"], 0) + 1
        picked.append(job)
    return picked


def _handle(page, job, dry_run, only_ids, stats, lock):
    from . import agent
    from .form_filler import NeedsYou
    app_id, site = job["app_id"], agent.site_key(job)
    db.log(app_id, "attempt", site)
    print(f"-> [{app_id}] {job['title']} @ {job['company']} ({site})")
    try:
        res = agent.run(page, job, app_id, dry_run=dry_run,
                        on_captcha=lambda j: notify.send(f"CAPTCHA: solve it in the agent's Chrome window now ({j['company']})"))
        with lock:
            if res["status"] == "applied":
                proof = res.get("proof") or ""
                db.set_status(app_id, "applied", f"sent by agent · confirmation: \"{proof}\"" if proof else "sent by agent",
                              applied_at=db.ts(), screenshot=res["screenshot"], answers=json.dumps(res["answers"]))
                stats["applied"] += 1
                if job["channel"] in CONFIG.get("connections", {}):
                    db.set_connection(job["channel"], "connected", "last application went through")
            else:
                db.set_status(app_id, "approved", "dry run OK: filled, not submitted", force=True,
                              screenshot=res["screenshot"], answers=json.dumps(res["answers"]))
                stats["dry_run"] += 1
            db.site_result(site, True)
    except agent.Done as d:
        db.set_status(app_id, d.status, d.note, force=True)
        with lock:
            stats["skipped"] += 1
    except NeedsYou as e:
        tries = db.rows("SELECT COUNT(*) n FROM events WHERE application_id=? AND kind='attempt'", (app_id,))[0]["n"]
        if e.kind in ("stuck", "error") and tries < 2 and not only_ids:
            db.set_status(app_id, "approved", f"retrying later (first try: {str(e)[:150]})", force=True)
        else:
            db.set_status(app_id, "needs_you", str(e), force=True)
        with lock:
            stats["needs_you"] += 1
        if e.kind == "captcha":
            db.site_result(site, False, "CAPTCHA not solved", max_streak=3)
        elif e.kind == "login":
            db.site_result(site, False, str(e), max_streak=1)
            from .. import connections
            connections.mark_expired(job["channel"], "an application hit a login page")
        elif e.kind in ("stuck", "error"):
            db.site_result(site, False, str(e))
    except Exception as e:
        tries = db.rows("SELECT COUNT(*) n FROM events WHERE application_id=? AND kind='attempt'", (app_id,))[0]["n"]
        msg = str(e).splitlines()[0][:300] if str(e) else type(e).__name__
        retry = tries < 2 and (not only_ids or "closed" in msg.lower())
        db.set_status(app_id, "approved" if retry else "needs_you",
                      f"retrying later (agent error: {msg})" if retry else f"agent error: {msg}", force=True)
        db.site_result(site, False, msg[:200])
        with lock:
            stats["needs_you"] += 1


def run(max_apps: int | None = None, dry_run: bool | None = None, ignore_hours: bool = False,
        only_ids: list[int] | None = None) -> dict:
    from .browser import Browser, Ephemeral

    dry_run = CONFIG["apply"]["dry_run"] if dry_run is None else dry_run
    if only_ids:
        max_apps = len(only_ids)
    elif max_apps is None:
        max_apps = ramp.remaining_today() if ignore_hours else ramp.slots_this_tick()
    elif not dry_run:
        max_apps = min(max_apps, ramp.remaining_today())
    stats = {"applied": 0, "needs_you": 0, "skipped": 0, "dry_run": 0, "target_today": ramp.daily_target(),
             "applied_today_before": db.applied_today(), "paused_sites": []}
    if not max_apps:
        return stats
    due = round_robin(_due(only_ids=only_ids), lambda j: j["channel"])
    picked = _select(due, max_apps, dry_run, only_ids, stats)
    if not picked:
        return stats
    login = _login_sites()
    workers = max(1, int(CONFIG["apply"].get("parallel", 1)))
    if workers == 1:                       # one window: every application in a new tab of the agent's browser
        slow, fast = picked, []
    else:
        slow = [j for j in picked if j["channel"] in login]
        fast = [j for j in picked if j["channel"] not in login]
    lock = threading.Lock()
    lo, hi = CONFIG["ramp"]["delay_seconds"]
    slo, shi = CONFIG["ramp"].get("slow_sites_delay", [60, 180])

    def fast_worker(chunk):
        with Ephemeral() as b:
            for i, job in enumerate(chunk):
                if i:
                    time.sleep(random.uniform(lo, hi) if not dry_run else 1)
                page = b.ctx.new_page()
                try:
                    _handle(page, job, dry_run, only_ids, stats, lock)
                finally:
                    for p in list(b.ctx.pages):
                        try:
                            p.close()
                        except Exception:
                            pass

    pool = None
    if fast:
        chunks = [fast[i::workers] for i in range(min(workers, len(fast)))]
        pool = ThreadPoolExecutor(max_workers=len(chunks), thread_name_prefix="apply")
        futures = [pool.submit(fast_worker, c) for c in chunks]
    if slow:
        b = Browser(); b.__enter__()
        try:
          for i, job in enumerate(slow):
                if i:
                    pause = (slo, shi) if job["channel"] in login else (lo, hi)
                    time.sleep(random.uniform(*pause) if not dry_run else 2)
                try:
                    tab = b.ctx.new_page()         # each application in its own new tab
                except Exception:                  # window was closed: reopen the browser and carry on
                    print("  browser window was closed: reopening it")
                    try:
                        b.__exit__(None, None, None)
                    except Exception:
                        pass
                    b = Browser(); b.__enter__()
                    tab = b.ctx.new_page()
                try:
                    tab.bring_to_front()
                except Exception:
                    pass
                try:
                    _handle(tab, job, dry_run, only_ids, stats, lock)
                finally:
                    try:
                        keep = b.ctx.pages[0] if b.ctx.pages else None
                        for p in list(b.ctx.pages):
                            if p is not keep:
                                try:
                                    p.close()
                                except Exception:
                                    pass
                    except Exception:
                        pass
        finally:
            try:
                b.__exit__(None, None, None)
            except Exception:
                pass
    if pool:
        for f in futures:
            try:
                f.result()
            except Exception as e:
                print(f"  ! parallel worker: {str(e)[:200]}")
        pool.shutdown()
    return stats
