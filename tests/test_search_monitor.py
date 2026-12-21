from datetime import datetime, timedelta, timezone

import pytest
from test_api import api


@pytest.fixture
def monitor_api(tmp_path, monkeypatch):
    client = api(tmp_path, monkeypatch)
    from jobpilot import service

    moment = datetime(2026, 10, 27, 15, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(service, "_search_clock", lambda: moment, raising=False)
    headers = {"X-JobPilot-Token": client.get("/api/session").json()["token"]}
    return service, client, headers


@pytest.mark.parametrize("route", ["/api/settings", "/api/control"])
def test_enabling_monitoring_requests_an_immediate_check(monitor_api, route):
    service, client, headers = monitor_api
    service.store.set("last_search", "2026-10-27T14:59:00+00:00")
    result = client.post(route, headers=headers, json={"search_enabled": True})
    assert result.status_code == 200
    assert service.search_requested.is_set()
    monitor = client.get("/api/state").json()["search_monitor"]
    assert monitor["enabled"] is True
    assert monitor["next_search_at"] == "2026-10-27T15:00:00+00:00"


def test_interval_changes_update_next_check_without_an_old_deadline(monitor_api):
    service, client, headers = monitor_api
    service.store.set("last_search", "2026-10-27T14:52:00+00:00")
    service.store.set("settings", {**service.settings(), "search_enabled": True})
    client.post("/api/settings", headers=headers, json={"search_interval_minutes": 10})
    monitor = client.get("/api/state").json()["search_monitor"]
    assert monitor["interval_minutes"] == 10
    assert monitor["next_search_at"] == "2026-10-27T15:02:00+00:00"
    client.post("/api/settings", headers=headers, json={"search_interval_minutes": 5})
    assert service.search_due() is True


def test_pause_clears_pending_monitoring_but_keeps_manual_search_available(monitor_api):
    service, client, headers = monitor_api
    client.post("/api/control", headers=headers, json={"search_enabled": True})
    client.post("/api/control", headers=headers, json={"search_enabled": False})
    assert not service.search_requested.is_set()
    monitor = client.get("/api/state").json()["search_monitor"]
    assert monitor["enabled"] is False
    assert monitor["next_search_at"] is None
    assert not service.search_due()
    client.post("/api/control", headers=headers, json={"action": "search"})
    assert service.search_due()
    assert not service.settings()["search_enabled"]


def test_minimum_fit_cannot_hide_eighty_plus_resume_roles(monitor_api, monkeypatch):
    service, client, headers = monitor_api
    response = client.post("/api/settings", headers=headers, json={"min_fit": 100})
    assert response.status_code == 200
    assert service.settings()["min_fit"] == 80
    monkeypatch.setattr(service, "qualification_assessment", lambda *_: (80, {}))
    classified = service.classify_job(
        posting("always-kept", posted_at=service.store.now()),
        service.store.get("profile"),
        service.settings(),
    )
    assert classified["fit"] == 80
    assert classified["status"] != "skipped"


def test_active_search_does_not_advertise_a_second_overlapping_check(monitor_api):
    service, client, _ = monitor_api
    service.worker["searching"] = True
    service.search_requested.set()
    service.store.set("settings", {**service.settings(), "search_enabled": True})
    assert client.get("/api/state").json()["search_monitor"]["next_search_at"] is None
    assert not service.search_due()


def posting(slug, **changes):
    return {
        "url": f"https://example.com/jobs/{slug}",
        "title": "Security Engineer",
        "company": "Example Systems",
        "source": "indeed",
        "location": "Cincinnati, OH",
        "description": "Maintain AWS security controls, review IAM policies, investigate alerts, and automate audit evidence in Python.",
        **changes,
    }


def test_greenhouse_scan_cursor_and_new_boards_persist(monitor_api, monkeypatch):
    service, _, _ = monitor_api
    from jobpilot import collectors

    service.store.add_job(
        posting("existing", url="https://job-boards.greenhouse.io/existingboard/jobs/123")
    )
    seen = []
    monkeypatch.setattr(collectors, "discover", lambda conf, _, **kwargs: seen.append(conf) or [])
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(
        collectors,
        "get_last_search_result",
        lambda: {
            "sources": [],
            "greenhouse_next_cursor": 1000,
            "greenhouse_learned_boards": ["newemployer"],
            "search_title_next_cursor": 8,
        },
    )
    service.discover_once()
    assert seen[0]["_greenhouse_cursor"] == 0
    assert seen[0]["_greenhouse_learned_boards"] == ["existingboard"]
    assert service.store.get("greenhouse_cursor") == 1000
    assert service.store.get("greenhouse_learned_boards") == ["existingboard", "newemployer"]
    assert service.store.get("search_title_cursor") == 8
    service.discover_once()
    assert seen[1]["_greenhouse_cursor"] == 1000
    assert seen[1]["_greenhouse_learned_boards"] == ["existingboard", "newemployer"]
    assert seen[1]["_search_title_cursor"] == 8


def test_existing_open_jobs_receive_revised_fit_scores(monitor_api, monkeypatch):
    service, _, _ = monitor_api
    from jobpilot import collectors

    service.store.set("settings", {**service.settings(), "target_roles": ["Security Engineer"]})
    junior = service.store.add_job(
        posting(
            "three-years",
            fit=90,
            description="3+ years of experience in cloud security. Maintain AWS controls and investigate security alerts.",
        )
    )
    senior = service.store.add_job(
        posting(
            "seven-years",
            title="Senior Security Engineer",
            fit=90,
            description="7+ years of experience in cloud security. Maintain AWS controls and investigate security alerts.",
        )
    )
    monkeypatch.setattr(collectors, "discover", lambda *_, **kwargs: [])
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(collectors, "get_last_search_result", lambda: {"sources": []})
    service.discover_once()
    assert service.store.get_job(junior["id"])["fit"] > service.store.get_job(senior["id"])["fit"]


def test_saved_opportunity_reassessment_keeps_documents_and_applied_history(monitor_api):
    service, client, _ = monitor_api
    posted = service.store.now()
    foreign = service.store.add_job(
        posting(
            "foreign",
            title="Security Engineer",
            posted_at=posted,
            location="Remote - United Kingdom",
            status="prepared",
            fit=95,
            documents={"resumeforge_pdf": "existing-proof.pdf"},
        )
    )
    applied = service.store.add_job(
        posting(
            "applied",
            title="Cloud Engineer (Nutanix NC2)",
            posted_at=posted,
            location="Remote, USA",
            status="applied",
            applied=True,
            applied_at=posted,
            fit=98,
            description="Required Qualifications\nHands-on configuration and deployment of Nutanix Cloud Clusters (NC2): 2 years (Required).",
            documents={"resumeforge_pdf": "checked.pdf"},
        )
    )
    assert service.refresh_qualification_scores(service.store.get("profile"), service.settings())
    jobs = {j["id"]: j for j in client.get("/api/state?include_keywords=false").json()["jobs"]}
    assert jobs[foreign["id"]]["hidden_opportunity"]
    assert jobs[foreign["id"]]["fit"] == 0
    assert jobs[foreign["id"]]["documents"] == foreign["documents"]
    saved = jobs[applied["id"]]
    assert saved["applied"] and saved["applied_at"] == applied["applied_at"]
    assert saved["documents"] == applied["documents"] and saved["fit"] <= 70


def test_search_summary_explains_new_existing_filtered_and_removed_records(
    monitor_api, monkeypatch
):
    service, client, _ = monitor_api
    from jobpilot import collectors

    service.store.set("settings", {**service.settings(), "min_fit": 0})
    existing = posting("existing")
    service.store.add_job(existing)
    removed = service.store.add_job(posting("removed"))
    service.store.remove_job(removed["id"])
    records = [
        posting("new"),
        existing,
        posting("removed"),
        posting("unrelated", title="Store Manager"),
    ]
    monkeypatch.setattr(collectors, "discover", lambda *_, **kwargs: records)
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(
        collectors, "get_last_search_result", lambda: {"sources": []}, raising=False
    )
    service.discover_once()
    result = client.get("/api/state").json()["search_monitor"]["last_result"]
    assert {
        key: result[key] for key in ["checked", "imported", "existing", "filtered", "removed"]
    } == {"checked": 4, "imported": 1, "existing": 1, "filtered": 1, "removed": 1}
    source = next(row for row in result["sources"] if row["source"] == "indeed")
    assert source["checked"] == 4
    assert source["imported"] == 1
    assert len(service.store.jobs()) == 2


def test_partial_source_saves_cards_without_generic_problem_spam(monitor_api, monkeypatch):
    service, client, _ = monitor_api
    from jobpilot import collectors

    monkeypatch.setattr(
        collectors,
        "discover",
        lambda *_, **kwargs: [
            posting("card", source="linkedin", description="", description_missing=True)
        ],
    )
    monkeypatch.setattr(
        collectors,
        "get_last_errors",
        lambda: [
            {
                "source": "linkedin",
                "note": "Description unavailable; review required: https://example.com/jobs/card",
            }
        ],
    )
    monkeypatch.setattr(
        collectors,
        "get_last_search_result",
        lambda: {
            "sources": [
                {
                    "source": "linkedin",
                    "status": "partial",
                    "message": "Job cards saved; descriptions require opening the posting.",
                    "url": "https://www.linkedin.com/jobs/",
                }
            ]
        },
        raising=False,
    )
    service.discover_once()
    state = client.get("/api/state").json()
    assert len(state["jobs"]) == 1
    assert state["jobs"][0]["status"] == "needs_review"
    assert state["problems"] == []
    row = next(
        row
        for row in state["search_monitor"]["last_result"]["sources"]
        if row["source"] == "linkedin"
    )
    assert row["status"] == "partial"
    assert row["imported"] == 1


def test_failed_search_advances_schedule_instead_of_retrying_each_second(monitor_api, monkeypatch):
    service, client, _ = monitor_api
    from jobpilot import collectors

    service.store.set(
        "settings", {**service.settings(), "search_enabled": True, "search_interval_minutes": 5}
    )

    def unavailable(*_, **kwargs):
        raise RuntimeError("Network unavailable")

    monkeypatch.setattr(collectors, "discover", unavailable)
    service.discover_once()
    monitor = client.get("/api/state").json()["search_monitor"]
    assert monitor["last_search_at"] == "2026-10-27T15:00:00+00:00"
    assert monitor["next_search_at"] == "2026-10-27T15:05:00+00:00"
    assert monitor["last_result"]["status"] == "error"
    assert not service.search_due()


def test_search_repairs_an_existing_alert_that_correct_metadata_now_filters(
    monitor_api, monkeypatch
):
    service, _, _ = monitor_api
    from jobpilot import collectors

    old = service.store.add_job(
        posting("old-alert", source="email", status="needs_review", description_missing=True)
    )
    corrected = posting(
        "old-alert",
        source="email",
        title="Retail Store Manager",
        alert_metadata_version=1,
        description_missing=True,
    )
    monkeypatch.setattr(collectors, "discover", lambda *_, **kwargs: [corrected])
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(collectors, "get_last_search_result", lambda: {"sources": []})
    service.discover_once()
    saved = service.store.get_job(old["id"])
    assert saved["title"] == "Retail Store Manager"
    assert saved["status"] == "skipped"
    assert saved["fit"] == 0
    assert len(service.store.jobs()) == 1


def test_saved_fit_decays_without_search_and_preserves_first_discovery(monitor_api):
    service, _, _ = monitor_api
    now = datetime.now(timezone.utc)
    first = (now - timedelta(days=5)).isoformat()
    row = service.store.add_job(
        posting("undated-decay", posted_at=None, created_at=first, qualification_fit=100, fit=100)
    )
    assert row["fit"] == 80
    assert row["fit_recency_basis"] == "estimated"
    assert row["posted_at"] is None
    refreshed = service.store.add_job(posting("undated-decay", posted_at=None))
    assert refreshed["created_at"] == first
    assert refreshed["fit"] == 80
    verified = service.store.add_job(posting("undated-decay", posted_at=now.isoformat()))
    assert verified["fit"] == 100
    assert verified["fit_recency_basis"] == "posted"
    assert verified["created_at"] == first
    assert service._automatic_resume_due(verified)
    service.store.update_job(row["id"], posted_at=(now - timedelta(days=8)).isoformat())
    assert service.store.get_job(row["id"])["fit"] == 80
    aged = service.store.update_job(row["id"], qualification_fit=90)
    assert aged["fit"] == 72
    assert not service._automatic_resume_due(aged)


def test_filtered_rediscovery_recovers_date_without_removing_role(monitor_api, monkeypatch):
    service, _, _ = monitor_api
    from jobpilot import collectors

    service.store.set("settings", {**service.settings(), "min_fit": 80})
    saved = service.store.add_job(posting("recover-date", posted_at=None))
    date = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    monkeypatch.setattr(
        collectors, "discover", lambda *_, **kwargs: [posting("recover-date", posted_at=date)]
    )
    monkeypatch.setattr(service, "score_job", lambda *_: 50)
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(collectors, "get_last_search_result", lambda: {"sources": []})
    service.discover_once()
    job = service.store.get_job(saved["id"])
    assert job["posted_at"] == date
    assert job["created_at"] == saved["created_at"]
    assert job["status"] == saved["status"]


def test_discovery_checkpoints_jobs_cursor_retry_and_cancel(monitor_api, monkeypatch):
    service, client, headers = monitor_api
    from jobpilot import collectors

    retry = [{"board": "recoverable", "attempts": 1, "next_retry_at": 42, "kind": "timeout"}]
    job = posting("checkpointed")

    def discover(conf, profile, *, progress, checkpoint, cancelled):
        assert conf["_greenhouse_retry_queue"] == []
        checkpoint({"greenhouse_next_cursor": 17, "greenhouse_retry_queue": retry, "jobs": [job]})
        assert service.store.jobs()[0]["title"] == job["title"]
        assert service.store.get("greenhouse_cursor") == 17
        progress({"source": "greenhouse", "status": "running", "message": "Checked 17 boards"})
        assert service.store.get("last_search_result")["status"] == "running"
        assert (
            client.post(
                "/api/control", headers=headers, json={"action": "cancel_search"}
            ).status_code
            == 200
        )
        assert cancelled()
        return [job]

    monkeypatch.setattr(collectors, "discover", discover)
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(
        collectors, "get_last_search_result", lambda: {"sources": [], "greenhouse_cancelled": True}
    )
    service.discover_once()
    assert service.store.get("greenhouse_retry_queue") == retry
    result = service.store.get("last_search_result")
    assert result["status"] == "cancelled"
    assert result["imported"] == 1 and result["checked"] == 1
    assert not service.worker["searching"]


def test_drain_preserves_preferences_and_stops_new_work(monitor_api):
    service, client, headers = monitor_api
    service.store.set("settings", {**service.settings(), "search_enabled": True})
    before = service.store.get("settings")
    assert client.post("/api/control", headers=headers, json={"action": "drain"}).status_code == 200
    assert not service.search_due()
    assert service.store.get("settings") == before
    assert client.get("/api/health").json()["draining"]
    assert (
        client.post("/api/control", headers=headers, json={"action": "cancel_drain"}).status_code
        == 200
    )
    assert service.store.get("settings") == before


@pytest.mark.parametrize("action", ["drain", "shutdown"])
def test_maintenance_rejects_new_email_and_cover_tasks(monitor_api, action):
    service, client, headers = monitor_api
    job = service.store.add_job(posting("maintenance"))
    assert (
        client.post(
            "/api/control", headers=headers, json={"action": action, "preserve_preferences": True}
        ).status_code
        == 200
    )
    for route in ("/api/email/sync", f"/api/jobs/{job['id']}/cover-letter"):
        response = client.post(route, headers=headers, json={"action": "generate", "revision": 0})
        assert response.status_code == 409
        assert "maintenance" in response.json()["detail"].lower()
    assert not service.email_task_running.is_set()
