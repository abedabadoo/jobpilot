import hashlib
import io
import json
from pathlib import Path
import zipfile

import pytest

from jobpilot import updates


def release_fixture():
    tag = "v1.5.1-0123456789ab"
    names = (
        "JobPilot-x86_64.app.zip",
        "Install-JobPilot-macOS.command",
        "JobPilot-Windows-x64.zip",
        "SHA256SUMS.txt",
    )
    return {
        "tag_name": tag,
        "html_url": "https://github.com/abedabadoo/jobpilot/releases/tag/" + tag,
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": name,
                "browser_download_url": (
                    "https://github.com/abedabadoo/jobpilot/releases/download/" + tag + "/" + name
                ),
            }
            for name in names
        ],
    }


def test_update_check_uses_exact_build_commit_not_version_only(monkeypatch):
    monkeypatch.setattr(updates.sys, "platform", "darwin")
    monkeypatch.setattr(updates, "_installed", lambda: True)
    monkeypatch.setattr(updates, "_request", lambda *_: json.dumps(release_fixture()).encode())
    monkeypatch.setattr(updates, "BUILD_SHA", "0123456789ab" + "a" * 28)
    current = updates.check()
    assert not current["available"]
    assert current["installable"]
    monkeypatch.setattr(updates, "BUILD_SHA", "abcdef012345" + "a" * 28)
    newer = updates.check()
    assert newer["available"]
    assert newer["latest_version"] == "1.5.1"


def test_update_checks_refuse_unofficial_asset_urls(monkeypatch):
    payload = release_fixture()
    payload["assets"][0]["browser_download_url"] = "https://evil.example/update.zip"
    monkeypatch.setattr(updates, "_request", lambda *_: json.dumps(payload).encode())
    with pytest.raises(updates.UpdateError, match="official GitHub"):
        updates._release()


def test_update_checksums_reject_invalid_manifest_and_changed_download(tmp_path, monkeypatch):
    with pytest.raises(updates.UpdateError, match="manifest"):
        updates._expected_hashes("this is not a checksum")
    source = b"downloaded code that should not be launched"
    monkeypatch.setattr(updates, "urlopen", lambda *_args, **_kwargs: io.BytesIO(source))
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates._download_asset(
            "https://github.com/abedabadoo/jobpilot/releases/download/example/installer.zip",
            tmp_path / "installer.zip",
            hashlib.sha256(b"trusted different content").hexdigest(),
        )


def test_windows_archive_rejects_path_traversal(tmp_path):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("../escape.txt", "bad")
    with pytest.raises(updates.UpdateError, match="unsafe path"):
        updates._unpack_windows(archive, tmp_path / "stage")
    assert not (tmp_path / "escape.txt").exists()


def test_windows_archive_rejects_missing_installer(tmp_path):
    archive = tmp_path / "partial.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("jobpilot/service.py", "print('fixture')")
    with pytest.raises(updates.UpdateError, match="missing required"):
        updates._unpack_windows(archive, tmp_path / "stage")


def test_source_checkout_cannot_trigger_installer(monkeypatch):
    monkeypatch.setattr(updates, "_installed", lambda: False)
    with pytest.raises(updates.UpdateError, match="packaged"):
        updates.install()


def test_installer_endpoint_is_explicit_and_requires_session_token(tmp_path, monkeypatch):
    from test_api import api
    client = api(tmp_path, monkeypatch)
    from jobpilot import service

    monkeypatch.setattr(
        service.updates, "check",
        lambda: {"available": True, "installable": True, "latest_version": "1.5.1"},
    )
    monkeypatch.setattr(service.updates, "install", lambda: {"started": True})
    assert client.get("/api/updates").json()["available"]
    assert client.post("/api/updates/install").status_code == 403
    token = client.get("/api/session").json()["token"]
    assert client.post(
        "/api/updates/install", headers={"X-JobPilot-Token": token}, json={}
    ).json()["started"]
