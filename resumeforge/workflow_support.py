"""Small, local-only helpers shared by saved workflows and the desktop editor."""

import hashlib
import json
import re


def valid_posting_url(value):
    from urllib.parse import urlsplit
    import ipaddress

    try:
        parsed = urlsplit(str(value).strip())
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return False
        if parsed.hostname.casefold() in {"localhost", "localhost.localdomain"}:
            return False
        try:
            if not ipaddress.ip_address(parsed.hostname).is_global:
                return False
        except ValueError:
            pass
        return True
    except ValueError:
        return False


def posting_identity(posting):
    noise = re.compile(
        r"^(?:start of main content|full job description|job description|job posting|overview|search|find jobs|job title,? keywords,? or company|city,? state,? zip code.*|sign in|company reviews|salary guide)$",
        re.I,
    )
    lines = [
        re.sub(r"\s+", " ", line).strip(" #*\"“”'") for line in posting.splitlines()
    ]
    lines = [
        line
        for line in lines
        if line
        and not noise.fullmatch(line)
        and not valid_posting_url(line)
        and not re.fullmatch(r"[0-9a-f-]{12,}", line, re.I)
    ]
    company = title = ""
    for line in lines[:15]:
        label = re.fullmatch(
            r"(company|employer|position|job title|role)\s*:\s*(.+)", line, re.I
        )
        if label:
            if label[1].casefold() in {"company", "employer"}:
                company = label[2]
            else:
                title = label[2]
    if company and title:
        return company, title
    for line in lines[:10]:
        match = re.fullmatch(r"(.{2,110}?)\s+at\s+(.{2,100})", line, re.I)
        if match and not re.search(r"[.!?]\s", line):
            return company or match[2], title or match[1]
    for index, line in enumerate(lines[1:6], 1):
        if "|" in line and "," in line:
            heading = lines[index - 1]
            if len(heading) <= 120 and not heading.endswith(":"):
                return company or line.split("|", 1)[0].strip(), title or heading
    # Unlabelled employer/title ordering varies between job boards. Leave
    # ambiguous fields for the explicit inputs rather than corrupting them.
    return company, title


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def input_signature(draft):
    """Only inputs that can change resume content revoke its approval."""
    fields = ("profile", "settings", "job_description", "keywords", "edit_request")
    return _digest(
        {"resume_inputs_version": 1, **{key: draft.get(key) for key in fields}}
    )


def resume_signature_matches(signature, draft):
    if signature == input_signature(draft):
        return True
    # Migrate the previously published fingerprint when all of its original
    # inputs still match. Naming after migration no longer revokes the PDF.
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
    return any(
        signature
        == _digest(
            {**{key: draft.get(key) for key in fields}, "engine_version": version}
        )
        for version in {"0.4.8", "0.4.9", "0.4.10", __version__}
    )


def letter_signature(draft):
    return _digest(
        {
            "resume_inputs": input_signature(draft),
            **{
                key: draft.get(key)
                for key in (
                    "job_company",
                    "job_title",
                    "job_posting_url",
                    "applicant_preferences",
                )
            },
        }
    )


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
