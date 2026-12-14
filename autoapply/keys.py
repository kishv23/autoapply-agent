"""API keys: several keys per service (e.g. one per account), automatic switching when one runs out, usage
("life") per key, and alerts when a key is used up so you can add a new one from the dashboard (API keys page).

Keys live in .env as GEMINI_API_KEY, GEMINI_API_KEY_2, GEMINI_API_KEY_3 ... (same for GROQ_, SERPER_, FIRECRAWL_, OPENAI_).
Adding a key from the dashboard APPENDS one line to .env; existing lines are never rewritten.
"""
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timedelta

from . import db
from .settings import ROOT, TZ, now

PROVIDERS = {
    "MISTRAL_API_KEY": {"name": "Mistral (main AI, free)", "get": "https://console.mistral.ai/api-keys", "unit": "requests",
                        "reset": "monthly: about 1 billion free tokens per month on the free Experiment plan",
                        "tip": "Free Experiment plan (no card). About 1 request a second and very high tokens a minute, so the "
                               "agents rarely wait. Note: on the free plan Mistral may use your requests to train its models."},
    "GEMINI_API_KEY": {"name": "Google Gemini", "get": "https://aistudio.google.com/apikey", "unit": "requests",
                       "per_day": 500, "reset": "daily (about 13:30 IST)",
                       "tip": "Free limits are per Google Cloud PROJECT and per model, not per key: keys from the same "
                              "project share one allowance. AutoApply moves to the next Gemini model when one model's "
                              "daily quota is used (gemma-4-31b-it allows 14,400 a day)."},
    "GROQ_API_KEY": {"name": "Groq", "get": "https://console.groq.com/keys", "unit": "tokens", "per_day": 200000,
                     "reset": "rolling 24 hours", "tip": "Free per Groq account. Each account gets its own daily tokens."},
    "SERPER_API_KEY": {"name": "Serper (Google search)", "get": "https://serper.dev/api-key", "unit": "searches",
                       "lifetime": 2500, "reset": "never: 2,500 free searches per account",
                       "tip": "When one account's free searches are used up, sign up with another email for a new key."},
    "FIRECRAWL_API_KEY": {"name": "Firecrawl (reads hard careers pages)", "get": "https://www.firecrawl.dev/app/api-keys",
                          "unit": "credits", "reset": "monthly: 1,000 free credits per account",
                          "tip": "Optional. Reads careers pages the agent's own browser can't, and searches when Serper runs out."},
    "OPENAI_API_KEY": {"name": "OpenAI (paid, optional)", "get": "https://platform.openai.com/api-keys", "unit": "requests",
                       "reset": "paid usage", "tip": "Only needed if you switch a slot to OpenAI in config.yaml."},
}
ENV_FILE = ROOT / ".env"
_lock = threading.Lock()
KEY_OK = re.compile(r"^[A-Za-z0-9_\-.]{16,200}$")


def _kid(value: str) -> str:
    return hashlib.sha1(value.encode()).hexdigest()[:10]


