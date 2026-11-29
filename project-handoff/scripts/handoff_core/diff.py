"""Read-only drift observation between a snapshot and the current workspace."""
from pathlib import Path
from .collect import collect
from .common import HandoffError, result
from .store import locate, resolve_entry
from .validate import verify_snapshot


def drift(saved, current):
    """Structural drift between two captures: file changes and Git-level changes."""
    old_files = {x["path"]: x for x in saved["working"]}
    new_files = {x["path"]: x for x in current["working"]}
    changes = [{"path": p, "before": old_files.get(p), "current": new_files.get(p)}
               for p in sorted(old_files.keys() | new_files.keys()) if old_files.get(p) != new_files.get(p)]
    git_changes = []
    old_git, new_git = saved["git"], current["git"]
    for key in ("head", "branch", "operations", "special_flags"):
        if old_git and old_git.get(key) != new_git.get(key):
            git_changes.append(key)
    if saved["index"] != current["index"]:
        git_changes.append("index")
    return changes, git_changes


def summarize_drift(changes, git_changes, current_capture):
    """Produce a concise human/LLM-readable drift summary alongside structured entries."""
    added, modified, deleted = [], [], []
    for c in changes:
        before, after = c["before"], c["current"]
        if before is None or before.get("kind") == "deleted":
            if after and after.get("kind") != "deleted":
                added.append(c["path"])
            else:
                modified.append(c["path"])
        elif after is None or after.get("kind") == "deleted":
            deleted.append(c["path"])
        else:
            modified.append(c["path"])
    summary = dict(
        identical=not changes and not git_changes,
        git_changes=list(git_changes),
        added=added[:50],
        modified=modified[:50],
        deleted=deleted[:50],
        total_file_changes=len(changes),
    )
    cur_summary = (current_capture or {}).get("summary") or {}
    if cur_summary.get("diff_stat"):
        summary["current_diff_stat"] = cur_summary["diff_stat"]
    return summary


def diff(snapshot=None, root=".", store=None, stream="default", limit=200):
    entry = resolve_entry(snapshot=snapshot, root=root, store=store, stream=stream)
    path, manifest, state, saved = verify_snapshot(entry)
    root = Path(root).resolve()
    store_path, folder, identity = locate(root, store, stream)
    capture_mode = saved.get("capture_mode") or manifest.get("capture_mode") or "full"
    current, _ = collect(root, store_path, saved.get("include_ignored", []), saved.get("max_file"), mode=capture_mode)
    if bool(saved["git"]) != bool(current["git"]):
        raise HandoffError("Project Git identity mismatch", 4)
    changes, git_changes = drift(saved, current)
    warnings = []
    # Identity is not corroborated here; diff never writes receipts or proposes authority.
    if not (identity and identity["project_id"] == manifest["identity"]["project_id"]):
        warnings.append("Workspace identity was not corroborated; this is a read-only observation, not a resume")
    truncated = len(changes) > limit
    return result(
        "diff", integrity="valid", readiness="not_applicable", portability=manifest["portability"],
        capture_mode=capture_mode, snapshot_path=str(path),
        changes=changes[:limit], git_changes=git_changes, change_count=len(changes),
        drift_summary=summarize_drift(changes, git_changes, current),
        truncated=truncated, limit=limit,
        saved_fingerprint=saved["fingerprint"], current_fingerprint=current["fingerprint"],
        identical=not changes and not git_changes,
        gaps=list(manifest["gaps"]), warnings=warnings,
        next_steps=["Use resume --root " + str(root) + " to corroborate identity and continue authorized work"] if changes or git_changes
        else ["No drift; run resume --root " + str(root) + " when ready"],
    )
