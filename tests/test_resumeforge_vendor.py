"""Vendoring drift is detected without fetching another repository."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "vendor_check", Path(__file__).parents[1] / "scripts/verify_resumeforge_vendor.py"
)
vendor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vendor)


def test_vendor_manifest_detects_modified_source(tmp_path):
    package = tmp_path / "resumeforge"
    package.mkdir()
    hashes = {}
    for name in vendor.SHARED_FILES:
        (package / name).write_text("# source\n", encoding="utf-8")
        hashes[name] = hashlib.sha256(b"# source\n").hexdigest()
    (package / "VENDORED_SHARED.json").write_text(
        json.dumps({"commit": "test", "files": hashes}), encoding="utf-8"
    )
    vendor.verify(tmp_path)
    (package / "quick_workflow.py").write_text("# unexpected change\n", encoding="utf-8")
    with pytest.raises(ValueError, match="quick_workflow.py"):
        vendor.verify(tmp_path)
