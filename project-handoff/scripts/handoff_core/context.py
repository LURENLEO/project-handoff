from copy import deepcopy
import platform
import shlex
import sys
from pathlib import Path
from .common import HandoffError, REVIEW_GAPS, VERSION, now, version
from .redact import clean
from .report import render_markdown

DOMAINS = ("intent constraints authorization project instructions architecture work_items in_progress "
           "decisions working_copy validation environment external_state assets collaboration next_actions gaps").split()
SOURCE_KINDS = {"user_message", "file", "tool_result", "external_reference", "agent_assessment", "draft_template"}
WORK_STATUS = {"pending", "in_progress", "blocked", "implemented_unverified", "verified", "cancelled"}
VALIDATION_RESULTS = {"passed", "failed", "not_run", "interrupted", "unknown"}


def require(condition, message):
    if not condition:
        raise HandoffError(message)


def is_canonical_context(raw):
    return (isinstance(raw, dict)
            and "schema_version" in raw
            and "coverage" in raw
            and isinstance(raw.get("intent"), dict))


def _has_todo(value):
    if isinstance(value, str):
        return value.strip().startswith("TODO:")
    if isinstance(value, list):
        return any(_has_todo(x) for x in value)
    if isinstance(value, dict):
        if (value.get("source") or {}).get("kind") == "draft_template":
            return True
        return any(_has_todo(v) for v in value.values())
    return False


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _split_argv(cmd):
    if isinstance(cmd, list):
        return [str(x) for x in cmd]
    text = str(cmd or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _normalize_files(files):
    out = []
    for item in _as_list(files):
        if isinstance(item, str) and item.strip():
            raw = item.strip()
            if ":" in raw and not raw.startswith(("/", "\\")) and len(raw.split(":", 1)[0]) > 1:
                path, sym = raw.split(":", 1)
                out.append({"path": path, "symbol": sym})
            else:
                out.append({"path": raw})
        elif isinstance(item, dict) and item.get("path"):
            out.append(item)
    return out


def build_auto_mechanical_domains(capture, root, observed_at):
    """Build observed mechanical facts from a live capture for compact/quick saves."""
    auto = {}
    if not capture:
        return auto
    git = capture.get("git")
    summary = capture.get("summary") or {}
    root_name = Path(root).resolve().name if root else "project"

    proj_desc = "Project root: " + root_name
    if git:
        branch = summary.get("branch") or git.get("branch") or "detached"
        proj_desc += f"; branch: {branch}; HEAD: {(git.get('head') or 'unborn')[:12]}"
    auto["project"] = [dict(
        id="auto-project",
        statement=proj_desc,
        source=dict(kind="tool_result", ref="handoff live capture"),
        observed_at=observed_at,
        confidence="high",
    )]

    env_desc = f"Python {sys.version.split()[0]} on {platform.system()}" + ("; git available" if git else "; non-git workspace")
    auto["environment"] = [dict(
        id="auto-environment",
        statement=env_desc,
        source=dict(kind="tool_result", ref="handoff live capture"),
        observed_at=observed_at,
        confidence="high",
    )]

    inst_files = summary.get("instruction_files") or []
    if inst_files:
        auto["instructions"] = [dict(
            id="auto-instructions",
            statement="Detected project instruction files: " + ", ".join(inst_files) + "; re-read current files before acting",
            source=dict(kind="file", ref=inst_files[0]),
            observed_at=observed_at,
            confidence="high",
            files=[{"path": p} for p in inst_files],
        )]

    changed = summary.get("changed_files") or {}
    if git:
        parts = []
        for label in ("conflicted", "staged", "unstaged", "untracked", "deleted"):
            items = changed.get(label) or []
            if items:
                preview = ", ".join(items[:8]) + (f" (+{len(items) - 8})" if len(items) > 8 else "")
                parts.append(f"{label}({len(items)}): {preview}")
        wc_stmt = "; ".join(parts) if parts else "Working tree clean relative to HEAD"
    else:
        wc_stmt = f"Non-git workspace: {len(capture.get('working', []))} files observed"
    auto["working_copy"] = [dict(
        id="auto-working",
        statement=wc_stmt,
        source=dict(kind="tool_result", ref="handoff live capture"),
        observed_at=observed_at,
        confidence="high",
    )]
    return auto


def normalize_context(raw, previous=None, capture=None, root=None, reset_history=False):
    """Accept either canonical v1.x 18-domain JSON or ergonomic v2 compact input."""
    require(isinstance(raw, dict), "Context must be an object")
    if is_canonical_context(raw):
        return deepcopy(raw)

    # Check compact draft placeholders early so unfilled drafts list every unfinished field.
    todo_fields = sorted(k for k, v in raw.items() if _has_todo(v))
    require(not todo_fields, "Draft placeholders must be replaced before saving: " + ", ".join(todo_fields))

    observed_at = raw.get("observed_at") if isinstance(raw.get("observed_at"), str) and raw.get("observed_at") else now()

    # Resolve goal from compact keys.
    intent_raw = raw.get("intent")
    if isinstance(intent_raw, str):
        goal = intent_raw.strip()
        intent_dict = {}
    elif isinstance(intent_raw, dict):
        intent_dict = intent_raw
        goal = (intent_raw.get("current_goal") or intent_raw.get("statement") or raw.get("goal") or "").strip()
    else:
        intent_dict = {}
        goal = str(raw.get("goal") or raw.get("current_goal") or "").strip()
    require(bool(goal), "Compact context requires a non-empty goal")

    prev = previous if (previous and not reset_history) else None
    used_ids = set()
    if prev:
        used_ids.add(prev["intent"]["id"])
        for d in DOMAINS:
            if d != "intent":
                used_ids.update(x["id"] for x in prev.get(d, []))

    counters = {}

    def next_id(prefix):
        n = counters.get(prefix, 0) + 1
        while f"{prefix}-{n}" in used_ids:
            n += 1
        counters[prefix] = n
        fid = f"{prefix}-{n}"
        used_ids.add(fid)
        return fid

    def make_fact(prefix, item, default_source="agent_assessment", ref="compact handoff", extra=None):
        if isinstance(item, str):
            stmt = item.strip()
            require(bool(stmt), f"Empty fact statement for {prefix}")
            base = dict(id=next_id(prefix), statement=stmt,
                        source=dict(kind=default_source, ref=ref),
                        observed_at=observed_at, confidence="high")
            if extra:
                base.update(extra)
            return base
        require(isinstance(item, dict), f"Fact entry for {prefix} must be a string or object")
        d = deepcopy(item)
        fid = d.get("id")
        if not isinstance(fid, str) or not fid.strip() or fid in used_ids:
            fid = next_id(prefix)
        else:
            used_ids.add(fid)
        d["id"] = fid
        stmt = d.get("statement") or d.get("action") or d.get("summary") or d.get("reason") or ""
        d["statement"] = str(stmt).strip()
        require(bool(d["statement"]), f"Fact {fid} requires a non-empty statement")
        src = d.get("source")
        if not isinstance(src, dict) or src.get("kind") not in SOURCE_KINDS or not str(src.get("ref", "")).strip():
            d["source"] = dict(kind=default_source, ref=ref)
        if not isinstance(d.get("observed_at"), str) or not d["observed_at"]:
            d["observed_at"] = observed_at
        if d.get("confidence") not in ("high", "medium", "low", "unknown"):
            d["confidence"] = "high"
        if extra:
            for k, v in extra.items():
                d.setdefault(k, v)
        return d

    c = {d: [] for d in DOMAINS}
    prev_orig = prev["intent"].get("original_goal") if prev else None
    orig_goal = str(raw.get("original_goal") or intent_dict.get("original_goal") or prev_orig or goal).strip()
    intent_id = intent_dict.get("id") if (isinstance(intent_dict.get("id"), str) and intent_dict.get("id") not in used_ids) else next_id("I")
    used_ids.add(intent_id)
    c["intent"] = dict(
        id=intent_id,
        statement=str(intent_dict.get("statement") or goal).strip(),
        source=intent_dict.get("source") if isinstance(intent_dict.get("source"), dict) and intent_dict["source"].get("kind") in SOURCE_KINDS and intent_dict["source"].get("ref") else dict(kind="user_message", ref="compact handoff goal"),
        observed_at=intent_dict.get("observed_at") or observed_at,
        confidence=intent_dict.get("confidence") if intent_dict.get("confidence") in ("high", "medium", "low", "unknown") else "high",
        original_goal=orig_goal,
        current_goal=goal,
        acceptance=[str(x) for x in _as_list(raw.get("acceptance") if "acceptance" in raw else intent_dict.get("acceptance")) if str(x).strip()],
        scope=[str(x) for x in _as_list(raw.get("scope") if "scope" in raw else intent_dict.get("scope")) if str(x).strip()],
        non_goals=[str(x) for x in _as_list(raw.get("non_goals") if "non_goals" in raw else intent_dict.get("non_goals")) if str(x).strip()],
        corrections=[str(x) for x in _as_list(raw.get("corrections") if "corrections" in raw else intent_dict.get("corrections")) if str(x).strip()],
    )

    # Carry forward continuous domains from previous snapshot automatically so compact saves stay effortless.
    carried_stmts = {d: set() for d in ("constraints", "work_items", "decisions", "gaps")}
    if prev:
        for domain in ("constraints", "work_items", "decisions", "gaps"):
            c[domain] = deepcopy(prev.get(domain, []))
            carried_stmts[domain] = {x["statement"].strip().casefold() for x in c[domain]}
        if "authorization" not in raw and prev.get("authorization"):
            c["authorization"] = deepcopy(prev["authorization"])
        # Preserve any previous validation records referenced by carried-over facts' evidence_ids.
        needed_evidence = {
            eid
            for domain in ("constraints", "work_items", "decisions", "gaps", "authorization")
            for item in c[domain]
            for eid in item.get("evidence_ids", [])
        }
        if needed_evidence:
            c["validation"] = [deepcopy(v) for v in prev.get("validation", []) if v.get("id") in needed_evidence]

    # Simple list domains
    for domain, prefix in (
        ("constraints", "C"),
        ("authorization", "A"),
        ("architecture", "AR"),
        ("external_state", "E"),
        ("assets", "AS"),
        ("collaboration", "CO"),
    ):
        for entry in _as_list(raw.get(domain)):
            fact = make_fact(prefix, entry)
            if domain in carried_stmts and fact["statement"].strip().casefold() in carried_stmts[domain]:
                continue
            c[domain].append(fact)

    # In progress
    for entry in _as_list(raw.get("in_progress")):
        extra = {"path": None, "symbol": None, "workaround": None}
        c["in_progress"].append(make_fact("P", entry, extra=extra))

    # Decisions & Pitfalls (pitfalls are first-class decision records with kind="pitfall")
    for entry in _as_list(raw.get("decisions")):
        fact = make_fact("D", entry)
        if fact["statement"].strip().casefold() not in carried_stmts["decisions"]:
            c["decisions"].append(fact)
            carried_stmts["decisions"].add(fact["statement"].strip().casefold())
    for entry in _as_list(raw.get("pitfalls")):
        extra = {"kind": "pitfall"}
        fact = make_fact("PIT", entry, extra=extra)
        if fact["statement"].strip().casefold() not in carried_stmts["decisions"]:
            c["decisions"].append(fact)
            carried_stmts["decisions"].add(fact["statement"].strip().casefold())

    # Validation records
    for entry in _as_list(raw.get("validation")):
        if isinstance(entry, str):
            argv = _split_argv(entry)
            v = make_fact("V", f"Validation command declared (not yet run): {entry}", extra={
                "result": "not_run",
                "freshness": "unknown",
                "started_at": None,
                "ended_at": None,
                "exit_code": None,
                "log": None,
                "code_fingerprint": None,
                "environment": f"Python {sys.version.split()[0]} on {platform.system()}",
                "command": dict(argv=argv, cwd_ref="project", env_names=[], purpose="Validate changes", side_effects="none declared"),
            })
        else:
            require(isinstance(entry, dict), "Validation entry must be a string or object")
            item = deepcopy(entry)
            cmd_raw = item.get("command")
            if isinstance(cmd_raw, dict):
                cmd = dict(
                    argv=_split_argv(cmd_raw.get("argv", [])),
                    cwd_ref=str(cmd_raw.get("cwd_ref") or "project"),
                    env_names=list(cmd_raw.get("env_names") or []),
                    purpose=str(cmd_raw.get("purpose") or "Validate changes"),
                    side_effects=str(cmd_raw.get("side_effects") or "none declared"),
                )
            else:
                argv = _split_argv(cmd_raw or "")
                cmd = dict(argv=argv, cwd_ref="project", env_names=[], purpose="Validate changes", side_effects="none declared")
            res = item.get("result") if item.get("result") in VALIDATION_RESULTS else "not_run"
            stmt = item.get("statement") or item.get("summary") or (f"Validation ({res}): " + (" ".join(cmd["argv"]) or "manual check"))
            item["statement"] = stmt
            item["command"] = cmd
            item["result"] = res
            item.setdefault("freshness", "unknown")
            for k in ("started_at", "ended_at", "exit_code", "log", "code_fingerprint", "environment"):
                item.setdefault(k, None)
            if item.get("current") is True and capture and not item.get("code_fingerprint"):
                item["code_fingerprint"] = capture["fingerprint"]
            v = make_fact("V", item)
        c["validation"].append(v)

    passed_val_ids = [v["id"] for v in c["validation"] if v["result"] == "passed"]

    # Done & Work items
    for entry in _as_list(raw.get("done")):
        item = dict(entry) if isinstance(entry, dict) else dict(statement=str(entry).strip())
        item.setdefault("status", "implemented_unverified")
        item.setdefault("acceptance", [])
        item.setdefault("done", [item["statement"]])
        item.setdefault("remaining", [])
        item["files"] = _normalize_files(item.get("files"))
        item.setdefault("depends_on", [])
        if item["status"] == "verified" and not item.get("evidence_ids"):
            if passed_val_ids:
                item["evidence_ids"] = [passed_val_ids[0]]
            else:
                item["status"] = "implemented_unverified"
        fact = make_fact("T", item)
        if fact["statement"].strip().casefold() not in carried_stmts["work_items"]:
            c["work_items"].append(fact)
            carried_stmts["work_items"].add(fact["statement"].strip().casefold())

    for entry in _as_list(raw.get("work_items")):
        item = deepcopy(entry) if isinstance(entry, dict) else dict(statement=str(entry).strip())
        item.setdefault("status", "in_progress")
        item.setdefault("acceptance", [])
        item.setdefault("done", [])
        item.setdefault("remaining", [])
        item["files"] = _normalize_files(item.get("files"))
        item.setdefault("depends_on", [])
        if item["status"] == "verified" and not item.get("evidence_ids") and passed_val_ids:
            item["evidence_ids"] = [passed_val_ids[0]]
        fact = make_fact("T", item)
        if fact["statement"].strip().casefold() not in carried_stmts["work_items"]:
            c["work_items"].append(fact)
            carried_stmts["work_items"].add(fact["statement"].strip().casefold())

    # Gaps
    for entry in _as_list(raw.get("gaps")):
        if isinstance(entry, str):
            text = entry.strip()
            fact = make_fact("G", text, extra={"reason": text, "impact": "Requires attention before closing task", "resolution": "Verify and resolve during continuation", "resolved": False})
        else:
            item = deepcopy(entry)
            stmt = item.get("statement") or item.get("reason") or ""
            item["statement"] = str(stmt).strip()
            item.setdefault("reason", item["statement"])
            item.setdefault("impact", "Requires attention during continuation")
            item.setdefault("resolution", "Verify and resolve in next session")
            fact = make_fact("G", item)
        if fact["statement"].strip().casefold() not in carried_stmts["gaps"]:
            c["gaps"].append(fact)
            carried_stmts["gaps"].add(fact["statement"].strip().casefold())

    # Next actions (auto-create a root work item if none exists)
    next_raw = _as_list(raw.get("next_actions") if "next_actions" in raw else raw.get("next"))
    if next_raw and not c["work_items"]:
        c["work_items"].append(make_fact("T", goal, extra={
            "status": "in_progress",
            "acceptance": list(c["intent"]["acceptance"]),
            "done": [],
            "remaining": [x if isinstance(x, str) else str(x.get("action") or x.get("statement") or "") for x in next_raw],
            "files": _normalize_files(c["intent"]["scope"]),
            "depends_on": [],
        }))

    default_task_id = None
    if c["work_items"]:
        active = [w for w in c["work_items"] if w.get("status") in ("in_progress", "pending", "implemented_unverified", "blocked")]
        default_task_id = (active[-1] if active else c["work_items"][-1])["id"]
    default_val_cmd = " ".join(c["validation"][0]["command"]["argv"]) if (c["validation"] and c["validation"][0]["command"]["argv"]) else "Verify behavior against acceptance criteria"

    known_task_ids = {w["id"] for w in c["work_items"]}
    for entry in next_raw:
        if isinstance(entry, str):
            action_text = entry.strip()
            item = dict(
                statement=action_text,
                task_id=default_task_id,
                action=action_text,
                preconditions=[],
                files=[],
                expected_result="Complete declared next step and confirm expected behavior",
                validation=default_val_cmd,
                on_failure="Inspect failure output, record findings, and preserve user changes",
            )
        else:
            item = deepcopy(entry)
            action_text = str(item.get("action") or item.get("statement") or "").strip()
            require(bool(action_text), "Next action requires non-empty action")
            item["action"] = action_text
            item.setdefault("statement", action_text)
            if item.get("task_id") not in known_task_ids:
                item["task_id"] = default_task_id
            item["preconditions"] = [str(p) for p in _as_list(item.get("preconditions")) if str(p).strip()]
            item["files"] = _normalize_files(item.get("files"))
            item.setdefault("expected_result", "Complete declared next step and confirm expected behavior")
            item.setdefault("validation", default_val_cmd)
            item.setdefault("on_failure", "Inspect failure output, record findings, and preserve user changes")
        c["next_actions"].append(make_fact("N", item))

    # Mechanical domains: use user overrides if provided, else auto-populate from live capture.
    auto_domains = build_auto_mechanical_domains(capture, root, observed_at)
    for domain, prefix in (("project", "PR"), ("environment", "EN"), ("instructions", "IN"), ("working_copy", "WC")):
        if domain in raw and raw[domain]:
            for entry in _as_list(raw[domain]):
                c[domain].append(make_fact(prefix, entry))
        elif domain in auto_domains:
            for item in auto_domains[domain]:
                # Ensure unique ID across carried-over items
                if item["id"] in used_ids:
                    item["id"] = next_id(prefix)
                else:
                    used_ids.add(item["id"])
                c[domain].append(item)

    # Coverage: populated/observed domains -> complete; unmentioned optional domains -> not_applicable.
    coverage = {}
    for d in DOMAINS:
        if d == "intent":
            coverage[d] = dict(status="complete", reason="Captured from compact handoff goal")
        elif c[d]:
            coverage[d] = dict(status="complete", reason="Captured from compact handoff or live workspace observation")
        elif d in raw:
            coverage[d] = dict(status="complete", reason="Explicitly provided as empty in compact handoff")
        else:
            coverage[d] = dict(status="not_applicable", reason="Not declared in compact handoff")

    c["coverage"] = coverage
    c["schema_version"] = VERSION
    if "observed_fingerprint" in raw:
        c["observed_fingerprint"] = raw["observed_fingerprint"]
    else:
        c["observed_fingerprint"] = capture["fingerprint"] if capture else None
    return c


def build_inline_compact(goal, original_goal=None, acceptance=(), scope=(), non_goals=(),
                         done=(), in_progress=(), decisions=(), pitfalls=(), constraints=(),
                         authorization=(), architecture=(), next_actions=(),
                         verify=(), verify_status="not_run", verify_summary=None, gaps=()):
    """Construct a compact context dictionary from CLI inline flags."""
    raw = {"goal": goal}
    if original_goal:
        raw["original_goal"] = original_goal
    if acceptance:
        raw["acceptance"] = list(acceptance)
    if scope:
        raw["scope"] = list(scope)
    if non_goals:
        raw["non_goals"] = list(non_goals)
    if done:
        raw["done"] = list(done)
    if in_progress:
        raw["in_progress"] = list(in_progress)
    if decisions:
        raw["decisions"] = list(decisions)
    if pitfalls:
        raw["pitfalls"] = list(pitfalls)
    if constraints:
        raw["constraints"] = list(constraints)
    if authorization:
        raw["authorization"] = list(authorization)
    if architecture:
        raw["architecture"] = list(architecture)
    if next_actions:
        raw["next_actions"] = list(next_actions)
    if verify:
        validations = []
        for idx, cmd in enumerate(verify):
            entry = {"command": cmd, "result": verify_status if idx == 0 else "not_run"}
            if idx == 0 and verify_summary:
                entry["summary"] = verify_summary
            validations.append(entry)
        raw["validation"] = validations
    if gaps:
        raw["gaps"] = list(gaps)
    return raw


def validate_context(c):
    require(isinstance(c, dict), "Context must be an object")
    version(c.get("schema_version"))
    require(isinstance(c.get("coverage"), dict), "coverage must enumerate every domain")
    for domain in DOMAINS:
        require(domain in c, "Missing domain: " + domain)
        coverage = c["coverage"].get(domain, {})
        require(coverage.get("status") in {"complete", "partial", "unknown", "not_applicable"}
                and isinstance(coverage.get("reason"), str) and coverage["reason"].strip(),
                "Missing coverage/reason: " + domain)
        require(isinstance(c[domain], dict if domain == "intent" else list), "Wrong domain type: " + domain)
    # draft_template facts are scaffolding from `draft`; semantics must come from the visible conversation.
    # Checked before field-level rules so an unfilled draft reports every placeholder domain at once.
    placeholders = sorted({d for d in DOMAINS if any(
        (v.get("source") or {}).get("kind") == "draft_template" or str(v.get("statement", "")).startswith("TODO:")
        for v in ([c[d]] if d == "intent" else c[d]))})
    require(not placeholders, "Draft placeholders must be replaced before saving: " + ", ".join(placeholders))
    intent = c["intent"]
    for key in ("original_goal", "current_goal"):
        require(isinstance(intent.get(key), str) and intent[key].strip(), "intent requires " + key)
    for key in ("acceptance", "scope", "non_goals", "corrections"):
        require(isinstance(intent.get(key), list), "intent requires list: " + key)
    items = [intent] + [v for d in DOMAINS if d != "intent" for v in c[d]]
    ids = set()
    for item in items:
        require(isinstance(item, dict), "Facts must be objects")
        require(isinstance(item.get("id"), str) and item["id"] and item["id"] not in ids, "Missing/duplicate fact ID")
        ids.add(item["id"])
        require(isinstance(item.get("statement"), str) and item["statement"].strip(), "Fact requires statement")
        s = item.get("source", {})
        require(isinstance(s, dict) and s.get("kind") in SOURCE_KINDS and isinstance(s.get("ref"), str)
                and bool(s["ref"].strip()), "Fact requires accessible source description")
        require(isinstance(item.get("observed_at"), str) and item["observed_at"], "Fact requires observation time")
        require(item.get("confidence") in ("high", "medium", "low", "unknown"), "Fact requires confidence")
    validations = {v["id"]: v for v in c["validation"]}
    tasks = {v["id"] for v in c["work_items"]}
    for item in items:
        for key in ("evidence_ids", "depends_on"):
            refs = item.get(key, [])
            require(isinstance(refs, list) and all(isinstance(r, str) and r in ids for r in refs), "Broken fact reference: " + key)
        if item.get("superseded_by"):
            require(item["superseded_by"] in ids, "Broken superseded_by reference")
    for w in c["work_items"]:
        require(w.get("status") in WORK_STATUS, "Unknown work status")
        for key in ("acceptance", "done", "remaining", "files", "depends_on"):
            require(isinstance(w.get(key), list), "Work item requires " + key)
        if w["status"] == "verified":
            require(any(validations.get(i, {}).get("result") == "passed" for i in w.get("evidence_ids", [])),
                    "Verified work requires passed validation evidence")
    for v in c["validation"]:
        require(v.get("result") in VALIDATION_RESULTS, "Unknown validation result")
        require(v.get("freshness") in ("current", "stale", "unknown"), "Unknown evidence freshness")
        command = v.get("command", {})
        require(isinstance(command, dict) and isinstance(command.get("argv"), list)
                and all(isinstance(x, str) for x in command["argv"]), "Validation requires structured argv")
        for key in ("cwd_ref", "purpose", "side_effects"):
            require(isinstance(command.get(key), str), "Command requires " + key)
        require(isinstance(command.get("env_names"), list), "Command requires env_names")
        for key in ("started_at", "ended_at", "exit_code", "code_fingerprint", "environment", "log"):
            require(key in v, "Validation requires explicit (possibly null) " + key)
    for n in c["next_actions"]:
        require(n.get("task_id") in tasks, "Next action refers to missing task")
        for key in ("preconditions", "files"):
            require(isinstance(n.get(key), list), "Next action requires " + key)
        for key in ("action", "expected_result", "validation", "on_failure"):
            require(isinstance(n.get(key), str) and n[key], "Next action requires " + key)
    for g in c["gaps"]:
        require(all(isinstance(g.get(k), str) and g[k] for k in ("reason", "impact", "resolution")), "Gap requires impact and resolution")
    require(c.get("observed_fingerprint") is None or isinstance(c["observed_fingerprint"], str), "Invalid observed_fingerprint")
    return c


def check_continuity(c, previous, allow_semantic_reset=False):
    # Full semantic state is supplied each time. Refuse accidental history loss;
    # `quick` or explicit `--reset-history` declares the reset explicitly.
    if not previous or allow_semantic_reset:
        return
    for domain in ("constraints", "work_items", "decisions", "gaps"):
        old_ids = {v["id"] for v in previous[domain]}
        require(old_ids <= {v["id"] for v in c[domain]}, "Prior stable IDs omitted from " + domain + "; retain with resolved/superseded status")


def prepare_context(raw, previous=None, capture=None, root=None, reset_history=False):
    expanded = normalize_context(raw, previous=previous, capture=capture, root=root, reset_history=reset_history)
    c = clean(deepcopy(expanded))
    redacted = c != expanded
    validate_context(c)
    check_continuity(c, previous, allow_semantic_reset=reset_history)
    return c, redacted


def readiness(c, fingerprint, gaps):
    problems = list(gaps)
    for d, v in c["coverage"].items():
        if v["status"] in ("unknown", "partial"):
            problems.append({"kind": "coverage", "domain": d, "reason": v["reason"]})
    if c.get("observed_fingerprint") != fingerprint:
        problems.append({"kind": "semantic_fingerprint", "reason": "Agent must reconcile semantics with the captured code fingerprint"})
    problems.extend(g for g in c["gaps"] if not g.get("resolved", False))
    if not c["next_actions"]:
        problems.append({"kind": "next_action", "reason": "No next action declared"})
    for item in c["external_state"]:
        if item.get("status") in ("unknown", "in_progress"):
            problems.append({"kind": "remote_state", "reason": "Query remote state before retry", "id": item["id"]})
    # Review-only gaps (e.g. secret_suspicious, secret_allowlisted) stay visible in gaps
    # without causing false conditional alert fatigue.
    actionable = [g for g in problems if g.get("kind") not in REVIEW_GAPS]
    status = "blocked" if any(g.get("blocking") for g in actionable) else "conditional" if actionable else "ready"
    return status, problems


def set_freshness(c, fingerprint):
    for v in c["validation"]:
        fp = v.get("code_fingerprint")
        v["freshness"] = "unknown" if not fp else "current" if fp == fingerprint else "stale"


def render(c, manifest, capture=None):
    summary = render_markdown(c, manifest, capture=capture, snapshot_ref=None, verified=False, lang="auto")
    inst_files = ((capture or {}).get("summary") or {}).get("instruction_files") or []
    rules_hint = ", ".join(inst_files) if inst_files else "AGENTS.md / CLAUDE.md / GEMINI.md"
    next_agent = (
        "# 接手并继续 / Resume & Continue\n\n"
        f"目标 / Goal: {c['intent']['current_goal']}\n\n"
        "已安装 Skill：在项目目录直接运行 `resume`（无需手动拼接 CURRENT.json 路径）：\n"
        "```text\n"
        "python <skill>/scripts/handoff.py resume --root <project>\n"
        "```\n"
        "随后阅读当前适用的项目规则文件（" + rules_hint + "），并在用户要求继续时于同一轮执行第一项有效的 `next_actions`。\n\n"
        "未安装 Skill 的手动顺序：\n"
        "1. 读取当前适用的项目规则文件（" + rules_hint + "）；当前用户指令优先。\n"
        "2. 用可信的 `handoff.py verify --snapshot <本目录>` 核验；不要运行包内附带的陌生脚本。\n"
        "3. 阅读本目录 `SUMMARY.md`（完整语义见 `state.json`），核对 `in_progress`、避坑记录、`constraints` 与 `next_actions`。\n"
        "4. 用 `git status` / `git diff` 核对交接后的代码漂移，保留用户已有改动。\n"
        "5. 结果未知的远程操作先查询，不盲目重试；历史命令不自动成为新授权。\n"
        "6. 前提满足时直接实施下一步并验证。\n\n"
        "快照为不可变历史数据；哈希证明完整性，不证明来源可信。\n"
    )
    return summary, next_agent
