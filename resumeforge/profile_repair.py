"""One-time-compatible repair for the owner's existing local career profile.

The public starter remains fictional. Match the existing owner's profile before
adding the requested employment; do not replace any existing role or facts.
"""

from __future__ import annotations

import hashlib
import re


def _normalized(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _owner_profile(profile):
    if _digest(_normalized(profile.get("name"))) != (
        "5818c55ea69a05cae584994b3a70ddc9e3079051acac744e9fcde0504bf5b57b"
    ):
        return False
    emails = re.findall(
        r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", str(profile.get("contact", "")), re.I
    )
    return any(
        _digest(email.casefold())
        == ("c0b16ee606eeedf57c541bfb4e032e92f9e8d93747409100f5dbc558f9c8ba70")
        for email in emails
    ) or any(
        _normalized(role.get("company"))
        in {"proctergamble", "cloverleafme", "cloverleaf"}
        for role in profile.get("roles", [])
        if isinstance(role, dict)
    )


def add_missing_employment(profile: dict) -> bool:
    """Add only the missing owner-authorized role; preserve existing edits."""
    roles = profile.get("roles")
    if not isinstance(roles, list) or not _owner_profile(profile):
        return False
    if any(
        "whitedog" in _normalized(role.get("company"))
        for role in roles
        if isinstance(role, dict)
    ):
        return False
    if len(roles) >= 12:
        return False
    from .models import Profile

    used = {str(role.get("id")) for role in roles if isinstance(role, dict)}
    used.update(
        str(bullet.get("id"))
        for role in roles
        if isinstance(role, dict)
        for bullet in role.get("bullets", [])
        if isinstance(bullet, dict)
    )
    used.update(
        str(fact.get("id"))
        for fact in profile.get("facts", [])
        if isinstance(fact, dict)
    )

    def unique(base):
        value = base
        index = 1
        while value in used:
            index += 1
            value = f"{base}-{index}"
        used.add(value)
        return value

    role_id = unique("whitedog-cyber-2026")
    role = {
        "id": role_id,
        "company": "WhiteDog Cyber",
        "title": "Information Security Analyst",
        "dates": "September 2026 - Present",
        "location": "Cincinnati, OH, USA",
        "bullets": [
            {
                "id": unique(role_id + "-1"),
                "text": "Analyze security logs and triage alerts in a 24/7 security operations center supporting SOC-as-a-Service customers.",
            },
            {
                "id": unique(role_id + "-2"),
                "text": "Support incident response, threat analysis and vulnerability investigations.",
            },
            {
                "id": unique(role_id + "-3"),
                "text": "Document investigation findings, security events and recommended remediation actions for reporting and escalation.",
            },
        ],
    }
    # Validate the complete candidate before changing the original document.
    Profile.model_validate({**profile, "roles": [role, *roles]})
    profile["roles"] = [role, *roles]
    return True


def repair_saved_draft(draft: dict) -> bool:
    if draft.get("version") not in (1, 2):
        return False
    migration = "owner-employment-2026-v1"
    migrations = draft.get("migrations") or {}
    if migrations.get(migration):
        return False
    profile = draft.get("profile")
    if not isinstance(profile, dict) or not _owner_profile(profile):
        return False
    changed = add_missing_employment(profile)
    # Record successful inspection too: an already present role may later be
    # intentionally removed. A repair must never undo that deletion.
    draft["migrations"] = {**migrations, migration: True}
    if changed:
        # Old checked PDFs reflect the old source; never present them as current.
        draft["last_run"] = None
        draft["analyzed"] = False
    return True
