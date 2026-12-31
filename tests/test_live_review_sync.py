"""Guard the Vercel function's prompt and model against drift from llm_reviewer."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from meridian.review import llm_reviewer

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "scripts" / "api" / "live-review.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_prompt_and_model_match_python():
    code = (
        "const m=require(process.argv[1]);"
        "process.stdout.write(JSON.stringify({p:m.SYSTEM_PROMPT,m:m.MODEL_NAME}))"
    )
    out = subprocess.run(
        ["node", "-e", code, str(SRC)], capture_output=True, text=True, check=True, timeout=30
    )
    data = json.loads(out.stdout)
    assert data["p"] == llm_reviewer._SYSTEM_PROMPT
    assert data["m"] == llm_reviewer.MODEL_NAME


def test_exporter_copies_function_byte_identical():
    docs_copy = ROOT / "docs" / "api" / "live-review.js"
    assert docs_copy.read_bytes() == SRC.read_bytes()


def test_vercel_json_is_valid():
    assert isinstance(json.loads((ROOT / "docs" / "vercel.json").read_text()), dict)
