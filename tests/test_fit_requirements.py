from datetime import datetime, timezone

from jobpilot.core import experience_priority, role_assessment, score_job

NOW = datetime(2026, 12, 18, 17, tzinfo=timezone.utc)
SETTINGS = {"target_roles": ["Platform Engineer", "Security Analyst", "Cloud Engineer"]}
PROFILE = {
    "skills": ["Azure", "SQL", "Python", "GitHub Actions", "AWS", "Docker", "SAML"],
    "education": [{"degree": "Bachelor's, Design"}],
    "certifications": ["CompTIA Security+"],
    "experience": [
        {
            "title": "Information Security Analyst",
            "start": "May 2023",
            "end": "October 2026",
            "facts": [
                {"text": "Performed access reviews and validated user access requests."},
                {"text": "Built single sign-on and just-in-time privileged access workflows."},
                {"text": "Investigated incident alerts and monitored security logs in Datadog."},
                {"text": "Built CI/CD pipelines and hardened AWS infrastructure as code."},
            ],
        }
    ],
}


def posting(title, description):
    return {"title": title, "description": description, "posted_at": NOW.isoformat()}


def test_experience_cap_uses_the_applicants_degree_path():
    platform = posting(
        "Databricks Platform Engineer",
        "Required Qualifications\n"
        "Bachelor's degree and 12 or more years of related experience; "
        "or Master's degree and 7 or more years of related experience.\n"
        "Enterprise Databricks administration, PySpark and Terraform. Experience in Azure, Python and SQL.\n"
        "Preferred Qualifications\nDatabricks certifications and 15 years in data engineering.",
    )
    assert "12+" in role_assessment(platform, PROFILE, SETTINGS)[1]
    graduate = {**PROFILE, "education": [{"degree": "Master of Science"}]}
    assert "7+" in role_assessment(platform, graduate, SETTINGS)[1]
    assert score_job(platform, PROFILE, SETTINGS, now=NOW) <= 45
    assert experience_priority(platform, now=NOW) == 1


def test_access_work_counts_more_than_generic_overlap_and_optional_tools():
    enterprise = posting(
        "Enterprise Security Analyst II",
        "Key Duties\nReview user access requests, provision accounts, conduct access reviews, "
        "and monitor security logs.\nMinimum Qualifications\n"
        "Two years (2) of security experience or five years in healthcare.\n"
        "Preferred Qualifications\nFamiliarity with SailPoint and nine years of administration.",
    )
    unrelated = posting(
        "Security Analyst",
        "Required Qualifications\nSix or more years of experience in application security. "
        "Proficiency in AWS, Python, SQL, Azure, GitHub Actions, and Docker.",
    )
    assert not role_assessment(enterprise, PROFILE, SETTINGS)[1]
    assert score_job(enterprise, PROFILE, SETTINGS, now=NOW) >= 80
    assert score_job(unrelated, PROFILE, SETTINGS, now=NOW) < 70
    assert experience_priority(enterprise, now=NOW) == 0


def test_preferred_and_non_applicant_years_do_not_become_minimums():
    junior = posting(
        "Cloud Engineer",
        "We have served our customers for 22 years.\nRequirements\n"
        "One or more years of hands-on AWS operations (five years preferred).\n"
        "Preferred Experience\n6+ years of Kubernetes.\n"
        "Applicants must have lived in the US for 3 of the last 5 years.",
    )
    assert role_assessment(junior, PROFILE, SETTINGS)[1] == ""
    assert experience_priority(junior, now=NOW) == 0


def test_required_certification_alternatives_use_certifications_not_posting_terms():
    role = posting(
        "Security Analyst",
        "Requirements\nMinimum 2 years in security.\n"
        "Must hold a current Security+ or CISSP certification.\n"
        "Perform access reviews and incident response.\nPreferred: CISM.",
    )
    trained = score_job(role, PROFILE, SETTINGS, now=NOW)
    skills_only = {**PROFILE, "skills": [*PROFILE["skills"], "Security+"], "certifications": []}
    assert trained >= 80
    assert score_job(role, skills_only, SETTINGS, now=NOW) < 80


def test_container_experience_does_not_satisfy_named_kubernetes_tenure():
    role = posting(
        "Cloud Engineer",
        "Required Qualifications\n"
        "3+ years in cloud operations, including 1+ years of Kubernetes in production.\n"
        "Experience with AWS, infrastructure as code, GitHub Actions, Python, and monitoring.",
    )
    evidenced = {**PROFILE, "skills": [*PROFILE["skills"], "Kubernetes"]}
    assert score_job(role, PROFILE, SETTINGS, now=NOW) < 80
    assert score_job(role, evidenced, SETTINGS, now=NOW) >= 80


def test_unlabelled_years_and_numbered_seniority_still_affect_fit():
    duties = "Build AWS infrastructure and CI/CD pipelines with Python, Docker, and monitoring."
    experienced = posting("Platform Engineer", duties + "\n8+ years in data engineering.")
    senior = posting("Cloud Engineer III", duties)
    midlevel = posting("Cloud Engineer II", duties)
    assert score_job(experienced, PROFILE, SETTINGS, now=NOW) <= 45
    assert score_job(senior, PROFILE, SETTINGS, now=NOW) < score_job(
        midlevel, PROFILE, SETTINGS, now=NOW
    )
    assert experience_priority(senior, now=NOW) == 1
    assert experience_priority(midlevel, now=NOW) == 0
