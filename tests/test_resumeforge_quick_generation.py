"""Quick documents use real source evidence and the locked PDF renderer."""

import json
from unittest.mock import patch

import pdfplumber
import pytest

from resumeforge import cover_letter
from resumeforge.engine import run
from resumeforge.models import Candidate, ModelSettings, Plan, Profile, RunRequest

POSTING = """Studio Associate at Sample Studio
Responsibilities: Welcome guests and answer questions. Keep the studio clean.
Handle bookings and membership questions. Communicate clearly with customers.
Schedule: Thursday through Sunday, including closing shifts.
Must lift up to 20 pounds. No experience required.
"""


@pytest.fixture
def source():
    return Profile.model_validate(
        {
            "name": "Taylor Sample",
            "contact": "taylor@example.test",
            "roles": [
                {
                    "id": "current",
                    "company": "Sample Security",
                    "title": "Security Analyst",
                    "dates": "September 2026 - Present",
                    "location": "Cincinnati, OH",
                    "bullets": [
                        {
                            "id": "alerts",
                            "text": "Analyze security alerts and document investigation findings for customers.",
                        },
                        {
                            "id": "audit",
                            "text": "Reviewed 127 security controls for an internal audit.",
                        },
                    ],
                },
                {
                    "id": "shop",
                    "company": "Sample Shop",
                    "title": "Shop Assistant",
                    "dates": "2020 - 2022",
                    "bullets": [
                        {
                            "id": "service",
                            "text": "Answered customer questions and scheduled appointments. Maintained accurate booking records.",
                        },
                        {
                            "id": "clean",
                            "text": "Cleaned work areas and restocked supplies before closing.",
                        },
                    ],
                },
            ],
            "skills": ["Customer service", "AWS", "Drata", "Scheduling"],
            "certifications": "AWS Certified Security; CPR certification",
            "interests": "Sewing, hiking",
            "education": [
                {
                    "institution": "Sample College",
                    "degree": "Fashion Design",
                    "dates": "2020",
                }
            ],
        }
    )


def quick_request(source, **kwargs):
    # model_copy lets this test exercise the missing engine dispatch before
    # the separately owned settings field is added.
    settings = ModelSettings().model_copy(update={"workflow_mode": "quick-part-time"})
    return RunRequest(profile=source, job_description=POSTING, settings=settings, **kwargs)


def test_quick_resume_keeps_current_role_and_interests_without_technical_padding(source, tmp_path):
    original = source.model_dump()
    result = run(quick_request(source), tmp_path)
    assert result["status"] == "ready"
    assert result["report"].get("workflow_mode") == "quick-part-time"
    assert result["report"]["geometry_passed"]
    assert not result["report"]["full_page_required"]
    assert result["report"]["quality_review"]["passed"]
    with pdfplumber.open(tmp_path / "resume.pdf") as pdf:
        assert len(pdf.pages) == 1
        text = pdf.pages[0].extract_text()
    assert "Sample Security" in text and "September 2026" in text
    assert "Sewing, hiking" in text and "Fashion Design" in text
    assert "Answered customer questions" in text and "Cleaned work areas" in text
    assert "AWS" not in text and "Drata" not in text
    assert "sauna" not in text and "127" not in text
    assert source.model_dump() == original


@pytest.mark.parametrize(
    "text",
    [
        "Performed daily maintenance on 127 sauna and cold plunge units.",
        "Reviewed 127 customer bookings for the studio.",
        "Cleaned work areas and restocked supplies before closing.",
    ],
)
def test_quick_rejects_context_changed_or_cross_role_supplied_claims(source, tmp_path, text):
    candidate = Candidate(
        id="edited:audit",
        slot_id="audit",
        role_id="current",
        text=text,
        evidence_ids=["audit"],
        keywords=["Studio cleaning"],
    )
    result = run(quick_request(source, plan=Plan(candidates=[candidate])), tmp_path)
    assert result["status"] == "needs_review"
    assert not result["report"]["quality_review"]["passed"]
    assert not (tmp_path / "resume.pdf").exists()
    assert "source" in " ".join(result["report"]["quality_review"]["issues"]).lower()


