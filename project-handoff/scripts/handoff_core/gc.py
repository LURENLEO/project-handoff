"""Prune old/orphaned snapshots, stale staging transactions, and unreferenced shared objects."""
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .common import HandoffError, read_json, result
from .store import Lock, locate
from .validate import is_hex64

SNAPSHOT_NAME = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{8}$")


def dir_size(path):
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def collect_referenced_objects(store_path, excluded_snapshot_dirs=()):
    """Scan all workspaces/streams in store to find every shared object still referenced.

    Returns (referenced_hashes_set, safe_to_prune_objects_bool).
    If any live manifest or staging transaction cannot be parsed safely, refuses object deletion.
    """
    referenced = set()
    excluded = {p.resolve() for p in excluded_snapshot_dirs}
    ws_root = store_path / "workspaces"
    if not ws_root.is_dir():
        return referenced, True
    for stream_dir in ws_root.glob("*/streams/*"):
        if not stream_dir.is_dir():
            continue
        # Active staging directories may be writing or referencing blobs -> stay conservative.
        staging_dir = stream_dir / ".staging"
        if staging_dir.is_dir():
            for st in staging_dir.iterdir():
                if st.is_dir() and st.resolve() not in excluded:
                    return referenced, False
        snaps_dir = stream_dir / "snapshots"
        if not snaps_dir.is_dir():
            continue
        for entry in snaps_dir.iterdir():
            if not entry.is_dir() or not SNAPSHOT_NAME.fullmatch(entry.name):
                continue
            if entry.resolve() in excluded:
                continue
            manifest_path = entry / "manifest.json"
            if not manifest_path.is_file():
                return referenced, False
            try:
                m = read_json(manifest_path)
            except HandoffError:
                return referenced, False
            if m.get("payload_storage") == "shared":
                objs = m.get("objects")
                if not isinstance(objs, dict):
                    return referenced, False
                referenced.update(h for h in objs if is_hex64(h))
    return referenced, True


def find_unreferenced_objects(store_path, excluded_snapshot_dirs=()):
    objects_dir = store_path / "objects"
    if not objects_dir.is_dir():
        return [], True
    referenced, safe = collect_referenced_objects(store_path, excluded_snapshot_dirs)
    if not safe:
        return [], False
    orphans = []
    for sub in sorted(objects_dir.iterdir()):
        if not sub.is_dir() or len(sub.name) != 2:
            continue
        for item in sorted(sub.iterdir()):
            if item.is_file() and is_hex64(item.name) and item.name not in referenced:
                orphans.append((item.name, item, item.stat().st_size))
    return orphans, True


