import json
import subprocess
import sys
import time
from uuid import uuid4

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from resumeforge.desktop_handoff import EditorHandoff, request_workspace


def test_second_role_is_delivered_to_existing_editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "resumeforge"
    role = root / "job-2335-8fc69832ede3"
    role.mkdir(parents=True)
    (role / "draft.json").write_text(json.dumps({"job_title": "OCI Cloud Engineer"}))
    channel = "JobPilot-ResumeForge-test-" + uuid4().hex
    opened = []
    server = EditorHandoff(
        channel, root, tmp_path / "master", lambda path: opened.append(path) or True
    )
    assert server.listen()
    client = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import json,sys; from resumeforge.desktop_handoff import request_workspace; "
            "print(json.dumps(request_workspace(sys.argv[1], sys.argv[2])))",
            channel,
            str(role),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 8
    while client.poll() is None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    output, errors = client.communicate(timeout=1)
    server.close()

    assert client.returncode == 0, errors
    assert json.loads(output) == [True, ""]
    assert opened == [role]


def test_no_editor_returns_no_handoff(tmp_path):
    assert request_workspace("JobPilot-ResumeForge-test-" + uuid4().hex, tmp_path) is None


def test_mac_socket_path_does_not_use_long_system_temporary_directory(monkeypatch):
    from resumeforge.desktop_handoff import socket_name

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("TMPDIR", "/private/var/folders/" + "very-long-temporary-directory/" * 5)
    channel = "JobPilot-ResumeForge-test-" + uuid4().hex
    path = socket_name(channel)
    assert path.startswith("/tmp/")
    assert len(path.encode()) < 100
    assert path == socket_name(channel)
    assert path != socket_name(channel + "-other")


def test_windows_named_pipe_identifier_is_unchanged(monkeypatch):
    from resumeforge.desktop_handoff import socket_name

    monkeypatch.setattr(sys, "platform", "win32")
    assert socket_name("sample-channel") == "sample-channel"
