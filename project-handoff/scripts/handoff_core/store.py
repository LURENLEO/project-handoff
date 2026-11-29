import json
import os
import platform
import socket
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .common import HandoffError, REVIEW_GAPS, VERSION, TOOL_VERSION, digest, encoded, fault, no_links, now, read_json, replace, result, safe_path, sync_dir, write_bytes
from .collect import collect
from .context import check_continuity, is_canonical_context, prepare_context, readiness, render, set_freshness
from .redact import clean
from .validate import verify_snapshot


class Lock:
    def __init__(self, path):
        self.path = path
        self.token = uuid.uuid4().hex

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise HandoffError("Writer lock exists; inspect owner, do not remove by age", 5) from exc
        with os.fdopen(fd, "wb") as f:
            f.write(encoded(dict(token=self.token, pid=os.getpid(), host=socket.gethostname(), created_at=now())))
            f.flush()
            os.fsync(f.fileno())
        return self

    def __exit__(self, *_):
        try:
            if self.path.exists() and read_json(self.path).get("token") == self.token:
                self.path.unlink()
        except OSError:
            pass  # Lock removed externally; release is best-effort and must not mask the result.


def locate(root, store=None, stream="default", create=False):
    root = Path(root).resolve()
    if not root.is_dir():
        raise HandoffError("Project root must exist", 4)
    safe_path(stream)
    if "/" in stream:
        raise HandoffError("stream must be one path component")
    store = no_links(Path(store).absolute() if store else root / ".handoff")
    config_path = store / "config.json"
    if create:
        store.mkdir(parents=True, exist_ok=True)
        with Lock(store / ".config.lock"):
            config = read_json(config_path) if config_path.exists() else dict(schema_version=VERSION, project_id="p-" + uuid.uuid4().hex, workspaces={})
            key = digest(os.fsencode(str(root)))[:20]
            if key not in config["workspaces"]:
                config["workspaces"][key] = dict(workspace_id="w-" + uuid.uuid4().hex[:12], root_hint=str(root))
                temp = store / (".config-" + uuid.uuid4().hex)
                write_bytes(temp, encoded(config))
                replace(temp, config_path)
    elif config_path.exists():
        config = read_json(config_path)
        key = digest(os.fsencode(str(root)))[:20]
    else:
        return store, None, None
    if key not in config["workspaces"]:
        return store, None, None
    wid = config["workspaces"][key]["workspace_id"]
    safe_path(wid)
    identity = dict(project_id=config["project_id"], workspace_id=wid, stream_id=stream)
    folder = no_links(store / "workspaces" / wid / "streams" / stream)
    return store, folder, identity


def resolve_entry(snapshot=None, root=".", store=None, stream="default"):
    """Resolve an explicit snapshot path or auto-locate CURRENT.json for root/stream."""
    if snapshot:
        return snapshot
    _, folder, _ = locate(root, store, stream)
    if folder and (folder / "CURRENT.json").exists():
        return str(folder / "CURRENT.json")
    raise HandoffError("No snapshot found for this workspace/stream; run save or quick first, or pass --snapshot", 4)


def write_shared_object(store, h, data):
    """Store an immutable blob once in <store>/objects/<ab>/<sha256>."""
    obj_dir = no_links(store / "objects" / h[:2])
    obj_dir.mkdir(parents=True, exist_ok=True)
    target = obj_dir / h
    if target.is_file():
        if target.stat().st_size == len(data) and digest(target.read_bytes()) == h:
            return
    temp = obj_dir / (".obj-" + uuid.uuid4().hex)
    try:
        write_bytes(temp, data)
        replace(temp, target)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def save(root=".", context_path=None, store=None, stream="default", include_ignored=(),
         max_file=None, mode="session", reset_history=False, raw_context=None):
    if raw_context is not None:
        raw = raw_context
    elif context_path == "-":
        try:
            raw = json.loads(sys.stdin.read())
        except ValueError as exc:
            raise HandoffError("Invalid JSON document from stdin", 2) from exc
    elif context_path:
        raw = read_json(context_path)
    else:
        raise HandoffError("Provide --context <file|-> or inline flags such as --goal", 2)
    return publish(root, raw, "save", store, stream, include_ignored, max_file,
                   mode=mode, allow_semantic_reset=reset_history)


