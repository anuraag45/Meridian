"""Rescore archived and family splits with the same engine and labels."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from build_cases import _check_leakage, family_split
from run_benchmark import _verify_frozen, evaluate_split

base = Path(__file__).resolve().parent
root = base.parent
if __name__ == "__main__":
    archive = []
    for name in ("dev", "heldout"):
        path = base / f"cases_{name}.json"
        _verify_frozen(base, name, path)
        archive.append(json.loads(path.read_bytes()))
    dev, held = family_split(archive[0] + archive[1])
    now = datetime.now(timezone.utc)
    report = dict(
        date=now.isoformat(),
        command="python benchmarks/run_families.py",
        python=sys.version.split()[0],
        mode="always approving stub, retrospective",
        commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        original_overlaps=_check_leakage(*archive),
        family_overlaps=_check_leakage(dev, held),
    )
    for name, rows in zip(
        ("original_dev", "original_heldout", "family_dev", "family_heldout"),
        [*archive, dev, held],
        strict=False,
    ):
        result = evaluate_split(rows, root)
        report[name] = dict(ids=[c["id"] for c in rows], result=result)
        print(name, len(rows), result["approval"]["accuracy"], result["failure_count"])
    path = base / now.strftime("family-%Y%m%dT%H%M%S%fZ.json")
    with path.open("x", encoding="utf8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(path.name)
