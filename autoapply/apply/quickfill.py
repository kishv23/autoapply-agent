"""The Filler: standard fields filled straight from your answer bank, with no AI wait (name, email, phone, LinkedIn,
city, salary, notice period, experience, school, resume...). Only exact, well-known labels; only empty fields; never a
field you filled yourself. Everything else (real questions) goes to the Writer (the AI)."""
import re

TODO = {"", "todo", "n/a", "none", "null"}


def _v(answers: dict, key: str):
    v = answers.get(key)
    if v is None or str(v).strip().lower() in TODO:
        return None
    return str(v).strip()


def _label(e: dict) -> str:
    t = (e.get("label") or e.get("placeholder") or e.get("question") or "").lower()
    t = re.sub(r"\s*\*+\s*", " ", t)
    t = re.sub(r"\((required|optional)\)", "", t)
    return re.sub(r"\s+", " ", t).strip(" :?")


# (label pattern, how to get the answer). Patterns are anchored on purpose: "name of your last project" is not a name.
RULES = [
    (r"^(legal )?first name$|^given name$|^preferred (first )?name$", lambda a, p, ph: _v(a, "first_name") or p.get("first_name")),
    (r"^(legal )?last name$|^surname$|^family name$", lambda a, p, ph: _v(a, "last_name") or p.get("last_name")),
    (r"^(full |your )?name$|^full legal name$|^candidate name$|^applicant name$",
     lambda a, p, ph: _v(a, "full_name") or p.get("name")),
    (r"^(your |work |personal )?e-?mail( address| id)?$|^confirm (your )?e-?mail( address)?$", lambda a, p, ph: _v(a, "email")),
    (r"^phone country code|^country phone code|^(country|dial(ing)?|calling) code$|^phone (extension|prefix|code)$|^country code",
     lambda a, p, ph: ph.get("country_code")),
    (r"^linked ?in( profile)?( url| link)?$|^linkedin profile url$|^your linkedin( url| profile)?$", lambda a, p, ph: _v(a, "linkedin")),
    (r"^git ?hub( profile)?( url| link)?$", lambda a, p, ph: _v(a, "github")),
    (r"^(portfolio|personal website|website|personal site)( url| link)?$", lambda a, p, ph: _v(a, "portfolio")),
    (r"^(current )?city$|^location \(city\)$|^city of residence$|^current city of residence$",
     lambda a, p, ph: _v(a, "city")),
    (r"^current location$|^location$|^where are you (currently )?(based|located)$",
     lambda a, p, ph: _v(a, "current_location") or p.get("location")),
    (r"^country( of residence)?$|^current country$", lambda a, p, ph: _v(a, "country") or "India"),
    (r"^state( / province)?$|^province$", lambda a, p, ph: _v(a, "state")),
    (r"^notice period \(?in days\)?$|^notice period \(days\)$|^available to join \(in days\)$|^joining time \(days\)$",
     lambda a, p, ph: _v(a, "notice_period_days")),
    (r"^notice period$", lambda a, p, ph: _v(a, "notice_period")),
    (r"^current (ctc|salary|annual ctc|annual salary)( \(?in (lpa|lakhs?)\)?)?$|^current ctc \(lpa\)$",
     lambda a, p, ph: _v(a, "current_ctc_lpa")),
    (r"^expected (ctc|salary|annual ctc|annual salary)( \(?in (lpa|lakhs?)\)?)?$|^expected ctc \(lpa\)$",
     lambda a, p, ph: _v(a, "expected_ctc_lpa")),
    (r"^(total )?(work )?experience( \(in years\)| in years| \(years\))?$|^years of experience$|^total experience \(years\)$",
     lambda a, p, ph: _v(a, "total_experience_years")),
    (r"^relevant experience( \(in years\)| in years)?$", lambda a, p, ph: _v(a, "relevant_experience_years")),
    (r"^(gender|gender identity|sex|what is your gender|please select your gender|which gender do you identify with)\??$",
     lambda a, p, ph: _v(a, "gender")),
    # voluntary self-identification (EEO): your own answers, never declined unless you said so
    (r"^(race|ethnicity|race/ethnicity|race ?& ?ethnicity|what is your (race|ethnicity)|please (select|identify) your (race|ethnicity))\??$",
     lambda a, p, ph: _v(a, "race_ethnicity")),
    (r"hispanic|latino|latinx", lambda a, p, ph: _v(a, "hispanic_latino")),
    (r"^(veteran status|protected veteran|are you a (protected )?veteran|veteran)\??$|veteran status", lambda a, p, ph: _v(a, "veteran_status")),
    (r"^(disability status|disability|do you have a disability)\??$|disability status|voluntary self-identification of disability",
     lambda a, p, ph: _v(a, "disability_status")),
    (r"^(pronouns?|preferred pronouns?|what are your pronouns)\??$", lambda a, p, ph: _v(a, "pronouns")),
    (r"sexual orientation|lgbt", lambda a, p, ph: _v(a, "sexual_orientation")),
    (r"^(school|university|college|institute|school name|university name|college name)$", lambda a, p, ph: _v(a, "school")),
    (r"^degree$|^highest (degree|qualification)$|^qualification$", lambda a, p, ph: _v(a, "degree")),
    (r"^(major|discipline|field of study|specialization|branch)$", lambda a, p, ph: _v(a, "major")),
    (r"^(graduation|passing|passout|pass out) year$|^year of graduation$|^expected graduation year$",
     lambda a, p, ph: _v(a, "graduation_year")),
    (r"^(cgpa|gpa|cgpa / percentage)$", lambda a, p, ph: _v(a, "cgpa")),
    (r"^current (company|employer|organisation|organization)$", lambda a, p, ph: _v(a, "current_company")),
    (r"^current (designation|job title|title|role)$", lambda a, p, ph: _v(a, "current_designation")),
    (r"^how did you hear about (us|this (job|role|position|opportunity))$", lambda a, p, ph: _v(a, "how_did_you_hear")),
]
FILLABLE = {"text", "email", "tel", "url", "number", "search", "select", "combobox", "textarea"}
RESUME = re.compile(r"resume|cv\b|curriculum", re.I)
NOT_RESUME = re.compile(r"cover|letter|writing|portfolio|transcript|sample|other", re.I)


