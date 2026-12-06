"""Run every check on a repository. Read-only: nothing here writes to disk."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from . import check_contradictions, check_mcp, check_paths, check_secrets, check_skills
from .loader import load_workspace
from .model import ERROR, INFO, SEVERITY_ORDER, WARNING, Finding, Workspace

CHECKS = (check_mcp.run, check_secrets.run, check_paths.run, check_skills.run, check_contradictions.run)


@dataclass
class Report:
    workspace: Workspace
    findings: list[Finding]

    @property
    def counts(self) -> dict[str, int]:
        return {sev: sum(f.severity == sev for f in self.findings) for sev in (ERROR, WARNING, INFO)}

    @property
    def nothing_to_lint(self) -> bool:
        return not self.workspace.scanned and not self.findings

    def exit_code(self, fail_on: str = ERROR) -> int:
        counts = self.counts
        if fail_on == "never":
            return 0
        if fail_on == WARNING:
            return 1 if counts[ERROR] or counts[WARNING] else 0
        return 1 if counts[ERROR] else 0


def _outside_repo(display: str) -> bool:
    return display.startswith("~/") or Path(display).is_absolute()


def lint(
    root: Path,
    home: Path | None = None,
    excludes: list[str] | None = None,
    honour_env_homes: bool = False,
) -> Report:
    workspace = load_workspace(root, home, excludes, honour_env_homes)
    findings = list(workspace.findings)
    for check in CHECKS:
        findings.extend(check(workspace))
    # User-level files never fail a repository check: the same run in CI would not see them.
    findings = [replace(f, severity=WARNING) if f.severity == ERROR and _outside_repo(f.file) else f for f in findings]
    unique = list(dict.fromkeys(findings))
    unique.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.file, f.line or 0, f.id, f.message))
    return Report(workspace, unique)
