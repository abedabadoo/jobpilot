import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib.resources import files
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from .qualifications import education_level, match_requirements, minimum_years, posting_lines

TZ = ZoneInfo("America/New_York")
BUCKET_LABELS = [
    "Posted today",
    "Previous 24 hours",
    "Previous 3 days",
    "Previous 7 days",
    "Older than 7 days",
    "Date unknown",
]


def parse_date(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return d.replace(tzinfo=TZ) if d.tzinfo is None else d
    except (ValueError, TypeError, OverflowError):
        return None


def freshness(value, now=None):
    now = now or datetime.now(timezone.utc)
    date = parse_date(value)
    if date is None or date > now:
        return 5
    age = (now - date).total_seconds()
    if date.astimezone(TZ).date() == now.astimezone(TZ).date():
        return 0
    for index, seconds in [(1, 86400), (2, 259200), (3, 604800)]:
        if age <= seconds:
            return index
    return 4


def effective_posting_date(job, now=None):
    """Return the actual posting date or discovery minus 84 hours, with provenance."""
    now = now or datetime.now(timezone.utc)
    posted = parse_date(job.get("posted_at"))
    if posted is not None:
        return (posted, "posted") if posted <= now else (None, "unknown")
    discovered = parse_date(job.get("created_at"))
    if discovered is not None and discovered <= now:
        return discovered.astimezone(timezone.utc) - timedelta(hours=84), "estimated"
    return None, "unknown"


def canonical_url(value):
    parts = urlsplit(str(value).strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    if parts.port and parts.port not in [80, 443]:
        host += f":{parts.port}"
    path = re.sub("/+", "/", parts.path).rstrip("/") or "/"
    tracking = {
        "trk",
        "trackingid",
        "ref",
        "refid",
        "source",
        "gh_src",
        "lever-source",
        "from",
        "vjk",
    }
    args = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query)
        if not k.lower().startswith("utm_") and k.lower() not in tracking
    )
    return urlunsplit((parts.scheme.lower(), host, path, urlencode(args), ""))


def rank_key(job):
    date, _ = effective_posting_date(job)
    priority = job.get("priority_tier")
    return (
        priority if priority in (0, 1) else experience_priority(job),
        freshness(date),
        -float(job.get("fit", 0)),
        -(date.timestamp() if date else 0),
        job.get("id", 0),
    )


