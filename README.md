# Project Handoff

[![Tests](https://github.com/LURENLEO/project-handoff/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/LURENLEO/project-handoff/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![GitHub release](https://img.shields.io/github/v/release/LURENLEO/project-handoff)](https://github.com/LURENLEO/project-handoff/releases)

English · [简体中文](README_zh.md)

**Fast, structured, verifiable handoffs for AI coding agents — lightweight session memory by default, byte-exact cross-machine archives when you need them.**

When your context window fills up, a session dies, or you switch between coding agents (Claude Code, Codex, Antigravity, Cursor), the code on disk is usually still there — what you lose is **working memory** (where the half-finished edit stopped, dead ends already tried, constraints, and whether anything drifted since). And when you *do* move uncommitted work to another machine, `git stash` flattens staged/unstaged state while `WIP` commits pollute history.

Project Handoff solves both with two explicit modes in one zero-dependency Python 3.11+ CLI + [Agent Skill](project-handoff/SKILL.md):

- **Default `session` mode (local handoff, <1s)**: 1-command save captures structured working memory (goal, done, exact in-progress anchor, **pitfalls/dead ends**, decisions, next step) alongside live Git anchors (`HEAD`, index, dirty/untracked files, `diff --stat`, recent commits, project rule files) without duplicating untouched repo bytes.
- **Optional `full` mode (cross-machine / archive)**: captures **Git HEAD, index, working tree, and untracked files byte-for-byte** via `git cat-file --batch` into a deduplicated hash-chained object pool (`.handoff/objects/`), ready for tamper-evident `export` / empty-dir `restore`.

No model API, no database, no background service.

## What a real handoff looks like

**1. End of Session A** — tell your agent *"hand off current progress"* (it runs one command):

```text
python <skill>/scripts/handoff.py save --root . \
  --goal "Finish JWT refresh middleware and fix 401 retry race" \
  --done "Implemented single-flight refresh lock in auth/client.py" \
  --in-progress "auth/middleware.py:84 still swallows TokenExpiredError" \
  --decision "Single-flight asyncio.Lock prevents duplicate refresh storms" \
  --pitfall "Do NOT call session.refresh() inside retry hook — causes infinite recursion (tried & reverted)" \
  --constraint "Keep AuthClient.login() public signature unchanged" \
  --next "Propagate TokenExpiredError in auth/middleware.py:84 and run pytest tests/test_auth.py" \
  --verify "pytest tests/test_auth.py" --verify-status failed
```

**2. Start of Session B** — tell the new agent *"resume and continue"* (it runs one command — no snapshot path guessing, no globs):

```text
python <skill>/scripts/handoff.py resume --root .
```

In **one JSON call**, the receiving agent receives:
- Verified integrity + exact drift summary since handoff (preserving any edits you made in between)
- `current_goal`, `constraints`, `in_progress`, **`pitfalls` (do-not-retry list)**, `decisions`, `next_steps`, `validation` (with live `freshness`: `current`/`stale`/`unknown`)
- Auto-collected `git_summary` (changed files, `diff --stat`, recent commits) and live `instruction_files` (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`)
- And starts executing the first valid `next_steps` item in the same turn.

See a rendered report sample in [examples/relay/HANDOFF.example.md](examples/relay/HANDOFF.example.md).

## How it works

```mermaid
flowchart LR
    A[Agent Session A] -->|"save (1 command)"| B[".handoff/ store"]
    B --> C["Shared object pool (.handoff/objects/)"]
    B --> D["Immutable snapshot (manifest + state + SUMMARY.md)"]
    E[Agent Session B] -->|"resume (auto-resolves CURRENT)"| D
    D -->|"--mode full → export / restore"| F[Another machine or empty dir]
```

Every snapshot is double-checked for capture consistency, published atomically via `CURRENT.json` → manifest SHA-256 → file & shared-object SHA-256 (plus Git OID re-hashing in `full` mode), and reports three independent axes: `integrity`, `readiness`, and `portability`.

## Why not the alternatives?

| | Plain `HANDOFF.md` | Built-in `/compact` | `git stash` / `WIP` | Project Handoff |
|---|---|---|---|---|
| Cross-agent & cross-session | Manual | Same session only | Code only | **Yes** (any SKILL.md host or CLI) |
| Structured memory + pitfalls + next actions | Freeform prose | Lossy summary | No | **Yes** (1-command inline or compact JSON) |
| Auto Git status / diff anchors & drift detection | No | No | Manual diff | **Yes** (exact file + Git layer drift) |
| Validation freshness (separates past pass vs current code) | No | No | No | **Yes** (`current` / `stale` / `unknown`) |
| Byte-exact staged/unstaged/untracked cross-machine transfer | No | No | Flattens or pollutes history | **Yes** (`--mode full` + `export`/`restore`) |
| Never executes historical commands or overwrites dirs | N/A | N/A | Can conflict | **Yes** (read-only verify; restore to empty dir only) |

## Quick start

Install by copying `project-handoff/` into your host's skill directory (e.g. `~/.agents/skills/project-handoff`, `~/.claude/skills/project-handoff`, or `~/.gemini/config/skills/project-handoff`), or download a verified release ZIP from [Releases](https://github.com/LURENLEO/project-handoff/releases).

```text
# 0. Self-check environment, hosts, .handoff git-ignore, and store health
python <skill>/scripts/handoff.py doctor --root .

# 1a. Recommended 1-command structured handoff (lightweight session mode, <1s)
python <skill>/scripts/handoff.py save --root . \
  --goal "Implement parser error recovery" \
  --in-progress "parser.py:parse_stmt stops on first unexpected token" \
  --pitfall "Recursive backtracking blew up on nested blocks" \
  --next "Add synchronization tokens in parser.py and run pytest" \
  --verify "pytest tests/test_parser.py"

# 1b. Or pipe compact JSON via stdin (no temp file needed)
python <skill>/scripts/handoff.py save --root . --context - < handoff.json

# 1c. Ultra-fast checkpoint (minimal semantics + auto Git summary)
python <skill>/scripts/handoff.py quick --root . --note "Parser half wired; tests not run yet"

# 2. Next session / next agent (auto-resolves CURRENT.json — Windows-safe, no globs!)
python <skill>/scripts/handoff.py resume --root .
python <skill>/scripts/handoff.py diff --root .

# 3. Human-readable report (auto-detects EN/ZH; great for PRs/issues)
python <skill>/scripts/handoff.py report --root . --out HANDOFF.md

# 4. Cross-machine transfer (opt-in byte-exact full mode)
python <skill>/scripts/handoff.py save --root . --mode full --goal "..." --next "..."
python <skill>/scripts/handoff.py export --root . --mode source --output handoff.zip
python <skill>/scripts/handoff.py restore --archive handoff.zip --target ./restored-empty-dir --apply
```

## Commands

| Command | Purpose |
|---|---|
| `save` | Save handoff via inline flags (`--goal`/`--done`/`--in-progress`/`--pitfall`/`--next`) or `--context <file\|->` (`--mode session\|full`, default `session`) |
| `quick --note "…"` | One-line checkpoint with auto Git summary and honest `unknown`/`partial` semantic coverage |
| `resume` | Auto-resolve `CURRENT.json`, verify hashes, corroborate identity, report drift + full focused context, write receipt (never runs project commands) |
| `diff` | Read-only file + Git drift summary since snapshot (no receipt) |
| `report` | Deterministic Markdown briefing (`--lang auto\|zh\|en`, `--portable`, `--out` or `--stdout`) |
| `verify` | Verify manifest, files, shared objects, and Git OIDs |
| `inspect` | List snapshots, streams, orphans, incomplete staging transactions, and shared object count |
| `draft` | Generate editable compact/full scaffold inside `.handoff/.drafts/` (inherits prior snapshot, never pollutes project root) |
| `export` / `restore` | Portable standalone ZIP export (`--mode full` snapshot) and safe empty-directory restore |
| `gc` | Prune orphans, staging, and (with `--prune-chain --keep-last N`) older chain history + unreferenced `.handoff/objects/` blobs |
| `doctor` | Check Python/Git, skill install locations, hosts, project rule files, `.handoff` Git-ignore status, and store disk usage |

All commands emit a single UTF-8 JSON document (`ensure_ascii=False`) on stdout; the only human-readable exceptions are `--help` and `report --stdout`. `--root` defaults to `.` and `--snapshot` defaults to the active stream's `CURRENT.json`.

## Compatibility

Follows the open [SKILL.md](project-handoff/SKILL.md) format; the CLI also runs standalone anywhere Python 3.11+ is installed.

| Host | Skill Install Path | Project Rules Detected |
|---|---|---|
| Antigravity | `~/.gemini/config/skills/` or project `.agents/skills/` | `GEMINI.md`, `AGENTS.md`, `.agents/rules/*.md` |
| Claude Code | `~/.claude/skills/` or project `.claude/skills/` | `CLAUDE.md`, `AGENTS.md` |
| Codex | `~/.agents/skills/` or `~/.codex/skills/` | `AGENTS.md` |
| Cursor / Windsurf | `~/.cursor/skills/` or `~/.agents/skills/` | `.cursorrules`, `.windsurfrules` |
| ZCode | `~/.zcode/skills/` or `~/.agents/skills/` | `AGENTS.md` |
| Any other agent | CLI only (`scripts/handoff.py`) | JSON stdout, zero LLM needed |

## Try it without your own project

Try `verify`, `restore`, and `resume` on the included [example source archive](examples/relay/source.zip) ([instructions](examples/relay/README.md)), or generate a fresh relay fixture:

```text
python project-handoff/tests/make_example.py --output <new-directory>
```

## Development and testing

```text
python project-handoff/tests/run_checks.py --report test-results.json
```

Integration tests run on Windows and Ubuntu via GitHub Actions: `session` and `full` capture modes, batch Git object reading, compact & canonical context normalization, shared object pool deduplication & GC, fault injection at every publish step, hard-crash recovery, concurrent locks, path traversal / collision / zip-bomb rejection, merge-conflict stages, submodules, LFS pointers, and cross-platform restore. Install optional `jsonschema` to enable schema validation tests. See [docs/validation.md](docs/validation.md).

## Security, redaction, and boundaries

- **Credentials**: Literal credential shapes (private key blocks, `sk-`/`ghp_`/`AKIA` tokens, URL credentials, long `Bearer` tokens) are excluded from payloads and redacted in text. Assignment-shaped code (`api_key = config[...]`) is kept as a `secret_suspicious` review note without blocking `readiness` or `portability` or mangling prose. Common templates (`.env.example`, `.env.template`) are not blocked by filename (still content-scanned). Configure `<store>/redact.json` (`{"allow_globs": [...], "strict": false}`) to customize.
- **Git hygiene**: Default storage is `.handoff/`. The tool never modifies tracked `.gitignore`; add `.handoff/` to `.git/info/exclude` (local only) or `.gitignore` as appropriate (`doctor --root .` checks this for you).
- **Boundaries**: `source` export preserves HEAD as a shallow boundary (full Git history, refs, reflog, external services, and env vars are out of scope). Hashes prove integrity, not origin — treat imported packages as untrusted data.

## License

Distributed under the [MIT License](LICENSE).
