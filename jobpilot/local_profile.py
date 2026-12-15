"""Read a private local ResumeForge source profile into JobPilot's candidate format.

The public sample profile remains fictional. No applicant content is committed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
    r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)


def _dates(value):
    text = str(value or "")
    matches = re.findall(rf"\b{_MONTH}\s+\d{{4}}\b", text, re.I)
    if len(matches) > 1:
        end = matches[1]
    elif re.search(r"\b(?:present|current)\b", text, re.I):
        end = "Present"
    else:
        end = ""
    return (matches[0] if matches else ""), end


def read_local_profile(master_dir: Path) -> dict | None:
    """Map a saved ResumeForge master draft without writing its contents to the repo."""
    path = Path(master_dir) / "draft.json"
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if not 2 <= path.stat().st_size <= 10 * 1024 * 1024:
            return None
        draft = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None

    # Persist the narrowly scoped migration once rather than adding roles on
    # every ordinary read. Canonical source is never a per-job tailored draft.
    from resumeforge.desktop_support import load_draft
    from resumeforge.profile_sync import profile_revision

    try:
        draft = load_draft(Path(master_dir))
        if isinstance(draft, dict) and draft.get("profile_sync"):
            return None
        canonical = Path(master_dir) / "source-profile.json"
        if canonical.is_symlink():
            return None
        if canonical.is_file():
            record = json.loads(canonical.read_text(encoding="utf-8"))
            if (
                record.get("version") != 1
                or not isinstance(record.get("profile"), dict)
                or record.get("revision") != profile_revision(record["profile"])
            ):
                return None
            if record["revision"] != profile_revision(draft.get("profile") or {}):
                return None
            draft["profile"] = record["profile"]
    except (OSError, UnicodeError, ValueError):
        return None
    source = draft.get("profile") if isinstance(draft, dict) else None
    if not isinstance(source, dict):
        return None
    name = str(source.get("name") or "").strip()
    if not name or name.casefold() in {"morgan example", "jordan morgan"}:
        return None
    if any(not isinstance(source.get(key, []), list) for key in ("roles", "skills", "education")):
        return None

    contact = str(source.get("contact") or "")
    segments = [part.strip() for part in contact.split("|") if part.strip()]
    email = re.search(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", contact)
    phone = next(
        (
            part
            for part in segments
            if sum(char.isdigit() for char in part) >= 10 and "@" not in part and "http" not in part
        ),
        "",
    )
    if not email or not phone:
        return None
    location = next(
        (
            part
            for part in segments
            if "," in part and "@" not in part and sum(c.isdigit() for c in part) < 5
        ),
        "",
    )
    linkedin = next((part for part in segments if "linkedin.com/" in part.lower()), "")
    if linkedin and not linkedin.startswith(("https://", "http://")):
        linkedin = "https://" + linkedin

    experience = []
    confirmed_facts = source.get("facts") if isinstance(source.get("facts"), list) else []
    for role in source.get("roles", []):
        if not isinstance(role, dict) or not role.get("company") or not role.get("title"):
            continue
        if not isinstance(role.get("bullets", []), list):
            return None
        facts = []
        for bullet in role.get("bullets", []):
            if isinstance(bullet, dict) and bullet.get("id") and bullet.get("text"):
                facts.append({"id": "rf:" + str(bullet["id"]), "text": str(bullet["text"])})
        for item in confirmed_facts:
            if (
                isinstance(item, dict)
                and item.get("role_id") == role.get("id")
                and item.get("confirmed", True)
                and item.get("id")
                and item.get("text")
            ):
                facts.append({"id": "rf:" + str(item["id"]), "text": str(item["text"])})
        if not facts:
            continue
        start, end = _dates(role.get("dates"))
        experience.append(
            {
                "source_role_id": str(role.get("id") or ""),
                "company": str(role["company"]),
                "title": str(role["title"]),
                "start": start,
                "end": end,
                "location": str(role.get("location") or location),
                "facts": facts,
            }
        )
    if not experience:
        return None

    education = []
    for item in source.get("education", []):
        if not isinstance(item, dict) or not item.get("institution") or not item.get("degree"):
            continue
        start, end = _dates(item.get("dates"))
        education.append(
            {
                "institution": str(item["institution"]),
                "degree": str(item["degree"]),
                "start": start,
                "end": end,
            }
        )

    raw_certs = source.get("certifications") or ""
    if isinstance(raw_certs, list):
        certs = [str(value).strip() for value in raw_certs]
    else:
        certs = re.split(r"\s*[,;|]\s*", str(raw_certs))
    names = name.split(maxsplit=1)
    return {
        "sample_profile": False,
        "name": name,
        "first_name": names[0],
        "last_name": names[1] if len(names) > 1 else "",
        "email": email.group(),
        "phone": phone,
        "location": location,
        "linkedin": linkedin,
        "experience": experience,
        "skills": [
            value.strip()
            for value in source.get("skills", [])
            if isinstance(value, str) and value.strip()
        ],
        "certifications": [value.strip() for value in certs if value.strip()],
        "education": education,
    }


def profile_source_status(master_dir: Path) -> dict:
    """Describe rejected sources rather than silently hiding synchronization."""
    from resumeforge.models import Profile
    from resumeforge.profile_sync import profile_revision

    root = Path(master_dir)
    draft_path = root / "draft.json"
    canonical = root / "source-profile.json"
    result = {"source_path": str(canonical if canonical.is_file() else draft_path)}
    try:
        if draft_path.is_symlink() or not draft_path.is_file():
            return {
                **result,
                "status": "not_connected",
                "notice": "Open and save your ResumeForge source profile to connect it.",
            }
        draft = json.loads(draft_path.read_text(encoding="utf-8"))
        if draft.get("profile_sync"):
            return {
                **result,
                "status": "wrong_workspace",
                "notice": "This is a tailored application workspace. Select the master source profile instead.",
            }
        profile = Profile.model_validate(draft["profile"])
        result["source_roles"] = [
            {"id": r.id, "company": r.company, "title": r.title, "evidence_count": len(r.bullets)}
            for r in profile.roles
        ]
        if canonical.is_file():
            if canonical.is_symlink():
                raise ValueError("redirected source")
            record = json.loads(canonical.read_text(encoding="utf-8"))
            if record.get("revision") != profile_revision(record.get("profile", {})):
                raise ValueError("invalid source checksum")
            if record["revision"] != profile_revision(profile.model_dump()):
                return {
                    **result,
                    "status": "source_mismatch",
                    "notice": "The master draft and canonical source contain different changes. Review the source profile before synchronizing.",
                }
        return {**result, "status": "ready"}
    except (OSError, ValueError, TypeError, KeyError):
        return {
            **result,
            "status": "unreadable_source",
            "notice": "The source profile could not be read. Open ResumeForge to review it or restore a profile backup.",
        }


def conflict_id(item):
    from resumeforge.profile_sync import revision

    return revision(item)[:20]


def sync_status(store):
    sync = store.get("resumeforge_profile_sync", {}) or {}
    visible = {
        k: sync[k]
        for k in (
            "status",
            "source_path",
            "last_synced_at",
            "source_revision",
            "notice",
            "source_roles",
        )
        if k in sync
    }
    visible["conflicts"] = [{**item, "id": conflict_id(item)} for item in sync.get("conflicts", [])]
    return visible


def resolve_profile_conflict(store, revision, identifier, choice):
    import copy

    sync = copy.deepcopy(store.get("resumeforge_profile_sync", {}) or {})
    if revision != sync.get("source_revision"):
        raise ValueError("The source changed. Sync again before resolving this conflict.")
    selected = next(
        (item for item in sync.get("conflicts", []) if conflict_id(item) == identifier), None
    )
    if selected is None or choice not in {"source", "local"}:
        raise ValueError("Choose an available conflict and which version to keep.")
    profile = copy.deepcopy(store.get("profile", {}))
    if choice == "source":
        current = profile
        path = selected["path"]
        for index, part in enumerate(path):
            final = index == len(path) - 1
            if isinstance(current, dict):
                if final:
                    if selected.get("source_deleted"):
                        current.pop(part, None)
                    else:
                        current[part] = copy.deepcopy(selected["source"])
                else:
                    current = current[part]
            elif isinstance(current, list):

                def marker(row):
                    return str(
                        row.get("id")
                        or row.get("source_role_id")
                        or row.get("company")
                        or row.get("institution")
                    )

                position = next(
                    (i for i, row in enumerate(current) if marker(row) == str(part)), None
                )
                if final:
                    if position is not None:
                        if selected.get("source_deleted"):
                            current.pop(position)
                        else:
                            current[position] = copy.deepcopy(selected["source"])
                    elif not selected.get("source_deleted"):
                        value = copy.deepcopy(selected["source"])
                        source_rows = (
                            sync.get("baseline", {}).get(path[0], []) if index == 1 else []
                        )
                        source_pos = next(
                            (i for i, row in enumerate(source_rows) if marker(row) == str(part)),
                            len(source_rows),
                        )
                        target = len(current)
                        for neighbor in source_rows[source_pos + 1 :]:
                            found = next(
                                (
                                    i
                                    for i, row in enumerate(current)
                                    if marker(row) == marker(neighbor)
                                ),
                                None,
                            )
                            if found is not None:
                                target = found
                                break
                        current.insert(target, value)
                elif position is None:
                    raise ValueError("This record changed. Sync again before resolving it.")
                else:
                    current = current[position]
            else:
                raise ValueError("This profile field changed. Sync again before resolving it.")
        store.set("profile", profile)
        store.set("fit_scoring_signature", "")
    sync["conflicts"] = [
        item for item in sync.get("conflicts", []) if conflict_id(item) != identifier
    ]
    sync["conflicting_fields"] = sorted({item["path"][0] for item in sync["conflicts"]})
    sync["status"] = "conflict" if sync["conflicts"] else "current"
    if not sync["conflicts"]:
        sync.pop("notice", None)
    store.set("resumeforge_profile_sync", sync)
    return sync_status(store)


def adopt_local_profile(store, master_dir: Path, score_job, settings: dict) -> bool:
    """Import source changes without replacing local edits, then rescore safely."""
    current = store.get("profile", {})
    if not isinstance(current, dict):
        return False
    candidate = read_local_profile(master_dir)
    if candidate is None:
        previous = store.get("resumeforge_profile_sync", {}) or {}
        status = profile_source_status(master_dir)
        if status["status"] == "ready":
            status.update(
                status="needs_review",
                notice="Review the applicant details in the source profile before syncing with JobPilot.",
            )
        updated = {**previous, **status}
        if updated != previous:
            store.set("resumeforge_profile_sync", updated)
        return False
    import copy

    from resumeforge.profile_sync import revision

    sync = store.get("resumeforge_profile_sync", {}) or {}
    source = copy.deepcopy(candidate)
    conflicts = []
    if current.get("sample_profile") is not True:
        if (
            not current.get("email")
            or str(current["email"]).casefold() != candidate["email"].casefold()
            or re.sub(r"[^a-z0-9]", "", str(current.get("name") or "").casefold())
            != re.sub(r"[^a-z0-9]", "", candidate["name"].casefold())
            or not isinstance(current.get("experience"), list)
        ):
            store.set(
                "resumeforge_profile_sync",
                {
                    **sync,
                    **profile_source_status(master_dir),
                    "status": "identity_mismatch",
                    "notice": "JobPilot and ResumeForge contain different applicant details. Review both profiles before syncing.",
                },
            )
            return False
        from resumeforge.profile_merge import merge_profiles

        candidate, conflict_details = merge_profiles(
            current, sync.get("baseline"), source, unresolved=sync.get("conflicts", [])
        )
        if sync.get("version", 1) < 2 and "experience" in sync.get("conflicting_fields", []):
            # Legacy whole-history conflicts did not distinguish a blocked new
            # employer from an intentional removal. Make that choice visible.
            for role in source["experience"]:
                if not any(
                    r.get("company") == role["company"] and r.get("title") == role["title"]
                    for r in candidate["experience"]
                ):
                    conflict_details.append(
                        {
                            "path": [
                                "experience",
                                str(role.get("source_role_id") or role["company"]),
                            ],
                            "field": "employment",
                            "local": None,
                            "source": role,
                            "local_deleted": True,
                            "source_deleted": False,
                            "reason": "This source employer was absent during an older whole-history conflict. Add it or keep it removed.",
                        }
                    )
        conflicts = sorted({item["path"][0] for item in conflict_details})
    else:
        conflict_details = []
    from datetime import datetime, timezone

    metadata = {
        "version": 2,
        "last_synced_at": (
            (sync.get("last_synced_at") or datetime.now(timezone.utc).isoformat())
            if candidate == current and sync.get("source_revision") == revision(source)
            else datetime.now(timezone.utc).isoformat()
        ),
        "conflicts": conflict_details,
        "source_roles": [
            {
                "id": r.get("source_role_id"),
                "company": r["company"],
                "title": r["title"],
                "evidence_count": len(r.get("facts", [])),
            }
            for r in source["experience"]
        ],
        "source_path": str((Path(master_dir) / "source-profile.json").resolve()),
        "source_revision": revision(source),
        "baseline": source,
        "status": "conflict" if conflicts else "current",
        "conflicting_fields": conflicts,
    }
    if conflicts:
        metadata["notice"] = (
            "ResumeForge source changes overlap with local JobPilot edits. "
            "Local edits were kept; review the conflicting profile fields."
        )
    if candidate == current:
        if metadata != sync:
            store.set("resumeforge_profile_sync", metadata)
            if conflicts:
                store.event(metadata["notice"])
        return False

    # Commit the profile LAST: interrupted rescoring can then retry safely.
    threshold = settings.get("min_fit", 40)
    for job in store.jobs():
        if job.get("status") in {
            "confirmed",
            "manually_verified",
            "preparing",
            "applying",
            "submitting",
        }:
            continue
        if job.get("applied") or job.get("status") == "applied":
            continue
        fit = score_job(job, candidate, settings)
        changes = {"fit": fit}
        if (
            job.get("status") == "skipped"
            and job.get("note") == "Fit is below the configured search threshold."
            and fit >= threshold
        ):
            changes.update(status="queued", note="")
        store.update_job(job["id"], **changes)
    store.set("fit_scoring_signature", "")
    store.set("profile", candidate)
    store.set("resumeforge_profile_sync", metadata)
    store.event("JobPilot initialized its candidate profile from saved local ResumeForge data.")
    return True
