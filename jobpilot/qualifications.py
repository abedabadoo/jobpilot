"""Match posting requirements against recorded skills and work."""

import html
import re
from collections import defaultdict
from functools import lru_cache

from .keywords import SKILLS, TOOLS

_SECTIONS = {
    "preferred": (
        r"(?:preferred|desired|desirable|additional|nice to have|bonus(?: points for)?)"
        r"(?: (?:qualifications?|skills?(?: and experience)?|experience|requirements?|certifications?))?"
    ),
    "required": (
        r"requirements?|qualifications|what you(?:'ll need| bring)|who you are|technical skills|"
        r"top skills(?: \(must have\))?|must[- ]haves?(?: qualifications?| skills?)?|"
        r"job requirements|education and experience|"
        r"(?:minimum|basic|required|essential) (?:qualifications|skills|education|experience)"
        r"(?:\s*(?:\+|&|and|/)\s*(?:experience|qualifications|skills))?"
    ),
    "duties": (
        r"(?:key |job |primary |core |main |essential )?(?:responsibilities|duties)"
        r"(?:/responsibilities/accountabilities)?|essential functions|"
        r"roles and responsibilities|in addition|what you(?:'ll| will) do"
    ),
    "ignore": (
        r"about (?:us|the company)|benefits|compensation(?: and benefits)?|"
        r"physical demands|non-essential duties and functions|pay transparency|"
        r"equal (?:employment )?opportunity(?: employer)?|how to apply"
    ),
}
_HEADER = re.compile(
    "|".join(
        rf"(?P<{section}>{pattern})(?:\s*[:–—]\s*|\s*$)" for section, pattern in _SECTIONS.items()
    ),
    re.I,
)
_PREFERRED = re.compile(
    r"\b(?:prefer(?:red|ably)|desired|desirable|nice[- ]to[- ]have|a plus|bonus)\b", re.I
)
_OPTIONAL_PARENTHESIS = re.compile(r"\(([^()]+)\)")
_BOILERPLATE = re.compile(
    r"^(?:we (?:were founded|have served|have been|have helped|have provided)|"
    r"(?:our|the) (?:company|team|business) (?:has|holds|brings)|"
    r"we have a global team|this document describes|some positions require compliance|"
    r"to obtain federal identity credentials|failure to obtain and maintain|"
    r"all qualified applicants|as an equal opportunity|every employee is responsible)|"
    r"\b(?:of the last|of the past|resided in|years (?:old|of age|ago|in business|serving))\b",
    re.I,
)


