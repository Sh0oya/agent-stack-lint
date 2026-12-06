"""Skills that nothing mentions (a heuristic, never a proof) and skill folders without SKILL.md."""

from __future__ import annotations

import json
import re

from .model import WARNING, Finding, Workspace


def _mention_pattern(name: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(name) + r"(?![A-Za-z0-9_-])", re.I)


def run(ws: Workspace) -> list[Finding]:
    findings: list[Finding] = []
    for name, skill in sorted(ws.skills.items()):
        if skill.doc is None:
            findings.append(
                Finding(
                    "skill-missing-file",
                    WARNING,
                    skill.display + "/",
                    f"skill folder `{name}` has no SKILL.md, so Claude Code does not load it as a skill",
                    "Add a SKILL.md (with a `description`), or remove the folder if it is a leftover.",
                )
            )
            continue
        corpus = [d.text for d in ws.docs if d.owner != name]
        corpus += [json.dumps(s.data) for s in ws.settings]
        patterns = [_mention_pattern(n) for n in {name, *skill.aliases}]
        if any(p.search(text) for p in patterns for text in corpus):
            continue
        findings.append(
            Finding(
                "unused-skill",
                WARNING,
                skill.doc.display,
                f"skill `{name}` is not mentioned in CLAUDE.md, AGENTS.md, rules, agents, commands, settings or "
                "other skills. Claude can still pick a skill from its description, so this does not prove it is "
                "unused",
                "If it is still useful, say when to use it in CLAUDE.md; otherwise consider removing it. "
                "Nothing was changed.",
                1,
            )
        )
    return findings
