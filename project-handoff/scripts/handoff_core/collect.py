import base64
import os
import shutil
import stat
from pathlib import Path
from .common import HandoffError, INSTRUCTION_FILES, MAX_FILE, MAX_TOTAL, digest, encoded, run_git, safe_source_path
from .redact import allowlisted, assignment_secret, clean_text, literal_secret, load_redact_config, sensitive_path

SKIP_DIRS = {"node_modules", "__pycache__", ".venv", "venv", ".cache", "dist", "build", ".pytest_cache"}
MAX_DIFF_PREVIEW_CHARS = 4000
MAX_DIFF_PREVIEW_LINES = 100


def fingerprint(capture):
    data = {k: v for k, v in capture.items() if k not in ("objects", "max_file", "fingerprint", "consistency_token", "summary")}
    data["exclusions"] = [x for x in data["exclusions"] if x["required_for_restore"] or x["layer"] in ("baseline", "index")]
    if capture["git"]:
        data["git"] = {k: v for k, v in capture["git"].items() if k not in ("index_hash", "status_hash")}
    return digest(encoded(data))


def path_record(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return {"encoding": "base64", "bytes": base64.b64encode(raw).decode()}


def git_info(root):
    if not shutil.which("git"):
        if (root / ".git").exists():
            raise HandoffError("Git metadata exists but Git is unavailable", 7)
        return None
    r = run_git(root, "rev-parse", "--show-toplevel", check=False)
    if r.returncode:
        return None
    if Path(os.fsdecode(r.stdout.strip())).resolve() != root:
        raise HandoffError("Use the actual Git workspace root, not a subdirectory", 4)
    return os.fsdecode(run_git(root, "rev-parse", "--absolute-git-dir").stdout.strip())


def detect_instruction_files(root):
    found = [rel for rel in INSTRUCTION_FILES if (root / rel).is_file()]
    rules_dir = root / ".agents" / "rules"
    if rules_dir.is_dir():
        for p in sorted(rules_dir.glob("*.md")):
            if p.is_file():
                found.append(p.relative_to(root).as_posix())
    return found


def parse_porcelain_v2(raw_bytes):
    """Parse `git status --porcelain=v2 -z --untracked-files=all` safely (handling renames)."""
    entries = raw_bytes.split(b"\0")
    staged, unstaged, untracked, deleted, conflicted = set(), set(), set(), set(), set()
    dirty, non_utf8 = set(), []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        tag = entry[:2]
        if tag == b"1 ":
            parts = entry.split(b" ", 8)
            if len(parts) < 9:
                continue
            xy = parts[1].decode("ascii", errors="replace")
            path = path_record(parts[8])
            if isinstance(path, str):
                dirty.add(path)
                if len(xy) >= 2:
                    if xy[0] != ".":
                        staged.add(path)
                    if xy[1] != ".":
                        unstaged.add(path)
                    if xy[0] == "D" or xy[1] == "D":
                        deleted.add(path)
            else:
                non_utf8.append(path)
        elif tag == b"2 ":
            parts = entry.split(b" ", 9)
            orig_raw = entries[i] if i < len(entries) else b""
            i += 1
            if len(parts) < 10:
                continue
            xy = parts[1].decode("ascii", errors="replace")
            path = path_record(parts[9])
            orig = path_record(orig_raw) if orig_raw else None
            if isinstance(path, str):
                dirty.add(path)
                if len(xy) >= 2:
                    if xy[0] != ".":
                        staged.add(path)
                    if xy[1] != ".":
                        unstaged.add(path)
            else:
                non_utf8.append(path)
            if isinstance(orig, str):
                dirty.add(orig)
            elif orig is not None:
                non_utf8.append(orig)
        elif tag == b"u ":
            parts = entry.split(b" ", 10)
            if len(parts) < 11:
                continue
            path = path_record(parts[10])
            if isinstance(path, str):
                dirty.add(path)
                conflicted.add(path)
            else:
                non_utf8.append(path)
        elif tag == b"? ":
            path = path_record(entry[2:])
            if isinstance(path, str):
                dirty.add(path)
                untracked.add(path)
            else:
                non_utf8.append(path)
    return dict(dirty=dirty, staged=staged, unstaged=unstaged, untracked=untracked,
                deleted=deleted, conflicted=conflicted, non_utf8=non_utf8)


def batch_read_git_objects(root, oid_meta, max_file):
    """Fetch Git object sizes and raw bytes in 2 batch subprocesses instead of 2*N spawns."""
    if not oid_meta:
        return {}, set()
    ordered = list(oid_meta.keys())
    query = ("\n".join(ordered) + "\n").encode("ascii")
    check_out = run_git(root, "cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)", data=query).stdout
    oversized = set()
    to_fetch = []
    for line in check_out.splitlines():
        if not line:
            continue
        parts = line.decode("ascii").split()
        if len(parts) != 3 or parts[1] == "missing":
            raise HandoffError("Git object missing during batch read", 4)
        oid, kind, size_str = parts
        size = int(size_str)
        if size > max_file:
            oversized.add(oid)
        else:
            to_fetch.append(oid)
    fetched = {}
    if to_fetch:
        batch_query = ("\n".join(to_fetch) + "\n").encode("ascii")
        buf = run_git(root, "cat-file", "--batch", data=batch_query).stdout
        pos = 0
        end = len(buf)
        for expected_oid in to_fetch:
            nl = buf.find(b"\n", pos)
            if nl < 0:
                raise HandoffError("Truncated git cat-file --batch stream", 4)
            header = buf[pos:nl].decode("ascii").split()
            if len(header) != 3 or header[0] != expected_oid:
                raise HandoffError("Unexpected git cat-file --batch header", 4)
            oid, kind, size_str = header
            size = int(size_str)
            start = nl + 1
            stop = start + size
            if stop > end:
                raise HandoffError("Truncated git cat-file --batch payload", 4)
            fetched[oid] = (kind, buf[start:stop])
            pos = stop + 1  # trailing newline emitted by git cat-file --batch
    return fetched, oversized


def truncate_text(text, max_chars=MAX_DIFF_PREVIEW_CHARS, max_lines=MAX_DIFF_PREVIEW_LINES):
    text = clean_text(text).strip()
    if not text:
        return ""
    lines = text.splitlines()
    truncated = False
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True
    joined = "\n".join(lines)
    if len(joined) > max_chars:
        joined = joined[:max_chars].rstrip()
        truncated = True
    return joined + ("\n... (truncated)" if truncated else "")


def collect_git_summary(root, git, status_sets, safe_paths, instruction_files):
    branch_ref = git.get("branch")
    short_branch = branch_ref[len("refs/heads/"):] if branch_ref and branch_ref.startswith("refs/heads/") else ("detached" if git.get("head") else "unborn")
    recent_commits = []
    if git.get("head"):
        log_res = run_git(root, "log", "-n", "5", "--format=%h %s", check=False)
        if log_res.returncode == 0:
            recent_commits = [clean_text(line) for line in log_res.stdout.decode("utf-8", errors="replace").splitlines() if line.strip()]
    changed_files = {
        key: sorted(p for p in status_sets[key] if p in safe_paths)
        for key in ("staged", "unstaged", "untracked", "deleted", "conflicted")
    }
    unstaged_paths = sorted(p for p in (status_sets["unstaged"] | status_sets["deleted"]) if p in safe_paths)
    staged_paths = sorted(p for p in status_sets["staged"] if p in safe_paths)
    diff_stat = ""
    staged_diff_stat = ""
    diff_preview = ""
    if unstaged_paths:
        r = run_git(root, "diff", "--no-ext-diff", "--no-textconv", "--stat", "--", *unstaged_paths[:200], check=False)
        if r.returncode == 0:
            diff_stat = truncate_text(r.stdout.decode("utf-8", errors="replace"), max_chars=2000, max_lines=40)
        p = run_git(root, "diff", "--no-ext-diff", "--no-textconv", "--unified=2", "--", *unstaged_paths[:50], check=False)
        if p.returncode == 0:
            diff_preview = truncate_text(p.stdout.decode("utf-8", errors="replace"))
    if staged_paths:
        r = run_git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--stat", "--", *staged_paths[:200], check=False)
        if r.returncode == 0:
            staged_diff_stat = truncate_text(r.stdout.decode("utf-8", errors="replace"), max_chars=2000, max_lines=40)
        if not diff_preview:
            p = run_git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--unified=2", "--", *staged_paths[:50], check=False)
            if p.returncode == 0:
                diff_preview = truncate_text(p.stdout.decode("utf-8", errors="replace"))
    return dict(
        branch=short_branch,
        head=(git.get("head") or "")[:12] or None,
        recent_commits=recent_commits,
        changed_files=changed_files,
        diff_stat=diff_stat,
        staged_diff_stat=staged_diff_stat,
        diff_preview=diff_preview,
        instruction_files=instruction_files,
    )


def collect(root, store=None, include_ignored=(), max_file=MAX_FILE, mode="full"):
    if mode not in ("session", "full"):
        raise HandoffError("Unsupported capture mode: " + str(mode), 2)
    root = Path(root).resolve()
    store = Path(store).resolve() if store else root / ".handoff"
    redact_config = load_redact_config(store)
    blobs, exclusions, gaps, objects = {}, [], [], {}
    total = 0
    flagged = set()

    def exclude(path, reason, layer, required=True):
        exclusions.append({"path": clean_text(path) if isinstance(path, str) else path,
                           "reason": reason, "layer": layer, "required_for_restore": required})

    def allowed(path, layer):
        if not isinstance(path, str):
            exclude(path, "Non-UTF-8 filename requires byte mapping", layer)
            return False
        if any(p.lower() == ".handoff" for p in path.split("/")) or (root / path).is_relative_to(store):
            exclude(path, "Handoff storage excluded to prevent recursive capture", layer, False)
            return False
        try:
            safe_source_path(path)
        except HandoffError as exc:
            exclude(path, str(exc), layer)
            return False
        if allowlisted(path, redact_config["allow_globs"]):
            return True
        if sensitive_path(path):
            exclude(path, "High-risk filename", layer)
            return False
        return True

    def payload(data, path, layer, store_blob=True):
        nonlocal total
        if allowlisted(path, redact_config["allow_globs"]):
            if path not in flagged:
                flagged.add(path)
                gaps.append({"kind": "secret_allowlisted", "path": path,
                             "reason": "redact.json allow_globs matched; secret scan skipped for review"})
        elif literal_secret(data):
            exclude(path, "Possible credential detected; original bytes excluded", layer)
            return None
        elif redact_config["strict"] and assignment_secret(data):
            exclude(path, "Possible credential detected; original bytes excluded", layer)
            return None
        elif assignment_secret(data) and path not in flagged:
            flagged.add(path)
            gaps.append({"kind": "secret_suspicious", "path": path,
                         "reason": "Assignment-shaped secret pattern matched; bytes included for review"})
        h = digest(data)
        if store_blob and h not in blobs:
            total += len(data)
            if total > MAX_TOTAL:
                raise HandoffError("Capture exceeds total memory limit; narrow declared scope", 4)
            blobs[h] = data
        return h

    gitdir = git_info(root)
    git = None
    base, index, work = [], [], []
    paths, tracked = set(), set()
    status_sets = None
    instruction_files = detect_instruction_files(root)

    if gitdir:
        head_result = run_git(root, "rev-parse", "--verify", "HEAD", check=False)
        head = head_result.stdout.decode().strip() if not head_result.returncode else None
        branch_result = run_git(root, "symbolic-ref", "-q", "HEAD", check=False)
        branch = branch_result.stdout.decode().strip() if not branch_result.returncode else None
        operation = []
        for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer", "BISECT_LOG"):
            if (Path(gitdir) / name).exists():
                operation.append(name)
        index_path = Path(gitdir) / "index"
        index_hash = digest(index_path.read_bytes()) if index_path.exists() else None
        git = dict(head=head, branch=branch, detached=bool(head and not branch), operations=operation,
                   index_hash=index_hash, object_format=run_git(root, "rev-parse", "--show-object-format").stdout.decode().strip())
        if operation:
            gaps.append({"kind": "git_operation", "reason": "Active Git operation; local continuation only, cross-workspace operation restore unsupported"})
        flags = run_git(root, "ls-files", "-v", "-z").stdout.split(b"\0")
        special_flags = [path_record(x[2:]) for x in flags if x and (chr(x[0]).islower() or x[:1] == b"S")]
        if special_flags:
            gaps.append({"kind": "index_flags", "reason": "assume-unchanged/skip-worktree flags cannot be restored", "paths": special_flags})
        git["special_flags"] = special_flags

        raw_porcelain = run_git(root, "status", "--porcelain=v2", "-z", "--untracked-files=all").stdout
        git["status_porcelain_b64"] = base64.b64encode(raw_porcelain).decode()
        status_sets = parse_porcelain_v2(raw_porcelain)

        oid_meta = {}  # oid -> list of (kind, path)
        if mode == "full":
            if head:
                oid_meta.setdefault(head, []).append(("commit", "<HEAD commit>"))
                root_tree = run_git(root, "rev-parse", "HEAD^{tree}").stdout.decode().strip()
                git["tree"] = root_tree
                oid_meta.setdefault(root_tree, []).append(("tree", "<root tree>"))
                for record in run_git(root, "ls-tree", "-r", "-t", "-z", "HEAD").stdout.split(b"\0"):
                    if not record:
                        continue
                    meta, raw_path = record.split(b"\t", 1)
                    fmode, kind, oid = meta.decode().split()
                    path = path_record(raw_path)
                    if not allowed(path, "baseline"):
                        continue
                    if kind == "tree":
                        oid_meta.setdefault(oid, []).append((kind, path))
                        continue
                    item = dict(path=path, mode=fmode, oid=oid, kind=kind, payload=None)
                    if kind == "commit":
                        gaps.append({"kind": "submodule", "path": path, "reason": "Submodule registered but not recursively captured"})
                    else:
                        oid_meta.setdefault(oid, []).append(("blob", path))
                    base.append(item)
                    tracked.add(path)
            for record in run_git(root, "ls-files", "--stage", "-z").stdout.split(b"\0"):
                if not record:
                    continue
                meta, raw_path = record.split(b"\t", 1)
                fmode, oid, stage = meta.decode().split()
                path = path_record(raw_path)
                if not allowed(path, "index"):
                    continue
                tracked.add(path)
                item = dict(path=path, mode=fmode, oid=oid, stage=int(stage), payload=None)
                if fmode == "160000":
                    gaps.append({"kind": "submodule", "path": path, "reason": "Submodule contents not captured"})
                else:
                    oid_meta.setdefault(oid, []).append(("blob", path))
                if int(stage):
                    gaps.append({"kind": "conflict", "path": path, "reason": "Conflict stages retained; operation restore unsupported"})
                index.append(item)
            fetched, oversized = batch_read_git_objects(root, oid_meta, max_file)
            oid_to_payload = {}
            for oid in oversized:
                for _, ref_path in oid_meta[oid]:
                    exclude(ref_path, "Object exceeds configured file limit", "git")
            for oid, (kind, data) in fetched.items():
                ref_paths = [ref_path for _, ref_path in oid_meta[oid]]
                # Pick first non-allowlisted path if mixed so secret scan stays conservative.
                scan_path = next((rp for rp in ref_paths if not allowlisted(rp, redact_config["allow_globs"])), ref_paths[0])
                h = payload(data, scan_path, "git")
                if h:
                    objects[oid] = {"type": kind, "payload": h, "size": len(data)}
                    oid_to_payload[oid] = h
            for item in base:
                if item["kind"] != "commit":
                    item["payload"] = oid_to_payload.get(item["oid"])
            for item in index:
                if item["mode"] != "160000":
                    item["payload"] = oid_to_payload.get(item["oid"])
            for raw in run_git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.split(b"\0"):
                if raw:
                    path = path_record(raw)
                    if allowed(path, "worktree"):
                        paths.add(path)
            paths |= tracked
        else:
            # Lightweight session mode: capture index metadata (no cat-file spawns)
            # and only inspect dirty / staged / conflicted / untracked worktree files.
            for record in run_git(root, "ls-files", "--stage", "-z").stdout.split(b"\0"):
                if not record:
                    continue
                meta, raw_path = record.split(b"\t", 1)
                fmode, oid, stage = meta.decode().split()
                path = path_record(raw_path)
                if not allowed(path, "index"):
                    continue
                tracked.add(path)
                item = dict(path=path, mode=fmode, oid=oid, stage=int(stage), payload=None)
                if fmode == "160000":
                    gaps.append({"kind": "submodule", "path": path, "reason": "Submodule contents not captured"})
                if int(stage):
                    gaps.append({"kind": "conflict", "path": path, "reason": "Conflict stages retained; operation restore unsupported"})
                index.append(item)
            for path in status_sets["dirty"]:
                if allowed(path, "worktree"):
                    paths.add(path)
            for bad in status_sets["non_utf8"]:
                allowed(bad, "worktree")
    else:
        for folder, dirs, files in os.walk(root, followlinks=False):
            directory = Path(folder)
            if directory != root and (directory / ".git").exists():
                gaps.append({"kind": "nested_repository", "path": directory.relative_to(root).as_posix(), "reason": "Nested repository requires separate capture"})
                dirs[:] = []
                continue
            for name in list(dirs):
                p = directory / name
                rel = p.relative_to(root).as_posix()
                if p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()):
                    dirs.remove(name)
                    paths.add(rel)
                elif name in SKIP_DIRS or name in (".git", ".handoff") or p == store:
                    dirs.remove(name)
                    exclude(rel, "Dependency/cache/metadata directory omitted", "worktree", False)
            paths.update((directory / name).relative_to(root).as_posix() for name in files)

    for path in include_ignored:
        safe_source_path(path)
        paths.add(path)

    store_work_blobs = (mode == "full") or bool(gitdir)
    seen = set()
    safe_work_paths = set()
    for path in sorted(paths):
        if not allowed(path, "worktree"):
            continue
        if path.casefold() in seen:
            exclude(path, "Case-insensitive filename collision", "worktree")
            continue
        seen.add(path.casefold())
        p = root / path
        if any(parent.is_symlink() or (hasattr(parent, "is_junction") and parent.is_junction())
               for parent in p.parents if parent != root and parent.is_relative_to(root)):
            exclude(path, "Ancestor is a link/junction", "worktree")
            continue
        if not p.exists() and not p.is_symlink():
            safe_work_paths.add(path)
            work.append(dict(path=path, kind="deleted", payload=None, mode=None))
            continue
        st = p.lstat()
        if hasattr(p, "is_junction") and p.is_junction():
            exclude(path, "Windows junction not traversed", "worktree")
            continue
        if stat.S_ISDIR(st.st_mode):
            if (p / ".git").exists():
                gaps.append({"kind": "nested_repository", "path": path, "reason": "Nested repository requires a separate snapshot"})
            continue
        if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
            exclude(path, "Unsupported filesystem object", "worktree")
            continue
        if path not in tracked and any(part in SKIP_DIRS for part in path.split("/")):
            exclude(path, "Untracked dependency/cache/build output omitted", "worktree", False)
            continue
        if st.st_size > max_file:
            exclude(path, "File exceeds configured limit", "worktree")
            continue
        if stat.S_ISLNK(st.st_mode):
            data = os.fsencode(os.readlink(p))
            kind, fmode = "symlink", "120000"
            target = os.fsdecode(data)
            try:
                internal_link = (p.parent / target).resolve().is_relative_to(root)
            except (OSError, RuntimeError):
                internal_link = False
            if not internal_link:
                gaps.append({"kind": "external_symlink", "path": path, "reason": "Link target is outside project; not followed, restore blocked"})
        else:
            with p.open("rb") as handle:
                data = handle.read(max_file + 1)
            if len(data) > max_file:
                exclude(path, "File grew beyond configured limit during capture", "worktree")
                continue
            kind, fmode = "file", "100755" if st.st_mode & stat.S_IXUSR else "100644"
            if os.name == "nt":
                fmode = next((i["mode"] for i in index if i["path"] == path and i["stage"] == 0 and i["mode"] != "120000"), fmode)
        h = payload(data, path, "worktree", store_blob=store_work_blobs)
        if h:
            safe_work_paths.add(path)
            entry = dict(path=path, kind=kind, mode=fmode, payload=h if store_work_blobs else None, size=len(data))
            if not store_work_blobs:
                entry["sha256"] = h
            work.append(entry)
            if data.startswith(b"version https://git-lfs.github.com/spec/v1\n"):
                gaps.append({"kind": "lfs_pointer", "path": path, "reason": "Only LFS pointer captured; real content unavailable"})

    exclusions = sorted(exclusions, key=lambda x: encoded(x))
    # Do not persist raw porcelain: it can contain sensitive paths excluded above.
    if git:
        git["status_hash"] = digest(base64.b64decode(git.pop("status_porcelain_b64")))
        summary = collect_git_summary(root, git, status_sets, safe_work_paths, instruction_files)
    else:
        summary = dict(
            file_count=len(work),
            sample_files=[w["path"] for w in work[:30]],
            instruction_files=instruction_files,
        )

    capture = dict(capture_mode=mode, git=git, baseline=base, index=index, working=work, objects=objects,
                   exclusions=exclusions, gaps=gaps, include_ignored=list(include_ignored), max_file=max_file,
                   summary=summary)
    capture["fingerprint"] = fingerprint(capture)
    capture["consistency_token"] = digest(encoded(capture))
    return capture, blobs
