import json

from jobpilot.application_sync import synchronize
from jobpilot.store import Store

DESCRIPTION = """The cybersecurity engineer monitors enterprise infrastructure and reviews
alerts from production endpoints. Investigate security incidents, prioritize containment,
and communicate findings to the operations team. Coordinate vulnerability remediation
and verify fixes with application owners. Maintain reliable access controls and document
changes with enough detail to support an audit. Configure logging for production systems
and work with support teams to diagnose outages. Report recurring issues and document
how the team can recognize them earlier. The role also helps improve cloud infrastructure
and provides operational support during an on-call rotation. Applicants should have
practical experience investigating incidents, administering network controls, and
maintaining production workloads. Experience with identity and access management,
monitoring platforms, and vulnerability assessment is useful. Team members work with
engineering and business stakeholders to investigate security risks and deliver practical
improvements across the company."""


def listing(**changes):
    return {
        "url": "https://indeed.com/viewjob?jk=example",
        "title": "Cybersecurity Engineer",
        "company": "Example Security",
        "location": "Cincinnati, OH, USA",
        "posted_at": "2026-12-18",
        "source": "indeed",
        "description": DESCRIPTION,
        **changes,
    }


def devices(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    return Store(tmp_path / "pc.sqlite"), Store(tmp_path / "mac.sqlite"), folder


def test_existing_application_is_shared_without_documents_or_personal_profile(tmp_path):
    pc, mac, folder = devices(tmp_path)
    pc.set("profile", {"email": "private@example.com"})
    row = pc.add_job(listing(status="applied", applied=True, applied_at="2026-12-19T15:00:00Z"))
    other = mac.add_job(
        listing(documents={"resumeforge_pdf": "/private/documents/resume.pdf"}, status="prepared")
    )
    synchronize(pc, folder)
    result = synchronize(mac, folder)

    assert result["peers"] == 1
    assert mac.get_job(other["id"])["applied_at"] == "2026-12-19T15:00:00+00:00"
    assert mac.get_job(other["id"])["documents"] == other["documents"]
    assert mac.get_job(other["id"])["status"] == "applied"
    assert pc.get_job(row["id"])["status"] == "applied"
    snapshots = [json.loads(path.read_text()) for path in folder.glob("*.json")]
    assert sorted(len(packet["events"]) for packet in snapshots) == [0, 1]
    outgoing = json.dumps(snapshots)
    assert all(
        secret not in outgoing
        for secret in (
            "private@example.com",
            "resume.pdf",
            DESCRIPTION,
            "indeed.com",
            "Example Security",
        )
    )


def test_cross_site_copy_found_after_offline_sync_is_already_applied(tmp_path):
    pc, mac, folder = devices(tmp_path)
    saved = pc.add_job(listing())
    pc.mark_applied(saved["id"], True)
    synchronize(pc, folder)
    synchronize(mac, folder)
    mirror = mac.add_job(
        listing(
            company="Example Security, Inc.",
            url="https://www.linkedin.com/jobs/view/101",
            source="linkedin",
            location="Cincinnati, OH",
            description="About the job\n\n" + DESCRIPTION,
            posted_at="2026-12-15",
        )
    )

    assert mirror["status"] == "applied"
    assert mac.get_job(mirror["id"])["status"] == "applied"
    assert mac.metrics()["applied"] == 1


def test_move_back_on_either_device_wins_and_an_old_snapshot_cannot_undo_it(tmp_path):
    pc, mac, folder = devices(tmp_path)
    first = pc.add_job(listing(status="prepared", documents={"pdf": "checked.pdf"}))
    second = mac.add_job(listing())
    pc.mark_applied(first["id"], True)
    synchronize(pc, folder)
    snapshot = next(folder.glob("*.json"))
    stale = snapshot.read_bytes()
    synchronize(mac, folder)
    mac.mark_applied(second["id"], False)
    synchronize(mac, folder)
    synchronize(pc, folder)
    assert pc.get_job(first["id"])["status"] == "prepared"
    assert pc.get_job(first["id"])["documents"] == first["documents"]

    snapshot.write_bytes(stale)
    synchronize(mac, folder)
    synchronize(pc, folder)
    assert not mac.get_job(second["id"])["applied"]
    assert not pc.get_job(first["id"])["applied"]


def test_distinct_requisition_and_repost_are_not_suppressed(tmp_path):
    pc, mac, folder = devices(tmp_path)
    saved = pc.add_job(listing(employer_requisition_id="REQ-505"))
    pc.mark_applied(saved["id"], True)
    synchronize(pc, folder)
    synchronize(mac, folder)
    for case in (
        {"url": "https://linkedin.com/jobs/view/101", "employer_requisition_id": "REQ-780"},
        {"url": "https://linkedin.com/jobs/view/102", "posted_at": "2026-11-14"},
    ):
        job = mac.add_job(listing(**case))
        assert job["status"] == "queued"


def test_corrupt_peer_file_keeps_previous_application_history_and_recovers(tmp_path):
    pc, mac, folder = devices(tmp_path)
    first, second = pc.add_job(listing()), mac.add_job(listing())
    pc.mark_applied(first["id"], True)
    synchronize(pc, folder)
    peer = next(folder.glob("*.json"))
    synchronize(mac, folder)
    peer.write_text("{broken")
    result = synchronize(mac, folder)
    assert result["unreadable"] == 1
    assert mac.get_job(second["id"])["status"] == "applied"

    pc.mark_applied(first["id"], False)
    synchronize(pc, folder)
    assert synchronize(mac, folder)["unreadable"] == 0
    assert mac.get_job(second["id"])["status"] == "queued"


def test_active_job_is_reconciled_when_its_preparation_finishes(tmp_path):
    pc, mac, folder = devices(tmp_path)
    first, second = pc.add_job(listing()), mac.add_job(listing(status="preparing"))
    pc.mark_applied(first["id"], True)
    synchronize(pc, folder)
    synchronize(mac, folder)
    assert mac.get_job(second["id"])["status"] == "preparing"
    mac.update_job(second["id"], status="prepared", documents={"pdf": "local.pdf"})
    synchronize(mac, folder)
    assert mac.get_job(second["id"])["status"] == "applied"
    assert mac.get_job(second["id"])["documents"] == {"pdf": "local.pdf"}


def test_connected_devices_keep_both_offline_marks_and_respect_a_slow_clock(tmp_path, monkeypatch):
    pc, mac, folder = devices(tmp_path)
    posting_a, posting_b = (
        listing(),
        listing(title="Junior Network Engineer", url="https://indeed.com/viewjob?jk=another"),
    )
    a_on_pc, b_on_pc = pc.add_job(posting_a), pc.add_job(posting_b)
    a_on_mac, b_on_mac = mac.add_job(posting_a), mac.add_job(posting_b)
    pc.mark_applied(a_on_pc["id"], True)
    mac.mark_applied(b_on_mac["id"], True)
    synchronize(pc, folder)
    synchronize(mac, folder)
    synchronize(pc, folder)
    assert pc.get_job(b_on_pc["id"])["status"] == "applied"
    assert mac.get_job(a_on_mac["id"])["status"] == "applied"

    monkeypatch.setattr(mac, "now", lambda: "2025-12-01T00:00:00+00:00")
    mac.mark_applied(a_on_mac["id"], False)
    synchronize(mac, folder)
    synchronize(pc, folder)
    assert pc.get_job(a_on_pc["id"])["status"] == "queued"
    assert pc.get_job(b_on_pc["id"])["status"] == "applied"


def test_connect_and_sync_are_explicit_authenticated_actions(tmp_path, monkeypatch):
    from test_api import api

    client = api(tmp_path, monkeypatch)
    from jobpilot import service

    folder = tmp_path / "private"
    folder.mkdir()
    job = service.store.add_job(listing())
    service.store.mark_applied(job["id"], True)
    assert not list(folder.iterdir())
    assert client.post("/api/application-sync", json={"folder": str(folder)}).status_code == 403
    token = client.get("/api/session").json()["token"]
    headers = {"X-JobPilot-Token": token}
    assert (
        client.post(
            "/api/application-sync", headers=headers, json={"folder": "relative"}
        ).status_code
        == 400
    )
    result = client.post("/api/application-sync", headers=headers, json={"folder": str(folder)})
    assert result.json()["application_sync"]["state"] == "waiting"
    assert client.post("/api/application-sync/now", headers=headers, json={}).status_code == 200
    service.sync_application_history_once()
    assert len(list(folder.glob("*.json"))) == 1
    assert client.get("/api/state?include_keywords=false").json()["application_sync"]["synced_at"]

    assert (
        client.post("/api/application-sync", headers=headers, json={"folder": ""}).status_code
        == 200
    )
    service.sync_application_history_once()
    assert service.store.get_job(job["id"])["applied"]
