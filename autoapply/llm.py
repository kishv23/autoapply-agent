"""LLM wrapper: any OpenAI-compatible provider (Mistral, Gemini, Groq, OpenAI, OpenRouter, Ollama). Always returns JSON."""
import json
import re
import threading
import time
from collections import deque

from .settings import CONFIG, env

_clients, _calls, _lock = {}, {}, threading.Lock()     # _calls: per API key (each key has its own per-minute limit)


def _slot(smart: bool) -> dict:
    L = CONFIG["llm"]
    s = L.get("smart" if smart else "fast")
    if s:
        return s
    # old-style config (model_fast / model_smart on OpenAI)
    return {"base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY",
            "model": L["model_smart" if smart else "model_fast"]}


def client(slot: dict, key: str | None = None):
    from openai import OpenAI
    key = key or env(slot["key_env"]) or ("ollama" if "11434" in slot["base_url"] else None)
    if not key:
        raise RuntimeError(f"{slot['key_env']} missing in .env (needed by config.yaml -> llm)")
    k = (slot["base_url"], key)
    if k not in _clients:
        _clients[k] = OpenAI(api_key=key, base_url=slot["base_url"], max_retries=0)
    return _clients[k]


AGENT = {"active_until": 0.0}      # while an application is being filled, background work leaves room for it
RESERVE = 8                        # calls a minute per key kept free for the applying agent


def _throttle(key: str | None = None, slot: dict | None = None, background: bool = False):
    """Keep each API key under its free-tier limits (a second key = twice the speed). A model entry can set its own
    rpm (requests a minute) and min_gap (seconds between two requests: Mistral's free plan allows about 1 a second)."""
    slot = slot or {}
    limit = slot.get("rpm") or CONFIG["llm"].get("max_calls_per_minute", 0)
    if background and limit and time.time() < AGENT["active_until"]:
        limit = max(1, limit - RESERVE)          # job search / scoring wait; the form being filled never does
    gap = float(slot.get("min_gap") or 0)
    if not limit and not gap:
        return
    while True:
        with _lock:
            q = _calls.setdefault(key or "-", deque())
            now = time.time()
            while q and now - q[0] > 60:
                q.popleft()
            wait = 0.0
            if limit and len(q) >= limit:
                wait = 61 - (now - q[0])
            elif gap and q and now - q[-1] < gap:
                wait = gap - (now - q[-1])
            if wait <= 0:
                q.append(now); return
        time.sleep(min(wait, 5))


def _parse(text: str) -> dict:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)   # models without JSON mode sometimes wrap it in prose / ```json
        if m:
            return json.loads(m.group(0))
        raise


_exhausted = {}   # (base_url, model) -> date it ran out of quota


def _candidates(smart: bool) -> list[dict]:
    main = _slot(smart)
    today = time.strftime("%Y-%m-%d")
    cands = [main] + [dict(f) for f in main.get("fallbacks") or []]
    live = [c for c in cands if _exhausted.get((c["base_url"], c["model"])) != today]
    return live or cands[-1:]


