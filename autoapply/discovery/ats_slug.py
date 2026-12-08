"""Company name from a career-platform URL (e.g. jobs.lever.co/acme -> Acme, acme.recruitee.com -> Acme)."""
import re
from urllib.parse import urlparse

PATH_SLUG = re.compile(r"(boards|job-boards)\.greenhouse\.io/([^/?#]+)|jobs\.lever\.co/([^/?#]+)|jobs\.ashbyhq\.com/([^/?#]+)|"
                       r"apply\.workable\.com/([^/?#]+)|jobs\.smartrecruiters\.com/([^/?#]+)|jobs\.jobvite\.com/([^/?#]+)")
SUB_SLUG = re.compile(r"^([a-z0-9-]+)\.(recruitee\.com|teamtailor\.com|bamboohr\.com|breezy\.hr|applytojob\.com|keka\.com|"
                      r"zohorecruit\.com|darwinbox\.in|freshteam\.com|myworkdayjobs\.com|wd\d+\.myworkdayjobs\.com|pinpointhq\.com)$")


def slug_company(url: str) -> str | None:
    m = PATH_SLUG.search(url or "")
    if m:
        slug = next(g for g in m.groups()[1:] if g) if m.group(1) is None else m.group(2)
        slug = slug or next((g for g in m.groups() if g and "." not in g), None)
    else:
        host = urlparse(url or "").netloc.lower()
        host = re.sub(r"^(www|careers|jobs)\.", "", host)
        m2 = SUB_SLUG.match(host) or SUB_SLUG.match(host.split(".", 1)[-1] if host.count(".") > 2 else host)
        slug = m2.group(1) if m2 else None
    if not slug or slug in ("embed", "jobs", "careers", "wd1", "wd3", "wd5"):
        return None
    return re.sub(r"[-_]+", " ", slug).strip().title()