def _normal_title(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _senior_role(title):
    return bool(
        re.search(
            r"\b(?:senior|sr|staff|principal|lead|director|vp|vice president|head of|architect)\b"
            r"|\b(?:engineer|analyst|specialist|developer|administrator|consultant) (?:iii|iv|v|[345])\b",
            title,
        )
    )


def _documented_years(profile, now=None):
    """A dated career-span upper bound, not a claim of qualified experience."""
    intervals = []
    for entry in profile.get("experience") or []:
        if not isinstance(entry, dict):
            return None
        dates = []
        for key in ["start", "end"]:
            value = str(entry.get(key, "")).strip()
            date = None
            if key == "end" and value.lower() in ["present", "current"]:
                date = now.astimezone(TZ) if now else datetime.now(TZ)
            else:
                for fmt in ["%B %Y", "%b %Y", "%Y-%m", "%Y-%m-%d"]:
                    try:
                        date = datetime.strptime(value, fmt)
                        break
                    except ValueError:
                        pass
            if date is None:
                return None
            dates.append(date.year * 12 + date.month - 1)
        if dates[1] < dates[0]:
            return None
        # Inclusive end month gives a conservative upper bound for month-only dates.
        intervals.append((dates[0], dates[1] + 1))
    if not intervals:
        return None
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return sum(end - start for start, end in merged) / 12


def _required_years(description, profile=None):
    return minimum_years(posting_lines(str(description or "")), education_level(profile or {}))


def experience_priority(job, *, now=None):
    """Put recent, attainable roles ahead of fresh senior openings."""
    title = _normal_title(job.get("title"))
    analysis = job.get("fit_details")
    required = (
        analysis.get("minimum_years")
        if isinstance(analysis, dict) and "minimum_years" in analysis
        else _required_years(job.get("description", ""))
    )
    senior = _senior_role(title)
    return (
        0
        if freshness(effective_posting_date(job, now)[0], now) <= 2
        and not senior
        and not (isinstance(analysis, dict) and analysis.get("limits"))
        and (required is None or required <= 4)
        else 1
    )


_NON_IT_PROFESSION = re.compile(
    r"\b(?:civil|environmental|geotechnical|structural|mechanical|"
    r"transportation|traffic|stormwater|water resources?|wastewater|construction|"
    r"drainage|facilities|manufacturing|buildings?) (?:engineer(?:ing)?|designer|inspector)\b"
    r"|\b(?:physical security|loss prevention|protective services)\b"
)
_PHYSICAL_WORK = re.compile(
    r"\b(?:grading and drainage|landfill|stormwater|wastewater|bridge design|"
    r"roadway design|transportation design|building codes?|site remediation|geotechnical|"
    r"construction documents|design roads|engineer of record|professional engineer license)\b",
    re.I,
)
_COMPUTING_WORK = re.compile(
    r"\b(?:software|digital infrastructure|data cent(?:er|re)|datacent(?:er|re)|cloud|"
    r"aws|azure|google cloud|kubernetes|virtuali[sz]ation|linux|windows server|"
    r"network security|enterprise networks?|tcp/ip|terraform|ci/cd|cyber(?:security)?|"
    r"information security|infrastructure as code|it infrastructure)\b",
    re.I,
)
_FINANCIAL_COMPLIANCE = re.compile(
    r"\b(?:finra|securities industry|investment advis[eo]rs?|broker[- ]dealers?|"
    r"financial services|money laundering|aml|kyc|trade surveillance|series (?:6|7|24|63|65|66))\b",
    re.I,
)
_OTHER_REGULATORY_WORK = re.compile(
    r"\b(?:osha|occupational health and safety|environmental compliance|food safety|"
    r"drug safety|pharmacovigilance|medical device labeling|driver safety)\b",
    re.I,
)
_TECH_COMPLIANCE = re.compile(
    r"\b(?:cyber(?:security)?|information security|security compliance|security controls?|"
    r"it (?:compliance|audit|risk|controls?)|soc ?2|iso(?:/iec)? ?27001|nist|"
    r"fedramp|pci[ -]dss|technology risk|grc engineering|privacy engineering)\b",
    re.I,
)


def _target_titles(settings):
    targets = settings.get("target_roles", settings.get("search_titles", []))
    return (targets,) if isinstance(targets, str) else (targets or ())


def role_exclusion(job, settings):
    """Return a reason when the occupation falls outside the selected job families."""
    title = _normal_title(job.get("title"))
    targets = tuple(_normal_title(target) for target in _target_titles(settings) if target)
    if title and title in targets:
        return ""
    commercial = re.search(
        r"\b(sales|presales|pre sales|channels?|account executive|account manager|business development|customer success|marketing)\b",
        title,
    )
    if commercial:
        return "Commercial sales or channel role is outside the configured security career targets."
    lead_title = re.split(r"\s+[–—-]\s+|,\s+", str(job.get("title") or ""), maxsplit=1)[0]
    if _NON_IT_PROFESSION.search(_normal_title(lead_title)):
        return "This posting is for a physical engineering or security discipline outside your target roles."
    security = re.search(r"\b(security|cybersecurity|cyber|infosec|grc|compliance)\b", title)
    ordinary = security and re.search(
        r"\b(engineer|analyst|specialist|auditor|researcher|consultant|advisor)\b", title
    )
    security_operations = re.search(r"\b(soc|incident response)\b", title) and re.search(
        r"\b(engineer|analyst|specialist)\b", title
    )
    configured = " ".join(targets)
    platform_role = (
        (
            re.search(r"\b(devops|devsecops)\b", title)
            and re.search(r"\b(devops|devsecops)\b", configured)
        )
        or (
            re.search(r"\b(cloud|platform|infrastructure|site reliability|sre)\b", title)
            and re.search(r"\b(cloud|platform|infrastructure|site reliability|sre)\b", configured)
            and re.search(r"\b(engineer|specialist|developer|sre)\b", title)
        )
        or (
            re.search(r"\b(forward deployed|fde)\b", title)
            and re.search(r"\b(forward deployed|fde)\b", configured)
        )
    )
    if not (ordinary or security_operations or platform_role):
        return "Role is outside the configured career targets."
    description = str(job.get("description") or "")
    lines = posting_lines(description)
    work = "\n".join(line for section, line in lines if section in {"duties", "required"})
    if not work:
        work = "\n".join(line for _, line in lines)
    if (
        platform_role
        and not ordinary
        and _PHYSICAL_WORK.search(work)
        and not _COMPUTING_WORK.search(title + "\n" + work)
    ):
        return "The work is in physical infrastructure, outside your technology targets."
    if "compliance" in title.split() and not _TECH_COMPLIANCE.search(title + "\n" + work):
        if _FINANCIAL_COMPLIANCE.search(work):
            return "The posting is for financial or securities compliance, outside your technology targets."
        if _OTHER_REGULATORY_WORK.search(work):
            return (
                "The posting is for safety or industry regulation, outside your technology targets."
            )
    return ""


def role_assessment(job, profile, settings):
    """Gate role intent and explain experience gaps without blocking stretches."""
    if reason := role_exclusion(job, settings):
        return "excluded", reason
    required = _required_years(job.get("description", ""), profile)
    if required is not None:
        documented = _documented_years(profile)
        if documented is None:
            return (
                "eligible",
                "Experience comparison is unavailable because career dates are unknown or incomplete.",
            )
        if required > documented:
            return (
                "eligible",
                f"Experience stretch: the role requests {required:g}+ years; the dated career history spans at most approximately {documented:.1f} years.",
            )
    return "eligible", ""


def qualification_assessment(job, profile, settings, *, now=None):
    if reason := role_exclusion(job, settings):
        return 0, {"limits": [reason]}
    title = _normal_title(job.get("title"))
    targeted = any(
        re.search(r"\b" + re.escape(normal) + r"\b", title)
        for role in _target_titles(settings)
        if (normal := _normal_title(role))
    )
    related = re.search(
        r"\b(?:security|cyber(?:security)?|infosec|grc|compliance|soc analyst|incident response|"
        r"devops|devsecops|cloud|platform|infrastructure|site reliability|sre|forward deployed|fde)\b",
        title,
    )
    if not (targeted or related):
        return 0, {}
    senior = _senior_role(title)
    return match_requirements(
        job,
        profile,
        title_points=34 if targeted else 30,
        senior=senior,
        career_years=_documented_years(profile, now),
    )


def qualification_score(job, profile, settings, *, now=None):
    return qualification_assessment(job, profile, settings, now=now)[0]


# Percent multipliers in the same order as the five known-date buckets.
POSTED_MULTIPLIERS = (100, 98, 95, 90, 80)


def fit_recency(job, now=None):
    """Apply the same age multipliers to actual and explicitly estimated dates."""
    now = now or datetime.now(timezone.utc)
    date, basis = effective_posting_date(job, now)
    if date is not None:
        return POSTED_MULTIPLIERS[freshness(date, now)], basis
    if not job.get("id") and not job.get("created_at") and not parse_date(job.get("posted_at")):
        # Unsaved candidates are scored as if discovered now.
        return POSTED_MULTIPLIERS[3], "estimated"
    return 80, "unknown"


def adjusted_fit(job, base, now=None):
    now = now or datetime.now(timezone.utc)
    multiplier, basis = fit_recency(job, now)
    # Round half up so the displayed integer and automatic threshold agree.
    score = (base * multiplier + 50) // 100
    date, _ = effective_posting_date(job, now)
    specialty_gap = (job.get("fit_details") or {}).get("missing_primary_specialties")
    age_cap = 59 if specialty_gap and (date is None or now - date > timedelta(hours=24)) else None
    return {
        "fit": min(score, age_cap) if age_cap is not None else score,
        "qualification_fit": base,
        "fit_recency_multiplier": multiplier,
        "fit_recency_basis": basis,
        "fit_recency_cap": age_cap,
    }


def score_job(job, profile, settings, *, now=None):
    base, details = qualification_assessment(job, profile, settings, now=now)
    return adjusted_fit({**job, "fit_details": details}, base, now)["fit"]


_US_STATES = dict(
    zip(
        "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split(),
        "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|District of Columbia".split(
            "|"
        ),
    )
)


def _states_in_location(value):
    # Abbreviations must be complete comma/semicolon-separated location tokens;
    # words such as "in" and "or" are not state abbreviations.
    tokens = {part.strip().upper() for part in re.split(r"[,;()]", value)}
    return {
        code
        for code, name in _US_STATES.items()
        if code in tokens or re.search(r"\b" + re.escape(name) + r"\b", value, re.I)
    }


_US_HIRING = re.compile(
    r"\b(?:usa?|united states(?: of america)?|north america|worldwide|globally|anywhere in the world)\b",
    re.I,
)
_REMOTE_LABEL = re.compile(
    r"^\s*[\[(]?\s*(?:100\s*%\s*|fully\s+|work from home\s*[,(/-]?\s*)?"
    r"remote(?:\s*(?:work|role|position|job|only))?\s*[\])]?\s*$",
    re.I,
)
_PLACE_HEADING = re.compile(
    r"^[ \t]*(?:(?:work|job|position|hiring)\s+)?location(?:\s*\([^)]+\))?"
    r"(?:[ \t]*[:–—-][ \t]*|[ \t]*\n[ \t]*)([^\n]+)",
    re.I | re.M,
)
_RESIDENCE_SCOPE = re.compile(
    r"\b(?:(?:candidates?|applicants?|you) (?:must (?:currently )?|should |need to )?"
    r"(?:be )?(?:based|located|reside|live)|"
    r"(?:open|limited|restricted|available) to (?:candidates?|applicants?) (?:based|located|residing|living)|"
    r"(?:this|the) (?:role|position|job) [^.!?\n]{0,35}?\bremote(?: work)?|"
    r"remote (?:role|position|job) (?:based|located))"
    r"\s+(?:in|within|from|across)\s+([^\n.!?]+)",
    re.I,
)
_NOT_AVAILABLE = r"\b(?:except|excluding|not available in|not eligible in)\s+"
CITY_OR_REMOTE_MISMATCH = "Location does not match the configured city or remote USA preference."


def _region_text(value):
    return re.sub(
        r"\bu\.(s\.(?:a\.)?|k\.)(?!\w)", lambda m: m[0].replace(".", ""), value, flags=re.I
    )


@lru_cache(maxsize=1)
def _foreign_region_pattern():
    names = {
        "United Kingdom",
        "Great Britain",
        "Britain",
        "UK",
        "England",
        "Scotland",
        "Wales",
        "Northern Ireland",
        "Canada",
        "Mexico",
        "Europe",
        "European Union",
        "EMEA",
        "EU",
        "Asia Pacific",
        "Asia",
        "South Asia",
        "Southeast Asia",
        "APAC",
        "ANZ",
        "UKI",
        "Middle East",
        "MENA",
        "UAE",
        "LATAM",
        "Latin America",
        "South America",
        "Africa",
        "Australia",
        "India",
        "Germany",
        "France",
        "Poland",
        "Ireland",
        "Ukraine",
        "Japan",
    }
    # The local time-zone package already ships ISO country names.
    try:
        table = files("tzdata").joinpath("zoneinfo", "iso3166.tab").read_text(encoding="utf-8")
    except (ImportError, OSError):
        table = ""
    for line in table.splitlines():
        if not line.startswith("#") and "\t" in line:
            code, name = line.split("\t", 1)
            if code not in {"US", "GE", "AS", "VI", "UM", "PR", "GU", "MP"}:
                names.add(name.strip())
    return re.compile(
        r"\b(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")\b", re.I
    )


