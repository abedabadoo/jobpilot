"""Read the exact public posting behind an inbox alert."""

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urljoin, urlsplit
from xml.etree import ElementTree

import requests

from . import collectors


class PostingClosed(ValueError):
    """An official listing is no longer open."""


class _ResearchBudgetExhausted(ValueError):
    """No further candidate request may be scheduled in this bounded search."""


def _public_label(value):
    label = " ".join(str(value or "").split())
    if len(label) > 160 or re.search(r"https?://|[\w.+-]+@[\w.-]+", label, re.I):
        return ""
    return label.replace('"', " ").strip()


def _matching_label(value, *, company=False):
    words = re.findall(r"[^\W_]+", str(value or "").casefold())
    if company:
        while words and words[-1] in {
            "inc",
            "incorporated",
            "llc",
            "ltd",
            "limited",
            "corp",
            "corporation",
        }:
            words.pop()
    return words


def _employer_link(url):
    if not collectors._alert_job_link(url):
        return False
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    aggregators = {
        "linkedin.com",
        "indeed.com",
        "glassdoor.com",
        "ziprecruiter.com",
        "monster.com",
        "dice.com",
    }
    return not any(host == domain or host.endswith("." + domain) for domain in aggregators)


def _employer_candidate(url, *, fetch=None):
    """Read one official ATS API or one structured employer page, never a snippet."""
    fetch = fetch or collectors._get_public
    if urlsplit(url).hostname in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        # An employer name supplied by the alert must not masquerade as metadata.
        details = _ats_detail(url, "", fetch=fetch)
        if details and not details.get("company"):
            board = details["ats_board"]
            endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}"
            body, final = fetch(endpoint)
            metadata = json.loads(body)
            if (
                final != endpoint
                or not isinstance(metadata, dict)
                or not isinstance(metadata.get("name"), str)
            ):
                return None
            details["company"] = collectors._text(metadata["name"])
            details["company_source"] = endpoint
        return details
    body, final = fetch(url)
    if not _employer_link(final):
        return None
    soup = collectors.BeautifulSoup(body, "html.parser")
    postings = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            postings.extend(collectors._jsonld_postings(json.loads(script.get_text())))
        except (ValueError, TypeError):
            continue
    if len(postings) > 1:
        postings = [
            posting
            for posting in postings
            if isinstance(posting.get("url"), str)
            and collectors._canonical_link(urljoin(final, posting["url"]))
            == collectors._canonical_link(final)
        ]
    if len(postings) != 1:
        return None
    posting = postings[0]
    organization = posting.get("hiringOrganization")
    if not isinstance(organization, dict) or not organization.get("name"):
        return None
    host = (urlsplit(final).hostname or "").lower()
    if host not in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"}:
        websites = organization.get("sameAs") or organization.get("url") or []
        websites = websites if isinstance(websites, list) else [websites]
        official_hosts = [
            (urlsplit(website).hostname or "").lower().removeprefix("www.")
            for website in websites
            if isinstance(website, str) and website.startswith(("http://", "https://"))
        ]
        if not any(
            official and (host == official or host.endswith("." + official))
            for official in official_hosts
        ):
            return None
    locations = posting.get("jobLocation") or []
    locations = locations if isinstance(locations, list) else [locations]
    labels = []
    for location in locations:
        address = location.get("address") if isinstance(location, dict) else None
        if isinstance(address, dict):
            labels.append(
                ", ".join(
                    str(address[key])
                    for key in ("addressLocality", "addressRegion", "addressCountry")
                    if address.get(key)
                )
            )
    identifier = posting.get("identifier")
    return collectors._job(
        "employer",
        final,
        posting.get("title"),
        organization["name"],
        "; ".join(labels),
        posting.get("description"),
        posting.get("datePosted"),
        valid_through=posting.get("validThrough"),
        requisition_id=str(identifier.get("value") or "") if isinstance(identifier, dict) else "",
        is_remote="TELECOMMUTE" in (posting.get("jobLocationType") or []),
    )


