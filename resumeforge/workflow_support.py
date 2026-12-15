"""Small, local-only helpers shared by saved workflows and the desktop editor."""

import hashlib
import json
import re


def posting_identity(posting):
    lines = [line.strip().strip("# ") for line in posting.splitlines() if line.strip()]
    lines = [
        line
        for line in lines
        if line.casefold()
        not in {"full job description", "job description", "job posting", "overview"}
    ]
    if not lines:
        return "", ""
    title = lines[0]
    if len(title) > 120 or title.endswith(":"):
        return "", ""
    match = re.fullmatch(r"(.+?)\s+at\s+(.+)", title, re.I)
    if match:
        return match[2].strip(), match[1].strip()
    company = ""
    if len(lines) > 1 and "|" in lines[1]:
        company = lines[1].split("|", 1)[0].strip()
    return company, title


def input_signature(draft):
    from . import __version__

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
    value = {key: draft.get(key) for key in fields}
    value["engine_version"] = __version__
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def checked_cover(record, signature, resume_sha256):
    from pathlib import Path

    if (
        not record
        or record.get("input_signature") != signature
        or record.get("resume_sha256") != resume_sha256
    ):
        return False
    path = Path(record.get("path") or "")
    try:
        return (
            path.is_file()
            and 5 <= path.stat().st_size <= 15 * 1024 * 1024
            and hashlib.sha256(path.read_bytes()).hexdigest()
            == record.get("pdf_sha256")
        )
    except OSError:
        return False
