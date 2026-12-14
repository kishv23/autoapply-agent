"""Per-portal agents — one owner per job portal.

Each portal you switched on (LinkedIn, Naukri, Indeed, Internshala, Unstop, YC Work at a Startup, ...) has its own
agent that owns it end to end: finding openings, filtering to your roles, applying, and learning what works on THAT
portal so it gets better every time it applies there. Agents take turns — one at a time, never in parallel — so no
portal is hit hard enough to look automated.

When a portal job's apply flow leaves for an outside site (an external careers page / third-party ATS), the portal
agent hands that one job to the Closer — the general agent that can apply anywhere — and immediately goes back to
finding and applying more on its own portal. Anything found outside these portals (company career pages, HRMS/ATS
systems) is the Closer's too. Everything here is controllable from Admin > Agents.
"""
from __future__ import annotations

import time

from . import db
from .settings import CONFIG, now
from .sources import SOURCES, GOOGLE_HOSTS, name as site_name

# ---- Phase 1: the portals you chose to switch on first -----------------------------------------------------------
PHASE1 = ["linkedin", "workatastartup", "naukri", "indeed", "internshala", "unstop"]

# The Closer: the general agent that applies on any outside site handed to it. Not a portal of its own.
CLOSER = "closer"

# Safe daily caps. The single-login portals that actively detect automation stay conservative; the rest push toward
# your 25-30 target. Change any of these in Admin > Agents (saved as channel_caps, so one cap system, not two).
SAFE_CAP = {"linkedin": 15, "naukri": 15, "indeed": 12, "glassdoor": 10}
DEFAULT_CAP = 30

# Compact, in-domain search terms spanning your five families (AI eng, GTM, data, product, SDE) at intern / fresher
# level. Each agent searches these on its own portal, so no family or portal gets crowded out by the others.
FAMILY_KEYWORDS = [
    "AI engineer intern", "machine learning intern", "GTM engineer", "growth intern", "founder's office",
    "data analyst intern", "business analyst intern", "product intern", "associate product manager",
    "software engineer intern", "SDE intern", "full stack developer intern",
]

RISKY = {"linkedin", "naukri", "indeed", "glassdoor"}


def engine_of(key: str) -> str:
    """How this portal is mined: 'jobspy' (LinkedIn / Naukri / Indeed direct scraper) or 'google' (Serper site search)."""
    return "jobspy" if "jobspy" in SOURCES.get(key, {}).get("search", []) else "google"


def cap(key: str) -> int:
    """One daily safety cap per portal: your Admin value (channel_caps) wins, else the safe default."""
    caps = CONFIG.get("ramp", {}).get("channel_caps", {}) or {}
    if key in caps:
        try:
            return int(caps[key])
        except (TypeError, ValueError):
            pass
    return SAFE_CAP.get(key, DEFAULT_CAP)


def _off() -> set:
    return set(db.get_settings().get("agents_off") or [])


def enabled(key: str) -> bool:
    return key not in _off()


def set_enabled(key: str, on: bool) -> None:
    off = _off()
    off.discard(key) if on else off.add(key)
    db.put_setting("agents_off", sorted(off))


def phase1() -> list[str]:
    return [k for k in PHASE1 if k in SOURCES]


def roles() -> list[str]:
    """What the agents search for. Your Admin role families still decide what is KEPT (filters.title_ok); this is only
    the net cast, kept broad across your five families so SDE and data roles aren't starved by GTM-only keywords."""
    return FAMILY_KEYWORDS


def registry() -> list[dict]:
    """Every Phase-1 portal agent with its live config — the backbone the scheduler, caps and Admin all read."""
    return [{"key": k, "name": site_name(k), "engine": engine_of(k), "hosts": GOOGLE_HOSTS.get(k, []),
             "cap": cap(k), "enabled": enabled(k), "risky": k in RISKY} for k in phase1()]


