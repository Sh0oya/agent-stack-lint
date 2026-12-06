"""Instructions that seem to contradict each other: a deterministic keyword heuristic.

How it works (also in the README):

1. Instruction files are split into clauses (list items and sentences), outside code blocks.
2. A clause counts only if it has an explicit marker. Prohibitions: never, do not, don't, must not,
   should not, avoid; French "ne ... jamais/pas", "jamais", "évite". Obligations: always, must,
   make sure to, be sure to, remember to, prefer; French "toujours", "il faut", "privilégie".
3. What follows the marker is reduced to a verb and an object (articles dropped, crude stemming), and
   cut at a qualifier word such as "before", "when", "in", "locally" or "avant", "dans".
4. Two clauses conflict when the polarity is opposite, the verb is the same, the objects match (equal,
   or one contains the other), and their qualifiers do not scope them apart (same qualifier, or at
   least one has none). "Never run tests in CI" vs "Always run tests locally" is not reported.

Same-scope conflicts are warnings. A conflict with a file that only applies to a subdirectory, to some
paths (rules with `paths:`), or with a user-level file is reported as info: overriding is how nested
instructions are meant to work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .model import INFO, PROJECT, WARNING, Doc, Finding, Workspace

KINDS = {"claude-md", "agents-md", "rule", "user-claude-md", "codex-global"}
MAX_QUOTE = 90  # characters of a rule quoted in a finding

_NEG = [
    r"\b(?:never|do\s+not|don't|dont|must\s+not|mustn't|must\s+never|should\s+not|shouldn't|should\s+never|avoid)"
    r"\s+(?P<rest>.+)",
    r"\bne\s+jamais\s+(?P<rest>.+)",
    r"\bne\s+pas\s+(?P<rest>.+)",
    r"\bne\s+(?P<verb>[\w\-àâçéèêëîïôûùüÿœ]+)\s+(?:jamais|pas|plus)\b\s*(?P<rest>.*)",
    r"\bn'(?P<verb>[\w\-àâçéèêëîïôûùüÿœ]+)\s+(?:jamais|pas|plus)\b\s*(?P<rest>.*)",
    r"\bjamais\s+(?:de\s+|d')?(?P<rest>.+)",
    r"\b[ée]vite[rz]?\s+(?:de\s+|d')?(?P<rest>.+)",
]
_POS = [
    r"\b(?:always|must\s+always|should\s+always|must|make\s+sure\s+(?:to|you)|be\s+sure\s+to|remember\s+to|prefer)"
    r"\s+(?P<rest>.+)",
    r"\bil\s+faut\s+(?:toujours\s+)?(?P<rest>.+)",
    r"\btoujours\s+(?P<rest>.+)",
    r"\b(?P<verb>[\w\-àâçéèêëîïôûùüÿœ]+)\s+toujours\b\s*(?P<rest>.*)",
    r"\bprivil[ée]gie[rz]?\s+(?P<rest>.+)",
]
_NEG_RE = [re.compile(p) for p in _NEG]
_POS_RE = [re.compile(p) for p in _POS]
_MARKER_AHEAD = (
    r"(?=(?:always|never|do not|don't|must|should|avoid|prefer|make sure|be sure|remember|"
    r"toujours|jamais|ne|n'|il faut|évite|privilégie)\b)"
)
_CLAUSE_SPLIT = re.compile(r"\s*(?:,|\bbut\b|\bmais\b|\band\b|\bet\b|\bthen\b|\bpuis\b)\s+" + _MARKER_AHEAD)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+")
_TOKEN = re.compile(r"[a-z0-9àâçéèêëîïôûùüÿœ_+#./-]+")
_FENCE = re.compile(r"^\s*(```|~~~)")

_SKIP_LEADING = {"to", "you", "ever", "always", "please", "de", "d", "jamais", "toujours", "pas", "be", "ever,"}
_STOP = {
    "the", "a", "an", "any", "all", "every", "each", "your", "our", "their", "my", "its", "this", "that", "these",
    "those", "it", "them", "of", "some", "le", "la", "les", "l", "un", "une", "des", "du", "de", "d", "ton", "ta",
    "tes", "votre", "vos", "notre", "nos", "ce", "cet", "cette", "ces", "tout", "tous", "toutes",
}  # fmt: skip
_BOUNDARY = {
    "before", "after", "when", "whenever", "unless", "if", "until", "while", "in", "on", "inside", "outside",
    "during", "for", "with", "without", "because", "since", "so", "as", "except", "locally", "remotely", "by",
    "from", "via", "using", "to", "into", "onto", "than", "then", "and", "or", "but", "against", "at", "over",
    "under", "within", "across", "through", "toward", "towards", "per", "first", "only", "avant",
    "après", "apres", "contre", "chez", "seulement", "uniquement",
    "quand", "lorsque", "si", "sauf", "dans", "sur", "pour", "avec", "sans", "en", "pendant", "parce", "puis",
    "et", "ou", "mais", "vers", "à", "au", "aux",
}  # fmt: skip


def stem(word: str) -> str:
    word = word.lower().strip(".,:;!?\"'()[]")
    for suffix in ("ing", "ed", "es", "s", "er", "ez"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 2:
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 2:
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouy":
        word = word[:-1]
    return word


@dataclass(frozen=True)
class Statement:
    doc: Doc
    line: int
    text: str
    negative: bool
    verb: str
    obj: frozenset[str]
    qualifier: tuple[str, ...]


def _clean(line: str) -> str:
    line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line)
    line = re.sub(r"^\s*>\s?", "", line)
    line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = line.replace("**", "").replace("__", "").replace("`", "")
    line = re.sub(r"(?<!\w)[*_](\S[^*_]*\S|\S)[*_](?!\w)", r"\1", line)
    return line.replace("’", "'").replace("‘", "'").strip()


def _analyse(clause: str) -> tuple[bool, str, str] | None:
    lowered = clause.lower()
    best: tuple[int, int, bool, re.Match[str]] | None = None
    for negative, patterns in ((True, _NEG_RE), (False, _POS_RE)):
        for pattern in patterns:
            match = pattern.search(lowered)
            if not match:
                continue
            # Earliest marker wins; on a tie, the longer match (e.g. "must not" over "must").
            candidate = (match.start(), -(match.end() - match.start()), negative, match)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
    if best is None:
        return None
    match = best[3]
    verb = match.groupdict().get("verb") or ""
    return best[2], verb, match.group("rest")


def _statement(doc: Doc, line: int, clause: str) -> Statement | None:
    analysed = _analyse(clause)
    if analysed is None:
        return None
    negative, verb, rest = analysed
    tokens = [t.strip(".,:;!?") for t in _TOKEN.findall(rest)]
    tokens = [t for t in tokens if t]
    if not verb:
        while tokens and tokens[0] in _SKIP_LEADING:
            tokens.pop(0)
        if not tokens:
            return None
        verb, tokens = tokens[0], tokens[1:]
    obj: list[str] = []
    qualifier: list[str] = []
    target = obj
    for token in tokens:
        if target is obj and token in _BOUNDARY:
            target = qualifier  # the scope word itself is part of the qualifier ("in ci", "locally")
        elif token in _STOP:
            continue
        target.append(stem(token))
    return Statement(
        doc, line, clause.strip().rstrip(".;:,!? "), negative, stem(verb), frozenset(obj), tuple(qualifier[:8])
    )


def statements(doc: Doc) -> list[Statement]:
    result: list[Statement] = []
    in_fence = False
    for number, raw in enumerate(doc.text.split("\n"), start=1):
        if number < doc.body_line:
            continue
        if _FENCE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence or raw.lstrip().startswith(("#", "|", "<!--")):
            continue
        line = _clean(raw)
        if not line:
            continue
        for sentence in _SENTENCE_SPLIT.split(line):
            for clause in _CLAUSE_SPLIT.split(sentence):
                statement = _statement(doc, number, clause)
                if statement is not None:
                    result.append(statement)
    return result


def _conflict(a: Statement, b: Statement) -> bool:
    if a.negative == b.negative or a.verb != b.verb:
        return False
    if a.obj != b.obj:
        if not a.obj or not b.obj or not (a.obj <= b.obj or b.obj <= a.obj):
            return False
    # An unqualified rule covers every case; two qualified rules conflict only when one scope
    # starts with the other ("en local" / "en local avant de pousser").
    shorter, longer = sorted((a.qualifier, b.qualifier), key=len)
    return longer[: len(shorter)] == shorter


def _effective_dir(doc: Doc, root: Path) -> Path:
    """Where a file applies from: rules and .claude/CLAUDE.md apply to the whole project."""
    if doc.kind == "rule" or (doc.path.parent.name == ".claude" and doc.path.parent.parent == root):
        return root
    return doc.directory


def _scope(a: Doc, b: Doc, root: Path) -> str | None:
    """'same', 'nested' (one overrides the other) or None (never apply together)."""
    if a.scope != b.scope:
        return "nested"
    if a.frontmatter.get("paths") or b.frontmatter.get("paths"):
        return "nested"
    dir_a, dir_b = _effective_dir(a, root), _effective_dir(b, root)
    if dir_a == dir_b:
        if a.directory == b.directory and {a.path.name, b.path.name} == {"AGENTS.md", "AGENTS.override.md"}:
            return "nested"
        return "same"
    if dir_a in dir_b.parents or dir_b in dir_a.parents:
        return "nested"
    return None


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_QUOTE else text[: MAX_QUOTE - 3] + "..."


def run(ws: Workspace) -> list[Finding]:
    docs = [d for d in ws.docs if d.kind in KINDS]
    all_statements = [s for d in docs for s in statements(d)]
    findings: list[Finding] = []
    seen: set[tuple] = set()
    for i, a in enumerate(all_statements):
        for b in all_statements[i + 1 :]:
            if not _conflict(a, b):
                continue
            scope = _scope(a.doc, b.doc, ws.root)
            if scope is None:
                continue
            key = (a.doc.display, a.line, b.doc.display, b.line)
            if key in seen:
                continue
            seen.add(key)
            neg, pos = (a, b) if a.negative else (b, a)
            severity = WARNING if scope == "same" and a.doc.scope == PROJECT else INFO
            note = "" if severity == WARNING else " (different scopes: the more specific file usually wins)"
            findings.append(
                Finding(
                    "contradiction",
                    severity,
                    a.doc.display,
                    f'"{_short(neg.text)}" ({neg.doc.display}:{neg.line}) seems to contradict '
                    f'"{_short(pos.text)}" ({pos.doc.display}:{pos.line}){note}',
                    "Keep one rule, or scope both (for example 'in CI' / 'locally'). "
                    "This is a keyword heuristic: read both lines in context first.",
                    a.line,
                )
            )
    return findings
