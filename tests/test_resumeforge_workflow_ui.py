import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PySide6.QtWidgets import QApplication, QFileDialog

    from resumeforge.desktop_window import MainWindow
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "Desktop optional dependencies are not installed")
class WorkflowDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.window = MainWindow(Path(self.temp.name))

    def tearDown(self):
        self.window._dirty = False
        self.window.close()
        self.temp.cleanup()

    def test_workflow_switch_is_explicit_and_persisted(self):
        w = self.window
        self.assertEqual(w.workflow.currentData(), "professional")
        w.workflow.setCurrentIndex(w.workflow.findData("quick-part-time"))
        self.assertEqual(w._snapshot()["settings"]["workflow_mode"], "quick-part-time")
        self.assertEqual(w._current_settings().draft_mode, "grounded")
        self.assertEqual(w._current_settings().wording_policy, "rewrite")

    def test_metadata_and_preferences_survive_save_and_reopen(self):
        w = self.window
        w.company_input.setText("Sample Studio")
        w.title_input.setText("Studio Associate")
        w.availability_input.setText("Thursday through Saturday; Sunday before 10 PM")
        self.assertTrue(w.save_workspace())
        w2 = MainWindow(Path(self.temp.name))
        try:
            self.assertEqual(w2.company_input.text(), "Sample Studio")
            self.assertEqual(w2.title_input.text(), "Studio Associate")
            self.assertIn("Thursday", w2.availability_input.text())
        finally:
            w2._dirty = False
            w2.close()

    def test_quick_eligibility_is_not_an_accomplishment_priority(self):
        w = self.window
        w._finish_analysis(
            "posting",
            [
                {"term": "Guest experience", "kind": "skill", "evidence": "related"},
                {
                    "term": "Weekend shifts",
                    "kind": "eligibility",
                    "evidence": "eligibility",
                },
            ],
            [],
        )
        self.assertEqual(w._keywords(), ["Guest experience"])

    def test_checked_save_always_opens_destination_picker(self):
        w = self.window
        w.job_company = "Company"
        w.job_title = "Title"
        w.company_input.setText("Company")
        w.title_input.setText("Title")
        with (
            patch.object(w, "_can_export", return_value=True),
            patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as picker,
        ):
            w.export_pdf()
            picker.assert_called_once()

    def test_approved_profile_edits_do_not_rerun_owner_migration(self):
        with patch(
            "resumeforge.profile_repair.add_missing_employment",
            side_effect=AssertionError("migration reran"),
        ):
            self.window.set_profile(self.window.profile.model_copy(deep=True))

    def test_pasting_a_different_posting_replaces_previous_identity(self):
        w = self.window

        def finish(message, work, success):
            success(work(lambda _: None))

        with patch.object(w, "_start", side_effect=finish):
            w.job.setPlainText(
                "Studio Associate at First Studio\nWelcome guests and answer questions."
            )
            w.analyze_posting()
            self.assertEqual(w.company_input.text(), "First Studio")
            w.job.setPlainText(
                "Office Assistant at Second Employer\nMaintain records and schedule appointments."
            )
            w.analyze_posting()
            self.assertEqual(w.company_input.text(), "Second Employer")
            self.assertEqual(w.title_input.text(), "Office Assistant")

    def test_saved_letter_records_resume_and_becomes_stale_when_posting_changes(self):
        w = self.window
        w.workflow.setCurrentIndex(w.workflow.findData("quick-part-time"))
        w.result = {
            "status": "ready",
            "report": {
                "geometry_passed": True,
                "quality_review": {"passed": True},
                "pdf_sha256": "checked-resume",
            },
        }
        w.run_dir = Path(self.temp.name) / "runs" / ("a" * 32)
        output = Path(self.temp.name) / "letter.pdf"
        output.write_bytes(b"%PDF-test")
        w._record_cover_letter(output, "Dear Hiring Team, test wording.")
        self.assertEqual(w._workspace_metadata["cover_letter"]["resume_sha256"], "checked-resume")
        self.assertIn("ready", w.cover_status.text().lower())
        w.job.setPlainText("Different position at New Company")
        self.assertIn("outdated", w.cover_status.text().lower())

    def test_concurrent_workspace_save_failure_preserves_checked_document_recovery(self):
        w = self.window
        w.result = {
            "status": "ready",
            "report": {
                "geometry_passed": True,
                "quality_review": {"passed": True},
                "pdf_sha256": "old",
            },
        }
        w.run_dir = Path(self.temp.name) / "runs" / ("b" * 32)
        with patch(
            "resumeforge.desktop_window.save_draft",
            side_effect=ValueError("Workspace changed elsewhere"),
        ):
            self.assertFalse(w.save_workspace())
        self.assertTrue(w._can_export())
        self.assertTrue(w.export_button.isEnabled())
        self.assertIsNotNone(w.run_dir)
        self.assertIn("changed elsewhere", w.status.text())

    def test_modified_letter_is_not_reported_as_checked(self):
        w = self.window
        w.workflow.setCurrentIndex(w.workflow.findData("quick-part-time"))
        w.result = {
            "status": "ready",
            "report": {
                "geometry_passed": True,
                "quality_review": {"passed": True},
                "pdf_sha256": "checked-resume",
            },
        }
        w.run_dir = Path(self.temp.name) / "runs" / ("c" * 32)
        output = Path(self.temp.name) / "letter.pdf"
        output.write_bytes(b"%PDF-checked")
        w._record_cover_letter(output, "Checked text")
        output.write_bytes(b"%PDF-modified")
        w._refresh_cover_status()
        self.assertIn("outdated", w.cover_status.text().lower())

    def test_quick_mode_allows_verified_source_wording_without_inspiration(self):
        w = self.window
        w.workflow.setCurrentIndex(w.workflow.findData("quick-part-time"))
        w.policy.setCurrentIndex(w.policy.findData("verified"))
        self.assertEqual(w._current_settings().wording_policy, "verified")
        self.assertEqual(w._current_settings().draft_mode, "grounded")
        self.assertFalse(w.policy.model().item(w.policy.findData("inspiration")).isEnabled())