@lru_cache(maxsize=1024)
def posting_lines(description):
    text = html.unescape(str(description or "")).replace("’", "'")
    if re.search(r"</(?:p|li|div|h[1-6])>|<br\s*/?>", text, re.I):
        text = re.sub(r"</(?:p|li|div|h[1-6])>|<br\s*/?>", "\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text)
    lines = []
    section = "other"
    for raw in text.splitlines():
        line = raw.strip(" \t*#•-+")
        line = " ".join(line.replace("**", "").split())
        if not line:
            continue
        if heading := _HEADER.match(line):
            section = heading.lastgroup
            line = line[heading.end() :].strip()
        if line and section != "ignore" and not _BOILERPLATE.search(line):
            # Join a broken degree path while keeping unrelated bullets separate.
            if lines and (line.casefold().startswith("or ") or lines[-1][1].endswith("; or")):
                previous_section, previous = lines[-1]
                if previous_section == section:
                    lines[-1] = (section, previous + " " + line)
                    continue
            if line.casefold() == "or" and lines and lines[-1][0] == section:
                lines[-1] = (section, lines[-1][1] + "; or")
                continue
            lines.append((section, line))
    return tuple(lines)


_NUMBERS = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(),
        range(21),
    )
)
_AMOUNT = r"(?:\d{1,2}(?:\.\d+)?|" + "|".join(_NUMBERS) + r")"
_YEARS = (
    rf"(?P<years>{_AMOUNT})(?:\s*\(\d{{1,2}}\))?"
    rf"(?:\s*(?:\+|plus\b|or\s+(?:more|greater)\b|(?:[-–—]|to)\s*{_AMOUNT}))?"
    r"\s*(?:years?|yrs?)\b(?:\s*\(\d{1,2}\))?"
)
_YEARS_RE = re.compile(r"(?<![\w.,])" + _YEARS, re.I)
_DEGREES = {
    1: r"associate(?:'s|s| degree| of\b)",
    2: r"bachelor(?:'s|s| degree| of\b)|undergraduate degree|B\.?[AS]\.?(?:Sc)?\b",
    3: r"master(?:'s|s| degree| of\b)|graduate degree|M\.?[AS]\.?(?:Sc)?\b|MBA\b",
    4: r"doctorate|doctoral degree|Ph\.?D\b",
}
_DEGREE = re.compile(r"\b(?:" + "|".join(rf"(?:{pat})" for pat in _DEGREES.values()) + r")", re.I)
_ALTERNATIVE = re.compile(
    r"(?:\s*[,;])?\s+or\s+(?=(?:(?:a|an|at least|minimum of)\s+)?(?:"
    + _YEARS.replace("(?P<years>", "(?:")
    + r"|"
    + _DEGREE.pattern
    + r"))",
    re.I,
)
_TECH_TENURE = re.compile(r"^\s*(?:of|in|using|working with)\s+", re.I)
_EXPERIENCE = re.compile(
    r"\b(?:experience|professional|hands[- ]on|background|working|minimum|"
    r"at least|must have|employment|career)\b",
    re.I,
)
_EQUIVALENT_DEGREE = re.compile(
    r"\b(?:or|substitut\w*)\b[^.\n]{0,65}\b(?:equivalent|combination of (?:education|experience))\b",
    re.I,
)


def _minimum_text(line):
    """Leave preferred items out of mixed required and preferred sentences."""
    return _OPTIONAL_PARENTHESIS.sub(
        lambda item: "" if _PREFERRED.search(item[1]) else item[0], line
    )


def degree_level(text):
    return max(
        (
            level
            for level, pattern in _DEGREES.items()
            if re.search(r"\b(?:" + pattern + ")", text, re.I)
        ),
        default=0,
    )


def minimum_years(lines, education_level=0):
    minimums = []
    for section, raw in lines:
        line = _minimum_text(raw)
        if section == "preferred" or (
            section != "required" and not (_EXPERIENCE.search(line) or _YEARS_RE.match(line))
        ):
            continue
        paths = []
        alternatives = _ALTERNATIVE.split(line)
        for part in alternatives:
            # A qualifier on the outside of parentheses may mark later figures
            # as preferred, while the minimum earlier on the line still applies.
            found = []
            for match in _YEARS_RE.finditer(part):
                prefix = part[: match.start()]
                suffix = part[match.end() :]
                if _PREFERRED.search(prefix) or re.match(
                    r"[^.;,]{0,55}\b(?:preferred|desired|desirable|a plus)\b", suffix, re.I
                ):
                    continue
                token = match["years"].lower()
                found.append(float(_NUMBERS[token]) if token in _NUMBERS else float(token))
            if found:
                paths.append((degree_level(part), max(found)))
            elif len(alternatives) > 1 and (degree := degree_level(part)):
                paths.append((degree, 0))
        if not paths:
            continue
        possible = [
            years for degree, years in paths if not education_level or degree <= education_level
        ]
        if years := min(possible or [years for _, years in paths]):
            minimums.append(years)
    return max(minimums, default=None)


def education_level(profile):
    records = profile.get("education") or []
    return max(
        (degree_level(str(row.get("degree") or "")) for row in records if isinstance(row, dict)),
        default=0,
    )


