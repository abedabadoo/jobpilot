import json
from datetime import datetime, timedelta, timezone

from jobpilot import collectors
from jobpilot.core import rank_key, role_assessment, score_job


def test_catalog_covers_reported_employers():
    boards = collectors.greenhouse_boards()
    assert len(boards) > 5000
    assert {"cobaltio", "guidepointsecurity", "calahealth"} <= set(boards)


def test_greenhouse_scan_loads_promising_details_and_advances_cursor(monkeypatch):
    boards = ["cobaltio", "guidepointsecurity", "calahealth"]
    titles = ["Associate Security Researcher", "Application Security Engineer", "Security Engineer"]
    ids = [8924332002, 6220720004, 6251147004]
    dates = ["2026-10-30T17:29:33-04:00", "2026-10-08T12:00:00-04:00", "2026-11-05T19:30:48-05:00"]
    calls = []

    def get(url):
        calls.append(url)
        board = next(board for board in boards if f"/{board}/" in url)
        index = boards.index(board)
        row = {
            "id": ids[index],
            "internal_job_id": ids[index] - 1,
            "absolute_url": f"https://job-boards.greenhouse.io/{board}/jobs/{ids[index]}",
            "title": titles[index],
            "company_name": ["Cobalt", "GuidePoint Security", "Cala Health"][index],
            "location": {"name": "Remote, United States"},
            "first_published": dates[index],
        }
        if url.endswith("/jobs"):
            return json.dumps(
                {"jobs": [row, {**row, "id": ids[index] + 1, "title": "Retail Sales Manager"}]}
            ), url
        return json.dumps(
            {
                **row,
                "content": "&lt;p&gt;3+ years of experience in AWS, Python, DevSecOps and security.&lt;/p&gt;",
            }
        ), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: boards)
    monkeypatch.setattr(collectors, "GREENHOUSE_BATCH_SIZE", 3)
    jobs = collectors.discover(
        {
            "sources": [],
            "ats_boards": [],
            "greenhouse_discovery": True,
            "_greenhouse_cursor": 0,
            "target_roles": ["DevOps Engineer", "Security Engineer"],
            "location": "Cincinnati, OH",
            "remote": True,
        },
        {},
    )
    assert {job["requisition_id"] for job in jobs} == set(map(str, ids))
    assert all("3+ years" in job["description"] for job in jobs)
    assert all("&lt;" not in job["description"] for job in jobs)
    assert jobs[0]["company"] == "Cobalt"
    assert [job["posted_at"] for job in jobs] == dates
    assert len(calls) == 6
    assert collectors.get_last_search_result()["greenhouse_next_cursor"] == 0


def test_recent_three_year_role_ranks_above_today_senior_role():
    now = datetime.now(timezone.utc)
    suitable = {
        "id": 1,
        "title": "Security Engineer",
        "fit": 78,
        "description": "3+ years of experience in cloud security.",
        "posted_at": (now - timedelta(days=2)).isoformat(),
    }
    senior = {
        "id": 2,
        "title": "Senior Security Engineer",
        "fit": 92,
        "description": "7+ years of experience in cloud security.",
        "posted_at": (now - timedelta(hours=1)).isoformat(),
    }
    assert sorted([senior, suitable], key=rank_key)[0] is suitable
    assert score_job(
        suitable, {"skills": ["cloud security"]}, {"target_roles": ["Security Engineer"]}
    ) > score_job(senior, {"skills": ["cloud security"]}, {"target_roles": ["Security Engineer"]})


def test_related_security_research_and_configured_platform_roles_are_eligible():
    settings = {
        "target_roles": [
            "Security Engineer",
            "DevOps Engineer",
            "Cloud Engineer",
            "Platform Engineer",
            "Forward Deployed Engineer",
        ]
    }
    for title in [
        "Associate Security Researcher",
        "DevOps Specialist",
        "Cloud Infrastructure Engineer",
        "Site Reliability Engineer",
        "Forward Deployed Engineer",
    ]:
        assert role_assessment({"title": title}, {}, settings)[0] != "excluded"


def test_catalog_failures_are_classified_and_retryable(monkeypatch):
    import requests

    for error, kind, retryable in [
        (requests.Timeout("timeout"), "timeout", True),
        (ValueError("invalid JSON"), "invalid_response", True),
    ]:

        def fail(url):
            raise error

        monkeypatch.setattr(collectors, "_get_public", fail)
        jobs, outcome = collectors._greenhouse_catalog_board("acme", {}, {})
        assert jobs == []
        assert outcome["status"] == "error"
        assert outcome["failures"][0]["kind"] == kind
        assert outcome["failures"][0]["retryable"] is retryable
    for status, kind, retryable in [
        (429, "rate_limited", True),
        (403, "access_denied", True),
        (404, "not_found", False),
    ]:

        def fail(url):
            response = requests.Response()
            response.status_code = status
            response.headers["Retry-After"] = "120"
            response.raise_for_status()

        monkeypatch.setattr(collectors, "_get_public", fail)
        _, outcome = collectors._greenhouse_catalog_board("acme", {}, {})
        assert outcome["failures"][0]["kind"] == kind
        assert outcome["failures"][0]["retryable"] is retryable
        if status == 429:
            assert outcome["failures"][0]["retry_after_seconds"] == 120


