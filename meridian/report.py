"""One report model and content order for all formats."""

import dataclasses
import html
import json
import re
import shutil
import textwrap
from collections import Counter

from meridian.review.inspection import NAMES, Finding, Inspection


@dataclasses.dataclass
class Report:
    inspection: Inspection
    verdict: str
    summary: str
    issues: list[Finding]
    severity: str
    metrics: dict
    limitations: str = "Text cannot verify execution or implementation. Links use IDs or literal wording. Human review required offline."
    follow_up: str = "Inspect the diff and independent CI results for the exact commit. Resolve discrepancies before approval."

    def data(self):
        result = dataclasses.asdict(self.inspection)
        result.update(
            verdict=self.verdict,
            summary=self.summary,
            issues=[dataclasses.asdict(i) for i in self.issues],
            severity=self.severity,
            metrics=self.metrics,
            execution_verified=False,
            limitations=self.limitations,
            follow_up=self.follow_up,
            command_mentions=[
                dict(command=e.command, mentioned=e.demonstrated) for e in self.inspection.evidence
            ],
        )
        for entry in result["evidence"]:
            del entry["demonstrated"]
        return result

    def sections(self):
        a = self.inspection
        yield "Summary", [self.summary]
        yield (
            "Artifacts",
            [
                f"{n}: "
                + ("MISSING" if n in a.missing_or_unreadable else "FOUND")
                + " "
                + a.fingerprints.get(n, "")
                for n in NAMES
            ],
        )
        yield "Checklist", ["  /  ".join(f"{v} {k.replace('_', ' ')}" for k, v in a.tasks.items())]
        yield (
            "Severity distribution",
            ["  /  ".join(f"{k} {v}" for k, v in self.metrics["distribution"].items())],
        )
        for title, levels in (
            ("Blocking issues", ("critical", "moderate")),
            ("Observations", ("minor",)),
        ):
            yield (
                title,
                [
                    f"[{i.severity.upper()}] {i.text} · {i.source} / {i.reference} · {i.action}"
                    for i in self.issues
                    if i.severity in levels
                ],
            )

        def _req_label(r):
            rid = getattr(r, "id", "") or ""
            if rid and not r.text.upper().startswith(rid.upper()):
                return f"{rid} {r.text}"
            return r.text

        yield (
            "Requirement coverage",
            [
                f"{r.status} · {_req_label(r)} · plan {r.plan} / task {r.task or '—'} / walkthrough {r.walkthrough or '—'}"
                + (f" · match {r.match_method}" if getattr(r, "match_method", "") else "")
                for r in a.requirements
            ],
        )
        yield (
            "Verification evidence",
            [
                f"{e.state} · {e.command} · walkthrough lines {', '.join(map(str, e.lines)) or '—'}"
                + (" · retried after failure" if getattr(e, "retried_after_failure", False) else "")
                + (" · inspect transcript" if e.suspicious else "")
                for e in a.evidence
            ],
        )
        if getattr(a, "imported_reports", None):
            yield (
                "Imported test reports",
                [
                    f"{rep['source_name']} (unauthenticated): {rep['passed']} passed, {rep['failures']} failed, {rep['errors']} errors, {rep['skipped']} skipped · sha256 {rep['sha256'][:12]}"
                    for rep in a.imported_reports
                ],
            )
        yield "Contradictions", a.contradictions
        yield "Follow-up", [self.follow_up]
        yield "Limitations", [self.limitations]
        yield (
            "Diagnostics",
            a.diagnostics + [f"{k} = {v}" for k, v in self.metrics.items() if k != "distribution"],
        )


def build(inspection, verdict=None):
    issues = (
        inspection.issues
        if verdict is None
        else [Finding(i.text, i.severity, i.reference, i.action, i.source) for i in verdict.issues]
    )
    counts = Counter(i.severity for i in issues)
    metrics = dict(
        digest=inspection.digest,
        distribution={k: counts[k] for k in ("critical", "moderate", "minor")},
        linked=sum(r.status == "linked" for r in inspection.requirements),
        requirements=len(inspection.requirements),
    )
    if verdict:
        metrics.update(verdict.metrics)
        return Report(
            inspection, verdict.status, verdict.summary, issues, verdict.overall_severity, metrics
        )
    return Report(
        inspection,
        "REVIEW_REQUIRED",
        f"{counts['critical']} blockers. {metrics['linked']} of {metrics['requirements']} requirements linked. Inspect the artifacts before accepting changes.",
        issues,
        next((k for k in metrics["distribution"] if counts[k]), "none"),
        metrics,
    )


def clean(value):
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", str(value))