_ACTIVITIES = (
    (
        "Access management",
        "access control",
        "access controls",
        "access requests",
        "system access requests",
        "user provisioning",
        "account provisioning",
        "provision accounts",
        "identity provisioning",
        "IAM",
        "RBAC",
        "identity and access management",
        "identity & access management",
        "role-based access control",
        "role-based access controls",
        "security profiles",
        "user lifecycle",
        "privileged access",
        "group-based access",
        "application assignment",
        "application assignments",
    ),
    (
        "Access reviews",
        "access review",
        "user-access reviews",
        "access recertification",
        "inactivity of accounts",
        "account activity reviews",
    ),
    (
        "Single sign-on",
        "SSO",
        "single sign on",
        "SAML",
        "SAML 2.0",
        "OIDC",
        "OpenID Connect",
        "authentication and federation",
        "sign-on",
    ),
    (
        "Authentication",
        "authenticator",
        "authenticator enrollment",
        "MFA",
        "multifactor authentication",
        "multi-factor authentication",
        "passwordless",
        "sign-in issues",
        "FIDO2",
    ),
    (
        "Monitoring and logging",
        "monitoring",
        "logging",
        "alerting",
        "observability",
        "security monitoring",
        "security log analysis",
        "security logs",
        "audit logging",
        "monitoring and alerting",
        "monitoring and logging",
        "alert triage",
        "security alerts",
        "sign-in logs",
        "investigate alerts",
        "log analysis",
    ),
    (
        "Incident response",
        "incident-response",
        "incident investigation",
        "incident escalation",
        "security incidents",
        "resolve incidents",
        "on-call",
        "root cause analysis",
        "postmortems",
    ),
    (
        "Technical documentation",
        "documentation",
        "document investigation findings",
        "runbooks",
        "knowledge articles",
        "training materials",
        "document findings",
    ),
    (
        "Vendor coordination",
        "vendor support",
        "external vendors",
        "application owners",
        "vendor risk",
        "third-party risk",
        "third party risk",
        "stakeholders",
        "coordinate cross-functionally",
        "cross-functionally",
    ),
    (
        "Change management",
        "change request",
        "change requests",
        "production change windows",
        "validation steps",
        "rollback steps",
    ),
    (
        "Containerization",
        "containers",
        "container orchestration",
        "container orchestration platforms",
    ),
    ("Non-relational databases", "non relational databases", "NoSQL", "NoSQL databases"),
    (
        "Networking",
        "network infrastructure",
        "TCP/IP",
        "network troubleshooting",
        "networking fundamentals",
        "network operations",
    ),
    (
        "Scripting",
        "shell scripting",
        "scripting skills",
        "automation scripts",
        "programming language",
        "scripting language",
    ),
    (
        "Databricks administration",
        "Databricks environments",
        "Databricks environment",
        "Azure Databricks",
        "Databricks workspaces",
        "Databricks platform",
    ),
    (
        "Information security",
        "cybersecurity",
        "infosec",
        "information security",
        "security or healthcare field",
        "security experience",
        "security controls",
    ),
    (
        "Security compliance",
        "compliance",
        "security audit",
        "audit readiness",
        "compliance qualifications",
        "compliance requirements",
        "security compliance",
    ),
)
_TERMS = {
    alias.casefold(): entry[0]
    for entry in (*TOOLS, *SKILLS, *_ACTIVITIES)
    for alias in entry
    if entry[0] not in {"Artificial intelligence", "Go", "Automation"}
}
_TERMS.update(
    {
        "infrastructure as code": "Infrastructure as code",
        "iac": "Infrastructure as code",
        "ci/cd pipelines": "CI/CD",
        "continual integration": "CI/CD",
        "entra admin center": "Microsoft Entra ID",
        "entra": "Microsoft Entra ID",
        "azure government": "Azure Government",
        "security analyst": "Information security",
        "gitlab ci/cd": "GitLab CI",
    }
)
_TERM_RE = re.compile(
    r"(?<![\w])(?:"
    + "|".join(map(re.escape, sorted(_TERMS, key=len, reverse=True)))
    + r")(?![\w])",
    re.I,
)
_RELATED = {
    "Active Directory": {"Microsoft Entra ID", "Access management"},
    "Authentication": {"Single sign-on", "Access management"},
    "Azure Government": {"Azure"},
    "Access management": {"Access reviews", "Single sign-on", "AWS IAM"},
    "Access reviews": {"Access management"},
    "Bash": {"Scripting", "Python", "Linux"},
    "Change management": {"CI/CD", "Technical documentation", "Vendor coordination"},
    "CI/CD": {"GitHub Actions", "GitLab CI", "Jenkins"},
    "CloudFormation": {"Infrastructure as code", "Terraform"},
    "Containerization": {"Docker", "Kubernetes"},
    "Databricks administration": {"Databricks"},
    "Git": {"GitHub Actions", "GitLab", "GitLab CI"},
    "Incident response": {"Monitoring and logging"},
    "Infrastructure as code": {"Terraform", "CloudFormation", "Ansible"},
    "Information security": {"Security compliance", "Incident response", "Access management"},
    "Kubernetes": {"Docker", "Containerization"},
    "Linux": {"Bash"},
    "Microsoft Entra ID": {"Azure", "Access management", "Single sign-on"},
    "Monitoring and logging": {"Datadog", "SIEM", "Splunk", "Incident response"},
    "Networking": {"Network security", "Firewalls", "AWS"},
    "Non-relational databases": {"MongoDB", "Redis"},
    "PowerShell": {"Scripting", "Python"},
    "SailPoint": {"Access management", "Identity governance"},
    "SCIM": {"Access management", "Single sign-on"},
    "Scripting": {"Python", "Bash", "PowerShell"},
    "Security compliance": {"SOC 2", "ISO 27001", "Audit evidence", "Internal audit"},
    "ServiceNow": {"Jira", "Change management"},
    "Single sign-on": {"Authentication", "Access management"},
    "Terraform": {"Infrastructure as code", "CloudFormation"},
}
_CREDENTIALS = re.compile(
    r"(?<!\w)(?:Security\+|Network\+|CySA\+|CCNA|SSCP|CISSP|CCSP|CISM|CISA|CRISC|"
    r"OSCP|CEH|GSEC|GCIA|GCIH|PMP|CKA|CKAD)(?!\w)",
    re.I,
)
_MAY_OBTAIN = re.compile(
    r"\b(?:able to obtain|ability to obtain|willing\w* to obtain|after hire|within [^.]{0,35} of hire)\b",
    re.I,
)
_CERT_SIGNAL = re.compile(
    r"\b(?:certifications?|certified|must hold|must possess|required)\b", re.I
)
_EXAMPLE = re.compile(r"\b(?:e\.g\.|such as|(?:languages?|tools?) like|(?:one|any) of)\s*", re.I)
_NEGATIVE_EVIDENCE = re.compile(
    r"\b(?:no experience|no hands-on|never used|without experience|not familiar|plan to learn)\b",
    re.I,
)
_TITLE_TOOLS = frozenset(entry[0] for entry in TOOLS) | {"Databricks administration"}
_REQUIRED_WEIGHTS = {"required": 3, "duties": 2, "other": 1}


