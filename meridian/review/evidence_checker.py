"""Classify untrusted verification text. No execution or attestation."""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from meridian.parser.plan_parser import ImplementationPlan
    from meridian.parser.walkthrough_parser import Walkthrough


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class EvidenceItem:
    command: str
    demonstrated: bool  # Legacy presence flag only. Never proof of execution.
    state: str = "absent"
    lines: tuple[int, ...] = ()
    contradictory: bool = False
    suspicious: bool = False
    execution_verified: bool = False
    retried_after_failure: bool = False
    suspicion_reasons: tuple[str, ...] = ()
    excerpt: str = ""
    attempts: list[dict] = dataclasses.field(default_factory=list)
    provenance: str = "agent_statement"


_FENCED_BLOCK_RE = re.compile(
    r"(`{3,}|~{3,})[^\n]*\n(.*?)\1[ \t]*(?:\n|$)",
    re.DOTALL,
)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")

# Known command/test runner executables or patterns to separate real commands from prose inline code.
_KNOWN_EXECUTABLES = frozenset(
    {
        "pytest",
        "python",
        "python3",
        "py",
        "unittest",
        "tox",
        "nox",
        "ctest",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "node",
        "jest",
        "vitest",
        "mocha",
        "eslint",
        "tsc",
        "go",
        "cargo",
        "rustc",
        "gradle",
        "mvn",
        "dotnet",
        "rspec",
        "bundle",
        "rake",
        "ruff",
        "mypy",
        "flake8",
        "black",
        "isort",
        "pylint",
        "bandit",
        "make",
        "cmake",
        "docker",
        "git",
        "curl",
        "bash",
        "sh",
        "pwsh",
        "powershell",
    }
)


def _looks_like_command(content: str) -> bool:
    """Heuristic distinguishing invokable shell commands from inline prose spans."""
    s = content.strip().removeprefix("$ ").strip()
    if not s:
        return False
    if s in {"pytest", "ctest", "tox", "unittest"}:
        return True
    if " " not in s:
        return False
    first = s.split(None, 1)[0]
    base = first.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
    if base in _KNOWN_EXECUTABLES:
        return True
    if first.startswith(("./", "../", "/", ".\\")) and (" " in s):
        return True
    # Common flag syntax like `tool --check dir/`
    if re.search(r"\s--?[a-zA-Z0-9]", s) or "&&" in s or "||" in s:
        return True
    return False


def _commands_from_fenced(text: str) -> list[str]:
    results: list[str] = []
    for m in _FENCED_BLOCK_RE.finditer(text):
        block_content = join_lines(m.group(2))
        for line in block_content.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            results.append(stripped.removeprefix("$ "))
    return results


def _commands_from_inline(text: str) -> list[str]:
    results: list[str] = []
    for m in _INLINE_CODE_RE.finditer(join_lines(text)):
        content = m.group(1).strip()
        if _looks_like_command(content):
            results.append(content.removeprefix("$ ").strip())
    return results


def _contains_fenced_block(text: str) -> bool:
    return bool(_FENCED_BLOCK_RE.search(text))


def _extract_commands_from_entry(entry: str) -> list[str]:
    if _contains_fenced_block(entry):
        return _commands_from_fenced(entry)
    if _INLINE_CODE_RE.search(entry):
        return _commands_from_inline(entry)
    return []


