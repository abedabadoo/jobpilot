import hashlib
import json
import os
from pathlib import Path

import pytest

from jobpilot import resumeforge_bridge as bridge


def master_draft(path: Path):
    path.mkdir(parents=True)
    draft = {
        "version": 2,
        "profile": {
            "name": "Jordan Morgan",
            "contact": "jordan@example.com",
            "roles": [
                {
                    "id": "role-1",
                    "company": "Example Co",
                    "title": "Analyst",
                    "dates": "2024–2025",
                    "bullets": [{"id": "fact-1", "text": "Reviewed operational alerts."}],
                }
            ],
        },
        "settings": {"provider": "none", "draft_mode": "grounded"},
        "job_description": "An unrelated saved posting",
        "edit_request": "Keep my custom note",
    }
    (path / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
    return draft


def role(description="Monitor cloud services and respond to incidents."):
    return {
        "id": 42,
        "title": "Operations Specialist",
        "company": "Example Games",
        "description": description,
        "keywords": {"terms": ["Linux", "Incident response"]},
    }


def run_result(workspace: Path, run_id: str, *, status="ready", pdf=b"%PDF-1.4\nexample\n"):
    folder = workspace / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "resume.pdf").write_bytes(pdf)
    result = {
        "status": status,
        "report": {
            "geometry_passed": True,
            "quality_review": {"passed": True},
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
        },
    }
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return folder


def test_role_workspace_uses_saved_resumeforge_profile_without_overwriting_edits(tmp_path):
    source = tmp_path / "resumeforge-master"
    original = master_draft(source)
    data = tmp_path / "jobpilot-data"
    first = bridge.prepare_workspace(data, role(), master_dir=source)
    imported = json.loads((first / "draft.json").read_text(encoding="utf-8"))
    assert imported["profile"] == original["profile"]
    assert imported["settings"] == {**original["settings"], "workflow_mode": "professional"}
    assert "Operations Specialist" in imported["job_description"]
    assert "Monitor cloud services" in imported["job_description"]
    assert imported["keywords"] == ""  # Auto-discovered terms are not user-reviewed priorities
    assert "unrelated saved posting" not in imported["job_description"]
    assert imported["analyzed"] is False
    imported["edit_request"] = "My edits for this role"
    (first / "draft.json").write_text(json.dumps(imported), encoding="utf-8")

    assert bridge.prepare_workspace(data, role(), master_dir=source) == first
    assert json.loads((first / "draft.json").read_text(encoding="utf-8"))["edit_request"] == (
        "My edits for this role"
    )
    changed = bridge.prepare_workspace(data, role("A revised posting."), master_dir=source)
    assert changed != first
    assert first.is_dir()
    assert json.loads((source / "draft.json").read_text(encoding="utf-8")) == original


def test_automatic_build_lets_resumeforge_rank_full_posting(tmp_path, monkeypatch):
    """JobPilot's lexical hints must never masquerade as user-reviewed priorities."""
    source = tmp_path / "resumeforge-master"
    master_draft(source)
    captured = {}

    def run(request, run_dir):
        captured["request"] = request
        run_dir.mkdir(parents=True)
        content = b"%PDF-1.4\nfictional checked resume\n"
        (run_dir / "resume.pdf").write_bytes(content)
        return {"status": "ready", "report": {"pdf_sha256": hashlib.sha256(content).hexdigest()}}

    def export_checked(run_dir, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"%PDF-1.4\nfictional checked resume\n")

    from resumeforge import desktop_support, engine

    monkeypatch.setattr(bridge, "master_workspace", lambda: source)
    monkeypatch.setattr(bridge, "downloads_folder", lambda job: tmp_path / "exports")
    monkeypatch.setattr(engine, "run", run)
    monkeypatch.setattr(desktop_support, "export_checked", export_checked)

    result = bridge.build_resume(tmp_path / "jobpilot-data", role())

    assert result["status"] == "ready"
    from resumeforge.workflow_support import input_signature

    draft = json.loads(
        (bridge.workspace_path(tmp_path / "jobpilot-data", role()) / "draft.json").read_text(
            encoding="utf-8"
        )
    )
    assert draft["last_run"] == result["run_id"]
    assert draft["result_signature"] == input_signature(draft)
    assert (
        Path(result["path"]).parent.name
        == bridge.workspace_path(tmp_path / "jobpilot-data", role()).name
    )
    assert Path(result["path"]).name == "Alnajjar_Resume.pdf"
    request = captured["request"]
    assert request.keywords == []
    assert request.reviewed_priorities is None
    assert "Operations Specialist" in request.job_description
    assert "Linux, Incident response" not in request.job_description


