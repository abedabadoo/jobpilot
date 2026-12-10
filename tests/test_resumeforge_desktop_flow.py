import json
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog

from resumeforge import desktop_window
from resumeforge.models import ModelSettings, Profile


@pytest.fixture
def editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    app = QApplication.instance() or QApplication([])
    source = Path(desktop_window.__file__).with_name("data") / "abu.profile.json"
    profile = Profile.model_validate_json(source.read_text(encoding="utf-8"))

    def workspace(name, company, title):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "draft.json").write_text(
            json.dumps(
                {
                    "version": 2,
                    "profile": profile.model_dump(),
                    "settings": ModelSettings().model_dump(),
                    "job_company": company,
                    "job_title": title,
                    "job_description": f"{title} at {company}",
                    "keywords": "Python",
                }
            ),
            encoding="utf-8",
        )
        return folder

    first = workspace("first", "Senture", "OCI Cloud Engineer")
    second = workspace("second", "NopSec Inc.", "DevOps Engineer")
    window = desktop_window.MainWindow(first)
    yield window, first, second, tmp_path
    window.close()
    app.processEvents()


def test_save_checked_resume_asks_for_destination_and_keeps_jobpilot_copy(editor, monkeypatch):
    window, _, _, root = editor
    chosen = root / "My applications" / "Senture resume.pdf"
    seen = []
    monkeypatch.setattr(window, "_can_export", lambda: True)
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *args: (str(chosen), "PDF files (*.pdf)")
    )
    monkeypatch.setattr(desktop_window, "export_checked", lambda run, path: seen.append(path))
    monkeypatch.setattr(window, "save_workspace", lambda: True)
    window.run_dir = root / "checked-run"

    window.export_pdf()

    assert seen[0] == chosen
    assert seen[1].name == "Alnajjar_Resume.pdf"
    assert "Senture - OCI Cloud Engineer" in str(seen[1])


def test_cancel_save_dialog_does_not_export(editor, monkeypatch):
    window, _, _, root = editor
    monkeypatch.setattr(window, "_can_export", lambda: True)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    monkeypatch.setattr(desktop_window, "export_checked", lambda *args: pytest.fail("exported"))
    window.run_dir = root / "checked-run"

    window.export_pdf()


def test_switch_role_reuses_window_and_saves_current_edits(editor):
    window, first, second, _ = editor
    window.brief.setPlainText("Focus on cloud operations")

    assert window.switch_workspace(second)
    assert window.data_dir == second
    assert window.job_title == "DevOps Engineer"
    assert "DevOps Engineer at NopSec Inc." in window.job.toPlainText()
    assert json.loads((first / "draft.json").read_text(encoding="utf-8"))["edit_request"] == (
        "Focus on cloud operations"
    )