def test_quick_draft_edit_cannot_bypass_grounding(source, tmp_path):
    candidate = Candidate(
        id="original:service",
        slot_id="service",
        role_id="shop",
        text=source.roles[1].bullets[0].text,
        evidence_ids=["service"],
    )
    result = run(
        quick_request(
            source,
            plan=Plan(candidates=[candidate]),
            draft_edits={"original:service": "Converted 12 studio memberships every week."},
        ),
        tmp_path,
    )
    assert result["status"] == "needs_review"
    assert not (tmp_path / "resume.pdf").exists()


def test_quick_letter_matches_checked_resume_without_scheduling_promises(source, tmp_path):
    run(quick_request(source), tmp_path)
    selected = [
        Candidate.model_validate(item)
        for item in json.loads((tmp_path / "selected.json").read_text())
    ]
    text = cover_letter.quick_draft_text(
        source, "Sample Studio", "Studio Associate", POSTING, selected=selected
    )
    assert "Sample Studio" in text and "Studio Associate" in text
    assert "answered customer questions" in text.lower()
    assert "127" not in text and "AWS" not in text
    assert "Thursday" not in text and "Sunday" not in text and "available" not in text.lower()
    assert len(text.split()) < 230
    cover_letter.export_pdf(text, source, tmp_path / "letter.pdf")
    with pdfplumber.open(tmp_path / "letter.pdf") as pdf:
        assert len(pdf.pages) == 1
        assert "Sample Studio" in pdf.pages[0].extract_text()


def test_quick_letter_accepts_only_explicit_availability_and_checks_selection(source):
    text = cover_letter.quick_draft_text(
        source,
        "Sample Studio",
        "Studio Associate",
        POSTING,
        availability="Thursday through Saturday; Sunday before 8 PM.",
    )
    assert "Thursday through Saturday; Sunday before 8 PM." in text
    bad = Candidate(
        id="bad",
        slot_id="audit",
        role_id="current",
        text="Maintained 127 sauna units.",
        evidence_ids=["audit"],
    )
    with pytest.raises(ValueError, match="source"):
        cover_letter.quick_draft_text(
            source, "Sample Studio", "Studio Associate", POSTING, selected=[bad]
        )


def test_reviewed_empty_priorities_are_respected(source, tmp_path):
    result = run(quick_request(source, reviewed_priorities=[]), tmp_path)
    assert result["report"]["priorities"] == []


def test_rejected_rerun_retires_previous_checked_export(source, tmp_path):
    run(quick_request(source), tmp_path)
    previous = (tmp_path / "resume.pdf").read_bytes()
    bad = Candidate(
        id="bad",
        slot_id="audit",
        role_id="current",
        text="Maintained 127 sauna units.",
        evidence_ids=["audit"],
    )
    result = run(quick_request(source, plan=Plan(candidates=[bad])), tmp_path)
    assert result["status"] == "needs_review"
    assert not (tmp_path / "resume.pdf").exists()
    assert (tmp_path / "previous-checked.pdf").read_bytes() == previous


def test_quick_never_overwrites_unrecognized_resume(source, tmp_path):
    (tmp_path / "resume.pdf").write_bytes(b"my document")
    with pytest.raises(FileExistsError):
        run(quick_request(source), tmp_path)
    assert (tmp_path / "resume.pdf").read_bytes() == b"my document"


