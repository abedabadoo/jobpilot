"""Start the native ResumeForge application without a web server."""
import argparse
import os
from pathlib import Path
import re
import sys


def _launch_args(argv: list[str]) -> list[str]:
    """Finder can append a macOS process-serial-number argument on app launch.

    It is an OS launcher marker, not a ResumeForge CLI option. Keep parsing
    every other argument strictly so actual command errors remain visible.
    """
    if sys.platform != "darwin":
        return list(argv)
    return [arg for arg in argv if not re.fullmatch(r"-psn_\d+_\d+", arg)]


def default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return base / "ResumeForge" / "workspace"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/ResumeForge/workspace"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "ResumeForge" / "workspace"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Open the ResumeForge desktop application.")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    args = parser.parse_args(_launch_args(list(sys.argv[1:] if argv is None else argv)))
    from PySide6.QtWidgets import QApplication, QMessageBox
    from . import __version__
    from .desktop_window import MainWindow
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("ResumeForge")
    app.setOrganizationName("ResumeForge")
    app.setApplicationVersion(__version__)
    combined = os.environ.get("RESUMEFORGE_COMBINED") == "1"
    if combined:
        from .desktop_handoff import channel_name, request_workspace

        channel = channel_name()
        reply = request_workspace(channel, args.data_dir)
        if reply is not None:
            if reply[0]:
                return 0
            QMessageBox.warning(None, "ResumeForge", reply[1])
            return 1
    try:
        args.data_dir.mkdir(parents=True, exist_ok=True)
        window = MainWindow(args.data_dir)
    except Exception as exc:
        QMessageBox.critical(None, "ResumeForge startup", f"ResumeForge could not open your workspace.\n\n{exc}")
        return 1
    handoff = None
    if combined:
        from PySide6.QtNetwork import QLocalServer

        from .desktop_handoff import EditorHandoff, socket_name

        data_root = os.environ.get("JOBPILOT_DATA_DIR")
        role_root = Path(data_root) / "resumeforge" if data_root else args.data_dir.parent
        handoff = EditorHandoff(channel, role_root, default_data_dir(), window.switch_workspace)
        if not handoff.listen():
            reply = request_workspace(channel, args.data_dir)
            if reply is not None and reply[0]:
                return 0
            if sys.platform != "win32":
                QLocalServer.removeServer(socket_name(channel))
            if not handoff.listen():
                QMessageBox.warning(None, "ResumeForge", "Another ResumeForge editor is still starting.")
                return 1
    window.show()
    try:
        return app.exec()
    finally:
        if handoff is not None:
            handoff.close()


if __name__ == "__main__":
    raise SystemExit(main())
