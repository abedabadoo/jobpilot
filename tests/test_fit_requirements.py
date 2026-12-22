from datetime import datetime, timedelta, timezone

from jobpilot.core import experience_priority, qualification_assessment, role_assessment, score_job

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
    assert score_job(role, PROFILE, SETTINGS, now=NOW) < 80
    listed = {**PROFILE, "skills": [*PROFILE["skills"], "Kubernetes"]}
    assert score_job(role, listed, SETTINGS, now=NOW) < 80
    evidenced = {
        **listed,
        "experience": [
            {
                **PROFILE["experience"][0],
                "facts": [
                    *PROFILE["experience"][0]["facts"],
                    {"text": "Operated Kubernetes in production for 2 years."},
                ],
            }
        ],
    }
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


def test_named_platform_tenure_limits_fit_and_softens_only_with_direct_evidence():
    role = posting(
        "Cloud Engineer (Nutanix NC2)",
        "Responsibilities\nDeploy Cloud Clusters (NC2) on AWS or Microsoft Azure and document implementation.\n"
        "Required Qualifications\nHands-on Nutanix deployment and infrastructure troubleshooting.\n"
        "Preferred Qualifications\nCloud networking and vendor coordination.\n"
        "Tools and Technologies\nNutanix Cloud Platform\nNutanix Acropolis Hypervisor (AHV)\n"
        "Nutanix Prism\nExperience:\nNutanix Cloud Clusters (NC2): 2 years (Required)",
    )
    with_cloud = {
        **PROFILE,
        "skills": [*PROFILE["skills"], "Networking", "Technical documentation"],
    }
    fresh, details = qualification_assessment(role, with_cloud, SETTINGS, now=NOW)
    assert 30 <= fresh <= 70
    assert any("Nutanix" in x and "2 years" in x for x in details["limits"])
    assert "Nutanix Cloud Clusters (NC2)" in details["unverified"]
    assert "Nutanix Cloud Clusters (NC2)" not in details["supported"]
    assert score_job(role, with_cloud, SETTINGS, now=NOW + timedelta(hours=24, minutes=1)) < 60
    on_workspace = {
        **with_cloud,
        "skills": [*with_cloud["skills"], "Nutanix Prism", "Nutanix AHV"],
        "experience": [
            {
                **with_cloud["experience"][0],
                "facts": [
                    *with_cloud["experience"][0]["facts"],
                    {"text": "Deployed and operated Nutanix Cloud Clusters (NC2) on AWS."},
                ],
            },
        ],
    }
    higher, details = qualification_assessment(role, on_workspace, SETTINGS, now=NOW)
    assert higher > fresh
    assert "Nutanix Cloud Clusters (NC2)" in details["supported"]


def test_unlisted_product_is_detected_from_title_and_required_work():
    role = posting(
        "Cloud Engineer (ExampleGrid XDR)",
        "Responsibilities\nDeploy ExampleGrid XDR agents and monitor event logs.\n"
        "Required Qualifications\nHands-on administration of ExampleGrid XDR in production.\n"
        "Experience with AWS, Python, monitoring, networking and technical documentation.",
    )
    fit, details = qualification_assessment(role, PROFILE, SETTINGS, now=NOW)
    assert fit <= 70
    assert "ExampleGrid XDR" in details["unverified"]


def test_preferred_specialty_experience_is_not_a_mandatory_minimum():
    role = posting(
        "Security Analyst",
        "Required Qualifications\nReview access requests and investigate incidents.\n"
        "Five years of U.S. industry experience in cybersecurity is highly preferred.\n"
        "Preferred Qualifications\nCisco administration: 10 years (Preferred).",
    )
    _, details = qualification_assessment(role, PROFILE, SETTINGS, now=NOW)
    assert details["minimum_years"] is None
    assert not details["limits"]


def test_workflow_tool_alternatives_do_not_become_sole_required_specialties():
    role = posting(
        "Identity Security Analyst",
        "Responsibilities\nTriage access requests in ServiceNow and document the results.\n"
        "Author ServiceNow service tickets and review access controls.\n"
        "Required Qualifications\nTwo years of information security experience.\n"
        "Experience with ServiceNow or a comparable ITSM platform.\n"
        "Tools: SailPoint, ServiceNow, Slack.\n"
        "Preferred Qualifications\nExperience with SailPoint.",
    )
    _, details = qualification_assessment(role, PROFILE, SETTINGS, now=NOW)
    assert not details["missing_primary_specialties"]
    assert details["minimum_years"] == 2


