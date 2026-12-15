"""Recover checked documents independently of the current editor inputs."""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .desktop_support import _replace_file, checked_resume


def remember_resume(run_dir, snapshot):
    run_dir = Path(run_dir)
    _, pdf = checked_resume(run_dir)
    record = {
        "version": 1,
        "kind": "resume",
        "run_id": run_dir.name,
        "file": "resume.pdf",
        "company": snapshot.get("job_company", ""),
        "title": snapshot.get("job_title", ""),
        "sha256": hashlib.sha256(pdf).hexdigest(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest = run_dir / "document.json"
    if manifest.exists():
        record["created_at"] = json.loads(manifest.read_text(encoding="utf-8"))[
            "created_at"
        ]
    _replace_file(manifest, json.dumps(record, ensure_ascii=False).encode("utf-8"))


def remember_cover(run_dir, path, snapshot):
    run_dir, path = Path(run_dir), Path(path)
    pdf = path.read_bytes()
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("The cover letter is not a PDF.")
    digest = hashlib.sha256(pdf).hexdigest()
    name = "cover-" + digest[:24]
    record = {
        "version": 1,
        "kind": "cover letter",
        "run_id": run_dir.name,
        "file": name + ".pdf",
        "company": snapshot.get("job_company", ""),
        "title": snapshot.get("job_title", ""),
        "sha256": digest,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _replace_file(run_dir / record["file"], pdf)
    _replace_file(
        run_dir / (name + ".json"),
        json.dumps(record, ensure_ascii=False).encode("utf-8"),
    )


def document_path(data_dir, record):
    if not re.fullmatch(r"[0-9a-f]{32}", str(record.get("run_id", ""))):
        raise ValueError("Invalid saved document.")
    name = str(record.get("file", ""))
    if not re.fullmatch(r"resume\.pdf|cover-[0-9a-f]{24}\.pdf", name):
        raise ValueError("Invalid saved document filename.")
    folder = Path(data_dir) / "runs" / record["run_id"]
    path = folder / name
    if path.is_symlink() or folder.is_symlink():
        raise ValueError("Invalid saved document location.")
    pdf = path.read_bytes()
    if hashlib.sha256(pdf).hexdigest() != record.get("sha256"):
        raise ValueError("This saved PDF changed after its checks.")
    if record.get("kind") == "resume":
        checked_resume(folder)
    return path


def documents(data_dir):
    records = []
    root = Path(data_dir) / "runs"
    for folder in root.iterdir() if root.is_dir() else []:
        if not re.fullmatch(r"[0-9a-f]{32}", folder.name) or folder.is_symlink():
            continue
        manifests = [folder / "document.json", *folder.glob("cover-*.json")]
        # Older releases have checked PDFs without a document manifest.
        if not manifests[0].exists():
            try:
                remember_resume(folder, {})
            except (OSError, ValueError, KeyError, TypeError):
                pass
        for manifest in manifests:
            try:
                record = json.loads(manifest.read_text(encoding="utf-8"))
                document_path(data_dir, record)
                records.append(record)
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return sorted(records, key=lambda item: item["created_at"], reverse=True)


def export_document(data_dir, record, destination):
    destination = Path(destination)
    if destination.suffix.lower() != ".pdf":
        raise ValueError("Choose a PDF filename.")
    _replace_file(destination, document_path(data_dir, record).read_bytes())


def show_documents(window):
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import (
        QDialog,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QListWidget,
        QPushButton,
        QVBoxLayout,
    )

    dialog = QDialog(window)
    dialog.setWindowTitle("Saved documents")
    dialog.resize(690, 420)
    layout = QVBoxLayout(dialog)
    note = QLabel(
        "Previous checked PDFs stay available here after inputs change. Review their employer and date before using them."
    )
    note.setWordWrap(True)
    layout.addWidget(note)
    items = documents(window.data_dir)
    listing = QListWidget()
    layout.addWidget(listing)
    for item in items:
        identity = (
            " — ".join(filter(None, [item["company"], item["title"]]))
            or "Previous application"
        )
        listing.addItem(
            f"{identity} · {item['kind']} · {item['created_at'][:16].replace('T', ' ')}"
        )
    if items:
        listing.setCurrentRow(0)
    else:
        note.setText("No checked documents have been saved in this workspace yet.")
    controls = QHBoxLayout()
    layout.addLayout(controls)

    def perform(save=False):
        index = listing.currentRow()
        if index < 0:
            return
        try:
            record = items[index]
            if save:
                default = (
                    "Alnajjar_Resume.pdf"
                    if record["kind"] == "resume"
                    else "Alnajjar_CoverLetter.pdf"
                )
                path, _ = QFileDialog.getSaveFileName(
                    dialog, "Save previous checked PDF", default, "PDF (*.pdf)"
                )
                if path:
                    export_document(window.data_dir, record, path)
            else:
                QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(document_path(window.data_dir, record)))
                )
        except (OSError, ValueError) as exc:
            note.setText(str(exc))

    for label, callback in [
        ("Open PDF", lambda: perform()),
        ("Save a copy…", lambda: perform(True)),
        ("Close", dialog.accept),
    ]:
        button = QPushButton(label)
        button.clicked.connect(callback)
        controls.addWidget(button)
    dialog.exec()
