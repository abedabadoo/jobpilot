"""Versioned local source provenance for independent application drafts.

Only a source workspace owns source-profile.json. Derived job/manual drafts keep
hashes of their imported source so they can refresh without overwriting edits.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

METADATA_KEYS = (
    "profile_sync",
    "migrations",
    "applicant_preferences",
    "workspace_revision",
    "cover_letter",
    "inferred_identity",
    "last_export",
)


def revision(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()


def workspace_revision(draft: dict) -> str:
    return revision(
        {key: value for key, value in draft.items() if key != "workspace_revision"}
    )


def profile_revision(profile: dict) -> str:
    from .models import Profile

    return revision(Profile.model_validate(profile).model_dump(mode="json"))


def settings_revision(settings: dict) -> str:
    from .models import ModelSettings

    return revision(ModelSettings.model_validate(settings).model_dump(mode="json"))


def source_record(profile: dict) -> dict:
    return {
        "version": 1,
        "revision": profile_revision(profile),
        "profile": copy.deepcopy(profile),
    }


def inherit_source(
    draft: dict, master: dict, source_dir: Path, *, manual=False
) -> bool:
    """Refresh untouched imports; leave locally edited profiles with a notice.

    Legacy workspaces lacking provenance are only adopted when their complete
    profile matches the current source. Differences require explicit review.
    """
    before = revision(draft)
    profile = master["profile"]
    current_revision = profile_revision(profile)
    settings = copy.deepcopy(master.get("settings") or {})
    if manual:
        settings.update(
            workflow_mode="quick-part-time",
            draft_mode="grounded",
            wording_policy="rewrite",
        )
    else:
        settings["workflow_mode"] = "professional"
    sync = draft.get("profile_sync") or {}
    imported = sync.get("source_revision")
    observed = sync.get(
        "observed_source_revision", sync.get("latest_source_revision", imported)
    )
    local_revision = profile_revision(draft["profile"])
    if not sync:
        sync = {
            "version": 1,
            "source_path": str((source_dir / "source-profile.json").resolve()),
            "source_revision": current_revision
            if local_revision == current_revision
            else "",
            "settings_revision": settings_revision(settings),
        }
    baseline = sync.get("baseline_profile")
    if not isinstance(baseline, dict) and imported:
        try:
            import_record = json.loads(
                (source_dir / "source-profile.previous.json").read_text(
                    encoding="utf-8"
                )
            )
            if profile_revision(import_record.get("profile", {})) == imported:
                baseline = import_record["profile"]
        except (OSError, ValueError, TypeError):
            pass
    if isinstance(baseline, dict) and local_revision != current_revision:
        from .profile_merge import merge_profiles
        from .models import Profile

        merged, conflicts = merge_profiles(
            draft["profile"], baseline, profile, unresolved=sync.get("conflicts", [])
        )
        merged = Profile.model_validate(merged).model_dump()
        if merged != draft["profile"]:
            draft["profile"] = merged
            draft["last_run"] = None
            draft["analyzed"] = False
        sync.update(
            source_revision=current_revision,
            baseline_profile=copy.deepcopy(profile),
            conflicts=conflicts,
            status="conflict" if conflicts else "current",
        )
        if conflicts:
            sync["notice"] = (
                "Some source changes overlap with local edits. Other employers and evidence were synchronized; review the remaining conflicts."
            )
        else:
            sync.pop("notice", None)
            sync.pop("latest_source_revision", None)
    else:
        changed_source = imported is not None and imported != current_revision
        if local_revision == current_revision or (
            imported and local_revision == imported
        ):
            if local_revision != current_revision:
                draft["profile"] = copy.deepcopy(profile)
                draft["last_run"] = None
                draft["analyzed"] = False
            sync.update(source_revision=current_revision, status="current")
            sync.pop("notice", None)
            sync.pop("latest_source_revision", None)
        elif changed_source or not imported:
            sync.update(
                status="conflict",
                latest_source_revision=current_revision,
                notice="The source profile changed and this draft has local profile edits. "
                "Your edits were kept. Review the source before generating new documents.",
            )
            # A checked local choice remains usable while this same source
            # conflict is unresolved. Only a newly observed source revision makes
            # that choice stale again.
            if observed != current_revision:
                draft["last_run"] = None
                draft["analyzed"] = False
        if draft.get("profile") == profile:
            sync["baseline_profile"] = copy.deepcopy(profile)
            sync.pop("conflicts", None)
    sync["observed_source_revision"] = current_revision
    # Model configuration belongs to the workspace after a local change.
    # Refresh inherited settings only while they still match the import.
    if settings_revision(draft.get("settings") or {}) == sync.get("settings_revision"):
        if draft.get("settings") != settings:
            draft["settings"] = settings
            draft["last_run"] = None
        sync["settings_revision"] = settings_revision(settings)
    draft["profile_sync"] = sync
    if "migrations" in master:
        draft.setdefault("migrations", copy.deepcopy(master["migrations"]))
    if "applicant_preferences" in master:
        draft.setdefault(
            "applicant_preferences", copy.deepcopy(master["applicant_preferences"])
        )
    return revision(draft) != before
