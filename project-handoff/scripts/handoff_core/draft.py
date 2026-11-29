"""Generate a context draft from local evidence; inherits prior snapshot IDs and avoids polluting project root."""
from copy import deepcopy
from pathlib import Path
from .collect import collect
from .common import HandoffError, VERSION, encoded, now, result, write_bytes
from .context import DOMAINS, build_auto_mechanical_domains
from .store import locate
from .validate import verify_snapshot

HINTS = {
    "intent": "state original_goal, current_goal, acceptance and scope from the current conversation",
    "constraints": "list standing constraints (scope, compatibility, things that must not change)",
    "authorization": "state what the current user authorized: files, commands, network, commits",
    "architecture": "note the architecture facts a continuing agent must know",
    "work_items": "enumerate work items with status; keep stable IDs when a previous state.json exists",
    "in_progress": "point at the exact half-finished edit a continuing agent resumes",
    "decisions": "record decisions and failed approaches (pitfalls) with reasons",
    "validation": "record how the work was or must be validated: command, result, evidence",
    "external_state": "list remote systems whose state is unknown or pending (deploys, pushes, migrations)",
    "collaboration": "note other agents, services or people touching this workspace",
    "next_actions": "declare the concrete next step with preconditions, expected result and failure plan",
    "gaps": "record what is unknown, inaccessible or not yet verified, with impact and resolution",
}


def placeholder(domain, observed_at):
    base = dict(
        id="draft-" + domain,
        statement="TODO: " + HINTS[domain],
        source=dict(kind="draft_template", ref="draft template; replace from the visible conversation"),
        observed_at=observed_at,
        confidence="unknown",
    )
    if domain == "work_items":
        base.update(status="in_progress", acceptance=[], done=[], remaining=["TODO: remaining steps"], files=[], depends_on=[])
    elif domain == "in_progress":
        base.update(path=None, symbol=None, workaround=None)
    elif domain == "validation":
        base.update(
            result="not_run", freshness="unknown", started_at=None, ended_at=None, exit_code=None,
            log=None, code_fingerprint=None, environment=None,
            command=dict(argv=[], cwd_ref="project", env_names=[], purpose="Validate changes", side_effects="none declared"),
        )
    elif domain == "next_actions":
        base.update(
            task_id="draft-work_items", action="TODO: concrete next action",
            preconditions=[], files=[], expected_result="TODO: expected outcome",
            validation="TODO: verification command", on_failure="TODO: fallback plan",
        )
    elif domain == "gaps":
        base.update(reason="TODO: why unknown", impact="TODO: impact on continuation", resolution="TODO: how to resolve")
    return base


def _compact_draft(capture, previous):
    prev_goal = previous["intent"]["current_goal"] if previous else None
    prev_constraints = [x["statement"] for x in (previous or {}).get("constraints", []) if not x.get("superseded_by")]
    prev_decisions = [x["statement"] for x in (previous or {}).get("decisions", []) if x.get("kind") != "pitfall" and not x.get("superseded_by")]
    prev_pitfalls = [x["statement"] for x in (previous or {}).get("decisions", []) if x.get("kind") == "pitfall" and not x.get("superseded_by")]
    prev_auth = [x["statement"] for x in (previous or {}).get("authorization", []) if not x.get("superseded_by")]
    prev_gaps = [x["statement"] for x in (previous or {}).get("gaps", []) if not x.get("resolved", False)]
    return dict(
        goal=prev_goal or "TODO: describe the current goal from the conversation",
        acceptance=list(previous["intent"].get("acceptance", [])) if previous else [],
        scope=list(previous["intent"].get("scope", [])) if previous else [],
        non_goals=list(previous["intent"].get("non_goals", [])) if previous else [],
        constraints=prev_constraints,
        authorization=prev_auth,
        done=[],
        in_progress=["TODO: point at the exact file/function currently half-finished (or replace with [])"],
        decisions=prev_decisions,
        pitfalls=prev_pitfalls,
        next_actions=[
            dict(
                action="TODO: concrete next step for the receiving agent",
                files=[],
                validation="TODO: verification command",
            )
        ],
        validation=[],
        gaps=prev_gaps,
        observed_fingerprint=capture["fingerprint"],
    )


