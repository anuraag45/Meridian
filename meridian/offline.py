"""Inspect artifact text without model calls, command execution or approval."""
import argparse
import json
from pathlib import Path

from meridian.discovery.brain_locator import ConversationArtifacts
from meridian.review.context_builder import build_review_context


def inspect(folder: Path):
    names = ("implementation_plan.md", "task.md", "walkthrough.md")
    paths = [folder / name for name in names]
    artifacts = ConversationArtifacts(folder.name, folder, *(p if p.is_file() else None for p in paths))
    ctx = build_review_context(artifacts)
    return {
        "verdict": "REVIEW_REQUIRED",
        "missing_or_unreadable": ctx.missing_artifacts,
        "tasks": ctx.tasks.counts if ctx.tasks else None,
        "command_mentions": [
            {"command": item.command, "mentioned": item.demonstrated}
            for item in ctx.evidence_check
        ],
        "execution_verified": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(inspect(parser.parse_args().folder), indent=2))
    raise SystemExit(1)
