import json
import subprocess
import sys
import time
from uuid import uuid4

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