def chat_json(system: str, user: str, smart: bool = False, retries: int = 4, image_b64: str | None = None,
              priority: bool | None = None) -> dict:
    """For each model (main, then fallbacks) tries every key you have for its service (API keys page), so a
    second account is used before a weaker model. Keys that run out are marked and you get an alert."""
    from . import keys
    errors = []
    background = not (smart if priority is None else priority)
    for slot in _candidates(smart):
        if "11434" in slot["base_url"]:
            pool = [(None, "ollama")]
        else:
            pool = keys.candidates(slot["key_env"], slot["model"])
            with _lock:                              # least-busy key first: 5 agents spread over all your keys
                pool = sorted(pool, key=lambda kv: len([t for t in _calls.get(kv[1], ()) if time.time() - t < 60]))
            if not pool:
                errors.append(f"{slot['model']}: no working {slot['key_env']}"); continue
        for kid, value in pool:
            try:
                out, tokens = _chat_one(slot, system, user, retries, image_b64, value, background)
                if isinstance(out, list):          # some models wrap the object in a list: callers always get a dict
                    out = out[0] if len(out) == 1 and isinstance(out[0], dict) else {"items": out}
                elif not isinstance(out, dict):
                    out = {"value": out}
                if kid:
                    keys.record(kid, tokens)
                return out
            except KeyInvalid as e:
                if kid:
                    keys.mark(kid, "invalid", str(e))
                errors.append(str(e))
            except RuntimeError as e:                # busy or broken for now: try the next key / model, never stop here
                errors.append(str(e)[:200]); print(f"  [llm] {slot['model']} failed ({str(e)[:80]}), trying the next key/model")
                continue
            except QuotaError as e:
                msg = str(e).lower()
                if "not found" in msg or "does not exist" in msg or "decommissioned" in msg or "404" in msg:
                    _exhausted[(slot["base_url"], slot["model"])] = time.strftime("%Y-%m-%d")   # model gone, not the key
                    errors.append(str(e)); print(f"  [llm] {slot['model']} unavailable ({str(e)[:80]}), trying next model")
                    break
                if kid:
                    keys.mark(kid, "quota", str(e), slot["model"])
                errors.append(str(e)); print(f"  [llm] {slot['model']} key ...{value[-4:]} at its limit, trying the next key/model")
    raise RuntimeError("all models failed: " + " | ".join(errors)[:600])


class KeyInvalid(Exception):
    pass


class QuotaError(Exception):
    pass


def _chat_one(slot: dict, system: str, user: str, retries: int, image_b64: str | None, key: str | None = None,
              background: bool = False):
    content = user if not image_b64 else [
        {"type": "text", "text": user},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
    ]
    msgs = [{"role": "system", "content": system + "\nReply with a single JSON object only."},
            {"role": "user", "content": content}]
    json_mode, last = True, None
    for attempt in range(retries):
        _throttle(key, slot, background)
        try:
            kw = {"response_format": {"type": "json_object"}} if json_mode else {}
            r = client(slot, key).chat.completions.create(model=slot["model"], messages=msgs, **kw)
            return _parse(r.choices[0].message.content), int(getattr(getattr(r, "usage", None), "total_tokens", 0) or 0)
        except Exception as e:
            last = e
            msg = str(e).lower()
            if "401" in msg or "invalid api key" in msg or "api key not valid" in msg or "invalid_api_key" in msg \
                    or "permission_denied" in msg:
                raise KeyInvalid(str(e)[:300])
            if re.search(r"\b402\b|need a subscription|payment required|no active (plan|subscription)|billing", msg):
                # this MODEL isn't included in the account's free usage (or the free monthly usage is used up):
                # rest just this model on this key and let the next model (e.g. Mistral Small, then Gemini) answer
                raise QuotaError("not included in your free plan (402): " + str(e)[:200])
            if re.search(r"\b(500|502|503|504)\b|overloaded|unavailable|internal error|timed? ?out", msg) and attempt >= 1:
                break                                # the service is having a moment: let the next model take this one
            if "failed to generate json" in msg or "json_validate_failed" in msg or "failed_generation" in msg:
                json_mode = False; continue          # the model's JSON came out malformed: not the key's fault, ask again
            if "response_format" in msg or "json_object" in msg or "json mode" in msg:
                json_mode = False; continue          # provider/model has no JSON mode: ask in the prompt only
            if "per day" in msg or "perday" in msg or "daily" in msg or "resource_exhausted" in msg \
                    or "not found" in msg or "404" in msg or "does not exist" in msg or "decommissioned" in msg:
                raise QuotaError(str(e)[:300])
            if re.search(r"\b429\b|rate.?limit|quota|too many requests", msg):
                m = re.search(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)s", msg)
                wait = (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else None
                if wait is not None and wait <= 20 and attempt < retries - 1:
                    time.sleep(wait + 1); continue   # per-minute limit: a few seconds and the same key works again
                if attempt >= 1 or (wait is not None and wait > 20):
                    raise QuotaError(str(e)[:300])
                time.sleep(30); continue
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"LLM call failed ({slot['model']} @ {slot['base_url']}): {last}")
