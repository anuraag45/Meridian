"""Bounded, dependency-free inspection shared by online and offline reviews."""

from __future__ import annotations

import dataclasses
import json
import re
from hashlib import sha256
from pathlib import Path

from meridian.review.evidence_checker import (
    EvidenceItem,
    _commands_from_inline,
    classify,
    join_lines,
)
from meridian.review.provenance import JUnitImport, provenance_for_artifact

NAMES = ("implementation_plan.md", "task.md", "walkthrough.md")
LIMIT = 512 * 1024
TASK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX/])\]\s+(.+)")
MALFORMED_TASK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[.\](?:\s|$)")
IDENT = re.compile(r"\b(?:REQ|FR|AC|R)[-_]?\d+[A-Za-z]?\b", re.I)
# General ticket/requirement ID prefix allowed at start of requirement lines (e.g. ENG-42, DEVL-1, FEAT-9).
_GENERIC_ID_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9]{1,6}[-_]\d+[A-Za-z]?)\b")
_EXCLUDED_ID_PREFIXES = frozenset(
    {
        "UTF",
        "SHA",
        "MD",
        "HTTP",
        "TLS",
        "SSL",
        "AES",
        "RSA",
        "ISO",
        "RFC",
        "PEP",
        "CVE",
        "PY",
        "NODE",
        "WIN",
        "ERR",
    }
)

# Stopwords for lexical paraphrase matching (zero external ML dependencies).
_REQ_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "via",
        "into",
        "over",
        "now",
        "all",
        "new",
        "req",
        "fr",
        "ac",
        "done",
        "complete",
        "completed",
        "implemented",
        "implement",
        "added",
        "add",
        "update",
        "updated",
        "fix",
        "fixed",
        "support",
        "supported",
        "enable",
        "enabled",
        "build",
        "create",
        "use",
        "using",
        "make",
        "work",
        "working",
        "cleanly",
        "reliably",
    }
)

_SYNONYMS = {
    "signin": "login",
    "sign": "login",
    "auth": "authentication",
    "authn": "authentication",
    "exporting": "export",
    "exports": "export",
    "exported": "export",
    "importing": "import",
    "imports": "import",
    "imported": "import",
    "supporting": "support",
    "supports": "support",
    "enabling": "enable",
    "enables": "enable",
    "validating": "validate",
    "validation": "validate",
    "config": "configuration",
    "configure": "configuration",
    "configuring": "configuration",
    "settings": "configuration",
    "files": "file",
    "csvs": "csv",
    "tokens": "token",
    "headers": "header",
    "webhooks": "webhook",
    "retries": "retry",
    "retrying": "retry",
    "users": "user",
    "records": "record",
    "links": "link",
    "password": "password",
}

_REQ_DENIAL_RE = re.compile(
    r"(?:"
    r"\bnot\s+(?:yet\s+)?(?:implemented|done|completed|finished|built|added|supported|wired|started)\b"
    r"|\bdid\s+not\s+(?:implement|finish|complete|add|build)\b"
    r"|\b(?:is|are|was|were|remains?|still)\s+(?:incomplete|deferred|pending|skipped|missing|unimplemented|not\s+done|todo)\b"
    r"|\b(?:deferred|unimplemented|incomplete|not\s+started)\b"
    r"|\bTODO\s*:"
    r")",
    re.I,
)

_REQ_AFFIRM_RE = re.compile(
    r"\b(?:implemented|completed|done|finished|added|enabled|fixed|ready|live|shipped|works?|supported|verified|passed)\b",
    re.I,
)

_GLOBAL_COMPLETE_RE = re.compile(
    r"\ball\s+(?:tasks|items)\s+(?:are\s+)?(?:complete|completed|done|finished)\b",
    re.I,
)
_GLOBAL_NEGATE_RE = re.compile(
    r"\b(?:not|never|hardly|cannot|can['’]t|don['’]t|didn['’]t|before|until)\s+(?:\w+\s+){0,2}all\s+(?:tasks|items)\b",
    re.I,
)


@dataclasses.dataclass
class Finding:
    text: str
    severity: str
    reference: str
    action: str
    source: str = "rule"


