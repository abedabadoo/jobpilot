from jobpilot.store import Store

DESCRIPTION = """The enterprise cybersecurity engineer protects customer and organizational data
while keeping production infrastructure available. Investigate security alerts, confirm their
severity, gather evidence, and coordinate incident containment with the on-call team. Track open
vulnerabilities and verify remediation with application owners and infrastructure engineers.
Implement network and identity controls, maintain the audit trail for access reviews, and improve
the automation used to collect evidence for recurring audits. Monitor endpoint telemetry, review
logging coverage, maintain alerting rules, and explain findings to teams with different technical
backgrounds. The role supports both Windows systems and production cloud environments across a
distributed organization. Applicants should have three to five years in enterprise security or a
related infrastructure role. Experience hardening cloud workloads, tuning network monitoring, and
using SIEM tools to investigate live production incidents is valuable. The team will share
documentation and training opportunities with the selected candidate."""


def posting(**changes):
    return {
        "company": "Example Security",
        "title": "Cybersecurity Engineer",
        "location": "Cincinnati, OH, USA",
        "is_remote": False,
        "source": "indeed",
        "url": "https://indeed.com/viewjob?jk=example",
        "apply_url": "https://myjobs.adp.com/example/cx/job-details?reqId=5001234567001",
        "description": DESCRIPTION,
        "posted_at": "2026-12-18",
        "qualification_fit": 90,
        **changes,
    }


def mirror(**changes):
    return posting(
        **{
            "company": "Example Security, Inc.",
            "location": "Cincinnati, OH",
            "source": "linkedin",
            "url": "https://linkedin.com/jobs/view/55401",
            "apply_url": None,
            "description": "About this job\n\n" + DESCRIPTION,
            "posted_at": "2026-12-12",
            **changes,
        }
    )


def test_new_syndicated_copy_uses_existing_row_and_preserves_employer_link(tmp_path):
    store = Store(tmp_path / "jobs.db")
    saved = store.add_job(posting(documents={"resumeforge_pdf": "checked.pdf"}))
    updated = store.add_job(mirror())

    assert updated["id"] == saved["id"]
    assert len(store.jobs()) == 1
    assert updated["documents"] == saved["documents"]
    assert updated["apply_url"] == saved["apply_url"]
    assert mirror()["url"] in updated["known_urls"]
    assert updated["posted_at"] == saved["posted_at"]


def test_later_employer_link_improves_a_syndicated_copy_without_creating_an_opportunity(tmp_path):
    store = Store(tmp_path / "jobs.db")
    saved = store.add_job(mirror(posted_at="2020-01-01"))
    updated = store.add_job(posting(posted_at="2020-01-07"))

    assert updated["id"] == saved["id"]
    assert updated["created_at"] == saved["created_at"]
    assert updated["posted_at"] == "2020-01-07"
    assert updated["apply_url"] == posting()["apply_url"]


def test_existing_syndicated_copies_share_one_opportunity_and_keep_both_documents(tmp_path):
    store = Store(tmp_path / "jobs.db")
    saved = store.add_job(posting(documents={"resumeforge_pdf": "primary.pdf"}))
    alternate = store.add_job(
        mirror(location="Location pending", documents={"resumeforge_pdf": "alternate.pdf"})
    )
    store.update_job(alternate["id"], location=mirror()["location"])

    rows = {job["id"]: job for job in store.grouped_jobs()}
    assert rows[saved["id"]]["alternate_posting_ids"] == [alternate["id"]]
    assert not rows[saved["id"]]["hidden_opportunity"]
    assert rows[alternate["id"]]["hidden_opportunity"]
    assert rows[alternate["id"]]["documents"]["resumeforge_pdf"] == "alternate.pdf"

    store.mark_applied(alternate["id"], True)
    assert all(job["hidden_opportunity"] for job in store.grouped_jobs())
    store.mark_applied(alternate["id"], False)

    store.remove_job(saved["id"])
    assert store.grouped_jobs()[0]["hidden_opportunity"]
    assert store.add_job(mirror()) is None
    assert store.get_job(alternate["id"])["documents"]["resumeforge_pdf"] == "alternate.pdf"


def test_similar_job_postings_keep_distinct_requisitions_locations_and_reposts(tmp_path):
    store = Store(tmp_path / "jobs.db")
    store.add_job(posting(employer_requisition_id="REQ-123"))
    for changes in (
        {"employer_requisition_id": "REQ-456"},
        {"url": "https://linkedin.com/jobs/view/55402", "location": "Columbus, OH"},
        {"url": "https://linkedin.com/jobs/view/55403", "posted_at": "2026-11-18"},
        {"url": "https://linkedin.com/jobs/view/55404", "description": "Join our security team."},
    ):
        store.add_job(mirror(**changes))

    assert len(store.grouped_jobs()) == 5
    assert not any(job.get("hidden_opportunity") for job in store.grouped_jobs())


def test_ambiguous_syndicated_copy_does_not_join_separate_employer_openings(tmp_path):
    store = Store(tmp_path / "jobs.db")
    store.add_job(posting())
    store.add_job(
        posting(
            url="https://indeed.com/viewjob?jk=example-second",
            apply_url="https://myjobs.adp.com/example/cx/job-details?reqId=5001234567002",
        )
    )
    store.add_job(mirror())

    assert len(store.grouped_jobs()) == 3
    assert not any(job.get("hidden_opportunity") for job in store.grouped_jobs())
