"""Bounded, dependency-free inspection shared by online and offline reviews."""

import re
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from meridian.review.evidence_checker import (
    EvidenceItem,
    _commands_from_inline,
    classify,
    join_lines,
)

NAMES = ("implementation_plan.md", "task.md", "walkthrough.md")
LIMIT = 512 * 1024
TASK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX/])\]\s+(.+)")
IDENT = re.compile(r"\b(?:REQ|FR|AC|R)[-_]?\d+\b", re.I)


@dataclass
class Finding:
    text: str
    severity: str
    reference: str
    action: str
    source: str = "rule"


@dataclass
class Requirement:
    text: str
    plan: int
    task: int | None
    walkthrough: int | None
    status: str


@dataclass
class Inspection:
    conversation_id: str
    fingerprints: dict[str, str] = field(default_factory=dict)
    missing_or_unreadable: list[str] = field(default_factory=list)
    tasks: dict[str, int] = field(default_factory=lambda: dict(done=0, pending=0, in_progress=0))
    requirements: list[Requirement] = field(default_factory=list)
    evidence: list[EvidenceItem] = field(default_factory=list)
    issues: list[Finding] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    @property
    def digest(self):
        import json

        return sha256(
            json.dumps([self.conversation_id, self.fingerprints], sort_keys=True).encode()
        ).hexdigest()

    def block(self, text, reference, action):
        self.issues.append(Finding(text, "critical", reference, action))


def read_files(paths, result):
    docs = {}
    for name, path in zip(NAMES, paths):
        docs[name] = ""
        try:
            if path is None or path.is_symlink() or not path.is_file():
                raise FileNotFoundError
            with path.open("rb") as stream:
                raw = stream.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("over limit")
            content = raw.decode("utf-8-sig")
            result.fingerprints[name] = sha256(raw).hexdigest()
            if not content.strip():
                raise EOFError
            docs[name] = content
        except (OSError, ValueError, EOFError) as exc:
            result.missing_or_unreadable.append(name)
            result.diagnostics.append(f"{name} / {type(exc).__name__}")
            result.block(
                "Missing, empty or unreadable artifact",
                name,
                "Supply a nonempty UTF-8 file up to 512 KiB.",
            )
    return docs


