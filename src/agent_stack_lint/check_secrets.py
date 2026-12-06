"""Secrets that look inlined in committed agent config. Values are never printed."""

from __future__ import annotations

import re

from .model import CLAUDE, CODEX, CURSOR, INFO, PROJECT, WARNING, Finding, McpServer, Workspace

_SECRET_KEY = re.compile(
    r"(?i)(token|secret|passw(?:or)?d|api[_-]?key|apikey|auth|credential|private[_-]?key|access[_-]?key|bearer|cookie)"
)
_KNOWN_FORMATS = re.compile(
    r"(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|glpat-[A-Za-z0-9_-]{20,}|sk_live_[A-Za-z0-9]{16,}"
    r"|AIza[0-9A-Za-z_-]{30,}|hf_[A-Za-z0-9]{30,}|npm_[A-Za-z0-9]{30,})"
)
_URL_SECRET = re.compile(r"(?i)[?&](api[_-]?key|apikey|token|access_token|key|secret)=([^&#]+)")
_PLACEHOLDER = re.compile(
    r"(?i)^(<.*>|x+|\*+|\.\.\.|your[-_ ].*|changeme|change-me|placeholder|todo|example.*|redacted)$"
)


def is_reference(value: str) -> bool:
    """True when the value points at the environment instead of holding a secret."""
    value = value.strip()
    if not value:
        return True
    if "${" in value or re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", value):
        return True
    for prefix in ("Bearer ", "bearer ", "Basic ", "token ", "Token "):
        if value.startswith(prefix):
            value = value[len(prefix) :].strip()
            if not value or "${" in value or value.startswith("$"):
                return True
    return bool(_PLACEHOLDER.match(value))


def _hint(agent: str) -> str:
    if agent == CLAUDE:
        return "Write `${VAR}` in .mcp.json and keep the value in your environment."
    if agent == CURSOR:
        return "Reference an environment variable (`${env:VAR}`) instead of the value."
    if agent == CODEX:
        return "Keep the value in your environment, not in the committed config.toml."
    return "Keep the value in your environment, not in a committed file."


def _server_findings(server: McpServer) -> list[Finding]:
    file = server.file
    severity = WARNING if file.scope == PROJECT else INFO
    found: list[str] = []
    for label, mapping in (("env", server.env), ("header", server.headers)):
        for key, value in mapping.items():
            if is_reference(value):
                continue
            if _SECRET_KEY.search(key) or _KNOWN_FORMATS.search(value):
                found.append(f"{label} `{key}`")
    for index, arg in enumerate(server.args):
        if _KNOWN_FORMATS.search(arg):
            found.append(f"argument #{index + 1}")
        elif re.match(r"(?i)^--?[\w-]*(token|secret|password|api[_-]?key)[\w-]*=(.+)$", arg):
            value = arg.split("=", 1)[1]
            if not is_reference(value):
                found.append(f"argument #{index + 1}")
    if server.url:
        for match in _URL_SECRET.finditer(server.url):
            if not is_reference(match.group(2)):
                found.append(f"URL parameter `{match.group(1)}`")
        if _KNOWN_FORMATS.search(server.url):
            found.append("URL")
    findings = []
    for where in dict.fromkeys(found):
        scope_note = "" if file.scope == PROJECT else " (user file, not committed)"
        findings.append(
            Finding(
                "inline-secret",
                severity,
                file.display,
                f"server `{server.name}`: {where} looks like a secret written in clear{scope_note}; "
                "the value is not shown",
                _hint(file.agent),
                server.line,
            )
        )
    return findings


def run(ws: Workspace) -> list[Finding]:
    findings: list[Finding] = []
    for server in ws.servers:
        findings.extend(_server_findings(server))
    for settings in ws.settings:
        # Only the shared, committed settings file: settings.local.json and user files are personal.
        if settings.scope != PROJECT or settings.path.name != "settings.json":
            continue
        env = settings.data.get("env")
        if not isinstance(env, dict):
            continue
        for key, value in env.items():
            value = "" if value is None else str(value)
            if not is_reference(value) and (_SECRET_KEY.search(str(key)) or _KNOWN_FORMATS.search(value)):
                findings.append(
                    Finding(
                        "inline-secret",
                        WARNING,
                        settings.display,
                        f"`env.{key}` looks like a secret written in clear in a shared settings file; "
                        "the value is not shown",
                        "Move it to .claude/settings.local.json or to your environment.",
                        settings.line_of(f'"{key}"'),
                    )
                )
    return findings
