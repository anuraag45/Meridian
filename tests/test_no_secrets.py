"""Fail if any tracked file contains something shaped like a Gemini API key."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Built from parts so this file does not match its own pattern.
PATTERN = re.compile(r"A" + r"Q\." + r"[A-Za-z0-9_-]{20,}")


def test_no_key_shaped_strings_in_tracked_files():
    try:
        files = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        ).stdout.split(b"\0")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    hits = []
    for name in filter(None, files):
        path = ROOT / name.decode()
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if PATTERN.search(text):
            hits.append(name.decode())
    assert not hits, f"key-shaped strings found in: {hits}"