STYLE = """<style>
:root{color-scheme:light dark;--ink:#172c44;--paper:#fff;--line:#d7e1eb;--blue:#1453a3;--soft:#edf4fb;--warn:#a03820}
@media(prefers-color-scheme:dark){:root{--ink:#e0eaf6;--paper:#152334;--line:#384b60;--blue:#91caff;--soft:#1b3046;--warn:#ffae96}}
*{box-sizing:border-box}body{margin:auto;max-width:1240px;padding:clamp(16px,4vw,56px);background:var(--paper);color:var(--ink);font:16px/1.55 'Segoe UI',system-ui,sans-serif;overflow-wrap:anywhere}
h1{font-size:clamp(24px,4vw,36px);letter-spacing:-.035em;margin:.4em 0}
h2{font-size:19px;margin:1.6em 0 .45em}h3{font-size:16px;color:var(--blue)}
p,summary,td,th{padding:9px 0;margin:0;border-bottom:1px solid var(--line)}
summary{cursor:pointer;color:var(--blue);font-weight:600}
strong{color:var(--warn)}input{width:100%;border:1px solid var(--line);border-radius:6px;padding:10px;font:inherit}
table{border-collapse:collapse;width:100%;text-align:left;table-layout:fixed}td,th{padding-right:8px;vertical-align:top}
th:first-child{width:40%}small{display:block;font-size:13px}
article{min-width:0}aside{background:var(--soft);padding:18px;border-radius:12px}
aside{align-self:start;position:sticky;top:12px;max-height:94vh;overflow:auto}main{display:grid;grid-template-columns:260px minmax(0,1fr);gap:36px}
button{color:inherit;background:none;font:inherit;cursor:pointer;border:0;padding:12px 4px;text-align:left;width:100%;border-bottom:1px solid var(--line)}
button[aria-current=true]{color:var(--blue);font-weight:700;border-left:4px solid;padding-left:10px}
:focus-visible{outline:3px solid var(--blue)}
@media(max-width:760px){main{display:block}aside{position:static;max-height:240px;overflow:auto}table{font-size:13px}}
</style>"""
HEAD = (
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Meridian · Artifact review</title>'
    + STYLE
    + "<body>"
)


def fragment(report):
    a = report.inspection

    def esc(v):
        return html.escape(clean(v))

    parts = [
        f"<h1>{esc(a.conversation_id)}</h1><strong>{esc(report.verdict.replace('_', ' ').title())}</strong>"
    ]
    for name, lines in report.sections():
        if name == "Summary":
            parts.append(f"<p>{esc(lines[0])}</p>")
            continue
        if name in ("Checklist", "Severity distribution"):
            parts.append(f"<p><b>{name}</b>　{esc(lines[0])}</p>")
            continue
        if name in ("Artifacts", "Diagnostics"):
            parts.append(f"<details><summary>{name}</summary>")
        else:
            parts.append(f"<h2>{name}</h2>")
        if name == "Requirement coverage" and lines:
            parts.append(
                "<table><tr><th>Requirement</th><th>Task</th><th>Claim</th><th>Link</th></tr>"
            )
            for r in a.requirements:
                parts.append(
                    f"<tr><td>{esc(r.text)}<small>Plan L{esc(r.plan)}</small></td><td>{esc(r.task or '—')}</td><td>{esc(r.walkthrough or '—')}</td><td>{esc(r.status)}</td></tr>"
                )
            parts.append("</table>")
        else:
            for line in lines or ["None recorded"]:
                if name in ("Blocking issues", "Observations") and " · " in line:
                    title, body = line.split(" · ", 1)
                    parts.append(
                        f"<details><summary>{esc(title)}</summary><p>{esc(body)}</p></details>"
                    )
                else:
                    parts.append(f"<p>{esc(line)}</p>")
        if name in ("Artifacts", "Diagnostics"):
            parts.append("</details>")
    return "".join(parts)


def render(report, fmt):
    if fmt == "json":
        return json.dumps(report.data(), indent=2)
    if fmt == "html":
        return HEAD + fragment(report) + "</body></html>"
    md = fmt == "markdown"
    width = max(20, shutil.get_terminal_size().columns - 2)

    def row(line):
        return (
            "    " + clean(line)
            if md
            else textwrap.fill(clean(line), width, subsequent_indent="  ")
        )

    lines = (
        []
        if fmt == "terminal"
        else [
            ("# Meridian\n\n" if md else "")
            + row(
                report.verdict.upper().replace("_", " ") + " / " + report.inspection.conversation_id
            )
        ]
    )
    for title, items in report.sections():
        lines.append(("\n## " + title + "\n") if md else "\n" + title)
        for item in items or ["None recorded"]:
            if fmt == "terminal" and title in ("Blocking issues", "Observations"):
                for label, icon in (("CRITICAL", "🔴"), ("MODERATE", "🟡"), ("MINOR", "🟢")):
                    item = item.replace(f"[{label}]", f"[{icon} {label}]", 1)
            lines.append(row(item))
    return "\n".join(lines)
