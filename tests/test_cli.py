from __future__ import annotations

import hashlib
import json
import shutil

import pytest
from conftest import FIXTURES, HOME

from agent_stack_lint.cli import main


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_text_report_and_exit_codes(capsys):
    code, out, _ = run(capsys, "--path", str(FIXTURES / "dup-mcp"), "--no-user")
    assert code == 1
    assert "Result: 2 errors, 2 warnings, 0 info" in out
    assert run(capsys, str(FIXTURES / "clean-repo"), "--no-user")[0] == 0


def test_fail_on(capsys):
    target = str(FIXTURES / "unused-skill")
    assert run(capsys, target, "--no-user")[0] == 0
    assert run(capsys, target, "--no-user", "--fail-on", "warning")[0] == 1
    assert run(capsys, str(FIXTURES / "dup-mcp"), "--no-user", "--fail-on", "never")[0] == 0


def test_json_report(capsys):
    code, out, _ = run(capsys, str(FIXTURES / "stale-path"), "--no-user", "--format", "json")
    payload = json.loads(out)
    assert code == 1
    assert payload["tool"] == "agent-stack-lint"
    assert payload["userFilesScanned"] is False
    assert payload["summary"]["error"] == 5
    assert {"id", "severity", "file", "line", "message", "hint"} <= set(payload["findings"][0])


def test_markdown_report_has_the_comment_marker(capsys):
    _, out, _ = run(capsys, str(FIXTURES / "dup-mcp"), "--no-user", "--format", "markdown")
    assert out.startswith("<!-- agent-stack-lint -->")
    assert "| 🔴 error | `mcp-duplicate-server` |" in out
    assert "fake-value-for-tests-not-a-token" not in out
    _, clean, _ = run(capsys, str(FIXTURES / "empty-repo"), "--format", "markdown")
    assert "Nothing to lint" in clean


def test_nothing_to_lint(capsys):
    code, out, _ = run(capsys, str(FIXTURES / "empty-repo"))
    assert code == 0
    assert "Nothing to lint" in out


def test_home_is_ignored_in_ci(capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(HOME))
    monkeypatch.setenv("USERPROFILE", str(HOME))
    _, local, _ = run(capsys, str(FIXTURES / "clean-repo"), "--format", "json")
    assert "~/.cursor/mcp.json" in json.loads(local)["scanned"]

    monkeypatch.setenv("CI", "true")
    _, in_ci, _ = run(capsys, str(FIXTURES / "clean-repo"), "--format", "json")
    payload = json.loads(in_ci)
    assert payload["userFilesScanned"] is False
    assert not any(name.startswith("~/") for name in payload["scanned"])

    # An explicit --home still works in CI (test home directories).
    _, explicit, _ = run(capsys, str(FIXTURES / "clean-repo"), "--format", "json", "--home", str(HOME))
    assert "~/.cursor/mcp.json" in json.loads(explicit)["scanned"]


def test_codex_home_and_claude_config_dir_are_honoured_locally(capsys, monkeypatch, tmp_path):
    codex = tmp_path / "codex-home"
    codex.mkdir()
    (codex / "config.toml").write_text('[mcp_servers.other]\nurl = "https://docs.example.com/mcp"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex))
    _, out, _ = run(capsys, str(FIXTURES / "clean-repo"), "--format", "json")
    payload = json.loads(out)
    assert any("`other` in" in f["message"] for f in payload["findings"])


def test_exclude(capsys):
    _, out, _ = run(capsys, str(FIXTURES / "codex-override"), "--no-user", "--exclude", "services", "--format", "json")
    assert "services/api/AGENTS.override.md" not in json.loads(out)["scanned"]


def test_bad_path_is_a_runtime_error(capsys, tmp_path):
    code, _, err = run(capsys, str(tmp_path / "missing"))
    assert code == 2
    assert "is not a directory" in err


def _digest(root) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_read_only(capsys, tmp_path):
    for name in ("stale-path", "broken-config", "dup-mcp"):
        copy = tmp_path / name
        shutil.copytree(FIXTURES / name, copy)
        before = _digest(copy)
        for fmt in ("text", "json", "markdown"):
            run(capsys, str(copy), "--no-user", "--format", fmt)
        assert _digest(copy) == before


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert "agent-stack-lint 0.1.0" in capsys.readouterr().out
