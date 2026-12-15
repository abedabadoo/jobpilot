import json

import pytest
import requests

from jobpilot import collectors, posting_research


def test_alert_tracking_is_removed_and_greenhouse_uses_the_exact_requisition(monkeypatch):
    url = "https://job-boards.greenhouse.io/acme/jobs/123"

    def get(endpoint):
        assert endpoint.startswith("https://boards-api.greenhouse.io/v1/boards/acme/jobs/123?")
        return json.dumps(
            {
                "id": 123,
                "title": "Security Engineer",
                "company_name": "Acme",
                "location": {"name": "Cincinnati, OH"},
                "content": "<h2>Responsibilities</h2><p>Design production controls.</p>"
                "<h2>Required skills</h2><p>Use Python to automate security evidence collection.</p>",
            }
        ), endpoint

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_posting(
        {"url": url + "?email_id=private-tracking-id&utm_source=mail"}
    )
    assert result["posting_source"] == "greenhouse"
    assert result["url"] == url
    assert "Responsibilities\nDesign" in result["description"]
    assert result["requisition_id"] == "123"


def test_official_missing_posting_is_closed(monkeypatch):
    def get(url):
        response = requests.Response()
        response.url = url
        response.status_code = 410
        response.raise_for_status()

    monkeypatch.setattr(collectors, "_get_public", get)
    with pytest.raises(posting_research.PostingClosed):
        posting_research.research_posting({"url": "https://job-boards.greenhouse.io/acme/jobs/123"})


@pytest.mark.parametrize("canonical_id,closed", [("123", False), ("999", False), ("123", True)])
def test_public_linkedin_markup_requires_the_same_job(monkeypatch, canonical_id, closed):
    alert = {"url": "https://www.linkedin.com/comm/jobs/view/platform-engineer-123/?trk=email"}
    description = "Build AWS infrastructure and GitHub Actions, maintain release monitoring, and own incident response."
    status = '<span class="closed-job">No longer accepting applications</span>' if closed else ""
    page = f"""
    <link rel="canonical" href="https://www.linkedin.com/jobs/view/platform-engineer-{canonical_id}">
    <main>
      <h1 class="top-card-layout__title">Platform Engineer</h1>
      <a class="topcard__org-name-link">Signal Orchard Studio</a>
      <span class="topcard__flavor--bullet">Cincinnati, OH</span>
      {status}
      <section class="description__text"><div class="show-more-less-html__markup">
        <p>{description}</p>
      </div></section>
    </main>
    """
    monkeypatch.setattr(collectors, "validate_public_url", lambda url: url)
    monkeypatch.setattr(collectors, "_get_public", lambda url: (page, url))
    if closed:
        with pytest.raises(posting_research.PostingClosed):
            posting_research.research_posting(alert)
    elif canonical_id != "123":
        with pytest.raises(ValueError, match="did not provide a full job posting"):
            posting_research.research_posting(alert)
    else:
        posting = posting_research.research_posting(alert)
        assert posting["description"] == description
        assert posting["company"] == "Signal Orchard Studio"
        assert posting["location"] == "Cincinnati, OH"
        assert posting["url"] == "https://www.linkedin.com/jobs/view/123/"


def test_employer_job_posting_microdata_can_supply_company_and_location(monkeypatch):
    url = "https://careers.example.com/job/cincinnati-platform-engineer/123/"
    page = """
    <div itemscope itemtype="http://schema.org/JobPosting">
      <meta itemprop="hiringOrganization" content="Signal Orchard Studio">
      <span itemprop="title">Platform Engineer</span>
      <span itemprop="jobLocation"><span itemprop="address">
        <meta itemprop="addressLocality" content="Cincinnati">
        <meta itemprop="addressRegion" content="OH">
        <meta itemprop="addressCountry" content="US">
      </span></span>
      <span itemprop="description"><p>Build AWS infrastructure and GitHub Actions.</p>
        <p>Maintain release monitoring and own production incident response.</p></span>
    </div>
    """
    monkeypatch.setattr(collectors, "validate_public_url", lambda url: url)
    monkeypatch.setattr(collectors, "_get_public", lambda url: (page, url))
    posting = posting_research.research_posting({"url": url})
    assert posting["company"] == "Signal Orchard Studio"
    assert posting["location"] == "Cincinnati, OH, US"
    assert "GitHub Actions.\nMaintain" in posting["description"]


def test_greenhouse_discovery_and_research_preserve_public_and_employer_ids(monkeypatch):
    url = "https://job-boards.greenhouse.io/acme/jobs/123"
    record = {
        "id": 123,
        "requisition_id": "REQ-9",
        "absolute_url": url,
        "title": "Security Engineer",
        "company_name": "Acme",
        "published_at": "2026-12-01T12:00:00Z",
        "content": "<p>" + "Design production security controls. " * 4 + "</p>",
    }
    monkeypatch.setattr(
        collectors,
        "_get_public",
        lambda endpoint: (
            json.dumps({"jobs": [record]} if endpoint.endswith("content=true") else record),
            endpoint,
        ),
    )
    discovered = collectors._board_jobs("greenhouse", "acme")[0]
    researched = posting_research.research_posting({"url": url, "received_at": "2026-12-15"})
    for job in [discovered, researched]:
        assert job["requisition_id"] == "123"
        assert job["employer_requisition_id"] == "REQ-9"
        assert job["provider_identity"] == "greenhouse:acme:123"
        assert job["posted_at"] == "2026-12-01T12:00:00Z"