def _full_draft(root, capture, previous, observed_at):
    c = {d: [] for d in DOMAINS}
    c["intent"] = placeholder("intent", observed_at)
    c["intent"].update(
        statement="TODO: state original_goal, current_goal, acceptance and scope from the current conversation",
        original_goal=(previous["intent"]["original_goal"] if previous else "TODO: original goal from the visible conversation"),
        current_goal=(previous["intent"]["current_goal"] if previous else "TODO: current goal from the visible conversation"),
        acceptance=list(previous["intent"].get("acceptance", [])) if previous else [],
        scope=list(previous["intent"].get("scope", [])) if previous else [],
        non_goals=list(previous["intent"].get("non_goals", [])) if previous else [],
        corrections=list(previous["intent"].get("corrections", [])) if previous else [],
    )
    auto = build_auto_mechanical_domains(capture, root, observed_at)
    for domain, items in auto.items():
        c[domain] = items

    # Carry forward continuous prior IDs so check_continuity succeeds smoothly on follow-up saves.
    for domain in HINTS:
        if domain == "intent":
            continue
        if previous and domain in ("constraints", "work_items", "decisions", "gaps") and previous.get(domain):
            c[domain] = deepcopy(previous[domain])
        else:
            c[domain] = [placeholder(domain, observed_at)]

    c["coverage"] = {}
    for d in DOMAINS:
        has_placeholder = any(
            (v.get("source") or {}).get("kind") == "draft_template" or str(v.get("statement", "")).startswith("TODO:")
            for v in ([c[d]] if d == "intent" else c[d])
        )
        if has_placeholder:
            c["coverage"][d] = dict(status="unknown", reason="draft placeholder; replace TODO facts from the visible conversation before saving")
        elif d in auto:
            c["coverage"][d] = dict(status="partial", reason="draft auto-filled mechanical facts; review before saving")
        elif previous and c[d]:
            c["coverage"][d] = dict(status="partial", reason="inherited from previous snapshot; review and update before saving")
        elif d == "instructions":
            c["coverage"][d] = dict(status="not_applicable", reason="no project instruction file detected by draft")
        else:
            c["coverage"][d] = dict(status="not_applicable", reason="draft declares no entries; add facts if applicable")
    c["schema_version"] = VERSION
    c["observed_fingerprint"] = capture["fingerprint"]
    return c


def draft(root=".", out=None, store=None, stream="default", fmt="compact", mode="session"):
    if fmt not in ("compact", "full"):
        raise HandoffError("Draft --format must be 'compact' or 'full'", 2)
    root = Path(root).resolve()
    if not root.is_dir():
        raise HandoffError("Project root must exist", 4)
    store_path, folder, _ = locate(root, store, stream)
    previous = None
    if folder and (folder / "CURRENT.json").exists():
        _, _, previous, _ = verify_snapshot(folder / "CURRENT.json")
    observed_at = now()
    capture, _ = collect(root, store_path, mode=mode)

    if fmt == "compact":
        doc = _compact_draft(capture, previous)
        todo = [k for k, v in doc.items() if (isinstance(v, str) and v.startswith("TODO:"))
                or (isinstance(v, list) and any(
                    (isinstance(x, str) and x.startswith("TODO:"))
                    or (isinstance(x, dict) and any(isinstance(val, str) and val.startswith("TODO:") for val in x.values()))
                    for x in v
                ))]
    else:
        doc = _full_draft(root, capture, previous, observed_at)
        todo = [d for d in DOMAINS if any(
            (v.get("source") or {}).get("kind") == "draft_template" or str(v.get("statement", "")).startswith("TODO:")
            for v in ([doc[d]] if d == "intent" else doc[d])
        )]

    # Default draft path lives inside <store>/.drafts/ so it NEVER pollutes the project root
    # or invalidates observed_fingerprint during subsequent save!
    if out:
        target = Path(out).absolute()
    else:
        target = (store_path / ".drafts" / "context.draft.json").absolute()
    try:
        write_bytes(target, encoded(doc))
    except FileExistsError as exc:
        raise HandoffError("Draft output exists; choose another --out or remove the file first", 4) from exc

    return result(
        "draft", readiness="not_applicable", draft_path=str(target), draft_format=fmt,
        capture_mode=mode, inherited_previous=bool(previous), todo_domains=todo,
        code_fingerprint=capture["fingerprint"], git_summary=capture.get("summary"),
        warnings=["The draft is scaffolding: save refuses while draft_template facts or TODO statements remain"],
        next_steps=[
            "Replace every TODO item from the conversation, then run: save --root " + str(root) + " --context " + str(target),
            "Or skip draft entirely using inline flags: save --root " + str(root) + " --goal \"...\" --next \"...\"",
        ],
    )
