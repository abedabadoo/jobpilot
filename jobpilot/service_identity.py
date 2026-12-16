"""Versioned local-service compatibility and conservative process ownership."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROTOCOL_VERSION = 2
CAPABILITIES = ("resumeforge.manual.open", "resumeforge.job.open", "service.drain")


def _path(value):
    return os.path.normcase(str(Path(value).expanduser().resolve())) if value else ""


def source_identity(value):
    """Identify a Mac installation independently of PyInstaller's asset layout.

    Module __file__ may resolve into Resources while _MEIPASS names Frameworks.
    Only those two roots inside the same .app are aliases; data directories and
    separate applications still require their own exact identity.
    """
    if not value:
        return ""
    root = Path(value).expanduser().resolve()
    if (
        root.name in {"Frameworks", "Resources"}
        and root.parent.name == "Contents"
        and root.parent.parent.suffix == ".app"
    ):
        root = root.parent.parent
    return str(root)


def expected_identity(paths, data):
    from . import __version__
    from ._release import BUILD_SHA

    return {
        "version": __version__,
        "build_sha": BUILD_SHA,
        "protocol_version": PROTOCOL_VERSION,
        "capabilities": list(CAPABILITIES),
        "data_dir": str(Path(data).resolve()),
        "source_root": source_identity(paths["source"]),
    }


def compatibility_issues(actual, expected):
    issues = []
    if actual.get("ok") is not True:
        issues.append("The background service is not ready.")
    for field in ("version", "build_sha", "protocol_version"):
        if actual.get(field) != expected.get(field):
            issues.append(f"The background service {field} differs from this application.")
    for field in ("data_dir", "source_root"):
        normalize = (
            (lambda value: _path(source_identity(value))) if field == "source_root" else _path
        )
        if normalize(actual.get(field)) != normalize(expected.get(field)):
            issues.append(f"The background service uses a different {field}.")
    capabilities = actual.get("capabilities")
    if (
        not isinstance(capabilities, list)
        or not all(isinstance(item, str) for item in capabilities)
        or not set(expected["capabilities"]) <= set(capabilities)
    ):
        issues.append("The background service does not support all required application actions.")
    return issues


def process_details(pid):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return {}
    try:
        if sys.platform == "win32":
            code = f"Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' | Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress"
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            row = json.loads(result.stdout or "{}")
            return {
                "pid": row.get("ProcessId"),
                "parent_pid": row.get("ParentProcessId"),
                "command": row.get("CommandLine", ""),
            }
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "uid=", "-o", "ppid=", "-o", "command="],
            capture_output=True,
            text=True,
            timeout=3,
        )
        uid, parent, command = result.stdout.strip().split(None, 2)
        return {"pid": pid, "parent_pid": int(parent), "uid": int(uid), "command": command}
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return {}


def owns_service(health, paths, data, details, *, recorded_pid=None):
    pid = health.get("pid")
    if not isinstance(pid, int) or pid <= 0 or details.get("pid") != pid:
        return False
    if _path(health.get("data_dir")) != _path(data):
        return False
    if hasattr(os, "getuid") and details.get("uid", os.getuid()) != os.getuid():
        return False
    command = str(details.get("command") or "").replace("\\", "/").casefold()
    desktop = str(paths.get("desktop_exe") or "").replace("\\", "/").casefold()
    python = str(paths.get("python") or "").replace("\\", "/").casefold()
    recognizable = (bool(desktop) and desktop in command and "--service-child" in command) or (
        bool(python) and python in command and "-m jobpilot.service" in command
    )
    if not recognizable:
        return False
    source_matches = bool(health.get("source_root")) and _path(
        source_identity(health["source_root"])
    ) == _path(source_identity(paths["source"]))
    recorded = recorded_pid is not None and recorded_pid in {pid, details.get("parent_pid")}
    return source_matches or recorded


def retire_service(
    *,
    shutdown,
    refresh,
    drain=None,
    cancel_drain=None,
    sleep=time.sleep,
    clock=time.monotonic,
    seconds=120,
    progress=None,
):
    """Ask an owned service to finish current work; never send OS termination."""
    progress = progress or (lambda message: None)
    drained = False
    completed = False
    try:
        if drain is not None:
            drain()
            drained = True
        deadline = clock() + seconds
        accepted = False
        while clock() < deadline:
            if not accepted:
                try:
                    shutdown()
                    accepted = True
                except OSError:
                    progress("Finishing the current operation before updating JobPilot.")
            if not refresh():
                completed = True
                return
            sleep(0.5)
        raise RuntimeError(
            "JobPilot is waiting for the current operation to finish. Your work is intact. Reopen JobPilot after it finishes; no unrelated process was stopped."
        )
    finally:
        if drained and not completed and cancel_drain is not None:
            try:
                cancel_drain()
            except OSError:
                pass
