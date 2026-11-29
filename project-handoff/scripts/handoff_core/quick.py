"""Low-friction one-command handoff: captures workspace state + git summary with honestly minimal semantics."""
from pathlib import Path
from .collect import collect
from .common import HandoffError, VERSION, now
from .context import DOMAINS, build_auto_mechanical_domains
from .store import locate, publish


def quick_context(note, observed_at, capture=None, root=None):
    c = {d: [] for d in DOMAINS}
    c["intent"] = dict(
        id="quick-intent", statement=note,
        source=dict(kind="user_message", ref="quick save --note argument"),
        observed_at=observed_at, confidence="high",
        original_goal=note, current_goal=note, acceptance=[], scope=[], non_goals=[], corrections=[],
    )
    auto = build_auto_mechanical_domains(capture, root, observed_at) if capture else {}
    for domain, items in auto.items():
        c[domain] = items
    c["schema_version"] = VERSION
    c["observed_fingerprint"] = capture["fingerprint"] if capture else None
    c["coverage"] = {}
    for d in DOMAINS:
        if d == "intent":
            c["coverage"][d] = dict(status="partial", reason="quick save: only the caller note is captured; acceptance and scope are missing")
        elif d in auto:
            c["coverage"][d] = dict(status="partial", reason="quick save: auto-observed mechanical facts only; semantic context not captured")
        else:
            c["coverage"][d] = dict(status="unknown", reason="quick save: semantics not captured; use save with inline flags or compact context for full handoff")
    return c


def quick(root=".", note="", store=None, stream="default", include_ignored=(), max_file=None, mode="session"):
    note = (note or "").strip()
    if not note:
        raise HandoffError("--note is required and must not be empty", 2)
    root_path = Path(root).resolve()
    store_path, _, _ = locate(root_path, store, stream)
    options = dict(include_ignored=include_ignored, mode=mode)
    if max_file is not None:
        options["max_file"] = max_file
    preview_capture, _ = collect(root_path, store_path, **options)
    warnings = ["Semantic coverage is unknown/partial by design; readiness stays conditional"]
    if mode == "session":
        warnings.append("Lightweight session snapshot (local_only); pass --mode full before cross-machine export")
    return publish(
        root_path,
        quick_context(note, now(), capture=preview_capture, root=root_path),
        "quick",
        store,
        stream,
        include_ignored,
        max_file,
        mode=mode,
        allow_semantic_reset=True,
        warnings=warnings,
        next_steps=[
            "In the next session, run: resume --root " + str(root_path),
            "For richer handoffs in 1 command, use: save --goal ... --in-progress ... --next ...",
        ],
    )
