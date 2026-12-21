import pytest


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    monkeypatch.setenv("MERIDIAN_DB", str(tmp_path / "isolated.db"))
    for key in (
        "MERIDIAN_KEEP",
        "MERIDIAN_MODEL",
        "MERIDIAN_LLM_PROVIDER",
        "GEMINI_API_KEY",
        "MERIDIAN_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