def test_reopening_an_existing_held_run_restores_its_preview(tmp_path):
    master = tmp_path / "master"
    master_draft(master)
    data = tmp_path / "data"
    workspace = bridge.prepare_workspace(data, role(), master_dir=master)
    run_id = "c" * 32
    folder = run_result(workspace, run_id, status="needs_content")
    (folder / "preview.pdf").write_bytes(b"%PDF-1.4\nfictional preview\n")

    assert bridge.prepare_workspace(data, role(), master_dir=master) == workspace
    assert json.loads((workspace / "draft.json").read_text())["last_run"] == run_id
    assert bridge.checked_run(workspace)["status"] == "needs_content"


@pytest.mark.parametrize("version", ["0.4.8", "0.4.9", "0.4.10"])
def test_legacy_automatic_resume_stays_checked_on_reopen(tmp_path, version):
    master = tmp_path / "master"
    master_draft(master)
    data = tmp_path / "data"
    workspace = bridge.prepare_workspace(data, role(), master_dir=master)
    folder = run_result(workspace, "b" * 32)
    path = workspace / "draft.json"
    draft = json.loads(path.read_text(encoding="utf-8"))
    draft["last_run"] = folder.name
    fields = (
        "profile",
        "settings",
        "job_description",
        "keywords",
        "edit_request",
        "job_company",
        "job_title",
        "applicant_preferences",
    )
    original_inputs = {**{key: draft.get(key) for key in fields}, "engine_version": version}
    draft["result_signature"] = hashlib.sha256(
        json.dumps(original_inputs, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    path.write_text(json.dumps(draft), encoding="utf-8")
    before = (folder / "resume.pdf").read_bytes()

    bridge.prepare_workspace(data, role(), master_dir=master)
    assert bridge.checked_run(workspace)["status"] == "ready"
    assert (folder / "resume.pdf").read_bytes() == before

    draft["edit_request"] = "Prioritize incident response instead of deployments."
    path.write_text(json.dumps(draft), encoding="utf-8")
    assert bridge.checked_run(workspace)["status"] == "outdated"


def test_automatic_run_does_not_export_after_editor_saves_new_input(tmp_path, monkeypatch):
    from resumeforge import engine

    master = tmp_path / "master"
    master_draft(master)
    data = tmp_path / "data"
    job = role()
    workspace = bridge.prepare_workspace(data, job, master_dir=master)
    draft_path = workspace / "draft.json"
    edited = {
        **json.loads(draft_path.read_text(encoding="utf-8")),
        "edit_request": "New instructions",
    }

    def run(*_):
        draft_path.write_text(json.dumps(edited), encoding="utf-8")
        return {"status": "ready"}

    monkeypatch.setattr(engine, "run", run)
    assert bridge.build_resume(data, job)["status"] == "needs_review"
    assert json.loads(draft_path.read_text(encoding="utf-8")) == edited


def test_role_workspace_needs_a_real_posting_and_saved_profile(tmp_path):
    source = tmp_path / "master"
    master_draft(source)
    with pytest.raises(ValueError, match="description"):
        bridge.prepare_workspace(tmp_path, role(""), master_dir=source)
    with pytest.raises(FileNotFoundError, match="ResumeForge"):
        bridge.prepare_workspace(tmp_path, role(), master_dir=tmp_path / "missing")


def test_checked_run_uses_latest_ready_report_and_matching_pdf(tmp_path):
    workspace = tmp_path / "role"
    older = run_result(workspace, "a" * 32)
    newer = run_result(workspace, "b" * 32)
    newest = (older / "result.json").stat().st_mtime_ns + 2_000_000_000
    os.utime(newer / "result.json", ns=(newest, newest))
    found = bridge.checked_run(workspace)
    assert found["status"] == "ready"
    assert found["run_id"] == "b" * 32
    assert found["pdf"] == newer / "resume.pdf"
    assert found["sha256"] == hashlib.sha256((newer / "resume.pdf").read_bytes()).hexdigest()
    assert older.is_dir()


@pytest.mark.parametrize("status", ["needs_content", "needs_review", "failed"])
def test_incomplete_run_cannot_supply_checked_pdf(tmp_path, status):
    workspace = tmp_path / "role"
    run_result(workspace, "c" * 32, status=status)
    found = bridge.checked_run(workspace)
    assert found["status"] == status
    assert "pdf" not in found


def test_checked_run_rejects_tampered_pdf_or_failed_checks(tmp_path):
    workspace = tmp_path / "role"
    folder = run_result(workspace, "d" * 32)
    (folder / "resume.pdf").write_bytes(b"%PDF-1.4\ntampered\n")
    with pytest.raises(ValueError, match="changed"):
        bridge.checked_run(workspace)
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    result["report"]["pdf_sha256"] = hashlib.sha256(
        (folder / "resume.pdf").read_bytes()
    ).hexdigest()
    result["report"]["quality_review"]["passed"] = False
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
    with pytest.raises(ValueError, match="checks"):
        bridge.checked_run(workspace)


def test_checked_run_rejects_malformed_report_and_oversized_pdf(tmp_path):
    workspace = tmp_path / "role"
    folder = run_result(workspace, "f" * 32)
    (folder / "result.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="report"):
        bridge.checked_run(workspace)
    run_result(workspace, "f" * 32)
    with (folder / "resume.pdf").open("r+b") as output:
        output.truncate(15 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="large"):
        bridge.checked_run(workspace)


def test_checked_run_rejects_pdf_escape(tmp_path):
    workspace = tmp_path / "role"
    folder = run_result(workspace, "e" * 32)
    outside = tmp_path / "elsewhere.pdf"
    outside.write_bytes((folder / "resume.pdf").read_bytes())
    (folder / "resume.pdf").unlink()
    try:
        (folder / "resume.pdf").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Creating symlinks is unavailable")
    with pytest.raises(ValueError, match="workspace"):
        bridge.checked_run(workspace)


def test_open_editor_passes_workspace_as_arguments_without_shell(tmp_path, monkeypatch):
    executable = tmp_path / "ResumeForge.exe"
    executable.write_bytes(b"binary")
    workspace = tmp_path / "role workspace"
    workspace.mkdir()
    calls = []
    monkeypatch.setattr(
        bridge.subprocess, "Popen", lambda *args, **kwargs: calls.append((args, kwargs))
    )
    bridge.open_editor(executable, workspace)
    assert calls[0][0][0] == [str(executable), "--data-dir", str(workspace)]
    assert calls[0][1]["shell"] is False


def test_saved_input_change_invalidates_previous_ready_run(tmp_path):
    workspace = tmp_path / "role"
    folder = run_result(workspace, "1" * 32)
    draft = workspace / "draft.json"
    draft.write_text(json.dumps({"last_run": None}), encoding="utf-8")
    after = (folder / "result.json").stat().st_mtime_ns + 2_000_000_000
    os.utime(draft, ns=(after, after))
    assert bridge.checked_run(workspace)["status"] == "outdated"

    draft.write_text(json.dumps({"last_run": folder.name}), encoding="utf-8")
    os.utime(draft, ns=(after, after))
    assert bridge.checked_run(workspace)["status"] == "ready"


def test_new_run_after_saved_draft_is_ready_without_saved_run_reference(tmp_path):
    workspace = tmp_path / "role"
    folder = run_result(workspace, "2" * 32)
    draft = workspace / "draft.json"
    draft.write_text(json.dumps({"last_run": None}), encoding="utf-8")
    before = (folder / "result.json").stat().st_mtime_ns - 2_000_000_000
    os.utime(draft, ns=(before, before))
    assert bridge.checked_run(workspace)["status"] == "ready"


def test_existing_role_workspace_cannot_redirect_to_master(tmp_path):
    master = tmp_path / "master"
    master_draft(master)
    jobpilot_data = tmp_path / "data"
    workspace = bridge.workspace_path(jobpilot_data, role())
    workspace.parent.mkdir(parents=True)
    try:
        workspace.symlink_to(master, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Creating symlinks is unavailable")
    with pytest.raises(ValueError, match="workspace"):
        bridge.prepare_workspace(jobpilot_data, role(), master_dir=master)


def test_registry_install_location_is_supported(tmp_path, monkeypatch):
    if bridge.sys.platform != "win32":
        pytest.skip("Windows registry install location")
    install = tmp_path / "custom-install"
    install.mkdir()
    executable = install / "ResumeForge.exe"
    executable.write_bytes(b"app")
    monkeypatch.delenv("RESUMEFORGE_DESKTOP_EXE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no-default-install"))
    monkeypatch.setattr(bridge, "windows_install_dir", lambda: install)
    assert bridge.desktop_executable() == executable


def test_old_run_without_report_prompts_retry(tmp_path):
    workspace = tmp_path / "role"
    folder = workspace / "runs" / ("3" * 32)
    folder.mkdir(parents=True)
    old = bridge.time.time_ns() - bridge._STALLED_RUN_NS - 2_000_000_000
    os.utime(folder, ns=(old, old))
    assert bridge.checked_run(workspace)["status"] == "unknown"


def test_manual_workspace_is_blank_and_does_not_modify_master(tmp_path):
    source = tmp_path / "master"
    original = master_draft(source)
    data = tmp_path / "data"
    first = bridge.prepare_manual_workspace(data, master_dir=source)
    second = bridge.prepare_manual_workspace(data, master_dir=source)
    assert first == second
    assert first.name.startswith("manual-")
    draft = json.loads((first / "draft.json").read_text(encoding="utf-8"))
    assert draft["profile"] == original["profile"]
    assert draft["settings"]["provider"] == "none"
    assert draft["settings"]["draft_mode"] == "grounded"
    assert draft["job_description"] == ""
    assert draft["job_title"] == ""
    assert draft["job_company"] == ""
    assert draft["job_posting_url"] == ""
    assert draft["keywords"] == ""
    assert draft["last_run"] is None
    assert json.loads((source / "draft.json").read_text(encoding="utf-8")) == original


def test_missing_employment_is_included_in_manual_and_anchored_drafts(tmp_path, monkeypatch):
    source = tmp_path / "master"
    master_draft(source)
    monkeypatch.setattr("resumeforge.profile_repair._owner_profile", lambda profile: True)
    data = tmp_path / "data"
    manual = bridge.prepare_manual_workspace(data, master_dir=source)
    anchored = bridge.prepare_workspace(data, role(), master_dir=source)
    for folder in (manual, anchored):
        draft = json.loads((folder / "draft.json").read_text(encoding="utf-8"))
        assert draft["profile"]["roles"][0]["company"] == "WhiteDog Cyber"
        assert draft["profile"]["roles"][1]["company"] == "Example Co"
    assert (
        len(json.loads((source / "draft.json").read_text(encoding="utf-8"))["profile"]["roles"])
        == 2
    )


def test_source_refresh_preserves_role_edits_and_invalidates_documents(tmp_path):
    master = tmp_path / "master"
    original = master_draft(master)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    path = folder / "draft.json"
    local = json.loads(path.read_text(encoding="utf-8"))
    local.update(edit_request="Keep this per-job instruction", last_run="a" * 32, analyzed=True)
    path.write_text(json.dumps(local), encoding="utf-8")
    original["profile"]["skills"] = ["Customer service"]
    (master / "draft.json").write_text(json.dumps(original))
    bridge.prepare_workspace(data, role(), master_dir=master)
    refreshed = json.loads(path.read_text(encoding="utf-8"))
    assert refreshed["profile"]["skills"] == ["Customer service"]
    assert refreshed["edit_request"] == "Keep this per-job instruction"
    assert refreshed["last_run"] is None
    assert refreshed["analyzed"] is False
    assert refreshed["profile_sync"]["source_revision"]


def test_independent_source_addition_merges_while_preserving_local_wording(tmp_path):
    master = tmp_path / "master"
    original = master_draft(master)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    path = folder / "draft.json"
    local = json.loads(path.read_text(encoding="utf-8"))
    local["profile"]["roles"][0]["bullets"][0]["text"] = "A verified per-job edit."
    local["last_run"] = "a" * 32
    path.write_text(json.dumps(local), encoding="utf-8")
    original["profile"]["skills"] = ["Master addition"]
    (master / "draft.json").write_text(json.dumps(original))
    bridge.prepare_workspace(data, role(), master_dir=master)
    conflicted = json.loads(path.read_text(encoding="utf-8"))
    assert conflicted["profile"]["roles"][0]["bullets"][0]["text"] == "A verified per-job edit."
    assert conflicted["profile"]["skills"] == ["Master addition"]
    assert conflicted["profile_sync"]["status"] == "current"
    assert conflicted["last_run"] is None


def test_manual_launch_reopens_draft_and_preserves_settings(tmp_path):
    master = tmp_path / "master"
    master_draft(master)
    data = tmp_path / "data"
    first = bridge.prepare_manual_workspace(data, master_dir=master)
    path = first / "draft.json"
    draft = json.loads(path.read_text(encoding="utf-8"))
    assert draft["settings"]["workflow_mode"] == "quick-part-time"
    draft["job_description"] = "Existing application work"
    draft["settings"]["model"] = "my-local-model"
    path.write_text(json.dumps(draft), encoding="utf-8")
    assert bridge.prepare_manual_workspace(data, master_dir=master) == first
    reopened = json.loads(path.read_text(encoding="utf-8"))
    assert reopened["job_description"] == "Existing application work"
    assert reopened["settings"]["model"] == "my-local-model"
    assert len(list((data / "resumeforge").glob("manual-*"))) == 1


def test_sync_checked_resume_uses_checked_attachment_revision(tmp_path, monkeypatch):
    data = tmp_path / "data"
    default = data / "applications" / "role" / "resume.pdf"
    alternate = default.parent / "revision" / default.name
    alternate.parent.mkdir(parents=True)
    alternate.write_bytes(b"%PDF-1.4\nchecked\n")
    digest = hashlib.sha256(alternate.read_bytes()).hexdigest()
    monkeypatch.setattr(bridge, "resume_destination", lambda *_: default)
    job = {"documents": {"resumeforge_pdf": str(alternate)}}
    assert bridge.active_resume_destination(data, job, {"sha256": digest}) == alternate
    assert bridge.sync_checked_resume(data, job, {"sha256": digest}) == alternate


def test_sync_checked_resume_recovers_from_locked_previous_pdf(tmp_path, monkeypatch):
    from resumeforge import desktop_support

    data = tmp_path / "data"
    default = data / "applications" / "role" / "resume.pdf"
    default.parent.mkdir(parents=True)
    default.write_bytes(b"%PDF-1.4\nold\n")
    content = b"%PDF-1.4\nnew checked\n"
    checked = {
        "sha256": hashlib.sha256(content).hexdigest(),
        "pdf": tmp_path / "run" / "resume.pdf",
        "run_id": "a" * 32,
    }
    monkeypatch.setattr(bridge, "resume_destination", lambda *_: default)

    def export(run, path):
        if path == default:
            raise PermissionError("PDF is open")
        path.parent.mkdir(parents=True)
        path.write_bytes(content)

    monkeypatch.setattr(desktop_support, "export_checked", export)
    result = bridge.sync_checked_resume(data, {}, checked)
    assert result != default
    assert result.read_bytes() == content
    assert b"old" in default.read_bytes()


def test_profile_serialization_defaults_do_not_look_like_local_edits(tmp_path):
    from resumeforge.models import ModelSettings, Profile

    master = tmp_path / "master"
    original = master_draft(master)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    path = folder / "draft.json"
    local = json.loads(path.read_text(encoding="utf-8"))
    local["profile"] = Profile.model_validate(local["profile"]).model_dump()
    local["settings"] = ModelSettings.model_validate(local["settings"]).model_dump()
    path.write_text(json.dumps(local), encoding="utf-8")
    original["profile"]["skills"] = ["Verified source addition"]
    original["settings"]["model"] = "new-configured-model"
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    bridge.prepare_workspace(data, role(), master_dir=master)
    refreshed = json.loads(path.read_text(encoding="utf-8"))
    assert refreshed["profile"]["skills"] == ["Verified source addition"]
    assert refreshed["settings"]["model"] == "new-configured-model"
    assert refreshed["profile_sync"]["status"] == "current"


def test_source_refresh_never_resurrects_an_old_run_with_future_timestamp(tmp_path):
    master = tmp_path / "master"
    original = master_draft(master)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    old = run_result(folder, "f" * 32)
    future = bridge.time.time_ns() + 100_000_000_000
    os.utime(old / "result.json", ns=(future, future))
    original["profile"]["skills"] = ["Changed source"]
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    bridge.prepare_workspace(data, role(), master_dir=master)
    assert bridge.checked_run(folder)["status"] == "outdated"


def test_unchanged_reopen_does_not_rewrite_workspace(tmp_path):
    master = tmp_path / "master"
    master_draft(master)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    path = folder / "draft.json"
    before = path.stat().st_mtime_ns
    bridge.prepare_workspace(data, role(), master_dir=master)
    assert path.stat().st_mtime_ns == before


def test_interrupted_source_update_requires_explicit_reconciliation(tmp_path):
    from resumeforge.desktop_support import save_draft

    master = tmp_path / "master"
    original = master_draft(master)
    save_draft(master, original)
    original["profile"]["skills"] = ["An edit saved before an interrupted source write"]
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    with pytest.raises(ValueError, match="source.*draft|draft.*source"):
        bridge.prepare_workspace(tmp_path / "data", role(), master_dir=master)
    # Reopening and saving the master is an explicit recovery, with the old
    # canonical revision retained alongside it.
    from resumeforge.desktop_support import load_draft

    save_draft(master, load_draft(master))
    folder = bridge.prepare_workspace(tmp_path / "data", role(), master_dir=master)
    assert (
        json.loads((folder / "draft.json").read_text(encoding="utf-8"))["profile"]
        == original["profile"]
    )
    assert (master / "source-profile.previous.json").is_file()


@pytest.mark.parametrize("manual", [False, True])
def test_reopening_same_source_conflict_keeps_reviewed_local_run(tmp_path, manual):
    master = tmp_path / "master"
    original = master_draft(master)
    data = tmp_path / "data"

    def reopen():
        return (
            bridge.prepare_manual_workspace(data, master_dir=master)
            if manual
            else bridge.prepare_workspace(data, role(), master_dir=master)
        )

    folder = reopen()
    path = folder / "draft.json"
    local = json.loads(path.read_text(encoding="utf-8"))
    local["profile"]["roles"][0]["bullets"][0]["text"] = "An intentional local edit."
    path.write_text(json.dumps(local), encoding="utf-8")
    original["profile"]["roles"][0]["bullets"][0]["text"] = "A different verified source edit."
    original["profile"]["skills"] = ["Updated verified source"]
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    reopen()
    conflicted = json.loads(path.read_text(encoding="utf-8"))
    assert conflicted["profile_sync"]["status"] == "conflict"
    checked = run_result(folder, "b" * 32)
    conflicted.update(last_run=checked.name, analyzed=True)
    path.write_text(json.dumps(conflicted), encoding="utf-8")
    before = path.stat().st_mtime_ns
    reopen()
    reviewed = json.loads(path.read_text(encoding="utf-8"))
    assert reviewed["last_run"] == checked.name
    assert reviewed["analyzed"] is True
    assert reviewed["profile_sync"]["status"] == "conflict"
    assert "notice" in reviewed["profile_sync"]
    assert checked.name not in reviewed["profile_sync"].get("invalidated_runs", [])
    assert bridge.checked_run(folder)["status"] == "ready"
    assert path.stat().st_mtime_ns == before
    # A subsequent distinct source revision must invalidate the reviewed run.
    original["profile"]["skills"].append("A later source addition")
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    reopen()
    assert bridge.checked_run(folder)["status"] == "outdated"


def test_checked_run_detects_canonical_change_before_editor_reopens(tmp_path):
    from resumeforge.desktop_support import load_draft, save_draft

    master = tmp_path / "master"
    original = master_draft(master)
    save_draft(master, original)
    data = tmp_path / "data"
    folder = bridge.prepare_workspace(data, role(), master_dir=master)
    run_result(folder, "e" * 32)
    assert bridge.checked_run(folder)["status"] == "ready"
    changed = load_draft(master)
    changed["profile"]["skills"] = ["New verified source content"]
    save_draft(master, changed)
    before = {
        path: path.read_bytes()
        for directory in (master, folder)
        for path in directory.glob("*.json")
    }
    found = bridge.checked_run(folder)
    assert found["status"] == "outdated"
    assert "pdf" not in found
    with pytest.raises(ValueError, match="Build and check"):
        bridge.cover_workspace(data, role())
    assert all(path.read_bytes() == content for path, content in before.items())


def test_checked_run_detects_legacy_source_change_without_migrating(tmp_path):
    master = tmp_path / "master"
    original = master_draft(master)
    folder = bridge.prepare_workspace(tmp_path / "data", role(), master_dir=master)
    run_result(folder, "e" * 32)
    original["profile"]["skills"] = ["Changed legacy source"]
    (master / "draft.json").write_text(json.dumps(original), encoding="utf-8")
    assert bridge.checked_run(folder)["status"] == "outdated"
    assert not (master / "source-profile.json").exists()


def test_legacy_manual_workspace_adopts_explicit_quick_mode(tmp_path):
    master = tmp_path / "master"
    original = master_draft(master)
    base = tmp_path / "data" / "resumeforge" / ("manual-" + "a" * 32)
    base.mkdir(parents=True)
    original["settings"].pop("workflow_mode", None)
    (base / "draft.json").write_text(json.dumps(original))
    folder = bridge.prepare_manual_workspace(tmp_path / "data", master_dir=master)
    saved = json.loads((folder / "draft.json").read_text())
    assert saved["settings"]["workflow_mode"] == "quick-part-time"
    assert saved["last_run"] is None
