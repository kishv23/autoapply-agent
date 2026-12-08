"""Cheap rule-based filters that run before any LLM call (saves money)."""
import re

from .settings import CONFIG

S = CONFIG["search"]
INDIA_WORDS = ("india", "bengaluru", "bangalore", "pune", "mumbai", "delhi", "gurgaon", "gurugram", "noida",
               "hyderabad", "chennai", "kolkata", "ahmedabad", "jaipur", "kochi", "indore", "chandigarh")
REMOTE_WORDS = ("remote", "anywhere", "work from home", "wfh", "distributed")
EXP_RE = re.compile(r"(\d+)\s*\+?\s*(?:-|to)?\s*\d*\s*\+?\s*years?", re.I)


STOP = {"and", "the", "for", "of", "a", "an", "to", "in", "with"}
ALIASES = {"gtm": ["gtm", "go-to-market", "go to market"], "engineer": ["engineer", "engineering"],
           "intern": ["intern", "internship", "trainee"], "ai": ["ai", "artificial intelligence", "llm", "genai"],
           "founder's": ["founder", "founders", "founder's"], "office": ["office"], "product": ["product"],
           "manager": ["manager", "management"], "apm": ["apm", "associate product manager"],
           "revops": ["revops", "rev ops", "revenue operations", "sales operations", "sales ops", "gtm operations"],
           "growth": ["growth"]}


