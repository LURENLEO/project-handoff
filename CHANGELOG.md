# Changelog

## v2.0.0 (2026-11-29)

Protocol 1.2 (backward-compatible with 1.0/1.1 packages). Major overhaul of Agent Skill ergonomics, capture performance, and storage architecture.

**Added**

- **Two capture modes (`--mode session|full`)**: `save` and `quick` now default to fast, lightweight `session` mode (captures Git metadata, full index metadata, dirty/staged/untracked files, and live Git summaries in sub-second time without duplicating untouched repo bytes). Pass `--mode full` for byte-exact cross-machine snapshots and `export`/`restore`.
- **One-command ergonomic `save` & compact context**: `save` accepts inline CLI flags (`--goal`, `--done`, `--in-progress`, `--decision`, `--pitfall`, `--constraint`, `--auth`, `--next`, `--verify`, `--verify-status`, `--gap`), compact JSON files (`assets/context.compact.example.json`), or `--context -` stdin — automatically expanding into canonical `state.json` while preserving prior stable IDs across sessions.
- **First-class Pitfalls / Dead Ends**: `--pitfall` / `pitfalls` records failed approaches so receiving agents never repeat dead ends, highlighted in `SUMMARY.md`, `report`, and `resume`.
- **Automatic workspace & Git context**: every snapshot now automatically collects `changed_files` (staged/unstaged/untracked/deleted/conflicted), `diff_stat`, bounded redacted `diff_preview`, `recent_commits`, and detected project instruction files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `.windsurfrules`, `.github/copilot-instructions.md`, `.agents/rules/*.md`).
- **Store-level shared object pool (`.handoff/objects/<ab>/<sha256>`)**: local snapshots deduplicate blobs across snapshots and streams (`payload_storage: "shared"`), while `export` still writes fully self-contained inline ZIP archives (`payload_storage: "inline"`).
- **Real chain & object GC (`gc --prune-chain`)**: `gc` can now safely prune older ancestors on the main `CURRENT` chain while always protecting `CURRENT`, and sweeps unreferenced blobs from `.handoff/objects/`.
- **Auto-resolved entry points**: `--root` defaults to `.` and `--snapshot` defaults to the active stream's `CURRENT.json` across `resume`, `diff`, `verify`, `report`, and `export` (eliminating Windows-broken `*` globs and extra `inspect` round trips).
- **Complete single-call `resume` & unified Markdown rendering**: `resume` returns `constraints`, `authorization`, `work_items`, `in_progress`, `decisions`, `pitfalls`, `next_steps`, `validation`, `git_summary`, `drift_summary`, and `instruction_files` in one call. `SUMMARY.md` now renders clean Markdown (sharing the renderer with `report --lang auto|zh|en --portable`).
- **Multi-host `doctor`**: detects Antigravity, Claude Code, Codex, Cursor, Windsurf, ZCode, project rule files, `.handoff/` Git-ignore status (recommending `.git/info/exclude`), and store disk usage stats.

**Changed & Fixed**

- **50x+ faster `full` Git capture**: replaced per-object `git cat-file` subprocess spawns (2×N) with batched `git cat-file --batch-check` + `git cat-file --batch` (2 subprocesses total).
- **UTF-8 CLI stdout**: switched `handoff.py` JSON output to `ensure_ascii=False` with `reconfigure(encoding="utf-8")` so CJK text is readable and avoids 3–6× LLM token inflation.
- **Fixed `draft` self-inflicted fingerprint mismatch**: `draft` now defaults to `.handoff/.drafts/context.draft.json` (excluded from capture), inherits prior snapshot entries/IDs, defaults to `--format compact`, and scaffolds complete subfields in `--format full`.
- **Fixed redaction false positives & alert fatigue**:
  - `.env.example` / `.env.sample` / `.env.template` are no longer excluded by filename (content still scanned for literal secrets).
  - `redact.json` `allow_globs` now applies before `sensitive_path()` so test fixtures like `tests/fixtures/*.pem` can be allowlisted.
  - `clean_text()` only redacts literal `HARD_PATTERNS` (and requires 12+ chars after `Bearer `) so normal code prose like `api_key = config[...]` is never mangled into `[REDACTED]`.
  - Review-only gaps (`secret_suspicious`, `secret_allowlisted`) remain visible in `gaps` without degrading `readiness` to `conditional`.
