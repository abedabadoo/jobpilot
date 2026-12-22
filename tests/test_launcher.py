import importlib.util
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


def launcher_module():
    path = Path(__file__).resolve().parents[1] / "launcher.py"
    assert path.exists(), "Desktop launcher has not been implemented"
    spec = importlib.util.spec_from_file_location("desktop_launcher", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_normal_mac_startup_reuses_resource_root_worker_and_opens_window(tmp_path, monkeypatch):
    """Reproduce the installed Mac's failure before show_dashboard is reached."""
    from types import SimpleNamespace

    launcher = launcher_module()
    bundle = tmp_path / "JobPilot.app"
    frameworks = bundle / "Contents/Frameworks"
    resources = bundle / "Contents/Resources"
    frameworks.mkdir(parents=True)
    resources.mkdir()
    executable = bundle / "Contents/MacOS/JobPilot"
    executable.parent.mkdir()
    executable.touch()
    data = tmp_path / "data"
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(data))
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "_MEIPASS", str(frameworks), raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(executable))
    monkeypatch.setattr(launcher.sys, "argv", [str(executable)])
    desktop = SimpleNamespace(owner=True, close=lambda: None)
    monkeypatch.setattr(launcher, "DesktopInstance", lambda: desktop)
    health = {
        **launcher.service_identity.expected_identity({"source": resources}, data),
        "source_root": str(resources),  # Existing 1.5.9 reports this physical path.
        "ok": True,
        "pid": 3169,
    }
    monkeypatch.setattr(launcher, "read_service_health", lambda: health)
    monkeypatch.setattr(
        launcher.service_identity,
        "process_details",
        lambda pid: {
            "pid": pid,
            "command": str(executable) + " --service-child --port 8765",
        },
    )
    monkeypatch.setattr(
        launcher, "start_child", lambda *a, **k: pytest.fail("Own healthy worker must be reused")
    )
    monkeypatch.setattr(
        launcher,
        "control_worker",
        lambda *a, **k: pytest.fail("Own healthy worker must not be retired"),
    )
    errors, opened = [], []
    monkeypatch.setattr(launcher, "notify_error", errors.append)
    monkeypatch.setattr(launcher, "show_dashboard", lambda *args: opened.append(args))
    assert launcher.main() == 0, errors
    assert len(opened) == 1 and opened[0] == (False, data, desktop)


@pytest.mark.parametrize("wrong_build", [False, True])
def test_native_dashboard_verification_checks_real_startup_identity(
    tmp_path, monkeypatch, wrong_build
):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    bundle = tmp_path / "JobPilot.app"
    data = tmp_path / "smoke/data"
    report = tmp_path / "report.json"
    paths = {
        "source": str(bundle / "Contents/Frameworks"),
        "desktop_exe": str(bundle / "Contents/MacOS/JobPilot"),
        "python": str(bundle / "Contents/MacOS/JobPilot"),
    }
    health = {
        **launcher.service_identity.expected_identity(
            {"source": bundle / "Contents/Resources"}, data
        ),
        "ok": True,
        "pid": 3169,
    }
    if wrong_build:
        health["build_sha"] = "another-build"
    monkeypatch.setenv("JOBPILOT_VERIFY_STARTUP", "1")
    monkeypatch.setenv("JOBPILOT_NATIVE_SMOKE_ROOT", str(tmp_path / "smoke"))
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(data))
    monkeypatch.setattr(launcher, "app_paths", lambda: paths)
    monkeypatch.setattr(launcher, "request_json", lambda *a, **k: health)
    monkeypatch.setattr(
        launcher.service_identity,
        "process_details",
        lambda pid: {"pid": pid, "command": paths["desktop_exe"] + " --service-child --port 54321"},
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "JobPilot",
            "--verify-dashboard",
            "--service-url",
            "http://127.0.0.1:54321",
            "--report",
            str(report),
        ],
    )
    calls = []

    def verify(**kwargs):
        calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setitem(
        sys.modules, "jobpilot.desktop_check", SimpleNamespace(verify_dashboard=verify)
    )
    assert launcher.main() == (1 if wrong_build else 0)
    result = json.loads(report.read_text(encoding="utf-8"))
    assert bool(calls) is (not wrong_build)
    if not wrong_build:
        assert result["startup_verified"] is True


