"""Opt-in local workflow for evaluating sanitized real-world conversations.

Privacy & safety invariants:
- Strictly local processing by default; never uploads artifacts or touches ~/.meridian/history.db.
- Redacts common secrets, emails, absolute user home paths, and bearer/API tokens on import.
- Requires explicit --confirm-local-import flag so private folders are never scanned implicitly.
- If no human-annotated real-world dataset is supplied, reports status="pending".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meridian.persistence.store import redact
from meridian.review.inspection import NAMES, scan

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_WIN_HOME_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+", re.I)
_POSIX_HOME_RE = re.compile(r"/(?:home|Users)/[^/\s\"']+")


def sanitize_text(text: str) -> str:
    """Redact credentials, emails, and user home directories from exported artifacts."""
    out = redact(text)
    out = _EMAIL_RE.sub("[redacted-email]", out)
    out = _WIN_HOME_RE.sub(r"C:\\Users\\[redacted]", out)
    out = _POSIX_HOME_RE.sub("/home/[redacted]", out)
    return out


def prepare_annotation_template(source_dir: Path, output_path: Path) -> dict:
    """Create a sanitized local annotation JSON template from conversation subdirectories."""
    entries = []
    for child in sorted(p for p in source_dir.iterdir() if p.is_dir() and not p.is_symlink()):
        anon_id = "real-" + hashlib.sha256(child.name.encode("utf-8")).hexdigest()[:10]
        insp = scan(child)
        artifacts_present = [n for n in NAMES if n not in insp.missing_or_unreadable]
        entries.append(
            {
                "id": anon_id,
                "artifacts_present": artifacts_present,
                "meridian_blockers": len(insp.issues),
                "meridian_contradictions": len(insp.contradictions),
                "expected_approval": None,  # Human annotator fills True / False
                "annotator_notes": "",
                "error_category": "",  # e.g. false_approval | false_rejection | paraphrase_miss | ok
                "redacted_summary": sanitize_text(
                    "; ".join(i.text for i in insp.issues[:5]) or "No deterministic blockers"
                ),
            }
        )
    payload = {
        "schema": "meridian_real_world_annotation_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "awaiting_human_annotation",
        "privacy": "Local-only sanitized export. No raw artifact text or original folder names stored.",
        "entries": entries,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return payload


def score_annotated_dataset(annotated_path: Path) -> dict:
    """Compare human-supplied expected_approval labels against deterministic Meridian blockers."""
    data = json.loads(annotated_path.read_text(encoding="utf-8"))
    entries = data.get("entries", [])
    labeled = [e for e in entries if isinstance(e.get("expected_approval"), bool)]
    if not labeled:
        return {
            "status": "pending",
            "reason": "No human-annotated expected_approval labels found.",
            "total_entries": len(entries),
        }
    tp = fp = tn = fn = 0
    errors = []
    for e in labeled:
        pred = e.get("meridian_blockers", 0) == 0
        exp = bool(e["expected_approval"])
        if exp and pred:
            tp += 1
        elif not exp and pred:
            fp += 1
            errors.append(
                {"id": e["id"], "type": "false_approval", "notes": e.get("annotator_notes", "")}
            )
        elif not exp and not pred:
            tn += 1
        else:
            fn += 1
            errors.append(
                {"id": e["id"], "type": "false_rejection", "notes": e.get("annotator_notes", "")}
            )
    return {
        "status": "evaluated",
        "n_labeled": len(labeled),
        "tp": tp,
        "fp_false_approvals": fp,
        "tn": tn,
        "fn_false_rejections": fn,
        "accuracy": round((tp + tn) / len(labeled), 3),
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    imp = sub.add_parser("prepare", help="Create a sanitized annotation template locally.")
    imp.add_argument("--source-dir", type=Path, required=True)
    imp.add_argument("--output", type=Path, required=True)
    imp.add_argument("--confirm-local-import", action="store_true")

    ev = sub.add_parser("score", help="Score a human-annotated dataset JSON.")
    ev.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()

    if args.cmd == "prepare":
        if not args.confirm_local_import:
            print(
                "Refusing to scan local conversations without --confirm-local-import.",
                file=sys.stderr,
            )
            return 2
        res = prepare_annotation_template(args.source_dir, args.output)
        print(f"Prepared {len(res['entries'])} sanitized entries at {args.output}")
        return 0
    res = score_annotated_dataset(args.input)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
