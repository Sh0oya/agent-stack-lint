"""Stale paths: files, scripts, skills, agents and MCP servers that are referenced but missing."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .model import ERROR, INFO, PROJECT, WARNING, Doc, Finding, McpServer, SettingsFile, Workspace
from .paths import case_mismatch, gitignored, looks_like_relative_command, looks_like_script, normalize, resolve

INSTRUCTION_KINDS = {"claude-md", "agents-md", "rule", "user-claude-md", "codex-global"}
CLAUDE_MD_KINDS = {"claude-md", "user-claude-md"}
BUILTIN_AGENTS = {"general-purpose", "explore", "plan", "statusline-setup", "claude-code-guide", "output-style-setup"}
_CONFIG_PREFIXES = (".claude/", ".cursor/", ".codex/")
_FENCE = re.compile(r"^\s*(```|~~~)")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^\"'\n]*[\"'])?\s*\)")
_REF_LINK = re.compile(r"^\s{0,3}\[[^\]\n]+\]:\s*<?(\S+?)>?(?:\s+[\"'(].*)?$")
_IMPORT = re.compile(r"(?:^|(?<=[\s(]))@((?:~|\.{1,2})?/?[A-Za-z0-9_.~/\\-]+)")
_SKILL_REF = [
    re.compile(r"`/?([A-Za-z0-9][\w.:-]*)`\s+skill\b", re.I),
    re.compile(r"\bskill\s+(?:named\s+|called\s+)?`/?([A-Za-z0-9][\w.:-]*)`", re.I),
]
_AGENT_REF = [
    re.compile(r"`@?([A-Za-z0-9][\w.:-]*)`\s+(?:sub-?)?agent\b", re.I),
    re.compile(r"\b(?:sub-?)?agent\s+(?:named\s+|called\s+)?`@?([A-Za-z0-9][\w.:-]*)`", re.I),
]
_DOC_EXT = re.compile(r"\.[A-Za-z0-9]{1,6}$")
_RUNNABLE = (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".zsh", ".ps1", ".cmd", ".bat", ".rb", ".php", ".pl")
_USER_CHECKABLE = ("~/", "$HOME", "${HOME}", "$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}")


@dataclass(frozen=True)
class _Ref:
    """Where a path is referenced, and how a finding describes it."""

    display: str
    line: int | None
    what: str
    hint: str = ""


def _handlers(data: dict) -> list[tuple[str, dict]]:
    """(label, handler) for every hook command and the status line of a settings file."""
    handlers: list[tuple[str, dict]] = []
    hooks = data.get("hooks")
    for event, groups in hooks.items() if isinstance(hooks, dict) else []:
        for group in groups if isinstance(groups, list) else []:
            entries = group.get("hooks", []) if isinstance(group, dict) else []
            handlers.extend((f"{event} hook", entry) for entry in entries if isinstance(entry, dict))
    status = data.get("statusLine")
    if isinstance(status, dict):
        handlers.append(("status line", status))
    return handlers


def _text_lines(doc: Doc) -> list[tuple[int, str]]:
    """(line number, text) outside frontmatter and fenced code blocks."""
    result: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(doc.text.split("\n"), start=1):
        if number < doc.body_line:
            continue
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            result.append((number, line))
    return result


class _Checker:
    def __init__(self, ws: Workspace) -> None:
        self.ws = ws
        self.findings: list[Finding] = []
        self.seen: set[tuple[str, int | None, str]] = set()

    def missing(self, target: Path, ref: _Ref, severity: str = ERROR, rule: str = "stale-path") -> bool:
        """Record a finding when target is missing (or differs only by case). Returns True if reported."""
        if target.exists():
            actual = case_mismatch(target, self.ws.root)
            if actual:
                self._add(
                    Finding(
                        "path-case-mismatch",
                        ERROR,
                        ref.display,
                        f"{ref.what} differs in case from the file on disk (`{actual}`); it works on Windows and "
                        "macOS but breaks on Linux (CI runners)",
                        "Use the exact spelling.",
                        ref.line,
                    )
                )
            return False
        if gitignored(target, self.ws.root, self.ws.gitignore):
            self._add(
                Finding(
                    "stale-path",
                    INFO,
                    ref.display,
                    f"{ref.what} does not exist here, and it is git-ignored (generated or build output?)",
                    "Make sure it is created before the agent needs it.",
                    ref.line,
                )
            )
            return True
        self._add(Finding(rule, severity, ref.display, f"{ref.what} does not exist", ref.hint, ref.line))
        return True

    def _add(self, finding: Finding) -> None:
        key = (finding.file, finding.line, finding.message)
        if key not in self.seen:
            self.seen.add(key)
            self.findings.append(finding)

    def mcp_server(self, server: McpServer) -> None:
        if server.file.scope != PROJECT or not server.command:
            return
        root, home, display = self.ws.root, self.ws.home, server.file.display
        base = root
        if server.cwd:
            cwd = resolve(server.cwd, root, root, home)
            if cwd is not None:
                where = f"server `{server.name}`: working directory `{server.cwd}`"
                if self.missing(cwd, _Ref(display, server.line, where, "Fix `cwd` or create the directory.")):
                    return
                base = cwd
        if looks_like_relative_command(server.command):
            target = resolve(server.command, base, root, home)
            if target is not None:
                where = f"server `{server.name}`: command `{server.command}`"
                self.missing(target, _Ref(display, server.line, where, "Fix the path, or the server cannot start."))
        skip_next = False
        for arg in server.args:
            if skip_next:
                skip_next = False
                continue
            if arg in ("-m", "--from", "-c", "-e", "--eval", "--with", "-p", "--package"):
                skip_next = True
                continue
            if not looks_like_script(arg):
                continue
            target = resolve(arg, base, root, home)
            if target is not None:
                hint = "Fix the path in the server's `args`, or the server cannot start."
                self.missing(target, _Ref(display, server.line, f"server `{server.name}`: script `{arg}`", hint))

    def _command_paths(self, command: str) -> list[str]:
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            tokens = command.split()
        out = []
        for index, token in enumerate(tokens):
            norm = normalize(token)
            if not norm or norm.startswith("-") or "://" in norm:
                continue
            explicit = norm.startswith(("../", ".claude/", "$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}", "~/"))
            explicit = explicit or token.startswith(("./", ".\\"))
            runnable = "/" in norm and norm.lower().endswith(_RUNNABLE)
            first = index == 0 and "/" in norm and not norm.startswith("/")
            if explicit or runnable or first:
                out.append(token)
        return out

    def _handler_paths(self, handler: dict, command: str) -> list[str]:
        args = handler.get("args")
        if not isinstance(args, list):
            return self._command_paths(command)
        # Exec form: command is the program, args are passed as-is.
        norm = normalize(command)
        program = [command] if "/" in norm and not norm.startswith("/") else []
        return program + [str(a) for a in args if looks_like_script(str(a)) or str(a).startswith(".claude/")]

    def settings(self, settings: SettingsFile) -> None:
        user_scope = settings.scope != PROJECT
        hint = "Fix the path in the hook command, or the hook fails every time it runs."
        for label, handler in _handlers(settings.data):
            command = handler.get("command")
            if not isinstance(command, str) or not command.strip():
                continue
            for token in self._handler_paths(handler, command):
                norm = normalize(token)
                if user_scope and not norm.startswith(_USER_CHECKABLE):
                    continue  # relative to whichever project is open: cannot be checked from here
                target = resolve(token, self.ws.root, self.ws.root, self.ws.home)
                if target is not None:
                    line = settings.line_of(norm.rsplit("/", 1)[-1])
                    self.missing(target, _Ref(settings.display, line, f"{label}: `{norm}`", hint))
        if settings.scope == PROJECT:
            self._mcp_lists(settings)

    def _mcp_lists(self, settings: SettingsFile) -> None:
        project_mcp = next((f for f in self.ws.mcp_files if f.display == ".mcp.json"), None)
        if project_mcp is not None and not project_mcp.parsed:
            return
        defined = {s.name for s in project_mcp.servers} if project_mcp else set()
        for key in ("enabledMcpjsonServers", "disabledMcpjsonServers"):
            names = settings.data.get(key)
            if not isinstance(names, list):
                continue
            for name in names:
                if str(name) not in defined:
                    where = ".mcp.json" if project_mcp else "a .mcp.json file (there is none)"
                    self._add(
                        Finding(
                            "stale-mcp-reference",
                            WARNING,
                            settings.display,
                            f"`{key}` lists `{name}`, which is not defined in {where}",
                            "Remove the entry, or restore the server in .mcp.json.",
                            settings.line_of(f'"{name}"'),
                        )
                    )

    def doc(self, doc: Doc) -> None:
        root, home = self.ws.root, self.ws.home
        for number, line in _text_lines(doc):
            without_code = _CODE_SPAN.sub(" ", line)
            for match in _LINK.finditer(without_code):
                self._link(doc, number, match.group(1))
            ref = _REF_LINK.match(without_code)
            if ref:
                self._link(doc, number, ref.group(1))
            if doc.kind in CLAUDE_MD_KINDS:
                for match in _IMPORT.finditer(without_code):
                    token = match.group(1).rstrip(".,;:!?)")
                    norm = normalize(token)
                    if not (_DOC_EXT.search(norm) or norm.startswith(("../", "~/", "/"))):
                        continue  # @scope/package or a handle, not an import
                    target = resolve(token, doc.directory, root, home)
                    if target is not None:
                        hint = "Fix the path or remove the import; Claude Code skips imports it cannot find."
                        self.missing(target, _Ref(doc.display, number, f"`@{token}` (imported with @)", hint))
            if doc.kind in INSTRUCTION_KINDS and doc.scope == PROJECT:
                for match in _CODE_SPAN.finditer(line):
                    self._mention(doc, number, match.group(1).strip())
            self._names(doc, number, line)
        if doc.kind == "agent":
            self._agent_frontmatter(doc)

    def _link(self, doc: Doc, number: int, target_text: str) -> None:
        lowered = target_text.lower()
        if lowered.startswith(("http:", "https:", "mailto:", "tel:", "data:", "#", "ftp:")) or "://" in lowered:
            return
        target_text = unquote(target_text.split("#", 1)[0].split("?", 1)[0])
        if not target_text or any(c in target_text for c in "{}<>$"):
            return
        base = doc.directory
        if target_text.startswith("/"):
            target_text, base = target_text.lstrip("/"), self.ws.root
        target = resolve(target_text, base, self.ws.root, self.ws.home)
        if target is not None:
            ref = _Ref(doc.display, number, f"link target `{target_text}`", "Fix or remove the link.")
            self.missing(target, ref)

    def _mention(self, doc: Doc, number: int, token: str) -> None:
        norm = normalize(token)
        if (
            not norm
            or " " in norm
            or "/" not in norm
            or "://" in norm
            or norm.startswith(("-", "@", "~", "$", "/"))
            or any(c in norm for c in "*?{}<>[]|$%:=")
        ):
            return
        if not (_DOC_EXT.search(norm) or norm.endswith("/")):
            return
        config_path = norm.startswith(_CONFIG_PREFIXES)
        first = norm.split("/", 1)[0]
        if not config_path and not (self.ws.root / first).exists() and not (doc.directory / first).exists():
            return  # probably an example path, not a reference to this repository
        target_root = self.ws.root / norm
        if target_root.exists() or (doc.directory / norm).exists():
            existing = target_root if target_root.exists() else doc.directory / norm
            self.missing(existing, _Ref(doc.display, number, f"`{norm}`"))
            return
        hint = "Update the instructions if the file moved or was removed." + (
            "" if config_path else " This is a heuristic on code spans: ignore it if the path is an example."
        )
        self.missing(
            target_root,
            _Ref(doc.display, number, f"`{norm}` (mentioned in the instructions)", hint),
            severity=ERROR if config_path else WARNING,
            rule="stale-path" if config_path else "stale-path-mention",
        )

    def _known_skill(self, name: str) -> bool:
        lowered = name.lower()
        for skills in (self.ws.skills, self.ws.user_skills):
            for skill in skills.values():
                if lowered == skill.name.lower() or lowered in {a.lower() for a in skill.aliases}:
                    return True
        return False

    def _unknown_note(self) -> str:
        if self.ws.home is None:
            return "it may come from a plugin or from your user directory, which is not scanned here"
        return "it may come from a plugin"

    def _names(self, doc: Doc, number: int, line: str) -> None:
        for pattern in _SKILL_REF:
            for match in pattern.finditer(line):
                name = match.group(1)
                if ":" in name or self._known_skill(name) or (doc.owner and doc.owner.lower() == name.lower()):
                    continue
                self._add(
                    Finding(
                        "unknown-skill-reference",
                        WARNING,
                        doc.display,
                        f"refers to the `{name}` skill, but there is no `.claude/skills/{name}/SKILL.md`; "
                        f"{self._unknown_note()}",
                        "Fix the name, or restore the skill if it was removed.",
                        number,
                    )
                )
        for pattern in _AGENT_REF:
            for match in pattern.finditer(line):
                name = match.group(1)
                lowered = name.lower()
                if ":" in name or lowered in BUILTIN_AGENTS:
                    continue
                known = {k.lower() for k in self.ws.agents} | {k.lower() for k in self.ws.user_agents}
                if lowered in known:
                    continue
                self._add(
                    Finding(
                        "unknown-agent-reference",
                        WARNING,
                        doc.display,
                        f"refers to the `{name}` agent, but there is no `.claude/agents/{name}.md`; "
                        f"{self._unknown_note()}",
                        "Fix the name, or restore the agent if it was removed.",
                        number,
                    )
                )

    def _agent_frontmatter(self, doc: Doc) -> None:
        skills = doc.frontmatter.get("skills")
        names = skills if isinstance(skills, list) else [s.strip() for s in str(skills or "").split(",") if s.strip()]
        for name in names:
            if ":" in name or self._known_skill(name):
                continue
            self._add(
                Finding(
                    "unknown-skill-reference",
                    WARNING,
                    doc.display,
                    f"the agent's `skills` field lists `{name}`, but there is no `.claude/skills/{name}/SKILL.md`; "
                    f"{self._unknown_note()}",
                    "Fix the name, or remove it from `skills`.",
                    1,
                )
            )

    def codex_overrides(self) -> None:
        by_dir: dict[Path, set[str]] = {}
        for doc in self.ws.docs:
            if doc.kind == "agents-md" and doc.scope == PROJECT:
                by_dir.setdefault(doc.directory, set()).add(doc.path.name)
        for directory, names in sorted(by_dir.items()):
            if {"AGENTS.md", "AGENTS.override.md"} <= names:
                display = self.ws.display(directory / "AGENTS.md")
                self._add(
                    Finding(
                        "codex-override-shadow",
                        INFO,
                        display,
                        "AGENTS.override.md sits next to this file: Codex reads the override instead of AGENTS.md "
                        "in this directory (one file per directory), other tools may still read AGENTS.md",
                        "Fine if intended (for example a temporary override); otherwise merge the two files.",
                    )
                )


def run(ws: Workspace) -> list[Finding]:
    checker = _Checker(ws)
    for server in ws.servers:
        checker.mcp_server(server)
    for settings in ws.settings:
        checker.settings(settings)
    for doc in ws.docs:
        # User-level skills and agents are context (names that exist), not part of the repository under review.
        if doc.scope == PROJECT or doc.kind in ("user-claude-md", "codex-global"):
            checker.doc(doc)
    checker.codex_overrides()
    return checker.findings
