"""Inspect artifact text without model calls, command execution or approval."""

import argparse
import io
from pathlib import Path
from typing import cast

from meridian.report import build, render
from meridian.review.inspection import scan
from meridian.review.provenance import import_junit_xml


def inspect(folder: Path, *, junit_paths=(), commit_sha: str = ""):
    reports = tuple(import_junit_xml(Path(p), commit_sha=commit_sha) for p in junit_paths)
    return build(scan(folder, junit_reports=reports)).data()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--format", choices=("json", "plain", "markdown", "html"), default="json")
    parser.add_argument(
        "--junit",
        action="append",
        default=[],
        type=Path,
        help="Import JUnit XML test report (unauthenticated).",
    )
    parser.add_argument(
        "--commit", default="", help="Optional commit SHA associated with imported reports."
    )
    args = parser.parse_args()
    import sys

    cast(io.TextIOWrapper, sys.stdout).reconfigure(encoding="utf-8")
    reports = tuple(import_junit_xml(p, commit_sha=args.commit) for p in args.junit)
    print(render(build(scan(args.folder, junit_reports=reports)), args.format))
    raise SystemExit(1)
