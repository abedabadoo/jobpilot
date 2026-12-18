"""Recover provider-confirmed opening IDs for postings saved before they were retained."""

import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests

from . import collectors
from .core import canonical_url
from .posting_identity import greenhouse_opening, possible_greenhouse_route, provider_identity

_BOARD_LIMIT = 4
_SHORT_LINK_LIMIT = 12


def _slug(value):
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _routes(job):
    return dict.fromkeys(
        url
        for key in ("url", "source_url", "apply_url")
        if isinstance(url := job.get(key), str) and url.startswith(("http://", "https://"))
    )


def board_routes(board):
    endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
    body, final_url = collectors._get_public(endpoint)
    if urlsplit(final_url).hostname != "boards-api.greenhouse.io":
        return {}
    routes = {}
    for record in json.loads(body).get("jobs", []):
        opening = greenhouse_opening(board, record.get("internal_job_id"))
        public_id = str(record.get("id") or "")
        if not opening or not re.fullmatch(r"\d{1,20}", public_id):
            continue
        routes[f"greenhouse:{board}:{public_id}"] = opening
        if url := record.get("absolute_url"):
            routes[canonical_url(url)] = opening
    return routes


def short_target(url):
    """Read a Greenhouse share link's first redirect; never visit its destination."""
    parsed = urlsplit(url)
    if parsed.hostname != "grnh.se" or not re.fullmatch(r"/[A-Za-z0-9_-]{1,96}/?", parsed.path):
        return None
    collectors._validate_host("grnh.se")
    with requests.Session() as session:
        session.trust_env = False
        with session.head(
            "https://grnh.se" + parsed.path,
            allow_redirects=False,
            timeout=(2, 3),
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                target = response.headers.get("Location", "")
                parts = urlsplit(target)
                if (
                    parts.scheme == "https"
                    and parts.hostname
                    and not (parts.username or parts.password)
                ):
                    return target
    return None


def _read(call, value):
    try:
        return call(value)
    except (OSError, requests.RequestException, ValueError, TypeError, AttributeError):
        return None


def learn_openings(jobs, *, boards=None, offset=0, cancelled=None):
    """Bound legacy lookups to same-title candidates. A shared title never proves identity."""
    groups = defaultdict(list)
    for job in jobs:
        company = _slug(job.get("company", ""))
        title = _slug(job.get("title", ""))
        if company and title:
            groups[(company, title)].append(job)

    candidates = {}
    for (company, _), group in groups.items():
        if len(group) < 2:
            continue
        unresolved = [
            job
            for job in group
            if not job.get("greenhouse_opening")
            and any(map(possible_greenhouse_route, _routes(job)))
        ]
        if unresolved:
            candidates.setdefault(company, []).extend((job, group) for job in unresolved)
    if not candidates or (cancelled and cancelled()):
        return {}

    if boards is None:
        boards = collectors.greenhouse_boards()
    catalog = {_slug(board): board.lower() for board in boards}
    to_lookup = defaultdict(dict)
    for company, pairs in candidates.items():
        for job, group in pairs:
            hints = [
                str(other.get("ats_board") or "").lower()
                for other in group
                if other.get("ats_board")
            ]
            hints.extend(
                slug
                for other in group
                for url in _routes(other)
                if (slug := collectors._greenhouse_slug(url))
            )
            if board := next(
                (hint for hint in hints if re.fullmatch(r"[a-z0-9_-]{1,100}", hint)),
                catalog.get(company),
            ):
                to_lookup[board][job["id"]] = job

    ordered = sorted(to_lookup, key=lambda board: -len(to_lookup[board]))
    if not ordered:
        return {}
    first, *others = ordered
    if others:
        offset %= len(others)
    active = [first, *(others[offset:] + others[:offset])][:_BOARD_LIMIT]
    result = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        route_sets = list(executor.map(lambda board: _read(board_routes, board), active))
        if cancelled and cancelled():
            return {}
        shares = []
        for board, routes in zip(active, route_sets):
            if not routes:
                continue
            for job_id, job in to_lookup[board].items():
                job_routes = _routes(job)
                for url in job_routes:
                    if opening := _confirmed(routes, url):
                        result[job_id] = opening
                        break
                else:
                    if short := next(
                        (url for url in job_routes if urlsplit(url).hostname == "grnh.se"), None
                    ):
                        shares.append((job_id, short, routes))
        for (job_id, _, routes), redirect in zip(
            shares[:_SHORT_LINK_LIMIT],
            executor.map(lambda item: _read(short_target, item[1]), shares[:_SHORT_LINK_LIMIT]),
        ):
            if redirect and (opening := _confirmed(routes, redirect)):
                result[job_id] = opening
    return result


def _confirmed(routes, url):
    return routes.get(canonical_url(url)) or routes.get(provider_identity({"url": url}))
