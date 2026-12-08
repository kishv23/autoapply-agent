"""Rebuilds data/profile.json from the resume PDF, so the bot fills forms with your latest facts."""
import json
import shutil

from .llm import chat_json
from .settings import CONFIG, DATA, ROOT

SYS = """Turn this resume into JSON with exactly these keys:
{"name","first_name","last_name","location","headline","education":{"degree","school","years","cgpa"},
 "total_internship_months","experience":[{"company","role","dates","highlights":[...]}],"skills":[...],
 "projects":[...],"achievements":[...],"seniority"}
Use only what the resume says. Keep numbers exactly as written. Empty string / [] when missing."""


def resume_text(path=None) -> str:
    from pypdf import PdfReader
    path = path or (ROOT / CONFIG["apply"]["resume_pdf"])
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)


def rebuild() -> dict:
    text = resume_text()
    if len(text.strip()) < 200:
        raise ValueError("couldn't read text from the resume PDF (is it a scanned image?)")
    new = chat_json(SYS, text[:20000], smart=True)
    p = DATA / "profile.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if p.exists():
        shutil.copy(p, DATA / "profile.previous.json")
    for keep in ("target_roles",):            # your choices, not resume facts
        if keep in old:
            new[keep] = old[keep]
    p.write_text(json.dumps(new, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"updated": True, "name": new.get("name"), "experience": len(new.get("experience") or [])}