def research_employer_posting(job):
    """Bounded independent public search after an aggregator posting is unavailable.

    One RSS search uses only public company/title; inspect at most four direct
    employer/ATS candidates. Return status, posting (only for a unique verified
    match), candidates, and truncated. No applicant/profile data enters queries.
    Existing public-fetch redirect, SSRF, size and request deadlines apply.
    """
    result = {
        "status": "insufficient_metadata",
        "posting": None,
        "candidates": [],
        "truncated": False,
    }
    company, title = _public_label(job.get("company")), _public_label(job.get("title"))
    if (
        not company
        or not title
        or title.casefold() in {"job from email alert", "view job", "apply now"}
    ):
        return result
    deadline = time.monotonic() + 45
    query = f'"{company}" "{title}" (careers OR jobs OR site:greenhouse.io OR site:lever.co OR site:ashbyhq.com)'
    endpoint = "https://www.bing.com/search?" + urlencode({"format": "rss", "q": query})
    try:
        body, _ = collectors._get_public(endpoint)
        feed = ElementTree.fromstring(body)
        if feed.find("channel") is None:
            raise ValueError("Search did not return an RSS channel")
        urls = []
        for item in feed.findall("./channel/item"):
            url = collectors._alert_destination(item.findtext("link") or "")
            if _employer_link(url) and url not in urls:
                urls.append(url)
    except (requests.RequestException, ValueError, TypeError, ElementTree.ParseError, TimeoutError):
        result["status"] = "unavailable"
        return result
    result["truncated"] = len(urls) > 4
    matched = {}
    requests_left = 4

    def fetch_candidate(url):
        nonlocal requests_left
        if requests_left <= 0 or time.monotonic() >= deadline:
            raise _ResearchBudgetExhausted()
        requests_left -= 1
        return collectors._get_public(url)

    for url in urls[:4]:
        if time.monotonic() >= deadline:
            result["truncated"] = True
            break
        candidate = {"url": url, "status": "rejected"}
        result["candidates"].append(candidate)
        try:
            details = _employer_candidate(url, fetch=fetch_candidate)
            if (
                not details
                or details.get("needs_description_review")
                or len(str(details.get("description") or "")) < 80
            ):
                continue
            if _matching_label(details.get("company"), company=True) != _matching_label(
                company, company=True
            ) or _matching_label(details.get("title")) != _matching_label(title):
                continue
            expires = details.get("valid_through")
            if expires:
                expiry = datetime.fromisoformat(str(expires))
                if expiry.replace(tzinfo=expiry.tzinfo or timezone.utc) < datetime.now(
                    timezone.utc
                ):
                    continue
            candidate["status"] = "matched"
            identity = collectors.provider_identity(details) or collectors._canonical_link(
                details["url"]
            )
            matched[identity] = details
        except _ResearchBudgetExhausted:
            result["truncated"] = True
            candidate["status"] = "unavailable"
            break
        except PostingClosed:
            candidate["status"] = "closed"
        except (requests.RequestException, ValueError, TypeError, TimeoutError):
            candidate["status"] = "unavailable"
    incomplete = result["truncated"] or any(
        candidate["status"] == "unavailable" for candidate in result["candidates"]
    )
    if len(matched) > 1 or (matched and incomplete):
        result["status"] = "ambiguous"
    elif len(matched) == 1:
        details = next(iter(matched.values()))
        result.update(
            status="verified",
            posting={
                **details,
                "apply_url": details["url"],
                "source_url": job.get("url") or "",
                "source": "email" if job.get("source") == "email" else "employer",
                "description_missing": False,
                "posting_source": details["source"],
                "research_method": "public_employer_search",
            },
        )
    else:
        result["status"] = (
            "unavailable"
            if result["truncated"]
            or (
                result["candidates"]
                and all(candidate["status"] == "unavailable" for candidate in result["candidates"])
            )
            else "not_found"
        )
    return result


