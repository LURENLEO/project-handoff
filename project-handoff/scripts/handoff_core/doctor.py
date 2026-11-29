"""Environment, host, git-ignore, and storage health self-check with actionable remediation hints."""
import os
import shutil
import sys
from pathlib import Path
from .collect import detect_instruction_files, git_info
from .common import HandoffError, result, run_git
from .store import locate
from .validate import verify_snapshot

SKILL_DIRS = (
    (".agents", "skills"),
    (".claude", "skills"),
    (".codex", "skills"),
    (".gemini", "config", "skills"),
    (".gemini", "antigravity", "skills"),
    (".cursor", "skills"),
    (".zcode", "skills"),
)
HOST_ENV = {
    "Antigravity": ("ANTIGRAVITY_HOME", "AGY_HOME", "AGY_SESSION_ID"),
    "Claude Code": ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"),
    "Codex": ("CODEX_HOME",),
    "Cursor": ("CURSOR_TRACE_ID",),
    "Windsurf": ("WINDSURF_HOME",),
    "ZCode": ("ZCODE_HOME", "ZCODE_ENTRYPOINT"),
}
INSTALL_HINT = (
    "Copy the project-handoff folder to ~/.agents/skills/project-handoff "
    "(or ~/.claude/skills/, ~/.gemini/config/skills/, ~/.codex/skills/, ~/.cursor/skills/, or project .agents/skills/)"
)


def _dir_stats(path):
    if not path.is_dir():
        return 0, 0
    count, total = 0, 0
    for f in path.rglob("*"):
        if f.is_file():
            count += 1
            total += f.stat().st_size
    return count, total


def doctor(root=None):
    checks = []

    def check(cid, ok, detail, remediation=None, warn=False):
        checks.append(dict(id=cid, status="ok" if ok else ("warn" if warn else "fail"),
                           detail=detail, remediation=None if ok else remediation))

    check("python", sys.version_info >= (3, 11), "Python " + sys.version.split()[0],
          "Python 3.11+ is required to run scripts/handoff.py")
    git_ok = bool(shutil.which("git"))
    check("git", git_ok, "git is on PATH" if git_ok else "git was not found on PATH",
          "Install Git; capturing or resuming Git projects requires it", warn=not git_ok)
    home = Path.home()
    candidates = [home.joinpath(*parts, "project-handoff", "SKILL.md") for parts in SKILL_DIRS]
    if root and Path(root).is_dir():
        rpath = Path(root).resolve()
        candidates += [rpath / ".agents" / "skills" / "project-handoff" / "SKILL.md",
                       rpath / ".claude" / "skills" / "project-handoff" / "SKILL.md"]
    found = sorted({str(p) for p in candidates if p.is_file()})
    check("skill_install", bool(found), ("installed at: " + ", ".join(found)) if found else "SKILL.md not found in standard skill directories",
          INSTALL_HINT, warn=not found)
    hosts = sorted(name for name, keys in HOST_ENV.items() if any(os.environ.get(k) for k in keys))
    check("host", True, "detected hosts: " + (", ".join(hosts) if hosts else "unknown (no client environment markers)"))

    store_stats = None
    if root:
        root_path = Path(root).resolve()
        if not root_path.is_dir():
            check("root", False, "project root does not exist: " + str(root), "Pass an existing project directory")
        else:
            rules = detect_instruction_files(root_path)
            check("project_rules", True,
                  ("detected instruction files: " + ", ".join(rules)) if rules else "no AGENTS.md / CLAUDE.md / GEMINI.md found at project root")
            try:
                is_git = bool(git_info(root_path))
            except HandoffError:
                is_git = False
            if is_git:
                ignored = run_git(root_path, "check-ignore", "-q", ".handoff", check=False).returncode == 0
                check("git_ignore", ignored,
                      ".handoff/ is ignored by Git" if ignored else ".handoff/ is not ignored by Git",
                      "Add '.handoff/' to .git/info/exclude (local only, does not modify tracked .gitignore) or .gitignore",
                      warn=not ignored)
            try:
                store_path, folder, identity = locate(root_path)
                check("store", True, "store path: " + str(store_path))
            except HandoffError as exc:
                store_path, folder, identity = None, None, None
                check("store", False, "store path problem: " + str(exc), "Check the --store path for links or permission issues")
            if store_path is not None:
                obj_count, obj_bytes = _dir_stats(store_path / "objects")
                snap_count = len(list((folder / "snapshots").iterdir())) if folder and (folder / "snapshots").is_dir() else 0
                store_stats = dict(objects_count=obj_count, objects_bytes=obj_bytes, snapshots_count=snap_count)
                check("store_registered", bool(folder),
                      ("registered workspace: " + str(folder)) if folder else "no store registered for this root yet",
                      "Run save or quick in this project to register the workspace", warn=not folder)
                if folder:
                    current = folder / "CURRENT.json"
                    if current.exists():
                        try:
                            snapshot, m, _, _ = verify_snapshot(current)
                            check("current_snapshot", True,
                                  f"CURRENT resolves to verified snapshot {snapshot.name} (mode={m.get('capture_mode', 'full')}, readiness={m['readiness']})")
                        except HandoffError as exc:
                            check("current_snapshot", False, "CURRENT/manifest verification failed (exit code %d)" % exc.code,
                                  "Run inspect; do not trust the package until it verifies or a new save supersedes it")
                    else:
                        check("current_snapshot", True, "no CURRENT yet; nothing saved in this stream")
                    locks = [p for p in (folder / ".writer.lock", store_path / ".config.lock") if p.exists()]
                    if locks:
                        check("locks", False, "writer/config lock present: " + ", ".join(p.name for p in locks),
                              "Check the pid/host inside the lock file; do not delete by age alone", warn=True)
                    else:
                        check("locks", True, "no stale locks")
                    staging = sorted(p.name for p in (folder / ".staging").iterdir() if p.is_dir()) if (folder / ".staging").exists() else []
                    check("staging", not staging,
                          ("unpublished transactions: " + ", ".join(staging)) if staging else "no unpublished staging transactions",
                          "Run inspect then gc --prune-staging --apply after confirming no writer is active", warn=bool(staging))
    failed = [c["id"] for c in checks if c["status"] == "fail"]
    return result(
        "doctor", readiness="not_applicable", checks=checks, failed=failed, store_stats=store_stats,
        next_steps=[c["remediation"] for c in checks if c["remediation"]] or
        ["Environment looks usable; run save --goal \"...\" --next \"...\" or quick --note \"...\" to create the first handoff"],
    )