def _terms(text):
    return {_TERMS[m[0].casefold()] for m in _TERM_RE.finditer(text)}


@lru_cache(maxsize=12)
def _experience_terms(skills, facts):
    individual = set().union(*map(_terms, skills))
    performed = set().union(
        *(_terms(fact) for fact in facts if not _NEGATIVE_EVIDENCE.search(fact))
    )
    return individual, performed


def _profile_evidence(profile):
    roles = profile.get("experience") or []
    facts = tuple(
        str(fact.get("text") or "") if isinstance(fact, dict) else str(fact)
        for role in roles
        if isinstance(role, dict)
        for fact in (role.get("facts") or role.get("bullets") or [])
    )
    skills = tuple(str(s) for s in (profile.get("skills") or []))
    return _experience_terms(skills, facts)


def _term_matches(line):
    """Group illustrative technologies or named alternatives as one requirement."""
    groups = []
    start = 0
    for parens in _OPTIONAL_PARENTHESIS.finditer(line):
        groups.extend(_term_matches(line[start : parens.start()]))
        if members := _terms(parens[1]):
            groups.append(frozenset(members))
        start = parens.end()
    if start:
        return [*groups, *_term_matches(line[start:])]
    if example := _EXAMPLE.search(line):
        before = _term_matches(line[: example.start()])
        members = _terms(line[example.end() :])
        if members:
            before.append(frozenset(members))
        return before
    parts = list(_TERM_RE.finditer(line))
    for i, match in enumerate(parts):
        term = _TERMS[match[0].casefold()]
        preceding = line[parts[i - 1].end() : match.start()] if i else ""
        if groups and re.fullmatch(r"\s*(?:,\s*)?or\s*", preceding, re.I):
            groups[-1] |= {term}
        else:
            groups.append(frozenset({term}))
    return groups