# ---- discovery: each portal mines its own openings ---------------------------------------------------------------
def discover(key: str, roles_list: list[str] | None = None) -> dict:
    """Run ONE portal's own discovery so its queue fills independently of every other portal."""
    rs = roles_list or roles()
    if engine_of(key) == "jobspy":
        from .discovery import boards
        out = boards.run(keywords=rs, only_sites=[key])
        return {"portal": key, "engine": "jobspy", **out}
    from .discovery.search import role_search
    hosts = GOOGLE_HOSTS.get(key, [])
    tot = {"portal": key, "engine": "google", "new": 0, "results": 0}
    for role in rs:
        try:
            r = role_search(role, hosts=hosts, per_host=20)
            tot["new"] += r.get("new", 0)
            tot["results"] += r.get("results", 0)
        except Exception as e:
            print(f"  ! agent {key} '{role}': {str(e)[:100]}")
    return tot


def _last_discover() -> dict:
    return dict(db.get_settings().get("agent_last_discover") or {})


def due_order() -> list[str]:
    """Round-robin: the enabled portal that discovered longest ago goes next."""
    last = _last_discover()
    return sorted([k for k in phase1() if enabled(k)], key=lambda k: last.get(k, 0))


def discover_round(n: int = 1) -> dict:
    """Run the next n due portals (one portal per tick keeps Serper credits spread and portals gentle), then score."""
    out = {}
    last = _last_discover()
    order = due_order()[:max(1, n)]
    for key in order:
        out[key] = discover(key)
        last[key] = time.time()
    db.put_setting("agent_last_discover", last)
    if order:
        from . import scoring
        out["scoring"] = scoring.run()
    return out


# ---- status for Admin > Agents ----------------------------------------------------------------------------------
def _today() -> str:
    return now().date().isoformat()


def status(key: str) -> dict:
    """One portal agent's live scorecard: today's found / applied, what's waiting, cap use, health and learning."""
    day = _today()
    found = db.rows("SELECT COUNT(*) n FROM jobs WHERE source=? AND found_at LIKE ?", (key, f"{day}%"))[0]["n"]
    ready = db.rows("SELECT COUNT(*) n FROM applications WHERE channel=? AND status='approved'", (key,))[0]["n"]
    needs = db.rows("SELECT COUNT(*) n FROM applications WHERE channel=? AND status='needs_you'", (key,))[0]["n"]
    applied_today = db.attempts_today(key)
    applied_all = db.rows("SELECT COUNT(*) n FROM applications WHERE channel=? AND applied_at IS NOT NULL", (key,))[0]["n"]
    handed = db.rows("""SELECT COUNT(*) n FROM applications WHERE channel=? AND status='needs_you'
                        AND COALESCE(need,'')='handed_to_closer'""", (key,))[0]["n"]
    last = db.rows("""SELECT a.status, a.note, a.updated_at FROM applications a WHERE a.channel=?
                      ORDER BY a.updated_at DESC LIMIT 1""", (key,))
    c = cap(key)
    return {"key": key, "name": site_name(key), "engine": engine_of(key), "enabled": enabled(key), "risky": key in RISKY,
            "cap": c, "applied_today": applied_today, "cap_left": max(0, c - applied_today) if key in RISKY or key in (CONFIG.get("ramp", {}).get("channel_caps", {}) or {}) else None,
            "found_today": found, "ready": ready, "needs_you": needs, "handed_to_closer": handed,
            "applied_all": applied_all, "rules": _rules_count(key),
            "last": ({"status": last[0]["status"], "note": (last[0]["note"] or "")[:160], "when": last[0]["updated_at"]} if last else None),
            "last_discover": _last_discover().get(key)}


def _rules_count(key: str) -> int:
    """How much this portal agent has learned: click-path rules saved for it (one line per learned path)."""
    import json
    try:
        rules = json.loads(db.get_settings().get("admin_rules") or "{}")
        txt = rules.get(key, "") if isinstance(rules, dict) else ""
        return len([ln for ln in str(txt).splitlines() if ln.strip()])
    except Exception:
        return 0


def all_status() -> list[dict]:
    return [status(k) for k in phase1()]