COMPANY_SPECIFIC = re.compile(r"\bwhy\b.*\b(join|us|company|role|position|team|here|interested|apply)\b|\bmotivat|"
                              r"\bexcit|\binterest(ed)? in (us|this|our)|\bwhat do you know about\b|\bcover letter\b", re.I)


def _toks(t: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 2 and w not in {"the", "you", "your", "are", "for", "and",
                                                                                         "please", "what", "this", "with"}}


def remembered(label: str, memory: dict, company: str = "") -> str | None:
    """An answer the agent (or you) gave to the same or a very similar question in an earlier application."""
    if not memory or not label or COMPANY_SPECIFIC.search(label) or (company and company.lower() in label.lower()):
        return None
    if re.search(r"captcha|security code|verification code|enter the (code|characters|text)|type the (code|characters|text)|"
                 r"characters (you see|shown)|one[- ]time|\botp\b|code (shown|above|below|in the image)", label, re.I):
        return None                                    # CAPTCHA / OTP: a new code every time, never from memory
    n = _label({"label": label})
    for q, a in memory.items():
        if _label({"label": q}) == n:
            return str(a)
    t = _toks(n)
    if len(t) < 3:
        return None
    best, score = None, 0.0
    for q, a in memory.items():
        u = _toks(_label({"label": q}))
        if not u:
            continue
        j = len(t & u) / len(t | u)
        if j > score:
            best, score = a, j
    return str(best) if score >= 0.8 else None


def phone_value(label: str, page_has_code_box: bool, ph: dict) -> str | None:
    if "number only" in label or page_has_code_box:
        return ph.get("national_number")
    return ph.get("full")


MONEY = re.compile(r"ctc|salary|compensation|fixed|component|package|stipend|\bpay\b|remuneration|lpa|lakh|income|earning", re.I)
LAKHS = re.compile(r"lakh|lac\b|lpa|in l\b|\(l\)", re.I)
NUM_ERR = re.compile(r"invalid|number|numeric|digit|decimal|whole|integer|between|format", re.I)


def fit_value(el: dict, value):
    """Make an answer fit the box it goes in: a numbers-only box (or one that just said 'Invalid input') gets a plain
    number: '4.6 LPA' becomes 4.6 if the question is in lakhs, otherwise 460000; '1 year' becomes 1. Never longer than
    the box allows."""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return value
    v = str(value).strip()
    numeric = el.get("numeric") or el.get("kind") == "number" or (el.get("error") and NUM_ERR.search(el["error"]))
    if numeric:
        m = re.search(r"\d+(?:[.,]\d+)?", v.replace(",", ""))
        if m:
            n = float(m.group(0))
            label = f"{el.get('label', '')} {el.get('placeholder', '')}"
            if MONEY.search(label) and LAKHS.search(v) and not LAKHS.search(label):
                n *= 100000                                   # the box wants rupees, the answer was in lakhs
            if re.search(r"whole|integer", el.get("error") or "", re.I) or (n >= 1000) or n == int(n):
                n = int(n + 0.5)
            v = str(int(n)) if n == int(n) else f"{n:g}"
    if el.get("maxlength"):
        v = v[: int(el["maxlength"])]
    return v


