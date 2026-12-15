"""Verified source-profile backups without credentials or device model settings."""

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .desktop_support import _replace_file, _workspace_lock, load_draft, save_draft
from .models import ModelSettings, Profile
from .profile_sync import profile_revision, revision

FORMAT = "resumeforge-applicant-profile"
MAX_BYTES = 4 * 1024 * 1024


def preferences(value):
    value = value if isinstance(value, dict) else {}
    return {"availability": str(value.get("availability") or "")[:1000]}


def read_package(value):
    if isinstance(value, (str, bytes)):
        if len(value) > MAX_BYTES:
            raise ValueError("This profile backup is too large.")
        value = json.loads(value)
    if (
        not isinstance(value, dict)
        or value.get("format") != FORMAT
        or value.get("version") != 1
    ):
        raise ValueError("Choose a ResumeForge applicant profile backup.")
    body = {
        key: value.get(key)
        for key in ("format", "version", "profile", "applicant_preferences")
    }
    if revision(body) != value.get("sha256"):
        raise ValueError("The profile backup checksum does not match.")
    profile = Profile.model_validate(body["profile"])
    profile.source = profile.source_sha256 = ""
    body["profile"] = profile.model_dump(mode="json")
    body["applicant_preferences"] = preferences(body["applicant_preferences"])
    return body


def export_profile(source_dir):
    draft = load_draft(Path(source_dir)) or {}
    if draft.get("profile_sync") or not draft.get("profile"):
        raise ValueError("Open the source profile before exporting a backup.")
    canonical = Path(source_dir) / "source-profile.json"
    if canonical.exists():
        record = json.loads(canonical.read_text(encoding="utf-8"))
        if record.get("revision") != profile_revision(draft["profile"]):
            raise ValueError(
                "The source profile has conflicting versions. Reopen and review it before exporting."
            )
    profile = Profile.model_validate(draft["profile"])
    profile.source = profile.source_sha256 = ""
    body = {
        "format": FORMAT,
        "version": 1,
        "profile": profile.model_dump(mode="json"),
        "applicant_preferences": preferences(draft.get("applicant_preferences")),
    }
    return {**body, "sha256": revision(body)}


def import_profile(source_dir, package, *, expected_revision=None):
    verified = read_package(package)
    source_dir = Path(source_dir)
    previous = load_draft(source_dir) or {}
    if previous.get("profile_sync"):
        raise ValueError("Open the source profile before importing a backup.")
    if (
        expected_revision is not None
        and previous.get("workspace_revision") != expected_revision
    ):
        raise ValueError("The source profile changed. Review the import again.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
    backup = source_dir / "profile-backups" / stamp
    # The saved draft revision also guards against a concurrent source editor.
    restored = copy.deepcopy(previous)
    restored.update(
        version=2,
        profile=verified["profile"],
        applicant_preferences=verified["applicant_preferences"],
        last_run=None,
        result_signature=None,
        analyzed=False,
    )
    restored.setdefault("settings", ModelSettings().model_dump(mode="json"))
    with _workspace_lock(source_dir):
        for name in (
            "draft.json",
            "source-profile.json",
            "source-profile.previous.json",
        ):
            path = source_dir / name
            if path.is_file():
                _replace_file(backup / name, path.read_bytes())
    save_draft(source_dir, restored)
    return backup