def test_posix_children_are_detached_from_desktop_process_group(tmp_path, monkeypatch):
    launcher = launcher_module()
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    captured = {}

    class Child:
        pid = 12345

    def popen(*args, **kwargs):
        captured.update(kwargs)
        return Child()

    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    launcher.start_child(
        ["example-child"], cwd=tmp_path, env={}, log_name="service-test", data=tmp_path
    )
    assert captured.get("start_new_session") is True


def test_source_checkout_uses_the_current_python_interpreter(tmp_path, monkeypatch):
    launcher = launcher_module()
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(launcher, "__file__", str(tmp_path / "launcher.py"))
    monkeypatch.setattr(launcher.sys, "frozen", False, raising=False)
    paths = launcher.app_paths()
    assert paths["python"] == launcher.sys.executable
    assert Path(paths["source"]) == tmp_path


def test_frozen_desktop_uses_its_installed_runtime(tmp_path, monkeypatch):
    launcher = launcher_module()
    # This test exercises Windows path selection, not host executable discovery.
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "JobPilot.exe"))
    paths = launcher.app_paths()
    assert Path(paths["python"]) == tmp_path / "data" / "runtime" / "Scripts" / "python.exe"
    assert Path(paths["source"]) == tmp_path


def test_child_service_uses_combined_mode_without_starting_model_or_browser(tmp_path, monkeypatch):
    """The resident service stays light; ResumeForge owns on-demand inference."""
    launcher = launcher_module()
    for name in ("OLLAMA_HOST", "OLLAMA_MODELS", "PLAYWRIGHT_BROWSERS_PATH"):
        monkeypatch.delenv(name, raising=False)
    original = os.environ.copy()
    env = launcher.child_environment(tmp_path)
    assert env["JOBPILOT_DATA_DIR"] == str(tmp_path)
    assert env["JOBPILOT_COMBINED"] == "1"
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    assert "OLLAMA_HOST" not in env
    assert "OLLAMA_MODELS" not in env
    assert "PLAYWRIGHT_BROWSERS_PATH" not in env
    assert os.environ == original


