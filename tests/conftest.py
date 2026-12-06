from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HOME = FIXTURES / "home"


@pytest.fixture(autouse=True)
def _no_ci_and_no_real_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Tests never read the developer's real ~/.claude, ~/.cursor or ~/.codex."""
    for name in ("CI", "GITHUB_ACTIONS", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    monkeypatch.setenv("HOME", str(empty_home))
    monkeypatch.setenv("USERPROFILE", str(empty_home))


def ids(report, severity: str | None = None) -> set[str]:
    return {f.id for f in report.findings if severity is None or f.severity == severity}
