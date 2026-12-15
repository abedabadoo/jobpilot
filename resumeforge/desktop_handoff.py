"""Route JobPilot opportunities to one running ResumeForge editor."""

from __future__ import annotations

import getpass
import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def channel_name() -> str:
    identity = f"{getpass.getuser()}\n{Path(sys.executable).resolve()}"
    return "JobPilot-ResumeForge-" + sha256(identity.encode()).hexdigest()[:24]


def socket_name(channel: str) -> str:
    """Use a short Unix socket path regardless of macOS TMPDIR length."""
    if sys.platform == "win32":
        return channel
    identity = f"{getpass.getuser()}\n{channel}"
    return "/tmp/jp-rf-" + sha256(identity.encode()).hexdigest()[:24]


def request_workspace(channel: str, workspace: Path) -> tuple[bool, str] | None:
    """Return None when no editor is listening, otherwise its response."""
    socket = QLocalSocket()
    socket.connectToServer(socket_name(channel))
    if not socket.waitForConnected(400):
        return None
    payload = json.dumps({"workspace": str(workspace)}).encode("utf-8") + b"\n"
    socket.write(payload)
    socket.flush()
    if not socket.waitForReadyRead(5000) and not socket.bytesAvailable():
        return False, "The open ResumeForge editor did not respond."
    try:
        response = json.loads(bytes(socket.readAll()).decode("utf-8"))
        return response["ok"] is True, str(response.get("error") or "")
    except (UnicodeError, ValueError, KeyError, TypeError):
        return False, "The open ResumeForge editor sent an invalid response."


def editor_status(channel: str) -> dict | None:
    socket = QLocalSocket()
    socket.connectToServer(socket_name(channel))
    if not socket.waitForConnected(400):
        return None
    socket.write(b'{"action":"status"}\n')
    socket.flush()
    if not socket.waitForReadyRead(1500) and not socket.bytesAvailable():
        return None
    try:
        response = json.loads(bytes(socket.readAll()).decode("utf-8"))
        return response if response.get("ok") is True else None
    except (ValueError, UnicodeError, TypeError):
        return None


class EditorHandoff(QObject):
    def __init__(self, channel: str, role_root: Path, master: Path, open_workspace):
        super().__init__()
        self.channel = socket_name(channel)
        self.role_root = Path(role_root).resolve()
        self.master = Path(master).resolve()
        self.open_workspace = open_workspace
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self._buffers = {}

    def listen(self) -> bool:
        return self.server.listen(self.channel)

    def close(self) -> None:
        self.server.close()
        QLocalServer.removeServer(self.channel)

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.readyRead.connect(lambda socket=socket: self._receive(socket))
            socket.disconnected.connect(lambda socket=socket: self._forget(socket))
            if socket.bytesAvailable():
                self._receive(socket)

    def _forget(self, socket: QLocalSocket) -> None:
        self._buffers.pop(socket, None)

    def _allowed_workspace(self, value: str) -> Path:
        raw = Path(value)
        if (
            not raw.is_absolute()
            or raw.is_symlink()
            or (raw / "draft.json").is_symlink()
        ):
            raise ValueError("The requested role workspace is invalid.")
        workspace = raw.resolve()
        role = workspace.parent == self.role_root and bool(
            re.fullmatch(
                r"job-[1-9][0-9]*-[0-9a-f]{12}|manual-(?:current|[0-9a-f]{32})",
                workspace.name,
            )
        )
        if (
            not (role or workspace == self.master)
            or not (workspace / "draft.json").is_file()
        ):
            raise ValueError("Open a saved JobPilot role or your ResumeForge profile.")
        return workspace

    def _receive(self, socket: QLocalSocket) -> None:
        data = self._buffers.pop(socket, b"") + bytes(socket.readAll())
        if len(data) > 8192:
            result = {"ok": False, "error": "The requested workspace path is too long."}
        elif b"\n" not in data:
            self._buffers[socket] = data
            return
        else:
            try:
                request = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
                if request.get("action") == "status":
                    window = getattr(self.open_workspace, "__self__", None)
                    result = {
                        "ok": True,
                        "pid": os.getpid(),
                        "workspace": str(getattr(window, "data_dir", "")),
                        "busy": getattr(window, "worker", None) is not None,
                    }
                    socket.write(json.dumps(result).encode("utf-8"))
                    socket.flush()
                    socket.disconnectFromServer()
                    return
                workspace = self._allowed_workspace(request["workspace"])
                accepted = self.open_workspace(workspace)
                result = {
                    "ok": bool(accepted),
                    "error": "" if accepted else "Could not switch roles.",
                }
            except (UnicodeError, ValueError, KeyError, TypeError) as exc:
                result = {"ok": False, "error": str(exc)}
        socket.write(json.dumps(result).encode("utf-8"))
        socket.flush()
        socket.disconnectFromServer()
