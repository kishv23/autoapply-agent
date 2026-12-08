"""Work out which ATS a job URL belongs to, and the company's board slug."""
import re

PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_app\?for=)?([A-Za-z0-9_-]+)")),
    ("greenhouse", re.compile(r"[?&]gh_jid=\d+")),   # company site embedding greenhouse
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_.-]+)")),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
    ("workable", re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]+)")),
    ("smartrecruiters", re.compile(r"jobs\.smartrecruiters\.com/([A-Za-z0-9_-]+)")),
    ("recruitee", re.compile(r"https?://([a-z0-9-]+)\.recruitee\.com")),
    ("workday", re.compile(r"\.myworkdayjobs\.com")),
    ("linkedin", re.compile(r"linkedin\.com/")),
    ("naukri", re.compile(r"naukri\.com/")),
    ("indeed", re.compile(r"indeed\.com/")),
    ("wellfound", re.compile(r"wellfound\.com/|angel\.co/")),
    ("internshala", re.compile(r"internshala\.com/")),
    ("unstop", re.compile(r"unstop\.com/")),
    ("cutshort", re.compile(r"cutshort\.io/")),
]

IGNORE_SLUGS = {"embed", "jobs", "job", "v1", "boards", "api"}


def detect(url: str) -> tuple[str, str | None]:
    """Returns (ats, slug). ats='other' when unknown."""
    url = url or ""
    for ats, pat in PATTERNS:
        m = pat.search(url)
        if m:
            slug = m.group(1) if m.groups() else None
            if slug and slug.lower() in IGNORE_SLUGS:
                slug = None
            return ats, slug
    from .sources import site_of
    return site_of(url) or "other", None


def channel_for(ats: str) -> str:
    """Daily caps are kept per site (sources.py); unknown employer sites share 'other'."""
    from .sources import SOURCES
    return ats if ats in SOURCES and SOURCES[ats]["kind"] != "feed" else "other"