@pytest.mark.parametrize(
    "date_markup,want",
    [
        ('<time datetime="2026-12-01T12:00:00Z">2 weeks ago</time>', "2026-12-01T12:00:00Z"),
        ('<meta itemprop="datePublished" content="2026-12-02">', "2026-12-02"),
        ("", None),
    ],
)
def test_linkedin_public_dates_are_sourced_from_posting_markup(monkeypatch, date_markup, want):
    url = "https://www.linkedin.com/jobs/view/123/"
    page = f'''<link rel="canonical" href="{url}"><main>
    <h1 class="top-card-layout__title">Security Engineer</h1>
    <a class="topcard__org-name-link">Acme</a>{date_markup}
    <section class="description__text"><div class="show-more-less-html__markup">
    {"Design production security controls. " * 4}</div></section></main>'''
    monkeypatch.setattr(collectors, "validate_public_url", lambda url: url)
    monkeypatch.setattr(collectors, "_get_public", lambda url: (page, url))
    result = posting_research.research_posting({"url": url, "received_at": "2026-12-15"})
    assert result["posted_at"] == want


def test_linkedin_date_published_in_head_is_preserved(monkeypatch):
    url = "https://www.linkedin.com/jobs/view/123/"
    page = f'''<html><head><link rel="canonical" href="{url}">
    <meta itemprop="datePublished" content="2026-12-02"></head><body><main>
    <h1 class="top-card-layout__title">Security Engineer</h1>
    <a class="topcard__org-name-link">Acme</a>
    <section class="description__text"><div class="show-more-less-html__markup">
    {"Design production security controls. " * 4}</div></section></main></body></html>'''
    monkeypatch.setattr(collectors, "validate_public_url", lambda url: url)
    monkeypatch.setattr(collectors, "_get_public", lambda url: (page, url))
    result = posting_research.research_posting({"url": url, "received_at": "2026-12-15"})
    assert result["posted_at"] == "2026-12-02"


def _rss_results(urls):
    return (
        "<rss><channel>"
        + "".join(
            f"<item><title>Security Engineer at Acme</title><link>{url}</link></item>"
            for url in urls
        )
        + "</channel></rss>"
    )


def _employer_markup(
    title="Security Engineer", company="Acme", website="https://acme.example", posted=None
):
    posting = {
        "@type": "JobPosting",
        "title": title,
        "hiringOrganization": {"@type": "Organization", "name": company, "sameAs": website},
        "description": "Build production security controls and maintain public cloud infrastructure. "
        * 3,
    }
    if posted:
        posting["datePosted"] = posted
    return '<script type="application/ld+json">' + json.dumps(posting) + "</script>"


def test_independent_employer_research_verifies_metadata_and_keeps_unknown_date(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    candidate = "https://careers.acme.example/jobs/security-123"
    calls = []

    def get(url):
        calls.append(url)
        if url.startswith("https://www.bing.com/search?"):
            query = parse_qs(urlsplit(url).query)["q"][0]
            assert "Acme" in query and "Security Engineer" in query
            assert "private-applicant" not in query and "2026-12-15" not in query
            return _rss_results([candidate]), url
        assert url == candidate
        return _employer_markup(), url

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {
            "url": "https://www.linkedin.com/jobs/view/999",
            "company": "Acme",
            "title": "Security Engineer",
            "applicant_name": "private-applicant",
            "alert_received_at": "2026-12-15",
        }
    )
    assert result["status"] == "verified"
    assert result["posting"]["url"] == candidate
    assert result["posting"]["company"] == "Acme"
    assert result["posting"]["posted_at"] is None
    assert result["posting"]["source_url"] == "https://www.linkedin.com/jobs/view/999"
    assert len(calls) == 2


def test_independent_employer_research_rejects_ambiguous_verified_roles(monkeypatch):
    urls = [
        "https://careers.acme.example/jobs/security-123",
        "https://careers.acme.example/jobs/security-456",
    ]

    def get(url):
        if "bing.com/search?" in url:
            return _rss_results(urls), url
        return _employer_markup(posted="2026-12-01"), url

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == "ambiguous"
    assert result["posting"] is None
    assert {row["url"] for row in result["candidates"] if row["status"] == "matched"} == set(urls)


@pytest.mark.parametrize(
    "markup",
    [
        _employer_markup(company="Other"),
        _employer_markup(title="Senior Security Engineer"),
        _employer_markup(website="https://other.example"),
        "<h1>Security Engineer at Acme</h1><p>" + "Job search snippet. " * 10 + "</p>",
    ],
)
def test_independent_employer_research_never_verifies_snippets_or_wrong_identity(
    monkeypatch, markup
):
    candidate = "https://careers.acme.example/jobs/security-123"
    monkeypatch.setattr(
        collectors,
        "_get_public",
        lambda url: (_rss_results([candidate]) if "bing.com/search?" in url else markup, url),
    )
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == "not_found"
    assert result["posting"] is None