def publish(root, raw, operation="save", store=None, stream="default", include_ignored=(), max_file=None,
            mode="session", allow_semantic_reset=False, warnings=None, next_steps=None):
    if mode not in ("session", "full"):
        raise HandoffError("Unsupported capture mode: " + str(mode), 2)
    root = Path(root).resolve()
    canonical = is_canonical_context(raw)
    # Fail fast on schema/placeholder/version errors before taking locks or writing staging files.
    prelim_context, prelim_redacted = prepare_context(raw, reset_history=allow_semantic_reset)
    store, folder, identity = locate(root, store, stream, create=True)
    with Lock(folder / ".writer.lock"):
        previous, parent = None, None
        current = folder / "CURRENT.json"
        if current.exists():
            _, old, previous, _ = verify_snapshot(current)
            parent = old["snapshot_id"]
        if canonical:
            check_continuity(prelim_context, previous, allow_semantic_reset)
        sid = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        stage = folder / ".staging" / sid
        stage.mkdir(parents=True)
        write_bytes(stage / "context-draft.json", encoded(prelim_context))
        started = now()
        options = dict(include_ignored=include_ignored, mode=mode)
        if max_file is not None:
            options["max_file"] = max_file
        stable = False
        for _ in range(3):
            before, payloads = collect(root, store, **options)
            after, _ = collect(root, store, **options)
            if before["consistency_token"] == after["consistency_token"]:
                stable = True
                break
        if not stable:
            write_bytes(stage / "unstable.json", encoded(dict(stability="unstable", before=before["fingerprint"], after=after["fingerprint"])))
            raise HandoffError("Workspace changed during all three capture attempts; CURRENT unchanged", 5,
                               {"stability": "unstable", "draft_path": str(stage)})
        capture = before
        fp = capture["fingerprint"]
        if canonical:
            context, redacted = prelim_context, prelim_redacted
        else:
            context, redacted = prepare_context(raw, previous=previous, capture=capture, root=root, reset_history=allow_semantic_reset)
        set_freshness(context, fp)
        capture_gaps = list(capture["gaps"])
        capture_gaps.extend({"kind": "excluded", **x} for x in capture["exclusions"] if x["required_for_restore"] or x["layer"] in ("baseline", "index"))
        captured_files = {x["path"]: x for x in capture["working"]}
        indexed_files = {x["path"] for x in capture["index"]}
        for asset in context["assets"]:
            p = asset.get("path")
            if p in captured_files and (captured_files[p].get("payload") or captured_files[p].get("sha256")):
                file_hash = captured_files[p].get("payload") or captured_files[p].get("sha256")
                if asset.get("sha256") and asset["sha256"] != file_hash:
                    capture_gaps.append({"kind": "asset_changed", "id": asset["id"], "reason": "Attachment hash differs from semantic observation"})
            elif mode == "session" and p in indexed_files and (root / p).is_file():
                if asset.get("sha256") and asset["sha256"] != digest((root / p).read_bytes()):
                    capture_gaps.append({"kind": "asset_changed", "id": asset["id"], "reason": "Attachment hash differs from semantic observation"})
            else:
                capture_gaps.append({"kind": "missing_asset", "id": asset["id"], "reason": "Referenced attachment has no captured byte payload"})
        if redacted:
            capture_gaps.append({"kind": "redacted_context", "reason": "Sensitive semantic values filtered before persistence; review affected facts"})
        ready, gaps = readiness(context, fp, capture_gaps)
        restore_blockers = [g for g in capture_gaps if g.get("kind") not in REVIEW_GAPS]
        portability = "local_only" if (mode == "session" or restore_blockers) else "self_contained"
        context.update(schema_version=VERSION, snapshot_id=sid, parent_snapshot_id=parent, identity=identity)
        manifest = dict(
            schema_version=VERSION, tool_version=TOOL_VERSION, snapshot_id=sid, parent_snapshot_id=parent,
            identity=identity, captured_started_at=started, captured_ended_at=now(), code_fingerprint=fp,
            capture_mode=mode, payload_storage="shared",
            stability="double_checked", readiness=ready, portability=portability, exclusions=capture["exclusions"],
            gaps=gaps, required_capabilities=[], files={}, objects={}, capture_platform=platform.system(),
            scope="Uncommitted changes and semantic handoff state" if mode == "session"
            else "Declared source and semantic materials; no system environment or external service state",
        )
        for h, data in payloads.items():
            write_shared_object(store, h, data)
            manifest["objects"][h] = dict(size=len(data), sha256=h)
        summary, next_agent = render(context, manifest, capture=capture)
        files = {
            "state.json": encoded(context),
            "SUMMARY.md": summary.encode("utf-8"),
            "NEXT_AGENT.md": next_agent.encode("utf-8"),
            "evidence/capture.json": encoded(capture),
        }
        (stage / "context-draft.json").unlink()
        for name, data in files.items():
            write_bytes(stage / name, data)
            manifest["files"][name] = dict(size=len(data), sha256=digest(data), purpose="handoff",
                                           type="file", mode="0644", encoding="utf-8", original=False)
        write_bytes(stage / "manifest.json", encoded(manifest))
        verify_snapshot(stage)
        fault("before_rename")
        final = folder / "snapshots" / sid
        final.parent.mkdir(parents=True, exist_ok=True)
        replace(stage, final)
        fault("after_rename")
        pointer = dict(schema_version=VERSION, snapshot_id=sid, manifest_sha256=digest(encoded(manifest)))
        temp = folder / (".CURRENT-" + uuid.uuid4().hex)
        write_bytes(temp, encoded(pointer))
        fault("before_pointer")
        replace(temp, current)
        fault("after_pointer")
    default_warnings = []
    if mode == "session":
        default_warnings.append("Lightweight session snapshot (local_only); use --mode full before cross-machine export")
    default_next = [
        "In the next session, run: resume --root " + str(root),
        "Or share SUMMARY.md / NEXT_AGENT.md from " + str(final),
    ]
    return result(
        operation, integrity="valid", readiness=ready, portability=portability,
        capture_mode=mode, current_goal=context["intent"]["current_goal"],
        snapshot_path=str(final), current_path=str(current),
        summary_path=str(final / "SUMMARY.md"), gaps=gaps, code_fingerprint=fp,
        git_summary=capture.get("summary"),
        warnings=warnings if warnings is not None else default_warnings,
        next_steps=next_steps if next_steps is not None else default_next,
    )