def test_worker_pause_carries_session_token_and_disables_both_engines():
    """Missing token or a partial pause would leave one engine running."""
    launcher = launcher_module()
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/api/session"
            payload = {"token": "local-session-test-token"}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def do_POST(self):
            seen.append(
                (
                    self.path,
                    self.headers.get("X-JobPilot-Token"),
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        launcher.control_worker(
            {"search_enabled": False, "submission_enabled": False},
            base_url=f"http://127.0.0.1:{server.server_port}",
        )
        assert seen == [
            (
                "/api/control",
                "local-session-test-token",
                {"search_enabled": False, "submission_enabled": False},
            )
        ]
    finally:
        server.shutdown()
        server.server_close()


def test_control_client_rejects_external_endpoints():
    """A remote control endpoint would expose the local session capability."""
    launcher = launcher_module()
    with pytest.raises(ValueError, match="loopback"):
        launcher.control_worker({"action": "stop"}, base_url="https://example.com")


def test_only_one_desktop_instance_owns_launch_until_it_exits(tmp_path, monkeypatch):
    """Losing the singleton lets double-clicking launch concurrent workers."""
    launcher = launcher_module()
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(tmp_path))
    name = "JobPilotTest" + uuid.uuid4().hex
    first = launcher.DesktopInstance(name)
    second = launcher.DesktopInstance(name)
    try:
        assert first.owner is True
        assert second.owner is False
    finally:
        second.close()
        first.close()
    third = launcher.DesktopInstance(name)
    try:
        assert third.owner is True
    finally:
        third.close()


def test_dashboard_allows_document_downloads_before_creating_webview(tmp_path, monkeypatch):
    import webview

    launcher = launcher_module()
    monkeypatch.setitem(webview.settings, "ALLOW_DOWNLOADS", False)
    captured = {}

    class WindowReady(Exception):
        pass

    def create_window(*args, **kwargs):
        captured.update(webview.settings)
        captured["window"] = kwargs
        raise WindowReady

    monkeypatch.setattr(webview, "create_window", create_window)
    with pytest.raises(WindowReady):
        launcher.show_dashboard(False, tmp_path, None)
    assert captured["ALLOW_DOWNLOADS"] is True
    assert captured["OPEN_EXTERNAL_LINKS_IN_BROWSER"] is True
    assert captured["window"]["min_size"][0] <= 900
    if launcher.sys.platform == "win32":
        from ctypes import windll

        screen_width = windll.user32.GetSystemMetrics(0)
        screen_height = windll.user32.GetSystemMetrics(1)
        assert captured["window"]["width"] <= max(600, screen_width - 40)
        assert captured["window"]["height"] <= max(590, screen_height - 40)


def test_mac_source_paths_work_without_windows_environment(tmp_path, monkeypatch):
    launcher = launcher_module()
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("JOBPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    paths = launcher.app_paths()
    assert paths["python"] == launcher.sys.executable
    assert paths["desktop_exe"] == launcher.sys.executable


def test_frozen_mac_service_uses_bundle_executable_and_resources(tmp_path, monkeypatch):
    launcher = launcher_module()
    executable = tmp_path / "JobPilot.app/Contents/MacOS/JobPilot"
    resources = tmp_path / "JobPilot.app/Contents/Frameworks"
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "_MEIPASS", str(resources), raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(executable))
    paths = launcher.app_paths()
    assert Path(paths["source"]) == resources
    assert launcher.service_command(paths) == [str(executable), "--service-child", "--port", "8765"]


def test_ready_service_is_reused_without_starting_another_process(tmp_path, monkeypatch):
    launcher = launcher_module()
    identity = {
        "ok": True,
        "pid": 100,
        **launcher.service_identity.expected_identity({"source": str(tmp_path)}, tmp_path),
    }
    monkeypatch.setattr(launcher, "read_service_health", lambda: identity)
    monkeypatch.setattr(launcher, "service_owned", lambda *args: True)
    monkeypatch.setattr(
        launcher, "start_child", lambda *a, **kw: pytest.fail("resident service restarted")
    )
    result = launcher.ensure_services({"source": str(tmp_path)}, tmp_path)
    assert result == {"service_reused": True}


def test_mac_webview_runs_cocoa_on_calling_thread_without_pystray(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    import webview

    launcher = launcher_module()
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(launcher, "configure_macos_reopen", lambda callback: None)
    monkeypatch.setitem(sys.modules, "pystray", None)
    captured = {}
    window = SimpleNamespace(
        show=lambda: None,
        restore=lambda: None,
        destroy=lambda: None,
        expose=lambda picker: captured.update(picker=picker),
        get_current_url=lambda: launcher.SERVICE_URL,
        create_file_dialog=lambda kind: captured.update(dialog=kind) or [str(tmp_path)],
    )
    monkeypatch.setattr(webview, "create_window", lambda *a, **kw: window)
    monkeypatch.setattr(
        webview, "start", lambda **kw: captured.update(kw, thread=threading.current_thread())
    )
    instance = SimpleNamespace(close=lambda: None, wait_for_open=lambda _: False)
    launcher.show_dashboard(False, tmp_path, instance)
    assert captured["gui"] == "cocoa"
    assert captured["thread"] is threading.current_thread()
    assert captured["menu"]
    assert captured["picker"]() == str(tmp_path)
    assert captured["dialog"] == webview.FileDialog.FOLDER


def test_mac_dock_reopen_shows_existing_dashboard(monkeypatch):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    browser = SimpleNamespace(AppDelegate=type("AppDelegate", (), {}))
    monkeypatch.setitem(
        sys.modules, "webview.platforms.cocoa", SimpleNamespace(BrowserView=browser)
    )
    opened = []
    launcher.configure_macos_reopen(lambda: opened.append(True))
    delegate = browser.AppDelegate()
    assert delegate.applicationShouldHandleReopen_hasVisibleWindows_(None, False) is True
    assert opened == [True]


def test_service_child_dispatches_before_desktop_initialization(monkeypatch):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    captured = []
    monkeypatch.setitem(
        sys.modules, "jobpilot.service", SimpleNamespace(main=lambda: captured.append(sys.argv[1:]))
    )
    monkeypatch.setattr(sys, "argv", ["JobPilot", "--service-child", "--port", "8765"])
    monkeypatch.delenv("JOBPILOT_COMBINED", raising=False)
    monkeypatch.setattr(launcher, "app_paths", lambda: pytest.fail("desktop initialized"))
    assert launcher.main() == 0
    assert captured == [["--port", "8765"]]
    assert os.environ["JOBPILOT_COMBINED"] == "1"
    # launcher.main intentionally keeps this flag for the child process. Clear
    # it here so later source-only legacy regression modules are not imported
    # as a frozen combined service in the same pytest interpreter.
    # Do not register this cleanup with monkeypatch: the flag was written by
    # launcher.main(), so recording its current value would restore "1" at
    # fixture teardown and contaminate later service-module reloads.
    os.environ.pop("JOBPILOT_COMBINED", None)


def test_dashboard_verification_dispatches_without_initializing_user_profile(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    report = tmp_path / "gui.json"
    captured = {}

    def verify_dashboard(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "loaded": True, "quit": True}

    monkeypatch.setitem(
        sys.modules, "jobpilot.desktop_check", SimpleNamespace(verify_dashboard=verify_dashboard)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "JobPilot",
            "--verify-dashboard",
            "--service-url",
            "http://127.0.0.1:54321",
            "--report",
            str(report),
        ],
    )
    monkeypatch.setattr(launcher, "app_paths", lambda: pytest.fail("user profile initialized"))
    monkeypatch.setattr(launcher, "ensure_services", lambda *args: pytest.fail("services started"))
    assert launcher.main() == 0
    assert captured["url"] == "http://127.0.0.1:54321"
    assert captured["show_dashboard"] is launcher.show_dashboard
    assert captured["instance_factory"] is (
        launcher.DesktopInstance if sys.platform == "win32" else launcher.PosixDesktopInstance
    )
    assert json.loads(report.read_text())["ok"] is True


def test_dashboard_verification_rejects_nonloopback_before_opening_ui(tmp_path, monkeypatch):
    launcher = launcher_module()
    report = tmp_path / "gui.json"
    monkeypatch.setattr(
        launcher.sys,
        "argv",
        [
            "JobPilot",
            "--verify-dashboard",
            "--service-url",
            "http://example.com",
            "--report",
            str(report),
        ],
    )
    monkeypatch.setattr(launcher, "app_paths", lambda: pytest.fail("user profile initialized"))
    monkeypatch.setattr(launcher, "show_dashboard", lambda *args: pytest.fail("dashboard opened"))
    assert launcher.main() == 1
    assert "loopback" in json.loads(report.read_text())["error"]


@pytest.mark.parametrize("renderer, expected", [("edgechromium", 0), ("mshtml", 1)])
def test_windows_runtime_probe_uses_native_backend_without_user_data(
    tmp_path, monkeypatch, renderer, expected
):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    report = tmp_path / "runtime.json"
    calls = []

    def initialize(gui):
        calls.append(gui)
        return SimpleNamespace(renderer=renderer)

    monkeypatch.setitem(sys.modules, "webview.guilib", SimpleNamespace(initialize=initialize))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        sys, "argv", ["JobPilot", "--verify-windows-runtime", "--report", str(report)]
    )
    monkeypatch.setattr(launcher, "app_paths", lambda: pytest.fail("user data accessed"))
    assert launcher.main() == expected
    assert calls == ["edgechromium"]
    assert json.loads(report.read_text())["ok"] is (expected == 0)


def test_windows_runtime_probe_reports_clr_failure(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    launcher = launcher_module()
    report = tmp_path / "runtime.json"

    def initialize(gui):
        raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")

    monkeypatch.setitem(sys.modules, "webview.guilib", SimpleNamespace(initialize=initialize))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        sys, "argv", ["JobPilot", "--verify-windows-runtime", "--report", str(report)]
    )
    assert launcher.main() == 1
    assert "Python.Runtime.Loader.Initialize" in json.loads(report.read_text())["error"]


def test_resumeforge_runtime_probe_initializes_qt_without_user_data(tmp_path, monkeypatch):
    import sys
    from types import ModuleType

    launcher = launcher_module()
    report = tmp_path / "resumeforge-runtime.json"
    calls = []

    class Application:
        @staticmethod
        def instance():
            return None

        def __init__(self, args):
            calls.append(args)

        def quit(self):
            calls.append("quit")

    widgets = ModuleType("PySide6.QtWidgets")
    widgets.QApplication = Application
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", widgets)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        sys, "argv", ["JobPilot", "--verify-resumeforge-runtime", "--report", str(report)]
    )
    monkeypatch.setattr(launcher, "app_paths", lambda: pytest.fail("user data accessed"))
    assert launcher.main() == 0
    assert json.loads(report.read_text())["ok"] is True
    assert calls == [[], "quit"]