def _init():
    with db.conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS api_keys (kid TEXT PRIMARY KEY, env TEXT, slot TEXT, last4 TEXT,
                     status TEXT DEFAULT 'ok', disabled INTEGER DEFAULT 0, models_out TEXT DEFAULT '{}',
                     used_day TEXT, used_today INTEGER DEFAULT 0, tokens_today INTEGER DEFAULT 0, total_uses INTEGER DEFAULT 0,
                     balance INTEGER, last_used TEXT, last_error TEXT, added_at TEXT)""")
        c.execute("""UPDATE api_keys SET status='ok' WHERE env='MISTRAL_API_KEY' AND status='invalid'
                     AND (last_error LIKE '%no active plan%' OR last_error LIKE '%402%')""")   # a 402 is per model, not the key
        cols = [r[1] for r in c.execute("PRAGMA table_info(api_keys)")]
        if "org" not in cols:                      # which account a key belongs to (keys of one account share its limits)
            c.execute("ALTER TABLE api_keys ADD COLUMN org TEXT")
        for kid, err in c.execute("SELECT kid, last_error FROM api_keys WHERE org IS NULL AND last_error IS NOT NULL").fetchall():
            m = re.search(r"organi[sz]ation\s*`?([A-Za-z0-9_\-]{6,})`?", err or "", re.I)
            if m:
                c.execute("UPDATE api_keys SET org=? WHERE kid=?", (m.group(1), kid))


def _slots(env_name: str) -> list[tuple[str, str]]:
    """[(env var, key)] in order: GEMINI_API_KEY, GEMINI_API_KEY_2, ..."""
    out = []
    names = [env_name] + [f"{env_name}_{i}" for i in range(2, 21)]
    for n in names:
        v = (os.getenv(n) or "").strip()
        if v and not v.endswith("...") and "your" not in v.lower():
            out.append((n, v))
    return out


def _row(kid):
    _init()
    r = db.rows("SELECT * FROM api_keys WHERE kid=?", (kid,))
    return r[0] if r else None


def _ensure(env_name, slot, value):
    kid = _kid(value)
    if not _row(kid):
        with db.conn() as c:
            c.execute("INSERT OR IGNORE INTO api_keys (kid, env, slot, last4, added_at) VALUES (?,?,?,?,?)",
                      (kid, env_name, slot, value[-4:], db.ts()))
    return kid


def candidates(env_name: str, model: str | None = None) -> list[tuple[str, str]]:
    """Working keys for this service (and model), best first: [(kid, key)]."""
    _init()
    out, t = [], now().isoformat()
    for slot, value in _slots(env_name):
        kid = _ensure(env_name, slot, value)
        r = _row(kid)
        if r["disabled"] or r["status"] in ("invalid", "used_up"):
            continue
        out_m = json.loads(r["models_out"] or "{}")
        if out_m and "failed to generate json" in (r["last_error"] or "").lower():
            with db.conn() as c:                     # an old mistake: a model's bad JSON rested the key; undo it
                c.execute("UPDATE api_keys SET models_out='{}', last_error=NULL WHERE kid=?", (kid,))
            out_m = {}
        if model and out_m.get(model, "") > t:
            continue
        if not model and out_m.get("*", "") > t:
            continue
        out.append((kid, value))
    return out


def has_any(env_name: str) -> bool:
    return bool(_slots(env_name))


def record(kid: str, tokens: int = 0):
    today = now().strftime("%Y-%m-%d")
    with db.conn() as c:
        c.execute("""UPDATE api_keys SET used_today = CASE WHEN used_day=? THEN used_today+1 ELSE 1 END,
                     tokens_today = CASE WHEN used_day=? THEN tokens_today+? ELSE ? END, used_day=?,
                     total_uses=total_uses+1, last_used=?, status=CASE WHEN status='used_up' THEN status ELSE 'ok' END
                     WHERE kid=?""", (today, today, tokens, tokens, today, db.ts(), kid))


def _until(env_name: str, error: str) -> str:
    m = re.search(r"try again in\s+(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:([\d.]+)s)?", error or "", re.I)
    if m and any(m.groups()):
        h, mi, s = (float(x) if x else 0 for x in m.groups())
        return (now() + timedelta(hours=h, minutes=mi, seconds=s + 30)).isoformat()
    if env_name == "GEMINI_API_KEY":                  # Google resets free quotas at midnight Pacific = ~13:30 IST
        t = now().replace(hour=13, minute=35, second=0, microsecond=0)
        return (t if t > now() else t + timedelta(days=1)).isoformat()
    return (now() + timedelta(hours=1)).isoformat()


def mark(kid: str, kind: str, error: str = "", model: str | None = None):
    """kind: 'quota' (this model's limit on this key, comes back later) | 'used_up' (no credits left, ever) |
    'invalid' (wrong / deleted key)."""
    from . import notify, tasks
    r = _row(kid)
    if not r:
        return
    info = PROVIDERS.get(r["env"], {"name": r["env"]})
    label = f"{info['name']} key {_index(r)} (…{r['last4']})"
    with _lock, db.conn() as c:
        if kind == "quota":
            out_m = json.loads(r["models_out"] or "{}")
            until = _until(r["env"], error)
            out_m[model or "*"] = until
            c.execute("UPDATE api_keys SET models_out=?, last_error=? WHERE kid=?", (json.dumps(out_m), error[:300], kid))
            org = ORG.search(error or "")
            if org:                                   # keys from the same account share its limit: rest them together
                c.execute("UPDATE api_keys SET org=? WHERE kid=?", (org.group(1), kid))
                for o in c.execute("SELECT kid, models_out, last_error, org FROM api_keys WHERE env=? AND kid!=?", (r["env"], kid)).fetchall():
                    if o[3] == org.group(1) or org.group(1) in (o[2] or ""):
                        om = json.loads(o[1] or "{}"); om[model or "*"] = max(om.get(model or "*", ""), until)
                        c.execute("UPDATE api_keys SET models_out=? WHERE kid=?", (json.dumps(om), o[0]))
            msg = (f"{label} reached its free limit for {model or 'today'}; back at "
                   f"{datetime.fromisoformat(until).astimezone(TZ).strftime('%d %b %H:%M')}.")
        else:
            c.execute("UPDATE api_keys SET status=?, last_error=? WHERE kid=?", (kind, error[:300], kid))
            msg = f"{label} {'has no free credits left' if kind == 'used_up' else 'was rejected (wrong or deleted key)'}."
    left = len(candidates(r["env"], model))
    msg += f" Switched to the next {info['name']} key." if left else f" NO working {info['name']} key left: add a new one in API keys."
    alert(r["env"], msg, severe=not left)
    tasks.log(f"[keys] {msg}")
    last = (db.get_settings().get("key_notified") or {})
    if not left and now().timestamp() - last.get(r["env"], 0) > 1800:     # a pop-up only when a service has NO key left,
        notify.send(f"AutoApply: {msg}")                                   # and at most once every 30 minutes
        db.put_setting("key_notified", {**last, r["env"]: now().timestamp()})


def alert(env_name, msg, severe=False):
    al = db.get_settings().get("key_alerts") or []
    al = [a for a in al if a["msg"] != msg][-19:] + [{"env": env_name, "msg": msg, "severe": severe, "at": db.ts(), "seen": False}]
    db.put_setting("key_alerts", al)


ORG = re.compile(r"organi[sz]ation\s*`?([A-Za-z0-9_\-]{6,})`?", re.I)


def org_of(r) -> str | None:
    """The account a key belongs to, as the service named it in an error (Groq: 'organization `org_...`')."""
    if r and r.get("org"):
        return r["org"]
    m = ORG.search((r["last_error"] or "") if r else "")
    return m.group(1) if m else None


def _index(r) -> int:
    return [s for s, _ in _slots(r["env"])].index(r["slot"]) + 1 if r["slot"] in [s for s, _ in _slots(r["env"])] else 0


def view() -> dict:
    _init()
    out, t = [], now().isoformat()
    from .settings import CONFIG
    used_by = {}
    for slot_name in ("fast", "smart"):
        s = CONFIG["llm"].get(slot_name) or {}
        for c in [s] + list(s.get("fallbacks") or []):
            used_by.setdefault(c.get("key_env"), set()).add(c.get("model"))
    used_by.setdefault("SERPER_API_KEY", set()).add("search")
    for env_name, info in PROVIDERS.items():
        rows = []
        for i, (slot, value) in enumerate(_slots(env_name), 1):
            kid = _ensure(env_name, slot, value)
            r = _row(kid)
            out_m = {m: u for m, u in json.loads(r["models_out"] or "{}").items() if u > t}
            today = r["used_day"] == now().strftime("%Y-%m-%d")
            used = (r["tokens_today"] if info["unit"] == "tokens" else r["used_today"]) if today else 0
            cap = info.get("per_day")
            if info.get("lifetime"):
                used, cap = (info["lifetime"] - r["balance"]) if r["balance"] is not None else r["total_uses"], info["lifetime"]
            status = ("disabled" if r["disabled"] else r["status"] if r["status"] != "ok" else
                      "resting" if out_m and len(out_m) >= len(used_by.get(env_name, {1})) else "partly" if out_m else "ok")
            rows.append({"kid": kid, "n": i, "slot": slot, "last4": r["last4"], "status": status, "out": out_m,
                         "used": used, "cap": cap, "last_used": r["last_used"], "last_error": r["last_error"],
                         "balance": r["balance"], "total": r["total_uses"], "org": r["org"] if "org" in r.keys() else None})
        working = sum(1 for x in rows if x["status"] in ("ok", "partly"))
        orgs = {}
        for x in rows:
            o = org_of(x)
            if o:
                orgs.setdefault(o, []).append(x["n"])
        shared = [v for v in orgs.values() if len(v) > 1]
        warn = (f"Keys {', '.join(map(str, shared[0]))} all belong to ONE {info['name'].split(' (')[0]} account, so they share one "
                f"limit: more keys from the same account add nothing. For more capacity, create a key from a different "
                f"account (another email).") if shared else ""
        out.append({"env": env_name, **info, "keys": rows, "working": working, "in_use": env_name in used_by, "shared_warning": warn,
                    "accounts": len(orgs) + sum(1 for x in rows if not org_of(x)) if orgs else None,
                    "models": sorted(m for m in used_by.get(env_name, set()) if m)})
    al = db.get_settings().get("key_alerts") or []
    return {"providers": out, "alerts": al[::-1][:10], "unseen": sum(1 for a in al if not a.get("seen"))}


def add(env_name: str, value: str) -> dict:
    """Append a new key to .env (never rewrites existing lines) and start using it."""
    value = (value or "").strip()
    if env_name not in PROVIDERS:
        raise ValueError("unknown service")
    if not KEY_OK.match(value):
        raise ValueError("that doesn't look like an API key (letters, digits, - _ . only, 16+ characters)")
    if any(v == value for _, v in _slots(env_name)):
        raise ValueError("this key is already added")
    taken = {s for s, _ in _slots(env_name)}
    slot = env_name if env_name not in taken and not os.getenv(env_name) else \
        next(f"{env_name}_{i}" for i in range(2, 21) if f"{env_name}_{i}" not in taken and not os.getenv(f"{env_name}_{i}"))
    with _lock:
        text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
        with open(ENV_FILE, "a", encoding="utf-8") as f:
            f.write(("" if text.endswith("\n") or not text else "\n") + f"{slot}={value}\n")
    os.environ[slot] = value
    kid = _ensure(env_name, slot, value)
    res = test(kid)
    return {"ok": True, "slot": slot, "test": res}


def set_disabled(kid: str, disabled: bool):
    with db.conn() as c:
        c.execute("UPDATE api_keys SET disabled=? WHERE kid=?", (int(disabled), kid))
    return {"ok": True}


def _value(kid):
    r = _row(kid)
    return next((v for s, v in _slots(r["env"]) if _kid(v) == kid), None) if r else None


def test(kid: str) -> dict:
    """Cheap live check (no quota used for AI keys: it only lists models)."""
    import requests
    r, value = _row(kid), _value(kid)
    if not value:
        return {"ok": False, "msg": "key not found in .env"}
    try:
        if r["env"] == "SERPER_API_KEY":
            a = requests.get("https://google.serper.dev/account", headers={"X-API-KEY": value}, timeout=20)
            if a.status_code in (401, 403):
                mark(kid, "invalid", a.text[:200]); return {"ok": False, "msg": "Serper rejected this key"}
            if a.ok and isinstance(a.json(), dict) and "balance" in a.json():
                bal = int(a.json()["balance"])
                with db.conn() as c:
                    c.execute("UPDATE api_keys SET balance=?, status=? WHERE kid=?", (bal, "ok" if bal > 0 else "used_up", kid))
                return {"ok": bal > 0, "msg": f"{bal} searches left"}
            return {"ok": True, "msg": "saved (Serper didn't report the balance; it's checked on the next search)"}
        if r["env"] == "FIRECRAWL_API_KEY":
            a = requests.get("https://api.firecrawl.dev/v2/team/credit-usage", headers={"Authorization": f"Bearer {value}"},
                             timeout=20)
            if a.status_code == 401:
                mark(kid, "invalid", a.text[:200]); return {"ok": False, "msg": "Firecrawl rejected this key"}
            data = (a.json() or {}).get("data") or {} if a.ok else {}
            bal = data.get("remainingCredits", data.get("remaining_credits"))
            if bal is not None:
                with db.conn() as c:
                    c.execute("UPDATE api_keys SET balance=?, status=? WHERE kid=?", (int(bal), "ok" if bal > 0 else "used_up", kid))
                return {"ok": bal > 0, "msg": f"{int(bal)} credits left this month"}
            return {"ok": a.ok, "msg": "works" if a.ok else f"HTTP {a.status_code}"}
        if r["env"] == "MISTRAL_API_KEY":           # listing models works even with no plan: send one tiny request
            t = requests.post("https://api.mistral.ai/v1/chat/completions", timeout=30,
                              headers={"Authorization": f"Bearer {value}"},
                              json={"model": "mistral-small-latest", "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]})
            if t.status_code == 401:
                mark(kid, "invalid", t.text[:200]); return {"ok": False, "msg": "Mistral rejected this key"}
            if t.status_code == 402:
                return {"ok": False, "msg": "Mistral says 402: your free usage doesn't cover Mistral Small right now. See "
                                            "admin.mistral.ai > Limits for what your free plan includes. AutoApply uses Gemini meanwhile."}
            if t.ok:
                with db.conn() as c:
                    c.execute("UPDATE api_keys SET status='ok', last_error=NULL WHERE kid=?", (kid,))
            return {"ok": t.ok or t.status_code == 429, "msg": "works" if t.ok else f"HTTP {t.status_code}: {t.text[:80]}"}
        base = {"GEMINI_API_KEY": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "GROQ_API_KEY": "https://api.groq.com/openai/v1", "OPENAI_API_KEY": "https://api.openai.com/v1",
                "MISTRAL_API_KEY": "https://api.mistral.ai/v1"}[r["env"]]
        m = requests.get(base.rstrip("/") + "/models", headers={"Authorization": f"Bearer {value}"}, timeout=20)
        if m.status_code in (400, 401, 403):
            mark(kid, "invalid", m.text[:200]); return {"ok": False, "msg": f"rejected ({m.status_code})"}
        if m.ok:
            with db.conn() as c:
                c.execute("UPDATE api_keys SET status='ok', last_error=NULL WHERE kid=? AND status='invalid'", (kid,))
        return {"ok": m.ok, "msg": "works" if m.ok else f"HTTP {m.status_code}"}
    except Exception as e:
        return {"ok": False, "msg": f"couldn't reach the service: {str(e)[:120]}"}


def seen_alerts():
    al = db.get_settings().get("key_alerts") or []
    for a in al:
        a["seen"] = True
    db.put_setting("key_alerts", al)
    return {"ok": True}