def inspect(root=".", store=None, stream="default"):
    store, folder, identity = locate(root, store, stream)
    snapshots, orphans, current_id, current_mode = [], [], None, "session"
    if folder and (folder / "CURRENT.json").exists():
        _, m, _, _ = verify_snapshot(folder / "CURRENT.json")
        current_id = m["snapshot_id"]
        current_mode = m.get("capture_mode", "full")
    capture, _ = collect(Path(root).resolve(), store, mode=current_mode)
    if folder and (folder / "snapshots").exists():
        for path in sorted((folder / "snapshots").iterdir()):
            if path.is_dir():
                _, m, _, _ = verify_snapshot(path)
                snapshots.append(dict(
                    snapshot_id=m["snapshot_id"], parent=m["parent_snapshot_id"],
                    readiness=m["readiness"], capture_mode=m.get("capture_mode", "full"),
                ))
        ancestors = set()
        by_id = {x["snapshot_id"]: x for x in snapshots}
        cursor = current_id
        while cursor and cursor not in ancestors:
            ancestors.add(cursor)
            cursor = by_id.get(cursor, {}).get("parent")
        orphans = [x["snapshot_id"] for x in snapshots if x["snapshot_id"] not in ancestors]
    objects_dir = store / "objects"
    obj_count = sum(1 for p in objects_dir.rglob("*") if p.is_file() and not p.name.startswith(".")) if objects_dir.is_dir() else 0
    return result(
        "inspect", integrity="valid" if current_id else "not_checked", identity=identity,
        capture_mode=current_mode, code_fingerprint=capture["fingerprint"],
        current_path=str(folder / "CURRENT.json") if folder and current_id else None,
        snapshots=snapshots, current_snapshot_id=current_id, orphan_snapshots=orphans,
        shared_objects_count=obj_count, git_summary=capture.get("summary"), capture=capture,
        available_streams=[p.name for p in folder.parent.iterdir() if p.is_dir()] if folder and folder.parent.exists() else [],
        incomplete_transactions=[p.name for p in (folder / ".staging").iterdir()] if folder and (folder / ".staging").exists() else [],
    )