def test_quick_extracts_transferable_action_clauses_without_technical_padding(source, tmp_path):
    source.roles[0].bullets[0].text = (
        "Investigate, document, and report information security incidents and analytical findings; "
        "communicate actionable findings to analysts, other teams, and customers."
    )
    source.roles[1].bullets[0].text = (
        "Completed third-party risk reviews, assessed 35 vendors' AI policies, and "
        "answered security questionnaires (including HECVAT) for enterprise customers."
    )
    source.roles[1].bullets[
        1
    ].text = (
        "Automated weekly vulnerability scan uploads to Drata to support SOC 2 evidence continuity."
    )
    result = run(quick_request(source), tmp_path)
    assert result["status"] == "ready"
    selected = json.loads((tmp_path / "selected.json").read_text())
    text = " ".join(item["text"] for item in selected)
    assert "Communicate actionable findings to analysts, other teams, and customers." in text
    assert "Answered security questionnaires for enterprise customers." in text
    assert "HECVAT" not in text and "Drata" not in text and "35" not in text


def test_quick_does_not_detach_metric_clause_from_original_activity(source, tmp_path):
    source.roles[0].bullets[
        1
    ].text = "Owned the company's bug bounty program; reduced turnaround from 30 days to 7 days."
    altered = Candidate(
        id="bad",
        slot_id="audit",
        role_id="current",
        text="Reduced turnaround from 30 days to 7 days.",
        evidence_ids=["audit"],
    )
    result = run(quick_request(source, plan=Plan(candidates=[altered])), tmp_path)
    assert result["status"] == "needs_review"
    assert not (tmp_path / "resume.pdf").exists()


def test_quick_rejects_noun_fragments_mistaken_for_action_clauses(source, tmp_path):
    source.roles[0].bullets[
        0
    ].text = "Provide incident response support, escalation, and coordination when analysis confirms actionable security incidents."
    fragment = Candidate(
        id="fragment",
        slot_id="alerts",
        role_id="current",
        evidence_ids=["alerts"],
        text="Coordination when analysis confirms actionable security incidents.",
    )
    result = run(quick_request(source, plan=Plan(candidates=[fragment])), tmp_path)
    assert result["status"] == "needs_review"


def test_quick_letter_uses_natural_first_person_source_actions(source):
    candidate = Candidate(
        id="source:service",
        slot_id="service",
        role_id="shop",
        text="Answered customer questions and scheduled appointments.",
        evidence_ids=["service"],
    )
    text = cover_letter.quick_draft_text(
        source, "Sample Studio", "Studio Associate", POSTING, selected=[candidate]
    )
    assert "At Sample Shop, I answered customer questions and scheduled appointments." in text


def test_quick_model_adds_checked_plain_rewrite_in_one_bounded_call(source, tmp_path):
    source.roles[0].bullets[
        0
    ].text = "Owned the security investigation queue and documented findings for customers."
    request = quick_request(source)
    request.settings.provider = "ollama"
    request.settings.model = "sample-local"
    candidate = Candidate(
        id="model:alerts",
        slot_id="alerts",
        role_id="current",
        evidence_ids=["alerts"],
        text="Managed the security investigation queue and recorded findings for customers.",
    )
    with patch(
        "resumeforge.planning.call_json",
        return_value={
            "rewrites": [{"evidence_id": candidate.evidence_ids[0], "text": candidate.text}]
        },
    ) as call:
        result = run(request, tmp_path)
    assert result["status"] == "ready"
    text = (tmp_path / "selected.json").read_text()
    assert "Managed the security investigation queue" in text
    assert call.call_count == 1
    assert call.call_args.kwargs["max_tokens"] <= 900
    assert call.call_args.args[0].timeout_seconds <= 90
    assert call.call_args.kwargs["local_only"] is True
    assert call.call_args.kwargs["max_attempts"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "Maintained 127 sauna and cold plunge units.",
        "Reviewed 127 customer bookings.",
        "Answered guest membership questions and converted new members.",
    ],
)
def test_quick_model_cannot_replace_security_history_with_posting_duties(source, tmp_path, text):
    request = quick_request(source)
    request.settings.provider = "ollama"
    request.settings.model = "sample-local"
    candidate = Candidate(
        id="model:audit",
        slot_id="audit",
        role_id="current",
        evidence_ids=["audit"],
        text=text,
    )
    with patch(
        "resumeforge.planning.call_json",
        return_value={
            "rewrites": [{"evidence_id": candidate.evidence_ids[0], "text": candidate.text}]
        },
    ):
        result = run(request, tmp_path)
    assert result["status"] == "ready"  # Safe source fallback remains available.
    assert text not in (tmp_path / "selected.json").read_text()
    assert result["report"]["rejected_rewrites"]


