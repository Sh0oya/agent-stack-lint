"""MCP servers declared twice: same name in two project files, or one server under two names.

Rules (documented in the README):

- Same name twice in one file: error (only the last entry is used).
- Same name in two project files with *different* definitions: error. Claude Code, Cursor and
  Codex would start different servers under one name.
- Same name in two project files with the *same* definition: info. Each tool reads its own file,
  so this duplication is often forced; the finding only reminds you to keep them in sync.
- Same name in a user file and a project file of the same tool: no finding (an override is usually
  intended), unless both definitions are identical: then a warning, the user entry is redundant.
- Same command + arguments, or same URL, under two names for the same tool: error in project files
  (the agent gets every tool twice), warning when a user file is involved.
- Same server under different names for different tools: warning (naming drift).
"""

from __future__ import annotations

from collections import defaultdict
from urllib.parse import urlsplit

from .model import ERROR, INFO, PROJECT, USER, WARNING, Finding, McpServer, Workspace
from .paths import normalize

_WRAPPERS = {"npx", "bunx", "pnpx"}


def definition_key(server: McpServer) -> tuple | None:
    """Normalized identity of what a server entry starts or connects to."""
    if server.command:
        args = [normalize(a) for a in server.args]
        command = normalize(server.command).rsplit("/", 1)[-1].lower()
        for suffix in (".exe", ".cmd", ".bat"):
            if command.endswith(suffix):
                command = command[: -len(suffix)]
        if command == "cmd" and len(args) >= 2 and args[0].lower() in ("/c", "/k"):
            command = args[1].rsplit("/", 1)[-1].lower().removesuffix(".cmd").removesuffix(".exe")
            args = args[2:]
        if command in _WRAPPERS:
            args = [a for a in args if a not in ("-y", "--yes")]
        return ("stdio", command, tuple(args))
    if server.url:
        parts = urlsplit(server.url.strip())
        path = parts.path.rstrip("/")
        query = f"?{parts.query}" if parts.query else ""
        return ("http", f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}{query}")
    return None


def describe(server: McpServer) -> str:
    """Short, secret-free description: the command name or the URL without its query string."""
    if server.command:
        return f"runs `{normalize(server.command).rsplit('/', 1)[-1]}`"
    if server.url:
        parts = urlsplit(server.url.strip())
        return f"connects to {parts.scheme}://{parts.netloc}{parts.path}"
    return "has no command or url"


def _where(server: McpServer) -> str:
    return f"`{server.name}` in {server.file.display}"


def _project_duplicate(name: str, project: list[McpServer]) -> Finding | None:
    """One name declared in several project files: info when identical, error when not."""
    project_files = {s.file.display for s in project}
    if len(project_files) < 2:
        return None
    files = ", ".join(sorted(project_files))
    last = project[-1]
    if len({definition_key(s) for s in project}) == 1:
        return Finding(
            "mcp-duplicate-name",
            INFO,
            last.file.display,
            f"server `{name}` is declared with the same definition in {files} (one file per tool)",
            "Nothing to fix if each tool needs it; keep the entries in sync when you change one.",
            last.line,
        )
    descriptions = {describe(s) for s in project}
    if len(descriptions) == 1:
        what = "arguments" if project[0].command else "URL query"
        details = f"each {next(iter(descriptions))}, with different {what}"
    else:
        details = "; ".join(f"{s.file.display} {describe(s)}" for s in project)
    return Finding(
        "mcp-duplicate-name",
        ERROR,
        last.file.display,
        f"server `{name}` has different definitions in {files} ({details}); "
        "the tools will start different servers under the same name",
        "Align the command/arguments or URL, or give the servers different names.",
        last.line,
    )


def _redundant_user_entries(name: str, group: list[McpServer], project: list[McpServer]) -> list[Finding]:
    """A user entry identical to a project entry of the same tool adds nothing."""
    return [
        Finding(
            "mcp-duplicate-name",
            WARNING,
            proj.file.display,
            f"server `{name}` is defined identically in {user.file.display} and in this "
            f"project file; the user entry is redundant here",
            "Keep the project entry (shared with the team) and drop the user one, or leave both "
            "if other projects need it.",
            proj.line,
        )
        for user in group
        if user.file.scope == USER
        for proj in project
        if proj.file.agent == user.file.agent and definition_key(proj) == definition_key(user)
    ]


def _duplicate_names(servers: list[McpServer]) -> list[Finding]:
    by_name: dict[str, list[McpServer]] = defaultdict(list)
    for server in servers:
        by_name[server.name].append(server)
    findings: list[Finding] = []
    for name, group in sorted(by_name.items()):
        project = [s for s in group if s.file.scope == PROJECT]
        duplicate = _project_duplicate(name, project)
        if duplicate:
            findings.append(duplicate)
        findings.extend(_redundant_user_entries(name, group, project))
    return findings


def _same_server_findings(group: list[McpServer]) -> list[Finding]:
    """One server under several names: an error within one tool, naming drift across tools."""
    findings: list[Finding] = []
    for agent in sorted({s.file.agent for s in group}):
        same_tool = [s for s in group if s.file.agent == agent]
        if len({s.name for s in same_tool}) < 2:
            continue
        in_project = all(s.file.scope == PROJECT for s in same_tool)
        last = same_tool[-1]
        listed = " and ".join(_where(s) for s in same_tool)
        findings.append(
            Finding(
                "mcp-duplicate-server",
                ERROR if in_project else WARNING,
                last.file.display,
                f"{listed} start the same server ({describe(same_tool[0])}); {agent} loads it twice, "
                "so every tool of that server is listed twice",
                "Keep a single entry and update any rule or permission that uses the other name.",
                last.line,
            )
        )
    if findings:
        return findings
    listed = ", ".join(_where(s) for s in group)
    return [
        Finding(
            "mcp-duplicate-server",
            WARNING,
            group[-1].file.display,
            f"the same server ({describe(group[0])}) has different names across tools: {listed}",
            "Use one name everywhere so instructions and permissions refer to the same server.",
            group[-1].line,
        )
    ]


def _duplicate_servers(servers: list[McpServer]) -> list[Finding]:
    by_key: dict[tuple, list[McpServer]] = defaultdict(list)
    for server in servers:
        key = definition_key(server)
        if key is not None:
            by_key[key].append(server)
    findings: list[Finding] = []
    for group in by_key.values():
        if len({s.name for s in group}) >= 2:
            findings.extend(_same_server_findings(group))
    return findings


def run(ws: Workspace) -> list[Finding]:
    return _duplicate_names(ws.servers) + _duplicate_servers(ws.servers)
