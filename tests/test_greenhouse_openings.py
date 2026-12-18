from jobpilot.store import Store


def posting(variant, **changes):
    return {
        "url": f"https://job-boards.greenhouse.io/example/jobs/{variant}",
        "title": "Associate Cloud Engineer",
        "company": "Example",
        "source": "greenhouse",
        "greenhouse_opening": "greenhouse:example:1001",
        "location": "Remote, USA",
        "is_remote": True,
        "fit": 85,
        **changes,
    }


def test_greenhouse_opening_has_one_opportunity_and_preserves_all_variant_pdfs(tmp_path):
    store = Store(tmp_path / "jobs.db")
    primary = store.add_job(posting(40, documents={"resumeforge_pdf": "primary.pdf"}))
    alt = store.add_job(posting(41, documents={"resumeforge_pdf": "alternative.pdf"}))
    separate = store.add_job(posting(42, greenhouse_opening="greenhouse:example:1002"))

    rows = {row["id"]: row for row in store.grouped_jobs()}
    assert rows[primary["id"]]["alternate_posting_ids"] == [alt["id"]]
    assert rows[alt["id"]]["hidden_opportunity"]
    assert not rows[separate["id"]].get("hidden_opportunity")
    assert store.get_job(alt["id"])["documents"]["resumeforge_pdf"] == "alternative.pdf"

    store.mark_applied(alt["id"], True)
    rows = {row["id"]: row for row in store.grouped_jobs()}
    assert rows[primary["id"]]["hidden_opportunity"]
    assert rows[alt["id"]]["applied"]
    store.mark_applied(alt["id"], False)

    store.remove_job(primary["id"])
    assert next(row for row in store.grouped_jobs() if row["id"] == alt["id"])["hidden_opportunity"]
    assert store.add_job(posting(43)) is None
    assert store.get_job(alt["id"])["documents"]["resumeforge_pdf"] == "alternative.pdf"


def test_saved_direct_and_short_urls_match_only_verified_board_variants(monkeypatch):
    from jobpilot import greenhouse_openings as openings

    original = "https://example.com/careers?gh_jid=40"
    other = "https://example.com/careers?gh_jid=41"
    short = "https://grnh.se/shortcode"
    monkeypatch.setattr(
        openings,
        "board_routes",
        lambda _: {
            original: "greenhouse:example:1001",
            other: "greenhouse:example:1001",
        },
    )
    monkeypatch.setattr(openings, "short_target", lambda _: other + "&gh_src=shortcode")
    rows = [
        posting(40, id=1, url=original, greenhouse_opening=None, ats_board="example"),
        posting(41, id=2, source="indeed", url=short, greenhouse_opening=None),
        posting(44, id=3, greenhouse_opening=None),
    ]
    assert openings.learn_openings(rows, boards=["example"]) == {
        1: "greenhouse:example:1001",
        2: "greenhouse:example:1001",
    }
