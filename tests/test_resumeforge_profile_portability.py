import json
from pathlib import Path

import pytest

from resumeforge.desktop_support import load_draft, save_draft
from resumeforge.models import ModelSettings, Profile


def draft():
    profile = Profile.model_validate_json(
        (Path(__file__).parents[1] / "resumeforge/data/abu.profile.json").read_text(
            encoding="utf-8"
        )
    )
    profile.source = "/private/old-computer/resume.pdf"
    return {
        "version": 2,
        "profile": profile.model_dump(),
        "settings": ModelSettings(provider="none", model="local-small-model").model_dump(),
        "applicant_preferences": {"availability": "Weekends"},
        "last_run": "old",
    }


def test_export_is_verified_portable_and_excludes_device_settings(tmp_path):
    from resumeforge.profile_portability import export_profile, read_package

    source = tmp_path / "source"
    save_draft(source, draft())
    package = export_profile(source)
    text = json.dumps(package)
    assert "/private" not in text and "local-small-model" not in text
    verified = read_package(package)
    assert verified["profile"]["interests"]
    assert verified["applicant_preferences"]["availability"] == "Weekends"
    package["profile"]["name"] = "Tampered name"
    with pytest.raises(ValueError, match="checksum"):
        read_package(package)


def test_import_backs_up_source_preserves_device_model_and_validates_before_write(tmp_path):
    from resumeforge.profile_portability import export_profile, import_profile

    source = tmp_path / "source"
    target = tmp_path / "target"
    saved = draft()
    save_draft(source, saved)
    original = draft()
    original["profile"]["name"] = "Previous applicant"
    original["settings"]["model"] = "mac-model"
    save_draft(target, original)
    package = export_profile(source)
    backup = import_profile(target, package)
    assert load_draft(backup)["profile"]["name"] == "Previous applicant"
    assert load_draft(target)["profile"]["name"] == saved["profile"]["name"]
    assert load_draft(target)["settings"]["model"] == "mac-model"
    assert load_draft(target)["last_run"] is None
    canonical = json.loads((target / "source-profile.json").read_text(encoding="utf-8"))
    assert canonical["profile"] == load_draft(target)["profile"]
    package["profile"]["roles"][0]["id"] = "bad-reference"
    before = (target / "draft.json").read_bytes()
    with pytest.raises(ValueError):
        import_profile(target, package)
    assert (target / "draft.json").read_bytes() == before


def test_portability_rejects_derived_workspace(tmp_path):
    from resumeforge.profile_portability import export_profile, import_profile

    source = tmp_path / "source"
    save_draft(source, draft())
    package = export_profile(source)
    derived = tmp_path / "job-1"
    saved = draft()
    saved["profile_sync"] = {"source_dir": str(source)}
    save_draft(derived, saved)
    with pytest.raises(ValueError, match="source profile"):
        export_profile(derived)
    with pytest.raises(ValueError, match="source profile"):
        import_profile(derived, package)