def role_words(role: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", role.lower()) if w not in STOP]


def _positions(t: str, word: str) -> list[int]:
    toks = re.findall(r"[a-z0-9']+", t)
    alts = ALIASES.get(word, [word])
    def same(tok, w):                            # "product" is not "production"; plurals / possessives are fine
        return re.fullmatch(re.escape(w) + r"(?:s|'s|s')?", tok) is not None
    return [i for i, tok in enumerate(toks) if any(same(tok, a.split()[0]) and (len(a.split()) == 1 or
            " ".join(toks[i:i + len(a.split())]).startswith(a)) for a in alts)]


def matches_role(title: str, role: str) -> bool:
    """All the role's words, in order and close together: 'GTM Engineer - BARS' is a GTM engineer;
    'Software Engineer - AEM Fullstack (GTM)' is not. 'Product Manager Intern' still counts as a product intern."""
    t = (title or "").lower()
    words = role_words(role)
    if not all(any(re.search(rf"(?<![a-z]){re.escape(a)}(?:s|'s|s')?(?![a-z])", t) for a in ALIASES.get(w, [w])) for w in words):
        return False
    pos = [_positions(t, w) for w in words]
    def chain(i, after, gap):
        if i == len(words):
            return True
        return any(p > after and (after < 0 or p - after <= gap) and chain(i + 1, p, gap) for p in pos[i])
    if chain(0, -1, 3):
        return True
    if len(words) == 2:                          # "Intern - Product Management": reversed, but right next to each other
        return any(0 < a - b <= 2 for a in pos[0] for b in pos[1])
    return False


# Above your level unless it's clearly an entry role (intern / associate / trainee / junior / graduate / APM)
SENIOR_TITLE = re.compile(r"\b(manager|lead|head|architect|principal|director|specialist|consultant|officer|vp|chief|"
                          r"expert|strategist)\b", re.I)
ENTRY_TITLE = re.compile(r"\b(intern|internship|trainee|apprentice|junior|jr\.?|graduate|fresher|freshers|entry|apm|"
                         r"associate product manager|assistant|campus|new grad|0-1|0-2)\b", re.I)


def level_ok(title: str) -> bool:
    return not SENIOR_TITLE.search(title or "") or bool(ENTRY_TITLE.search(title or ""))


def title_ok(title: str) -> bool:
    t = f" {(title or '').lower()} "
    if any(x.lower() in t for x in S["title_exclude_any"]):
        return False
    if not level_ok(title):
        return False
    roles = S.get("roles") or CONFIG.get("role_search", {}).get("default_roles")   # your roles decide (Jobs > roles bar)
    if roles:
        return any(matches_role(title, r) for r in roles)
    return any(x.lower() in t for x in S["title_must_include_any"])


def is_india(location: str) -> bool:
    l = (location or "").lower()
    return any(w in l for w in INDIA_WORDS)


def is_remote(location: str, flag=None, description: str = "") -> bool:
    if flag:
        return True
    l = (location or "").lower()
    return any(w in l for w in REMOTE_WORDS)


OTHER_COUNTRY = re.compile(r"\b(united states|usa|u\.s\.|us only|canada|united kingdom|uk|england|germany|france|spain|"
                           r"netherlands|brazil|mexico|argentina|colombia|australia|new zealand|philippines|singapore|"
                           r"japan|poland|portugal|ireland|south africa|nigeria|kenya|europe|eu|latam|emea|americas|serbia|"
                           r"austria|switzerland|italy|sweden|norway|denmark|finland|belgium|czech|hungary|romania|greece|"
                           r"turkey|israel|uae|united arab emirates|saudi|qatar|egypt|china|hong kong|taiwan|korea|"
                           r"vietnam|thailand|malaysia|indonesia|pakistan|bangladesh|sri lanka|nepal|chile|peru|"
                           r"bavaria|california|texas|ontario|ny|wa|ca)\b", re.I)
FOREIGN_IN_TITLE = re.compile(r"\b(belgrade|berlin|munich|hamburg|frankfurt|london|manchester|paris|amsterdam|dublin|warsaw|"
                              r"krakow|prague|vienna|zurich|madrid|barcelona|lisbon|milan|stockholm|copenhagen|seoul|tokyo|"
                              r"singapore|dubai|abu dhabi|riyadh|new york|nyc|san francisco|sf bay|seattle|austin|boston|"
                              r"chicago|los angeles|toronto|vancouver|sydney|melbourne|tel aviv|"
                              r"all genders|m/f/d|f/m/d|m/w/d|w/m/d|m/f/x)\b", re.I)
OPEN_ANYWHERE = re.compile(r"\b(anywhere|worldwide|world ?wide|global|any location|international)\b", re.I)


def location_ok(location: str, remote_flag=None) -> bool:
    """India: anything. Outside India: remote only, and only if the remote job is open to someone in India
    ('Remote, United States' usually means you must live in the US). Unknown location: allowed."""
    if not (location or "").strip():
        return True
    if is_india(location):
        return True
    # a named place without the word "remote" is on-site there, whatever a search site's "remote" flag says
    if not is_remote(location):
        return False
    return bool(OPEN_ANYWHERE.search(location)) or not OTHER_COUNTRY.search(location)


MIN_YEARS = [re.compile(p, re.I) for p in (
    r"(?:minimum|min\.?|at least|atleast)\s*(?:of\s*)?(\d+)\s*\+?\s*(?:years|yrs)",
    r"(\d+)\s*\+\s*(?:years|yrs)",
    r"(\d+)\s*(?:-|–|to)\s*\d+\s*(?:years|yrs)",
    r"(\d+)\s*(?:years|yrs)\.?\s*(?:of\s*)?(?:relevant\s*|professional\s*|work\s*|industry\s*|hands-on\s*)?(?:experience|exp)",
    r"(\d+)-to-\d+-years",                      # naukri addresses: ...-1-to-5-years-...
)]


def min_years(text: str) -> int | None:
    """The fewest years of experience the job asks for, or None if it doesn't say."""
    found = []
    for rx in MIN_YEARS:
        for m in rx.finditer(text or ""):
            try:
                y = int(m.group(1))
                if y < 30:
                    found.append(y)
            except ValueError:
                pass
    return min(found) if found else None


def title_place_ok(title: str, remote_flag=None) -> bool:
    """A foreign city / EU-only marker in the title ('... - Belgrade', '(all genders)') means on-site there, unless remote."""
    t = title or ""
    return not FOREIGN_IN_TITLE.search(t) or is_remote(t) or is_india(t)


def experience_ok(description: str, url: str = "") -> bool:
    """Reject if the job needs more years than you have (max_years_experience, 1): '2+ years', '3-5 years',
    'minimum 4 years', naukri '...-2-to-5-years'. '0-2 years' / '1-3 years' are fine."""
    y = min_years(f"{description or ''} {url or ''}")
    return y is None or y <= S.get("max_years_experience", 1)


def prefilter(job: dict) -> tuple[bool, str]:
    if not title_ok(job.get("title")):
        return False, "title not a target role"
    if not location_ok(job.get("location"), job.get("is_remote")) or not title_place_ok(job.get("title"), job.get("is_remote")):
        return False, "outside India: on-site, or remote only for people living in that country"
    if not experience_ok(job.get("description"), job.get("url") or ""):
        return False, "asks for too many years of experience"
    return True, ""
