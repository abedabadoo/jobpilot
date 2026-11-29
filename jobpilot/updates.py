"""Opt-in, verified updates for installed JobPilot desktop applications only.

Uses releases from the fixed official repository. Downloads are SHA-256 checked
before launching the existing, data-preserving platform installer.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote
from urllib.request import Request, urlopen

import certifi

from . import __version__
from ._release import BUILD_SHA

REPOSITORY = "abedabadoo/jobpilot"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
_TAG = re.compile(r"^v(\d+\.\d+\.\d+)-([0-9a-f]{12})$")
_DIGEST = re.compile(r"^([0-9a-f]{64})  ([A-Za-z0-9_.-]+)$")
_LOCK = threading.Lock()
_MAX_DOWNLOAD = 800 * 1024 * 1024


class UpdateError(ValueError):
    """A failed or unavailable update that must never damage an installation."""


def _request(url, limit):
    request = Request(
        url, headers={"User-Agent": "JobPilot-updater/1.0", "Accept": "application/vnd.github+json"}
    )
    with urlopen(
        request, timeout=25, context=ssl.create_default_context(cafile=certifi.where())
    ) as reply:
        content = reply.read(limit + 1)
        if len(content) > limit:
            raise UpdateError("The GitHub response exceeds the safe size limit.")
        return content


def _release():
    try:
        release = json.loads(_request(API, 512 * 1024))
    except (OSError, TimeoutError, ValueError) as exc:
        raise UpdateError("Could not check official JobPilot releases. Try again later.") from exc
    tag = release.get("tag_name", "")
    match = _TAG.fullmatch(tag)
    if not match or release.get("draft") or release.get("prerelease"):
        raise UpdateError("No compatible verified JobPilot release is available yet.")
    assets = {}
    for item in release.get("assets", []):
        name = item.get("name", "")
        uri = item.get("browser_download_url", "")
        expected = f"https://github.com/{REPOSITORY}/releases/download/{quote(tag)}/{quote(name)}"
        if name in assets or uri != expected:
            raise UpdateError("Release assets did not match the official GitHub repository.")
        assets[name] = uri
    return release, match, assets


def _installed():
    """Only the packaged native app may install code into an existing application."""
    if sys.platform == "darwin":
        executable = Path(sys.executable).resolve()
        return bool(
            getattr(sys, "frozen", False)
            and executable.name == "JobPilot"
            and executable.parent.name == "MacOS"
            and executable.parent.parent.name == "Contents"
            and executable.parent.parent.parent.name == "JobPilot.app"
        )
    if sys.platform == "win32":
        root = Path(__file__).resolve().parents[1]
        configuration = root / "installed_paths.json"
        if not configuration.is_file():
            return False
        try:
            payload = json.loads(configuration.read_text(encoding="utf-8-sig"))
            executable = Path(payload["desktop_exe"]).resolve()
            return (
                executable.is_file()
                and executable.parent == root.resolve()
                and executable.name == "JobPilot.exe"
            )
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return False


def check():
    release, version, assets = _release()
    required = (
        ("JobPilot-x86_64.app.zip", "Install-JobPilot-macOS.command")
        if sys.platform == "darwin"
        else ("JobPilot-Windows-x64.zip",)
        if sys.platform == "win32"
        else ()
    )
    if not all(name in assets for name in (*required, "SHA256SUMS.txt")):
        raise UpdateError("The latest release has no verified installer for this computer.")
    current = BUILD_SHA.lower()
    available = not (len(current) == 40 and current.startswith(version.group(2)))
    return {
        "current_version": __version__,
        "current_build": current,
        "latest_version": version.group(1),
        "latest_build": version.group(2),
        "available": available,
        "installable": _installed(),
        "release_url": release["html_url"],
        "message": (
            "A newer JobPilot build is ready to install."
            if available
            else "This is the latest JobPilot build."
        ),
    }


def _download_asset(uri, destination, expected):
    hash_ = hashlib.sha256()
    size = 0
    request = Request(uri, headers={"User-Agent": "JobPilot-updater/1.0"})
    with (
        urlopen(
            request, timeout=45, context=ssl.create_default_context(cafile=certifi.where())
        ) as response,
        destination.open("xb") as file,
    ):
        while chunk := response.read(256 * 1024):
            size += len(chunk)
            if size > _MAX_DOWNLOAD:
                raise UpdateError("The update archive is unexpectedly large.")
            hash_.update(chunk)
            file.write(chunk)
        file.flush()
        os.fsync(file.fileno())
    if hash_.hexdigest() != expected:
        raise UpdateError("The downloaded update failed its SHA-256 integrity check.")


def _unpack_windows(archive, directory):
    with zipfile.ZipFile(archive) as package:
        items = package.infolist()
        if len(items) > 20000 or sum(item.file_size for item in items) > 2 * 1024**3:
            raise UpdateError("The Windows update contains too much data.")
        for item in items:
            normalized = item.filename.replace("\\", "/")
            name = PurePosixPath(normalized)
            if (
                name.is_absolute()
                or ".." in name.parts
                or ":" in normalized
                or normalized.startswith("/")
                or (stat.S_IFMT(item.external_attr >> 16) == stat.S_IFLNK)
            ):
                raise UpdateError("The update archive contains an unsafe path.")
            destination = directory.joinpath(*name.parts)
            if not destination.resolve().is_relative_to(directory.resolve()):
                raise UpdateError("The update archive escapes the staging folder.")
        package.extractall(directory)
    for required in (
        "Install-JobPilot-Windows.cmd",
        "scripts/Install-JobPilot.ps1",
        "build/desktop-dist/JobPilot/JobPilot.exe",
        "jobpilot/service.py",
    ):
        if not (directory / required).is_file():
            raise UpdateError("The Windows update is missing required installation files.")


def _expected_hashes(manifest):
    checksums = {}
    for line in manifest.splitlines():
        match = _DIGEST.fullmatch(line.strip())
        if not match or match.group(2) in checksums:
            raise UpdateError("The official release checksum manifest is invalid.")
        checksums[match.group(2)] = match.group(1)
    return checksums


def install():
    if not _installed():
        raise UpdateError(
            "Install updates from the packaged JobPilot desktop app, not a source checkout."
        )
    if not _LOCK.acquire(blocking=False):
        raise UpdateError("An update download is already in progress.")
    try:
        result = check()
        if not result["available"]:
            raise UpdateError("JobPilot is already at the newest published build.")
        release, _, assets = _release()
        if result["latest_build"] not in release["tag_name"]:
            raise UpdateError("The release changed while checking. Please try again.")
        names = (
            ["JobPilot-x86_64.app.zip", "Install-JobPilot-macOS.command"]
            if sys.platform == "darwin"
            else ["JobPilot-Windows-x64.zip"]
        )
        checksums = _expected_hashes(_request(assets["SHA256SUMS.txt"], 16384).decode("utf-8"))
        if not all(name in checksums for name in names):
            raise UpdateError("The release is missing SHA-256 checksums.")
        base = (
            Path.home() / "Library" / "Caches" / "JobPilot" / "updates"
            if sys.platform == "darwin"
            else Path(os.environ["LOCALAPPDATA"]) / "JobPilot-Updates"
        )
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        staging = Path(tempfile.mkdtemp(prefix="update-", dir=base))
        try:
            for name in names:
                _download_asset(assets[name], staging / name, checksums[name])
            if sys.platform == "win32":
                _unpack_windows(staging / names[0], staging)
                wrapper = staging / "run-update.ps1"
                installer = str(staging / "Install-JobPilot-Windows.cmd").replace("'", "''")
                wrapper.write_text(
                    "Start-Sleep -Seconds 3\n"
                    f"& '{installer}'\n"
                    "if ($LASTEXITCODE -ne 0) { Read-Host 'JobPilot update failed; press Enter to close' }\n",
                    encoding="utf-8",
                )
                subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(wrapper),
                    ],
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                    cwd=staging,
                    close_fds=True,
                )
            else:
                subprocess.Popen(
                    [
                        "/bin/bash",
                        "-c",
                        'sleep 3; exec /bin/bash "$1" "$2"',
                        "jobpilot-update",
                        str(staging / names[1]),
                        str(staging / names[0]),
                    ],
                    cwd=staging,
                    stdin=subprocess.DEVNULL,
                    stdout=(staging / "installer.log").open("ab"),
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                )
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        return {
            "started": True,
            "message": "Verified update downloaded. The installer is starting; JobPilot will restart when it is safe.",
        }
    finally:
        _LOCK.release()