def test_catalog_rotation_retries_and_skips_configured_boards(monkeypatch):
    import requests

    boards = ["configured", "broken", "healthy", "later"]
    calls = []

    def get(url):
        calls.append(url)
        if "/broken/" in url:
            raise requests.Timeout("timed out")
        return json.dumps({"jobs": []}), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: boards)
    monkeypatch.setattr(collectors, "GREENHOUSE_BATCH_SIZE", 2)
    monkeypatch.setattr(collectors.time, "time", lambda: 1000)
    settings = {
        "sources": [],
        "ats_boards": [{"source": "greenhouse", "board": "configured"}],
        "greenhouse_discovery": True,
    }
    checkpoints = []
    collectors.discover(settings, {}, checkpoint=checkpoints.append)
    first = collectors.get_last_search_result()
    assert first["greenhouse_next_cursor"] == 2
    assert len([url for url in calls if "/configured/" in url]) == 1
    retry = first["greenhouse_retry_queue"][0]
    assert retry["board"] == "broken" and retry["attempts"] == 1
    assert retry["next_retry_at"] > 1000
    assert first["sources"][0]["status"] == "partial"
    assert checkpoints[-1]["greenhouse_next_cursor"] == 2
    settings.update(_greenhouse_cursor=2, _greenhouse_retry_queue=first["greenhouse_retry_queue"])
    collectors.discover(settings, {})
    second = collectors.get_last_search_result()
    assert second["greenhouse_next_cursor"] == 0
    assert second["greenhouse_retry_queue"] == first["greenhouse_retry_queue"]
    monkeypatch.setattr(collectors.time, "time", lambda: 2000)
    settings.update(_greenhouse_cursor=0, _greenhouse_retry_queue=second["greenhouse_retry_queue"])
    collectors.discover(settings, {})
    third = collectors.get_last_search_result()
    assert third["greenhouse_retry_queue"][0]["attempts"] == 2
    assert third["greenhouse_next_cursor"] == 1


def test_cancelled_catalog_retains_unvisited_cursor(monkeypatch):
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: ["a", "b", "c"])
    monkeypatch.setattr(
        collectors,
        "_get_public",
        lambda url: (_ for _ in ()).throw(AssertionError("cancelled scan fetched a board")),
    )
    collectors.discover(
        {"sources": [], "greenhouse_discovery": True, "_greenhouse_cursor": 1},
        {},
        cancelled=lambda: True,
    )
    result = collectors.get_last_search_result()
    assert result["greenhouse_cancelled"] is True
    assert result["greenhouse_next_cursor"] == 1


def test_catalog_honors_retry_delay_when_rotation_revisits_board(monkeypatch):
    import requests

    calls = []

    def get(url):
        calls.append(url)
        if "/broken/" in url:
            raise requests.Timeout("timed out")
        return json.dumps({"jobs": []}), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: ["broken"])
    monkeypatch.setattr(collectors.time, "time", lambda: 1000)
    settings = {"sources": [], "greenhouse_discovery": True}
    collectors.discover(settings, {})
    previous = collectors.get_last_search_result()
    settings["_greenhouse_retry_queue"] = previous["greenhouse_retry_queue"]
    calls.clear()
    collectors.discover(settings, {})
    assert calls == []
    assert (
        collectors.get_last_search_result()["greenhouse_retry_queue"]
        == previous["greenhouse_retry_queue"]
    )


def test_catalog_saves_configured_board_failures_outside_rotation(monkeypatch):
    import requests

    def get(url):
        if "/configured/" in url:
            raise requests.Timeout("timed out")
        return json.dumps({"jobs": []}), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: ["other"])
    settings = {
        "sources": [],
        "greenhouse_discovery": True,
        "ats_boards": [{"source": "greenhouse", "board": "configured"}],
    }
    collectors.discover(settings, {})
    result = collectors.get_last_search_result()
    assert result["greenhouse_retry_queue"][0]["board"] == "configured"
    assert result["greenhouse_failures"][0]["kind"] == "timeout"


def test_catalog_detail_failure_keeps_other_postings_and_schedules_retry(monkeypatch):
    import requests

    def get(url):
        row = {
            "id": 123,
            "internal_job_id": 1,
            "title": "Security Engineer",
            "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/123",
        }
        if url.endswith("/jobs"):
            return json.dumps({"jobs": [row, {**row, "id": 456}]}), url
        if url.endswith("/456"):
            raise requests.Timeout("timed out")
        return json.dumps({**row, "content": "Build security controls."}), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: ["acme"])
    jobs = collectors.discover({"sources": [], "greenhouse_discovery": True}, {})
    result = collectors.get_last_search_result()
    assert len(jobs) == 1
    assert result["greenhouse_failures"][0]["stage"] == "detail"
    assert result["greenhouse_failures"][0]["public_job_id"] == "456"
    assert result["greenhouse_retry_queue"][0]["board"] == "acme"


def test_cancellation_keeps_completed_details_without_advancing_board(monkeypatch):
    stopped = False

    def get(url):
        nonlocal stopped
        row = {
            "id": 123,
            "internal_job_id": 1,
            "title": "Security Engineer",
            "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/123",
        }
        if url.endswith("/jobs"):
            return json.dumps({"jobs": [row, {**row, "id": 456}]}), url
        stopped = True
        return json.dumps({**row, "content": "Build security controls."}), url

    monkeypatch.setattr(collectors, "_get_public", get)
    monkeypatch.setattr(collectors, "greenhouse_boards", lambda: ["acme", "later"])
    checkpoints = []
    jobs = collectors.discover(
        {"sources": [], "greenhouse_discovery": True},
        {},
        cancelled=lambda: stopped,
        checkpoint=checkpoints.append,
    )
    assert len(jobs) == 1
    assert collectors.get_last_search_result()["greenhouse_next_cursor"] == 0
    assert collectors.get_last_search_result()["greenhouse_cancelled"] is True
    assert any(len(snapshot["jobs"]) == 1 for snapshot in checkpoints)
