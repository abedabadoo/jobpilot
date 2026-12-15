"""Stable public posting identities, independent of employer requisition numbers."""

import re
from urllib.parse import urlsplit


def provider_identity(job: dict) -> str | None:
    """Use a recognized public provider route; never infer from a requisition alone."""
    for key in ("url", "apply_url", "source_url"):
        try:
            parts = urlsplit(str(job.get(key) or ""))
            if parts.scheme not in {"http", "https"} or parts.username or parts.password:
                continue
            host = (parts.hostname or "").lower()
            if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
                match = re.fullmatch(r"/([A-Za-z0-9_-]{1,100})/(?:jobs/)?(\d{1,20})/?", parts.path)
                if match:
                    return f"greenhouse:{match[1].lower()}:{match[2]}"
            elif host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"}:
                match = re.fullmatch(
                    r"/([A-Za-z0-9_-]{1,100})/([0-9a-fA-F-]{36})(?:/apply)?/?", parts.path
                )
                if match:
                    provider = "ashby" if host == "jobs.ashbyhq.com" else "lever"
                    return f"{provider}:{match[1].lower()}:{match[2].lower()}"
            elif host in {"linkedin.com", "www.linkedin.com"}:
                match = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[^/]+-)?(\d{1,20})/?", parts.path)
                if match:
                    return f"linkedin:{match[1]}"
        except ValueError:
            continue
    source = job.get("source")
    board, public_id = str(job.get("ats_board") or ""), str(job.get("public_job_id") or "")
    if source in {"greenhouse", "lever", "ashby"} and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board):
        pattern = r"\d{1,20}" if source == "greenhouse" else r"[0-9a-fA-F-]{36}"
        if re.fullmatch(pattern, public_id):
            return f"{source}:{board.lower()}:{public_id.lower()}"
    return None
