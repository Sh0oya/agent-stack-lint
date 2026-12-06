"""End-to-end checks on the small fake repositories in tests/fixtures."""

from __future__ import annotations

import json

from conftest import FIXTURES, HOME, ids

from agent_stack_lint.lint import lint
from agent_stack_lint.model import ERROR, INFO, WARNING


def run(name: str, home=None):
    return lint(FIXTURES / name, home)


def by_id(report, finding_id: str):
    return [f for f in report.findings if f.id == finding_id]


def test_clean_repo_passes():
    report = run("clean-repo")
    assert report.exit_code() == 0
    assert report.counts[ERROR] == 0 and report.counts[WARNING] == 0
    [info] = report.findings
    assert info.id == "mcp-duplicate-name" and info.severity == INFO
    assert {".mcp.json", ".cursor/mcp.json", ".codex/config.toml", "CLAUDE.md", "AGENTS.md"} <= set(
        report.workspace.scanned
    )


def test_empty_repo_has_nothing_to_lint():
    report = run("empty-repo")
    assert report.nothing_to_lint
    assert report.exit_code() == 0


def test_duplicate_mcp_by_url_and_by_name():
    report = run("dup-mcp")
    assert report.exit_code() == 1
    [same_url] = [f for f in by_id(report, "mcp-duplicate-server") if f.severity == ERROR]
    assert "`docs` in .mcp.json and `docs-search` in .mcp.json" in same_url.message
    [same_name] = [f for f in by_id(report, "mcp-duplicate-name") if f.severity == ERROR]
    assert "server `github` has different definitions" in same_name.message
    [drift] = [f for f in by_id(report, "mcp-duplicate-server") if f.severity == WARNING]
    assert "`linear` in .cursor/mcp.json, `linear-app` in .codex/config.toml" in drift.message


def test_inline_secret_is_flagged_without_its_value():
    report = run("dup-mcp")
    [secret] = by_id(report, "inline-secret")
    assert secret.severity == WARNING
    assert "GITHUB_PERSONAL_ACCESS_TOKEN" in secret.message
    dumped = json.dumps([f.as_dict() for f in report.findings])
    assert "fake-value-for-tests-not-a-token" not in dumped


def test_stale_paths():
    report = run("stale-path")
    assert report.exit_code() == 1
    stale = {(f.file, f.line) for f in by_id(report, "stale-path") if f.severity == ERROR}
    assert ("CLAUDE.md", 3) in stale  # @docs/architecture.md
    assert ("CLAUDE.md", 4) in stale  # [..](docs/release.md)
    assert (".mcp.json", 3) in stale  # tools/mcp_server.py
    assert (".cursor/mcp.json", 3) in stale  # tools\cursor_server.js (Windows separators)
    assert (".claude/settings.json", 8) in stale  # hook script
    messages = " ".join(f.message for f in report.findings)
    assert "`scripts/check.sh`" in messages and "`scripts/lint.sh`" not in messages
    assert "`enabledMcpjsonServers` lists `old-search`" in messages
    assert "`deploy-preview` skill" in messages
    assert ids(report, WARNING) == {"stale-path-mention", "stale-mcp-reference", "unknown-skill-reference"}


def test_unused_skill_is_only_a_warning():
    report = run("unused-skill")
    assert report.exit_code() == 0
    assert report.exit_code("warning") == 1
    [unused] = by_id(report, "unused-skill")
    assert "legacy-deploy" in unused.message and "does not prove it is unused" in unused.message
    assert not any("`changelog`" in f.message for f in report.findings)
    [missing] = by_id(report, "skill-missing-file")
    assert missing.file == ".claude/skills/notes/"


def test_contradictions():
    report = run("contradictions")
    found = by_id(report, "contradiction")
    pairs = {(f.severity, f.message.split('"')[1], f.message.split('"')[3]) for f in found}
    assert (WARNING, "Never run the full test suite", "Always run the tests before you commit") in pairs
    assert (WARNING, "Never use pnpm", "Always use pnpm") in pairs
    assert (
        WARNING,
        "Ne lance jamais les migrations en local",
        "Lance toujours les migrations en local avant de pousser",
    ) in pairs
    assert (INFO, "Never run the full test suite", "Always run the full test suite") in pairs  # nested package
    assert not any("linter" in f.message for f in found)  # "in CI" vs "locally" are scoped apart
    assert report.exit_code() == 0


def test_agents_md_and_nested_override_are_both_read():
    report = run("codex-override")
    assert {"AGENTS.md", "AGENTS.override.md", "services/api/AGENTS.override.md"} <= set(report.workspace.scanned)
    [stale] = by_id(report, "stale-path")
    assert stale.file == "services/api/AGENTS.override.md" and "RUNBOOK.md" in stale.message
    [shadow] = by_id(report, "codex-override-shadow")
    assert shadow.file == "AGENTS.md" and shadow.severity == INFO


def test_broken_files_become_findings():
    report = run("broken-config")
    parse_errors = {f.file for f in by_id(report, "parse-error") if f.severity == ERROR}
    assert parse_errors == {".mcp.json", ".codex/config.toml", ".claude/settings.json"}
    [dup] = by_id(report, "mcp-duplicate-name")
    assert dup.file == ".cursor/mcp.json" and "declared twice in the same file" in dup.message
    assert any(f.id == "parse-error" and f.severity == WARNING and "frontmatter" in f.message for f in report.findings)
    assert report.exit_code() == 1


def test_user_files_only_with_a_home():
    without = run("clean-repo")
    assert not any(f.file.startswith("~/") for f in without.findings)
    report = run("clean-repo", HOME)
    assert "~/.cursor/mcp.json" in report.workspace.scanned
    [redundant] = [f for f in by_id(report, "mcp-duplicate-name") if f.severity == WARNING]
    assert "identically in ~/.cursor/mcp.json" in redundant.message
    [user_dup] = by_id(report, "mcp-duplicate-server")
    assert user_dup.severity == WARNING and "`docs-alt` in ~/.codex/config.toml" in user_dup.message
    [user_secret] = by_id(report, "inline-secret")
    assert user_secret.severity == INFO and "fake-user-level-value" not in user_secret.message
    assert report.exit_code() == 0


def test_user_skill_resolves_a_reference_and_user_rule_contradiction_is_info():
    report = run("contradictions", HOME)
    user = [f for f in by_id(report, "contradiction") if "~/.claude/CLAUDE.md" in f.message]
    assert user and all(f.severity == INFO for f in user)


def test_findings_are_sorted_by_severity():
    report = run("stale-path")
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    assert [order[f.severity] for f in report.findings] == sorted(order[f.severity] for f in report.findings)
