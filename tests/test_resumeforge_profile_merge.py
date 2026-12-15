"""Employment and evidence merge independently of unrelated local edits."""

import copy

from resumeforge.profile_merge import merge_profiles


def role(key="old", company="Example", text="Original verified work."):
    return {
        "id": key,
        "company": company,
        "title": "Analyst",
        "dates": "2024 - Present",
        "bullets": [{"id": key + "-b", "text": text}],
    }


def test_new_employer_and_evidence_survive_a_local_edit():
    base = {"roles": [role()]}
    local = copy.deepcopy(base)
    source = copy.deepcopy(base)
    local["roles"][0]["bullets"][0]["text"] = "My more precise verified description."
    source["roles"][0]["bullets"].append(
        {"id": "new-proof", "text": "New verified accomplishment."}
    )
    source["roles"].insert(0, role("new", "Another Employer"))
    merged, conflicts = merge_profiles(local, base, source)
    assert [r["company"] for r in merged["roles"]] == ["Another Employer", "Example"]
    assert merged["roles"][1]["bullets"][0]["text"] == "My more precise verified description."
    assert any(b["id"] == "new-proof" for b in merged["roles"][1]["bullets"])
    assert not conflicts


def test_intentional_deletion_does_not_block_another_new_employer():
    base = {"roles": [role()]}
    source = {"roles": [role("new", "Another Employer"), role()]}
    merged, conflicts = merge_profiles({"roles": []}, base, source)
    assert [r["id"] for r in merged["roles"]] == ["new"]
    assert not conflicts


def test_conflicting_evidence_keeps_local_and_remains_visible_until_resolved():
    base = {"roles": [role()]}
    local = {"roles": [role(text="Local confirmed wording.")]}
    source = {"roles": [role(text="Source confirmed wording.")]}
    merged, conflicts = merge_profiles(local, base, source)
    assert merged["roles"][0]["bullets"][0]["text"] == "Local confirmed wording."
    assert len(conflicts) == 1 and conflicts[0]["field"] == "text"
    again, pending = merge_profiles(merged, source, source, unresolved=conflicts)
    assert again == merged and pending
    _, resolved = merge_profiles(merged, source, source)
    assert not resolved


def test_source_deletion_keeps_a_concurrently_edited_role():
    base = {"roles": [role()]}
    local = {"roles": [role(text="Local verified detail.")]}
    merged, conflicts = merge_profiles(local, base, {"roles": []})
    assert merged == local and conflicts


def test_legacy_personalized_candidate_gets_new_roles_without_losing_facts():
    local = {
        "experience": [
            {
                "company": "Example",
                "title": "Analyst",
                "start": "2024",
                "end": "Present",
                "facts": [{"id": "old", "text": "Local work."}],
            }
        ],
        "preferred_schedule": "Evenings",
    }
    source = copy.deepcopy(local)
    source.pop("preferred_schedule")
    source["experience"][0]["facts"].append({"id": "new", "text": "Additional source work."})
    source["experience"].insert(
        0,
        {
            "company": "Another Employer",
            "title": "Analyst",
            "start": "2026",
            "end": "Present",
            "facts": [{"id": "other", "text": "Current verified work."}],
        },
    )
    merged, conflicts = merge_profiles(local, None, source)
    assert len(merged["experience"]) == 2 and merged["preferred_schedule"] == "Evenings"
    assert len(merged["experience"][1]["facts"]) == 2
    assert not conflicts


def test_a_deleted_fact_stays_deleted_while_new_evidence_is_added():
    base = {"roles": [role()]}
    local = copy.deepcopy(base)
    local["roles"][0]["bullets"] = []
    source = copy.deepcopy(base)
    source["roles"][0]["bullets"].append({"id": "new", "text": "New work."})
    merged, _ = merge_profiles(local, base, source)
    assert [b["id"] for b in merged["roles"][0]["bullets"]] == ["new"]


def test_cross_device_ids_keep_local_changes_and_valid_role_references():
    base = {
        "roles": [role("mac")],
        "facts": [
            {
                "id": "fact-mac",
                "role_id": "mac",
                "text": "Additional verified work.",
                "confirmed": True,
            }
        ],
    }
    local = copy.deepcopy(base)
    local["roles"][0]["bullets"][0]["text"] = "Local detailed wording."
    source = {
        "roles": [role("windows")],
        "facts": [
            {
                "id": "fact-windows",
                "role_id": "windows",
                "text": "Additional verified work.",
                "confirmed": True,
            }
        ],
    }
    merged, conflicts = merge_profiles(local, base, source)
    assert merged["roles"][0]["id"] == "windows"
    assert merged["roles"][0]["bullets"][0]["text"] == "Local detailed wording."
    assert merged["facts"][0]["role_id"] == "windows"
    assert not conflicts
    again, _ = merge_profiles(merged, source, source)
    assert again == merged


def test_unresolved_source_deletion_survives_repeated_sync():
    base = {"roles": [role()]}
    local = {"roles": [role(text="Locally edited verified work.")]}
    source = {"roles": []}
    merged, conflicts = merge_profiles(local, base, source)
    assert conflicts
    again, pending = merge_profiles(merged, source, source, unresolved=conflicts)
    assert again == merged and pending
    _, resolved = merge_profiles(again, source, source)
    assert not resolved
