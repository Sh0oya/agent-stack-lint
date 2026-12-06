"""Text, JSON and Markdown reports. Findings never contain secret values."""

from __future__ import annotations

import json
import textwrap

from . import __version__
from .lint import Report
from .model import ERROR, INFO, WARNING

MARKER = "<!-- agent-stack-lint -->"
NOTHING = "Nothing to lint: no Claude Code, Cursor or Codex configuration found."


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def summary(report: Report) -> str:
    counts = report.counts
    return f"{_plural(counts[ERROR], 'error')}, {_plural(counts[WARNING], 'warning')}, {counts[INFO]} info"


def _scope_label(report: Report) -> str:
    ws = report.workspace
    if ws.home is None:
        return "repository files only"
    return "repository + user files"


def render_text(report: Report) -> str:
    ws = report.workspace
    if report.nothing_to_lint:
        return f"agent-stack-lint: {NOTHING}\n"
    lines = [f"agent-stack-lint: {_plural(len(ws.scanned), 'file')} scanned ({_scope_label(report)})", ""]
    if not report.findings:
        lines.append("No issues found.")
        return "\n".join(lines) + "\n"
    width = max(len(f.id) for f in report.findings)
    for finding in report.findings:
        lines.append(f"{finding.severity:<7}  {finding.id:<{width}}  {finding.location}")
        indent = " " * (9 + width + 2)
        lines.extend(textwrap.wrap(finding.message, 100, initial_indent=indent, subsequent_indent=indent))
        if finding.hint:
            lines.extend(
                textwrap.wrap(finding.hint, 100, initial_indent=indent + "-> ", subsequent_indent=indent + "   ")
            )
    lines += ["", f"Result: {summary(report)}"]
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    ws = report.workspace
    payload = {
        "tool": "agent-stack-lint",
        "version": __version__,
        "userFilesScanned": ws.home is not None,
        "scanned": ws.scanned,
        "summary": report.counts,
        "findings": [f.as_dict() for f in report.findings],
    }
    return json.dumps(payload, indent=2) + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Report) -> str:
    ws = report.workspace
    icons = {ERROR: "🔴 error", WARNING: "🟡 warning", INFO: "🔵 info"}
    out = [MARKER, "### agent-stack-lint", ""]
    if report.nothing_to_lint:
        out += [NOTHING, ""]
        return "\n".join(out) + "\n"
    counts = report.counts
    if not report.findings:
        out.append(f"✅ No issues found in {_plural(len(ws.scanned), 'file')}.")
    else:
        status = "❌" if counts[ERROR] else ("⚠️" if counts[WARNING] else "ℹ️")
        out.append(f"{status} **{summary(report)}** in {_plural(len(ws.scanned), 'file')} ({_scope_label(report)}).")
        out += ["", "| Severity | Rule | Location | Finding |", "| --- | --- | --- | --- |"]
        for finding in report.findings:
            text = _cell(finding.message)
            if finding.hint:
                text += f"<br>*{_cell(finding.hint)}*"
            out.append(f"| {icons[finding.severity]} | `{finding.id}` | `{_cell(finding.location)}` | {text} |")
    out += [
        "",
        "<details><summary>Files scanned</summary>",
        "",
        *[f"- `{name}`" for name in ws.scanned],
        "",
        "</details>",
        "",
        "<sub>Read-only report: no file was changed. Unused-skill and contradiction checks are heuristics; "
        "read the context before deleting anything.</sub>",
    ]
    return "\n".join(out) + "\n"
