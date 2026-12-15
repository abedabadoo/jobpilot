"""Real checked-PDF state must survive naming and Save As."""

from pathlib import Path
from uuid import uuid4

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QFileDialog

from resumeforge.desktop_window import MainWindow
from resumeforge.engine import run
from resumeforge.models import ModelSettings, RunRequest
from resumeforge.workflow_support import input_signature


@pytest.fixture
def checked_editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "workspace")
    window.settings = ModelSettings(
        provider="none",
        workflow_mode="quick-part-time",
        draft_mode="grounded",
        wording_policy="verified",
    )
    window._show_settings()
    window.job.setPlainText(
        "Office Assistant\nMaintain records and communicate clearly with customers."
    )
    directory = window.data_dir / "runs" / uuid4().hex
    result = run(
        RunRequest(
            profile=window.profile,
            settings=window._current_settings(),
            job_description=window.job.toPlainText(),
        ),
        directory,
    )
    assert result["status"] == "ready"
    window.render_result(result, directory)
    window._result_signature = input_signature(window._snapshot())
    yield window, directory, result
    window._dirty = False
    window.close()
    app.processEvents()


def test_naming_checked_resume_preserves_result_and_content_identity(checked_editor):
    window, directory, result = checked_editor
    signature = input_signature(window._snapshot())
    original = (directory / "resume.pdf").read_bytes()
    window.company_input.setText("Sample Employer")
    window.title_input.setText("Office Assistant")
    assert window.result is result
    assert window.run_dir == directory
    assert input_signature(window._snapshot()) == signature
    assert window._can_export()
    assert (directory / "resume.pdf").read_bytes() == original


def test_save_as_without_company_does_not_require_naming_or_lose_pdf(
    checked_editor, tmp_path, monkeypatch
):
    window, directory, result = checked_editor
    target = tmp_path / "chosen location" / "Checked.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(target), "PDF (*.pdf)"))
    if hasattr(window, "edit_application_details"):
        monkeypatch.setattr(
            window,
            "edit_application_details",
            lambda: pytest.fail("Save As required application metadata"),
        )
    window.export_pdf()
    assert target.read_bytes() == (directory / "resume.pdf").read_bytes()
    assert window.result is result and window.run_dir == directory
    assert window._snapshot()["last_run"] == directory.name


def test_metadata_changes_expire_letter_but_keep_checked_resume(checked_editor, tmp_path):
    window, directory, result = checked_editor
    window.company_input.setText("First Employer")
    window.title_input.setText("Office Assistant")
    # Set again so this regression can isolate the old letter fingerprint.
    window.render_result(result, directory)
    window._result_signature = input_signature(window._snapshot())
    letter = tmp_path / "letter.pdf"
    letter.write_bytes(b"%PDF-checked-letter")
    assert window._record_cover_letter(letter, "Checked letter text")
    assert "ready" in window.cover_status.text().lower()
    window.company_input.setText("Second Employer")
    assert window.result is result
    assert window._can_export()
    assert "outdated" in window.cover_status.text().lower()


def test_content_change_still_invalidates_current_approval(checked_editor):
    window, _, _ = checked_editor
    window.job.setPlainText("Different job requiring different experience.")
    assert not window._can_export()


def test_copy_paste_navigation_and_opaque_ids_are_not_application_titles():
    from resumeforge.workflow_support import posting_identity, valid_posting_url

    assert posting_identity(
        'Start of main content\nJob title, keywords, or company\nCity, state, zip code, or "remote"\nSearch\n"Dishwasher at Johnny by Jeff Ruby"\nFull job description'
    ) == ("Johnny by Jeff Ruby", "Dishwasher")
    assert posting_identity("d08f588db24527b\nResponsibilities: clean equipment") == (
        "",
        "",
    )
    assert not valid_posting_url("d08f588db24527b")
    assert valid_posting_url("https://careers.example.org/jobs/d08f588db24527b")


