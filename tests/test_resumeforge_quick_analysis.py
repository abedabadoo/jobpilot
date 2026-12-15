"""Source-grounded quick analysis across occupations and posting structures."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from resumeforge.job_analysis import analyze_posting
from resumeforge.models import Bullet, Evidence, Profile, Role

FIXTURE = Path(__file__).parent / "fixtures" / "contrast_studio.txt"


def sample_profile():
    return Profile(
        name="Sample Candidate",
        contact="",
        skills=["Python", "AWS"],
        roles=[
            Role(
                id="r",
                company="Example",
                title="Security Analyst",
                dates="",
                bullets=[
                    Bullet(
                        id="communication",
                        text="Documented investigations and communicated findings to clients and management.",
                    ),
                    Bullet(
                        id="shift",
                        text="Worked independently during overnight shifts and completed shift handover checklists.",
                    ),
                    Bullet(
                        id="technical",
                        text="Maintained AWS security monitoring using Python.",
                    ),
                ],
            )
        ],
        facts=[Evidence(id="availability", text="Available for weekend shifts.", confirmed=False)],
    )


def analyze(job, profile=None):
    return analyze_posting(
        profile or sample_profile(),
        job,
        [],
        SimpleNamespace(workflow_mode="quick-part-time", provider="none", model=""),
    )


class QuickAnalysisTests(unittest.TestCase):
    def test_contrast_groups_work_and_separates_eligibility(self):
        job = FIXTURE.read_text(encoding="utf-8-sig")
        rows = analyze(job)
        work = [
            r
            for r in rows
            if r.get("category") in {"responsibility", "capability", "tool", "attribute"}
        ]
        labels = " ".join(r["term"].lower() for r in work)
        for concept in (
            "guest",
            "sanitation",
            "membership",
            "equipment",
            "communication",
            "closing",
            "organization",
        ):
            self.assertIn(concept, labels)
        self.assertLessEqual(len(work), 9)
        self.assertEqual(len({r["term"] for r in work}), len(work))
        self.assertTrue(
            {"physical", "schedule", "location", "legal", "preferred"}
            <= {r.get("category") for r in rows}
        )
        for row in rows:
            self.assertTrue(row["source_quotes"])
            self.assertTrue(all(quote in job for quote in row["source_quotes"]))
            self.assertTrue(row["evidence_explanation"])
        self.assertFalse(
            any("accommodation" in r["term"].lower() or "20 pounds" in r["term"] for r in work)
        )

    def test_posting_structure_does_not_determine_occupation(self):
        job = FIXTURE.read_text(encoding="utf-8-sig")
        expected = {r["term"] for r in analyze(job) if r.get("category") == "responsibility"}
        variations = [
            "\n".join(line for line in job.splitlines() if line.strip()),
            "\n".join(
                "• " + line if line and not line.startswith("#") else line
                for line in job.splitlines()
            ),
            job.replace("### Full job description", "")
            .replace("### Key Responsibilities", "### What you'll do")
            .replace("### Qualifications", "### About you"),
        ]
        for variation in variations:
            with self.subTest(variation=variation[:80]):
                self.assertEqual(
                    expected,
                    {
                        r["term"]
                        for r in analyze(variation)
                        if r.get("category") == "responsibility"
                    },
                )

    def test_transferability_does_not_invent_guest_or_equipment_experience(self):
        rows = analyze(FIXTURE.read_text(encoding="utf-8-sig"))
        communication = next(r for r in rows if "Communication" in r["term"])
        self.assertEqual(communication["evidence_classification"], "transferable")
        self.assertIn("communication", communication["evidence_ids"])
        for term in ("Guest experience", "Equipment maintenance", "Cleaning"):
            row = next(r for r in rows if r["term"].startswith(term))
            self.assertEqual(row["evidence_classification"], "missing")
        schedule = next(r for r in rows if r.get("category") == "schedule")
        self.assertEqual(schedule["evidence_classification"], "confirmation")

    def test_direct_service_evidence_is_distinct_from_transfer(self):
        profile = sample_profile()
        profile.roles[0].bullets.append(
            Bullet(
                id="service",
                text="Welcomed guests, managed bookings, and answered customer questions.",
            )
        )
        row = next(
            r
            for r in analyze("Duties\nWelcome guests and assist with bookings.", profile)
            if "Guest" in r["term"]
        )
        self.assertEqual(row["evidence_classification"], "direct")
        self.assertIn("service", row["evidence_ids"])

    def test_eight_occupations_and_hybrid_have_source_grounded_duties(self):
        postings = {
            "office": "Full job description\nProcess invoices and maintain accurate records. Coordinate appointments and office schedules.",
            "turnover": "What you'll do\nRepair drywall and paint vacant apartments. Inspect plumbing fixtures and replace damaged fittings.",
            "retail": "Duties\nAssist customers with product questions. Process sales transactions and restock merchandise.",
            "warehouse": "Responsibilities\nPick and pack customer orders. Operate pallet jacks and maintain inventory records. Must lift 50 pounds.",
            "hospitality": "Your contribution\nWelcome guests and manage reservations. Resolve guest concerns and communicate with housekeeping.",
            "maintenance": "Daily work\nTroubleshoot mechanical equipment and perform preventative maintenance. Follow safety procedures.",
            "customer service": "Tasks\nAnswer customer calls and resolve billing inquiries. Document customer concerns in CRM. Evening availability required.",
            "studio": "Help guests with bookings. Clean and sanitize treatment rooms. Educate customers about membership options.",
            "biomedical hybrid": "Responsibilities\nCalibrate medical equipment and troubleshoot hardware failures. Document repairs in SAP. Python preferred.",
        }
        for occupation, posting in postings.items():
            with self.subTest(occupation=occupation):
                rows = analyze(posting)
                work = [
                    r for r in rows if r.get("category") in {"responsibility", "capability", "tool"}
                ]
                self.assertGreaterEqual(len(work), 2)
                for row in work:
                    self.assertTrue(all(q in posting for q in row["source_quotes"]))
                    self.assertNotIn(
                        row["term"].lower(),
                        {"full job description", "responsibilities", "tasks"},
                    )

    def test_named_technical_capabilities_remain_separate(self):
        rows = analyze("Required skills: AWS, Terraform, SIEM, IAM, Python, Kubernetes.")
        self.assertTrue(
            {"AWS", "Terraform", "SIEM", "IAM", "Python", "Kubernetes"} <= {r["term"] for r in rows}
        )

    def test_unfamiliar_short_skill_names_are_retained_in_context(self):
        for posting in (
            "Required skills: Rust, Go, C++, R.",
            "Required skills\nRust\nGo\nC++\nR",
        ):
            with self.subTest(posting=posting):
                rows = analyze(posting)
                self.assertEqual({r["term"] for r in rows}, {"Rust", "Go", "C++", "R"})

    def test_onsite_location_and_safety_constraints_stay_out_of_priorities(self):
        rows = analyze(
            "Work Location: In person. Must work on-site. Must lift 20 pounds. Availability for weekends required."
        )
        self.assertTrue({"location", "schedule", "physical"} <= {r["category"] for r in rows})
        self.assertFalse(any(r["resume_priority"] for r in rows))

    def test_fully_flattened_posting_preserves_work_groups(self):
        job = FIXTURE.read_text(encoding="utf-8-sig")
        flat = " ".join(line.lstrip("# ") for line in job.splitlines() if line.strip())
        expected = {r["term"] for r in analyze(job) if r["resume_priority"]}
        self.assertEqual(expected, {r["term"] for r in analyze(flat) if r["resume_priority"]})

    def test_incomplete_phrases_are_not_requirements(self):
        rows = analyze(
            "Duties\nProvide a friendly\nThis is an active\n& Availability\nMontgomery locations\nUse AWS."
        )
        self.assertEqual([r["term"] for r in rows], ["AWS"])

    def test_employer_marketing_is_not_a_work_requirement(self):
        self.assertEqual(
            analyze(
                "About the employer\nCustomer service and clean rooms are our passion. Sales and memberships drive our business."
            ),
            [],
        )

    def test_inline_headings_and_everyday_task_verbs_keep_primary_work(self):
        job = "Responsibilities: Welcome guests and answer questions. Keep the studio clean.\nHandle bookings and membership questions. Communicate clearly with customers."
        rows = analyze(job)
        terms = {r["term"] for r in rows}
        self.assertTrue(
            {
                "Guest experience and customer service",
                "Cleaning, sanitation and room resets",
                "Membership sales and customer follow-up",
                "Communication and issue resolution",
            }
            <= terms
        )
        self.assertTrue(all(q in job for r in rows for q in r["source_quotes"]))

    def test_qualifications_are_separate_and_optional_stays_optional(self):
        rows = analyze(
            "Qualifications\nHigh school diploma required. CPR certification required. Python preferred. Must be legally authorized to work. Must lift 30 pounds."
        )
        for category in ("education", "credential", "legal", "physical", "preferred"):
            self.assertIn(category, {r["category"] for r in rows})
        self.assertFalse(any(r["resume_priority"] for r in rows))
        self.assertFalse(next(r for r in rows if r["term"] == "Python")["required"])

    def test_unconfirmed_skill_and_missing_skill_have_different_statuses(self):
        profile = sample_profile()
        profile.facts.append(Evidence(id="terraform", text="Terraform", confirmed=False))
        rows = analyze("Required skills: Terraform, Kubernetes.", profile)
        self.assertEqual(
            {r["term"]: r["evidence_classification"] for r in rows},
            {"Terraform": "confirmation", "Kubernetes": "missing"},
        )

    def test_soc_customer_communication_is_transferable_to_guest_issue_resolution(self):
        profile = sample_profile()
        profile.roles[0].bullets.append(
            Bullet(
                id="soc",
                text="Communicated security investigation findings to customers and resolved security incidents.",
            )
        )
        row = next(
            r
            for r in analyze(
                "Address guest concerns professionally and communicate issues to management.",
                profile,
            )
            if r["term"].startswith("Communication")
        )
        self.assertEqual(row["evidence_classification"], "transferable")
        self.assertIn("soc", row["evidence_ids"])

    def test_explicit_source_qualifications_and_grouped_skills_are_recognized(self):
        from resumeforge.models import Education

        profile = sample_profile()
        profile.skills.append("Customer service")
        profile.education.append(
            Education(institution="Sample School", degree="High school diploma")
        )
        profile.certifications = "CPR certification"
        rows = analyze(
            "Welcome guests and provide customer service. High school diploma required. CPR certification required.",
            profile,
        )
        for row in rows:
            self.assertEqual(row["evidence_classification"], "direct")

    def test_optional_credentials_are_not_described_as_required(self):
        rows = analyze("CPR certification preferred.")
        self.assertTrue(rows[0]["preferred"])
        self.assertIn("Preferred", rows[0]["rationale"])

    def test_required_and_preferred_section_context_is_retained(self):
        rows = analyze(
            "Required Qualifications\nUse AWS.\nPreferred Qualifications\nExperience with Python. CPR certification.\nResponsibilities\nClean equipment."
        )
        aws = next(r for r in rows if r["term"] == "AWS")
        python = next(r for r in rows if r["term"] == "Python")
        cpr = next(r for r in rows if r["category"] == "credential")
        self.assertTrue(aws["required"])
        self.assertEqual(python["category"], "preferred")
        self.assertTrue(python["preferred"] and cpr["preferred"])
        self.assertFalse(python["required"] or cpr["required"])

    def test_professional_dispatch_remains_the_existing_analyzer(self):
        from resumeforge.models import ModelSettings

        sentinel = [{"term": "Existing professional analysis"}]
        with patch("resumeforge.job_analysis.analyze_job", return_value=sentinel) as original:
            result = analyze_posting(
                sample_profile(), "Welcome guests.", [], ModelSettings(provider="none")
            )
        self.assertIs(result, sentinel)
        original.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class EligibilityBoundaryTests(unittest.TestCase):
    def test_equipment_names_and_attributes_are_not_physical_fragments(self):
        for posting in (
            "Operate a forklift to move pallets.",
            "Maintain outstanding customer service at the front desk.",
        ):
            rows = analyze(posting)
            self.assertTrue(any(r["resume_priority"] for r in rows), rows)
            self.assertFalse(any(r["category"] == "physical" for r in rows), rows)

    def test_schedule_section_keeps_day_and_clock_formats_separate(self):
        job = "Schedule & Availability\nMonday through Friday, 3 p.m. to 9 p.m."
        rows = analyze(job)
        self.assertTrue(any(r["category"] == "schedule" for r in rows), rows)
        self.assertFalse(any(r["resume_priority"] for r in rows), rows)


def test_quick_omits_catchall_duties_but_keeps_explicit_work():
    rows = analyze(
        "Responsibilities\nPerform other duties as assigned.\nComplete additional tasks as needed.\nClean kitchen surfaces and restock supplies."
    )
    assert rows
    assert not any(
        "assigned" in row["term"].lower() or "additional tasks" in row["term"].lower()
        for row in rows
    )
    assert any("Cleaning" in row["term"] for row in rows)


def test_quick_recognizes_dishwashing_actions_without_claiming_security_data_cleaning():
    profile = sample_profile()
    profile.roles[0].bullets = [
        Bullet(
            id="data",
            text="Cleaned customer records and security data for audit reporting.",
        )
    ]
    rows = analyze(
        "Responsibilities\nWash dishes and utensils. Rinse and stack clean plates. Load and unload dishwashers.",
        profile,
    )
    assert rows
    assert all(
        row["evidence_classification"] == "missing" for row in rows if row["resume_priority"]
    )
    assert all(
        quote
        in "Wash dishes and utensils. Rinse and stack clean plates. Load and unload dishwashers."
        for row in rows
        for quote in row["source_quotes"]
    )


def test_semantic_extraction_keeps_named_duties_and_discards_catchall_objects():
    from resumeforge.requirement_extraction import _focused_phrases

    assert _focused_phrases("Perform other duties as assigned.") == []
    assert _focused_phrases("Complete additional tasks as needed.") == []
    assert _focused_phrases("Wash dishes and utensils.") == ["dishes and utensils"]
    assert _focused_phrases("Maintain security monitoring systems.") == [
        "security monitoring systems"
    ]


def test_plain_attention_and_reliability_requirements_are_extracted():
    from resumeforge.quick_analysis import analyze_quick

    rows = analyze_quick(
        sample_profile(),
        "Attention to detail and reliability required.\nTeamwork and organization are essential.",
    )
    row = next(r for r in rows if r["term"] == "Organization, reliability and attention to detail")
    assert row["resume_priority"] and row["evidence_ids"]
