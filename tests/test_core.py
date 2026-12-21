from datetime import datetime, timedelta, timezone

import pytest

from jobpilot.core import (
    adjusted_fit,
    canonical_url,
    effective_posting_date,
    eligibility,
    freshness,
    qualification_score,
    score_job,
    validate_selection,
)


def test_exclusive_timezone_freshness():
    now = datetime(2026, 10, 12, 14, tzinfo=timezone.utc)
    assert freshness("2026-10-12T05:00:00Z", now) == 0
    assert freshness("2026-10-11T23:00:00Z", now) == 1
    assert freshness("2026-10-10T14:00:00Z", now) == 2
    assert freshness("2026-10-06T14:00:00Z", now) == 3
    assert freshness("2026-10-01", now) == 4


def test_future_invalid_and_unknown_dates_last():
    now = datetime(2026, 10, 12, 14, tzinfo=timezone.utc)
    for value in [None, "", "nonsense", "2026-10-13T00:00:00Z"]:
        assert freshness(value, now) == 5


def test_canonical_keeps_requisition_and_removes_tracking():
    assert canonical_url(
        "https://www.linkedin.com/jobs/view/123/?utm_source=email&trk=x"
    ) == canonical_url("https://linkedin.com/jobs/view/123")
    assert canonical_url("https://indeed.com/viewjob?jk=123&utm_source=x") != canonical_url(
        "https://indeed.com/viewjob?jk=456"
    )


def test_grounded_selection_rejects_new_facts():
    profile = {"experience": [{"facts": [{"id": "e1", "text": "Hardened AWS."}]}]}
    assert validate_selection({"fact_ids": ["e1", "invented"]}, profile) == ["e1"]


def test_fit_distinguishes_relevant_roles():
    p = {"skills": ["AWS", "ISO 27001", "Python"]}
    settings = {"target_roles": ["Security Engineer"]}
    assert score_job(
        {"title": "Security Engineer", "description": "AWS Python ISO 27001"}, p, settings
    ) > score_job({"title": "Barista", "description": "coffee sales"}, p, settings)


def test_location_preferences_do_not_apply_worldwide():
    s = {"location": "Cincinnati, OH", "remote": True}
    assert eligibility({"location": "Remote - US"}, s)[0] == "eligible"
    assert eligibility({"location": "Cincinnati, Ohio"}, s)[0] == "eligible"
    assert eligibility({"location": "Paris, France"}, s)[0] == "excluded"
    assert eligibility({"location": "Remote"}, s)[0] == "eligible"


@pytest.mark.parametrize(
    "age, posted_multiplier, unknown_multiplier",
    [(0, 100, 90), (1, 98, 90), (3, 95, 90), (7, 90, 80), (8, 80, 80)],
)
def test_fit_recency_uses_posting_or_original_discovery(age, posted_multiplier, unknown_multiplier):
    now = datetime(2026, 10, 12, 16, tzinfo=timezone.utc)
    date = (now - timedelta(days=age)).isoformat()
    assert adjusted_fit({"posted_at": date}, 100, now)["fit"] == posted_multiplier
    unknown = {"id": 1, "created_at": date, "posted_at": None}
    detail = adjusted_fit(unknown, 100, now)
    assert detail["fit"] == unknown_multiplier
    assert detail["fit_recency_basis"] == "estimated"
    assert unknown["posted_at"] is None


def test_fit_recency_does_not_boost_qualifications_or_guess_dates():
    now = datetime(2026, 10, 12, 16, tzinfo=timezone.utc)
    profile = {"skills": ["AWS", "Python", "ISO 27001"]}
    conf = {"target_roles": ["Security Engineer"]}
    job = {"title": "Security Engineer", "description": "AWS Python ISO 27001"}
    today = {**job, "posted_at": now.isoformat()}
    old = {**job, "posted_at": (now - timedelta(days=8)).isoformat()}
    base = qualification_score(job, profile, conf, now=now)
    assert score_job(today, profile, conf, now=now) == base
    assert score_job(old, profile, conf, now=now) == (base * 80 + 50) // 100
    assert adjusted_fit(job, 90, now)["fit"] == 81
    for invalid in ("nonsense", "2026-10-13T16:00:00Z"):
        detail = adjusted_fit({"id": 1, "posted_at": invalid}, 90, now)
        assert detail["fit"] == 72
        assert detail["fit_recency_basis"] == "unknown"


def test_estimated_posting_date_is_84_elapsed_hours_before_discovery():
    now = datetime(2026, 11, 2, 16, tzinfo=timezone.utc)
    job = {"created_at": "2026-11-02T11:00:00-05:00", "posted_at": None}
    date, basis = effective_posting_date(job, now)
    assert date == now - timedelta(hours=84)
    assert basis == "estimated"
    assert job["posted_at"] is None
    job["posted_at"] = now.isoformat()
    assert effective_posting_date(job, now) == (now, "posted")