def test_plain_rewrite_can_keep_soc_as_the_original_security_work_context(source, tmp_path):
    source.roles[0].bullets[
        0
    ].text = "Prioritize concurrent security investigations and coordinate information sharing to support SOC operations."
    candidate = Candidate(
        id="plain:alerts",
        slot_id="alerts",
        role_id="current",
        evidence_ids=["alerts"],
        text="Prioritized concurrent investigations and coordinated information sharing to support SOC operations.",
    )
    result = run(quick_request(source, plan=Plan(candidates=[candidate])), tmp_path)
    assert result["status"] == "ready"


def test_current_employment_gets_a_source_statement_even_if_profile_order_is_oldest_first(
    source, tmp_path
):
    source.roles[0].bullets[0].text = "Monitored AWS cloud security alerts."
    source.roles.reverse()
    run(quick_request(source), tmp_path)
    selected = json.loads((tmp_path / "selected.json").read_text())
    assert any(candidate["role_id"] == "current" for candidate in selected)


PREDICATE_ATTACKS = [
    (
        "Observed colleagues who managed customer memberships and documented their work.",
        "Managed customer memberships and documented their work.",
    ),
    (
        "Reviewed inventory audit results; never managed the inventory audit program.",
        "Managed the inventory audit program.",
    ),
    (
        "Managed invoices and reviewed bookings for customers.",
        "Managed bookings and reviewed invoices for customers.",
    ),
    (
        "Reviewed colleagues who managed invoices, and documented their work for customers.",
        "Documented their work for customers.",
    ),
]


@pytest.mark.parametrize("original,claim", PREDICATE_ATTACKS)
def test_supplied_plan_cannot_change_subject_negation_or_action_objects(
    source, tmp_path, original, claim
):
    source.roles[0].bullets[0].text = original
    candidate = Candidate(
        id="attack",
        slot_id="alerts",
        role_id="current",
        text=claim,
        evidence_ids=["alerts"],
    )
    result = run(quick_request(source, plan=Plan(candidates=[candidate])), tmp_path)
    assert result["status"] == "needs_review"
    assert not (tmp_path / "resume.pdf").exists()


@pytest.mark.parametrize("original,claim", PREDICATE_ATTACKS)
def test_model_cannot_change_subject_negation_or_action_objects(source, tmp_path, original, claim):
    source.roles[0].bullets[0].text = original
    candidate = Candidate(
        id="attack",
        slot_id="alerts",
        role_id="current",
        text=claim,
        evidence_ids=["alerts"],
    )
    request = quick_request(source)
    request.settings.provider = "ollama"
    request.settings.model = "sample-local"
    with patch(
        "resumeforge.planning.call_json",
        return_value={
            "rewrites": [{"evidence_id": candidate.evidence_ids[0], "text": candidate.text}]
        },
    ):
        result = run(request, tmp_path)
    assert result["status"] == "ready"
    assert claim not in (tmp_path / "selected.json").read_text()
    assert result["report"]["rejected_rewrites"]


def test_quick_resume_explains_transferable_work_without_new_industry_claims(source, tmp_path):
    source.roles[0].bullets[
        0
    ].text = "Documented security findings and coordinated handoffs with customers."
    result = run(quick_request(source), tmp_path)
    self_description = result["report"]["professional_summary"]
    assert "documentation" in self_description.lower()
    assert "coordination" in self_description.lower()
    assert "sauna" not in self_description.lower()
    assert "guest" not in self_description.lower()


