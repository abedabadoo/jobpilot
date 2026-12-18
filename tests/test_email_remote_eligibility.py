import pytest

from jobpilot import collectors
from jobpilot.core import eligibility

SETTINGS = {"location": "Cincinnati, OH", "remote": True}


@pytest.mark.parametrize(
    "title,location,description",
    [
        (
            "AI Forward Deployed Engineer - Finance-focused (US)",
            "Portland, OR",
            "This is a REMOTE role open to candidates based in US.",
        ),
        (
            "SRE Security Engineer",
            "Carmel, IN",
            "Your work is performed as a Remote employee, with occasional team alignment meetings as needed.",
        ),
        ("Remote GRC Analyst", "Chicago, IL", "Support governance and risk activities."),
    ],
)
def test_verified_role_remote_evidence_allows_us_city_labels(title, location, description):
    assert (
        eligibility({"title": title, "location": location, "description": description}, SETTINGS)[0]
        == "eligible"
    )


@pytest.mark.parametrize(
    "description",
    [
        "Collaborate with remote teams using remote access tools.",
        "Our remote employees receive home office benefits.",
        "We are a remote company with offices across the United States.",
        "Remote work benefits include flexible schedules for eligible employees.",
        "This role is not remote.",
        "This role is remote access engineering for enterprise systems.",
    ],
)
def test_remote_boilerplate_does_not_establish_role_eligibility(description):
    assert (
        eligibility(
            {"title": "Security Engineer", "location": "Chicago, IL", "description": description},
            SETTINGS,
        )[0]
        == "excluded"
    )


def test_remote_access_title_does_not_establish_workplace():
    assert (
        eligibility({"title": "Remote Access Engineer", "location": "Chicago, IL"}, SETTINGS)[0]
        == "excluded"
    )


@pytest.mark.parametrize(
    "restriction",
    [
        "This is a remote role open to candidates based in Canada.",
        "This is a remote role open to candidates based in California.",
        "This is a remote role open to candidates based in US, excluding Ohio.",
        "Your work is performed as a Remote employee. Candidates must reside in California or Texas.",
        "Your work is performed as a Remote employee. Candidates must reside in CA or TX.",
    ],
)
def test_remote_role_preserves_country_and_state_restrictions(restriction):
    assert eligibility(
        {"title": "Security Engineer", "location": "Chicago, IL", "description": restriction},
        SETTINGS,
    )[0] in {"excluded", "review"}


@pytest.mark.parametrize(
    "requirement",
    [
        "This role requires on-site work in Chicago three days per week.",
        "This position is hybrid with three days in the office.",
        "This is an onsite role.",
        "This role is not a remote role.",
    ],
)
def test_authoritative_office_requirements_override_remote_title(requirement):
    assert (
        eligibility(
            {"title": "Remote GRC Analyst", "location": "Chicago, IL", "description": requirement},
            SETTINGS,
        )[0]
        == "excluded"
    )


def test_remote_role_with_permitted_residence_state_remains_eligible():
    assert (
        eligibility(
            {
                "title": "Security Engineer",
                "location": "Chicago, IL",
                "description": "This is a remote role. Candidates must reside in Ohio.",
            },
            SETTINGS,
        )[0]
        == "eligible"
    )


@pytest.mark.parametrize("restriction_source", ["description", "location"])
@pytest.mark.parametrize(
    "states,want",
    [
        ("California and Ohio", "excluded"),
        ("CA, OH", "excluded"),
        ("CA, TX, and OH", "excluded"),
        ("California and Texas", "eligible"),
        ("CA, TX", "eligible"),
    ],
)
def test_remote_state_exclusion_lists_check_every_state(restriction_source, states, want):
    job = {
        "title": "Security Engineer",
        "location": "Chicago, IL",
        "description": "This is a remote role.",
    }
    if restriction_source == "description":
        job["description"] += f" Candidates must reside in the US, excluding {states}."
    else:
        job["location"] = f"Remote - US (excluding {states})"
    assert eligibility(job, SETTINGS)[0] == want


@pytest.mark.parametrize(
    "workplace,want", [("Remote", "eligible"), ("Hybrid", "excluded"), ("On-site", "excluded")]
)
def test_linkedin_workplace_metadata_reaches_eligibility(monkeypatch, workplace, want):
    url = "https://www.linkedin.com/jobs/view/123/"
    page = f'''<link rel="canonical" href="{url}"><main>
    <h1 class="top-card-layout__title">Security Engineer</h1>
    <a class="topcard__org-name-link">Acme</a>
    <span class="topcard__flavor--bullet">Chicago, IL</span>
    <span class="workplace-type">{workplace}</span>
    <section class="description__text"><div class="show-more-less-html__markup">
    Support governance and risk activities.
    </div></section></main>'''
    monkeypatch.setattr(collectors, "validate_public_url", lambda url: url)
    monkeypatch.setattr(collectors, "_get_public", lambda url: (page, url))
    job = collectors.fetch_job(url)
    assert eligibility(job, SETTINGS)[0] == want
    assert workplace in job["location"]
    assert job["is_remote"] is (workplace == "Remote")
    assert job["posted_at"] is None