def rows(text, result, name):
    fence = ""
    section = ""
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        marker = re.match(r"(\x60{3,}|~{3,})", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif line.startswith(fence):
                fence = ""
            continue
        if not fence and line.startswith("## "):
            section = line[3:].strip(" #*").casefold()
        yield n, line, section, bool(fence)
    if fence:
        result.block(
            "Unclosed code fence", name, "Close the Markdown fence and inspect its contents."
        )


def key(text):
    return " ".join(re.findall(r"[\w-]+", text.casefold()))


def inspect_paths(cid, paths):
    result = Inspection(cid)
    return analyze(result, read_files(paths, result))


def analyze(result, docs, extra=()):
    plan, tasks, walk = (docs[name] for name in NAMES)

    # Retain physical line numbers when collapsing shell continuations.
    def logical(text):
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            start = i
            while i + 1 < len(lines) and lines[i].rstrip().endswith((" \\", " ^")):
                i += 1
            if i > start:
                lines[start : i + 1] = [join_lines("\n".join(lines[start : i + 1]))] + [""] * (
                    i - start
                )
            i += 1
        return "\n".join(lines)

    plan = logical(plan)
    walk = logical(walk)
    checklist = []
    for n, line, _, code in rows(tasks, result, NAMES[1]):
        if code:
            continue
        match = TASK.match(line)
        if match:
            state = {" ": "pending", "/": "in_progress"}.get(match[1], "done")
            result.tasks[state] += 1
            checklist.append((n, key(match[2]), state))
            if state != "done":
                result.block(
                    "Incomplete task", f"task.md:{n}", "Finish the task or revise the agreed scope."
                )
        elif re.match(r"^[-*+] +\[.\](?:\s|$)", line):
            result.block(
                "Malformed checkbox", f"task.md:{n}", "Use [ ], [/] or [x] followed by task text."
            )
    if tasks and not checklist:
        result.block("No checklist items", "task.md", "Add explicit task checkboxes.")
    narrative = [
        (n, key(line), line)
        for n, line, _, code in rows(walk, result, NAMES[2])
        if not code and not line.startswith(">")
    ]
    if result.tasks["done"] < len(checklist) and re.search(
        r"\ball (?:tasks|items) (?:are )?(?:complete|done|finished)", walk, re.I
    ):
        result.contradictions.append(
            "walkthrough.md claims completion despite open items in task.md"
        )
    commands = []
    planned = []
    file_description = False
    for n, line, section, code in rows(plan, result, NAMES[0]):
        if not code and line.startswith("#"):
            file_description = bool(re.match(r"^#{3,}\s+\[(NEW|MODIFY|DELETE)\]", line, re.I))
        if section in ("verification", "verification plan", "testing", "tests"):
            if code and line and not line.startswith("#"):
                commands.append(line.removeprefix("$ "))
            elif not code:
                commands.extend(_commands_from_inline(line))
        elif not code:
            bullet = re.match(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX/]\]\s+)?(.+)", line)
            if bullet and IDENT.match(bullet[1]):
                planned.append((n, bullet[1]))
            elif (
                bullet
                and not file_description
                and section
                in (
                    "requirements",
                    "acceptance criteria",
                    "proposed changes",
                    "scope",
                    "functional requirements",
                )
            ):
                planned.append((n, bullet[1]))
            elif re.match(r"^#{3,}\s+\[(NEW|MODIFY|DELETE)\]", line, re.I):
                planned.append((n, re.sub(r"^.*?\]\s*\[([^\]]+)\].*", r"\1", line)))
            elif IDENT.match(line):
                planned.append((n, line))
    if (
        len(planned) * (len(walk) + len(tasks)) > 12_000_000
        or len(planned) * (len(narrative) + len(checklist)) > 1_000_000
        or len(planned) > 500
    ):
        result.block(
            "Traceability capacity exceeded", NAMES[0], "Split the review into smaller scopes."
        )
        planned = []
    matched = set()
    identifiers = set()
    for number, text in planned:
        identifier = IDENT.search(text)
        token = identifier[0].lower() if identifier else key(text)
        if IDENT.fullmatch(token):
            if token in identifiers:
                result.block(
                    "Duplicate requirement ID",
                    f"{NAMES[0]}:{number}",
                    "Give each requirement a unique ID.",
                )
            identifiers.add(token)

        def matches(value):
            return token and f" {token} " in f" {value} "

        related = [row for row in checklist if matches(row[1])]
        claims = [row for row in narrative if matches(row[1])]
        task = next((row for row in related if row[2] != "done"), related[0] if related else None)
        matched.update(row[0] for row in related)
        denied = next(
            (
                row
                for row in claims
                if re.search(
                    r"\b(not (?:yet )?(?:implemented|done|completed)|incomplete|deferred|pending|skipped|missing|TODO|did not implement)\b",
                    row[2],
                    re.I,
                )
            ),
            None,
        )
        claim = denied or (claims[0] if claims else None)
        status = (
            "linked"
            if task and task[2] == "done" and claim and not denied
            else "partial"
            if task or claim
            else "missing"
        )
        result.requirements.append(
            Requirement(text, number, task and task[0], claim and claim[0], status)
        )
        if denied and task and task[2] == "done":
            result.contradictions.append(
                f"task.md:{task[0]} conflicts with walkthrough.md:{claim[0]}"
            )
        if status != "linked":
            result.block(
                f"Requirement {status}",
                f"{NAMES[0]}:{number}",
                "Link a completed task and walkthrough claim with the same requirement ID.",
            )
    if planned:
        for number, _, _ in checklist:
            if number not in matched:
                result.issues.append(
                    Finding(
                        "Possible scope deviation",
                        "minor",
                        f"task.md:{number}",
                        "Check scope and add a plan reference.",
                    )
                )
    if not planned:
        result.block(
            "No traceable requirements",
            NAMES[0],
            "List requirements with stable IDs under ## Requirements.",
        )
        result.diagnostics.append("No structured requirements found. Check plan coverage manually.")
    commands = list(dict.fromkeys([*commands, *extra]))
    if any(len(cmd) > 2048 for cmd in commands) or any(
        len(row) > 8192 for row in walk.splitlines()
    ):
        result.block(
            "Line too long for evidence analysis", NAMES[2], "Split large commands or transcripts."
        )
        commands = []
    if len(commands) > 100 or len(commands) * len(walk) > 8_000_000:
        result.block("Evidence capacity exceeded", NAMES[0], "Split the verification plan.")
        commands = []
    for command in commands:
        item = classify(command, walk)
        result.evidence.append(item)
        if item.contradictory:
            result.contradictions.append(f"Conflicting reports for {command}")
        if item.state != "output_supplied" or item.suspicious:
            result.block(
                f"Verification {item.state} — {command}",
                f"walkthrough.md:{item.lines[0]}" if item.lines else NAMES[0],
                "Check independent CI logs and document the actual outcome.",
            )
    if not commands and re.search(
        r"\b(?:all tests pass(?:ed)?|\d+ passed|verified successfully)\b", walk, re.I
    ):
        result.block(
            "Unsupported verification claim",
            NAMES[2],
            "Identify the planned checks and supply their output.",
        )
    for conflict in result.contradictions:
        result.block(conflict, NAMES[2], "Reconcile the conflicting statements.")
    return result


def scan(folder: Path):
    return inspect_paths(folder.name, [folder / name for name in NAMES])
