"""Verify the shared ResumeForge engine shipped inside JobPilot.

Use --source for a local cross-repository check. The committed manifest permits
CI and downstream packagers to check the pinned source without a network call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

SHARED_FILES = (
    "__init__.py",
    "models.py",
    "engine.py",
    "quick_analysis.py",
    "quick_workflow.py",
    "workflow_support.py",
    "content_selection.py",
    "layout.py",
    "planning.py",
    "priorities.py",
    "inspiration.py",
    "skills.py",
    "ideas.py",
    "job_analysis.py",
    "requirement_extraction.py",
    "desktop_support.py",
    "profile_repair.py",
    "profile_sync.py",
    "profile_merge.py",
    "profile_portability.py",
    "profile_tools.py",
    "document_history.py",
    "desktop.py",
    "desktop_handoff.py",
    "cover_letter.py",
)


def verify(root: Path, source: Path | None = None) -> None:
    package = root / "resumeforge"
    manifest = json.loads((package / "VENDORED_SHARED.json").read_text(encoding="utf-8"))
    if set(manifest["files"]) != set(SHARED_FILES):
        raise ValueError("Shared engine manifest has an unexpected file set")
    for name, expected in manifest["files"].items():
        digest = hashlib.sha256((package / name).read_text(encoding="utf-8").encode()).hexdigest()
        if digest != expected:
            raise ValueError(f"Shared ResumeForge module differs from pinned source: {name}")
        if (
            source is not None
            and (source / "resumeforge" / name).read_bytes() != (package / name).read_bytes()
        ):
            raise ValueError(f"Shared ResumeForge module differs from checkout: {name}")
    print(f"Verified {len(SHARED_FILES)} shared modules from {manifest['commit']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    verify(Path(__file__).resolve().parents[1], args.source)


if __name__ == "__main__":
    main()
