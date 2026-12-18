from jobpilot.store import Store


def test_resolve_all_problems_preserves_history_and_accepts_new_problems(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    first = store.add_problem("First search failed", category="search")
    second = store.add_problem("Document preparation failed", category="documents")
    old = store.resolve_problem(store.add_problem("Earlier failure")["id"])
    job = store.add_job({"url": "https://example.com/job", "status": "applied"})

    assert set(store.resolve_all_problems()) == {first["id"], second["id"]}
    assert Store(store.path).resolve_all_problems() == []
    records = {row["id"]: row for row in store.problems()}
    assert records[old["id"]] == old
    assert len(records) == 3 and all(row["resolved"] for row in records.values())
    assert store.get_job(job["id"])["status"] == "applied"
    new = store.add_problem("First search failed", category="search")
    assert not new["resolved"] and new["id"] != first["id"]


def test_discovery_enrichment_keeps_active_normal_browser_handoff_held(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    saved = s.add_job(
        {
            "url": "https://example.com/job/manual",
            "status": "needs_review",
            "browser_handoff": {"mode": "default_browser", "state": "opened"},
            "note": "Manual application in progress",
        }
    )
    updated = s.add_job(
        {
            "url": saved["url"],
            "title": "Security Engineer",
            "company": "Fixture",
            "description": "New description from employer discovery",
            "status": "queued",
        }
    )
    assert updated["status"] == "needs_review"
    assert updated["note"] == saved["note"]
    assert updated["description"]
    s.recover()
    assert s.get_job(saved["id"])["status"] == "needs_review"


def test_persistence_dedup_and_metrics(tmp_path):
    path = tmp_path / "db.sqlite"
    s = Store(path)
    a = s.add_job(
        {
            "title": "Security Engineer",
            "company": "Test",
            "url": "https://example.com/job/1?utm_source=a",
            "fit": 90,
        }
    )
    b = s.add_job(
        {
            "title": "Security Engineer",
            "company": "Test",
            "url": "https://example.com/job/1",
            "fit": 90,
        }
    )
    assert a["id"] == b["id"]
    assert len(Store(path).jobs()) == 1
    s.update_job(a["id"], status="confirmed", confirmed_at=s.now())
    s.add_job(
        {
            "title": "Other",
            "company": "Test",
            "url": "https://example.com/job/2",
            "status": "needs_review",
        }
    )
    assert s.metrics()["success_rate"] == 100.0
    assert s.metrics()["confirmed"] == 1
    assert s.metrics()["review"] == 1


def test_uncertain_submission_recovers_to_review(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    j = s.add_job({"title": "Role", "company": "Test", "url": "https://example.com/1"})
    s.update_job(j["id"], status="submitting")
    s.recover()
    assert s.get_job(j["id"])["status"] == "needs_review"
    assert "uncertain" in s.get_job(j["id"])["note"].lower()


def test_restart_releases_stale_review_session_without_retrying_uncertainty(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    j = s.add_job(
        {
            "title": "Role",
            "company": "Test",
            "url": "https://example.com/1",
            "status": "needs_review",
            "uncertain": True,
            "submission_checkpoint_at": "original",
            "review_session": {"nonce": "old-session", "state": "opened"},
        }
    )
    s.recover()
    current = s.get_job(j["id"])
    assert current["review_session"]["state"] == "closed"
    assert current["uncertain"] and current["status"] == "needs_review"
    assert current["submission_checkpoint_at"] == "original"


def test_setting_round_trip(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    s.set("answers", {"sponsorship": "No"})
    assert Store(tmp_path / "db.sqlite").get("answers")["sponsorship"] == "No"


def test_duplicate_source_can_fill_missing_metadata_without_clearing_attempted_review(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    first = s.add_job(
        {
            "url": "https://example.com/job/1",
            "title": "Job from email",
            "company": "",
            "description": "",
            "status": "needs_review",
        }
    )
    better = s.add_job(
        {
            "url": "https://example.com/job/1?utm_source=email",
            "title": "Security Engineer",
            "company": "Example",
            "description": "AWS role details",
            "status": "queued",
            "fit": 80,
        }
    )
    assert better["id"] == first["id"]
    assert better["company"] == "Example"
    assert better["status"] == "queued"
    s.update_job(
        first["id"], status="needs_review", attempts=1, note="Unknown required screening answer."
    )
    again = s.add_job(
        {
            "url": "https://example.com/job/1",
            "title": "Security Engineer",
            "company": "Example",
            "description": "AWS full job description updated.",
            "status": "queued",
        }
    )
    assert again["status"] == "needs_review"
    assert again["note"] == "Unknown required screening answer."


def test_verified_route_upgrade_matches_original_source_and_preserves_submission_state(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    first = s.add_job(
        {
            "url": "https://linkedin.com/jobs/view/123",
            "title": "Security Engineer",
            "company": "Acme",
        }
    )
    s.update_job(
        first["id"],
        status="needs_review",
        uncertain=True,
        attempts=1,
        documents={"resume_pdf": "original.pdf"},
        note="Receipt uncertain",
    )
    upgraded = s.add_job(
        {
            "url": "https://example.com/careers/123",
            "apply_url": "https://example.com/careers/123",
            "source_url": "https://www.linkedin.com/jobs/view/123/?utm_source=search",
            "title": "Security Engineer",
            "company": "Acme",
            "status": "queued",
        }
    )
    assert upgraded["id"] == first["id"]
    assert len(s.jobs()) == 1
    assert upgraded["apply_url"] == "https://example.com/careers/123"
    assert upgraded["uncertain"] is True
    assert upgraded["status"] == "needs_review"
    assert upgraded["attempts"] == 1
    assert upgraded["documents"] == {"resume_pdf": "original.pdf"}
    assert upgraded["note"] == "Receipt uncertain"


def test_public_provider_identity_deduplicates_greenhouse_hosts_and_keeps_employer_number(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    first = s.add_job(
        {
            "url": "https://boards.greenhouse.io/acme/jobs/123",
            "company": "Acme",
            "requisition_id": "123",
        }
    )
    second = s.add_job(
        {
            "url": "https://job-boards.greenhouse.io/acme/jobs/123",
            "company": "Acme Inc.",
            "requisition_id": "REQ-9",
            "employer_requisition_id": "REQ-9",
        }
    )
    assert second["id"] == first["id"]
    assert second["requisition_id"] == "123"
    assert second["employer_requisition_id"] == "REQ-9"
    assert second["provider_identity"] == "greenhouse:acme:123"
    separate = s.add_job(
        {
            "url": "https://boards.greenhouse.io/other/jobs/123",
            "company": "Acme",
            "requisition_id": "123",
        }
    )
    assert separate["id"] != first["id"]


def test_research_converges_into_applied_record_without_losing_files_or_history(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    receipt = tmp_path / "receipt.txt"
    receipt.write_text("receipt")
    draft = tmp_path / "draft.pdf"
    draft.write_bytes(b"draft")
    applied = s.add_job(
        {
            "url": "https://boards.greenhouse.io/acme/jobs/123",
            "title": "Security Engineer",
            "company": "Acme",
            "status": "applied",
            "applied_at": "2026-12-01",
            "documents": {"resume_pdf": str(receipt)},
            "evidence": ["receipt-reference"],
            "attempts": 1,
        }
    )
    alert = s.add_job(
        {
            "url": "https://linkedin.com/jobs/view/999",
            "source": "email",
            "description_missing": True,
            "documents": {"resume_pdf": str(draft)},
            "note": "Prior preparation",
        }
    )
    merged = s.reconcile_job_identity(
        alert["id"],
        {
            "apply_url": "https://job-boards.greenhouse.io/acme/jobs/123",
            "title": "Security Engineer",
            "company": "Acme Inc.",
            "description": "Verified employer description",
            "description_missing": False,
            "requisition_id": "123",
            "employer_requisition_id": "REQ-9",
            "status": "queued",
            "alert_research": {"state": "verified"},
        },
    )
    assert merged["id"] == applied["id"]
    assert merged["status"] == "applied"
    assert merged["applied_at"] == "2026-12-01"
    assert merged["evidence"] == ["receipt-reference"]
    assert merged["documents"] == {"resume_pdf": str(receipt)}
    assert s.get_job(alert["id"]) is None and len(s.jobs()) == 1
    assert "https://linkedin.com/jobs/view/999" in merged["known_urls"]
    assert any(
        row["job_id"] == alert["id"] and row["payload"]["documents"]["resume_pdf"] == str(draft)
        for row in merged["identity_merge_history"]
    )
    assert receipt.read_text() == "receipt" and draft.read_bytes() == b"draft"
    assert s.add_job({"url": "https://linkedin.com/jobs/view/999"})["id"] == applied["id"]


def test_research_of_applied_row_cannot_reopen_or_replace_documents(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    job = s.add_job(
        {
            "url": "https://example.com/jobs/1",
            "status": "applied",
            "documents": {"resume_pdf": "original.pdf"},
            "applied_at": "2026-12-01",
        }
    )
    result = s.reconcile_job_identity(
        job["id"],
        {
            "status": "queued",
            "documents": {"resume_pdf": "new.pdf"},
            "description": "Verified source text",
        },
    )
    assert result["status"] == "applied"
    assert result["documents"] == {"resume_pdf": "original.pdf"}
    assert result["description"] == "Verified source text"


def test_reconciliation_rolls_back_all_rows_on_invalid_payload(tmp_path):
    import pytest

    s = Store(tmp_path / "db.sqlite")
    first = s.add_job({"url": "https://boards.greenhouse.io/acme/jobs/123", "status": "applied"})
    second = s.add_job({"url": "https://linkedin.com/jobs/view/999"})
    with pytest.raises(TypeError):
        s.reconcile_job_identity(second["id"], {"apply_url": first["url"], "description": object()})
    assert len(s.jobs()) == 2
    assert s.get_job(second["id"])["url"] == second["url"]


def test_recovered_source_problems_use_structured_category_and_preserve_manual_resolution(tmp_path):
    s = Store(tmp_path / "db.sqlite")
    matched = s.add_problem("Source unavailable", category="search", source="LinkedIn")
    legacy = s.add_problem("LinkedIn search is temporarily unavailable.", category="search")
    unrelated = s.add_problem("Indeed search unavailable", category="search", source="indeed")
    documents = s.add_problem("LinkedIn document preparation failed", category="documents")
    manual = s.resolve_problem(s.add_problem("LinkedIn access denied", category="search")["id"])
    misleading = s.add_problem("LinkedInspiration unavailable", category="search")
    assert s.resolve_source_problems("linkedin", category="search") == 2
    rows = {row["id"]: row for row in s.problems()}
    assert rows[matched["id"]]["resolved"] and rows[legacy["id"]]["resolved"]
    assert rows[manual["id"]] == manual
    assert all(not rows[row["id"]]["resolved"] for row in [unrelated, documents, misleading])
