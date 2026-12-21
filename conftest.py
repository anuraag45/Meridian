"""Root-level pytest isolation guard.

Ensures NO test anywhere in the repository can ever accidentally write to the
user's real ~/.meridian/history.db, even if invoked outside meridian/.
"""

import pytest


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_DB", str(tmp_path / "isolated.db"))
    for key in (
        "MERIDIAN_KEEP",
        "MERIDIAN_MODEL",
        "MERIDIAN_LLM_PROVIDER",
        "MERIDIAN_ENDPOINT",
        "GEMINI_API_KEY",
        "MERIDIAN_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
