"""Source conflicts are visible and can be resolved without replacing history."""

import copy
import json

from test_local_profile_bootstrap import ProfileStore, _draft

from jobpilot.local_profile import (
    adopt_local_profile,
    read_local_profile,
    resolve_profile_conflict,
    sync_status,
)
from resumeforge.profile_sync import revision, source_record


def test_legacy_missing_employer_gets_a_visible_add_or_keep_removed_choice(tmp_path):
    master = _draft(tmp_path)
    store = ProfileStore()
    adopt_local_profile(store, master, lambda *_: 80, {})
    draft = json.loads((master / "draft.json").read_text(encoding="utf-8"))
    extra = copy.deepcopy(draft["profile"]["roles"][0])
    extra.update(id="current", company="New Example Employer")
    extra["bullets"] = [{"id": "current-proof", "text": "Current verified work."}]
    draft["profile"]["roles"].insert(0, extra)
    (master / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
    source = read_local_profile(master)
    store.values["resumeforge_profile_sync"] = {
        "version": 1,
        "source_revision": revision(source),
        "baseline": source,
        "conflicting_fields": ["experience"],
    }
    adopt_local_profile(store, master, lambda *_: 80, {})
    status = sync_status(store)
    assert status["status"] == "conflict"
    selected = next(
        c
        for c in status["conflicts"]
        if isinstance(c["source"], dict) and c["source"].get("company") == "New Example Employer"
    )
    resolve_profile_conflict(store, status["source_revision"], selected["id"], "source")
    assert store.values["profile"]["experience"][0]["company"] == "New Example Employer"
    assert store.values["profile"]["experience"][1]["company"] == "Acme"
    assert not sync_status(store)["conflicts"]


def test_source_revision_mismatch_is_reported_instead_of_silently_rejected(tmp_path):
    master = _draft(tmp_path)
    store = ProfileStore()
    data = json.loads((master / "draft.json").read_text(encoding="utf-8"))
    (master / "source-profile.json").write_text(
        json.dumps(source_record(data["profile"])), encoding="utf-8"
    )
    data["profile"]["roles"][0]["bullets"][0]["text"] = "Draft-only verified change."
    (master / "draft.json").write_text(json.dumps(data), encoding="utf-8")
    assert not adopt_local_profile(store, master, lambda *_: 80, {})
    status = sync_status(store)
    assert status["status"] == "source_mismatch"
    assert "different changes" in status["notice"]
    assert status["source_path"].endswith("source-profile.json")