def test_first_analysis_keeps_explicit_user_entered_identity(checked_editor):
    from unittest.mock import patch

    window, _, _ = checked_editor
    window.company_input.setText("Johnny by Jeff Ruby")
    window.title_input.setText("Dishwasher")
    window._identity_posting = ""
    window.job.setPlainText(
        "Start of main content\nJob title, keywords, or company\nClean dishes and sanitize work areas."
    )

    def finish(message, work, callback):
        callback([])

    with patch.object(window, "_start", side_effect=finish):
        window.analyze_posting()
    assert window.company_input.text() == "Johnny by Jeff Ruby"
    assert window.title_input.text() == "Dishwasher"


def test_checked_document_remains_recoverable_after_input_change(checked_editor):
    from resumeforge.document_history import documents, export_document

    window, directory, _ = checked_editor
    window.job.setPlainText("A different target posting.")
    assert not window._can_export()
    saved = documents(window.data_dir)
    assert saved[0]["run_id"] == directory.name
    destination = window.data_dir / "recovered.pdf"
    export_document(window.data_dir, saved[0], destination)
    assert destination.read_bytes() == (directory / "resume.pdf").read_bytes()


def test_save_failure_keeps_checked_run_and_recovery(checked_editor, monkeypatch):
    import resumeforge.desktop_window as desktop
    from resumeforge.document_history import documents

    window, directory, result = checked_editor

    def conflict(*_):
        raise ValueError("Workspace changed in another application")

    monkeypatch.setattr(desktop, "save_draft", conflict)
    assert not window.save_workspace()
    assert window.result is result and window.run_dir == directory
    assert documents(window.data_dir)[0]["run_id"] == directory.name


def test_saved_application_identity_survives_reopen(checked_editor):
    window, directory, _ = checked_editor
    window._workspace_metadata["inferred_identity"] = {"company": "Sample Employer"}
    window._workspace_metadata["last_export"] = {
        "path": str(directory / "resume.pdf"),
        "run_id": directory.name,
    }
    assert window.save_workspace()
    restored = MainWindow(window.data_dir)
    try:
        assert restored.run_dir == directory
        assert restored._workspace_metadata["inferred_identity"]["company"] == "Sample Employer"
        assert restored._workspace_metadata["last_export"]["run_id"] == directory.name
    finally:
        restored._dirty = False
        restored.close()


def test_updates_and_recovery_fit_portrait_width(checked_editor):
    window, _, _ = checked_editor
    window.resize(900, 1440)
    window.show()
    QApplication.processEvents()
    assert window.update_button.isVisible() and window.documents_button.isVisible()
    for control in window.header_controls:
        assert control.mapTo(window, control.rect().topRight()).x() <= window.width()
    assert window.width() == 900


def test_cancellation_discards_pending_result_and_retains_saved_documents(
    checked_editor,
):
    import threading
    import time

    window, directory, _ = checked_editor
    assert callable(getattr(window, "cancel_operation", None))
    entered = threading.Event()
    release = threading.Event()
    completed = []

    def work(progress):
        entered.set()
        release.wait(2)
        progress("Checking next stage")
        return "unexpected"

    window._start("Testing cancellation", work, completed.append)
    assert entered.wait(1)
    window.cancel_operation()
    release.set()
    end = time.monotonic() + 2
    while window.worker and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not completed
    assert window.worker is None
    assert "cancel" in window.status.text().lower()
    assert (directory / "resume.pdf").is_file()


def test_reopening_quick_cover_preserves_saved_manual_wording(
    checked_editor, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QDialog, QPlainTextEdit

    window, _, _ = checked_editor
    window.company_input.setText("Sample Employer")
    window.title_input.setText("Office Assistant")
    path = tmp_path / "saved-cover.pdf"
    path.write_bytes(b"%PDF-saved-cover")
    saved = "My manually revised cover letter wording."
    assert window._record_cover_letter(path, saved)
    observed = []

    def inspect(dialog):
        observed.extend(editor.toPlainText() for editor in dialog.findChildren(QPlainTextEdit))
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect)
    window.create_cover_letter()
    assert saved in observed
