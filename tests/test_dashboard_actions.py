import copy
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

PDF_BYTES = b"%PDF-1.4\n% JobPilot document download fixture\n%%EOF\n"
RESUME_PATH = "C:/JobPilot-fixture/JobPilot RF Docs/Northstar Labs - Cloud Security Engineer/Alnajjar_Resume.pdf"
DOCUMENTS = {
    "resumeforge_pdf": RESUME_PATH,
    "resumeforge_cover_pdf": "C:/JobPilot-fixture/JobPilot RF Docs/Northstar Labs - Cloud Security Engineer/Alnajjar_CoverLetter.pdf",
}


@pytest.fixture
def dashboard():
    web = Path(__file__).resolve().parents[1] / "web"
    downloads = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/api/artifact":
                downloads.append(parse_qs(parsed.query)["path"][0])
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", 'attachment; filename="resume.pdf"')
                self.send_header("Content-Length", str(len(PDF_BYTES)))
                self.end_headers()
                self.wfile.write(PDF_BYTES)
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(web)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    now = "2026-10-26T15:00:00+00:00"
    job = {
        "id": 1,
        "title": "Cloud Security Engineer",
        "company": "Northstar Labs",
        "location": "Chicago, IL",
        "source": "Employer",
        "url": "https://careers.example.com/jobs/security",
        "description": "Build security tools with AWS and Python.",
        "posted_at": now,
        "created_at": now,
        "fit": 92,
        "status": "prepared",
        "keywords": {"terms": ["AWS", "Python"]},
        "documents": DOCUMENTS,
    }
    state = {
        "jobs": [job],
        "events": [],
        "metrics": {},
        "worker": {"searching": False, "submitting": False, "heartbeat": now},
        "settings": {"search_enabled": False, "target_roles": ["Security Engineer"]},
        "profile": {
            "name": "Jordan Morgan",
            "email": "jordan@example.com",
            "skills": ["AWS", "Python"],
            "experience": [],
        },
        "answers": {},
    }
    problem = {
        "id": 10,
        "job_id": 1,
        "title": job["title"],
        "company": job["company"],
        "url": job["url"],
        "message": "Documents could not be prepared. Try generating them again.",
        "created_at": now,
        "category": "documents",
        "resolved": False,
    }
    # Keep the problem stale when a poll races a successful resolution.
    state["problems"] = [problem]
    control = {
        "calls": [],
        "held": [],
        "hold_state": False,
        "problem_reads": 0,
        "keyword_reads": 0,
        "state_status": 200,
        "resolve_status": 200,
        "open_status": 200,
        "downloads": downloads,
        "settings_status": 200,
    }

    def route_api(route):
        path = urlsplit(route.request.url).path
        if path == "/api/artifact":
            route.continue_()
            return
        if path == "/api/state" and control["hold_state"]:
            control["held"].append(route)
            return
        status = 200
        if path == "/api/session":
            result = {"token": "fixture-token"}
        elif path == "/api/state":
            status = control["state_status"]
            result = (
                {
                    **state,
                    "jobs": [
                        {k: v for k, v in row.items() if k != "keywords"} if row else row
                        for row in state["jobs"]
                    ],
                }
                if status == 200
                else {"detail": "Fixture service error."}
            )
        elif path == "/api/jobs/1/keywords":
            control["keyword_reads"] += 1
            result = job["keywords"]
        elif path == "/api/problems":
            control["problem_reads"] += 1
            # Deliberately stale, as a poll started before resolution can be.
            result = {"problems": [copy.deepcopy(problem)]}
        elif route.request.method == "POST":
            control["calls"].append((path, route.request.post_data_json))
            if path in {"/api/settings", "/api/control"}:
                payload = route.request.post_data_json
                status = control["settings_status"]
                if status == 200:
                    state["settings"].update({k: v for k, v in payload.items() if k != "action"})
                    monitor = state.get("search_monitor")
                    if monitor:
                        monitor["enabled"] = state["settings"].get("search_enabled", False)
                        monitor["interval_minutes"] = state["settings"].get(
                            "search_interval_minutes", 30
                        )
                result = {"ok": True} if status == 200 else {"detail": "Please try again."}
            elif path == "/api/application-sync":
                folder = route.request.post_data_json["folder"]
                state["application_sync"] = {
                    "folder": folder,
                    "state": "ready" if folder else "off",
                    "peers": int(bool(folder)),
                    "synced_at": now,
                }
                result = {"ok": True, "application_sync": state["application_sync"]}
            elif path == "/api/problems/10/resolve":
                status = control["resolve_status"]
                result = {"ok": True} if status == 200 else {"detail": "Please try again."}
            elif path == "/api/problems/resolve-all":
                status = control["resolve_status"]
                ids = [row["id"] for row in state["problems"] if not row.get("resolved")]
                result = (
                    {"ok": True, "resolved_ids": ids, "resolved_count": len(ids)}
                    if status == 200
                    else {"detail": "Please try again."}
                )
            elif path == "/api/artifact/open":
                status = control["open_status"]
                result = (
                    {"opened": True}
                    if status == 200
                    else {"detail": "This document could not be opened. Download it instead."}
                )
            elif path == "/api/profile/sync/resolve":
                state["profile_sync"]["conflicts"] = []
                state["profile_sync"]["status"] = "current"
                result = {"ok": True, "sync": copy.deepcopy(state["profile_sync"])}
            else:
                result = {"ok": True}
        else:
            result = {"ok": True}
        route.fulfill(status=status, content_type="application/json", body=json.dumps(result))

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(accept_downloads=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/**", route_api)
        page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle")
        expect(page.locator("#jobsBody tr")).to_have_count(1)

        def hold_poll():
            control["hold_state"] = True
            page.wait_for_timeout(3200)
            assert control["held"], "The test must hold a real background state request."

        def release_poll():
            control["hold_state"] = False
            held, control["held"] = control["held"], []
            for route in held:
                route_api(route)

        control.update(page=page, state=state, hold_poll=hold_poll, release_poll=release_poll)
        try:
            yield control
        finally:
            release_poll()
            browser.close()
            server.shutdown()
            server.server_close()
        assert not errors, errors


def test_profile_conflict_choice_updates_dialog_without_waiting_for_poll(dashboard):
    page = dashboard["page"]
    dashboard["state"]["profile_sync"] = {
        "status": "conflict",
        "source_revision": "source-revision",
        "source_path": "/source/workspace",
        "conflicts": [{"id": "conflict-id", "local": "Old wording", "source": "New wording"}],
    }
    page.get_by_role("button", name="Profile & experience", exact=True).click()
    page.get_by_role("button", name="Review conflicts", exact=True).click()
    page.get_by_role("button", name="Use ResumeForge version", exact=True).click()
    expect(page.get_by_text("No unresolved source changes.", exact=True)).to_be_visible()
    assert (
        "/api/profile/sync/resolve",
        {
            "revision": "source-revision",
            "id": "conflict-id",
            "choice": "source",
        },
    ) in dashboard["calls"]


def test_resolving_problem_updates_immediately_and_ignores_stale_background_poll(dashboard):
    page = dashboard["page"]
    page.get_by_role("button", name="Problems", exact=True).click()
    expect(page.locator("#problemsList .problem-card")).to_have_count(1)
    dashboard["hold_poll"]()
    assert dashboard["problem_reads"] == 0
    page.get_by_role("button", name="Mark resolved", exact=True).click()
    expect(page.locator("#problemsList .problem-card")).to_have_count(0, timeout=1000)
    expect(page.get_by_role("heading", name="No problems to review")).to_be_visible()
    assert ("/api/problems/10/resolve", {}) in dashboard["calls"]
    dashboard["state"]["worker"]["current"] = "Cloud Security Engineer"
    dashboard["release_poll"]()
    expect(page.locator("#workerExtra")).to_contain_text("Building Cloud Security Engineer")
    expect(page.locator("#problemsList .problem-card")).to_have_count(0)
    expect(page.locator("#problemsNavCount")).to_be_hidden()


def test_dashboard_distinguishes_render_errors_from_service_errors(dashboard):
    page = dashboard["page"]
    jobs = dashboard["state"]["jobs"]
    dashboard["state"]["jobs"] = [None]
    expect(page.locator("#serviceBanner")).to_contain_text("could not display", timeout=5000)
    expect(page.locator("#connectionLabel")).to_have_text("Local service connected")

    dashboard["state_status"] = 503
    expect(page.locator("#connectionLabel")).to_have_text("Local service unavailable", timeout=5000)

    dashboard["state_status"] = 200
    dashboard["state"]["jobs"] = jobs
    expect(page.locator("#connectionLabel")).to_have_text("Local service connected", timeout=5000)
    expect(page.locator("#serviceBanner")).to_be_hidden()


def test_dashboard_only_reads_keywords_when_a_role_is_opened(dashboard):
    page = dashboard["page"]
    assert dashboard["keyword_reads"] == 0
    page.get_by_role("button", name="Review", exact=True).click()
    expect(page.locator("#modal .keyword-chip", has_text="AWS")).to_be_visible()
    assert dashboard["keyword_reads"] == 1


def test_failed_resolution_keeps_the_problem_available_to_retry(dashboard):
    dashboard["resolve_status"] = 500
    page = dashboard["page"]
    page.get_by_role("button", name="Problems", exact=True).click()
    button = page.get_by_role("button", name="Mark resolved", exact=True)
    button.click()
    expect(page.locator("#toast")).to_contain_text("Please try again.")
    expect(page.locator("#problemsList .problem-card")).to_have_count(1)
    expect(button).to_be_enabled()


def test_bulk_clear_updates_immediately_and_ignores_stale_poll(dashboard):
    page = dashboard["page"]
    dashboard["state"]["problems"].append({**dashboard["state"]["problems"][0], "id": 11})
    page.reload(wait_until="networkidle")
    page.get_by_role("button", name="Problems", exact=True).click()
    expect(page.locator("#problemsList .problem-card")).to_have_count(2)
    control = page.get_by_role("button", name="Clear all problems", exact=True)
    expect(control).to_be_visible(timeout=1000)
    dashboard["hold_poll"]()
    control.click()
    expect(page.locator("#problemsList .problem-card")).to_have_count(0, timeout=1000)
    expect(page.locator("#problemsNavCount")).to_be_hidden()
    expect(control).to_be_disabled()
    assert ("/api/problems/resolve-all", {}) in dashboard["calls"]
    dashboard["release_poll"]()
    expect(page.locator("#problemsList .problem-card")).to_have_count(0)
    dashboard["state"]["problems"].append({**dashboard["state"]["problems"][0], "id": 12})
    expect(page.locator("#problemsList .problem-card")).to_have_count(1, timeout=6000)
    expect(control).to_be_enabled()


def test_failed_bulk_clear_preserves_problems_and_allows_retry(dashboard):
    dashboard["resolve_status"] = 500
    page = dashboard["page"]
    page.get_by_role("button", name="Problems", exact=True).click()
    control = page.get_by_role("button", name="Clear all problems", exact=True)
    expect(control).to_be_visible(timeout=1000)
    control.click()
    expect(page.locator("#toast")).to_contain_text("Please try again.")
    expect(page.locator("#problemsList .problem-card")).to_have_count(1)
    expect(control).to_be_enabled()


@pytest.mark.parametrize("size", [(900, 1440), (900, 700), (600, 900)])
def test_update_button_is_separated_from_preferences_and_reachable(dashboard, size):
    page = dashboard["page"]
    page.set_viewport_size({"width": size[0], "height": size[1]})
    control = page.locator("#globalCheckUpdates")
    control.scroll_into_view_if_needed()
    expect(control).to_be_visible()
    bounds = control.bounding_box()
    preferences = page.locator('#navigation [data-view="settings"]').bounding_box()
    assert bounds["y"] >= preferences["y"] + preferences["height"] + 24
    assert bounds["y"] >= 0 and bounds["y"] + bounds["height"] <= size[1]
    assert bounds["width"] > 0 and bounds["x"] + bounds["width"] <= size[0]


def test_right_details_panel_collapses_expands_and_remembers_choice(dashboard):
    page = dashboard["page"]
    page.set_viewport_size({"width": 1700, "height": 1000})
    panel = page.get_by_role("complementary", name="Worker and search information")
    before = page.locator(".queue-panel").bounding_box()["width"]
    control = page.get_by_role("button", name="Hide details", exact=True)
    expect(control).to_be_visible(timeout=1000)
    control.click()
    expect(panel).to_be_hidden()
    expect(page.locator("#toggleDetails")).to_have_attribute("aria-expanded", "false")
    assert page.locator(".queue-panel").bounding_box()["width"] > before + 200
    page.reload(wait_until="networkidle")
    expect(panel).to_be_hidden()
    page.get_by_role("button", name="Show details", exact=True).click()
    expect(panel).to_be_visible()
    expect(page.locator("#toggleDetails")).to_have_attribute("aria-expanded", "true")


def test_details_toggle_still_works_without_browser_storage(dashboard):
    page = dashboard["page"]
    page.add_init_script(
        "Object.defineProperty(window, 'localStorage', {get() {throw new Error('Storage unavailable');}})"
    )
    page.reload(wait_until="networkidle")
    control = page.get_by_role("button", name="Hide details", exact=True)
    control.click()
    expect(page.locator("#workerSidebar")).to_be_hidden()
    page.get_by_role("button", name="Show details", exact=True).click()
    expect(page.locator("#workerSidebar")).to_be_visible()


def test_worker_failure_is_not_displayed_as_ready(dashboard):
    dashboard["state"]["worker"]["background_errors"] = {
        "discovery": "Job search will retry automatically."
    }
    page = dashboard["page"]
    page.reload(wait_until="networkidle")
    expect(page.locator("#workerState")).to_have_text("Recovering")
    expect(page.locator("#workerCurrent")).to_contain_text("retry automatically")
    expect(page.locator("#workerDot")).to_have_class("dot amber")


@pytest.mark.parametrize(
    ("label", "key"),
    [
        ("Resume PDF", "resumeforge_pdf"),
        ("Cover letter PDF", "resumeforge_cover_pdf"),
    ],
)
def test_opening_each_document_dispatches_without_waiting_for_background_poll(
    dashboard, label, key
):
    page = dashboard["page"]
    page.get_by_role("button", name="Review", exact=True).click()
    dashboard["hold_poll"]()
    button = page.get_by_role("button", name=f"Open {label}", exact=True)
    button.click()
    expect(button).to_be_enabled(timeout=1000)
    assert ("/api/artifact/open", {"path": DOCUMENTS[key]}) in dashboard["calls"]


def test_failed_document_open_shows_a_useful_error_and_keeps_download_available(dashboard):
    dashboard["open_status"] = 500
    page = dashboard["page"]
    page.get_by_role("button", name="Review", exact=True).click()
    button = page.get_by_role("button", name="Open Resume PDF", exact=True)
    button.click()
    expect(page.locator("#modalContent")).to_contain_text("Download it instead.")
    expect(button).to_be_enabled()
    expect(page.get_by_role("link", name="Download Resume PDF", exact=True)).to_be_visible()


def test_resume_download_returns_file_bytes_without_opening_another_tab(dashboard):
    page = dashboard["page"]
    page.get_by_role("button", name="Review", exact=True).click()
    link = page.get_by_role("link", name="Download Resume PDF", exact=True)
    expect(link).to_have_attribute("download", "")
    assert link.get_attribute("target") is None
    with page.expect_download() as download_info:
        link.click()
    download = download_info.value
    assert download.suggested_filename == "resume.pdf"
    assert Path(download.path()).read_bytes() == PDF_BYTES
    assert dashboard["downloads"] == [RESUME_PATH]
    assert len(page.context.pages) == 1


def test_cover_letter_only_requests_generation_after_click(dashboard):
    page = dashboard["page"]
    route = "**/api/jobs/1/cover-letter*"
    requests = []
    draft = {"text": "Dear Hiring Team,\n\nExisting wording.", "research": {"sources": []}}
    state = {
        "revision": 0,
        "can_generate": True,
        "exists": False,
        "pdf": None,
        "ready": False,
        "message": "Generate a cover letter for this checked resume.",
    }

    def cover(request):
        if request.request.method == "POST":
            payload = request.request.post_data_json
            requests.append(payload)
            revision = state["revision"] + 1
            if payload["action"] == "save":
                draft["text"] = payload["text"]
            state.update(
                exists=True,
                ready=True,
                revision=revision,
                draft=draft,
                message="Cover letter ready.",
            )
        request.fulfill(json=state)

    page.route(
        "**/api/jobs/1/resumeforge/status",
        lambda r: r.fulfill(json={"status": "ready", "attached": True}),
    )
    page.route(route, cover)
    page.get_by_role("button", name="Review", exact=True).click()
    generate = page.get_by_role("button", name="Generate Cover Letter", exact=True)
    expect(generate).to_be_enabled()
    assert not requests
    generate.click()
    editor = page.get_by_role("dialog", name="Cover letter")
    expect(editor.get_by_text("Cover letter ready.")).to_be_visible()
    expect(editor.get_by_label("Cover letter wording")).to_have_value(draft["text"])
    assert [event["action"] for event in requests] == ["generate"]
    editor.get_by_role("button", name="Fresh draft").click()
    assert len(requests) == 1  # The confirmation is dismissed by default.
    revised = "Dear Hiring Team,\n\nRevised wording."
    editor.get_by_label("Cover letter wording").fill(revised)
    with page.expect_response(lambda response: response.request.method == "POST"):
        editor.get_by_role("button", name="Save edits and update PDF").click()
    expect(editor.get_by_label("Cover letter wording")).to_have_value(revised)
    assert [event["action"] for event in requests] == ["generate", "save"]


def test_opportunity_sorting_works_in_native_dashboard_and_narrow_layout(dashboard):
    page = dashboard["page"]
    first = copy.deepcopy(dashboard["state"]["jobs"][0])
    first.update(
        id=1,
        title="Zebra Security",
        company="Company Z",
        fit=70,
        posted_at="2026-10-20T12:00:00+00:00",
    )
    second = copy.deepcopy(first)
    second.update(
        id=2,
        title="Alpha Security",
        company="Company A",
        fit=95,
        posted_at="2026-10-25T12:00:00+00:00",
    )
    third = copy.deepcopy(first)
    third.update(
        id=3,
        title="Middle Security",
        company="Company M",
        fit=80,
        posted_at="2026-10-22T12:00:00+00:00",
    )
    dashboard["state"]["jobs"] = [first, second, third]
    page.reload(wait_until="networkidle")
    titles = page.locator("#jobsBody .job-title")
    expect(titles).to_have_count(3)
    opportunity = page.locator('[data-opportunity-sort="opportunity"]')
    opportunity.click()
    assert titles.all_text_contents() == [
        "Alpha Security",
        "Middle Security",
        "Zebra Security",
    ]
    opportunity.click()
    assert titles.all_text_contents() == [
        "Zebra Security",
        "Middle Security",
        "Alpha Security",
    ]
    opportunity.click()
    assert page.locator(".jobs-table th").first.get_attribute("aria-sort") == "none"

    page.locator('[data-opportunity-sort="fit"]').click()
    assert titles.all_text_contents()[0] == "Alpha Security"
    page.locator('[data-opportunity-sort="posted"]').click()
    assert titles.all_text_contents()[0] == "Alpha Security"

    page.set_viewport_size({"width": 900, "height": 1440})
    mobile = page.locator("#opportunitySortMobile")
    expect(mobile).to_be_visible()
    mobile.select_option("posted-asc")
    assert titles.all_text_contents() == [
        "Zebra Security",
        "Middle Security",
        "Alpha Security",
    ]
    mobile.select_option("fit-asc")
    assert titles.all_text_contents()[0] == "Zebra Security"


def test_unknown_posting_dates_sort_last_in_both_directions(dashboard):
    page = dashboard["page"]
    first = copy.deepcopy(dashboard["state"]["jobs"][0])
    first.update(id=1, title="Older", posted_at="2026-10-20T12:00:00+00:00", fit=80)
    second = dict(first, id=2, title="Newer", posted_at="2026-10-25T12:00:00+00:00")
    unknown = dict(
        first,
        id=3,
        title="Unknown",
        posted_at=None,
        fit=95,
        qualification_fit=100,
        fit_recency_multiplier=95,
        fit_recency_basis="first_discovered",
    )
    dashboard["state"]["jobs"] = [first, second, unknown]
    page.reload(wait_until="networkidle")
    titles = page.locator("#jobsBody .job-title")
    expect(titles).to_have_count(3)
    posted = page.locator('[data-opportunity-sort="posted"]')
    posted.click()
    assert titles.all_text_contents() == ["Newer", "Older", "Unknown"]
    posted.click()
    assert titles.all_text_contents() == ["Older", "Newer", "Unknown"]
    assert "date unknown" in page.locator('[data-job-id="3"] .fit-cell').get_attribute("title")


def test_grouped_opening_can_be_found_by_either_source_and_review_its_other_posting(dashboard):
    page = dashboard["page"]
    primary = copy.deepcopy(dashboard["state"]["jobs"][0])
    primary.update(
        alternate_posting_ids=[2],
        fit_details={
            "minimum_years": 5,
            "limits": ["The applicable minimum is 5+ years."],
            "supported": ["Monitoring and logging"],
        },
    )
    alternate = dict(
        primary,
        id=2,
        location="Remote, USA",
        source="Indeed",
        hidden_opportunity=True,
        alternate_posting_ids=[1],
    )
    dashboard["state"]["jobs"] = [primary, alternate]
    page.reload(wait_until="networkidle")
    expect(page.locator("#jobsBody tr")).to_have_count(1)
    page.locator("#sourceFilter").select_option("Indeed")
    expect(page.locator("#jobsBody tr")).to_have_count(1)
    page.get_by_role("button", name="Review", exact=True).click()
    expect(page.get_by_text("The applicable minimum is 5+ years.")).to_be_visible()
    page.get_by_text("Other postings and saved PDFs", exact=True).click()
    page.get_by_role("button", name="Remote, USA · Indeed", exact=False).click()
    expect(page.locator("#modalContent")).to_have_attribute("data-job-id", "2")
    expect(page.get_by_role("button", name="Open Resume PDF")).to_be_visible()


def test_preferences_connects_and_disconnects_application_history(dashboard):
    page = dashboard["page"]
    page.locator('#navigation [data-view="settings"]').click()
    folder = page.get_by_label("Shared folder")
    folder.fill("/Users/jobpilot/OneDrive/JobPilot Sync")
    page.get_by_role("button", name="Connect folder").click()
    status = page.locator("#applicationSyncStatus")
    expect(status).to_contain_text("Connected to 1 other device")
    expect(folder).to_have_value("/Users/jobpilot/OneDrive/JobPilot Sync")
    page.get_by_role("button", name="Disconnect", exact=True).click()
    expect(status).to_contain_text("Connect to share Applied marks")
    expect(folder).to_have_value("")
