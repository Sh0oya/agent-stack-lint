"""Data shared by the loader, the checks and the reports."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ERROR, WARNING, INFO = "error", "warning", "info"
SEVERITY_ORDER = {ERROR: 0, WARNING: 1, INFO: 2}

# Which agent reads a file. "shared" = read by more than one tool (AGENTS.md).
CLAUDE, CURSOR, CODEX, SHARED = "Claude Code", "Cursor", "Codex", "shared"
PROJECT, USER = "project", "user"


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str
    file: str
    message: str
    hint: str = ""
    line: int | None = None

    @property
    def location(self) -> str:
        return f"{self.file}:{self.line}" if self.line else self.file

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "severity": self.severity,
            "file": self.file,
            "line": self.line,
            "message": self.message,
            "hint": self.hint,
        }


@dataclass
class McpServer:
    name: str
    file: McpFile
    line: int | None
    command: str | None = None
    args: list[str] = field(default_factory=list)
    url: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None

    @property
    def kind(self) -> str:
        if self.command:
            return "stdio"
        if self.url:
            return "http"
        return "unknown"


@dataclass
class McpFile:
    path: Path
    display: str
    agent: str
    scope: str
    servers: list[McpServer] = field(default_factory=list)
    parsed: bool = False


@dataclass
class Doc:
    """A Markdown file an agent reads (instructions, rules, skills, agents, commands)."""

    path: Path
    display: str
    kind: str  # claude-md | agents-md | rule | agent | command | skill | skill-file | user-claude-md | codex-global
    scope: str
    agent: str
    text: str
    frontmatter: dict[str, object] = field(default_factory=dict)
    body_line: int = 1  # first line after the frontmatter
    owner: str | None = None  # skill name for skill files

    @property
    def directory(self) -> Path:
        return self.path.parent


@dataclass
class Skill:
    name: str
    directory: Path
    display: str
    scope: str
    doc: Doc | None = None
    aliases: set[str] = field(default_factory=set)


@dataclass
class SettingsFile:
    path: Path
    display: str
    scope: str
    data: dict
    text: str = ""

    def line_of(self, needle: str) -> int | None:
        index = self.text.find(needle) if needle else -1
        return self.text.count("\n", 0, index) + 1 if index >= 0 else None


@dataclass
class Workspace:
    root: Path
    home: Path | None
    claude_home: Path | None = None
    codex_home: Path | None = None
    scanned: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    mcp_files: list[McpFile] = field(default_factory=list)
    docs: list[Doc] = field(default_factory=list)
    skills: dict[str, Skill] = field(default_factory=dict)
    user_skills: dict[str, Skill] = field(default_factory=dict)
    agents: dict[str, Doc] = field(default_factory=dict)
    user_agents: dict[str, Doc] = field(default_factory=dict)
    settings: list[SettingsFile] = field(default_factory=list)
    gitignore: list[str] = field(default_factory=list)

    def display(self, path: Path) -> str:
        # abspath, not resolve(): keep the path the agent uses, even through a symlink.
        absolute = Path(os.path.abspath(path))
        try:
            return absolute.relative_to(self.root).as_posix()
        except ValueError:
            pass
        if self.home is not None:
            try:
                return "~/" + absolute.relative_to(Path(os.path.abspath(self.home))).as_posix()
            except ValueError:
                pass
        return absolute.as_posix()

    @property
    def servers(self) -> list[McpServer]:
        return [s for f in self.mcp_files for s in f.servers]
