"""Loads config.yaml, .env, profile and answer bank."""
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SCREENSHOTS = DATA / "screenshots"
load_dotenv(ROOT / ".env")


def _yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


CONFIG = _yaml(ROOT / "config.yaml")
TZ = ZoneInfo(CONFIG.get("timezone", "Asia/Kolkata"))


def _merge_sources():
    """Every job site in sources.py gets an Accounts entry, a daily cap and auto-apply, unless config.yaml says otherwise."""
    from .sources import SOURCES, caps, connections
    base, over = connections(), CONFIG.get("connections") or {}
    CONFIG["connections"] = {k: {**base.get(k, {}), **over.get(k, {})} for k in {**base, **over}}
    CONFIG["ramp"]["channel_caps"] = {**caps(), **(CONFIG["ramp"].get("channel_caps") or {})}
    a = CONFIG["apply"]
    if a.get("auto_sites") in ("all", None):
        manual = set(a.get("manual_sites") or [])
        a["auto_sites"] = [k for k in SOURCES if k not in manual] + ["other"]     # feeds: listing -> employer's form


_merge_sources()


def env(key, default=None):
    return os.getenv(key, default)


def now():
    return datetime.now(TZ)


def load_profile() -> dict:
    """Your resume, read into data/profile.json on first run. A fresh install has none yet: empty until it's read."""
    p = DATA / "profile.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def load_answers() -> dict:
    """Your answer bank. A fresh install starts from data/answers.example.yaml (every value TODO)."""
    p = DATA / "answers.yaml"
    if not p.exists():
        ex = DATA / "answers.example.yaml"
        if not ex.exists():
            return {}
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ex.read_text(encoding="utf-8"), encoding="utf-8")
    return _yaml(p) or {}


def load_companies() -> dict:
    p = DATA / "companies.yaml"
    d = _yaml(p) if p.exists() else {}
    for k in ("greenhouse", "lever", "ashby"):
        d[k] = sorted(set(d.get(k) or []))
    return d


def save_companies(d: dict):
    p = DATA / "companies.yaml"
    header = "# Company job boards polled directly. Auto-updated; you can edit by hand.\n"
    p.write_text(header + yaml.safe_dump({k: sorted(set(v)) for k, v in d.items()}, sort_keys=True), encoding="utf-8")


def todo_answers() -> list[str]:
    """Keys in answers.yaml still marked TODO."""
    return [k for k, v in load_answers().items() if isinstance(v, str) and v.strip().upper().startswith("TODO")]