def _requirements(lines, title):
    weights = {}
    preferred = set()
    has_sections = any(section in {"required", "duties"} for section, _ in lines)
    for section, raw in lines:
        text = _minimum_text(raw)
        if section == "preferred" or _PREFERRED.search(text):
            preferred.update(_terms(raw))
            continue
        if (
            has_sections
            and section == "other"
            and not re.search(r"\b(?:must|minimum|required)\b", text, re.I)
        ):
            continue
        for group in _term_matches(text):
            # Once a technology is a standalone requirement, listing it
            # again in a collection of examples cannot award extra credit.
            weights[group] = max(weights.get(group, 0), _REQUIRED_WEIGHTS[section])
    specialty = _terms(title) & _TITLE_TOOLS
    for term in specialty:
        weights[frozenset({term})] = 4
    singletons = {next(iter(group)) for group in weights if len(group) == 1}
    for group in list(weights):
        if len(group) > 1 and any(
            weights.get(frozenset({term}), 0) >= weights[group] for term in group & singletons
        ):
            del weights[group]
    return weights, preferred, specialty


def _credential_gaps(lines, profile_level, certifications):
    missing_certificates = []
    missing_degree = 0
    recorded = {m[0].casefold() for m in _CREDENTIALS.finditer(" ".join(map(str, certifications)))}
    for section, raw in lines:
        text = _minimum_text(raw)
        if section == "preferred" or _PREFERRED.search(text):
            continue
        hard = section == "required" or re.search(r"\b(?:must|required|minimum)\b", text, re.I)
        if not hard:
            continue
        if _DEGREE.search(text) and not _EQUIVALENT_DEGREE.search(text):
            level = min(
                (degree_level(option) for option in _ALTERNATIVE.split(text)),
                default=0,
            )
            if profile_level < level:
                missing_degree = max(missing_degree, level)
        if _MAY_OBTAIN.search(text) or not _CERT_SIGNAL.search(text):
            continue
        names = sorted({m[0] for m in _CREDENTIALS.finditer(text)}, key=str.casefold)
        if names and not ({name.casefold() for name in names} & recorded):
            missing_certificates.append(" or ".join(names))
    return missing_degree, list(dict.fromkeys(missing_certificates))


def _technical_years_to_verify(lines, evidence):
    missing = {}
    for section, raw in lines:
        if section == "preferred":
            continue
        text = _minimum_text(raw)
        if _PREFERRED.search(text):
            continue
        for years in _YEARS_RE.finditer(text):
            suffix = text[years.end() :]
            if not (start := _TECH_TENURE.match(suffix)):
                continue
            if not (tool := _TERM_RE.match(suffix, start.end())):
                continue
            term = _TERMS[tool[0].casefold()]
            continuation = suffix[tool.end() :]
            if (
                term in _TITLE_TOOLS
                and term not in evidence
                and not re.match(r"\s*(?:[,/]|\bor\b)", continuation, re.I)
            ):
                missing[term] = years[0].strip()
    return missing


