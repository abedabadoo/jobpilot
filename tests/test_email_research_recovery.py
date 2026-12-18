from datetime import datetime, timezone

import pytest
from test_email_api import email_api as email_api


def alert(service, index, **changes):
    return service.store.add_job(
        {
            "source": "email",
            "url": f"https://example.com/jobs/{index}",
            "title": "Security Analyst",
            "company": f"Example {index}",
            "location": "Remote, USA",
            "description": "",
            "description_missing": True,
            "status": "needs_review",
            "fit": 70,
            **changes,
        }
    )


def test_overdue_legacy_unverified_research_can_retry_without_reopening_protected_jobs(email_api):
    service, _, _ = email_api
    job = alert(
        service,
        1,
        alert_research={
            "state": "unverified",
            "attempts": 8,
            "retry_at": 1,
            "issue": "Public page unavailable",
        },
    )
    assert service._email_due(job, 2)
    assert not service._email_due(
        {**job, "alert_research": {**job["alert_research"], "retry_at": 3}}, 2
    )
    assert not service._email_due({**job, "status": "applied", "applied": True}, 2)
    assert not service._email_due({**job, "documents": {"resumeforge_pdf": "resume.pdf"}}, 2)


def test_completed_email_without_date_respects_legacy_date_cooldown(email_api):
    service, _, _ = email_api
    job = alert(
        service,
        1,
        description_missing=False,
        description="Verified security job description. " * 4,
        alert_research={"state": "verified", "date_retry_at": 10},
    )
    assert not service._email_date_due(job, 5)
    assert service._email_date_due(job, 11)


def test_employer_fallback_reaches_each_alert_before_terminal_failure(email_api, monkeypatch):
    service, _, _ = email_api
    from jobpilot import posting_research

    jobs = [alert(service, index) for index in range(6)]
    calls = []

    def blocked(job):
        raise ValueError("Public job board requires sign-in")

    def fallback(job):
        calls.append(job["id"])
        return {"status": "not_found", "posting": None}

    monkeypatch.setattr(posting_research, "research_posting", blocked)
    monkeypatch.setattr(posting_research, "research_employer_posting", fallback)
    for _ in range(6):
        service._research_email_batch()
        for job in service.store.jobs():
            research = job.get("alert_research") or {}
            if research.get("state") == "pending":
                service.store.update_job(job["id"], alert_research={**research, "retry_at": 0})
    assert sorted(calls) == sorted(job["id"] for job in jobs)
    assert all(
        (job.get("alert_research") or {}).get("state") == "unverified"
        for job in service.store.jobs()
    )
    assert not any(service._email_due(job, float("inf")) for job in service.store.jobs())


@pytest.mark.parametrize("date", [None, "2026-10-25"])
def test_verified_email_can_enrich_only_a_sourced_publication_date(email_api, monkeypatch, date):
    service, _, _ = email_api
    from jobpilot import posting_research

    job = alert(
        service,
        1,
        status="prepared",
        description_missing=False,
        description="Investigate security alerts and monitor AWS environments. " * 3,
        alert_research={"state": "verified"},
        documents={"resumeforge_pdf": "checked.pdf"},
        date_retry_at=1,
    )
    monkeypatch.setattr(
        posting_research,
        "research_posting",
        lambda _: {"posted_at": date, "title": "Changed external title"},
    )
    assert service._email_date_due(job, datetime.now(timezone.utc).timestamp())
    result = service._research_email_dates()
    saved = service.store.get_job(job["id"])
    assert saved.get("posted_at") == date
    assert saved["title"] == job["title"] and saved["status"] == "prepared"
    assert saved["documents"] == job["documents"]
    assert result["dates_found"] == int(bool(date))
    assert not service._email_date_due(saved, datetime.now(timezone.utc).timestamp())
    assert not service._email_date_due({**job, "applied": True, "status": "applied"}, float("inf"))
