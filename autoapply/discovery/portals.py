"""Internshala, Wellfound, Unstop, Cutshort: search pages read in the logged-in bot browser.

No API tricks: it opens the same search page you would, at a human pace, collects job links, lets the LLM read
the cards (title / company / location), then opens each new job once to save its description for scoring.
"""
import random
import re
import time

from .. import db
from ..filters import title_ok
from ..llm import chat_json
from ..settings import CONFIG

CARDS_JS = r"""
(pattern) => {
  const re = new RegExp(pattern, 'i'); const seen = new Set(); const out = [];
  document.querySelectorAll('a[href]').forEach(a => {
    const href = a.href.split('?')[0];
    if (!re.test(href) || seen.has(href)) return;
    seen.add(href);
    let card = a; for (let i = 0; i < 5 && card.parentElement; i++) {
      card = card.parentElement; if ((card.innerText || '').length > 120) break; }
    out.push({url: href, text: (card.innerText || a.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 500)});
  });
  return out.slice(0, 80);
}
"""

PARSE_SYS = """Each item is a job/internship card scraped from a job portal. Extract fields from the card text only.
Return {"jobs":[{"i":<index>,"title":"","company":"","location":"","is_remote":true|false}]}. Empty string if unknown."""


def _urls(tpl: str, kw: str) -> str:
    return tpl.format(kw=kw, kw_dash=re.sub(r"[^a-z0-9]+", "-", kw.lower()).strip("-"),
                      kw_plus=re.sub(r"\s+", "+", kw.strip()))


def run(sites: list[str] | None = None) -> dict:
    from ..apply.browser import Browser

    P = CONFIG["portals"]
    stats = {}
    with Browser() as b:
        page = b.page
        for site, cfg in P["sites"].items():
            if sites and site not in sites:
                continue
            st = stats[site] = {"cards": 0, "new": 0, "errors": 0}
            new_jobs = []
            for kw in P["keywords"]:
                for tpl in cfg["search_urls"]:
                    try:
                        page.goto(_urls(tpl, kw), wait_until="domcontentloaded")
                        page.wait_for_timeout(random.randint(2500, 4000))
                        page.mouse.wheel(0, 2500); page.wait_for_timeout(1500)
                        cards = page.evaluate(CARDS_JS, cfg["detail_pattern"])
                    except Exception as e:
                        print(f"  ! {site} {kw}: {str(e)[:120]}"); st["errors"] += 1; continue
                    cards = [c for c in cards if not db.rows("SELECT 1 FROM jobs WHERE url=?", (c["url"],))]
                    st["cards"] += len(cards)
                    if not cards:
                        continue
                    try:
                        parsed = chat_json(PARSE_SYS, "\n".join(f"[{i}] {c['text']}" for i, c in enumerate(cards)))
                    except Exception as e:
                        print(f"  ! parse {site}: {e}"); continue
                    for pj in parsed.get("jobs", []):
                        i = pj.get("i")
                        if not isinstance(i, int) or i >= len(cards) or not pj.get("title") or not pj.get("company"):
                            continue
                        if title_ok(pj["title"]):
                            new_jobs.append({**pj, "url": cards[i]["url"], "card": cards[i]["text"]})
                    time.sleep(random.uniform(4, 9))
            # open each new job once for its description (capped)
            for j in new_jobs[: P.get("max_new_per_site", 30)]:
                desc = j["card"]
                try:
                    page.goto(j["url"], wait_until="domcontentloaded"); page.wait_for_timeout(random.randint(2000, 3500))
                    desc = page.inner_text("main") if page.locator("main").count() else page.inner_text("body")
                except Exception:
                    pass
                if db.add_job({"source": site, "ats": site, "company": j["company"], "title": j["title"],
                               "location": j.get("location") or "", "is_remote": j.get("is_remote"),
                               "url": j["url"], "apply_url": j["url"], "description": desc[:15000]}):
                    st["new"] += 1
                time.sleep(random.uniform(3, 7))
    return stats