def match_requirements(job, profile, *, title_points, senior, career_years):
    title = str(job.get("title") or "")
    lines = posting_lines(str(job.get("description") or ""))
    level = education_level(profile)
    years = minimum_years(lines, level)
    weights, preferred, specialty = _requirements(lines, title)
    skills, work = _profile_evidence(profile)
    evidence = skills | work

    def strength(term):
        if term in work:
            return 1.0
        if term in skills:
            return 0.85
        near = _RELATED.get(term, set())
        return 0.63 if near & work else 0.48 if near & skills else 0.0

    matched = defaultdict(float)
    earned = 0.0
    for terms, weight in weights.items():
        value, term = max((strength(term), term) for term in terms)
        matched[term] = max(matched[term], weight)
        earned += value * weight
    coverage = earned / sum(weights.values()) if weights else 0.0
    breadth = min(sum(strength(term) for term in matched) / 6, 1)
    preferred_bonus = min(3, sum(strength(term) >= 0.85 for term in preferred - matched.keys()))
    fit = round(
        title_points
        + (9 if senior else 16)
        + 51 * (coverage * 0.78 + breadth * 0.22)
        + preferred_bonus
    )

    limits = []
    if years is not None:
        if career_years is None:
            limits.append(
                f"The posting asks for {years:g}+ years. The saved employment dates are incomplete."
            )
            if years >= 5:
                # Unverified experience carries more uncertainty as the minimum rises.
                fit = min(fit, max(50, round(79 - 3 * (years - 5))))
        elif years > career_years:
            gap = years - career_years
            fit = min(fit, max(30, round(79 - 8 * gap)))
            limits.append(
                f"The applicable minimum is {years:g}+ years. The saved career history spans at most "
                f"about {career_years:.1f} years."
            )
    elif senior and career_years is not None and career_years < 4:
        fit -= 4
        limits.append(
            "The posting is for a senior role and does not give a minimum number of years."
        )
    degree, certificates = _credential_gaps(lines, level, profile.get("certifications") or [])
    if degree:
        fit = min(fit, 72)
        label = ["", "associate", "bachelor's", "master's", "doctoral"][degree]
        limits.append(
            f"The posting requires a {label} degree. The saved education does not verify it."
        )
    if certificates:
        fit = min(fit, 74)
        limits.append("Required certification to verify: " + "; ".join(certificates[:3]) + ".")
    for term, tenure in _technical_years_to_verify(lines, evidence).items():
        fit = min(fit, 79)
        limits.append(
            f"The posting requires {tenure} with {term}. The saved profile has no direct evidence for it."
        )
    missing_specialty = sorted(term for term in specialty if strength(term) < 0.85)
    if missing_specialty:
        fit = min(fit, 69)
        limits.append(
            "No direct evidence for the specialty in the job title: "
            + ", ".join(missing_specialty)
            + "."
        )
    if job.get("description_missing") or len(str(job.get("description") or "").strip()) < 80:
        fit = min(fit, 79)
        limits.append(
            "The saved posting does not contain enough detail to verify the requirements."
        )

    order = sorted(matched, key=lambda term: (-matched[term], -strength(term), term.casefold()))
    return max(0, min(100, fit)), {
        "minimum_years": years,
        "documented_years": round(career_years, 1) if career_years is not None else None,
        "supported": [term for term in order if strength(term) >= 0.85][:6],
        "transferable": [term for term in order if 0 < strength(term) < 0.85][:5],
        "unverified": [term for term in order if matched[term] >= 2 and strength(term) == 0][:6],
        "limits": limits,
    }
