import uuid
from pathlib import Path
from .collect import collect
from .common import HandoffError, encoded, now, result, write_bytes
from .context import readiness, set_freshness
from .diff import drift, summarize_drift
from .store import locate, resolve_entry
from .validate import verify_snapshot


def resume(root=".", snapshot=None, store=None, stream="default", receipt=None, read_only=False, allow_remap=False):
    entry = resolve_entry(snapshot=snapshot, root=root, store=store, stream=stream)
    path, manifest, state, saved = verify_snapshot(entry)
    root = Path(root).resolve()
    store, folder, identity = locate(root, store, stream)
    capture_mode = saved.get("capture_mode") or manifest.get("capture_mode") or "full"
    current, _ = collect(root, store, saved.get("include_ignored", []), saved.get("max_file"), mode=capture_mode)
    old_git, new_git = saved["git"], current["git"]
    if bool(old_git) != bool(new_git):
        raise HandoffError("Project Git identity mismatch", 4)
    id_match = identity and identity["project_id"] == manifest["identity"]["project_id"]
    head_match = bool(old_git and new_git and old_git["head"] and old_git["head"] == new_git["head"])
    old_files = {x["path"]: x for x in saved["working"]}
    new_files = {x["path"]: x for x in current["working"]}
    same_files = [p for p in old_files.keys() & new_files.keys() if old_files[p] == new_files[p]]
    old_idx = {(e["path"], e["oid"], e["stage"]) for e in saved.get("index", [])}
    new_idx = {(e["path"], e["oid"], e["stage"]) for e in current.get("index", [])}
    same_index = bool(old_idx & new_idx)
    full_match = saved["fingerprint"] == current["fingerprint"]
    # IDs are routing hints, not authentication. Require independent content evidence.
    if not full_match and not (id_match and (same_files or same_index or head_match)) and not (allow_remap and head_match and (same_files or same_index)):
        raise HandoffError("Project identity cannot be corroborated; supply correct root or inspect independently", 4)
    if not id_match and not allow_remap:
        raise HandoffError("Workspace is not registered to this package; inspect then use --allow-remap for an authorized clone", 4)
    changes, git_changes = drift(saved, current)
    gaps = list(manifest["gaps"])
    if changes or git_changes:
        gaps.append({"kind": "drift", "reason": "Review changes before affected actions; all current files preserved"})
    set_freshness(state, current["fingerprint"])
    ready, all_gaps = readiness(state, current["fingerprint"], gaps)
    selected = state["next_actions"][0] if state["next_actions"] else None
    drift_info = summarize_drift(changes, git_changes, current)
    observation = dict(
        schema_version="1.2.0", adopted_snapshot=manifest["snapshot_id"], observed_at=now(),
        code_fingerprint=current["fingerprint"], capture_mode=capture_mode,
        root_mapping={"project": str(root)},
        changes=changes, git_changes=git_changes, proposed_next_action=selected,
        reason="Agent must read current scoped instructions and assess prerequisites; CLI executes no commands",
    )
    receipt_path = None
    warnings = []
    if not read_only:
        if receipt:
            destination = Path(receipt)
        elif folder:
            destination = folder / "receipts" / (uuid.uuid4().hex + ".json")
        else:
            destination = None
        if destination:
            try:
                write_bytes(destination, encoded(observation))
                receipt_path = str(destination)
            except OSError:
                warnings.append("Receipt could not be written; complete receipt is included in output")

    decisions_all = [x for x in state.get("decisions", []) if not x.get("superseded_by")]
    pitfalls = [x for x in decisions_all if x.get("kind") == "pitfall"]
    decisions = [x for x in decisions_all if x.get("kind") != "pitfall"]
    live_rules = (current.get("summary") or {}).get("instruction_files") or []
    rules_hint = ", ".join(live_rules) if live_rules else "AGENTS.md / CLAUDE.md / GEMINI.md"
    intent = state["intent"]

    return result(
        "resume", integrity="valid", readiness=ready, portability=manifest["portability"],
        capture_mode=capture_mode, snapshot_path=str(path), summary_path=str(path / "SUMMARY.md"),
        gaps=all_gaps, warnings=warnings,
        # Complete focused handoff briefing in ONE call so the next agent does not need extra reads:
        current_goal=intent["current_goal"],
        original_goal=intent.get("original_goal"),
        acceptance=intent.get("acceptance", []),
        scope=intent.get("scope", []),
        non_goals=intent.get("non_goals", []),
        constraints=[x for x in state.get("constraints", []) if not x.get("superseded_by")],
        authorization=[x for x in state.get("authorization", []) if not x.get("superseded_by")],
        architecture=state.get("architecture", []),
        work_items=state.get("work_items", []),
        in_progress=state.get("in_progress", []),
        decisions=decisions,
        pitfalls=pitfalls,
        next_steps=state["next_actions"],
        validation=state["validation"],
        external_state=state.get("external_state", []),
        git_summary=saved.get("summary"),
        current_summary=current.get("summary"),
        instruction_files=live_rules,
        changes=changes,
        git_changes=git_changes,
        drift_summary=drift_info,
        receipt_path=receipt_path,
        receipt=observation,
        instructions=f"Read current project rules ({rules_hint}) before acting. If the user asked to continue and no blocker applies, execute the first valid next_steps item now.",
    )