def test_independent_employer_research_bounds_candidate_fetches_and_blocks_unsafe_links(
    monkeypatch,
):
    urls = ["http://127.0.0.1/jobs/123", "https://www.linkedin.com/jobs/view/456"] + [
        f"https://careers.acme.example/jobs/security-{i}" for i in range(12)
    ]
    calls = []

    def get(url):
        calls.append(url)
        if "bing.com/search?" in url:
            return _rss_results(urls), url
        assert url.startswith("https://careers.acme.example/jobs/")
        return _employer_markup(), url

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert len(calls) <= 5
    assert result["status"] == "ambiguous"
    assert result["truncated"] is True


def test_independent_employer_research_handles_search_unavailability_and_missing_public_labels(
    monkeypatch,
):
    def get(url):
        raise requests.Timeout("search timed out")

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == "unavailable" and result["posting"] is None
    assert (
        posting_research.research_employer_posting({"title": "Security Engineer"})["status"]
        == "insufficient_metadata"
    )


def test_independent_employer_research_does_not_accept_an_unchecked_competing_candidate(
    monkeypatch,
):
    urls = [
        "https://careers.acme.example/jobs/security-123",
        "https://careers.acme.example/jobs/security-456",
    ]

    def get(url):
        if "bing.com/search?" in url:
            return _rss_results(urls), url
        if url.endswith("456"):
            raise requests.Timeout("unavailable competing posting")
        return _employer_markup(), url

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == "ambiguous"
    assert result["posting"] is None


@pytest.mark.parametrize("published_company,want", [("Acme", "verified"), (None, "not_found")])
def test_independent_employer_research_requires_real_ats_employer_metadata(
    monkeypatch, published_company, want
):
    url = "https://job-boards.greenhouse.io/acme/jobs/123"
    record = {
        "id": 123,
        "title": "Security Engineer",
        "content": "Build production security controls. " * 4,
        "requisition_id": "REQ-9",
        "published_at": "2026-12-01",
    }
    if published_company:
        record["company_name"] = published_company

    def get(endpoint):
        if "bing.com/search?" in endpoint:
            return _rss_results([url]), endpoint
        if endpoint == "https://boards-api.greenhouse.io/v1/boards/acme":
            return json.dumps({}), endpoint
        assert endpoint.startswith("https://boards-api.greenhouse.io/v1/boards/acme/jobs/123?")
        return json.dumps(record), endpoint

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == want
    if want == "verified":
        assert result["posting"]["provider_identity"] == "greenhouse:acme:123"
        assert result["posting"]["posted_at"] == "2026-12-01"
        assert result["posting"]["employer_requisition_id"] == "REQ-9"


@pytest.mark.parametrize(
    "board_name,want", [("Acme Inc.", "verified"), ("Other Employer", "not_found")]
)
def test_independent_greenhouse_research_uses_actual_public_board_name(
    monkeypatch, board_name, want
):
    url = "https://job-boards.greenhouse.io/acme/jobs/123"
    calls = []

    def get(endpoint):
        calls.append(endpoint)
        if "bing.com/search?" in endpoint:
            return _rss_results([url]), endpoint
        if endpoint == "https://boards-api.greenhouse.io/v1/boards/acme":
            return json.dumps({"name": board_name, "content": "Public careers board"}), endpoint
        assert "/boards/acme/jobs/123?" in endpoint
        return json.dumps(
            {
                "id": 123,
                "title": "Security Engineer",
                "content": "Design production security controls. " * 4,
            }
        ), endpoint

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert result["status"] == want
    assert len(calls) == 3
    if want == "verified":
        assert result["posting"]["company"] == "Acme Inc."
        assert (
            result["posting"]["company_source"] == "https://boards-api.greenhouse.io/v1/boards/acme"
        )
        assert result["posting"]["posted_at"] is None


def test_independent_greenhouse_research_bounds_missing_board_metadata_fetches(monkeypatch):
    urls = [f"https://job-boards.greenhouse.io/acme{i}/jobs/{i}" for i in range(4)]
    calls = []

    def get(endpoint):
        calls.append(endpoint)
        if "bing.com/search?" in endpoint:
            return _rss_results(urls), endpoint
        if "/jobs/" in endpoint:
            identity = endpoint.split("/jobs/")[1].split("?")[0]
            return json.dumps(
                {
                    "id": int(identity),
                    "title": "Security Engineer",
                    "content": "Design production security controls. " * 4,
                }
            ), endpoint
        return json.dumps({"name": "Acme"}), endpoint

    monkeypatch.setattr(collectors, "_get_public", get)
    result = posting_research.research_employer_posting(
        {"company": "Acme", "title": "Security Engineer"}
    )
    assert len(calls) <= 5
    assert result["truncated"] is True
    assert result["status"] == "ambiguous" and result["posting"] is None