def _foreign_only(region):
    if not region or _US_HIRING.search(region):
        return False
    return bool(_foreign_region_pattern().search(re.sub(r"\bNew Mexico\b", "", region, flags=re.I)))


def _location_scopes(description):
    content = _region_text(description.replace("**", "").replace("\r", ""))
    return [
        scope.strip().rstrip(".")
        for scope in [*_PLACE_HEADING.findall(content), *_RESIDENCE_SCOPE.findall(content)]
        if scope.strip()
    ]


def _title_remote_scope(title):
    qualifiers = re.findall(r"[\[(]([^)\]]+)[)\]]", title)
    parts = re.split(r"\s+[–—-]\s+", title)
    if len(parts) > 1:
        qualifiers.append(parts[-1])
    elif "," in title:
        qualifiers.append(title.rsplit(",", 1)[1])
    for part in qualifiers:
        region = _region_text(part)
        if re.search(r"\bremote\b", region, re.I) and (
            _foreign_only(region) or _US_HIRING.search(region) or _REMOTE_LABEL.fullmatch(region)
        ):
            return region
    return ""


def shares_search_state(job, settings):
    return bool(
        _states_in_location(str(job.get("location") or ""))
        & _states_in_location(str(settings.get("location") or ""))
    )


def eligibility(job, settings):
    """Apply local or U.S. remote preferences using explicit workplace language."""
    location = _region_text(str(job.get("location") or "")).lower()
    description = str(job.get("description") or "")
    city = str(settings.get("location", "Cincinnati, OH")).split(",")[0].strip().lower()
    # These statements describe this job's workplace, unlike remote-team,
    # remote-access or company-benefit references elsewhere in a posting.
    office_required = re.search(r"\b(?:on[- ]?site|hybrid)\b", location) or re.search(
        r"\b(?:this|the)\s+(?:role|position|job)\s+(?:is|requires|will require)\s+"
        r"(?:(?:an?|fully|regular)\s+)?(?:on[- ]?site|hybrid|in[- ]office|not (?:a )?remote)\b"
        r"|\bthis is (?:an? )?(?:on[- ]?site|hybrid) (?:role|position|job)\b",
        description,
        re.I,
    )
    role_remote = re.search(
        r"\b(?:this|the)\s+(?:role|position|job)\s+(?:is|will be)\s+(?:a\s+)?"
        r"(?:(?:fully|100%)\s+)?remote\b"
        r"(?!\s+(?:access|desktop|sensing|support|monitoring|control)\b)"
        r"|\bthis\s+is\s+(?:a\s+)?(?:(?:fully|100%)\s+)?remote\s+(?:role|position|job)\b"
        r"|\byour work is performed as a remote employee\b",
        description,
        re.I,
    ) or re.search(
        r"^remote\s+(?!(?:access|desktop|sensing|support|monitoring|control)\b)"
        r"|[([]\s*remote\s*[)\]]|\s[-–]\s*remote\s*$",
        str(job.get("title", "")),
        re.I,
    )
    scopes = _location_scopes(description)
    if title_scope := _title_remote_scope(str(job.get("title") or "")):
        scopes.append(title_scope)
    # Corporate office locations and international teams do not establish
    # where the person taking the job must live.
    workplace = [
        part.strip()
        for part in re.split(r"[;|]", location)
        if not re.match(r"\s*(?:headquarters|head office|hq|company location)\b", part)
    ]
    remote = not office_required and (
        bool(job.get("is_remote"))
        or any(re.search(r"\bremote\b", part) for part in workplace)
        or role_remote
        or any(re.search(r"\bremote\b", scope, re.I) for scope in scopes)
    )
    if remote and settings.get("remote"):
        configured_states = _states_in_location(str(settings.get("location", "Cincinnati, OH")))
        for scope in scopes:
            if _foreign_only(re.split(_NOT_AVAILABLE, scope, maxsplit=1, flags=re.I)[0]):
                return (
                    "excluded",
                    "The employer restricts remote work to locations outside the United States.",
                )
        if any(_foreign_only(part) for part in workplace) and not (
            any(_US_HIRING.search(place) for place in [*workplace, *scopes])
            or shares_search_state(job, settings)
        ):
            return (
                "excluded",
                "This remote posting is limited to locations outside the United States.",
            )
        for scope in scopes:
            allowed_text = re.split(_NOT_AVAILABLE, scope, maxsplit=1, flags=re.I)[0]
            allowed = _states_in_location(
                re.sub(r"\s+(?:and|or)\s+|[&/]", ",", allowed_text, flags=re.I)
            )
            if (
                allowed
                and not _US_HIRING.search(allowed_text)
                and not configured_states.intersection(allowed)
            ):
                return "excluded", "The remote hiring states do not include your configured state."
        state_term = r"(?:" + "|".join([*_US_STATES.values(), *_US_STATES]) + r")\b"
        excluded_lists = re.findall(
            _NOT_AVAILABLE
            + "("
            + state_term
            + r"(?:\s*(?:,\s*(?:and|or)?|and|or|&|/)\s*"
            + state_term
            + ")*)",
            location + " " + " ".join(scopes),
            re.I,
        )
        excluded_states = set().union(
            *(
                _states_in_location(re.sub(r"\s+(?:and|or)\s+|[&/]", ",", states, flags=re.I))
                for states in excluded_lists
            )
        )
        if re.search(
            _NOT_AVAILABLE + r"(?:the\s+)?(?:united states|usa?)\b",
            " ".join([*workplace, *scopes]),
            re.I,
        ):
            return "excluded", "The employer excludes the United States from remote hiring."
        remote_parts = [
            re.split(_NOT_AVAILABLE, part, maxsplit=1, flags=re.I)[0].strip()
            for part in workplace
            if re.search(r"\bremote\b", part)
        ]
        state_sets = [_states_in_location(part) for part in remote_parts]
        for state in configured_states:
            name = _US_STATES[state]
            if state in excluded_states:
                return "excluded", f"The listed remote location excludes {name}."
            # A generic "Remote - USA" entry keeps nationwide eligibility.
            # Only a list of named remote states establishes this restriction.
            if (
                state_sets
                and all(state_sets)
                and all(
                    re.search(r"\b(?:us|usa|united states)\b", part, re.I) for part in remote_parts
                )
            ):
                allowed = set().union(*state_sets)
                if state not in allowed:
                    return "excluded", f"The listed remote hiring states do not include {name}."
        if any(_US_HIRING.search(place) for place in [*workplace, *scopes]):
            return "eligible", ""
        if any(_REMOTE_LABEL.fullmatch(place) for place in [*workplace, *scopes]) and not any(
            _foreign_only(part) for part in workplace
        ):
            # Plain Remote is accepted. A named foreign option still needs a
            # U.S. option to establish eligibility.
            return "eligible", ""
        city_state = re.search(r",\s*(" + "|".join(_US_STATES) + r")\b", location, re.I)
        if (
            any(configured_states & _states_in_location(scope) for scope in scopes)
            or (city and re.search(r"\b" + re.escape(city) + r"\b", location))
            or (role_remote or job.get("is_remote"))
            and len(_states_in_location(location)) == 1
            and city_state
            and city_state[1].upper() in _states_in_location(location)
        ):
            return "eligible", ""
        return (
            "review",
            "Remote location eligibility is not established for USA; verify the employer requirements.",
        )
    if city and re.search(r"\b" + re.escape(city) + r"\b", location):
        return "eligible", ""
    if not location:
        return "review", "Job location is unknown; verify eligibility before applying."
    if settings.get("remote") and re.fullmatch(
        r"\s*(?:us|usa|united states(?: of america)?)\s*", location
    ):
        return (
            "review",
            "The listing covers the United States but does not say whether remote work is allowed.",
        )
    return "excluded", CITY_OR_REMOTE_MISMATCH


def facts_map(profile):
    return {
        f["id"]: f["text"]
        for e in profile.get("experience", [])
        for f in e.get("facts", [])
        if f.get("id") and f.get("text")
    }


def validate_selection(value, profile):
    allowed = facts_map(profile)
    selected = value.get("fact_ids", []) if isinstance(value, dict) else []
    return list(dict.fromkeys(x for x in selected if isinstance(x, str) and x in allowed))


def select_facts(job, profile):
    terms = set(
        re.findall(
            r"[a-z0-9]+",
            (str(job.get("description", "")) + " " + str(job.get("title", ""))).lower(),
        )
    )
    chosen = []
    for entry in profile.get("experience", []):
        ranked = sorted(
            entry.get("facts", []),
            key=lambda f: -len(terms & set(re.findall(r"[a-z0-9]+", f["text"].lower()))),
        )
        chosen.extend(f["id"] for f in ranked[:5])
    return chosen