def test_incompatible_owned_service_is_retired_before_starting_replacement(tmp_path, monkeypatch):
    from types import SimpleNamespace

    launcher = launcher_module()
    source = tmp_path / "app"
    (source / "jobpilot").mkdir(parents=True)
    (source / "jobpilot/service.py").write_text("")
    paths = {
        "source": str(source),
        "python": launcher.sys.executable,
        "desktop_exe": str(source / "JobPilot.exe"),
    }
    expected = launcher.service_identity.expected_identity(paths, tmp_path / "data")
    old = {**expected, "ok": True, "pid": 100, "version": "1.5.7", "capabilities": []}
    health = iter([old, old, None])
    calls = []
    monkeypatch.setattr(launcher, "read_service_health", lambda: next(health))
    monkeypatch.setattr(launcher, "service_owned", lambda *a: True)
    monkeypatch.setattr(launcher.service_identity, "process_details", lambda pid: {})
    monkeypatch.setattr(
        launcher, "control_worker", lambda body: calls.append(("control", body)) or {"ok": True}
    )
    monkeypatch.setattr(
        launcher,
        "start_child",
        lambda *a, **k: calls.append(("start", a[0])) or SimpleNamespace(pid=200),
    )
    monkeypatch.setattr(
        launcher, "wait_endpoint", lambda *a, **k: calls.append(("verified", k["expected"]))
    )
    monkeypatch.setattr(launcher, "service_port_open", lambda: False)
    assert launcher.ensure_services(paths, tmp_path / "data") == {"service_pid": 200}
    assert [c[0] for c in calls] == ["control", "start", "verified"]
    assert calls[0][1] == {"action": "shutdown", "preserve_preferences": True}


def test_unverified_port_owner_is_not_stopped_or_reused(tmp_path, monkeypatch):
    launcher = launcher_module()
    monkeypatch.setattr(
        launcher, "read_service_health", lambda: {"ok": True, "pid": 100, "version": "old"}
    )
    monkeypatch.setattr(launcher, "service_owned", lambda *a: False)
    monkeypatch.setattr(
        launcher, "control_worker", lambda *a: pytest.fail("unrelated process controlled")
    )
    monkeypatch.setattr(
        launcher, "start_child", lambda *a, **k: pytest.fail("duplicate worker started")
    )
    with pytest.raises(RuntimeError, match="left running"):
        launcher.ensure_services({"source": str(tmp_path)}, tmp_path)


def test_unresponsive_occupied_port_does_not_start_a_second_worker(tmp_path, monkeypatch):
    launcher = launcher_module()
    monkeypatch.setattr(launcher, "read_service_health", lambda: None)
    monkeypatch.setattr(launcher, "service_port_open", lambda: True)
    monkeypatch.setattr(
        launcher, "start_child", lambda *a, **k: pytest.fail("duplicate worker started")
    )
    with pytest.raises(RuntimeError, match="identity"):
        launcher.ensure_services({"source": str(tmp_path)}, tmp_path)
