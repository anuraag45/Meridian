from pathlib import Path
from tempfile import TemporaryDirectory

from meridian.offline import inspect


def test_no_approval_even_with_command_text():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        assert len(inspect(root)["missing_or_unreadable"]) == 3
        (root / "task.md").write_text("- [ ] verify")
        (root / "implementation_plan.md").write_text(
            "## Verification Plan\n\n### Automated Tests\n\n- `pytest`"
        )
        (root / "walkthrough.md").write_text("## Verification\nI did not run `pytest`")
        report = inspect(root)
        assert report["tasks"]["pending"] == 1
        assert report["command_mentions"][0]["command"] == "pytest"
        assert report["verdict"] == "REVIEW_REQUIRED"
        assert not report["execution_verified"]