def gc(root=".", store=None, stream="default", keep_last=None, older_than=None,
       prune_staging=False, prune_chain=False, prune_objects=True, apply=False, dry_run=False):
    if keep_last is not None and keep_last < 0:
        raise HandoffError("--keep-last must be >= 0", 2)
    if older_than is not None and older_than < 0:
        raise HandoffError("--older-than must be >= 0 days", 2)
    store_path, folder, identity = locate(root, store, stream)
    snapshot_list, manifests = [], {}
    current_id = None
    if folder and (folder / "CURRENT.json").exists():
        pointer = read_json(folder / "CURRENT.json")
        current_id = pointer.get("snapshot_id")
    if folder and (folder / "snapshots").exists():
        for entry in sorted((folder / "snapshots").iterdir()):
            if not entry.is_dir() or not SNAPSHOT_NAME.fullmatch(entry.name):
                continue  # unexpected entries are never touched
            try:
                m = read_json(entry / "manifest.json")
                manifests[entry.name] = dict(
                    parent=m.get("parent_snapshot_id"),
                    ended=m.get("captured_ended_at"),
                    size=dir_size(entry),
                )
            except HandoffError:
                manifests[entry.name] = dict(parent=None, ended=None, size=dir_size(entry))
            snapshot_list.append(entry.name)

    # Default protects CURRENT + all ancestors; --prune-chain protects CURRENT and lets
    # --keep-last / --older-than prune older linear history snapshots safely.
    if prune_chain:
        protected = {current_id} if current_id else set()
    else:
        protected, cursor = set(), current_id
        while cursor and cursor not in protected:
            protected.add(cursor)
            cursor = (manifests.get(cursor) or {}).get("parent")

    candidates = []
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than)).isoformat() if older_than is not None else None
    for sid in snapshot_list:
        if sid in protected:
            continue
        info = manifests[sid]
        if cutoff and info["ended"] and info["ended"] >= cutoff:
            continue
        candidates.append(sid)
    if keep_last is not None:
        ranked = sorted(snapshot_list, key=lambda sid: (manifests[sid]["ended"] or "", sid))
        keep = set(ranked[-keep_last:]) if keep_last else set()
        candidates = [sid for sid in candidates if sid not in keep]

    staging = []
    if folder and prune_staging and (folder / ".staging").exists():
        staging = sorted(p.name for p in (folder / ".staging").iterdir() if p.is_dir())

    excluded_dirs = []
    if folder:
        excluded_dirs += [folder / "snapshots" / sid for sid in candidates]
        excluded_dirs += [folder / ".staging" / name for name in staging]

    orphan_objects, objects_safe = ([], True)
    if prune_objects and store_path.is_dir():
        orphan_objects, objects_safe = find_unreferenced_objects(store_path, excluded_dirs)

    freed = sum(manifests[sid]["size"] or 0 for sid in candidates)
    staging_freed = sum(dir_size(folder / ".staging" / name) for name in staging) if folder and prune_staging else 0
    objects_freed = sum(size for _, _, size in orphan_objects)

    deleted = []
    deleted_objects = []
    if apply and folder:
        with Lock(folder / ".writer.lock"):
            for sid in candidates:
                target = folder / "snapshots" / sid
                if target.is_dir() and SNAPSHOT_NAME.fullmatch(target.name):
                    shutil.rmtree(target)
                    deleted.append(sid)
            if prune_staging:
                for name in staging:
                    shutil.rmtree(folder / ".staging" / name, ignore_errors=True)
        if prune_objects and store_path.is_dir():
            with Lock(store_path / ".config.lock"):
                live_orphans, objects_safe = find_unreferenced_objects(store_path)
                if objects_safe:
                    for h, obj_path, _ in live_orphans:
                        try:
                            obj_path.unlink()
                            deleted_objects.append(h)
                        except OSError:
                            pass
                    # Clean empty 2-char shard directories cleanly.
                    objects_dir = store_path / "objects"
                    if objects_dir.is_dir():
                        for sub in objects_dir.iterdir():
                            if sub.is_dir():
                                try:
                                    sub.rmdir()
                                except OSError:
                                    pass

    warnings = []
    if candidates or staging or orphan_objects:
        warnings.append(
            "CURRENT is never removed; receipts are kept" if prune_chain
            else "CURRENT and its ancestor chain are never removed (pass --prune-chain to prune older linear history); receipts are kept"
        )
    if prune_objects and not objects_safe:
        warnings.append("Shared object sweep skipped because active staging transactions or unreadable manifests exist")

    has_work = bool(candidates or staging or orphan_objects)
    return result(
        "gc", readiness="not_applicable", applied=apply, stream=stream, prune_chain=prune_chain,
        snapshots_total=len(snapshot_list),
        protected_count=sum(1 for sid in snapshot_list if sid in protected),
        candidates=[dict(snapshot_id=sid, captured_ended_at=manifests[sid]["ended"], size_bytes=manifests[sid]["size"])
                    for sid in candidates],
        staging_transactions=staging,
        orphan_objects_count=len(orphan_objects),
        objects_freed_bytes=objects_freed,
        freed_bytes=freed + staging_freed + objects_freed,
        deleted=deleted,
        deleted_objects=deleted_objects,
        warnings=warnings,
        next_steps=["Re-run with --apply to delete these candidates"] if not apply and has_work else [],
    )
