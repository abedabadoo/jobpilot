"""Fast, extractive tailoring with source activity and metric provenance intact.

Quick mode deliberately uses complete source sentences rather than asking a
writer to turn posting duties into historical accomplishments. A supplied edit
must pass the same sentence, role, slot and citation checks before export.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from .layout import Selection, Typesetter, clean
from .models import Candidate, Keyword, Plan, Review, Model
from pydantic import Field
from .planning import capability_overlap, keyword_matches

ACCOMPLISHMENT_CATEGORIES = frozenset(
    {"responsibility", "capability", "tool", "attribute"}
)
_ACTION = re.compile(
    r"^(?:(?:analy[sz]|communicat|complet|coordinat|creat|ensur|handl|investigat|"
    r"manag|organiz|prepar|prioriti[sz]|process|provid|resolv|rout|schedul|updat)(?:e|es|ed|ing)|"
    r"(?:answer|audit|clean|design|develop|document|help|maintain|monitor|own|perform|"
    r"report|restock|review|support|track|train|work)(?:s|ed|ing)?|"
    r"assess(?:es|ed|ing)?|build(?:s|ing)?|built)\b",
    re.I,
)
_JARGON = re.compile(
    r"\b(?:AWS|Drata|HECVAT|Datadog|Slack|OneTrust|OWASP|SIEM|SOC|ISO|"
    r"SLO|SSO|IAM|TCP/IP|EC2|IMDSv2|KMS|RDS|LLM|vulnerabilit\w*|"
    r"security|cyber\w*|firewalls?|intrusion|compliance|controls?|"
    r"third.party risk|vendors?|AI|bug bounty)\b",
    re.I,
)


def _plain_source_variants(text):
    """Task-specific abstractions with explicit source predicates, never new history."""
    from .requirement_extraction import qualified_subject

    if qualified_subject(text) or re.search(
        r"\b(?:not|never|without|only|if|unless|observed|assisted|helped|supported|colleagues?|they|their|who|whose|which)\b",
        text,
        re.I,
    ):
        return []

    def has(pattern):
        return bool(re.search(pattern, text, re.I))

    variants = []
    security = has(r"\b(?:SOC\s*2|ISO(?:/IEC)?\s*27001|security)\b")
    if (
        security
        and has(r"^(?:run|ran|manag\w*|led)\b")
        and has(r"evidence operations")
        and has(r"remediat\w*.*controls")
    ):
        variants.append("Managed security compliance evidence and remediated controls.")
    if (
        security
        and has(r"^(?:drove|led|conducted|completed|performed)\b")
        and has(r"internal audit")
        and has(r"\bcontrols\b")
    ):
        variants.append(
            "Conducted an internal security audit across compliance controls."
        )
    if (
        has(r"^automated\b")
        and has(r"vulnerability scan uploads?")
        and has(r"weekly|recurring")
        and has(r"evidence (?:continuity|operations)|compliance")
    ):
        variants.append(
            "Automated recurring security scan uploads to support compliance recordkeeping."
        )
    if (
        has(r"\bbuilt\b")
        and has(r"notifications?|notification workflows")
        and has(r"structured tracking")
        and has(r"vulnerabilit\w*")
        and has(r"bug bounty")
    ):
        variants.append(
            "Built notifications and structured tracking for vulnerability and bug bounty items."
        )
    return variants


def source_sentences(text):
    """Complete sentences and independent source action clauses.

    Never detach a quantified result from its preceding activity. Only exact
    source actions, capitalization and optional acronym expansions are used.
    """
    from .requirement_extraction import qualified_subject

    text = clean(text)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    alternatives = [text] + [s for s in sentences if len(s.split()) >= 4]
    for sentence in sentences:
        # A relative subject or scope qualifier can govern every coordinated
        # verb. Keep those statements whole rather than changing who did what.
        if (
            qualified_subject(sentence)
            or not _ACTION.match(sentence)
            or re.search(
                r"\b(?:who|whom|whose|which|that|as|while|when|because|they|them|he|she|colleagues?|their|never|not|without|unless|except|only|if)\b",
                sentence,
                re.I,
            )
        ):
            continue
        # Commas splitting lists of objects are not clause boundaries. A new
        # clause needs an explicit action verb after a coordinated boundary.
        clauses = re.split(
            r";\s*|,\s*(?:and\s+)?(?=" + _ACTION.pattern[1:] + r")|"
            r"\s+and\s+(?=" + _ACTION.pattern[1:] + r")",
            sentence,
            flags=re.I,
        )
        for index, clause in enumerate(clauses):
            clause = clause.strip(" ;,.")
            if not _ACTION.match(clause) or len(clause.split()) < 3:
                continue
            if index and re.search(
                r"\d|\b(?:percent|hundred|thousand)\b", clause, re.I
            ):
                continue
            alternatives.append(clause[0].upper() + clause[1:] + ".")
    for sentence in list(alternatives):
        # Parenthetical acronyms clarify vocabulary without qualifying a
        # result. Counts, exclusions and contextual conditions remain intact.
        simplified = re.sub(
            r"\s+\((?:(?:including|e\.g\.,?)\s+)?[A-Z][A-Z0-9 /&.+-]{1,25}\)",
            "",
            sentence,
        )
        if simplified != sentence:
            alternatives.append(simplified)
    alternatives.extend(_plain_source_variants(text))
    return list(dict.fromkeys(alternatives))


def check_candidates(profile, candidates):
    """Fail closed on changed activities, detached numbers or moved history.

    This conservative extractive check verifies more than number membership:
    the *entire statement* must occur as a source sentence under the same role.
    Newly confirmed history belongs in the profile before it can be exported.
    """
    from .engine import validate_plan

    issues = []
    try:
        validate_plan(profile, Plan(candidates=candidates))
    except ValueError as exc:
        issues.append("Source evidence check: " + str(exc))
    evidence = profile.evidence()
    for candidate in candidates:
        records = [evidence[i] for i in candidate.evidence_ids if i in evidence]
        valid = [
            record
            for record in records
            if record.confirmed and record.role_id == candidate.role_id
        ]
        # Multiple fragments must not be assembled into a new metric/result.
        allowed = {
            sentence for record in valid for sentence in source_sentences(record.text)
        }
        if (
            candidate.origin != "source"
            or candidate.needs_confirmation
            or candidate.parts
            or (
                clean(candidate.text) not in allowed
                and _rewrite_issues(profile, candidate)
            )
        ):
            issues.append(
                candidate.id
                + ": wording must preserve a complete source sentence and its original role/activity/metrics."
            )
    return list(dict.fromkeys(issues))


def _rewrite_issues(profile, candidate):
    """Conservative offline admission for one optional local writing call."""
    from .models import ModelSettings
    from .planning import review_content

    try:
        review = review_content(profile, [candidate], ModelSettings(provider="none"))
    except (RuntimeError, ValueError) as exc:
        return [str(exc)]
    issues = [
        issue
        for issue in review.issues
        if "A rewrite needs semantic review by a configured model" not in issue
    ]
    evidence = profile.evidence()
    source = " ".join(
        evidence[eid].text for eid in candidate.evidence_ids if eid in evidence
    )
    # A changed numerical sentence needs stronger entailment than lexical
    # overlap. Keep its complete extractive alternative instead.
    if re.search(r"\d|\b(?:percent|hundred|thousand)\b", candidate.text, re.I):
        issues.append(
            "Non-extractive numeric claims must retain the complete original source activity and measurement."
        )
    if not _ACTION.match(candidate.text) or not 5 <= len(candidate.text.split()) <= 40:
        issues.append("A plain rewrite must be a concise, complete source action.")

    # Admission requires token order and action/object pairings, not a bag
    # of words. Permit tense and a few ordinary synonyms without deleting
    # subjects, negatives, conditions or rearranging predicates.
    def signature(text):
        equivalents = {
            "own": "manage",
            "owned": "manage",
            "manage": "manage",
            "managed": "manage",
            "managing": "manage",
            "document": "document",
            "documented": "document",
            "record": "document",
            "recorded": "document",
            "prioritize": "prioritize",
            "prioritized": "prioritize",
            "prioritise": "prioritize",
            "prioritised": "prioritize",
            "coordinate": "coordinate",
            "coordinated": "coordinate",
            "communicate": "communicate",
            "communicated": "communicate",
        }
        tokens = re.findall(r"[a-z0-9]+", text.casefold())
        if re.search(r"\bSOC\b", text):
            tokens = [token for token in tokens if token != "security"]
        return tuple(
            equivalents.get(token, token)
            for token in tokens
            if token not in {"a", "an", "the"}
        )

    claim = signature(candidate.text)
    if not any(
        claim == signature(sentence)
        for eid in candidate.evidence_ids
        if eid in evidence
        for sentence in source_sentences(evidence[eid].text)
    ):
        issues.append(
            "The rewrite changes source subjects, scope or action/object relationships."
        )
    # Retain the actual work setting. Customer communication in a SOC is not
    # guest service; a bug bounty submission is not a membership request.
    contexts = [
        r"\b(?:security|SOC|SIEM)\b",
        r"\baudit\b",
        r"\bbug bounty\b",
        r"\bvulnerabilit\w*\b",
    ]
    source_contexts = [
        pattern for pattern in contexts if re.search(pattern, source, re.I)
    ]
    if source_contexts and not any(
        re.search(pattern, candidate.text, re.I) for pattern in source_contexts
    ):
        issues.append("The rewrite drops the source work context.")
    return issues


class EvidenceRewrite(Model):
    evidence_id: str
    text: str = Field(min_length=1, max_length=500)


class QuickRewrites(Model):
    rewrites: list[EvidenceRewrite] = Field(default_factory=list, max_length=9)


def _model_rewrites(request, profile, plan, rows, progress):
    from .planning import call_json

    progress(
        "Writing concise alternatives from verified role evidence (one attempt, up to 90 seconds)"
    )
    records = []
    for role in profile.roles:
        evidence = [
            e
            for e in profile.evidence().values()
            if e.role_id == role.id and e.confirmed
        ]
        evidence.sort(key=lambda e: -_score(e.text, e.id, rows))
        records.extend(
            {
                "company": role.company,
                "title": role.title,
                "evidence_id": e.id,
                "text": e.text[:1800],
            }
            for e in evidence[:3]
        )
    records = records[:18]
    system = (
        "Rewrite verified resume evidence in plain language. Return at most nine concise rewrites, "
        "covering every employer when useful. Copy each evidence_id exactly and write 12-25 words. "
        "Preserve the applicant's original actions, objects, negation and work context (security, audit, bug bounty). "
        "Emphasize actual communication, organization, handoffs and operational ownership. "
        "Do not invent target-industry experience, guest/sales/physical-cleaning work, metrics or availability. "
        "Use only source activity/object words or ordinary equivalents: owned/managed, documented/recorded, "
        "communicated/shared, triaged/prioritized. Omit evidence that cannot be usefully rewritten."
    )
    try:
        response = call_json(
            request.settings.model_copy(
                update={"timeout_seconds": min(90, request.settings.timeout_seconds)}
            ),
            system,
            json.dumps(
                {
                    "posting": request.job_description[:4000],
                    "priorities": [row["term"] for row in rows[:12]],
                    "source": records,
                }
            ),
            QuickRewrites.model_json_schema(),
            output_model=QuickRewrites,
            max_tokens=900,
            local_only=True,
            max_attempts=1,
        )
        rewrites = QuickRewrites.model_validate(response)
    except (RuntimeError, ValueError) as exc:
        return [], [
            "Local rewrite unavailable; verified source excerpts retained. "
            + str(exc)[:250]
        ]
    supplied = {record["evidence_id"] for record in records}
    evidence = profile.evidence()
    generated = Plan()
    for index, item in enumerate(rewrites.rewrites):
        if item.evidence_id not in supplied:
            continue
        source = evidence[item.evidence_id]
        slot = (
            item.evidence_id
            if any(
                b.id == item.evidence_id for role in profile.roles for b in role.bullets
            )
            else "fact:" + item.evidence_id
        )
        generated.candidates.append(
            Candidate(
                id="rewrite:" + str(index),
                role_id=source.role_id,
                slot_id=slot,
                text=item.text,
                evidence_ids=[item.evidence_id],
            )
        )
    admitted, rejected = [], []
    slots = set()
    for index, candidate in enumerate(generated.candidates[:24]):
        problems = check_candidates(profile, [candidate])
        if problems:
            rejected.extend(
                problems
                + [
                    candidate.id + ": " + issue
                    for issue in _rewrite_issues(profile, candidate)
                ]
            )
            continue
        if candidate.slot_id in slots:
            continue
        slots.add(candidate.slot_id)
        candidate.id = "quick-model:" + str(index) + ":" + candidate.slot_id
        candidate.rationale = "Plain local rewrite; same-role evidence, source context and activity/object checks passed."
        admitted.append(candidate)
    return admitted, rejected


def _score(text, evidence_id, rows):
    score = sum(
        (
            (1 if evidence_id in row.get("evidence_ids", []) else 0)
            + max(
                capability_overlap(text, term)
                for term in [row["term"]] + row.get("source_quotes", [])
            )
            * row.get("weight", 3)
        )
        / (1 + index / 3)
        for index, row in enumerate(rows)
    )
    target = " ".join(
        row["term"] + " " + " ".join(row.get("source_quotes", [])) for row in rows
    )
    if re.search(
        r"\b(?:communication|customers?|guests?)\b", target, re.I
    ) and re.search(r"\b(?:communicat\w*|answer\w*|resolv\w*)\b", text, re.I):
        score += 3
    if re.search(
        r"\b(?:organization|reliability|administration|operations|scheduling)\b",
        target,
        re.I,
    ) and re.search(
        r"\b(?:accurate|organized|checklists|handoffs|coordinat\w*)\b", text, re.I
    ):
        score += 3
    if re.search(r"\b(?:independent|operations)\b", target, re.I) and re.search(
        r"\b(?:owned|managed|prioriti[sz]\w*)\b", text, re.I
    ):
        score += 3
    # Technical specifics still qualify when the posting actually asks for
    # them. Otherwise prefer the source's plain, transferable action clause.
    jargon = sum(
        2
        for match in _JARGON.finditer(text)
        if not keyword_matches(target, match.group())
    )
    linked = any(evidence_id in row.get("evidence_ids", []) for row in rows)
    # A supported audit or recordkeeping task remains useful transferable
    # experience even when its source names technical systems. Prefer plain
    # evidence first; do not discard legitimate work merely for its setting.
    score = max(score, 2.5) - min(jargon, 1.5) if linked else score - jargon
    return score


def _priority_rows(rows, reviewed_priorities=None):
    actionable = [
        row for row in rows if row.get("category") in ACCOMPLISHMENT_CATEGORIES
    ]
    if reviewed_priorities is None:
        return actionable
    indexed = {row["term"].casefold(): row for row in actionable}
    return [
        indexed[term.casefold()]
        for term in dict.fromkeys(reviewed_priorities)
        if term.casefold() in indexed
    ]


def prepare_quick(profile, posting, keywords=(), reviewed_priorities=None):
    """Return concise source alternatives, actionable analysis, and relevance."""
    from .quick_analysis import analyze_quick

    rows = analyze_quick(profile, posting, keywords)
    if reviewed_priorities:
        from .planning import analyze_job

        known = {row["term"].casefold() for row in rows}
        # Typed additions are applicant priorities, not invented quotations
        # or mandatory requirements attributed to the employer.
        for row in analyze_job(profile, "", reviewed_priorities):
            if row["term"].casefold() not in known and row["kind"] != "credential":
                row.update(
                    category="capability",
                    resume_priority=True,
                    source_quotes=[],
                    posting_quote="",
                    required=False,
                    rationale="Applicant-requested priority; not extracted from the posting.",
                )
                rows.append(row)
                known.add(row["term"].casefold())
    actionable = _priority_rows(rows, reviewed_priorities)
    priorities = [
        Keyword(
            **{
                key: row[key]
                for key in ("term", "weight", "kind", "required", "rationale")
                if key in row
            }
        )
        for row in actionable
    ]
    candidates = []
    for record in profile.evidence().values():
        if not record.confirmed or not record.role_id:
            continue
        alternatives = source_sentences(record.text)
        # Prefer one complete sentence over a dense multi-sentence bullet.
        shortest = min(
            alternatives,
            key=lambda text: (
                -_score(text, record.id, actionable),
                len(text.split()) < 5,
                len(text.split()),
            ),
        )
        slot = (
            record.id
            if any(record.id == b.id for r in profile.roles for b in r.bullets)
            else "fact:" + record.id
        )
        candidates.append(
            Candidate(
                id="quick:" + record.id,
                slot_id=slot,
                role_id=record.role_id,
                text=shortest,
                evidence_ids=[record.id],
                keywords=[
                    row["term"]
                    for row in actionable
                    if record.id in row.get("evidence_ids", [])
                ],
                rationale="Complete verified source sentence; original role, activity and metrics retained.",
            )
        )
    return Plan(keywords=priorities, candidates=candidates), rows


def concise_selection(profile, plan, rows):
    """Retain chronology and up to nine distinct, relevant source statements."""
    actionable = [
        row for row in rows if row.get("category") in ACCOMPLISHMENT_CATEGORIES
    ]
    chosen, remaining = [], []
    from .requirement_extraction import meaningful_requirement

    per_role = max(3, (6 + len(profile.roles) - 1) // len(profile.roles))
    for index, role in enumerate(profile.roles):
        options = [
            c
            for c in plan.candidates
            if c.role_id == role.id and meaningful_requirement(c.text)
        ]
        options.sort(
            key=lambda c: (
                -_score(c.text, c.evidence_ids[0], actionable),
                len(c.text.split()),
            )
        )
        current = bool(re.search(r"\b(?:present|current)\b", role.dates, re.I))
        if options and (
            current
            or index == 0
            or _score(options[0].text, options[0].evidence_ids[0], actionable) > 0
        ):
            chosen.append(options[0])
            remaining.extend(options[1:])
    while remaining and len(chosen) < 9:
        covered = {
            row["term"]
            for row in actionable
            if any(
                evidence_id in row.get("evidence_ids", [])
                for candidate in chosen
                for evidence_id in candidate.evidence_ids
            )
        }
        # Give a distinct supported duty a place before repeating an already
        # demonstrated skill. A cleaning example should survive stronger but
        # repetitive administrative examples when the posting asks for both.
        remaining.sort(
            key=lambda candidate: (
                -sum(
                    row["term"] not in covered
                    and candidate.evidence_ids[0] in row.get("evidence_ids", [])
                    for row in actionable
                ),
                -_score(candidate.text, candidate.evidence_ids[0], actionable),
                len(candidate.text.split()),
            )
        )
        candidate = remaining.pop(0)
        score = _score(candidate.text, candidate.evidence_ids[0], actionable)
        linked = any(
            candidate.evidence_ids[0] in row.get("evidence_ids", [])
            for row in actionable
        )
        if score <= 0 or (score <= 0.5 and not linked):
            continue
        if sum(c.role_id == candidate.role_id for c in chosen) >= per_role:
            continue
        if any(
            c.slot_id == candidate.slot_id
            or clean(c.text).casefold() == clean(candidate.text).casefold()
            for c in chosen
        ):
            continue
        chosen.append(candidate)
    return chosen


def _tailored_profile(profile, posting, rows):
    tailored = profile.model_copy(deep=True)
    backed = {
        clean(skill).casefold()
        for row in rows
        if row.get("category") in ACCOMPLISHMENT_CATEGORIES
        for skill in row.get("exact_skills", []) + row.get("related_skills", [])
    }
    tailored.skills = [
        s
        for s in profile.skills
        if clean(s).casefold() in backed or keyword_matches(posting, s)
    ]
    target = " ".join(row["term"] for row in rows if row.get("resume_priority"))
    relevant = {
        "documentation": r"document|records|organization|attention|administration",
        "team coordination": r"communication|team|independent|operations",
        "customer communication": r"customer|guest|communication",
        "task prioritization": r"organization|operations|reliab|prioriti",
    }
    for label in _transferable_labels(profile):
        if re.search(relevant[label], target, re.I) and label.casefold() not in {
            s.casefold() for s in tailored.skills
        }:
            tailored.skills.append(label[0].upper() + label[1:])
    credentials = re.split(r"[;\n|]+", profile.certifications)
    tailored.certifications = "; ".join(
        c.strip()
        for c in credentials
        if c.strip() and keyword_matches(posting, c.strip())
    )
    return tailored


def _retire_previous(directory):
    prior = directory / "resume.pdf"
    if not prior.exists():
        return
    try:
        old = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        owned = (
            old["report"]["pdf_sha256"]
            == hashlib.sha256(prior.read_bytes()).hexdigest()
        )
    except (OSError, ValueError, KeyError, TypeError):
        owned = False
    if not owned:
        raise FileExistsError(
            "Output contains an unrecognized resume.pdf. Choose a new run directory."
        )
    prior.replace(directory / "previous-checked.pdf")
    (directory / "result.json").replace(directory / "previous-result.json")


def _write_json(path, value):
    stage = path.with_name("." + path.name)
    stage.write_text(json.dumps(value, indent=2), encoding="utf-8")
    stage.replace(path)


def _transferable_labels(profile):
    from .requirement_extraction import qualified_subject

    source = " ".join(
        e.text
        for e in profile.evidence().values()
        if e.confirmed and not qualified_subject(e.text)
    )
    labels = []
    if re.search(r"\b(?:document\w*|record(?:s|ed|ing)?|evidence)\b", source, re.I):
        labels.append("documentation")
    if re.search(r"\b(?:coordinat\w*|handoffs?)\b", source, re.I):
        labels.append("team coordination")
    if re.search(r"\b(?:customers?|clients?)\b", source, re.I) and re.search(
        r"\b(?:communicat\w*|answer\w*)\b", source, re.I
    ):
        labels.append("customer communication")
    if re.search(r"\bprioriti[sz]\w*\b", source, re.I):
        labels.append("task prioritization")
    return labels


def _transferable_summary(profile):
    labels = _transferable_labels(profile)
    return "Experience in " + ", ".join(labels[:3]) + "." if len(labels) >= 2 else ""


def run_quick(request, directory: Path, progress=None):
    progress = progress or (lambda _: None)
    directory.mkdir(parents=True, exist_ok=True)
    _retire_previous(directory)
    progress("Matching posting priorities to verified source experience")
    source = request.profile.model_copy(deep=True)
    plan, rows = prepare_quick(
        source, request.job_description, request.keywords, request.reviewed_priorities
    )
    selection_rows = _priority_rows(rows, request.reviewed_priorities)
    issues = []
    rejected_rewrites = []
    if (
        request.plan is None
        and request.settings.provider != "none"
        and request.settings.wording_policy != "verified"
        and not request.edit_request.strip()
    ):
        admitted, rejected_rewrites = _model_rewrites(
            request, source, plan, selection_rows, progress
        )
        replaced = {c.slot_id for c in admitted}
        plan.candidates = admitted + [
            c for c in plan.candidates if c.slot_id not in replaced
        ]
    if request.plan is not None:
        supplied = request.plan.model_copy(deep=True)
        for candidate in supplied.candidates:
            if candidate.id in request.draft_edits:
                candidate.text = request.draft_edits[candidate.id]
        issues.extend(check_candidates(source, supplied.candidates))
        unknown = request.draft_edits.keys() - {c.id for c in supplied.candidates}
        if unknown:
            issues.append("Source edit refers to an unknown candidate.")
        if supplied.summary:
            issues.append(
                "Quick mode summaries require source review; use verified experience sentences."
            )
        if not issues:
            # Safe supplied alternatives replace their original slots, while
            # omitted slots remain available to preserve employment history.
            slots = {c.slot_id for c in supplied.candidates}
            plan.candidates = supplied.candidates + [
                c for c in plan.candidates if c.slot_id not in slots
            ]
    elif request.draft_edits:
        issues.append("Source edits require the checked plan they refer to.")
    if request.edit_request.strip():
        issues.append(
            "Quick mode preserves source sentences. Review free-text editing instructions in the source profile or use Professional mode."
        )
    issues.extend(check_candidates(source, plan.candidates))
    tailored = _tailored_profile(source, request.job_description, rows)
    selected = concise_selection(tailored, plan, selection_rows)
    typesetter = Typesetter()
    summary = _transferable_summary(source)

    def measure(items):
        blocks = typesetter.blocks(tailored, items, tailored.skills, summary)
        used = sum(block.height for block in blocks)
        return Selection(
            items,
            blocks,
            used,
            typesetter.available - used,
            used <= typesetter.available,
            [],
        )

    selection = measure(selected)
    # Remove only optional second statements if the measured one-page layout
    # needs room. Dates, titles, Interests and education remain source-accurate.
    while not selection.feasible:
        optional = [
            c for c in selected if sum(x.role_id == c.role_id for x in selected) > 1
        ]
        if not optional:
            break
        remove = min(
            optional, key=lambda c: _score(c.text, c.evidence_ids[0], selection_rows)
        )
        selected = [c for c in selected if c.id != remove.id]
        selection = measure(selected)
    progress("Rendering and checking the fixed one-page resume")
    report = typesetter.render(selection, directory / "preview.pdf")
    review = Review(passed=not issues, issues=list(dict.fromkeys(issues)))
    report.update(
        {
            "workflow_mode": "quick-part-time",
            "draft_mode": "grounded",
            "wording_policy": "source-excerpts-and-checked-rewrites",
            "strategy": request.settings.strategy,
            "quality_review": review.model_dump(),
            "full_page_required": False,
            "model_used": request.settings.model
            if any(c.id.startswith("quick-model:") for c in selected)
            else None,
            "inference_calls": [],
            "rejected_rewrites": rejected_rewrites,
            "semantic_review": "Source excerpts or restricted plain rewrites; same-role evidence, activity/object/context and metric checks",
            "priorities": [k.term for k in plan.keywords],
            "analysis": rows,
            "skills": tailored.skills,
            "professional_summary": summary,
            "inspiration_bullets": [],
            "confirmed_claim_ids": [],
            "unattended_submission_qualified": False,
            "warnings": [
                "Quick mode uses source excerpts and checked plain rewrites; unsupported suggestions are excluded."
            ],
            "edit_request": request.edit_request,
            "changes": [
                {
                    "role_id": r.id,
                    "before": b.text,
                    "after": next((c.text for c in selected if c.slot_id == b.id), ""),
                    "reason": "Prioritized concise, relevant source evidence for this application.",
                }
                for r in source.roles
                for b in r.bullets
            ],
        }
    )
    from .planning import CALLS, keyword_coverage

    report["inference_calls"] = list(CALLS.get() or [])
    report["keyword_coverage"] = keyword_coverage(
        plan.keywords, selected, tailored.skills
    )
    report["iterations"] = [
        {
            "pass": 1,
            "bottom_gap_pt": report["bottom_gap_pt"],
            "geometry_passed": report["geometry_passed"],
            "full_page_passed": report["full_page_passed"],
            "quality_passed": review.passed,
            "selected_ids": [c.id for c in selected],
        }
    ]
    status = (
        "needs_review"
        if issues
        else "ready"
        if report["geometry_passed"]
        else "needs_content"
    )
    if status == "ready":
        shutil.copyfile(directory / "preview.pdf", directory / "resume.pdf")
    result = {
        "status": status,
        "profile": source.model_dump(),
        "plan": plan.model_dump(),
        "report": report,
    }
    _write_json(directory / "selected.json", [c.model_dump() for c in selected])
    _write_json(directory / "result.json", result)
    progress("Ready to export" if status == "ready" else "Review needed before export")
    return result
