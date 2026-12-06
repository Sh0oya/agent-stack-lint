"""Resolve path references the way the agents would, and check them on disk.

Paths are compared with `/` separators whatever the OS, so a config written on
Windows (`tools\\server.py`) is checked the same way on a Linux CI runner.
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

SCRIPT_EXTENSIONS = (
    ".py",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".mts",
    ".cts",
    ".sh",
    ".bash",
    ".zsh",
    ".ps1",
    ".cmd",
    ".bat",
    ".rb",
    ".php",
    ".pl",
    ".jar",
)
_PROJECT_VARS = re.compile(r"^(?:\$\{CLAUDE_PROJECT_DIR\}|\$CLAUDE_PROJECT_DIR|\$\{workspaceFolder\})(?=/|$)")
_HOME_VARS = re.compile(r"^(?:~|\$\{userHome\}|\$HOME|\$\{HOME\})(?=/|$)")
_UNRESOLVED = re.compile(r"\$\{?[A-Za-z_]|%[A-Za-z_]+%|[*?<>{}|]")
_WINDOWS_ABS = re.compile(r"^[A-Za-z]:/")


def normalize(token: str) -> str:
    """Strip quotes, use `/` separators, drop a leading `./`."""
    token = token.strip().strip("\"'")
    token = token.replace("\\", "/")
    while token.startswith("./"):
        token = token[2:]
    return token


def resolve(token: str, base: Path, root: Path, home: Path | None) -> Path | None:
    """Turn a reference into an absolute path, or None when it cannot be checked statically."""
    token = normalize(token)
    if not token or "://" in token:
        return None
    if _PROJECT_VARS.match(token):
        token = _PROJECT_VARS.sub("", token).lstrip("/")
        base = root
    elif _HOME_VARS.match(token):
        if home is None:
            return None
        token = _HOME_VARS.sub("", token).lstrip("/")
        base = home
    if _UNRESOLVED.search(token):
        return None
    if token.startswith("/") or _WINDOWS_ABS.match(token):
        path = Path(token)
        try:
            path.resolve().relative_to(root)
        except ValueError:
            return None  # outside the repository: not ours to check
        return path
    return base / token


def case_mismatch(path: Path, root: Path) -> str | None:
    """On case-insensitive disks, return the on-disk spelling when it differs from the reference."""
    # os.path.abspath, not resolve(): resolve() returns the on-disk spelling on Windows.
    try:
        rel = Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(root)))
    except ValueError:
        return None
    current = root
    actual_parts: list[str] = []
    for part in rel.parts:
        try:
            entries = os.listdir(current)
        except OSError:
            return None
        if part in entries:
            actual_parts.append(part)
            current = current / part
            continue
        matches = [e for e in entries if e.lower() == part.lower()]
        if not matches:
            return None
        actual_parts.append(matches[0])
        current = current / matches[0]
    actual = "/".join(actual_parts)
    return actual if actual != rel.as_posix() else None


def gitignored(path: Path, root: Path, patterns: list[str]) -> bool:
    """Small subset of .gitignore: literal names, `dir/`, `/anchored` and simple globs."""
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError:
        return False
    parts = rel.split("/")
    for raw in patterns:
        pattern = raw.rstrip("/")
        anchored = pattern.startswith("/")
        pattern = pattern.lstrip("/")
        if not pattern:
            continue
        if "/" in pattern or anchored:
            if fnmatch.fnmatch(rel, pattern) or rel.startswith(pattern + "/"):
                return True
            continue
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
    return False


def looks_like_script(token: str) -> bool:
    """An argument that names a local file (not a flag, package spec, URL or module)."""
    token = normalize(token)
    if not token or token.startswith("-") or "://" in token or token.startswith("@"):
        return False
    if re.search(r"@\d", token):  # pkg@1.2.3
        return False
    if _PROJECT_VARS.match(token):
        return True
    if token.startswith("../"):
        return True
    lowered = token.lower()
    return lowered.endswith(SCRIPT_EXTENSIONS) and ("/" in token or "." in token)


def looks_like_relative_command(command: str) -> bool:
    token = normalize(command)
    if not token or "://" in token:
        return False
    if _PROJECT_VARS.match(token):
        return True
    return "/" in token and not token.startswith("/") and not _WINDOWS_ABS.match(token)