def test_quick_letter_addresses_posting_work_without_claiming_it_as_history(source):
    text = cover_letter.quick_draft_text(source, "Sample Studio", "Studio Associate", POSTING)
    assert "guest experience" in text.lower()
    assert "the role combines" in text.lower()


def test_quick_skills_can_use_verified_transferable_actions_without_changing_master(
    source, tmp_path
):
    source.roles[0].bullets[
        0
    ].text = "Documented security findings and coordinated handoffs with customers."
    original = list(source.skills)
    request = quick_request(source)
    request.job_description += "\nMaintain guest booking records and coordinate team handoffs."
    result = run(request, tmp_path)
    assert "Documentation" in result["report"]["skills"]
    assert "Team coordination" in result["report"]["skills"]
    assert result["profile"]["skills"] == original


def test_quick_respects_reviewed_priority_order_and_explicit_added_keyword(source, tmp_path):
    requested = [
        "Communication and issue resolution",
        "Guest experience and customer service",
        "Python",
    ]
    request = quick_request(source, reviewed_priorities=requested)
    result = run(request, tmp_path)
    assert result["report"]["priorities"] == requested
    assert any(k["term"] == "Python" for k in result["plan"]["keywords"])


@pytest.mark.parametrize(
    "text",
    [
        "Supported team members as they managed customer memberships and documented reports.",
        "Observed engineers manage booking systems and document reporting issues.",
        "Reviewed engineers managing inventory and documenting handoffs.",
    ],
)
def test_does_not_detach_third_party_actions(text):
    from resumeforge.quick_workflow import source_sentences

    assert source_sentences(text) == [text]


def test_observed_work_does_not_become_applicant_skills(source):
    from resumeforge.quick_workflow import _transferable_labels

    source.skills = []
    source.roles = [source.roles[0]]
    source.roles[0].bullets = [source.roles[0].bullets[0]]
    source.roles[0].bullets[
        0
    ].text = "Observed colleagues who documented records and answered customer questions."
    assert _transferable_labels(source) == []


def test_quick_uses_six_to_nine_supported_bullets_when_relevant_facts_are_available(
    source, tmp_path
):
    from resumeforge.models import Bullet

    source.roles[0].bullets = [
        Bullet(id=f"current-{i}", text=text)
        for i, text in enumerate(
            [
                "Recorded investigation findings for customers.",
                "Coordinated customer handoffs and completed shift checklists.",
                "Prioritized requests and communicated updates to customers.",
                "Configured AWS IAM security controls.",
            ]
        )
    ]
    source.roles[1].bullets = [
        Bullet(id=f"shop-{i}", text=text)
        for i, text in enumerate(
            [
                "Answered customer questions and scheduled appointments.",
                "Maintained accurate customer booking records.",
                "Cleaned work areas and restocked supplies before closing.",
                "Resolved customer concerns and communicated issues to management.",
            ]
        )
    ]
    original = source.model_dump()
    request = quick_request(source)
    request.job_description += (
        "\nMaintain accurate booking records. Complete shift checklists and coordinate handoffs."
    )
    result = run(request, tmp_path)
    selected = json.loads((tmp_path / "selected.json").read_text())
    assert result["status"] == "ready" and result["report"]["geometry_passed"]
    assert 6 <= len(selected) <= 9
    assert len({row["slot_id"] for row in selected}) == len(selected)
    assert not any("AWS" in row["text"] for row in selected)
    assert any("Cleaned work areas" in row["text"] for row in selected)
    assert all(len(row["text"].split()) >= 5 for row in selected)
    with pdfplumber.open(tmp_path / "resume.pdf") as pdf:
        assert len(pdf.pages) == 1
        text = pdf.pages[0].extract_text()
    assert "Interests:" in text and "Sewing, hiking" in text
    assert "September 2026" in text and "Fashion Design" in text
    assert source.model_dump() == original


