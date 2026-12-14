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


# Your role FAMILIES (9 Dec): every common way each is written. A title matches a family by these words alone; the level
# check above keeps it to intern / fresher / entry roles.
FAMILIES = {
    "AI engineering": r"\b(ai|a\.i\.|ml|machine learning|deep learning|gen ?ai|generative ai|llm|nlp|computer vision|"
                      r"artificial intelligence|data scien\w*|mlops|prompt engineer\w*|ai/ml|agentic)\b",
    "GTM": r"\b(gtm|go[- ]to[- ]market|growth|revops|rev ops|revenue operations|sales operations|sales ops|business development|"
           r"bd intern|sales engineer\w*|solutions engineer\w*|marketing automation|growth hack\w*|founder'?s'? office|"
           r"founders office|chief of staff|strategy (and|&) operations|bizops|business operations)\b",
    "Data analyst": r"\b(data analy\w*|business analy\w*|bi analyst|bi developer|business intelligence|analytics|"
                    r"product analy\w*|data engineer\w*|sql analyst|reporting analyst|insights analyst|research analyst)\b",
    "Product": r"\b(product (manager|management|intern\w*|analyst|owner|operations|ops|associate|strategy|growth|specialist|"
               r"executive|lead intern|marketing|engineer\w*)|apm|associate product manager|product-?\w*intern|"
               r"intern\W+product|pm intern|technical product)\b",
    "SDE": r"\b(sde|swe|software (development |dev )?(engineer\w*|developer|development|intern\w*)|developer|"
           r"full[- ]?stack|back[- ]?end|front[- ]?end|web (developer|development)|mobile (developer|engineer)|"
           r"android|ios developer|(python|java|javascript|react|node(\.js)?|golang|flutter) (developer|engineer|intern)|"
           r"programmer|coding intern|engineering intern|graduate engineer|member of technical staff)\b",
}
FAMILY_RE = {k: re.compile(v, re.I) for k, v in FAMILIES.items()}
NOT_THESE = re.compile(r"\b(production|sales executive|telecaller|tele ?sales|field sales|insurance|real estate agent|"
                       r"teacher|tutor|nurse|accountant|chartered|mechanical|civil|electrical engineer|hr intern|"
                       r"recruit\w*|content writer|graphic)\b", re.I)


def family_of(title: str) -> str | None:  # noqa: E302
    t = title or ""
    if NOT_THESE.search(t) and not re.search(r"\b(product|software|ai|data|gtm)\b", t, re.I):
        return None
    order = ["SDE", "AI engineering", "Data analyst", "Product", "GTM"] if re.search(r"\b(software|developer|sde|swe)\b", t, re.I) \
        else list(FAMILY_RE)
    return next((k for k in order if FAMILY_RE[k].search(t)), None)


def all_roles() -> bool:
    """No role family picked in Admin > Filters = EVERY role (your level / years / where filters still apply)."""
    try:
        from .jobfilters import get
        return not get().get("families")
    except Exception:
        return False


def title_ok(title: str) -> bool:
    if all_roles():                                # every role: only the level you picked decides (intern / entry...)
        from .jobfilters import get, level_of
        lv = get().get("levels") or []
        return bool((title or "").strip()) and (not lv or level_of(title) in lv) and not NOT_THESE.search(title or "")
    t = f" {(title or '').lower()} "
    if any(x.lower() in t for x in S["title_exclude_any"]):
        return False
    if not level_ok(title):
        return False
    if family_of(title):
        return True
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


COUNTRY_IN_TITLE = re.compile(r"(\(|\[|-|–|—|,|\||\bin\b|\bremote\b)\s*(usa|us|u\.s\.a?\.?|united states|america|north america|uk|u\.k\.|"
                              r"united kingdom|england|canada|germany|deutschland|france|spain|italy|netherlands|poland|portugal|"
                              r"ireland|sweden|denmark|norway|finland|switzerland|austria|belgium|czechia|romania|greece|"
                              r"argentina|brazil|brasil|mexico|colombia|chile|peru|uruguay|latam|latin america|emea|europe|eu|"
                              r"australia|new zealand|japan|korea|china|hong kong|taiwan|philippines|vietnam|indonesia|"
                              r"malaysia|thailand|nigeria|kenya|south africa|egypt|turkey|israel|uae|saudi arabia|qatar|"
                              r"pakistan|bangladesh|sri lanka|nepal)\b", re.I)


def title_place_ok(title: str, remote_flag=None) -> bool:
    """A foreign city / EU-only marker in the title ('... - Belgrade', '(all genders)') means on-site there, unless remote.
    A COUNTRY in the title ('(USA)', '- Argentina', 'Remote, Canada') means only there, remote or not, unless it also
    says India or worldwide."""
    t = title or ""
    if is_india(t) or OPEN_ANYWHERE.search(t):
        return True
    if COUNTRY_IN_TITLE.search(t):
        return False
    return not FOREIGN_IN_TITLE.search(t) or is_remote(t)


def experience_ok(description: str, url: str = "") -> bool:
    """Reject if the job needs more years than you have (max_years_experience, 1): '2+ years', '3-5 years',
    'minimum 4 years', naukri '...-2-to-5-years'. '0-2 years' / '1-3 years' are fine."""
    y = min_years(f"{description or ''} {url or ''}")
    return y is None or y <= S.get("max_years_experience", 1)


