import pytest

from jobpilot.posting_identity import provider_identity


@pytest.mark.parametrize(
    "job,want",
    [
        (
            {
                "url": "https://job-boards.greenhouse.io/Acme/jobs/123?gh_src=mail",
                "requisition_id": "REQ-9",
            },
            "greenhouse:acme:123",
        ),
        ({"url": "https://boards.greenhouse.io/acme/123"}, "greenhouse:acme:123"),
        (
            {"url": "https://jobs.lever.co/acme/12345678-1234-1234-1234-123456789abc/apply"},
            "lever:acme:12345678-1234-1234-1234-123456789abc",
        ),
        (
            {"url": "https://jobs.ashbyhq.com/acme/12345678-1234-1234-1234-123456789abc"},
            "ashby:acme:12345678-1234-1234-1234-123456789abc",
        ),
        ({"url": "https://www.linkedin.com/comm/jobs/view/security-engineer-123/"}, "linkedin:123"),
        ({"url": "https://example.com/jobs/123", "requisition_id": "123"}, None),
        ({"url": "https://job-boards.greenhouse.io.evil.test/acme/jobs/123"}, None),
        ({"url": "https://user:secret@boards.greenhouse.io/acme/jobs/123"}, None),
    ],
)
def test_provider_identity_uses_public_provider_ids_only(job, want):
    assert provider_identity(job) == want


def test_provider_metadata_supplies_identity_for_custom_employer_routes(monkeypatch):
    import json

    from jobpilot import collectors

    identity = "12345678-1234-1234-1234-123456789abc"
    record = {
        "id": identity,
        "text": "Platform Engineer",
        "title": "Platform Engineer",
        "hostedUrl": "https://careers.example.com/jobs/platform",
        "jobUrl": "https://careers.example.com/jobs/platform",
    }
    for source, payload in [("lever", [record]), ("ashby", {"jobs": [record]})]:
        monkeypatch.setattr(collectors, "_get_public", lambda url: (json.dumps(payload), url))
        job = collectors._board_jobs(source, "acme")[0]
        assert job["provider_identity"] == f"{source}:acme:12345678-1234-1234-1234-123456789abc"
