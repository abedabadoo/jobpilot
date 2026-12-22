"""Stable public posting identities, independent of employer requisition numbers."""

import html
import re
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
from urllib.parse import parse_qs, urlsplit

from .core import canonical_url, parse_date


def possible_greenhouse_route(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.hostname in {
        "grnh.se",
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
    } or bool(parse_qs(parts.query).get("gh_jid"))


def greenhouse_opening(board, internal_job_id):
    board = str(board or "")
    internal = str(internal_job_id or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board) and re.fullmatch(r"\d{1,20}", internal):
        return f"greenhouse:{board.lower()}:{internal}"
    return None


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


_LEGAL_SUFFIX = re.compile(r"\s+(?:inc|incorporated|llc|llp|ltd|limited|corp|corporation|plc)$")
_COUNTRY_SUFFIX = re.compile(r"\s+(?:usa|us|u s|u s a|united states(?: of america)?)$")
_INDETERMINATE_LOCATION = {"", "location pending", "unknown", "not specified", "n a"}
_INDETERMINATE_EMPLOYER = {"", "unknown", "unknown company", "confidential", "not specified"}
_AGGREGATORS = {
    "indeed.com",
    "linkedin.com",
    "glassdoor.com",
    "ziprecruiter.com",
    "simplyhired.com",
}


@lru_cache(maxsize=4096)
def _label(text):
    return " ".join(re.findall(r"[^\W_]+", html.unescape(text).casefold()))


def syndication_scope(job):
    """Limit comparison to postings for the same employer, role and location."""
    company = _LEGAL_SUFFIX.sub("", _label(str(job.get("company") or "")))
    title = _label(str(job.get("title") or ""))
    location = _COUNTRY_SUFFIX.sub("", _label(str(job.get("location") or "")))
    if (
        company not in _INDETERMINATE_EMPLOYER
        and title
        and location not in _INDETERMINATE_LOCATION
        and not job.get("description_missing")
        and job.get("description")
    ):
        return company, title, location
    return None


@lru_cache(maxsize=128)
def _description_shingles(description):
    plain = re.sub(r"</?[a-z][^>]*>", " ", html.unescape(description), flags=re.I)
    words = re.findall(r"[^\W_]+", plain.casefold())
    if len(words) < 120:
        return frozenset()
    return frozenset(" ".join(words[index : index + 5]) for index in range(len(words) - 4))


def _host(url):
    try:
        return (urlsplit(str(url or "")).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def employer_route(url):
    """Prefer an employer's posting or ATS link to a syndicated copy."""
    host = _host(url)
    return bool(host and host not in _AGGREGATORS)


def _employer_routes(job):
    routes = set()
    public_ids = set()
    for url in (
        job.get("url"),
        job.get("apply_url"),
        job.get("source_url"),
        *(job.get("known_urls") or ()),
    ):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            continue
        if not employer_route(url):
            continue
        if identity := provider_identity({"url": url}):
            public_ids.add(identity)
            continue
        route = urlsplit(url)
        query = {key.casefold(): value for key, value in parse_qs(route.query).items()}
        if route.hostname in {"recruiting.adp.com", "myjobs.adp.com"}:
            values = query.get("reqid") or query.get("r") or []
            if len(values) == 1 and re.fullmatch(r"\d{8,20}", values[0]):
                public_ids.add(f"adp:{values[0]}")
                continue
        routes.add(canonical_url(url))
    return public_ids or routes


def same_syndicated_posting(left, right):
    """Confirm cross-site copies that share the same syndication scope."""
    left_host = _host(str(left.get("url") or ""))
    right_host = _host(str(right.get("url") or ""))
    if not left_host or not right_host or left_host == right_host:
        return False
    if left.get("is_remote") is not None and right.get("is_remote") is not None:
        if left["is_remote"] != right["is_remote"]:
            return False
    left_date = parse_date(left.get("posted_at")) or parse_date(left.get("created_at"))
    right_date = parse_date(right.get("posted_at")) or parse_date(right.get("created_at"))
    if not left_date or not right_date or abs(left_date - right_date) > timedelta(days=7):
        return False
    left_req = str(left.get("employer_requisition_id") or "").strip().casefold()
    right_req = str(right.get("employer_requisition_id") or "").strip().casefold()
    if left_req and right_req and left_req != right_req:
        return False
    left_opening, right_opening = left.get("greenhouse_opening"), right.get("greenhouse_opening")
    if left_opening and right_opening and left_opening != right_opening:
        return False
    left_routes, right_routes = _employer_routes(left), _employer_routes(right)
    if left_routes and right_routes and left_routes.isdisjoint(right_routes):
        return False
    first = _description_shingles(str(left["description"])[:24000])
    second = _description_shingles(str(right["description"])[:24000])
    if min(len(first), len(second)) < 100:
        return False
    return len(first & second) >= 0.94 * len(first | second)


def syndicated_groups(jobs):
    by_scope = defaultdict(list)
    for job in jobs:
        if scope := syndication_scope(job):
            by_scope[scope].append(job)
    for postings in by_scope.values():
        neighbors = defaultdict(set)
        for index, posting in enumerate(postings):
            for peer in postings[index + 1 :]:
                if same_syndicated_posting(posting, peer):
                    neighbors[posting["id"]].add(peer["id"])
                    neighbors[peer["id"]].add(posting["id"])
        seen = set()
        for job_id, peers in neighbors.items():
            group = peers | {job_id}
            # A copy can match two separate requisitions with reusable text.
            # Group only when every pair agrees.
            if job_id not in seen and all(neighbors[peer] == group - {peer} for peer in peers):
                seen.update(group)
                yield [posting for posting in postings if posting["id"] in group]