def _ats_detail(url, company, *, fetch=None):
    from .posting_identity import greenhouse_opening

    parts = urlsplit(url)
    host = parts.hostname
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        match = re.fullmatch(r"/([\w-]{1,100})/(?:jobs/)?(\d{1,20})/?", parts.path, re.ASCII)
        api_host, route = "boards-api.greenhouse.io", "/v1/boards/{}/jobs/{}?pay_transparency=true"
    elif host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        match = re.fullmatch(
            r"/([\w-]{1,100})/([0-9a-f-]{36})(?:/apply)?/?", parts.path, re.IGNORECASE | re.ASCII
        )
        api_host = "api.eu.lever.co" if host == "jobs.eu.lever.co" else "api.lever.co"
        route = "/v0/postings/{}/{}?mode=json"
    else:
        return None
    if not match:
        return None
    board, identity = match.groups()
    endpoint = f"https://{api_host}" + route.format(board, identity)
    try:
        body, final = (fetch or collectors._get_public)(endpoint)
    except requests.HTTPError as exc:
        response = exc.response
        if (
            response is not None
            and response.status_code in (404, 410)
            and (urlsplit(response.url).hostname == api_host)
        ):
            raise PostingClosed("The employer's job board no longer lists this posting.") from exc
        raise
    if urlsplit(final).hostname != api_host:
        return None
    record = json.loads(body)
    if not isinstance(record, dict) or str(record.get("id")) != identity:
        return None
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        return collectors._job(
            "greenhouse",
            url,
            record.get("title"),
            record.get("company_name") or company,
            (record.get("location") or {}).get("name"),
            record.get("content"),
            record.get("first_published") or record.get("published_at"),
            requisition_id=identity,
            employer_requisition_id=str(record.get("requisition_id") or ""),
            ats_board=board,
            public_job_id=identity,
            greenhouse_opening=greenhouse_opening(board, record.get("internal_job_id")),
        )
    location = (record.get("categories") or {}).get("location") or ""
    remote = record.get("workplaceType") == "remote"
    sections = [
        f"{section.get('text', '')}\n{collectors._description(section.get('content'))}"
        for section in record.get("lists", [])
        if isinstance(section, dict)
    ]
    description = "\n\n".join(
        filter(
            None,
            [
                record.get("descriptionPlain")
                or collectors._description(record.get("description")),
                *sections,
                record.get("additionalPlain"),
            ],
        )
    )
    return collectors._job(
        "lever",
        url,
        record.get("text"),
        company,
        "; ".join(filter(None, ["Remote" if remote else "", location])),
        description,
        record.get("createdAt"),
        requisition_id=identity,
        is_remote=remote,
    )


def research_posting(alert):
    """Return researched fields and their source, or explain why they are unavailable."""
    original = alert["url"]
    url = collectors._alert_destination(original)
    if not collectors._alert_job_link(url):
        raise ValueError("The alert has no direct public posting link.")
    primary = None
    try:
        primary = _ats_detail(url, alert.get("company", ""))
    except (requests.RequestException, ValueError) as exc:
        if isinstance(exc, PostingClosed):
            raise
        # Some employers disable their public API. Try the posting page.
    details = (
        primary if primary and len(primary["description"]) >= 80 else collectors.fetch_job(url)
    )
    if details.get("posting_closed"):
        raise PostingClosed("The public posting is no longer accepting applications.")
    if details.get("needs_description_review") or len(str(details.get("description") or "")) < 80:
        raise ValueError("The public link did not provide a full job posting.")
    expiry = details.get("valid_through")
    if expiry:
        try:
            deadline = datetime.fromisoformat(expiry)
        except (TypeError, ValueError):
            deadline = None
        if deadline:
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            if deadline < datetime.now(timezone.utc):
                raise PostingClosed("The public posting has passed its published closing date.")
    company = details.get("company") or alert.get("company")
    if not company or not details.get("title"):
        raise ValueError("The public posting did not identify the role and employer.")
    final_url = collectors._alert_destination(details.get("url") or url)
    if not collectors._alert_job_link(final_url):
        # The published destination may be a custom route. Use the safe,
        # canonical alert link for navigation and retain the sourced details.
        final_url = url
    return {
        **details,
        "company": company,
        "url": url,
        "apply_url": final_url,
        "source_url": original if original != url else "",
        "source": "email",
        "description_missing": False,
        "posting_source": primary["source"] if details is primary else "job posting",
    }
