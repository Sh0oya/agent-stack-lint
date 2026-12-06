"""agent-stack-lint command line. Read-only: there is no --fix."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .lint import lint
from .report import render_json, render_markdown, render_text


def in_ci() -> bool:
    return os.environ.get("CI", "").lower() in ("1", "true", "yes") or os.environ.get("GITHUB_ACTIONS") == "true"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-stack-lint",
        description="Report duplicate MCP servers, unused skills, contradicting instructions and stale paths "
        "in Claude Code, Cursor and Codex configuration. Read-only.",
    )
    parser.add_argument("target", nargs="?", help="directory to scan (same as --path)")
    parser.add_argument("--path", "-p", help="directory to scan (default: current directory)")
    parser.add_argument("--format", "-f", choices=("text", "json", "markdown"), default="text")
    parser.add_argument(
        "--fail-on",
        choices=("error", "warning", "never"),
        default="error",
        help="exit 1 when findings of this severity (or worse) exist (default: error)",
    )
    parser.add_argument(
        "--home",
        metavar="DIR",
        help="also scan user-level files from this home directory (works in CI, useful for tests)",
    )
    parser.add_argument(
        "--no-user",
        action="store_true",
        help="ignore user-level files (~/.claude, ~/.cursor, ~/.codex); always the case in CI",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATH",
        help="skip this directory when looking for CLAUDE.md / AGENTS.md files (repeatable)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    root = Path(args.path or args.target or ".")
    if not root.is_dir():
        print(f"agent-stack-lint: error: {root} is not a directory", file=sys.stderr)
        return 2
    honour_env = False
    if args.home:
        home: Path | None = Path(args.home).expanduser()
        if not home.is_dir():
            print(f"agent-stack-lint: error: --home {home} is not a directory", file=sys.stderr)
            return 2
    elif args.no_user or in_ci():
        home = None
    else:
        home, honour_env = Path.home(), True
    try:
        report = lint(root, home, args.exclude, honour_env_homes=honour_env)
    except Exception as exc:  # noqa: BLE001 - report, never crash silently
        print(f"agent-stack-lint: internal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    renderer = {"json": render_json, "markdown": render_markdown}.get(args.format, render_text)
    sys.stdout.write(renderer(report))
    return report.exit_code(args.fail_on)


if __name__ == "__main__":
    sys.exit(main())