def test_production_software_requirement_is_separate_from_cloud_automation():
    role = posting(
        "Software Engineer, Cloud Infrastructure",
        "You Have\nHands-on AWS, Python, CI/CD, Docker, and infrastructure as code.\n"
        "Software engineering skills beyond infrastructure configuration.",
    )
    settings = {"target_roles": ["Cloud Infrastructure Engineer"]}
    fit, detail = qualification_assessment(role, PROFILE, settings, now=NOW)
    assert fit <= 78 and any("production software" in text for text in detail["limits"])
    work = {
        **PROFILE,
        "experience": [
            {
                **PROFILE["experience"][0],
                "facts": [
                    *PROFILE["experience"][0]["facts"],
                    {"text": "Built, deployed, and maintained production software services."},
                ],
            }
        ],
    }
    assert score_job(role, work, settings, now=NOW) > fit


def test_security_duties_and_preferred_certification_count_with_a_qualifications_section():
    posting = {
        "title": "Information Security Analyst",
        "posted_at": (NOW - timedelta(days=5)).isoformat(),
        "description": """Position Summary
Support a business information security program.
Duties and Responsibilities
* Assess security threats and respond to security incidents.
* Support identity and access management controls.
* Assess and document third-party and vendor security risks.
* Support security reporting, audit readiness, and compliance.
Minimum Qualifications
* Bachelor's degree in Cybersecurity or an equivalent combination of education and experience.
* Foundational knowledge of cybersecurity and networking.
* Familiarity with Microsoft Windows and Microsoft 365.
It's a Plus if You Have:
* Industry certifications such as CompTIA Security+ or GCIH.
""",
    }
    profile = {
        **PROFILE,
        "experience": [
            {
                **PROFILE["experience"][0],
                "facts": [
                    {"text": "Investigated security incidents using Windows and TCP/IP logs."},
                    {"text": "Operated identity and access management controls."},
                    {"text": "Conducted third-party risk reviews for customer-facing vendors."},
                    {"text": "Led SOC 2 and ISO 27001 audits and gathered audit evidence."},
                ],
            }
        ],
    }
    fit, details = qualification_assessment(posting, profile, SETTINGS, now=NOW)
    assert {"Incident response", "Access management", "Third-party risk"} <= set(
        details["supported"]
    )
    assert "Microsoft 365" in details["unverified"]
    assert "Security+" in details["preferred_certifications"]
    assert not details["limits"]
    assert (
        fit
        > qualification_assessment(posting, {**profile, "certifications": []}, SETTINGS, now=NOW)[0]
    )
    assert score_job(posting, profile, SETTINGS, now=NOW) >= 80


def test_security_engineering_counts_hardening_and_vulnerability_work():
    posting = {
        "title": "Cybersecurity Engineer",
        "posted_at": (NOW - timedelta(days=4)).isoformat(),
        "description": """Essential Duties and Responsibilities
* Monitor security systems, alerts, and logs and respond to cybersecurity incidents.
* Review vulnerability assessments and coordinate vulnerability remediation.
* Implement security hardening standards for infrastructure and cloud environments.
* Configure tools such as SIEM, EDR, MFA and vulnerability management platforms.
* Use automation to improve threat detection, incident response, and vulnerability management.
* Participate in security audits, business continuity, and disaster recovery.
Knowledge, Skills, and Abilities
* Strong knowledge of networking, endpoint security, cloud security, and identity and access management.
* Knowledge of frameworks such as NIST CSF, CIS Controls, and ISO 27001.
Education and Work Experience
* 3–5 years of experience in cybersecurity, systems administration, or related IT work.
* Familiarity with AWS or Entra ID is preferred.
""",
    }
    profile = {
        **PROFILE,
        "experience": [
            {
                **PROFILE["experience"][0],
                "facts": [
                    {
                        "text": "Hardened AWS through infrastructure as code and enforced IAM key rotation."
                    },
                    {
                        "text": "Investigated security alerts and identified potentially malicious activity."
                    },
                    {"text": "Performed vulnerability analysis and tracked remediation actions."},
                    {
                        "text": "Used TCP/IP and SIEM during incident response and supported ISO 27001 audits."
                    },
                ],
            }
        ],
    }
    _, details = qualification_assessment(posting, profile, SETTINGS, now=NOW)
    assert {"Cloud security", "Security hardening", "Incident response"} <= set(
        details["supported"]
    )
    assert "Endpoint security" in details["unverified"]
    assert details["minimum_years"] == 3
    without_hardening = {
        **profile,
        "experience": [
            {
                **profile["experience"][0],
                "facts": profile["experience"][0]["facts"][1:],
            }
        ],
    }
    _, without_work = qualification_assessment(posting, without_hardening, SETTINGS, now=NOW)
    assert "Cloud security" in without_work["unverified"]
    assert score_job(posting, profile, SETTINGS, now=NOW) > score_job(
        posting, without_hardening, SETTINGS, now=NOW
    )
