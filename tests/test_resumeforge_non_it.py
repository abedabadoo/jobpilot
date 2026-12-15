"""Regression checks for tailoring outside information technology."""

import pytest

from resumeforge.models import Bullet, Profile, Role
from resumeforge.skills import choices, non_it_posting, select_skills


@pytest.mark.parametrize(
    ("posting", "expected"),
    [
        (
            "Studio Assistant\nResponsibilities\nProvide customer service and greet guests.",
            "Customer service",
        ),
        ("Office Administrator\nRequired qualifications\nExperience with Excel.", "Excel"),
        (
            "Apartment Turnover Technician\nResponsibilities\nPerform electrical repairs.",
            "Electrical repairs",
        ),
    ],
)
def test_non_it_skills(posting, expected):
    profile = Profile(
        name="Example",
        contact="example@example.com",
        skills=["AWS", "Kubernetes", "Python", "Excel", "Customer service", "Electrical repairs"],
        roles=[
            Role(
                id="r",
                company="Example",
                title="Security Engineer",
                dates="2024–2026",
                bullets=[Bullet(id="b", text="Maintained records and used Excel for reporting.")],
            )
        ],
    )
    assert non_it_posting(posting)
    assert expected in select_skills(profile, [], posting, workflow_mode="quick-part-time")
    assert "AWS" not in select_skills(profile, [], posting, workflow_mode="quick-part-time")
    assert "Kubernetes" not in [
        item.label for item in choices(profile, [], posting, workflow_mode="quick-part-time")
    ]
    assert not non_it_posting("Cloud Security Engineer\nMaintain AWS and Kubernetes.")
    assert select_skills(profile, [], "") == profile.skills
