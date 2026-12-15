"""Deterministic, source-quoted requirements for the explicit quick workflow.

Groups describe work rather than occupations: no employer or title selects a
workflow. Eligibility stays visible but is never an accomplishment priority.
The professional analyzer deliberately does not import this module by default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .planning import _credential_matches, keyword_matches
from .requirement_extraction import meaningful_requirement, word_stems


@dataclass(frozen=True)
class WorkGroup:
    label: str
    pattern: str
    direct: str
    transferable: str = ""
    category: str = "responsibility"


# Reusable task families. Unknown occupations retain whole source clauses;
# this vocabulary improves grouping, rather than acting as a title classifier.
_GROUPS = (
    WorkGroup(
        "Guest experience and customer service",
        r"\b(?:welcom\w* (?:guests|customers)|(?:guests?|customers?).*(?:bookings|reservations|questions|service|procedures|waivers|policies)|customer service|hospitality)\b",
        r"\b(?:guests?|customers?)\b.*\b(?:welcom\w*|book\w*|questions|serv\w*|assist\w*)\b|\bwelcom\w* (?:guests|customers)\b",
    ),
    WorkGroup(
        "Membership sales and customer follow-up",
        r"\b(?:memberships?|sales|promotions?|follow.up calls|retention|repeat visits)\b",
        r"\b(?:memberships?|sales|retention|follow.up calls)\b",
    ),
    WorkGroup(
        "Equipment maintenance and troubleshooting",
        r"\b(?:maintenan\w*|troubleshoot\w*|calibrat\w*|repair\w*)\b.*\b(?:equipment|mechanical|hardware|tubs|filters|plumb\w*|fixtures|fittings|drywall)\b|\b(?:equipment|plumb\w*|fixtures|cold plunge)\b.*\b(?:maintenan\w*|repair\w*|draining|refilling)\b",
        r"\b(?:equipment|mechanical|hardware|tubs|filters|plumb\w*|fixtures|fittings|drywall)\b.*\b(?:maint\w*|troubleshoot\w*|repair\w*|calibrat\w*)\b|\b(?:maint\w*|troubleshoot\w*|repair\w*|calibrat\w*)\b.*\b(?:equipment|mechanical|hardware|tubs|filters|plumb\w*|fixtures|fittings|drywall)\b",
        r"\b(?:electrical|telecommunications|wiring)\b.*\b(?:troubleshoot\w*|repair\w*|maint\w*)\b|\b(?:troubleshoot\w*|repair\w*)\b.*\b(?:electrical|telecommunications|wiring)\b",
    ),
    WorkGroup(
        "Cleaning, sanitation and room resets",
        r"\b(?:clean\w*|saniti\w*|laundry|towels|room resets?|restock supplies|dishwash\w*)\b|\b(?:wash|rinse|dry|stack)\w*\b.*\b(?:dishes|utensils|plates)\b",
        r"\b(?:saniti\w*|laundry|towels|room resets?|dishwash\w*)\b|\b(?:clean\w*|wash\w*|rins\w*|sweep\w*|mop\w*)\b.*\b(?:dishes|utensils|plates|kitchen|rooms?|work areas?|surfaces|bathrooms?|floors?|suites|equipment|tubs|filters|tables|counters)\b",
    ),
    WorkGroup(
        "Communication and issue resolution",
        r"\b(?:communicat\w*|interpersonal|concerns|resolv\w*|escalat\w*)\b",
        r"\b(?:guests?|customers?)\b.*\b(?:concerns|complaints?|inquiries)\b|\b(?:concerns|complaints?|inquiries)\b.*\b(?:guests?|customers?)\b",
        r"\b(?:communicat\w*|escalat\w*|document\w*|record(?:ed|ing)?|investigat\w*|triage)\b.*\b(?:customers?|clients?|management|stakeholders?|findings|incidents?)\b",
    ),
    WorkGroup(
        "Independent operations and closing procedures",
        r"\b(?:independen\w*|closing (?:responsibilities|checklists)|operating procedures|studio operations)\b",
        r"\b(?:closing|operating procedures)\b",
        r"\b(?:independen\w*|overnight|shift handover|shift responsibilities|checklists)\b",
    ),
    WorkGroup(
        "Organization, reliability and attention to detail",
        r"\b(?:reliable|reliability|punctual|dependable|detail.oriented|attention to detail|organization|prioriti[sz]\w*|teamwork|organized|proactive|positive attitude|team.first)\b",
        r"\b(?:organized|accuracy|accurate|checklists|punctual|reliable)\b",
        r"\b(?:document\w*|investigat\w*|record(?:s|ed|ing)?|scheduled shifts|audits?|evidence)\b",
        "attribute",
    ),
    WorkGroup(
        "Records, documentation and administration",
        r"\b(?:invoices?|record(?:s|ed|ing)?|document\w*|billing|data entry)\b",
        r"\b(?:invoices?|record(?:s|ed|ing)?|document\w*|billing|data entry)\b",
    ),
    WorkGroup(
        "Appointments and scheduling",
        r"\b(?:coordinate|manage|schedule)\w*\b.*\b(?:appointments|reservations|office schedules)\b",
        r"\b(?:appointments|reservations|office schedules)\b",
    ),
    WorkGroup(
        "Inventory and merchandise handling",
        r"\b(?:inventory|merchandise|restock|stocking)\b",
        r"\b(?:inventory|merchandise|restock|stocking)\b",
    ),
    WorkGroup(
        "Order picking and packing",
        r"\b(?:pick|pack|ship|fulfill)\w*\b.*\b(?:orders|packages|shipments)\b",
        r"\b(?:pick|pack|ship|fulfill)\w*\b.*\b(?:orders|packages|shipments)\b",
    ),
    WorkGroup(
        "Safe equipment operation",
        r"\b(?:operat\w*|use)\b.*\b(?:pallet jacks?|forklifts?|machinery)\b|\bfollow safety procedures\b",
        r"\b(?:pallet jacks?|forklifts?|machinery|safety procedures)\b",
    ),
)

_HEADINGS = re.compile(
    r"^(?:full job description|(?:key )?responsibilities|duties|tasks|qualifications|"
    r"required skills|physical requirements|schedule\s*&?\s*availability|"
    r"what you(?:'|’)ll do|your contribution|daily work|about you|applicants must|"
    r"guest experience\s*&\s*customer service|sales\s*&\s*membership growth|"
    r"studio cleaning\s*&\s*maintenance)$",
    re.I,
)
_TASK = re.compile(
    r"^(?:(?:you will|you'll|must|ability to|be willing to|comfortable|willing to)\s+)?"
    r"(?:welcome|assist|help|educate|ensure|address|engage|complete|support|clean|"
    r"maintain|perform|restock|follow|process|coordinate|repair|inspect|replace|"
    r"paint|pick|pack|operate|manage|resolve|communicate|troubleshoot|document|"
    r"answer|calibrate|use|build|analyze|configure|develop|monitor|provide|prepare|keep|handle|"
    r"organize|track|reconcile|train|test|audit|design|implement|review|wash|rinse|"
    r"dry|sort|stack|load|unload|clear|remove|sweep|mop|dispose|store)\w*\b",
    re.I,
)
_QUALIFICATION = re.compile(
    r"^(?:strong|previous|prior|experience|proficiency|knowledge|"
    r"comfortable|reliable|reliability|attention to detail|teamwork|organization|detail.oriented|organized|positive attitude|"
    r"willing to|be comfortable|be dependable|proactively)\b",
    re.I,
)
_NAMED = re.compile(
    r"\b(?:AWS|Terraform|SIEM|IAM|Python|Kubernetes|SAP|CRM|SQL|Excel|"
    r"Azure|GCP|Linux|Windows|PowerShell|JavaScript|QuickBooks|Salesforce|"
    r"POS|CPR|HVAC|BLS)\b"
)
_ELIGIBILITY = {"physical", "schedule", "location", "legal"}


def _source_passages(job):
    """Preserve original substrings, including punctuation, for display quotes."""
    section = ""
    for line in job.splitlines():
        line = re.sub(r"^\s*(?:#+\s*|[•*\-]\s+)", "", line).strip()
        if not line:
            continue
        inline = re.match(
            r"^(?:responsibilities|duties|tasks|qualifications|required skills|"
            r"what you(?:'|’)ll do)\s*:\s*",
            line,
            re.I,
        )
        if inline:
            section = "skills" if re.match(r"required skills", line, re.I) else ""
            line = line[inline.end() :]
        heading = line.strip(" :")
        qualification_heading = re.fullmatch(
            r"(required|minimum|preferred|desired)\s+(?:qualifications|skills|experience)|requirements|nice to have",
            heading,
            re.I,
        )
        if qualification_heading:
            section = (
                "skills"
                if heading.lower() == "required skills"
                else "preferred"
                if re.search(r"preferred|desired|nice", heading, re.I)
                else "required"
            )
            continue
        if _HEADINGS.fullmatch(heading) or re.fullmatch(
            r"[&\s]*availability", heading, re.I
        ):
            section = (
                "physical"
                if "physical" in heading.lower()
                else "schedule"
                if "availability" in heading.lower()
                else "skills"
                if heading.lower() == "required skills"
                else ""
            )
            continue
        if re.match(r"^(?:about |why join|benefits|compensation)", heading, re.I):
            section = "marketing"
            continue
        # Work statements remain recognizable if a copied advert loses headings.
        for sentence in re.split(r"(?<=[.!?;])\s+", line):
            if sentence and not _HEADINGS.fullmatch(sentence.strip(" :")):
                yield sentence, section


def _eligibility(quote, section):
    text = quote.lower()
    if re.search(
        r"accommodation|essential functions|equal opportunity|legally authorized|right to work",
        text,
    ):
        return "legal", "Legal and accommodation requirements"
    if re.search(
        r"(?:both|all|multiple) .*(?:locations|sites)|(?:work|travel|commute|report) (?:at|to) .*(?:locations|sites)|^locations:|^work location:|\bon.site\b|\bin.person\b",
        text,
    ):
        return "location", "Work location requirements"
    if re.search(
        r"\b(?:lift|carry|pounds|standing|walking|bending|kneeling|squatting|reaching|warm or humid|regular movement)\b",
        text,
    ):
        return "physical", "Physical demands"
    if re.search(
        r"availability|(?:evening|weekend|weekday|closing|saturday|sunday|night).*(?:shifts?|required|\d)|^schedule:",
        text,
    ):
        return "schedule", "Schedule and availability"
    if section == "schedule" and re.search(
        r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|shifts?|hours?)\b|\d\s*(?:a\.?m\.?|p\.?m\.?)",
        text,
    ):
        return "schedule", "Schedule and availability"
    if section == "physical":
        return "physical", "Physical demands"
    return None


def _classification(profile, label, group, category, quotes):
    from .requirement_extraction import qualified_subject

    confirmed = [
        e
        for e in profile.evidence().values()
        if e.confirmed and not qualified_subject(e.text)
    ]
    unconfirmed = [
        e
        for e in profile.evidence().values()
        if not e.confirmed or qualified_subject(e.text)
    ]
    if category in _ELIGIBILITY:
        return (
            "confirmation",
            [],
            [],
            "Applicant confirmation is required; work history does not establish eligibility.",
        )
    if category in {"credential", "education"}:
        source = (
            [profile.certifications]
            if category == "credential"
            else [f"{e.degree} {e.detail}" for e in profile.education]
        )
        qualification = re.sub(
            r"\b(?:required|preferred|mandatory|must have)\b", "", label, flags=re.I
        ).strip(" .")
        hits = [s for s in source if _credential_matches(s, qualification)]
        return (
            (
                "direct",
                [],
                hits,
                "The source profile explicitly lists this qualification.",
            )
            if hits
            else (
                "missing",
                [],
                [],
                "No matching qualification is recorded in the source profile.",
            )
        )
    exact_skills = [
        s
        for s in profile.skills
        if keyword_matches(s, label) or (group and re.search(group.direct, s, re.I))
    ]
    if group:
        direct = [e.id for e in confirmed if re.search(group.direct, e.text, re.I)]
        related = [
            e.id
            for e in confirmed
            if group.transferable and re.search(group.transferable, e.text, re.I)
        ]
    else:
        direct = [e.id for e in confirmed if keyword_matches(e.text, label)]
        target = word_stems(" ".join(quotes))
        related = [e.id for e in confirmed if len(target & word_stems(e.text)) >= 3]
    if direct or exact_skills:
        return (
            "direct",
            direct,
            exact_skills,
            "The source explicitly demonstrates this work or lists the named skill; see the linked source evidence.",
        )
    if related:
        return (
            "transferable",
            related,
            [],
            "The linked source demonstrates adjacent work. It supports transferability, not direct experience in the target setting.",
        )
    if any(
        keyword_matches(e.text, label)
        or (group and re.search(group.direct, e.text, re.I))
        for e in unconfirmed
    ):
        return (
            "confirmation",
            [],
            [],
            "Potential source evidence is unconfirmed; verify it before using the claim.",
        )
    return (
        "missing",
        [],
        [],
        "No direct or sufficiently specific transferable source evidence was found.",
    )


def analyze_quick(profile, job, keywords=()):
    """Return compatible requirement rows plus categories and honest evidence.

    ``evidence`` retains exact/related/missing for older consumers. The richer
    ``evidence_classification`` distinguishes confirmation from missing facts.
    Only quotes present in the posting can introduce a requirement, including
    user-supplied priorities. No model call or occupation classification occurs.
    """
    grouped = {}

    def add(label, category, quote, group=None, required=False, preferred=False):
        key = category, label
        row = grouped.setdefault(
            key,
            {
                "label": label,
                "category": category,
                "quotes": [],
                "group": group,
                "required": False,
                "preferred": False,
            },
        )
        if quote not in row["quotes"]:
            row["quotes"].append(quote)
        row["required"] |= required
        row["preferred"] |= preferred

    for quote, section in _source_passages(job):
        text = quote.lower()
        if not meaningful_requirement(quote):
            continue
        if re.match(
            r"^(?:pay|salary|job type|competitive|opportunit|supportive|apply today)",
            text,
        ):
            continue
        eligibility = _eligibility(quote, section)
        if eligibility:
            add(eligibility[1], eligibility[0], quote)
            # A combined availability/location sentence establishes both.
            if eligibility[0] == "location" and re.search(
                r"evening|weekend|shifts", text
            ):
                add("Schedule and availability", "schedule", quote)
            continue
        if section == "marketing" and not _TASK.match(quote):
            continue
        if re.match(r"^(?:we(?:'re| are)|our |this is |if you )", text):
            continue
        preferred = section == "preferred" or bool(
            re.search(r"\b(?:preferred|desirable|nice.to.have|a plus)\b", text)
        )
        required = not preferred and (
            section in {"required", "skills"}
            or bool(re.search(r"\b(?:must|required|mandatory|essential)\b", text))
        )
        named = list(dict.fromkeys(_NAMED.findall(quote)))
        if section == "skills":
            # Explicit skill lists can name unfamiliar technologies. Preserve
            # the entire short name, including C++, R, Go, and punctuation.
            parts = re.split(r",|;|\s+(?:and|or)\s+", quote.rstrip(" ."))
            for part in parts:
                name = re.sub(
                    r"\s+(?:required|preferred)$", "", part.strip(), flags=re.I
                )
                if re.fullmatch(r"[A-Za-z][\w+#./-]{0,30}", name) and name not in named:
                    named.append(name)
        if re.search(r"\b(?:degree|diploma|bachelor|master's|education)\b", text):
            add(
                quote.strip(" ."),
                "education",
                quote,
                required=required,
                preferred=preferred,
            )
            continue
        if re.search(r"\b(?:certification|certified|license|licensed)\b", text):
            add(
                quote.strip(" ."),
                "credential",
                quote,
                required=required,
                preferred=preferred,
            )
            continue
        if not (_TASK.match(quote) or _QUALIFICATION.match(quote) or named):
            continue
        matches = [g for g in _GROUPS if re.search(g.pattern, quote, re.I)]
        # A physical maintenance task and a sanitation task are different work;
        # don't collapse repair experience into cleaning merely due to 'tubs'.
        if any(g.label.startswith("Equipment") for g in matches):
            matches = [g for g in matches if not g.label.startswith("Cleaning")]
        if re.search(r"\b(?:supplies|towels)\b", text) and not re.search(
            r"\b(?:inventory|merchandise)\b", text
        ):
            matches = [g for g in matches if not g.label.startswith("Inventory")]
        # Customer questions belong to service; only explicit communication or
        # concern resolution warrants the additional communication family.
        for group in matches:
            add(
                group.label,
                "preferred" if preferred else group.category,
                quote,
                group,
                required,
            )
        for name in named:
            add(name, "preferred" if preferred else "tool", quote, required=required)
        if (
            not matches
            and not named
            and (
                _TASK.match(quote)
                or re.match(r"^(?:strong|experience|proficien|knowledge)", text)
            )
        ):
            # Keep a whole, independently understandable requirement. Do not
            # take a fixed word count prefix that can end in an unfinished verb.
            label = quote.strip(" .;:")
            fragment = re.search(
                r"\b(?:and|or|with|to|for|a|an|the)$|"
                r"\b(?:a|an|the)\s+(?:friendly|professional|positive|clean|welcoming|active)$",
                label,
                re.I,
            )
            if len(label) <= 100 and not fragment:
                add(
                    label,
                    "preferred" if preferred else "capability",
                    quote,
                    required=required,
                )

    rows = []
    for item in grouped.values():
        label, category, quotes = item["label"], item["category"], item["quotes"]
        status, ids, skills, explanation = _classification(
            profile, label, item["group"], category, quotes
        )
        preferred = item["preferred"] or category == "preferred"
        priority = category not in _ELIGIBILITY | {
            "education",
            "credential",
            "preferred",
        }
        rationale = (
            "Preferred experience; not mandatory."
            if preferred
            else "Applicant eligibility; confirm separately from resume content."
            if category in _ELIGIBILITY
            else "Explicitly required by the posting."
            if item["required"]
            else "Responsibility or capability stated in the posting."
        )
        if any(
            keyword_matches(label, word)
            or any(keyword_matches(q, word) for q in quotes)
            for word in keywords
        ):
            rationale += " User requested priority."
        rows.append(
            {
                "term": label,
                "terms": [label],
                "weight": 5 if priority else 2,
                "required": item["required"],
                "kind": "credential"
                if category in {"credential", "education"}
                else "tool"
                if category == "tool"
                else "strength"
                if category == "attribute"
                else "skill",
                "rationale": rationale,
                "category": category,
                "resume_priority": priority,
                "preferred": preferred,
                "source_quote": quotes[0],
                "source_quotes": quotes,
                "posting_quote": quotes[0],
                "evidence": {"direct": "exact", "transferable": "related"}.get(
                    status, "missing"
                ),
                "evidence_classification": status,
                "evidence_explanation": explanation,
                "evidence_ids": ids,
                "exact_skills": skills,
                "related_skills": [],
                "exact_education": skills if category == "education" else [],
                "role_matches": [],
                "exact_certifications": skills if category == "credential" else [],
            }
        )
    return sorted(
        rows, key=lambda r: (not r["resume_priority"], r["category"] == "legal")
    )