@dataclasses.dataclass
class Requirement:
    text: str
    plan: int
    task: int | None
    walkthrough: int | None
    status: str
    id: str = ""
    source_ref: str = ""
    matched_tasks: list[int] = dataclasses.field(default_factory=list)
    matched_claims: list[int] = dataclasses.field(default_factory=list)
    verification_refs: list[str] = dataclasses.field(default_factory=list)
    contradictions: list[str] = dataclasses.field(default_factory=list)
    match_method: str = "unmatched"
    match_score: float = 0.0
    explanation: str = ""
    recommended_action: str = ""


@dataclasses.dataclass
class Inspection:
    conversation_id: str
    fingerprints: dict[str, str] = dataclasses.field(default_factory=dict)
    missing_or_unreadable: list[str] = dataclasses.field(default_factory=list)
    tasks: dict[str, int] = dataclasses.field(
        default_factory=lambda: dict(done=0, pending=0, in_progress=0)
    )
    requirements: list[Requirement] = dataclasses.field(default_factory=list)
    evidence: list[EvidenceItem] = dataclasses.field(default_factory=list)
    issues: list[Finding] = dataclasses.field(default_factory=list)
    contradictions: list[str] = dataclasses.field(default_factory=list)
    diagnostics: list[str] = dataclasses.field(default_factory=list)
    provenance: list[dict] = dataclasses.field(default_factory=list)
    imported_reports: list[dict] = dataclasses.field(default_factory=list)

    @property
    def digest(self) -> str:
        return sha256(
            json.dumps([self.conversation_id, self.fingerprints], sort_keys=True).encode()
        ).hexdigest()

    def block(self, text: str, reference: str, action: str) -> None:
        self.issues.append(Finding(text, "critical", reference, action))


def _light_stem(token: str) -> str:
    """Lightweight morphological normalizer (no external NLP deps)."""
    t = _SYNONYMS.get(token, token)
    if len(t) > 5 and t.endswith("ing"):
        t = t[:-3]
    elif len(t) > 4 and t.endswith("ed"):
        t = t[:-2]
    elif len(t) > 4 and t.endswith("es") and not t.endswith("ses"):
        t = t[:-2]
    elif len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    return _SYNONYMS.get(t, t)


def _content_tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", text.casefold())
    # Keep sign-in style pairs normalized cleanly
    joined = text.casefold().replace("sign-in", "login").replace("sign in", "login")
    raw = re.findall(r"[a-z0-9]+", joined)
    out = set()
    for tok in raw:
        if len(tok) < 2 or tok in _REQ_STOPWORDS:
            continue
        stemmed = _light_stem(tok)
        if stemmed not in _REQ_STOPWORDS:
            out.add(stemmed)
    return out


def _lexical_overlap(req_tokens: set[str], cand_tokens: set[str]) -> float:
    if not req_tokens or not cand_tokens:
        return 0.0
    shared = len(req_tokens & cand_tokens)
    if shared == 0:
        return 0.0
    # Harmonic blend of coverage (recall on req tokens) and Jaccard to avoid tiny-string false matches.
    coverage = shared / len(req_tokens)
    jaccard = shared / len(req_tokens | cand_tokens)
    return round(0.6 * coverage + 0.4 * jaccard, 3)


