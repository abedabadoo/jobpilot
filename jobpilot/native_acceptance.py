"""Opt-in frozen GUI button-to-service-to-editor checks on disposable data."""

import getpass
import json
import os
import re
import signal
import socket
import sys
import time
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen


def editor_status(channel):
    payload = b'{"action":"status"}\n'
    try:
        if sys.platform == "win32":
            with open("\\\\.\\pipe\\" + channel, "r+b", buffering=0) as pipe:
                pipe.write(payload)
                raw = pipe.read(8192)
        else:
            identity = f"{getpass.getuser()}\n{channel}"
            path = "/tmp/jp-rf-" + sha256(identity.encode()).hexdigest()[:24]
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(1.5)
                client.connect(path)
                client.sendall(payload)
                raw = client.recv(8192)
        response = json.loads(raw.decode("utf-8"))
        return response if response.get("ok") is True else None
    except (OSError, ValueError, UnicodeError):
        return None


def check_buttons(window, url, timeout):
    with urlopen(url + "/api/health", timeout=5) as response:
        health = json.load(response)
    data = Path(health["data_dir"]).resolve()
    # Never run destructive smoke cleanup against a normal installation.
    disposable = Path(os.environ.get("JOBPILOT_NATIVE_SMOKE_ROOT", "")).resolve()
    if not os.environ.get("JOBPILOT_NATIVE_SMOKE_ROOT") or not data.is_relative_to(disposable):
        raise RuntimeError(
            "Native handoff verification requires its disposable smoke data directory."
        )
    executable = health.get("desktop_executable")
    if not executable:
        raise RuntimeError("Frozen service did not report its desktop executable.")
    identity = f"{getpass.getuser()}\n{Path(executable).resolve()}"
    channel = "JobPilot-ResumeForge-" + sha256(identity.encode()).hexdigest()[:24]
    window.evaluate_js("""window.__nativeRequests=[];const originalFetch=window.fetch;
      window.fetch=async (...args)=>{const response=await originalFetch(...args);
      const path=new URL(args[0],location.href).pathname;
      if(path.endsWith('/resumeforge/open')||path==='/api/resumeforge/manual/open')
      window.__nativeRequests.push({path,method:args[1]?.method||'GET',status:response.status});
      return response;};""")
    evidence = []
    editor = None

    def wait(test, description):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = test()
            if result:
                return result
            time.sleep(0.1)
        raise RuntimeError(description)

    def handoff(click, route, manual):
        nonlocal editor
        count = len(window.evaluate_js("window.__nativeRequests") or [])
        window.evaluate_js(click)
        request = wait(
            lambda: next(
                (
                    r
                    for r in (window.evaluate_js("window.__nativeRequests") or [])[count:]
                    if re.fullmatch(route, r["path"])
                ),
                None,
            ),
            "Native button did not send its ResumeForge request.",
        )
        if request["method"] != "POST" or request["status"] != 200:
            raise RuntimeError(f"Native ResumeForge request failed: {request}")

        def correct_editor():
            status = editor_status(channel)
            if not status or status["busy"]:
                return None
            workspace = Path(status["workspace"]).resolve()
            if workspace.parent != data / "resumeforge":
                return None
            if manual != workspace.name.startswith("manual-"):
                return None
            return status

        editor = wait(correct_editor, "ResumeForge did not show the requested workspace.")
        evidence.append({**request, **editor})

    try:
        for _ in range(2):
            wait(
                lambda: window.evaluate_js("!document.querySelector('#openManualResume').disabled"),
                "Manual editor button remained busy.",
            )
            handoff(
                "document.querySelector('#openManualResume').click()",
                r"/api/resumeforge/manual/open",
                True,
            )
        wait(
            lambda: window.evaluate_js("!!document.querySelector('#jobsBody button')"),
            "Native job list is empty.",
        )
        window.evaluate_js(
            "Array.from(document.querySelectorAll('#jobsBody button')).find(b=>b.textContent.trim()==='Review').click()"
        )
        wait(
            lambda: window.evaluate_js(
                "Array.from(document.querySelectorAll('#modalContent button')).some(b=>b.textContent.trim()==='Open in ResumeForge')"
            ),
            "The native job review did not expose Open in ResumeForge.",
        )
        handoff(
            "Array.from(document.querySelectorAll('#modalContent button')).find(b=>b.textContent.trim()==='Open in ResumeForge').click()",
            r"/api/jobs/[0-9]+/resumeforge/open",
            False,
        )
        if len({item["pid"] for item in evidence}) != 1:
            raise RuntimeError("Repeated handoffs created different editor processes.")
        return {"requests": evidence, "same_editor": True, "health": health}
    finally:
        if (
            editor
            and not editor.get("busy")
            and Path(editor["workspace"]).resolve().is_relative_to(data)
        ):
            try:
                os.kill(editor["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
