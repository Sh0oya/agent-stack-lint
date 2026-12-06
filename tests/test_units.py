"""Unit tests for the building blocks: path handling, MCP identity, secrets, contradictions."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent_stack_lint.check_contradictions import _conflict, _statement, stem
from agent_stack_lint.check_mcp import definition_key
from agent_stack_lint.check_secrets import is_reference
from agent_stack_lint.loader import parse_frontmatter
from agent_stack_lint.model import CLAUDE, PROJECT, Doc, McpFile, McpServer
from agent_stack_lint.paths import case_mismatch, gitignored, looks_like_script, normalize, resolve

ROOT = Path("/repo").resolve()


# Paths


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("tools\\server.py", "tools/server.py"),
        ("./a/b.js", "a/b.js"),
        ('"x/y.sh"', "x/y.sh"),
        (".\\run.ps1", "run.ps1"),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_resolve_project_and_home_variables(tmp_path):
    root = tmp_path
    assert resolve("${CLAUDE_PROJECT_DIR}/.claude/hooks/x.sh", root / "sub", root, None) == root / ".claude/hooks/x.sh"
    assert resolve("$CLAUDE_PROJECT_DIR/x.sh", root / "sub", root, None) == root / "x.sh"
    assert resolve("${workspaceFolder}/tools/a.js", root / "sub", root, None) == root / "tools/a.js"
    assert resolve("~/notes.md", root, root, None) is None  # no home in CI
    assert resolve("~/notes.md", root, root, tmp_path / "home") == tmp_path / "home" / "notes.md"
    assert resolve("${OTHER_VAR}/x.py", root, root, None) is None
    assert resolve("https://example.com/a.md", root, root, None) is None
    assert resolve("src\\server.py", root, root, None) == root / "src/server.py"


def test_absolute_paths_outside_the_repo_are_not_checked(tmp_path):
    outside = "C:/elsewhere/server.py" if sys.platform == "win32" else "/elsewhere/server.py"
    assert resolve(outside, tmp_path, tmp_path, None) is None


@pytest.mark.parametrize(
    ("arg", "expected"),
    [
        ("tools/server.py", True),
        ("server.js", True),
        ("tools\\server.js", True),
        ("../shared/run.sh", True),
        ("${CLAUDE_PROJECT_DIR}/mcp/server.py", True),
        ("-y", False),
        ("@modelcontextprotocol/server-github", False),
        ("mcp-server-git@1.2.0", False),
        ("https://example.com/server.js", False),
        ("my_package.server", False),
        ("--port=8080", False),
    ],
)
def test_looks_like_script(arg, expected):
    assert looks_like_script(arg) is expected


def test_gitignored(tmp_path):
    patterns = ["dist/", "/build", "*.log", "generated/schema.json"]
    assert gitignored(tmp_path / "dist" / "index.js", tmp_path, patterns)
    assert gitignored(tmp_path / "build" / "x.js", tmp_path, patterns)
    assert gitignored(tmp_path / "logs" / "a.log", tmp_path, patterns)
    assert gitignored(tmp_path / "generated" / "schema.json", tmp_path, patterns)
    assert not gitignored(tmp_path / "src" / "build.py", tmp_path, patterns)


def test_case_mismatch(tmp_path):
    (tmp_path / "Tools").mkdir()
    (tmp_path / "Tools" / "Server.py").write_text("", encoding="utf-8")
    assert case_mismatch(tmp_path / "Tools" / "Server.py", tmp_path) is None
    wrong = tmp_path / "tools" / "server.py"
    if wrong.exists():  # case-insensitive file system (Windows, default macOS)
        assert case_mismatch(wrong, tmp_path) == "Tools/Server.py"


# MCP identity


def server(**kwargs) -> McpServer:
    file = McpFile(Path(".mcp.json"), ".mcp.json", CLAUDE, PROJECT)
    return McpServer(name=kwargs.pop("name", "s"), file=file, line=1, **kwargs)


def test_definition_key_normalizes_commands_and_urls():
    assert definition_key(server(command="npx", args=["-y", "pkg"])) == definition_key(
        server(command="npx", args=["pkg"])
    )
    assert definition_key(server(command="cmd", args=["/c", "npx", "-y", "pkg"])) == definition_key(
        server(command="npx", args=["pkg"])
    )
    assert definition_key(server(command="C:\\tools\\node.exe", args=["a\\b.js"])) == definition_key(
        server(command="/usr/bin/node", args=["a/b.js"])
    )
    assert definition_key(server(url="https://API.example.com/mcp/")) == definition_key(
        server(url="https://api.example.com/mcp")
    )
    assert definition_key(server(command="npx", args=["pkg@1"])) != definition_key(
        server(command="npx", args=["pkg@2"])
    )
    assert definition_key(server()) is None


# Secrets


@pytest.mark.parametrize(
    ("value", "reference"),
    [
        ("${GITHUB_TOKEN}", True),
        ("${env:GITHUB_TOKEN}", True),
        ("Bearer ${API_TOKEN}", True),
        ("$API_TOKEN", True),
        ("", True),
        ("<your-token>", True),
        ("your-api-key", True),
        ("changeme", True),
        ("fake-literal-value", False),
        ("Bearer fake-literal-value", False),
    ],
)
def test_is_reference(value, reference):
    assert is_reference(value) is reference


# Contradictions


def doc() -> Doc:
    return Doc(Path("CLAUDE.md"), "CLAUDE.md", "claude-md", PROJECT, CLAUDE, "")


def st(text: str):
    return _statement(doc(), 1, text)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Never run the tests", "Always run the tests"),
        ("Do not commit to main", "Always commit to main"),
        ("Don't use npm", "You must use npm"),
        ("Avoid using npm", "Always use npm"),
        ("Never run the full test suite", "Always run tests before committing"),
        ("Never run tests in CI", "Always run tests"),
        ("Ne lance jamais les tests", "Lance toujours les tests"),
        ("N'utilise jamais npm", "Utilise toujours npm"),
        ("Ne jamais pousser sur main", "Toujours pousser sur main"),
    ],
)
def test_conflicting_pairs(a, b):
    assert _conflict(st(a), st(b)), (st(a), st(b))


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Never run tests in CI", "Always run tests locally"),
        ("Never use npm", "Always use pnpm"),
        ("Never edit generated files", "Always edit the changelog"),
        ("Always run the tests", "Always run the tests"),
        ("Never push to main", "Always push your branch"),
        ("Run the tests", "Never run the tests"),  # no explicit marker on the first one
        ("Never run database migrations against production", "Always run migrations locally first"),
    ],
)
def test_non_conflicting_pairs(a, b):
    sa, sb = st(a), st(b)
    assert sa is None or sb is None or not _conflict(sa, sb)


def test_must_not_is_a_prohibition():
    statement = st("You must not run migrations")
    assert statement.negative and statement.verb == stem("run")


def test_stem():
    assert stem("running") == stem("run")
    assert stem("using") == stem("use") == stem("uses")
    assert stem("tests") == stem("test")
    assert stem("committing") == stem("commit")


# Frontmatter


def test_frontmatter():
    data, body, closed = parse_frontmatter("---\nname: x\nskills: [a, b]\npaths:\n  - src/**\n---\nbody\n")
    assert closed and body == 7
    assert data == {"name": "x", "skills": ["a", "b"], "paths": ["src/**"]}
    assert parse_frontmatter("no frontmatter") == ({}, 1, True)
    assert parse_frontmatter("---\nname: x\n")[2] is False