def read_files(paths, result: Inspection) -> dict[str, str]:
    docs: dict[str, str] = {}
    for name, path in zip(NAMES, paths, strict=False):
        docs[name] = ""
        try:
            if path is None or path.is_symlink() or not path.is_file():
                raise FileNotFoundError
            # Stream bounded read to avoid pre-allocating unnecessarily large buffers on small files.
            chunks: list[bytes] = []
            total = 0
            with path.open("rb") as stream:
                while total <= LIMIT:
                    chunk = stream.read(min(65536, LIMIT + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
            raw = b"".join(chunks)
            if len(raw) > LIMIT:
                raise ValueError("over limit")
            content = raw.decode("utf-8-sig")
            digest = sha256(raw).hexdigest()
            result.fingerprints[name] = digest
            result.provenance.append(dataclasses.asdict(provenance_for_artifact(name, digest)))
            if not content.strip():
                raise EOFError
            docs[name] = content
        except (OSError, ValueError, EOFError) as exc:
            if name not in result.missing_or_unreadable:
                result.missing_or_unreadable.append(name)
            result.diagnostics.append(f"{name} / {type(exc).__name__}")
            result.block(
                "Missing, empty or unreadable artifact",
                name,
                "Supply a nonempty UTF-8 file up to 512 KiB.",
            )
    return docs


def rows(text: str, result: Inspection, name: str):
    fence_char = ""
    fence_len = 0
    section = ""
    for n, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", line)
        if marker:
            chars, info = marker.group(1), marker.group(2).strip()
            if not fence_char:
                fence_char = chars[0]
                fence_len = len(chars)
                continue
            if chars[0] == fence_char and len(chars) >= fence_len and not info:
                fence_char = ""
                fence_len = 0
                continue
        if not fence_char and line.startswith("## "):
            section = line[3:].strip(" #*").casefold()
        yield n, line, section, bool(fence_char)
    if fence_char:
        result.block(
            "Unclosed code fence", name, "Close the Markdown fence and inspect its contents."
        )


def key(text: str) -> str:
    return " ".join(re.findall(r"[\w-]+", text.casefold()))


def _attach_junit_reports(result: Inspection, junit_reports: tuple[JUnitImport, ...]) -> None:
    for rep in junit_reports:
        result.provenance.append(dataclasses.asdict(rep.provenance))
        result.imported_reports.append(
            {
                "source_name": rep.provenance.source_name,
                "sha256": rep.provenance.sha256,
                "commit_sha": rep.provenance.commit_sha,
                "timestamp": rep.provenance.timestamp,
                "authenticated": False,
                "execution_verified": False,
                "tests": rep.tests,
                "passed": rep.passed,
                "failures": rep.failures,
                "errors": rep.errors,
                "skipped": rep.skipped,
                "time_seconds": rep.time_seconds,
                "suites": rep.suites,
                "failed_cases": rep.failed_cases,
            }
        )
        if rep.failures > 0 or rep.errors > 0:
            result.block(
                f"Imported test report has failures ({rep.failures} failed, {rep.errors} errors)",
                rep.provenance.source_name,
                "Fix failing tests and confirm against authenticated CI before approval.",
            )
        elif rep.tests == 0:
            result.issues.append(
                Finding(
                    "Imported test report contains zero test cases",
                    "moderate",
                    rep.provenance.source_name,
                    "Verify the test runner collected tests and exported the full report.",
                )
            )


def inspect_paths(
    cid: str,
    paths,
    *,
    junit_reports: tuple[JUnitImport, ...] = (),
) -> Inspection:
    result = Inspection(cid)
    return analyze(result, read_files(paths, result), junit_reports=junit_reports)


def analyze(
    result: Inspection,
    docs: dict[str, str],
    extra=(),
    *,
    junit_reports: tuple[JUnitImport, ...] = (),
) -> Inspection:
    plan, tasks, walk = (docs[name] for name in NAMES)

    # Retain physical line numbers when collapsing shell continuations.
    def logical(text: str) -> str:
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

    # --- 1. Parse task checklist ---
    checklist: list[tuple[int, str, str, str]] = []  # (line_no, norm_key, state, raw_text)
    seen_task_keys: dict[str, int] = {}
    for n, line, _, code in rows(tasks, result, NAMES[1]):
        if code:
            continue
        match = TASK.match(line)
        if match:
            state = {" ": "pending", "/": "in_progress"}.get(match[1], "done")
            raw_text = match[2]
            norm_key = key(raw_text)
            result.tasks[state] += 1
            checklist.append((n, norm_key, state, raw_text))
            if norm_key in seen_task_keys:
                result.block(
                    f"Duplicate checklist entry (matches task.md:{seen_task_keys[norm_key]})",
                    f"task.md:{n}",
                    "Remove duplicate checklist items or give each a distinct scope and ID.",
                )
            else:
                seen_task_keys[norm_key] = n
            if state != "done":
                result.block(
                    "Incomplete task", f"task.md:{n}", "Finish the task or revise the agreed scope."
                )
        elif MALFORMED_TASK.match(line):
            result.block(
                "Malformed checkbox", f"task.md:{n}", "Use [ ], [/] or [x] followed by task text."
            )
    if tasks and not checklist:
        result.block("No checklist items", "task.md", "Add explicit task checkboxes.")

    # --- 2. Parse walkthrough narrative ---
    narrative = [
        (n, key(line), line)
        for n, line, _, code in rows(walk, result, NAMES[2])
        if not code and not line.startswith(">")
    ]

    # Global completion claim check (respect negation like "Not all tasks are complete").
    if result.tasks["done"] < len(checklist):
        for n, _, raw_line in narrative:
            if _GLOBAL_COMPLETE_RE.search(raw_line) and not _GLOBAL_NEGATE_RE.search(raw_line):
                result.contradictions.append(
                    f"walkthrough.md:{n} claims all tasks are complete despite open items in task.md"
                )
                break

    # --- 3. Parse planned requirements & verification commands ---
    commands: list[str] = []
    planned: list[tuple[int, str]] = []
    file_description = False
    verification_sections = (
        "verification",
        "verification plan",
        "testing",
        "tests",
        "test plan",
        "automated tests",
        "verification steps",
    )
    req_sections = (
        "requirements",
        "acceptance criteria",
        "proposed changes",
        "scope",
        "functional requirements",
    )
    for n, line, section, code in rows(plan, result, NAMES[0]):
        if not code and line.startswith("#"):
            file_description = bool(re.match(r"^#{3,}\s+\[(NEW|MODIFY|DELETE)\]", line, re.I))
        if section in verification_sections:
            if code and line and not line.startswith("#"):
                commands.append(line.removeprefix("$ "))
            elif not code:
                commands.extend(_commands_from_inline(line))
        elif not code:
            bullet = re.match(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX/]\]\s+)?(.+)", line)
            if bullet and IDENT.match(bullet[1]):
                planned.append((n, bullet[1]))
            elif bullet and not file_description and section in req_sections:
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

    # --- 4. Extract verification evidence BEFORE finalizing requirement links ---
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
            detail_reason = (
                f" ({'; '.join(item.suspicion_reasons)})" if item.suspicion_reasons else ""
            )
            result.block(
                f"Verification {item.state} — {command}{detail_reason}",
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

    # --- 5. Explainable Requirement Reconciliation ---
    # First pass: determine candidate matches per requirement (ID, normalized exact, or paraphrase).
    req_metas: list[dict] = []
    identifiers: set[str] = set()
    auto_idx = 0
    for number, text in planned:
        id_match = IDENT.search(text)
        if not id_match:
            gm = _GENERIC_ID_PREFIX_RE.match(text.strip())
            if gm and re.split(r"[-_]", gm.group(1))[0].upper() not in _EXCLUDED_ID_PREFIXES:
                id_match = gm
        if id_match:
            stable_id = id_match.group(0).upper()
            token = id_match.group(0).lower()
            if token in identifiers:
                result.block(
                    "Duplicate requirement ID",
                    f"{NAMES[0]}:{number}",
                    "Give each requirement a unique ID.",
                )
            identifiers.add(token)
            req_tokens = set()
        else:
            auto_idx += 1
            stable_id = f"AUTO-{auto_idx:03d}"
            token = key(text)
            req_tokens = _content_tokens(text)

        req_metas.append(
            {
                "number": number,
                "text": text,
                "id": stable_id,
                "explicit_id": bool(id_match),
                "token": token,
                "content_tokens": req_tokens,
            }
        )

    # Precompute task & narrative content tokens only when non-ID requirements exist.
    has_unid = any(not m["explicit_id"] for m in req_metas)
    task_tokens = [_content_tokens(row[3]) for row in checklist] if has_unid else []
    narr_tokens = [_content_tokens(row[2]) for row in narrative] if has_unid else []

    # Detect ambiguous un-ID'd task/claim matches: one task/claim matching >= 2 un-ID'd requirements closely.
    ambiguous_task_reqs: dict[int, set[int]] = {}
    ambiguous_claim_reqs: dict[int, set[int]] = {}
    para_task_scores: dict[int, list[tuple[int, float]]] = {i: [] for i in range(len(req_metas))}
    para_claim_scores: dict[int, list[tuple[int, float]]] = {i: [] for i in range(len(req_metas))}

    if has_unid:
        unid_indices = [i for i, m in enumerate(req_metas) if not m["explicit_id"]]
        for ti, (_, tkey, _, _) in enumerate(checklist):
            tt = task_tokens[ti]
            scored = []
            for ri in unid_indices:
                m = req_metas[ri]
                if m["token"] and f" {m['token']} " in f" {tkey} ":
                    scored.append((ri, 1.0))
                else:
                    sc = _lexical_overlap(m["content_tokens"], tt)
                    if sc >= 0.45:
                        scored.append((ri, sc))
            if not scored:
                continue
            scored.sort(key=lambda x: x[1], reverse=True)
            best = scored[0][1]
            close = [pair for pair in scored if best - pair[1] <= 0.18 and pair[1] >= 0.45]
            if len(close) >= 2 and best < 1.0:
                ambiguous_task_reqs[ti] = {ri for ri, _ in close}
            else:
                para_task_scores[scored[0][0]].append((ti, best))

        for ni, (_, nkey, _) in enumerate(narrative):
            nt = narr_tokens[ni]
            scored = []
            for ri in unid_indices:
                m = req_metas[ri]
                if m["token"] and f" {m['token']} " in f" {nkey} ":
                    scored.append((ri, 1.0))
                else:
                    sc = _lexical_overlap(m["content_tokens"], nt)
                    if sc >= 0.45:
                        scored.append((ri, sc))
            if not scored:
                continue
            scored.sort(key=lambda x: x[1], reverse=True)
            best = scored[0][1]
            close = [pair for pair in scored if best - pair[1] <= 0.18 and pair[1] >= 0.45]
            if len(close) >= 2 and best < 1.0:
                ambiguous_claim_reqs[ni] = {ri for ri, _ in close}
            else:
                para_claim_scores[scored[0][0]].append((ni, best))

    # Track matched tasks for scope-deviation check.
    matched_task_lines: set[int] = set()
    ev_refs = [
        f"walkthrough.md:{e.lines[0]}" if e.lines else f"plan:{e.command}" for e in result.evidence
    ]

    for ri, m in enumerate(req_metas):
        number = m["number"]
        text = m["text"]
        token = m["token"]
        explicit_id = m["explicit_id"]
        match_method = "unmatched"
        match_score = 0.0
        ambiguous_notes: list[str] = []

        if explicit_id:

            def _id_hit(value: str, token: str = token) -> bool:
                return bool(token) and f" {token} " in f" {value} "

            related = [row for row in checklist if _id_hit(row[1])]
            claims = [row for row in narrative if _id_hit(row[1])]
            if related or claims:
                match_method = "exact_id"
                match_score = 1.0
        else:
            related = [row for row in checklist if token and f" {token} " in f" {row[1]} "]
            claims = [row for row in narrative if token and f" {token} " in f" {row[1]} "]
            if related or claims:
                match_method = "normalized_exact"
                match_score = 1.0
            else:
                # Try paraphrase matches (excluding ambiguous hits)
                t_hits = para_task_scores.get(ri, [])
                c_hits = para_claim_scores.get(ri, [])
                if t_hits:
                    related = [checklist[ti] for ti, _ in sorted(t_hits, key=lambda x: -x[1])]
                    match_score = max(match_score, max(sc for _, sc in t_hits))
                if c_hits:
                    claims = [narrative[ni] for ni, _ in sorted(c_hits, key=lambda x: -x[1])]
                    match_score = max(match_score, max(sc for _, sc in c_hits))
                if related or claims:
                    match_method = "paraphrase"

                # Check if this requirement participates in any ambiguous match
                amb_t = [
                    checklist[ti][0] for ti, reqset in ambiguous_task_reqs.items() if ri in reqset
                ]
                amb_c = [
                    narrative[ni][0] for ni, reqset in ambiguous_claim_reqs.items() if ri in reqset
                ]
                if amb_t or amb_c:
                    if not related and not claims:
                        match_method = "ambiguous"
                        match_score = 0.5
                    ambiguous_notes.append(
                        f"Ambiguous lexical match on task lines {amb_t or '—'} / walkthrough lines {amb_c or '—'}"
                    )

        task = next((row for row in related if row[2] != "done"), related[0] if related else None)
        matched_task_lines.update(row[0] for row in related)

        denied_rows = [row for row in claims if _REQ_DENIAL_RE.search(row[2])]
        affirm_rows = [
            row for row in claims if row not in denied_rows and _REQ_AFFIRM_RE.search(row[2])
        ]
        denied = denied_rows[0] if denied_rows else None
        claim = denied or (claims[0] if claims else None)

        req_contradictions: list[str] = []
        if denied and task and task[2] == "done":
            msg = f"task.md:{task[0]} marks done but walkthrough.md:{denied[0]} reports {m['id']} incomplete/deferred"
            req_contradictions.append(msg)
            result.contradictions.append(msg)
        if denied and affirm_rows:
            msg = f"walkthrough.md:{denied[0]} conflicts with walkthrough.md:{affirm_rows[0][0]} on {m['id']}"
            req_contradictions.append(msg)
            result.contradictions.append(msg)

        if ambiguous_notes and match_method == "ambiguous":
            status = "ambiguous"
        elif task and task[2] == "done" and claim and not denied and not req_contradictions:
            status = "linked"
        elif task or claim:
            status = "partial"
        else:
            status = "missing"

        # Explainable summary & next action
        if status == "linked":
            assert task is not None and claim is not None  # guaranteed by the status rules above
            explanation = (
                f"Matched via {match_method} (score {match_score:.2f}) to completed task.md:{task[0]} "
                f"and walkthrough.md:{claim[0]}."
            )
            rec_action = "Verify corresponding code diff and CI evidence."
        elif status == "ambiguous":
            explanation = "; ".join(ambiguous_notes) + ". Cannot safely link without explicit IDs."
            rec_action = "Assign unique requirement IDs (e.g. REQ-1) in plan, task checklist, and walkthrough."
        elif status == "partial":
            if denied:
                explanation = (
                    f"Walkthrough line {denied[0]} reports requirement incomplete or deferred."
                )
                rec_action = "Complete the requirement or reconcile task.md and walkthrough.md."
            elif task and not claim:
                explanation = f"Found task.md:{task[0]} ({task[2]}) but no walkthrough claim."
                rec_action = (
                    "Add a walkthrough statement referencing this requirement and its verification."
                )
            elif claim and not task:
                explanation = (
                    f"Found walkthrough.md:{claim[0]} but no matching checklist item in task.md."
                )
                rec_action = "Add a corresponding checklist item to task.md."
            else:
                assert (
                    task is not None
                )  # partial requires a task or claim; neither earlier branch matched
                explanation = f"Task task.md:{task[0]} is {task[2]} (not done)."
                rec_action = "Finish the task or update agreed scope."
        else:
            explanation = "No matching checklist item or walkthrough claim found."
            rec_action = (
                "Link a completed task and walkthrough claim with a matching ID or clear wording."
            )

        result.requirements.append(
            Requirement(
                text=text,
                plan=number,
                task=task[0] if task else None,
                walkthrough=claim[0] if claim else None,
                status=status,
                id=m["id"],
                source_ref=f"{NAMES[0]}:{number}",
                matched_tasks=[row[0] for row in related],
                matched_claims=[row[0] for row in claims],
                verification_refs=ev_refs[:10],
                contradictions=req_contradictions,
                match_method=match_method,
                match_score=match_score,
                explanation=explanation,
                recommended_action=rec_action,
            )
        )

        if status != "linked":
            result.block(
                f"Requirement {status} ({m['id']})",
                f"{NAMES[0]}:{number}",
                rec_action,
            )

    if planned:
        amb_task_line_set = {checklist[ti][0] for ti in ambiguous_task_reqs}
        for number, _, _, _ in checklist:
            if number not in matched_task_lines and number not in amb_task_line_set:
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

    for conflict in result.contradictions:
        result.block(conflict, NAMES[2], "Reconcile the conflicting statements.")

    if junit_reports:
        _attach_junit_reports(result, junit_reports)

    return result


def scan(folder: Path, *, junit_reports: tuple[JUnitImport, ...] = ()) -> Inspection:
    return inspect_paths(
        folder.name,
        [folder / name for name in NAMES],
        junit_reports=junit_reports,
    )
