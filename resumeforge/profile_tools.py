"""Source-profile portability and reusable applicant preferences in the editor."""

import json
from pathlib import Path

from .desktop_support import _replace_file, load_draft, save_draft
from .profile_portability import MAX_BYTES, export_profile, import_profile, read_package


def source_directory(window):
    sync = window._workspace_metadata.get("profile_sync") or {}
    if sync.get("source_path"):
        return Path(sync["source_path"]).parent
    if sync:
        from .desktop import default_data_dir

        return default_data_dir()
    return window.data_dir


def global_preferences(window):
    try:
        draft = load_draft(source_directory(window)) or {}
        return draft.get("applicant_preferences") or {}
    except (OSError, ValueError):
        return {}


def show_profile_tools(window):
    from PySide6.QtWidgets import (
        QDialog,
        QFileDialog,
        QLabel,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QVBoxLayout,
    )

    dialog = QDialog(window)
    dialog.setWindowTitle("Applicant preferences & profile backups")
    dialog.resize(650, 450)
    layout = QVBoxLayout(dialog)
    source = source_directory(window)
    path = QLabel("Source profile: " + str(source))
    path.setWordWrap(True)
    layout.addWidget(path)
    note = QLabel(
        "Move a verified profile backup between computers to transfer employers, evidence and Interests. Model settings and credentials stay on each computer."
    )
    note.setWordWrap(True)
    layout.addWidget(note)
    availability = QPlainTextEdit()
    availability.setAccessibleName("Reusable availability preference")
    availability.setPlaceholderText(
        "Optional confirmed availability for Quick Part-Time applications. Leave blank to omit."
    )
    availability.setPlainText(global_preferences(window).get("availability", ""))
    availability.setMaximumHeight(90)
    layout.addWidget(availability)
    status = QLabel()
    status.setWordWrap(True)
    layout.addWidget(status)

    def save_preferences():
        try:
            if source == window.data_dir and not window.save_workspace():
                return
            draft = load_draft(source)
            if not draft:
                raise ValueError("Save the source profile first.")
            draft["applicant_preferences"] = {
                "availability": availability.toPlainText().strip()[:1000]
            }
            save_draft(source, draft)
            window.availability_input.setText(
                draft["applicant_preferences"]["availability"]
            )
            if source == window.data_dir:
                window._workspace_metadata["workspace_revision"] = draft[
                    "workspace_revision"
                ]
            status.setText(
                "Availability saved for future Quick Part-Time applications."
            )
        except (OSError, ValueError) as exc:
            status.setText(str(exc))

    def export():
        try:
            if source == window.data_dir and not window.save_workspace():
                return
            package = export_profile(source)
            target, _ = QFileDialog.getSaveFileName(
                dialog,
                "Export applicant profile backup",
                "ResumeForge_Applicant_Profile.json",
                "JSON (*.json)",
            )
            if target:
                _replace_file(
                    Path(target),
                    json.dumps(package, ensure_ascii=False, indent=2).encode("utf-8"),
                )
                status.setText(
                    "Verified profile backup saved. Import this file on your other computer."
                )
        except (OSError, ValueError) as exc:
            status.setText(str(exc))

    def restore():
        selected, _ = QFileDialog.getOpenFileName(
            dialog, "Import applicant profile backup", "", "JSON (*.json)"
        )
        if not selected:
            return
        try:
            if Path(selected).stat().st_size > MAX_BYTES:
                raise ValueError("This profile backup is too large.")
            package = json.loads(Path(selected).read_text(encoding="utf-8"))
            verified = read_package(package)
            if source == window.data_dir and not window.save_workspace():
                return
            current = load_draft(source) or {}
            counts = "\n".join(
                f"{r['company']}: {len(r['bullets'])} experience bullets"
                for r in verified["profile"]["roles"]
            )
            answer = QMessageBox.question(
                dialog,
                "Restore applicant profile?",
                f"Restore the source profile for {verified['profile']['name']}?\n\n{counts}\n\nThe current source will be backed up first. Existing job PDFs and this computer's model settings are kept.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            backup = import_profile(
                source, package, expected_revision=current.get("workspace_revision")
            )
            if source == window.data_dir:
                window._loading = True
                try:
                    window._restore()
                finally:
                    window._loading = False
                window._input_changed()
            status.setText(
                f"Profile restored. Previous source backup: {backup}. Sync the source in JobPilot; reopen other editor workspaces to refresh them."
            )
        except (OSError, ValueError) as exc:
            status.setText(str(exc))

    for label, callback in [
        ("Save applicant preferences", save_preferences),
        ("Export profile backup…", export),
        ("Import profile backup…", restore),
        ("Close", dialog.accept),
    ]:
        button = QPushButton(label)
        button.clicked.connect(callback)
        layout.addWidget(button)
    dialog.exec()
