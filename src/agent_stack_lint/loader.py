"""Find and parse the agent configuration files of a repository (and, locally, of the user).

Only documented locations are read:

- Claude Code: CLAUDE.md, CLAUDE.local.md, .claude/CLAUDE.md, .claude/settings.json,
  .claude/settings.local.json, .claude/rules, .claude/agents, .claude/commands,
  .claude/skills/<name>/SKILL.md, project .mcp.json; user ~/.claude/settings.json,
  ~/.claude/CLAUDE.md, ~/.claude/skills, ~/.claude/agents (CLAUDE_CONFIG_DIR moves ~/.claude).
- Cursor: .cursor/mcp.json; user ~/.cursor/mcp.json.
- Codex: AGENTS.md / AGENTS.override.md in any directory of the repository, .codex/config.toml;
  user ~/.codex/AGENTS.override.md or ~/.codex/AGENTS.md, ~/.codex/config.toml (CODEX_HOME moves ~/.codex).
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import tomllib
from pathlib import Path

from .model import (
    CLAUDE,
    CODEX,
    CURSOR,
    ERROR,
    PROJECT,
    SHARED,
    USER,
    WARNING,
    Doc,
    Finding,
    McpFile,
    McpServer,
    SettingsFile,
    Skill,
    Workspace,
)

MAX_BYTES = 1_000_000
IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
    "target",
    "vendor",
    ".next",
    ".nuxt",
    ".gradle",
    ".idea",
    "site-packages",
}
INSTRUCTION_NAMES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENTS.override.md"}


class _DupDict(dict):
    duplicates: list[str]


def _pairs_hook(pairs: list[tuple[str, object]]) -> _DupDict:
    result = _DupDict()
    result.duplicates = []
    for key, value in pairs:
        if key in result:
            result.duplicates.append(key)
        result[key] = value
    return result


def _read(ws: Workspace, path: Path) -> str | None:
    display = ws.display(path)
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            ws.findings.append(
                Finding("unreadable-file", WARNING, display, f"skipped: the file is larger than {MAX_BYTES} bytes")
            )
            return None
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        ws.findings.append(
            Finding(
                "unreadable-file", WARNING, display, "skipped: the file is not valid UTF-8 text", "Save it as UTF-8."
            )
        )
        return None
    except OSError as exc:
        ws.findings.append(Finding("unreadable-file", WARNING, display, f"skipped: {exc.strerror or exc}"))
        return None
    ws.scanned.append(display)
    return text.replace("\r\n", "\n")


def _key_line(text: str, key: str, after: int = 0) -> int | None:
    match = re.compile(r'"' + re.escape(key) + r'"\s*:').search(text, after)
    return text.count("\n", 0, match.start()) + 1 if match else None


def _as_str_map(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): "" if v is None else str(v) for k, v in value.items()}


def _as_str_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        return [value]
    return []


def _add_server(ws: Workspace, mcp: McpFile, name: str, raw: dict, line: int | None) -> None:
    """Add one server entry to `mcp`, with a finding when it has neither command nor url."""
    headers = raw.get("http_headers" if mcp.agent == CODEX else "headers")
    server = McpServer(
        name=str(name),
        file=mcp,
        line=line,
        command=str(raw["command"]) if raw.get("command") else None,
        args=_as_str_list(raw.get("args")),
        url=str(raw["url"]) if raw.get("url") else None,
        env=_as_str_map(raw.get("env")),
        headers=_as_str_map(headers),
        cwd=str(raw["cwd"]) if raw.get("cwd") else None,
    )
    if server.kind == "unknown":
        ws.findings.append(
            Finding(
                "mcp-config-shape",
                WARNING,
                mcp.display,
                f"server `{name}` has neither `command` nor `url`",
                "A stdio server needs `command`; a remote server needs `url`.",
                line,
            )
        )
    mcp.servers.append(server)


def _json_servers(ws: Workspace, mcp: McpFile, text: str) -> dict | None:
    """The `mcpServers` object of a JSON file, or None after recording why there is none."""
    try:
        data = json.loads(text, object_pairs_hook=_pairs_hook)
    except json.JSONDecodeError as exc:
        ws.findings.append(
            Finding(
                "parse-error",
                ERROR,
                mcp.display,
                f"not valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno}); "
                f"{mcp.agent} cannot load the MCP servers in this file",
                "Fix the syntax. Comments and trailing commas are not valid JSON.",
                exc.lineno,
            )
        )
        return None
    mcp.parsed = True
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        ws.findings.append(
            Finding(
                "mcp-config-shape",
                WARNING,
                mcp.display,
                "no `mcpServers` object: this file declares no MCP server",
                'Expected {"mcpServers": {"name": {...}}}.',
            )
        )
        return None
    return servers


def load_json_mcp(ws: Workspace, path: Path, agent: str, scope: str) -> McpFile | None:
    text = _read(ws, path)
    if text is None:
        return None
    mcp = McpFile(path, ws.display(path), agent, scope)
    ws.mcp_files.append(mcp)
    servers = _json_servers(ws, mcp, text)
    if servers is None:
        return mcp
    anchor = max(text.find('"mcpServers"'), 0)
    for name in getattr(servers, "duplicates", []):
        ws.findings.append(
            Finding(
                "mcp-duplicate-name",
                ERROR,
                mcp.display,
                f"server `{name}` is declared twice in the same file; only the last definition is used",
                "Remove one of the two entries.",
                _key_line(text, name, anchor),
            )
        )
    for name, raw in servers.items():
        line = _key_line(text, name, anchor)
        if isinstance(raw, dict):
            _add_server(ws, mcp, name, raw, line)
        else:
            ws.findings.append(
                Finding("mcp-config-shape", WARNING, mcp.display, f"server `{name}` is not an object", line=line)
            )
    return mcp


def _toml_servers(ws: Workspace, mcp: McpFile, text: str) -> dict:
    """The `mcp_servers` table of a Codex config ({} when there is none or it cannot be read)."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        match = re.search(r"line (\d+)", str(exc))
        ws.findings.append(
            Finding(
                "parse-error",
                ERROR,
                mcp.display,
                f"not valid TOML ({exc}); Codex cannot load this configuration",
                "Fix the syntax (a table declared twice is also an error in TOML).",
                int(match.group(1)) if match else None,
            )
        )
        return {}
    mcp.parsed = True
    servers = data.get("mcp_servers", {})
    if not isinstance(servers, dict):
        ws.findings.append(Finding("mcp-config-shape", WARNING, mcp.display, "`mcp_servers` is not a table"))
        return {}
    return servers