- **Redesigned `SKILL.md` and READMEs**: clear 2-workflow decision tree, explicit script path resolution guidance, real Session A → Session B walkthrough, and clean portable relay example without local machine paths.

## v1.1.0 (2026-09-29)

Protocol 1.1. Package format stays 1.0-compatible.

**Added**

- `quick --root <project> --note "<text>"`: one-command low-friction save; full three-layer Git capture with semantic coverage honestly marked unknown.
- `draft --root <project> [--out context.draft.json]`: generates a context skeleton with mechanical facts pre-filled and semantic domains as explicit TODO placeholders; `save` refuses drafts until every placeholder is replaced (exit code 2 lists unfinished domains).
- `diff --snapshot <entry> --root <project> [--limit N]`: read-only drift details since a snapshot (per-file changes + Git-level changes); writes no receipt, performs no identity corroboration. Same drift computation as `resume`.
- `gc --root <project> [--keep-last N] [--older-than DAYS] [--prune-staging] --dry-run|--apply`: prunes orphaned snapshots and stale staging transactions under a writer lock. The CURRENT ancestor chain and receipts are never removed.
- `report --snapshot <entry> [--out HANDOFF.md] [--stdout]`: deterministic human-readable handoff document rendered from `state.json` (work items, next-step checklist, how to resume). `--stdout` is a documented human-readable exception like `--help`.
- `doctor [--root <project>]`: environment self-check — Python/Git versions, skill installation paths across hosts, detected clients, and store health (CURRENT verification, stale locks, staging leftovers) with remediation hints.
- Three-tier secret filtering: literal credential shapes are excluded (unchanged); assignment-shaped matches (`api_key = config[...]`) are now kept but flagged as `secret_suspicious` review gaps instead of blocking restore; `.handoff/redact.json` supports `allow_globs` (flagged `secret_allowlisted`) and `strict`.
- Exit code 1 for unexpected internal errors; stdout still emits exactly one JSON document (protocol contract preserved on any failure path).
- `readiness` gains `not_applicable` for helper commands that declare no continuation (draft/diff/gc/report/doctor).
- Deterministic release packaging (`tests/package_skill.py`) and a tag-triggered release workflow with SHA256SUMS.

**Fixed**

- Unexpected exceptions no longer break the single-JSON stdout contract.
- `store.save` validated and re-validated the context redundantly; validation now runs once with continuity checked separately.
- `portability.baseline_check` rebuilt the baseline OID set per object (quadratic); now built once.
- Writer-lock release no longer masks the operation result when the lock file is removed externally.
- `core.hooksPath=/dev/null` is only set on POSIX (it is not a valid Windows path; hooks were never invoked anyway).
- Manifest `tool_version` now tracks the tool release (1.1.0) separately from the package `schema_version` (1.0.0).

## v1.0.0 (2026-09-27)

Initial release.

- `save` / `verify` / `inspect` / `resume` / `export` / `restore` CLI with single-JSON stdout contract and documented exit codes.
- Three-layer Git state capture (HEAD, index, working tree, untracked files) with raw-byte payloads, SHA-256 deduplication, and Git-OID re-verification.
- Immutable snapshots, atomic `CURRENT.json` publication, crash-safe staging with fault-injection test coverage.
- Resume identity corroboration, receipts, drift reporting, and validation freshness.
- ZIP export/restore with path-traversal, collision, and zip-bomb protections; restore only into empty directories.
- 22 integration tests on Windows and Ubuntu CI.
