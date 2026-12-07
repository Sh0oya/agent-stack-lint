# agent-stack-lint

Claude Code, Cursor and Codex configs drift apart. agent-stack-lint finds the drift in CI, without an LLM.

[![CI](https://github.com/Sh0oya/agent-stack-lint/actions/workflows/ci.yml/badge.svg)](https://github.com/Sh0oya/agent-stack-lint/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
[![GitHub Action](https://img.shields.io/badge/GitHub%20Action-available-2088FF?logo=githubactions&logoColor=white)](#github-action)

**agent-stack-lint** is a read-only linter for **AI coding agent configuration** in a repository: `CLAUDE.md`, `AGENTS.md`, `.claude/`, `.mcp.json`, `.cursor/mcp.json` and `.codex/config.toml`. It runs as a CLI or a GitHub Action, needs no model or API key, and reports:

- MCP servers declared twice (the same name, or the same command / URL under two names);
- skills that appear to be unused;
- instructions that seem to contradict each other;
- stale paths (a referenced file, skill, agent or local server script that is no longer there).

It **reports only**. It does not rewrite, move or delete anything, and it has no `--fix`.

Inspired by [Suat Ozkaya (@suatozkaya_dev)](https://x.com/suatozkaya_dev/status/2126082562691104772). This is an independent reimplementation of the idea, not a copy of that repository.

![agent-stack-lint Markdown report: 2 errors and 2 warnings in a table with severity, rule, location and finding, for duplicate MCP servers across .mcp.json, .cursor/mcp.json and .codex/config.toml, and a token written in clear.](https://raw.githubusercontent.com/Sh0oya/agent-stack-lint/main/docs/images/pr-comment.png)

<sub>`agent-stack-lint --format markdown` on the `dup-mcp` test fixture: the body of the comment the Action posts on a pull request.</sub>

## Quick start

```bash
git clone https://github.com/Sh0oya/agent-stack-lint.git
pipx install ./agent-stack-lint        # or: uv tool install ./agent-stack-lint
cd your-project
agent-stack-lint                       # or: agent-stack-lint --path some/dir
```

You get a report on stdout. Use `--format json` for machines and `--format markdown` for a PR comment. Add the [GitHub Action](#github-action) to pull requests to post, and then update, a single comment when something looks off.

Pure Python standard library: no runtime dependencies.

## What it does / does not do

| Does | Does not |
| --- | --- |
| Scans Claude Code, Cursor and Codex config that lives in the repo | Change any of those files |
| Flags duplicate MCP servers, likely-unused skills, simple contradictory rules and broken paths | Guarantee that a skill is truly unused, or that two rules truly conflict |
| Runs as a CLI and as a GitHub Action that comments on the PR | Call a model to "understand" your instructions |
| Reads user-level files (`~/.cursor/mcp.json`, `~/.codex/…`) only when you run it locally | Require those home-directory files in CI |
| Warns if a committed MCP config looks like it has a secret inlined, without printing the value | Rotate secrets, or clean up a team-wide agent setup for you |

## Demo

These are real reports for the fixtures in [`tests/fixtures`](tests/fixtures), and the CI runs the same scans on every push.

A repository whose three tools declare the same `docs` server. Each tool reads its own file, so this is expected and is only an `info`:

```text
$ agent-stack-lint tests/fixtures/clean-repo
agent-stack-lint: 9 files scanned (repository files only)

info     mcp-duplicate-name  .codex/config.toml:1
                             server `docs` is declared with the same definition in
                             .codex/config.toml, .cursor/mcp.json, .mcp.json (one file per tool)
                             -> Nothing to fix if each tool needs it; keep the entries in sync when
                                you change one.

Result: 0 errors, 0 warnings, 1 info
```

Duplicate MCP servers, plus a token written in clear (the value is never shown):

```text
$ agent-stack-lint tests/fixtures/dup-mcp
agent-stack-lint: 4 files scanned (repository files only)

error    mcp-duplicate-name    .cursor/mcp.json:3
                               server `github` has different definitions in .cursor/mcp.json,
                               .mcp.json (each runs `npx`, with different arguments); the tools will
                               start different servers under the same name
                               -> Align the command/arguments or URL, or give the servers different
                                  names.
error    mcp-duplicate-server  .mcp.json:4
                               `docs` in .mcp.json and `docs-search` in .mcp.json start the same
                               server (connects to https://docs.example.com/mcp); Claude Code loads
                               it twice, so every tool of that server is listed twice
                               -> Keep a single entry and update any rule or permission that uses
                                  the other name.
warning  mcp-duplicate-server  .codex/config.toml:1
                               the same server (connects to https://mcp.linear.example/sse) has
                               different names across tools: `linear` in .cursor/mcp.json, `linear-
                               app` in .codex/config.toml
                               -> Use one name everywhere so instructions and permissions refer to
                                  the same server.
warning  inline-secret         .cursor/mcp.json:3
                               server `github`: env `GITHUB_PERSONAL_ACCESS_TOKEN` looks like a
                               secret written in clear; the value is not shown
                               -> Reference an environment variable (`${env:VAR}`) instead of the
                                  value.

Result: 2 errors, 2 warnings, 0 info
```

Stale paths in hooks, MCP servers, `@` imports, links and instructions (shortened):

```text
$ agent-stack-lint tests/fixtures/stale-path
error    stale-path               .claude/settings.json:8
                                  PostToolUse hook: `$CLAUDE_PROJECT_DIR/.claude/hooks/lint-on-
                                  save.sh` does not exist
error    stale-path               .mcp.json:3
                                  server `local-tools`: script `tools/mcp_server.py` does not exist
error    stale-path               CLAUDE.md:3
                                  `@docs/architecture.md` (imported with @) does not exist
warning  stale-mcp-reference      .claude/settings.json:2
                                  `enabledMcpjsonServers` lists `old-search`, which is not defined
                                  in .mcp.json
warning  unknown-skill-reference  CLAUDE.md:6
                                  refers to the `deploy-preview` skill, but there is no
                                  `.claude/skills/deploy-preview/SKILL.md`; it may come from a
                                  plugin or from your user directory, which is not scanned here

Result: 5 errors, 3 warnings, 0 info
```

Rules that seem to contradict each other, in English and in French:

```text
$ agent-stack-lint tests/fixtures/contradictions
warning  contradiction  AGENTS.md:4
                        "Never use pnpm" (AGENTS.md:4) seems to contradict "Always use pnpm"
                        (CLAUDE.md:4)
warning  contradiction  CLAUDE.md:5
                        "Ne lance jamais les migrations en local" (CLAUDE.md:5) seems to contradict
                        "Lance toujours les migrations en local avant de pousser"
                        (.claude/rules/database.md:3)
info     contradiction  CLAUDE.md:3
                        "Never run the full test suite" (CLAUDE.md:3) seems to contradict "Always
                        run the full test suite" (packages/web/CLAUDE.md:3) (different scopes: the
                        more specific file usually wins)

Result: 0 errors, 3 warnings, 1 info
```

On a pull request the Action posts the same findings as one Markdown comment:

> ### agent-stack-lint
>
> ❌ **2 errors, 2 warnings, 0 info** in 4 files (repository files only).
>
> | Severity | Rule | Location | Finding |
> | --- | --- | --- | --- |
> | 🔴 error | `mcp-duplicate-name` | `.cursor/mcp.json:3` | server `github` has different definitions in .cursor/mcp.json, .mcp.json (each runs `npx`, with different arguments); the tools will start different servers under the same name<br>*Align the command/arguments or URL, or give the servers different names.* |
> | 🔴 error | `mcp-duplicate-server` | `.mcp.json:4` | `docs` in .mcp.json and `docs-search` in .mcp.json start the same server (connects to https://docs.example.com/mcp); Claude Code loads it twice, so every tool of that server is listed twice<br>*Keep a single entry and update any rule or permission that uses the other name.* |
> | 🟡 warning | … | … | … |

## GitHub Action

```yaml
# .github/workflows/agent-stack-lint.yml
name: agent-stack-lint
on: pull_request

permissions:
  contents: read
  pull-requests: write      # to post and update the comment

jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - uses: Sh0oya/agent-stack-lint@main
        with:
          fail-on: error           # error (default) | warning | never
          # path: .
          # exclude: vendor third_party
          # comment: "true"
          # comment-when-clean: "false"
```

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Directory to scan. |
| `fail-on` | `error` | Fail the job on `error` findings, on `warning` and worse, or `never`. |
| `comment` | `true` | Post one comment on the pull request and update it on later runs. |
| `comment-when-clean` | `false` | Also post a new comment when nothing is found. An existing comment is always updated, so a fixed PR shows a clean report. |
| `exclude` | | Space-separated directories to skip when looking for `CLAUDE.md` and `AGENTS.md`. |
| `github-token` | `github.token` | Token used for the comment. |

The Action also writes the report to the job summary and exposes `exit-code` as an output. The comment is found by a hidden `<!-- agent-stack-lint -->` marker, so there is only ever one per PR. On forks, where the token is read-only, the comment step fails softly and the lint result still decides the job.

## Commands

```text
agent-stack-lint [PATH] [--path DIR] [--format text|json|markdown] [--fail-on error|warning|never]
                 [--home DIR] [--no-user] [--exclude DIR ...] [--version]
```

| Option | Effect |
| --- | --- |
| `PATH` / `--path` | Repository to scan (default: the current directory). |
| `--format` | `text` (default), `json` (`tool`, `version`, `scanned`, `summary`, `findings`), or `markdown` (the PR comment). |
| `--fail-on` | Exit `1` on errors (default), on warnings and errors, or never. |
| `--no-user` | Do not read user-level files, even locally. |
| `--home DIR` | Read user-level files from `DIR` instead of your home directory (also in CI). |
| `--exclude DIR` | Skip a directory when looking for `CLAUDE.md` / `AGENTS.md` files (repeatable). |

Exit codes: `0` nothing at or above `--fail-on`, `1` findings, `2` the scan could not run (for example, a path that is not a directory).

## Rules

| Rule | Severity | When |
| --- | --- | --- |
| `mcp-duplicate-name` | error | The same server name twice in one file (only the last entry is used), or in two project files with **different** definitions. |
| | warning | A user file repeats a project server with the **same** definition (the user entry is redundant). |
| | info | Two project files for different tools declare the same server with the same definition (each tool reads its own file). |
| `mcp-duplicate-server` | error | The same command + arguments, or the same URL, under two names for one tool: the agent gets every tool twice. Warning when a user file is involved. |
| | warning | The same server under different names for different tools (naming drift). |
| `inline-secret` | warning | An `env` value, header or URL query parameter in a committed MCP config looks like a real secret, or `env` in the committed `.claude/settings.json` does. `info` for user files. The value is never printed. |
| `stale-path` | error | A referenced file is missing: an MCP server script or `cwd`, a hook or `statusLine` command, a Markdown link, a `@path` import in `CLAUDE.md`, or a mention of a `.claude/`, `.cursor/` or `.codex/` path. `info` when the missing file is git-ignored (probably generated). |
| `path-case-mismatch` | error | The path exists only with a different case: it works on Windows and macOS, and breaks on Linux CI runners. |
| `stale-path-mention` | warning | A path in backticks in the instructions does not exist (only when its first folder exists, to skip examples). |
| `stale-mcp-reference` | warning | `enabledMcpjsonServers` / `disabledMcpjsonServers` names a server that is not in `.mcp.json`. |
| `unknown-skill-reference` / `unknown-agent-reference` | warning | The instructions, or an agent's `skills:`, name a skill or subagent that is not in the repository. |
| `unused-skill` | warning | Nothing mentions the skill: not `CLAUDE.md`, `AGENTS.md`, rules, agents, commands, settings or other skills. A heuristic, never a proof. |
| `skill-missing-file` | warning | A folder under `.claude/skills/` has no `SKILL.md`, so it is not loaded. |
| `contradiction` | warning | Two rules in the same scope seem to contradict each other (see below). `info` when one file only applies to a subdirectory or to some paths. |
| `codex-override-shadow` | info | `AGENTS.override.md` and `AGENTS.md` sit in the same folder: Codex reads only the override. |
| `parse-error` / `mcp-config-shape` / `unreadable-file` | error / warning | A config file that cannot be parsed (including duplicate JSON keys), has the wrong shape, or is not UTF-8 text. |

Errors found in user-level files are reported as warnings: the same run in CI would not see them, so they never fail a repository check.

### How the contradiction check works

It is a deterministic keyword heuristic, with no model involved:

1. Instruction files are split into clauses (list items and sentences), outside code blocks.
2. A clause counts only if it has an explicit marker. Prohibitions: *never, do not, don't, must not, should not, avoid*, and in French *ne … jamais / pas, jamais, évite*. Obligations: *always, must, make sure to, remember to, prefer*, and in French *toujours, il faut, privilégie*.
3. What follows the marker is reduced to a verb and an object (articles dropped, simple stemming) and cut at a qualifier such as *before, when, in, against, locally* or *avant, dans*.
4. Two clauses conflict when the polarity is opposite, the verb is the same, the objects match (equal, or one contains the other) and the qualifiers do not scope them apart.

So *"Never run tests in CI"* and *"Always run tests locally"* are not reported, and neither are *"Never use npm"* and *"Always use pnpm"*.

## Files it reads

Only documented locations. Undocumented paths of other tools are out of scope.

- **Claude Code**: `CLAUDE.md` (any folder), `CLAUDE.local.md`, `.claude/CLAUDE.md`, `.claude/settings.json`, `.claude/settings.local.json`, `.claude/rules/`, `.claude/agents/`, `.claude/commands/`, `.claude/skills/<name>/SKILL.md` and the project `.mcp.json`. Locally also `~/.claude/settings.json`, `~/.claude/CLAUDE.md`, `~/.claude/skills/` and `~/.claude/agents/` (`CLAUDE_CONFIG_DIR` is honoured). See the [memory](https://code.claude.com/docs/en/memory), [MCP](https://code.claude.com/docs/en/mcp), [settings](https://code.claude.com/docs/en/settings) and [skills](https://code.claude.com/docs/en/skills) docs.
- **Cursor**: `.cursor/mcp.json`, and locally `~/.cursor/mcp.json` ([Cursor MCP](https://cursor.com/docs/mcp)). Cloud Agents do not read `~/.cursor/mcp.json`.
- **Codex**: `AGENTS.md` / `AGENTS.override.md` in any folder ([docs](https://learn.chatgpt.com/docs/agent-configuration/agents-md)), `[mcp_servers.*]` in the project `.codex/config.toml`, and locally `~/.codex/AGENTS.override.md` or `~/.codex/AGENTS.md` and `~/.codex/config.toml` ([config basics](https://learn.chatgpt.com/docs/config-file/config-basic); `CODEX_HOME` is honoured). Codex loads a project's config only when the project is trusted.

`node_modules`, `.git`, virtual environments and build folders are skipped. **User-level files are never read when `CI` or `GITHUB_ACTIONS` is set**, so CI never needs `~/.claude`, `~/.cursor` or `~/.codex`. Pass `--home DIR` to point at a test home directory on purpose.

## Limits

- Unused-skill and contradiction checks are **heuristics**. A skill can be useful without being named in `CLAUDE.md`: Claude can pick it from its description. Two rules can look opposite and still be fine in context. Read the findings before you delete anything.
- Skills, agents and MCP servers that come from plugins are not visible, so a reference to them is a warning, never an error.
- `.gitignore` support is a simple subset (names, `dir/`, `/anchored` and globs), used only to soften findings about generated files.
- CI only sees what is in the repository. A problem that exists only in your home directory will not fail a pull request.

## FAQ

### How do I find duplicate MCP servers across Claude Code, Cursor and Codex?

Run `agent-stack-lint` at the root of the repository. It compares the servers in `.mcp.json`, `.cursor/mcp.json` and `.codex/config.toml` (plus the user-level files when run locally) by name, by command and arguments, and by URL. The same name with two definitions is an error, and so is the same server under two names for one tool, since the agent then lists every tool of that server twice.

### How do I check `CLAUDE.md` and `AGENTS.md` for contradicting instructions?

The `contradiction` rule pairs clauses that carry an explicit marker (*never*, *always*, *must not*, and the French equivalents) and share a verb and an object, such as "Never use pnpm" and "Always use pnpm". It is a keyword heuristic, so read each finding before you change a rule. Details in [How the contradiction check works](#how-the-contradiction-check-works).

### How do I find Claude Code skills that are never used?

The `unused-skill` rule lists skills under `.claude/skills/` that nothing mentions: not `CLAUDE.md`, `AGENTS.md`, rules, agents, commands, settings or other skills. Claude can still pick a skill from its description, so treat the finding as a hint, never a proof.

### Does it change or delete any file?

No. It only reads, and a test checks that a scan leaves every file byte-for-byte unchanged. There is no `--fix`.

### Does it call an LLM or need an API key?

No. Every check is deterministic Python code from the standard library, so the same files always give the same report, and the CLI works offline.

### Can I run it in CI without my home directory?

Yes. User-level files (`~/.claude`, `~/.cursor`, `~/.codex`) are never read when `CI` or `GITHUB_ACTIONS` is set, so the result depends only on the repository. Pass `--home DIR` to scan a test home directory on purpose.

## Development

```bash
python -m pip install -e ".[dev]"
pytest -q          # unit tests + one fixture repository per finding type
ruff check .
agent-stack-lint --exclude tests/fixtures
```

The fixtures (`clean-repo`, `dup-mcp`, `stale-path`, `unused-skill`, `contradictions`, `codex-override`, `broken-config`, `empty-repo` and a fake `home/`) contain only obviously fake values. A test checks that a scan leaves every file byte-for-byte unchanged.

## Related tools

Part of a set of three small tools for AI coding agents, by the same author. The other two:

- [agent-secrets-hooks](https://github.com/Sh0oya/agent-secrets-hooks): Claude Code hooks that let the agent see environment variable names, never their values.
- [mcp-contract-ci](https://github.com/Sh0oya/mcp-contract-ci): fail a pull request when an MCP server's tool contract (names and schemas) regresses.

## Credits

The idea of a cleanup audit that reports unused skills, duplicate MCP servers, contradicting instructions and stale paths, and that touches nothing, comes from **Suat Ozkaya** ([@suatozkaya_dev](https://x.com/suatozkaya_dev)):

- Post: https://x.com/suatozkaya_dev/status/2126082562691104772
- Original repository (MIT, copyright 2026 Suat Ozkaya): https://github.com/ozkayas/agentic-repo-lint

This project reimplements the approach as a CLI and a GitHub Action, including Cursor's documented MCP files. It is not affiliated with the original author.

## Licence

MIT License. Copyright (c) 2026 Mathieu Haye.

## Français

Un linter en lecture seule pour la configuration d'agents (Claude Code, Cursor, Codex) : MCP en double, skills apparemment inutilisés, règles qui semblent se contredire, chemins périmés. Il **signale**, il ne modifie aucun fichier. Les détections « skill inutilisé » et « contradiction » sont des heuristiques. L'idée vient de @suatozkaya_dev ; ce dépôt est une réimplémentation, pas une copie de son skill.

Need this cleaned up across a team's agents and wired into their actual tools? That's the kind of work I do: [mathieuhaye.fr](https://mathieuhaye.fr)