def load_codex_toml(ws: Workspace, path: Path, scope: str) -> McpFile | None:
    text = _read(ws, path)
    if text is None:
        return None
    mcp = McpFile(path, ws.display(path), CODEX, scope)
    ws.mcp_files.append(mcp)
    for name, raw in _toml_servers(ws, mcp, text).items():
        if not isinstance(raw, dict):
            continue
        match = re.search(r"^\s*\[\s*mcp_servers\.\"?" + re.escape(name) + r"\"?\s*\]", text, re.M)
        _add_server(ws, mcp, name, raw, text.count("\n", 0, match.start()) + 1 if match else None)
    return mcp


def parse_frontmatter(text: str) -> tuple[dict[str, object], int, bool]:
    """Minimal YAML frontmatter reader: `key: value`, inline lists and `- item` lists.

    Returns (data, first body line, closed).
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, 1, True
    data: dict[str, object] = {}
    current: str | None = None
    for index, line in enumerate(lines[1:], start=2):
        if line.strip() in ("---", "..."):
            return data, index + 1, True
        item = re.match(r"^\s+-\s+(.*)$", line)
        if item and current is not None:
            existing = data.get(current)
            values = existing if isinstance(existing, list) else []
            values.append(item.group(1).strip().strip("\"'"))
            data[current] = values
            continue
        pair = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if pair:
            current = pair.group(1)
            value = pair.group(2).strip()
            if value.startswith("[") and value.endswith("]"):
                data[current] = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
            elif value:
                data[current] = value.strip("\"'")
            else:
                data[current] = []
    return data, 1, False


def _agent_for(kind: str, path: Path) -> str:
    """Which tool reads a Markdown file of this kind. Codex alone reads AGENTS.override.md."""
    if kind == "agents-md":
        return SHARED if path.name == "AGENTS.md" else CODEX
    return CODEX if kind == "codex-global" else CLAUDE


def load_doc(ws: Workspace, path: Path, kind: str, scope: str, owner: str | None = None) -> Doc | None:
    text = _read(ws, path)
    if text is None:
        return None
    frontmatter, body_line, closed = parse_frontmatter(text)
    doc = Doc(path, ws.display(path), kind, scope, _agent_for(kind, path), text, frontmatter, body_line, owner)
    if not closed:
        ws.findings.append(
            Finding(
                "parse-error",
                WARNING,
                doc.display,
                "the frontmatter starts with `---` but is never closed",
                "Close it with a `---` line, or the metadata (name, description...) is not read.",
                1,
            )
        )
    ws.docs.append(doc)
    return doc


def _excluded(rel: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        pattern = pattern.replace("\\", "/").strip("/")
        if rel == pattern or rel.startswith(pattern + "/") or fnmatch.fnmatch(rel, pattern):
            return True
    return False


def _walk_instruction_files(root: Path, excludes: list[str]) -> list[Path]:
    found: list[Path] = []
    for current, dirs, files in os.walk(root):
        rel_dir = Path(current).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        dirs[:] = sorted(
            d for d in dirs if d not in IGNORED_DIRS and not _excluded(f"{rel_dir}/{d}".lstrip("/"), excludes)
        )
        for name in sorted(files):
            if name in INSTRUCTION_NAMES and not _excluded(f"{rel_dir}/{name}".lstrip("/"), excludes):
                found.append(Path(current) / name)
    return found


def _md_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.rglob("*.md") if p.is_file())


def _load_skills(ws: Workspace, skills_dir: Path, scope: str, target: dict[str, Skill]) -> None:
    if not skills_dir.is_dir():
        return
    for directory in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        skill = Skill(directory.name, directory, ws.display(directory), scope)
        skill_md = directory / "SKILL.md"
        if skill_md.is_file():
            skill.doc = load_doc(ws, skill_md, "skill", scope, owner=directory.name)
            if skill.doc and isinstance(skill.doc.frontmatter.get("name"), str):
                skill.aliases.add(str(skill.doc.frontmatter["name"]))
        target[directory.name] = skill
        if scope == PROJECT:
            for extra in _md_files(directory):
                if extra.name != "SKILL.md":
                    load_doc(ws, extra, "skill-file", scope, owner=directory.name)


def _load_agents(ws: Workspace, agents_dir: Path, scope: str, target: dict[str, Doc]) -> None:
    for path in _md_files(agents_dir):
        doc = load_doc(ws, path, "agent", scope)
        if doc is None:
            continue
        target[path.stem] = doc
        name = doc.frontmatter.get("name")
        if isinstance(name, str) and name:
            target[name] = doc


def _load_settings(ws: Workspace, path: Path, scope: str) -> None:
    text = _read(ws, path)
    if text is None:
        return
    display = ws.display(path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        ws.findings.append(
            Finding(
                "parse-error",
                ERROR,
                display,
                f"not valid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno}); "
                "Claude Code cannot apply these settings",
                "Fix the syntax. Comments and trailing commas are not valid JSON.",
                exc.lineno,
            )
        )
        return
    if isinstance(data, dict):
        ws.settings.append(SettingsFile(path, display, scope, data, text))


def _read_gitignore(root: Path) -> list[str]:
    path = root / ".gitignore"
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line.strip() for line in lines if line.strip() and not line.startswith(("#", "!"))]


def _load_project(ws: Workspace, excludes: list[str]) -> None:
    root, claude_dir = ws.root, ws.root / ".claude"
    if (root / ".mcp.json").is_file():
        load_json_mcp(ws, root / ".mcp.json", CLAUDE, PROJECT)
    if (root / ".cursor" / "mcp.json").is_file():
        load_json_mcp(ws, root / ".cursor" / "mcp.json", CURSOR, PROJECT)
    if (root / ".codex" / "config.toml").is_file():
        load_codex_toml(ws, root / ".codex" / "config.toml", PROJECT)
    for name in ("settings.json", "settings.local.json"):
        if (claude_dir / name).is_file():
            _load_settings(ws, claude_dir / name, PROJECT)
    for path in _walk_instruction_files(root, excludes):
        load_doc(ws, path, "claude-md" if path.name.startswith("CLAUDE") else "agents-md", PROJECT)
    nested = claude_dir / "CLAUDE.md"
    if nested.is_file() and not _excluded(".claude/CLAUDE.md", excludes):
        if all(d.path != nested.resolve() for d in ws.docs):
            load_doc(ws, nested, "claude-md", PROJECT)
    for path in _md_files(claude_dir / "rules"):
        load_doc(ws, path, "rule", PROJECT)
    for path in _md_files(claude_dir / "commands"):
        load_doc(ws, path, "command", PROJECT)
    _load_agents(ws, claude_dir / "agents", PROJECT, ws.agents)
    _load_skills(ws, claude_dir / "skills", PROJECT, ws.skills)


def _user_homes(home: Path, honour_env_homes: bool) -> tuple[Path, Path]:
    """~/.claude and ~/.codex, moved by CLAUDE_CONFIG_DIR and CODEX_HOME when asked."""
    claude_home, codex_home = home / ".claude", home / ".codex"
    if honour_env_homes and os.environ.get("CLAUDE_CONFIG_DIR"):
        claude_home = Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser()
    if honour_env_homes and os.environ.get("CODEX_HOME"):
        codex_home = Path(os.environ["CODEX_HOME"]).expanduser()
    return claude_home, codex_home


def _load_user(ws: Workspace, home: Path, honour_env_homes: bool) -> None:
    claude_home, codex_home = _user_homes(home, honour_env_homes)
    ws.claude_home, ws.codex_home = claude_home, codex_home
    if (claude_home / "settings.json").is_file():
        _load_settings(ws, claude_home / "settings.json", USER)
    if (claude_home / "CLAUDE.md").is_file():
        load_doc(ws, claude_home / "CLAUDE.md", "user-claude-md", USER)
    _load_skills(ws, claude_home / "skills", USER, ws.user_skills)
    _load_agents(ws, claude_home / "agents", USER, ws.user_agents)
    if (home / ".cursor" / "mcp.json").is_file():
        load_json_mcp(ws, home / ".cursor" / "mcp.json", CURSOR, USER)
    if (codex_home / "config.toml").is_file():
        load_codex_toml(ws, codex_home / "config.toml", USER)
    # Codex reads AGENTS.override.md if it exists, otherwise AGENTS.md (one file per directory).
    for name in ("AGENTS.override.md", "AGENTS.md"):
        if (codex_home / name).is_file():
            load_doc(ws, codex_home / name, "codex-global", USER)
            break


def load_workspace(
    root: Path,
    home: Path | None = None,
    excludes: list[str] | None = None,
    honour_env_homes: bool = False,
) -> Workspace:
    """Read everything. ``home`` is None in CI: user-level files are then ignored entirely."""
    root = root.resolve()
    ws = Workspace(root=root, home=home.resolve() if home else None)
    ws.gitignore = _read_gitignore(root)
    _load_project(ws, list(excludes or []))
    if ws.home is not None:
        _load_user(ws, ws.home, honour_env_homes)
    return ws
