"""Open an opportunity in ResumeForge and read its checked output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_RUN_ID = re.compile(r"[0-9a-f]{32}\Z")
_MAX_REPORT_BYTES = 5 * 1024 * 1024
_MAX_PDF_BYTES = 15 * 1024 * 1024
_MAX_MASTER_DRAFT_BYTES = 10 * 1024 * 1024
_STALLED_RUN_NS = 30 * 60 * 1_000_000_000


def master_workspace() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / (
            "ResumeForge/workspace"
        )
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/ResumeForge/workspace"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / (
        "ResumeForge/workspace"
    )


def master_revision() -> str:
    """Return a stable revision for the saved master draft, or an empty value."""
    draft = master_workspace() / "draft.json"
    try:
        if draft.is_symlink() or not draft.is_file():
            return ""
        size = draft.stat().st_size
        if not 2 <= size <= _MAX_MASTER_DRAFT_BYTES:
            return ""
        return hashlib.sha256(draft.read_bytes()).hexdigest()
    except OSError:
        return ""


def windows_install_dir() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\ResumeForge") as key:
            value, _ = winreg.QueryValueEx(key, "InstallDir")
    except OSError:
        return None
    return Path(value) if isinstance(value, str) and value.strip() else None


def desktop_executable() -> Path:
    combined = os.environ.get("JOBPILOT_DESKTOP_EXE")
    if combined and Path(combined).is_file():
        return Path(combined).resolve()
    override = os.environ.get("RESUMEFORGE_DESKTOP_EXE")
    if override:
        candidates = [Path(override)]
    elif sys.platform == "win32":
        candidates = []
        registered = windows_install_dir()
        if registered:
            candidates.append(registered / "ResumeForge.exe")
        candidates.append(
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
            / "Programs/ResumeForge/ResumeForge.exe"
        )
    elif sys.platform == "darwin":
        candidates = [
            Path.home() / "Applications/ResumeForge.app/Contents/MacOS/ResumeForge",
            Path("/Applications/ResumeForge.app/Contents/MacOS/ResumeForge"),
        ]
    else:
        candidates = []
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError("Install ResumeForge to open this job in its desktop editor.")


def _job_description(job: dict) -> str:
    description = str(job.get("description") or "").strip()
    if not description:
        raise ValueError("Add this job's description before opening it in ResumeForge.")
    heading = (
        f"{str(job.get('title') or '').strip()} at {str(job.get('company') or '').strip()}".strip()
    )
    return f"{heading}\n\n{description}"[:40000]


def workspace_path(data_dir: Path, job: dict) -> Path:
    posting = {
        "id": int(job["id"]),
        "title": str(job.get("title") or ""),
        "company": str(job.get("company") or ""),
        "description": _job_description(job),
    }
    digest = hashlib.sha256(json.dumps(posting, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    return Path(data_dir) / "resumeforge" / f"job-{posting['id']}-{digest}"


def validate_workspace(data_dir: Path, workspace: Path) -> None:
    data_dir = Path(data_dir)
    base = data_dir / "resumeforge"
    draft = workspace / "draft.json"
    if (
        base.is_symlink()
        or workspace.is_symlink()
        or draft.is_symlink()
        or not base.resolve().is_relative_to(data_dir.resolve())
        or not workspace.resolve().is_relative_to(base.resolve())
        or not draft.resolve().is_relative_to(workspace.resolve())
    ):
        raise ValueError("The ResumeForge role workspace is outside JobPilot's data directory.")


def validate_import_directory(data_dir: Path, folder: Path) -> None:
    data_dir = Path(data_dir)
    applications = data_dir / "applications"
    if (
        applications.is_symlink()
        or folder.is_symlink()
        or not applications.resolve().is_relative_to(data_dir.resolve())
        or not folder.resolve().is_relative_to(applications.resolve())
    ):
        raise ValueError("The ResumeForge PDF destination is outside JobPilot's data directory.")


def checked_copy(path: str, digest: str, data_dir: Path) -> bool:
    candidate = Path(path)
    applications = Path(data_dir) / "applications"
    downloads = Path.home() / "Downloads" / "JobPilot RF Docs"
    try:
        return (
            not applications.is_symlink()
            and not applications.is_junction()
            and not downloads.is_symlink()
            and not downloads.is_junction()
            and not candidate.is_symlink()
            and not candidate.is_junction()
            and (
                candidate.resolve().is_relative_to(applications.resolve())
                or candidate.resolve().is_relative_to(downloads.resolve())
            )
            and candidate.is_file()
            and 5 <= candidate.stat().st_size <= _MAX_PDF_BYTES
            and hashlib.sha256(candidate.read_bytes()).hexdigest() == digest
        )
    except OSError:
        return False


def _atomic_json(path: Path, value: dict) -> None:
    from resumeforge.desktop_support import _workspace_lock
    from resumeforge.profile_sync import workspace_revision

    with _workspace_lock(path.parent):
        if path.exists():
            current = json.loads(path.read_text(encoding="utf-8"))
            if value.get("workspace_revision") != workspace_revision(current):
                raise ValueError(
                    "This workspace changed in another application. Reopen it before saving."
                )
        value["workspace_revision"] = workspace_revision(value)
        _write_json(path, value)


def _read_workspace(path: Path) -> dict:
    from resumeforge.profile_sync import workspace_revision

    draft = json.loads(path.read_text(encoding="utf-8"))
    draft["workspace_revision"] = workspace_revision(draft)
    return draft


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".handoff-", delete=False
    ) as stage:
        temporary = Path(stage.name)
        try:
            json.dump(value, stage, ensure_ascii=False, indent=2)
            stage.flush()
            os.fsync(stage.fileno())
        except BaseException:
            stage.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _master_draft(master_dir: Path | None) -> tuple[Path, dict]:
    from resumeforge.desktop_support import load_draft

    source_dir = Path(master_dir) if master_dir is not None else master_workspace()
    if (source_dir / "draft.json").is_symlink() or (
        source_dir / "source-profile.json"
    ).is_symlink():
        raise ValueError("The ResumeForge source profile is redirected outside its workspace.")
    master = load_draft(source_dir)
    if master is None:
        raise FileNotFoundError("Save your profile in ResumeForge before opening an application.")
    if master.get("profile_sync"):
        raise ValueError("Choose the original ResumeForge source workspace, not a tailored draft.")
    canonical = source_dir / "source-profile.json"
    if canonical.is_file():
        record = json.loads(canonical.read_text(encoding="utf-8"))
        from resumeforge.profile_sync import profile_revision

        if (
            record.get("version") != 1
            or not isinstance(record.get("profile"), dict)
            or record.get("revision") != profile_revision(record["profile"])
        ):
            raise ValueError(
                "The saved source profile is damaged. Restore its previous local revision."
            )
        if record["revision"] != profile_revision(master.get("profile") or {}):
            raise ValueError(
                "The source profile and master draft differ after an interrupted update. "
                "Reopen and save your master ResumeForge workspace to reconcile them; "
                "the previous source revision remains available locally."
            )
        master["profile"] = record["profile"]
    profile = master.get("profile")
    if (
        not isinstance(profile, dict)
        or not profile.get("name")
        or profile.get("name") == "Morgan Example"
        or not isinstance(profile.get("roles"), list)
        or not profile["roles"]
        or not isinstance(master.get("settings"), dict)
    ):
        raise ValueError("Save a complete profile and model settings in ResumeForge first.")
    return source_dir, master


def _refresh_source(draft: dict, master_dir: Path | None, workspace: Path, *, manual=False) -> bool:
    from resumeforge.profile_sync import inherit_source, revision

    try:
        source_dir, master = _master_draft(master_dir)
    except FileNotFoundError:
        # A saved workspace remains useful if the standalone app was moved.
        return False

    def inputs():
        sync = draft.get("profile_sync") or {}
        return revision(
            [
                draft.get("profile"),
                draft.get("settings"),
                sync.get("source_revision"),
                sync.get("latest_source_revision"),
            ]
        )

    before = inputs()
    changed = inherit_source(draft, master, source_dir, manual=manual)
    if inputs() != before:
        # Do not rely on filesystem timestamps: restored backups and changed
        # system clocks can make an old result look newer than its inputs.
        invalidated = set(draft["profile_sync"].get("invalidated_runs", []))
        runs = workspace / "runs"
        if runs.is_dir():
            invalidated.update(
                folder.name for folder in runs.iterdir() if _RUN_ID.fullmatch(folder.name)
            )
        if invalidated:
            draft["profile_sync"]["invalidated_runs"] = sorted(invalidated)
    return changed


def _new_workspace_draft(master: dict, source_dir: Path, *, manual=False) -> dict:
    import copy

    from resumeforge.profile_sync import inherit_source

    draft = {
        "version": 2,
        "analyzed": False,
        "last_run": None,
        "profile": copy.deepcopy(master["profile"]),
        "settings": copy.deepcopy(master["settings"]),
        "job_description": "",
        "edit_request": "",
        "keywords": "",
        "job_company": "",
        "job_title": "",
        "job_posting_url": "",
    }
    draft["settings"]["workflow_mode"] = "professional"
    if manual:
        draft["settings"].update(
            workflow_mode="quick-part-time", draft_mode="grounded", wording_policy="rewrite"
        )
    inherit_source(draft, master, source_dir, manual=manual)
    return draft


def prepare_workspace(data_dir: Path, job: dict, *, master_dir: Path | None = None) -> Path:
    workspace = workspace_path(data_dir, job)
    validate_workspace(data_dir, workspace)
    draft_path = workspace / "draft.json"
    if draft_path.exists():
        draft = _read_workspace(draft_path)
        changed = _refresh_source(draft, master_dir, workspace)
        if not draft.get("job_posting_url"):
            url = _posting_url(job)
            if url:
                draft["job_posting_url"] = url
                changed = True
        if not draft.get("job_company") or not draft.get("job_title"):
            draft["job_company"] = posting_company(job)
            draft["job_title"] = str(job.get("title") or "")
            changed = True
        if not changed and not draft.get("last_run"):
            try:
                result = checked_run(workspace)
                if result["status"] in {"needs_content", "needs_review"}:
                    preview = _inside(
                        workspace / "runs" / result["run_id"] / "preview.pdf", workspace
                    )
                    if preview.is_file():
                        draft["last_run"] = result["run_id"]
                        changed = True
            except (OSError, ValueError):
                pass
        if changed:
            _atomic_json(draft_path, draft)
        return workspace
    source_dir, master = _master_draft(master_dir)
    draft = _new_workspace_draft(master, source_dir)
    draft.update(
        job_description=_job_description(job),
        job_company=posting_company(job),
        job_title=str(job.get("title") or ""),
        job_posting_url=_posting_url(job),
    )
    _atomic_json(draft_path, draft)
    return workspace


def prepare_manual_workspace(data_dir: Path, *, master_dir: Path | None = None) -> Path:
    """Reopen the current independent application without creating tracked jobs.

    Adopt the newest legacy UUID workspace once; otherwise use a predictable
    manual-current folder. Prior drafts and runs remain recoverable on disk.
    """
    base = Path(data_dir) / "resumeforge"
    workspace = base / "manual-current"
    validate_workspace(data_dir, workspace)
    if not (workspace / "draft.json").exists() and base.is_dir():
        previous = [
            folder
            for folder in base.glob("manual-*")
            if folder.is_dir() and (folder / "draft.json").is_file()
        ]
        if previous:
            workspace = max(previous, key=lambda folder: (folder / "draft.json").stat().st_mtime_ns)
            validate_workspace(data_dir, workspace)
    path = workspace / "draft.json"
    if path.exists():
        draft = _read_workspace(path)
        legacy_mode = "workflow_mode" not in draft.get("settings", {})
        if legacy_mode:
            draft.setdefault("settings", {}).update(
                workflow_mode="quick-part-time", draft_mode="grounded", wording_policy="rewrite"
            )
            draft["last_run"] = None
            draft["analyzed"] = False
        refreshed = _refresh_source(draft, master_dir, workspace, manual=True)
        if refreshed or legacy_mode:
            _atomic_json(path, draft)
        return workspace
    source_dir, master = _master_draft(master_dir)
    _atomic_json(path, _new_workspace_draft(master, source_dir, manual=True))
    return workspace


def open_editor(executable: Path, workspace: Path) -> None:
    combined = executable.name.lower().startswith("jobpilot")
    subprocess.Popen(
        [
            str(executable),
            *(["--resumeforge-child"] if combined else []),
            "--data-dir",
            str(workspace),
        ],
        cwd=str(executable.parent),
        shell=False,
        close_fds=True,
    )


def posting_company(job: dict) -> str:
    return str(job.get("company") or "Employer").strip()


def _posting_url(job: dict) -> str:
    from .collectors import _alert_destination

    return _alert_destination(str(job.get("apply_url") or job.get("url") or ""))


def downloads_folder(job: dict) -> Path:
    from resumeforge.cover_letter import role_folder

    return role_folder(posting_company(job), str(job.get("title") or "Role"))


def resume_destination(data_dir: Path, job: dict) -> Path:
    """Return a friendly filename in a posting-specific export directory."""
    from resumeforge.cover_letter import posting_subfolder
    from resumeforge.cover_workflow import RESUME_NAME

    return (
        posting_subfolder(downloads_folder(job), workspace_path(data_dir, job).name) / RESUME_NAME
    )


def cover_workspace(data_dir: Path, job: dict):
    from resumeforge.cover_workflow import LetterWorkspace
    from resumeforge.desktop_support import load_draft
    from resumeforge.models import ModelSettings

    workspace = workspace_path(data_dir, job)
    validate_workspace(data_dir, workspace)
    checked = checked_run(workspace)
    if checked["status"] != "ready":
        raise ValueError("Build and check a ResumeForge resume for this role first.")
    saved = load_draft(workspace) or {}
    return LetterWorkspace(
        workspace,
        checked["pdf"].parent,
        active_resume_destination(data_dir, job, checked),
        posting_company(job),
        str(job.get("title") or ""),
        _job_description(job),
        ModelSettings.model_validate(saved.get("settings") or {}),
        _posting_url(job),
        fast_default=True,
    )


def active_resume_destination(data_dir: Path, job: dict, checked: dict) -> Path:
    """Use the attached checked revision, including a lock-safe export copy."""
    default = resume_destination(data_dir, job)
    attached = (job.get("documents") or {}).get("resumeforge_pdf")
    if isinstance(attached, str):
        path = Path(attached)
        if (
            path.name == default.name
            and path.resolve().is_relative_to(default.parent.resolve())
            and checked_copy(attached, checked["sha256"], data_dir)
        ):
            return path
    return default


def sync_checked_resume(data_dir: Path, job: dict, checked: dict) -> Path:
    """Publish the current checked PDF without replacing an open older PDF."""
    from resumeforge.cover_letter import posting_subfolder
    from resumeforge.desktop_support import export_checked

    destination = active_resume_destination(data_dir, job, checked)
    if checked_copy(str(destination), checked["sha256"], data_dir):
        return destination
    try:
        export_checked(checked["pdf"].parent, destination)
    except PermissionError:
        if not destination.is_file():
            raise ValueError(
                "Windows could not save the resume. Check that its document folder is writable."
            ) from None
        default = resume_destination(data_dir, job)
        revision = posting_subfolder(default.parent, "role-" + checked["run_id"][:24])
        destination = revision / default.name
        if not checked_copy(str(destination), checked["sha256"], data_dir):
            try:
                export_checked(checked["pdf"].parent, destination)
            except PermissionError:
                raise ValueError(
                    "Windows could not save the resume copy. Close PDF viewers and try again."
                ) from None
    return destination


def build_resume(data_dir: Path, job: dict) -> dict:
    """Run the bundled ResumeForge engine; a cover letter requires a separate UI action."""
    from uuid import uuid4

    from resumeforge.engine import run
    from resumeforge.models import ModelSettings, Profile, RunRequest

    workspace = prepare_workspace(data_dir, job)
    draft_path = workspace / "draft.json"
    saved_input = draft_path.read_bytes()
    draft = _read_workspace(draft_path)
    # Match the editor's Generate new example achievements mode for unattended
    # builds. The user's master profile and per-role editing preferences stay
    # in the saved draft.
    settings = ModelSettings.model_validate(draft["settings"]).model_copy(
        update={"draft_mode": "inspiration", "wording_policy": "rewrite"}
    )
    request = RunRequest(
        profile=Profile.model_validate(draft["profile"]),
        settings=settings,
        job_description=draft["job_description"],
        # JobPilot's keyword list is a fast lexical summary for the dashboard,
        # not a set the user reviewed. Passing it as reviewed priorities skips
        # ResumeForge's contextual posting analysis and can make generic tools
        # outrank the role's actual responsibilities. Automatic runs therefore
        # analyze the full posting themselves. Priorities become reviewed only
        # after the user confirms them in the ResumeForge editor.
        keywords=[],
        reviewed_priorities=None,
    )
    run_dir = workspace / "runs" / uuid4().hex
    result = run(request, run_dir)
    if draft_path.read_bytes() != saved_input:
        return {"status": "needs_review", "workspace": workspace.name}
    status = result["status"]
    if status == "ready":
        destination = sync_checked_resume(
            data_dir,
            job,
            {
                "run_id": run_dir.name,
                "pdf": run_dir / "resume.pdf",
                "sha256": result["report"]["pdf_sha256"],
            },
        )
    if status == "ready" or (run_dir / "preview.pdf").is_file():
        # The editor can reopen a preview even when the check withheld export.
        from resumeforge.workflow_support import input_signature

        draft["last_run"] = run_dir.name
        draft["result_signature"] = input_signature(draft)
        _atomic_json(draft_path, draft)
    if status != "ready":
        return {"status": status, "workspace": workspace.name}
    return {
        "status": "ready",
        "path": str(destination),
        "workspace": workspace.name,
        "run_id": run_dir.name,
        "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
    }


def _inside(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("A ResumeForge run points outside its role workspace.")
    return resolved


def _source_snapshot_current(saved: dict) -> bool:
    """Check source provenance without performing migrations or other writes."""
    from resumeforge.profile_sync import profile_revision

    sync = saved.get("profile_sync") or {}
    source_path = sync.get("source_path")
    if not source_path:
        return True  # Legacy standalone runs have no canonical-source link.
    canonical = Path(source_path)
    if not canonical.is_absolute() or canonical.name != "source-profile.json":
        raise ValueError("The saved ResumeForge source reference is invalid.")
    expected = (
        sync.get("observed_source_revision")
        or sync.get("latest_source_revision")
        or sync.get("source_revision")
    )
    revisions = []
    for path in (canonical, canonical.with_name("draft.json")):
        if path.is_symlink():
            raise ValueError("The ResumeForge source reference is redirected.")
        if not path.is_file():
            continue
        if path.stat().st_size > _MAX_MASTER_DRAFT_BYTES:
            raise ValueError("The ResumeForge source profile is too large to verify.")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            current = profile_revision(record["profile"])
            if path == canonical and (
                record.get("version") != 1 or record.get("revision") != current
            ):
                return False
            revisions.append(current)
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return not revisions or all(current == expected for current in revisions)


def checked_run(workspace: Path) -> dict:
    if workspace.is_symlink() or (workspace / "draft.json").is_symlink():
        raise ValueError("The ResumeForge role workspace is redirected.")
    runs = workspace / "runs"
    if not runs.is_dir():
        return {"status": "not_built"}
    _inside(runs, workspace)

    def modified_at(folder: Path) -> int:
        result = folder / "result.json"
        return result.stat().st_mtime_ns if result.exists() else folder.stat().st_mtime_ns

    folders = sorted(
        (entry for entry in runs.iterdir() if entry.is_dir() and _RUN_ID.fullmatch(entry.name)),
        key=modified_at,
        reverse=True,
    )
    if not folders:
        return {"status": "not_built"}
    folder = _inside(folders[0], workspace)
    report_file = _inside(folder / "result.json", workspace)
    if not report_file.exists():
        if time.time_ns() - folder.stat().st_mtime_ns > _STALLED_RUN_NS:
            return {"status": "unknown", "run_id": folder.name}
        return {"status": "building", "run_id": folder.name}
    if report_file.stat().st_size > _MAX_REPORT_BYTES:
        raise ValueError("The ResumeForge run report is too large to import.")
    try:
        result = json.loads(report_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("The ResumeForge run report could not be read.") from exc
    if not isinstance(result, dict):
        raise ValueError("The ResumeForge run report is invalid.")
    draft = workspace / "draft.json"
    if draft.is_file():
        try:
            saved = json.loads(draft.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("The ResumeForge role workspace could not be read.") from exc
        from resumeforge.workflow_support import resume_signature_matches

        signature = saved.get("result_signature")
        if signature and not resume_signature_matches(signature, saved):
            return {"status": "outdated", "run_id": folder.name}
        if not _source_snapshot_current(saved):
            return {"status": "outdated", "run_id": folder.name}
        if folder.name in (saved.get("profile_sync") or {}).get("invalidated_runs", []):
            return {"status": "outdated", "run_id": folder.name}
    if draft.is_file() and draft.stat().st_mtime_ns > report_file.stat().st_mtime_ns:
        try:
            saved = json.loads(draft.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("The ResumeForge role workspace could not be read.") from exc
        if not isinstance(saved, dict) or saved.get("last_run") != folder.name:
            return {"status": "outdated", "run_id": folder.name}
    status = result.get("status")
    if status != "ready":
        return {"status": str(status or "invalid"), "run_id": folder.name}
    report = result.get("report")
    if not isinstance(report, dict) or not (
        report.get("geometry_passed") is True
        and isinstance(report.get("quality_review"), dict)
        and report["quality_review"].get("passed") is True
    ):
        raise ValueError("The ResumeForge PDF has not passed its export checks.")
    pdf = _inside(folder / "resume.pdf", workspace)
    if not pdf.is_file() or not 5 <= pdf.stat().st_size <= _MAX_PDF_BYTES:
        raise ValueError("The checked ResumeForge PDF is missing or too large.")
    content = pdf.read_bytes()
    if not content.startswith(b"%PDF-"):
        raise ValueError("The checked ResumeForge file is not a PDF.")
    digest = hashlib.sha256(content).hexdigest()
    if digest != report.get("pdf_sha256"):
        raise ValueError("The checked ResumeForge PDF changed after its review.")
    return {"status": "ready", "run_id": folder.name, "pdf": pdf, "sha256": digest}
