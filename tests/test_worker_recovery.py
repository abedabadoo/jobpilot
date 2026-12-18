import sqlite3
import threading
from hashlib import sha256

import pytest
from test_api import api


@pytest.fixture
def service(tmp_path, monkeypatch):
    api(tmp_path, monkeypatch)
    from jobpilot import service

    return service


def test_discovery_unlocks_when_finishing_cannot_write_to_disk(service, monkeypatch):
    from jobpilot import collectors

    monkeypatch.setattr(collectors, "discover", lambda *args, **kwargs: [])
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(collectors, "get_last_search_result", lambda: {"sources": []})
    original = service.store.set

    def save(key, value):
        if key == "last_search_result":
            raise sqlite3.OperationalError("disk I/O error")
        return original(key, value)

    monkeypatch.setattr(service.store, "set", save)
    with pytest.raises(sqlite3.OperationalError):
        service.discover_once()
    assert not service.worker["searching"]
    assert service.discovery_lock.acquire(blocking=False)
    service.discovery_lock.release()


def test_discovery_unlocks_when_initial_settings_cannot_be_read(service, monkeypatch):
    monkeypatch.setattr(
        service,
        "settings",
        lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")),
    )
    try:
        service.discover_once()
    except sqlite3.OperationalError:
        pass
    assert not service.worker["searching"]
    assert service.discovery_lock.acquire(blocking=False)
    service.discovery_lock.release()


def test_background_loop_restarts_after_temporary_failure(service, monkeypatch):
    stop = threading.Event()
    monkeypatch.setattr(service, "stop_event", stop)
    monkeypatch.setattr(service, "BACKGROUND_RETRY_SECONDS", 0, raising=False)
    calls = []

    def work():
        calls.append(True)
        if len(calls) == 1:
            raise sqlite3.OperationalError("disk I/O error")
        stop.set()

    service.run_background("discovery", work)
    assert len(calls) == 2
    assert "discovery" not in service.worker["background_errors"]


def test_email_start_failure_does_not_leave_inbox_permanently_busy(service, monkeypatch):
    service.store.set(
        "settings",
        {**service.settings(), "email": {"username": "fixture@example.com", "enabled": True}},
    )
    original = service.store.set

    def save(key, value):
        if key == "email_sync":
            raise sqlite3.OperationalError("disk I/O error")
        return original(key, value)

    monkeypatch.setattr(service.store, "set", save)
    with pytest.raises(sqlite3.OperationalError):
        service._start_email("syncing")
    assert not service.email_task_running.is_set()


def test_resume_start_failure_clears_current_job(service, monkeypatch):
    job = service.store.add_job(
        {"url": "https://example.com/job", "title": "Security Engineer", "company": "Example"}
    )
    monkeypatch.setattr(
        service.store,
        "update_job",
        lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")),
    )
    with pytest.raises(sqlite3.OperationalError):
        service.prepare_job(job["id"])
    assert service.worker["current"] is None


def test_partial_search_progress_lists_other_configured_sources(service, monkeypatch):
    from jobpilot import collectors

    captured = []

    def discover(conf, *args, progress, **kwargs):
        progress({"source": "greenhouse", "status": "running"})
        captured.extend(service.store.get("last_search_result")["sources"])
        return []

    monkeypatch.setattr(collectors, "discover", discover)
    monkeypatch.setattr(collectors, "get_last_errors", lambda: [])
    monkeypatch.setattr(collectors, "get_last_search_result", lambda: {"sources": []})
    service.discover_once()
    indeed = next(row for row in captured if row["source"] == "indeed")
    assert indeed["status"] == "pending"
    assert "wait" in indeed["message"].lower()


def test_rescoring_recovers_only_automatic_verified_email_location_exclusions(service):
    fields = {
        "source": "email",
        "title": "Security Engineer",
        "company": "Example",
        "description": "Monitor cloud security alerts and investigate AWS incidents. " * 3,
        "location": "Remote, USA",
        "is_remote": True,
        "status": "skipped",
        "alert_research": {"state": "verified"},
        "note": "Location does not match the configured city or remote USA preference.",
    }
    automatic = service.store.add_job({"url": "https://example.com/automatic", **fields})
    manual = service.store.add_job(
        {"url": "https://example.com/manual", **fields, "note": "Skipped by user."}
    )
    service.refresh_qualification_scores(service.store.get("profile"), service.settings())
    assert service.store.get_job(automatic["id"])["status"] == "queued"
    assert service.store.get_job(manual["id"])["status"] == "skipped"


def test_failed_initial_preparation_write_preserves_existing_documents(service, monkeypatch):
    job = service.store.add_job(
        {
            "url": "https://example.com/prepared",
            "title": "Security Engineer",
            "status": "prepared",
            "documents": {"resumeforge_pdf": "previous-checked.pdf"},
        }
    )
    original = service.store.update_job
    calls = []

    def update(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return original(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_job", update)
    with pytest.raises(sqlite3.OperationalError):
        service.prepare_job(job["id"])
    saved = service.store.get_job(job["id"])
    assert saved["status"] == "prepared"
    assert saved["documents"] == job["documents"]
    assert service.worker["current"] is None


def test_completed_resume_is_recovered_after_database_writes_resume_without_rebuilding(
    service, monkeypatch
):
    job = service.store.add_job(
        {
            "url": "https://example.com/recover",
            "title": "Security Engineer",
            "company": "Example",
            "description": "Monitor AWS security alerts. " * 5,
            "fit": 90,
            "status": "queued",
        }
    )
    path = service.DATA / "applications" / "recover" / "resume.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"%PDF-checked-resume")
    result = {
        "status": "ready",
        "workspace": service.resumeforge_bridge.workspace_path(service.DATA, job).name,
        "path": str(path),
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }
    builds = []
    monkeypatch.setattr(
        service.resumeforge_bridge, "build_resume", lambda *a: builds.append(True) or result
    )
    original = service.store.update_job
    writes = []

    def unavailable_after_start(*args, **kwargs):
        writes.append(True)
        if len(writes) > 1:
            raise sqlite3.OperationalError("disk I/O error")
        return original(*args, **kwargs)

    monkeypatch.setattr(service.store, "update_job", unavailable_after_start)
    with pytest.raises(sqlite3.OperationalError):
        service.prepare_job(job["id"])
    assert service.store.get_job(job["id"])["status"] == "preparing"
    monkeypatch.setattr(service.store, "update_job", original)
    service.process_document_queue()
    saved = service.store.get_job(job["id"])
    assert saved["status"] == "prepared"
    assert saved["documents"]["resumeforge_pdf"] == str(path)
    assert len(builds) == 1
