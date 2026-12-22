"""JobPilot desktop and independent local-service launcher."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from jobpilot import service_identity
from jobpilot.platforms import (
    PosixDesktopInstance,
    application_data_dir,
    notify_error,
    set_startup,
)

SERVICE_URL = "http://127.0.0.1:8765"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def data_directory() -> Path:
    return application_data_dir()


def child_environment(data_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "JOBPILOT_DATA_DIR": str(data_dir),
            "JOBPILOT_COMBINED": "1",
            "PYTHONUNBUFFERED": "1",
            "PYINSTALLER_RESET_ENVIRONMENT": "1",
        }
    )
    return env


def validate_loopback(base_url: str) -> str:
    parsed = urlparse(base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username
        or parsed.password
    ):
        raise ValueError("JobPilot control requires an HTTP loopback endpoint")
    return base_url.rstrip("/")


def request_json(
    path: str,
    payload: dict | None = None,
    *,
    token: str | None = None,
    base_url: str = SERVICE_URL,
    timeout: float = 10,
) -> dict:
    base_url = validate_loopback(base_url)
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-JobPilot-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    with urlopen(Request(base_url + path, data=data, headers=headers), timeout=timeout) as response:
        return json.load(response)


def control_worker(payload: dict, *, base_url: str = SERVICE_URL) -> dict:
    validate_loopback(base_url)
    token = request_json("/api/session", base_url=base_url)["token"]
    return request_json("/api/control", payload, token=token, base_url=base_url)


def app_paths() -> dict:
    frozen = getattr(sys, "frozen", False)
    native_bundle = frozen and sys.platform == "darwin"
    root = (
        Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        if native_bundle
        else Path(sys.executable).resolve().parent
        if frozen
        else Path(__file__).resolve().parent
    )
    config = root / "installed_paths.json"
    paths = json.loads(config.read_text(encoding="utf-8-sig")) if config.exists() else {}
    data = data_directory()
    paths.setdefault("source", str(root))
    default_python = (
        data / "runtime" / "Scripts" / "python.exe"
        if frozen and sys.platform == "win32"
        else Path(sys.executable)
    )
    paths.setdefault("python", str(default_python))
    paths.setdefault(
        "desktop_exe", str(root / "JobPilot.exe") if sys.platform == "win32" else sys.executable
    )
    paths.setdefault("data", str(data))
    paths["bundled_service"] = native_bundle
    return paths


def service_command(paths: dict) -> list[str]:
    if paths.get("bundled_service"):
        return [paths["desktop_exe"], "--service-child", "--port", "8765"]
    return [paths["python"], "-m", "jobpilot.service", "--port", "8765"]


def endpoint_ready(base_url: str, path: str, *, service: bool = False, expected=None) -> bool:
    try:
        result = request_json(path, base_url=base_url, timeout=1)
        return (
            (
                not service_identity.compatibility_issues(result, expected)
                if expected
                else result.get("ok") is True
            )
            if service
            else bool(result.get("version"))
        )
    except (OSError, ValueError, KeyError):
        return False


def wait_endpoint(
    base_url: str,
    path: str,
    process: subprocess.Popen,
    *,
    service: bool = False,
    seconds: int = 45,
    expected=None,
) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if endpoint_ready(base_url, path, service=service, expected=expected):
            return
        if process.poll() is not None:
            raise RuntimeError(
                f"JobPilot child exited with code {process.returncode}; see local logs."
            )
        time.sleep(0.25)
    raise RuntimeError(f"Local service did not become ready at {base_url}; see local logs.")


def start_child(
    arguments: list[str], *, cwd: Path, env: dict, log_name: str, data: Path
) -> subprocess.Popen:
    logs = data / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with (
        (logs / f"{log_name}.out.log").open("ab") as stdout,
        (logs / f"{log_name}.err.log").open("ab") as stderr,
    ):
        process = subprocess.Popen(
            arguments,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=CREATE_NO_WINDOW,
            close_fds=True,
            start_new_session=sys.platform != "win32",
        )
    (data / f"{log_name}.pid").write_text(str(process.pid), encoding="ascii")
    return process


def read_service_health():
    try:
        result = request_json("/api/health", timeout=2)
        return result if isinstance(result, dict) else None
    except (OSError, ValueError):
        return None


def service_owned(health, paths, data):
    try:
        recorded = int((Path(data) / "service.pid").read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        recorded = None
    details = service_identity.process_details(health.get("pid"))
    return service_identity.owns_service(health, paths, data, details, recorded_pid=recorded)


def service_port_open():
    parsed = urlparse(SERVICE_URL)
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 80), timeout=0.3):
            return True
    except OSError:
        return False


def ensure_services(paths: dict, data: Path) -> dict:
    data.mkdir(parents=True, exist_ok=True)
    expected = service_identity.expected_identity(paths, data)
    env = child_environment(data)
    status = {}
    existing = read_service_health()
    if not existing and service_port_open():
        raise RuntimeError(
            "The local service port is occupied but its identity could not be verified. The existing process was left running; no second worker was started."
        )
    if existing:
        if not service_owned(existing, paths, data):
            raise RuntimeError(
                "Another process or JobPilot workspace is using the local service port. It was left running. Close that installation before opening this one."
            )
        issues = service_identity.compatibility_issues(existing, expected)
        if not issues:
            return {"service_reused": True}
        logging.info("Replacing incompatible owned service: %s", issues)

        def progress(message):
            (data / "logs").mkdir(exist_ok=True)
            (data / "logs" / "runtime-status.json").write_text(
                json.dumps({"message": message, "expected": expected, "running": existing}),
                encoding="utf-8",
            )

        def shutdown():
            current = read_service_health()
            if current and current.get("pid") != existing.get("pid"):
                raise RuntimeError(
                    "The background service changed during the update. Reopen JobPilot to verify its identity."
                )
            if current:
                reply = control_worker({"action": "shutdown", "preserve_preferences": True})
                if reply.get("ok") is not True:
                    raise OSError("The background service has not finished its current operation.")

        def retiring():
            current = read_service_health()
            if current:
                return current
            # The listener can close before outstanding work has finished.
            # Wait for the verified service process instead of starting two workers.
            return service_identity.process_details(existing.get("pid")) or None

        drain = (
            (lambda: control_worker({"action": "drain"}))
            if "service.drain" in (existing.get("capabilities") or [])
            else None
        )
        progress("Finishing the previous background service before updating JobPilot.")
        service_identity.retire_service(
            shutdown=shutdown,
            refresh=retiring,
            drain=drain,
            cancel_drain=(lambda: control_worker({"action": "cancel_drain"})) if drain else None,
            progress=progress,
        )
    python = Path(paths["python"])
    source = Path(paths["source"])
    if not python.is_file() or (
        not paths.get("bundled_service") and not (source / "jobpilot" / "service.py").is_file()
    ):
        raise RuntimeError("JobPilot runtime/source is missing. Reinstall JobPilot to repair it.")
    if sys.platform == "win32" or paths.get("bundled_service"):
        env["JOBPILOT_DESKTOP_EXE"] = paths["desktop_exe"]
    else:
        env.pop("JOBPILOT_DESKTOP_EXE", None)
    process = start_child(
        service_command(paths), cwd=source, env=env, log_name="service", data=data
    )
    wait_endpoint(SERVICE_URL, "/api/health", process, service=True, expected=expected)
    status["service_pid"] = process.pid
    return status


class DesktopInstance:
    """Per-user desktop singleton; a second launch opens the first dashboard."""

    def __new__(cls, name: str = "JobPilot", *, data=None):
        if sys.platform != "win32":
            return PosixDesktopInstance(name, data=data)
        return super().__new__(cls)

    def __init__(self, name: str = "JobPilot", *, data=None):
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.CreateEventW.argtypes = (
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        )
        kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.SetEvent.argtypes = (wintypes.HANDLE,)
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        self.kernel = kernel
        self.mutex = kernel.CreateMutexW(None, False, f"Local\\{name}Desktop")
        if not self.mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        self.owner = ctypes.get_last_error() != 183
        self.event = kernel.CreateEventW(None, False, False, f"Local\\{name}OpenDashboard")
        if not self.event:
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())

    def signal_open(self):
        self.kernel.SetEvent(self.event)

    def wait_for_open(self, timeout: float = 0.5) -> bool:
        return self.kernel.WaitForSingleObject(self.event, int(timeout * 1000)) == 0

    def close(self):
        for name in ("event", "mutex"):
            handle = getattr(self, name, None)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self, name, None)


def configure_macos_reopen(open_window) -> None:
    from webview.platforms.cocoa import BrowserView

    # Finder/Dock normally sends an Apple event to the running application
    # rather than launching another executable. pywebview 6.2 does not handle
    # that event itself, so extend its delegate before the first native window.
    class JobPilotAppDelegate(BrowserView.AppDelegate):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, application, has_windows):
            open_window()
            return True

    BrowserView.AppDelegate = JobPilotAppDelegate


def show_dashboard(background: bool, data: Path, instance: DesktopInstance) -> None:
    import webview

    state = {"quitting": False}
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["ALLOW_DOWNLOADS"] = True
    width, height = 1380, 900
    if sys.platform == "win32":
        screen = ctypes.WinDLL("user32", use_last_error=True)
        screen_width = screen.GetSystemMetrics(0)
        screen_height = screen.GetSystemMetrics(1)
        if screen_width > 0:
            width = min(width, max(600, screen_width - 80))
        if screen_height > 0:
            height = min(1180, max(590, screen_height - 80))
    window = webview.create_window(
        "JobPilot",
        SERVICE_URL,
        width=width,
        height=height,
        min_size=(600, 590),
        hidden=background,
        background_color="#10151E",
        text_select=True,
    )

    def choose_application_sync_folder():
        page = urlparse(window.get_current_url() or "")
        if (page.scheme, page.netloc) != ("http", "127.0.0.1:8765"):
            return None
        selected = window.create_file_dialog(webview.FileDialog.FOLDER)
        return selected[0] if selected else None

    window.expose(choose_application_sync_folder)

    def open_window(*_):
        window.show()
        window.restore()

    def event_watch():
        while not state["quitting"]:
            if instance.wait_for_open(0.5):
                open_window()

    if sys.platform == "darwin":
        from webview.menu import Menu, MenuAction

        configure_macos_reopen(open_window)

        def quit_native():
            state["quitting"] = True
            window.destroy()

        menu = [
            Menu(
                "JobPilot",
                [
                    MenuAction("Open JobPilot", open_window),
                    MenuAction("Quit dashboard", quit_native),
                ],
            )
        ]
        threading.Thread(target=event_watch, name="JobPilotOpenEvent", daemon=True).start()
        try:
            # Cocoa's event loop and menus must run on the process main thread.
            webview.start(
                gui="cocoa",
                menu=menu,
                private_mode=True,
                storage_path=str(data / "dashboard-webview"),
            )
        finally:
            state["quitting"] = True
            instance.close()
        return

    import pystray
    from PIL import Image, ImageDraw

    icon_image = Image.new("RGBA", (64, 64), "#10151E")
    draw = ImageDraw.Draw(icon_image)
    draw.rounded_rectangle((8, 8, 56, 56), radius=12, fill="#5EEAD4")
    draw.line([(23, 21), (23, 39), (26, 43), (32, 43), (36, 39), (36, 21)], fill="#10151E", width=5)

    def action(payload: dict):
        def perform(*_):
            try:
                control_worker(payload)
            except Exception:
                logging.exception("Tray control failed")
                open_window()

        return perform

    def quit_dashboard(icon, _):
        state["quitting"] = True
        icon.stop()
        window.destroy()

    tray = pystray.Icon(
        "JobPilot",
        icon_image,
        "JobPilot — local job assistant",
        pystray.Menu(
            pystray.MenuItem("Open JobPilot", open_window, default=True),
            pystray.MenuItem(
                "Pause search",
                action({"search_enabled": False, "submission_enabled": False}),
            ),
            pystray.MenuItem("Stop worker", action({"action": "stop"})),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit dashboard (worker continues)", quit_dashboard),
        ),
    )

    def closing():
        if not state["quitting"]:
            window.hide()
            return False
        return True

    window.events.closing += closing
    threading.Thread(target=tray.run, name="JobPilotTray", daemon=True).start()
    threading.Thread(target=event_watch, name="JobPilotOpenEvent", daemon=True).start()
    try:
        webview.start(
            gui="edgechromium", private_mode=True, storage_path=str(data / "dashboard-webview")
        )
    finally:
        state["quitting"] = True
        tray.stop()
        instance.close()


def diagnostic(paths: dict, data: Path) -> dict:
    expected = service_identity.expected_identity(paths, data)
    running = read_service_health() or {}
    return {
        "expected_service": expected,
        "running_service": running,
        "compatibility_issues": service_identity.compatibility_issues(running, expected),
        "source_present": paths.get("bundled_service", False)
        or (Path(paths["source"]) / "jobpilot" / "service.py").is_file(),
        "python_present": Path(paths["python"]).is_file(),
        "service_ready": not service_identity.compatibility_issues(running, expected),
        "data_directory": str(data),
        "startup": set_startup("status", paths["desktop_exe"]),
        "paths": paths,
    }


def main() -> int:
    if "--resumeforge-child" in sys.argv[1:]:
        sys.argv.remove("--resumeforge-child")
        os.environ["RESUMEFORGE_COMBINED"] = "1"
        from resumeforge.desktop import main as forge_main

        return forge_main()
    if "--service-child" in sys.argv[1:]:
        sys.argv.remove("--service-child")
        # A frozen child can also be launched directly by diagnostics and
        # packaging smoke tests, without passing through child_environment().
        # Set the invariant before importing service so excluded legacy
        # browser/remote modules are never selected by the combined build.
        os.environ["JOBPILOT_COMBINED"] = "1"
        from jobpilot.service import main as service_main

        service_main()
        return 0
    parser = argparse.ArgumentParser(description="JobPilot desktop and local service")
    parser.add_argument("--background", action="store_true", help="Start with the dashboard hidden")
    parser.add_argument(
        "--service-only",
        action="store_true",
        help="Start/reuse the independent worker service without opening the desktop",
    )
    parser.add_argument(
        "--startup",
        choices=("enable", "disable", "status"),
        help="Configure optional sign-in startup for this user",
    )
    parser.add_argument(
        "--diagnose", action="store_true", help="Report installation and service status"
    )
    parser.add_argument(
        "--verify-dashboard",
        action="store_true",
        help="Run an isolated native dashboard diagnostic",
    )
    parser.add_argument(
        "--service-url", default=SERVICE_URL, help="Loopback URL for dashboard diagnostic"
    )
    parser.add_argument(
        "--verify-timeout", type=float, default=45, help="Dashboard diagnostic deadline"
    )
    parser.add_argument(
        "--verify-windows-runtime",
        action="store_true",
        help="Initialize the packaged Windows WebView2 backend without opening user data",
    )
    parser.add_argument(
        "--verify-resumeforge-runtime",
        action="store_true",
        help="Initialize the packaged ResumeForge Qt backend without opening user data",
    )
    parser.add_argument("--report", type=Path, help="Save command results as JSON")
    args = parser.parse_args()
    if args.verify_resumeforge_runtime:
        if args.report is None:
            parser.error("--verify-resumeforge-runtime requires --report")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform != "win32":
                raise RuntimeError("The ResumeForge runtime diagnostic requires Windows")
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance() or QApplication([])
            app.quit()
            result = {"ok": True, "backend": "QtWidgets"}
        except Exception as error:
            result = {"ok": False, "error": str(error)}
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return 0 if result["ok"] else 1
    if args.verify_windows_runtime:
        if args.report is None:
            parser.error("--verify-windows-runtime requires --report")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform != "win32":
                raise RuntimeError("The Windows runtime diagnostic requires Windows")
            from webview.guilib import initialize

            backend = initialize("edgechromium")
            if backend.renderer != "edgechromium":
                raise RuntimeError("The Edge WebView2 renderer is unavailable")
            result = {"ok": True, "renderer": backend.renderer}
        except Exception as error:
            result = {"ok": False, "error": str(error)}
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return 0 if result["ok"] else 1
    if args.verify_dashboard:
        if args.report is None:
            parser.error("--verify-dashboard requires --report")
        args.report.parent.mkdir(parents=True, exist_ok=True)
        try:
            url = validate_loopback(args.service_url)
            from jobpilot.desktop_check import verify_dashboard

            startup_verified = False
            if os.environ.get("JOBPILOT_VERIFY_STARTUP") == "1":
                smoke_root = os.environ.get("JOBPILOT_NATIVE_SMOKE_ROOT")
                smoke_data = Path(os.environ.get("JOBPILOT_DATA_DIR", "")).resolve()
                if not smoke_root or not smoke_data.is_relative_to(Path(smoke_root).resolve()):
                    raise RuntimeError(
                        "Startup verification requires a disposable smoke workspace."
                    )
                paths = app_paths()
                running = request_json("/api/health", base_url=url)
                if not service_owned(running, paths, smoke_data):
                    raise RuntimeError(
                        "Startup verification could not establish service ownership."
                    )
                issues = service_identity.compatibility_issues(
                    running, service_identity.expected_identity(paths, smoke_data)
                )
                if issues:
                    raise RuntimeError("Startup verification: " + " ".join(issues))
                startup_verified = True
            result = verify_dashboard(
                url=url,
                report_path=args.report,
                show_dashboard=show_dashboard,
                instance_factory=DesktopInstance
                if sys.platform == "win32"
                else PosixDesktopInstance,
                timeout=args.verify_timeout,
            )
            if startup_verified:
                result["startup_verified"] = True
        except Exception as error:
            result = {"ok": False, "loaded": False, "quit": False, "error": str(error)}
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        if sys.stdout:
            print(json.dumps(result, indent=2))
        return 0 if result.get("ok") else 1
    paths = app_paths()
    data = Path(os.environ.get("JOBPILOT_DATA_DIR", paths["data"])).resolve()
    (data / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=data / "logs" / "desktop.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    instance = None
    try:
        if not (args.startup or args.diagnose or args.service_only):
            instance = DesktopInstance()
            if not instance.owner:
                ensure_services(paths, data)
                instance.signal_open()
                return 0
        if args.startup:
            if (
                args.startup == "enable"
                and sys.platform == "darwin"
                and not paths["bundled_service"]
            ):
                raise RuntimeError("Sign-in startup requires the installed JobPilot.app")
            result = set_startup(args.startup, paths["desktop_exe"])
        elif args.diagnose:
            result = diagnostic(paths, data)
        else:
            result = ensure_services(paths, data)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, indent=2), encoding="utf-8")
        if sys.stdout:
            print(json.dumps(result, indent=2))
        if not (args.startup or args.diagnose or args.service_only):
            show_dashboard(args.background, data, instance)
        return 0
    except Exception as error:
        logging.exception("Desktop startup failed")
        if args.report:
            args.report.write_text(json.dumps({"error": str(error)}, indent=2), encoding="utf-8")
        if not args.service_only and not args.diagnose and not args.startup:
            notify_error(f"{error}\n\nLogs: {data / 'logs'}")
        return 1
    finally:
        if instance is not None:
            instance.close()


if __name__ == "__main__":
    raise SystemExit(main())
