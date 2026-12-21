"""Inspect artifact text without model calls, command execution or approval."""

import argparse
from pathlib import Path

from meridian.report import build, render
from meridian.review.inspection import scan


def inspect(folder: Path):
    return build(scan(folder)).data()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--format", choices=("json", "plain", "markdown", "html"), default="json")
    args = parser.parse_args()
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    print(render(build(scan(args.folder)), args.format))
    raise SystemExit(1)
