"""Local storage and checked-file export for the desktop application."""

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


def load_draft(data_dir: Path) -> dict | None:
    path = data_dir / "draft.json"
    if not path.exists():
        return None
    draft = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(draft, dict):
        raise ValueError(
            "This saved workspace could not be read as a ResumeForge draft."
        )
    from .profile_repair import repair_saved_draft
    from .profile_sync import workspace_revision

    draft["workspace_revision"] = workspace_revision(draft)
    if repair_saved_draft(draft):
        save_draft(data_dir, draft)
    return draft


def _replace_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".resumeforge-", delete=False
    ) as stage:
        temporary = Path(stage.name)
        try:
            stage.write(data)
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


@contextmanager
def _workspace_lock(data_dir: Path):
    """Serialize the revision check and replacements across desktop processes."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with (data_dir / ".workspace.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(
                "Another application is saving this workspace. Try saving again."
            ) from exc
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def save_draft(data_dir: Path, draft: dict) -> None:
    from .profile_sync import METADATA_KEYS, source_record, workspace_revision

    path = data_dir / "draft.json"
    with _workspace_lock(data_dir):
        if path.exists():
            previous = json.loads(path.read_text(encoding="utf-8"))
            expected = draft.get("workspace_revision")
            if expected and expected != workspace_revision(previous):
                raise ValueError(
                    "This workspace changed in another application. "
                    "Reopen it before saving so those edits are preserved."
                )
            # A derived workspace can only remain derived. An omitted or empty
            # snapshot field must never promote its tailored profile to source.
            if previous.get("profile_sync") and not draft.get("profile_sync"):
                draft["profile_sync"] = previous["profile_sync"]
            # Older desktop snapshots omit provenance; keep it across updates.
            for key in METADATA_KEYS:
                if key not in draft and key in previous:
                    draft[key] = previous[key]
        canonical = data_dir / "source-profile.json"
        saved = None
        if not draft.get("profile_sync") and isinstance(draft.get("profile"), dict):
            # Validate before replacing either source file.
            record = source_record(draft["profile"])
            saved = json.dumps(record, indent=2, ensure_ascii=False).encode("utf-8")
        draft["workspace_revision"] = workspace_revision(draft)
        data = json.dumps(draft, indent=2, ensure_ascii=False).encode("utf-8")
        _replace_file(path, data)
        if saved is not None and (
            not canonical.exists() or canonical.read_bytes() != saved
        ):
            if canonical.exists():
                _replace_file(
                    data_dir / "source-profile.previous.json", canonical.read_bytes()
                )
            _replace_file(canonical, saved)


def checked_resume(run_dir: Path) -> tuple[dict, bytes]:
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    report = result["report"]
    if (
        result["status"] != "ready"
        or not report.get("geometry_passed")
        or not report.get("quality_review", {}).get("passed")
    ):
        raise ValueError("This resume needs further review before it can be exported.")
    checked = (run_dir / "resume.pdf").read_bytes()
    if hashlib.sha256(checked).hexdigest() != report.get("pdf_sha256"):
        raise ValueError(
            "The PDF has changed since it passed review. Build the resume again."
        )
    return result, checked


def export_checked(run_dir: Path, destination: Path) -> None:
    _, checked = checked_resume(run_dir)
    if destination.suffix.lower() != ".pdf":
        raise ValueError("Choose a PDF filename.")
    _replace_file(destination, checked)