def plan(elements: list[dict], facts: dict, done: set, company: str = "") -> tuple[list[dict], list[str]]:
    """Actions for the standard fields on this page that are still empty, and their labels: from your answer bank,
    then from answers remembered from earlier applications (same or near-same question)."""
    a, p, ph = facts.get("ANSWERS") or {}, facts.get("PROFILE") or {}, facts.get("PHONE") or {}
    memory = facts.get("LEARNED_ANSWERS") or {}
    # a separate country-code box next to the phone (a select / search box showing +91, "Country Phone Code"...):
    # then the phone box gets the number only; otherwise +91 and the number together
    has_code = any(_label(e).startswith("phone country code") or
                   re.search(r"(country|dial(ing)?|phone|calling)[ _-]*(code|prefix)|country phone|phone country", _label(e)) or
                   (e.get("kind") in ("select", "combobox") and re.search(r"\+\d{1,3}\b", " ".join(map(str, (e.get("options") or [])[:40]))
                                                                     + " " + str(e.get("selected_text") or "")))
                   for e in elements)
    actions, names = [], []
    for e in elements:
        kind = e.get("kind") or ""
        lab = _label(e)
        key = f"{kind}|{lab}"
        if e.get("by_you") or e.get("disabled") or key in done:
            continue
        if kind == "file":
            if RESUME.search(lab) and not NOT_RESUME.search(lab) and not e.get("value"):
                actions.append({"type": "upload", "id": e["id"]}); names.append("resume"); done.add(key)
            continue
        if kind not in FILLABLE or (e.get("value") or e.get("selected_text") or "").strip():
            continue
        val = None
        if kind == "textarea":                     # long answers: only one remembered for the very same question
            val = remembered(e.get("question") or e.get("label") or "", memory, company)
            if val and len(val) > 20:
                actions.append({"type": "fill", "id": e["id"], "value": val}); names.append("remembered: " + lab[:30]); done.add(key)
            continue
        if re.search(r"(phone|mobile)( number| no\.?)?( \(number only.*\))?$|^(contact|whatsapp) (number|no\.?)$", lab) \
                and not re.search(r"country|code|prefix|extension", lab):
            val = phone_value(lab, has_code, ph)
        else:
            for pat, get in RULES:
                if re.search(pat, lab):
                    val = get(a, p, ph)
                    break
        if not val:
            val = remembered(e.get("question") or e.get("label") or "", memory, company)
            if val:
                lab = "remembered: " + lab
        if not val:
            continue
        t = "select" if kind in ("select", "combobox") or e.get("custom") else "fill"
        if kind == "combobox":
            t = "fill"                              # type-to-search boxes: typed, then the best suggestion is picked
        actions.append({"type": t, "id": e["id"], "value": val})
        names.append(lab[:40]); done.add(key)
    groups = {}
    for e in elements:
        if e.get("kind") in ("radio", "checkbox") and not e.get("by_you") and (e.get("question") or e.get("group")):
            groups.setdefault((e["kind"], e.get("question") or e.get("group") or ""), []).append(e)
    for (kind, q), opts in groups.items():
        key = f"{kind}|{_label({'label': q})}"
        if not q or key in done or any(o.get("checked") for o in opts):
            continue
        if COMPLIANCE.search(q):                          # sanctions / export control / embargo: none applies to you
            hit = next((o for o in opts if NONE_OPT.search(o.get("label") or "")), None)
            if hit:
                actions.append({"type": "check", "id": hit["id"]}); names.append("compliance: none of the above"); done.add(key)
                continue
        val = remembered(q, memory, company)
        if not val:
            continue
        picks = [v.strip() for v in str(val).split(";") if v.strip()] if kind == "checkbox" else [str(val)]
        hits = []
        for v in picks:
            h = next((o for o in opts if _label(o) == _label({"label": v})), None) or \
                next((o for o in opts if _label({"label": v}) and _label({"label": v}) in _label(o)), None)
            if h and h not in hits:
                hits.append(h)
        for h in hits:
            actions.append({"type": "check", "id": h["id"]})
        if hits:
            names.append("remembered: " + _label({"label": q})[:30]); done.add(key)
    return actions, names


COMPLIANCE = re.compile(r"sanction|export control|embargo|ofac|denied part|restricted part|comprehensively sanctioned", re.I)
NONE_OPT = re.compile(r"^\s*(none of the (above|these)|not applicable|n/?a|none)\b", re.I)