# ---- pay: never below your floor (default ₹35,000 a month), in any currency
FX_INR = {"₹": 1, "inr": 1, "rs": 1, "$": 85, "usd": 85, "€": 92, "eur": 92, "£": 108, "gbp": 108, "aed": 23, "sgd": 63,
          "cad": 61, "aud": 56, "chf": 97, "jpy": 0.56, "¥": 0.56}
PAY_RE = re.compile(r"(?P<cur>₹|inr|rs\.?|\$|usd|€|eur|£|gbp|aed|sgd|cad|aud|chf|jpy|¥)?\s*(?P<a>\d[\d,.]*)\s*(?P<ka>k|lakhs?|lacs?|l\b|lpa)?"
                    r"(?:\s*(?:-|–|to)\s*(?P<cur2>₹|inr|rs\.?|\$|usd|€|eur|£|gbp)?\s*(?P<b>\d[\d,.]*)\s*(?P<kb>k|lakhs?|lacs?|l\b|lpa)?)?"
                    r"\s*(?P<cur3>inr|usd|eur|gbp)?\s*(?P<per>/\s*(?:month|mo|m|year|yr|annum|hour|hr|week|wk)|per (?:month|annum|year|hour|week)|"
                    r"a (?:month|year)|monthly|annually|yearly|p\.?m\.?|p\.?a\.?|lpa|ctc)?", re.I)
PAY_WORDS = re.compile(r"stipend|salary|compensation|pay\b|ctc|remuneration|per month|/month|lpa|per annum|₹|inr|\$|€|£", re.I)


def _num(x: str, k: str | None) -> float:
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", x):            # 1.500 / 12.000.000: dots as thousands (Europe)
        x = x.replace(".", "")
    m = re.search(r"\d+(?:\.\d+)?", x.replace(",", ""))
    n = float(m.group(0)) if m else 0.0
    k = (k or "").lower()
    if k == "k":
        n *= 1000
    elif k.startswith(("lakh", "lac", "l")):
        n *= 100000
    return n


def monthly_pay_inr(text: str) -> float | None:
    """The best pay a posting states, in rupees a month, or None if it states none."""
    best = None
    for line in re.split(r"[\n|•]", text or ""):
        if not PAY_WORDS.search(line):
            continue
        for m in PAY_RE.finditer(line):
            cur = (m.group("cur") or m.group("cur2") or m.group("cur3") or "").lower().rstrip(".")
            per = (m.group("per") or "").lower()
            ka = (m.group("ka") or m.group("kb") or "").lower()
            if not cur and not per and not ka:             # a bare number is pay only right after "stipend"/"salary"
                if not re.search(r"(stipend|salary|pay)\s*[:\-]?\s*$", line[:m.start()], re.I) or \
                        _num(m.group("b") or m.group("a"), None) < 1000:
                    continue
            hi = _num(m.group("b") or m.group("a"), m.group("kb") or m.group("ka"))
            if hi <= 0:
                continue
            rate = FX_INR.get(cur, 1)
            v = hi * rate
            if "lpa" in (per + ka) or ka.startswith(("lakh", "lac")) or re.search(r"year|yr|annum|annually|yearly|p\.?a|ctc", per):
                v /= 12
            elif re.search(r"hour|hr", per):
                v *= 160
            elif re.search(r"week|wk", per):
                v *= 4.33
            elif not per and v > 300000:                   # a big number with no period: a yearly figure
                v /= 12
            if v < 500:                                    # too small to be pay ("3 days", "$5 coupon")
                continue
            best = v if best is None else max(best, v)
    return best


def pay_ok(job: dict) -> tuple[bool, str]:
    try:
        return _pay_ok(job)
    except Exception as e:                               # never let an odd number stop the line
        print("  ! pay check:", str(e)[:80])
        return True, ""


def _pay_ok(job: dict) -> tuple[bool, str]:
    floor = float(S.get("min_monthly_pay_inr", 35000) or 0)
    if not floor:
        return True, ""
    text = " | ".join(str(job.get(k) or "") for k in ("salary", "stipend", "title")) + "\n" + (job.get("description") or "")[:8000]
    if re.search(r"\bunpaid\b|no stipend|without stipend|volunteer(ing)? (role|position)", text, re.I):
        return False, "unpaid"
    pay = monthly_pay_inr(text)
    if pay is not None and pay < floor:
        return False, f"pays about ₹{int(pay):,} a month (below your ₹{int(floor):,})"
    return True, ""


def any_eligibility() -> bool:
    """search.apply_even_if_not_eligible: location and experience don't stop a job (role, level and pay still do)."""
    return bool(S.get("apply_even_if_not_eligible"))


def prefilter(job: dict) -> tuple[bool, str]:
    from .jobfilters import TAG, check                     # your Admin > Filters decide (13 Dec)
    ok, why = check(job)
    return (True, "") if ok else (False, TAG + why)


def _old_prefilter(job: dict) -> tuple[bool, str]:
    if not title_ok(job.get("title")):
        return False, "title not a target role"
    ok, why = pay_ok(job)
    if not ok:
        return False, why
    if any_eligibility():                                 # you asked (10 Dec): apply even where not eligible
        return True, ""
    if not location_ok(job.get("location"), job.get("is_remote")) or not title_place_ok(job.get("title"), job.get("is_remote")):
        return False, "outside India: on-site, or remote only for people living in that country"
    if not experience_ok(job.get("description"), job.get("url") or ""):
        return False, "asks for too many years of experience"
    return True, ""