def test_quick_extracts_plain_administrative_actions_without_touching_actor_or_metric_scope():
    from resumeforge.quick_workflow import source_sentences

    source = "Maintained security monitoring; processed customer requests and prepared clear shift handoff records."
    alternatives = source_sentences(source)
    assert "Processed customer requests." in alternatives
    assert "Prepared clear shift handoff records." in alternatives
    qualified = "Observed colleagues who processed customer requests and prepared handoff records."
    assert source_sentences(qualified) == [qualified]
    quantified = "Maintained security monitoring; processed 127 customer requests."
    assert "Processed 127 customer requests." not in source_sentences(quantified)


def test_quick_uses_compact_evidence_contract_and_records_stage_timings(source, tmp_path):
    request = quick_request(source)
    request.settings.provider = "ollama"
    request.settings.model = "sample-local"
    request.settings.timeout_seconds = 600
    with patch("resumeforge.planning.call_json", return_value={"rewrites": []}) as call:
        result = run(request, tmp_path)
    schema = call.call_args.args[3]
    assert set(schema["properties"]) == {"rewrites"}
    assert call.call_args.args[0].timeout_seconds == 90
    assert result["report"]["generation_timing"]["total_seconds"] >= 0
    assert result["report"]["generation_timing"]["stages"]
    assert json.loads((tmp_path / "run-metrics.json").read_text())["completed"] is True


def test_non_it_resume_keeps_substantial_transferable_work_from_technical_roles(source, tmp_path):
    from resumeforge.models import Bullet

    source.roles[0].bullets = [
        Bullet(id="current-" + str(i), text=t)
        for i, t in enumerate(
            [
                "Investigate security incidents and coordinate escalation with customers.",
                "Communicate actionable findings to analysts, teams, and customers.",
                "Document investigation findings and recommended actions for reporting.",
                "Coordinate information sharing and shift handoffs.",
            ]
        )
    ]
    source.roles[1].title = "Security Engineer"
    source.roles[1].bullets = [
        Bullet(id="prior-" + str(i), text=t)
        for i, t in enumerate(
            [
                "Completed ISO 27001 internal audits across 100 security controls.",
                "Managed SOC 2 and ISO 27001 evidence operations and remediation tracking.",
                "Built structured tracking workflows for vulnerability reports and bug bounty submissions.",
                "Answered security questionnaires for enterprise customers.",
            ]
        )
    ]
    request = quick_request(source)
    request.job_description = "Studio Assistant at Sample Studio\nAssist customers, organize records, communicate with the team and prioritize requests. Attention to detail and reliability required."
    result = run(request, tmp_path)
    selected = json.loads((tmp_path / "selected.json").read_text())
    assert result["status"] == "ready"
    assert len(selected) >= 6
    assert {c["role_id"] for c in selected} == {"current", "shop"}
    assert any(
        "evidence operations" in c["text"]
        or "structured tracking" in c["text"]
        or "audits" in c["text"]
        for c in selected
    )


def test_supported_plain_variants_preserve_security_scope_without_acronym_padding():
    from resumeforge.quick_workflow import source_sentences

    cases = [
        (
            "Run SOC 2 Type II and ISO 27001 evidence operations, remediating controls across access reviews and AWS configuration.",
            "Managed security compliance evidence and remediated controls.",
        ),
        (
            "Automated weekly vulnerability scan uploads to Drata to support SOC 2 Type II evidence continuity.",
            "Automated recurring security scan uploads to support compliance recordkeeping.",
        ),
        (
            "Drove the annual ISO 27001 internal audit across 127 controls to zero nonconformities.",
            "Conducted an internal security audit across compliance controls.",
        ),
    ]
    for original, plain in cases:
        assert plain in source_sentences(original)
        assert plain not in source_sentences("Observed colleagues who " + original.lower())
        assert plain not in source_sentences("Did not " + original.lower())