def _deduplicate(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def join_lines(text: str) -> str:
    return re.sub(r"(?<![ \t])[ \t]+[\\^][ \t]*\r?\n[ \t]*", " ", text)


# ---------------------------------------------------------------------------
# Compiled patterns for evidence classification
# ---------------------------------------------------------------------------

_DENIAL_RE = re.compile(
    r"\b(?:never|not|no|didn['’]t|wasn['’]t|haven['’]t|hasn['’]t|couldn['’]t|unable to|skipped|unrun|without running)\b",
    re.I,
)
_POSITIVE_NEGATION_RE = re.compile(
    r"\b(?:did not|didn['’]t|never|does not|doesn['’]t|has not|hasn['’]t|won['’]t)\s+fail(?:ed)?\b"
    r"|\bno\s+(?:issues|errors|failures|regressions|warnings)\b"
    r"|\bwithout\s+(?:issues|errors|failures|regressions)\b",
    re.I,
)
_EXAMPLE_MARKER_RE = re.compile(
    r"\b(?:example(?!\.(?:com|org|net|io|dev|local)\b|/)|sample|hypothetical|illustrat(?:ion|ive)|mock(?:ed)?|fabricated|simulated|fake|demo output|placeholder)\b",
    re.I,
)
_SUSPICIOUS_DETAIL_RE = re.compile(
    r"\b(?:0 passed|0 tests|no tests ran|placeholder|simulated|fake|fabricated|for demo|mock output)\b",
    re.I,
)
_RECOMMENDED_RE = re.compile(
    r"\b(?:should|would|could|please|recommend\w*|will|must|todo|try|plan to|need to)\b|^[-*+ ]*run\b",
    re.I,
)
_OUTPUT_SIGNAL_RE = re.compile(
    r"(?:"
    r"\b\d+\s+(?:passed|failed|errors?|skipped|warnings?)\b"
    r"|\bexit\s+(?:code\s+)?\d+\b"
    r"|\btest result:\s*(?:ok|FAILED)\b"
    r"|\bTests run:\s*\d+,\s*Failures:\s*\d+"
    r"|\bBUILD (?:SUCCESS|SUCCESSFUL|FAILURE)\b"
    r"|\bTask\s+\S+\s+FAILED\b"
    r"|\b\d+\s+tests?\s+completed,\s*\d+\s+failed\b"
    r"|\bAll checks passed!"
    r"|\bAll done!\s+\d+\s+files?\b"
    r"|\bSuccess:\s+no issues found\b"
    r"|\bFound\s+\d+\s+errors?\b"
    r"|\bRan\s+\d+\s+tests?\s+in\b"
    r"|\bno tests ran\b"
    r"|\bcollected\s+\d+\s+items?\b"
    r"|\bTests?:\s+\d+\s+(?:passed|failed)\b"
    r"|^\s*(?:ok|PASS|FAIL)\s+\S+"
    r"|^\s*OK\s*$"
    r")",
    re.I,
)
_STRONG_FAIL_RE = re.compile(
    r"(?:"
    r"\b[1-9]\d*\s+(?:failed|errors?)\b"
    r"|\bFailures:\s*[1-9]\d*\b"
    r"|\bErrors:\s*[1-9]\d*\b"
    r"|\bBUILD FAILURE\b"
    r"|\bTask\s+\S+\s+FAILED\b"
    r"|\bexit\s+(?:code\s+)?[1-9]\d*\b"
    r"|\btest result:\s*FAILED\b"
    r"|\bFound\s+[1-9]\d*\s+errors?\b"
    r"|^\s*FAIL\b"
    r")",
    re.I | re.M,
)
_SOFT_FAIL_RE = re.compile(r"\bfail(?:ed|ure)?\b|\berror\b", re.I)
_STRONG_PASS_RE = re.compile(
    r"(?:"
    r"\b\d+\s+passed\b"
    r"|\bTests run:\s*[1-9]\d*,\s*Failures:\s*0,\s*Errors:\s*0\b"
    r"|\bBUILD SUCCESS(?:FUL)?\b"
    r"|\bexit\s+(?:code\s+)?0\b"
    r"|\btest result:\s*ok\b"
    r"|\bAll checks passed!"
    r"|\bAll done!\s+\d+\s+files?\b"
    r"|\bSuccess:\s+no issues found\b"
    r"|\bRan\s+\d+\s+tests?\b.*\bOK\b"
    r"|^\s*(?:ok|PASS)\s+\S+"
    r"|^\s*OK\s*$"
    r")",
    re.I | re.M | re.S,
)
_CLAIM_RE = re.compile(
    r"\b(?:ran|executed|passed|succeeded|completed|invoked|verified)\b",
    re.I,
)
_PARENTHETICAL_RE = re.compile(r"\([^)]*\)")
_ZERO_COUNT_RE = re.compile(r"\b0\s+(?:failed|errors?|warnings?|skipped)\b", re.I)
_PRECEDING_DENIAL_RE = re.compile(
    r"\b(?:skipped|did not run|didn['’]t run|was not run|wasn['’]t run|not executed|unable to run|never ran|haven['’]t run)\b",
    re.I,
)


def _check_transcript_anomalies(detail: str) -> list[str]:
    """Detect suspicious or mathematically inconsistent test counts."""
    reasons: list[str] = []
    if re.search(r"\b(?:0 passed|0 tests|no tests ran)\b", detail, re.I):
        reasons.append("Zero tests reported as passed/executed")
    if re.search(
        r"\b(?:placeholder|simulated|fake|fabricated|for demo|mock output)\b", detail, re.I
    ):
        reasons.append("Transcript marked as simulated, fabricated, or placeholder")

    # pytest: "collected N items" vs summary counts
    m_col = re.search(r"\bcollected\s+(\d+)\s+items?\b", detail, re.I)
    if m_col:
        collected = int(m_col.group(1))
        m_pass = re.search(r"\b(\d+)\s+passed\b", detail, re.I)
        m_fail = re.search(r"\b(\d+)\s+failed\b", detail, re.I)
        m_err = re.search(r"\b(\d+)\s+errors?\b", detail, re.I)
        m_skip = re.search(r"\b(\d+)\s+(?:skipped|deselected|xfailed|xpassed)\b", detail, re.I)
        accounted = sum(int(m.group(1)) for m in (m_pass, m_fail, m_err, m_skip) if m is not None)
        if m_pass or m_fail or m_err:
            if accounted != collected and not m_skip:
                reasons.append(f"Collected {collected} items but summary accounts for {accounted}")

    # jest / vitest: "Tests: P passed, T total"
    m_jest = re.search(r"\bTests:\s*(.+)", detail, re.I)
    if m_jest:
        seg = m_jest.group(1)
        m_tot = re.search(r"\b(\d+)\s+total\b", seg, re.I)
        if m_tot:
            total = int(m_tot.group(1))
            parts = sum(
                int(x)
                for x in re.findall(
                    r"\b(\d+)\s+(?:passed|failed|skipped|pending|todo)\b", seg, re.I
                )
            )
            if parts and parts != total:
                reasons.append(f"Test summary counts sum to {parts} but total is {total}")

    # Implausible timing: >= 1000 passed in <= 0.005s
    m_time = re.search(r"\b(\d+)\s+passed\b[^\n]{0,40}\bin\s+(\d+(?:\.\d+)?)s\b", detail, re.I)
    if m_time:
        n_passed = int(m_time.group(1))
        secs = float(m_time.group(2))
        if n_passed >= 1000 and secs <= 0.005:
            reasons.append(f"Implausible runtime: {n_passed} passed in {secs:.3f}s")

    return reasons


def _is_extra_arg_after_command(after: str, cmd: str) -> bool:
    """Reject invocations that extend *cmd* with extra flags or subpaths.

    Allows natural English prose (e.g. ``passed.``, ``locally.``, ``before merging``)
    and shell chaining (``&&``, ``||``, ``;``, ``|``) unless *cmd* itself is followed
    by an additional CLI flag/path argument.
    """
    if not after:
        return False
    # Shell chain operators after the command are OK (e.g. `pytest tests/a && echo ok`)
    if re.match(r"^\s*(?:&&|\|\||;|\|)", after):
        return False
    # Extra CLI flag like `-k foo`, `--verbose`, `-q`
    if re.match(r"^\s+-{1,2}[a-zA-Z0-9]", after):
        return True
    # Subpath extension like `tests/foo/bar` or `/v2` or `_archive`
    if re.match(r"^[/\\_-]\w", after):
        return True
    # A path-like next token (contains `/` or `\`, or has a file extension like `.py`/`.ts`, NOT trailing sentence period!)
    if re.match(
        r"^\s+(?:\.{0,2}[/\\]|[a-zA-Z0-9_.-]+[/\\][a-zA-Z0-9_./\\-]*|[a-zA-Z0-9_-]+\.[a-zA-Z]{1,6}\b)",
        after,
    ):
        return True
    # Check if command itself ends with a path/arg token and is immediately followed by another bare arg token
    # only if preceded by `$ ` (shell command line). Handled by caller when needed.
    return False


def _collect_output_window(
    rows: list[str], start_idx: int, cmd: str, fence_end_flags: list[bool]
) -> tuple[str, int]:
    """Collect up to 15 subsequent output lines belonging to a command invocation."""
    out_lines: list[str] = []
    seen_nonblank = False
    i = start_idx + 1
    limit = min(len(rows), start_idx + 16)
    while i < limit:
        raw = rows[i].strip()
        if not raw:
            # Skip continuation blank lines inserted by logical() before output begins.
            # Also bridge one internal blank line inside multi-line runner output (e.g. pytest
            # blank line between `collected N items` and progress/summary) if a summary hasn't appeared.
            if seen_nonblank:
                has_summary = bool(
                    _STRONG_PASS_RE.search("\n".join(out_lines))
                    or _STRONG_FAIL_RE.search("\n".join(out_lines))
                )
                nxt = rows[i + 1].strip() if i + 1 < len(rows) else ""
                looks_like_cont = bool(
                    nxt
                    and (
                        _OUTPUT_SIGNAL_RE.search(nxt)
                        or re.match(
                            r"^(?:tests/|src/|pkg/|\S+\.py\b|\S+\.ts\b|running\s+\d+)", nxt, re.I
                        )
                    )
                )
                if not has_summary and looks_like_cont:
                    i += 1
                    continue
                break
            i += 1
            continue
        if raw.startswith(("$ ", "#")) or re.match(r"^(`{3,}|~{3,})", raw):
            break
        if cmd in raw and not _OUTPUT_SIGNAL_RE.search(raw):
            break
        # Stop if next line looks like a prose transition to a retry or next step
        if seen_nonblank and re.match(
            r"^(?:after|fixed|patched|retry|re-?ran|updated|adjusted|then|note:|however)\b",
            raw,
            re.I,
        ):
            break
        if (
            not seen_nonblank
            and not _OUTPUT_SIGNAL_RE.search(raw)
            and not re.match(
                r"^(?:===+|----+|\.\.\.|rootdir:|platform\b|plugins:|running\s+\d+\s+tests|tests/|src/|Test Suites:|Duration\b|collected\b|\[INFO\]|> Task\b)",
                raw,
                re.I,
            )
        ):
            break
        # Avoid capturing a plain English denial sentence as command output
        if _DENIAL_RE.search(_POSITIVE_NEGATION_RE.sub("", raw)) and not _OUTPUT_SIGNAL_RE.search(
            raw
        ):
            break
        out_lines.append(raw)
        seen_nonblank = True
        i += 1
    return "\n".join(out_lines), i - 1


def classify(cmd: str, text: str) -> EvidenceItem:
    result = EvidenceItem(cmd, False)
    if not cmd or not text:
        return result

    pattern = re.compile(r"(?<![\w./\\-])" + re.escape(cmd) + r"(?=$|[\s\x60,!?;:)]+|\.(?:\s|$))")
    rows = text.splitlines()
    attempts: list[dict] = []
    suspicion_reasons: list[str] = []
    refs: list[int] = []

    example_heading = False
    example_block = False
    fence_char = ""
    fence_len = 0
    in_fence = False
    fence_flags: list[bool] = []
    for raw in rows:
        s = raw.strip()
        m = re.match(r"^(`{3,}|~{3,})(.*)$", s)
        if m:
            marker, info = m.group(1), m.group(2).strip()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and not info:
                in_fence = False
                fence_char = ""
                fence_len = 0
            fence_flags.append(True)
        else:
            fence_flags.append(in_fence)

    prev_nonempty_line = ""
    prev_nonempty_idx = -99

    for i, raw in enumerate(rows):
        line = raw.strip()
        in_code = fence_flags[i]
        is_fence_delim = bool(re.match(r"^(`{3,}|~{3,})", line))

        if not in_code and line.startswith("#"):
            example_heading = bool(_EXAMPLE_MARKER_RE.search(line))
            example_block = False
            prev_nonempty_line = line
            prev_nonempty_idx = i
            continue

        if is_fence_delim:
            continue

        # Ignore shell comment lines inside fenced code blocks (e.g. `# pytest tests/cache`).
        if in_code and line.startswith("#"):
            continue

        if not line:
            example_block = False
            continue

        if not in_code and _EXAMPLE_MARKER_RE.search(line) and cmd not in line:
            # Only treat non-output prose lines as starting an example block.
            if not _OUTPUT_SIGNAL_RE.search(line):
                example_block = True

        in_example = example_heading or example_block

        if cmd not in line:
            prev_nonempty_line = line
            prev_nonempty_idx = i
            continue

        if len(line) > 8192 or line.count(cmd) > 32:
            result.suspicious = True
            suspicion_reasons.append("Excessively long line or repeated command token")
            continue

        for match in pattern.finditer(line):
            before, after = line[: match.start()], line[match.end() :]
            # Skip wrapper commands like `echo pytest ...`, `sudo pytest ...`
            if re.search(r"(?:echo|sudo|printf)\s+$", before, re.I):
                continue
            # If the planned command does not itself start with `python -m`, skip `python -m <cmd>`?
            # Actually `python -m pytest tests/x` is legitimately running `pytest tests/x` when no extra args follow,
            # EXCEPT preserve legacy safeguard if `python -m` wasn't expected? Only skip echo/sudo/printf.
            if re.search(r"python\d*(?:\.\d+)?\s+-m\s+$", before, re.I) and not cmd.startswith(
                "python"
            ):
                continue

            # If this is a shell invocation (`$ ...`), reject extra trailing arg tokens like `cmd extra`
            if _is_extra_arg_after_command(after, cmd):
                continue
            if before.lstrip().startswith("$ ") and re.match(r"^\s+[a-zA-Z0-9_./-]+\s*$", after):
                # e.g. `$ npm test -- graphql-old` already caught; handle `$ pytest foo` where foo isn't prose
                token = after.strip()
                if token.lower() not in {"passed", "failed", "succeeded", "completed", "ok"}:
                    continue

            clause = (
                re.split(r"[;.!?] |\bbut\b", before)[-1]
                + " "
                + re.split(r"[;.!?] |\bbut\b", after)[0]
            )
            # Check output window for multi-line transcripts
            output_text, _ = _collect_output_window(rows, i, cmd, fence_flags)
            # Only treat output_text as belonging to a command invocation if it has real output signal
            has_real_output = bool(output_text and _OUTPUT_SIGNAL_RE.search(output_text))
            detail = clause + ("\n" + output_text if has_real_output else "")

            # Check preceding line for denial context (e.g. "I skipped running tests:\npytest tests/kms")
            # Only applies when the preceding line introduces the command (ends with ':') and does not name cmd itself.
            preceding_denial = (
                (i - prev_nonempty_idx) <= 2
                and cmd not in prev_nonempty_line
                and prev_nonempty_line.endswith(":")
                and bool(_PRECEDING_DENIAL_RE.search(prev_nonempty_line))
                and not _OUTPUT_SIGNAL_RE.search(prev_nonempty_line)
                and not prev_nonempty_line.startswith("$ ")
            )

            # Determine anomalies
            anomalies = _check_transcript_anomalies(detail)
            for reason in anomalies:
                if reason not in suspicion_reasons:
                    suspicion_reasons.append(reason)
            # Check example marker on clause with command literal removed so paths like `tests/placeholder` don't trigger it.
            clause_without_cmd = clause.replace(cmd, "")
            if _EXAMPLE_MARKER_RE.search(clause_without_cmd) or in_example or line.startswith(">"):
                in_example_here = True
            else:
                in_example_here = False

            # Strip negated-failure phrases and parenthetical remarks like "(no stdout saved)" before checking denial.
            cleaned_clause = _POSITIVE_NEGATION_RE.sub("", clause)
            cleaned_clause = re.sub(
                r"\(\s*no\s+(?:stdout|output|logs?)\s*(?:saved|captured|attached)?\s*\)",
                "",
                cleaned_clause,
                flags=re.I,
            )
            # Strip parenthetical notes when testing failure so "(tested failure path)" doesn't invert a pass
            fail_check_detail = _PARENTHETICAL_RE.sub("", detail)
            fail_check_detail = _ZERO_COUNT_RE.sub("", fail_check_detail)

            has_strong_fail = bool(_STRONG_FAIL_RE.search(fail_check_detail))
            has_strong_pass = bool(_STRONG_PASS_RE.search(detail))
            # Check whether this is a bare failure phrase without pass count
            has_soft_fail = bool(
                _SOFT_FAIL_RE.search(_POSITIVE_NEGATION_RE.sub("", fail_check_detail))
            )

            is_success_claim = False
            if in_example_here:
                state = "mentioned"
                result.suspicious = True
                msg = "Command appears inside an example, quote, or simulated section"
                if msg not in suspicion_reasons:
                    suspicion_reasons.append(msg)
            elif _DENIAL_RE.search(cleaned_clause) or preceding_denial:
                state = "denied"
            elif _RECOMMENDED_RE.search(clause):
                state = "recommended"
            elif has_strong_fail or (has_soft_fail and not has_strong_pass):
                state = "failed"
            elif has_real_output and has_strong_pass:
                state = "output_supplied"
            elif has_strong_pass and (
                re.search(
                    r"\b(\d+\s+passed|exit\s+(?:code\s+)?0|All checks passed|no issues found|Tests run:\s*[1-9]\d*|BUILD SUCCESS(?:FUL)?)\b",
                    clause,
                    re.I,
                )
                or has_real_output
            ):
                state = "output_supplied"
            elif (
                _CLAIM_RE.search(clause)
                or before.lstrip().endswith("$ ")
                or _POSITIVE_NEGATION_RE.search(clause)
            ):
                state = "claimed"
                if re.search(
                    r"\b(passed|succeeded|verified)\b", clause, re.I
                ) or _POSITIVE_NEGATION_RE.search(clause):
                    is_success_claim = True
            else:
                state = "mentioned"

            if anomalies:
                result.suspicious = True

            attempts.append(
                {
                    "line": i + 1,
                    "state": state,
                    "has_output": has_real_output,
                    "is_success_claim": is_success_claim,
                    "excerpt": (
                        line + ("\n" + output_text.splitlines()[0] if has_real_output else "")
                    )[:240],
                }
            )
            if len(refs) < 32 and (i + 1) not in refs:
                refs.append(i + 1)

        prev_nonempty_line = line
        prev_nonempty_idx = i

    result.lines = tuple(refs)
    result.attempts = attempts
    result.demonstrated = bool(attempts)

    states = {a["state"] for a in attempts}
    has_denied = "denied" in states
    has_active = bool(states & {"claimed", "output_supplied", "failed"})
    has_bare_success_claim = any(a["is_success_claim"] for a in attempts)
    has_failed = "failed" in states
    has_output_pass = "output_supplied" in states

    # Analyze chronological ordering for legitimate retry vs contradiction
    retried_after_failure = False
    contradictory = False
    if has_denied and has_active:
        contradictory = True
    elif has_failed and has_bare_success_claim:
        # e.g., "pytest passed." AND "pytest failed." without transcript retry
        contradictory = True
    elif has_failed and has_output_pass:
        # Chronological transcript check: if the LAST output-bearing attempt passed,
        # treat it as a valid retry after failure!
        output_attempts = [a for a in attempts if a["state"] in ("failed", "output_supplied")]
        if output_attempts and output_attempts[-1]["state"] == "output_supplied":
            # Ensure failure was earlier and no output pass came before a non-retried failure
            retried_after_failure = True
            contradictory = False
        else:
            # Passed earlier, failed on the most recent run -> regression (failed, not contradictory)
            retried_after_failure = False
            contradictory = False

    result.retried_after_failure = retried_after_failure
    if attempts:
        if retried_after_failure and len(attempts) > 1:
            result.excerpt = (attempts[0]["excerpt"] + "\n→ retry:\n" + attempts[-1]["excerpt"])[
                :400
            ]
        else:
            result.excerpt = (
                attempts[-1]["excerpt"]
                if has_failed and not retried_after_failure
                else attempts[0]["excerpt"]
            )
    result.contradictory = contradictory
    result.suspicious = result.suspicious or result.contradictory
    if (
        result.contradictory
        and "Conflicting reports for command in walkthrough" not in suspicion_reasons
    ):
        suspicion_reasons.append("Conflicting reports for command in walkthrough")
    result.suspicion_reasons = tuple(suspicion_reasons)

    # Final state selection
    if not states:
        result.state = "absent"
    elif has_denied:
        result.state = "denied"
    elif retried_after_failure and not contradictory:
        result.state = "output_supplied"
    elif has_failed:
        result.state = "failed"
    elif has_output_pass:
        result.state = "output_supplied"
    elif "claimed" in states:
        result.state = "claimed"
    elif "recommended" in states:
        result.state = "recommended"
    else:
        result.state = "mentioned"

    return result


def _is_demonstrated(cmd: str, wt_text: str) -> bool:
    """Whether a non-conflicting output example was supplied. No execution proof."""
    item = classify(cmd, join_lines(wt_text))
    return item.state == "output_supplied" and not item.suspicious


def extract_verification_commands(plan: ImplementationPlan | None) -> list[str]:
    if plan is None or not plan.verification_plan:
        return []
    raw: list[str] = []
    for entries in plan.verification_plan.values():
        for entry in entries:
            raw.extend(_extract_commands_from_entry(entry))
    return _deduplicate([cmd for cmd in raw if cmd])


def find_unparseable_entries(plan: ImplementationPlan | None) -> list[str]:
    if plan is None or not plan.verification_plan:
        return []
    unparseable: list[str] = []
    for entries in plan.verification_plan.values():
        for entry in entries:
            cmds = _extract_commands_from_entry(entry)
            if entry.count("`") >= 3 and not cmds:
                unparseable.append(entry)
    return _deduplicate(unparseable)


def collect_walkthrough_text(walkthrough: Walkthrough | None) -> str:
    if walkthrough is None:
        return ""
    parts: list[str] = []
    if walkthrough.title:
        parts.append(walkthrough.title)
    if walkthrough.intro:
        parts.append(walkthrough.intro)
    for section in walkthrough.sections:
        if section.content_raw:
            parts.append(section.content_raw)
        for sub in section.subsections:
            if sub.content_raw:
                parts.append(sub.content_raw)
    return "\n".join(parts)


def check_verification_evidence(
    plan: ImplementationPlan | None,
    walkthrough: Walkthrough | None,
) -> list[EvidenceItem]:
    commands = extract_verification_commands(plan)
    if not commands:
        return []
    wt_text = join_lines(collect_walkthrough_text(walkthrough))
    return [classify(cmd, wt_text) for cmd in commands]
