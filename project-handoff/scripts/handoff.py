#!/usr/bin/env python3
"""Project handoff CLI. stdout contains one UTF-8 JSON document, never project commands."""
import argparse
import json
import sys
from handoff_core.common import HandoffError, MAX_FILE, configure_stdio, result
from handoff_core.redact import clean


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise HandoffError(message, 2)


def parser():
    p = Parser(description=__doc__)
    sub = p.add_subparsers(dest="operation", required=True)

    # save: supports --context <file|-> OR ergonomic one-command inline flags!
    cmd = sub.add_parser("save")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--context", dest="context_path")
    cmd.add_argument("--mode", choices=("session", "full"), default="session")
    cmd.add_argument("--include-ignored", action="append", default=[], dest="include_ignored")
    cmd.add_argument("--max-file", type=int, default=MAX_FILE, dest="max_file")
    cmd.add_argument("--reset-history", action="store_true", dest="reset_history")
    # Inline compact handoff flags (zero temp file needed!)
    cmd.add_argument("--goal")
    cmd.add_argument("--original-goal", dest="original_goal")
    cmd.add_argument("--acceptance", action="append", default=[])
    cmd.add_argument("--scope", action="append", default=[])
    cmd.add_argument("--non-goal", action="append", default=[], dest="non_goals")
    cmd.add_argument("--done", action="append", default=[])
    cmd.add_argument("--in-progress", action="append", default=[], dest="in_progress")
    cmd.add_argument("--decision", action="append", default=[], dest="decisions")
    cmd.add_argument("--pitfall", action="append", default=[], dest="pitfalls")
    cmd.add_argument("--constraint", action="append", default=[], dest="constraints")
    cmd.add_argument("--auth", action="append", default=[], dest="authorization")
    cmd.add_argument("--architecture", action="append", default=[])
    cmd.add_argument("--next", action="append", default=[], dest="next_actions")
    cmd.add_argument("--verify", action="append", default=[])
    cmd.add_argument("--verify-status", choices=("not_run", "passed", "failed", "interrupted", "unknown"),
                     default="not_run", dest="verify_status")
    cmd.add_argument("--verify-summary", dest="verify_summary")
    cmd.add_argument("--gap", action="append", default=[], dest="gaps")

    # quick
    cmd = sub.add_parser("quick")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--note", required=True)
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--mode", choices=("session", "full"), default="session")
    cmd.add_argument("--include-ignored", action="append", default=[], dest="include_ignored")
    cmd.add_argument("--max-file", type=int, default=MAX_FILE, dest="max_file")

    # draft
    cmd = sub.add_parser("draft")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--out")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--format", choices=("compact", "full"), default="compact", dest="fmt")
    cmd.add_argument("--mode", choices=("session", "full"), default="session")

    # inspect
    cmd = sub.add_parser("inspect")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")

    # resume (--snapshot optional: auto-resolves CURRENT.json for --root/--stream)
    cmd = sub.add_parser("resume")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--snapshot")
    cmd.add_argument("--receipt")
    cmd.add_argument("--read-only", action="store_true", dest="read_only")
    cmd.add_argument("--allow-remap", action="store_true", dest="allow_remap")

    # diff (--snapshot optional)
    cmd = sub.add_parser("diff")
    cmd.add_argument("--snapshot")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--limit", type=int, default=200)

    # gc
    cmd = sub.add_parser("gc")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--keep-last", type=int, dest="keep_last")
    cmd.add_argument("--older-than", type=int, dest="older_than")
    cmd.add_argument("--prune-staging", action="store_true", dest="prune_staging")
    cmd.add_argument("--prune-chain", action="store_true", dest="prune_chain")
    cmd.add_argument("--no-prune-objects", action="store_false", dest="prune_objects")
    intent = cmd.add_mutually_exclusive_group(required=True)
    intent.add_argument("--apply", action="store_true")
    intent.add_argument("--dry-run", action="store_true", dest="dry_run")

    # report (--snapshot optional)
    cmd = sub.add_parser("report")
    cmd.add_argument("--snapshot")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--out")
    cmd.add_argument("--stdout", action="store_true")
    cmd.add_argument("--lang", choices=("auto", "zh", "en"), default="auto")
    cmd.add_argument("--portable", action="store_true")

    # doctor
    cmd = sub.add_parser("doctor")
    cmd.add_argument("--root")

    # verify (--snapshot optional)
    cmd = sub.add_parser("verify")
    cmd.add_argument("--snapshot")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")

    # export (--snapshot optional)
    cmd = sub.add_parser("export")
    cmd.add_argument("--snapshot")
    cmd.add_argument("--root", default=".")
    cmd.add_argument("--store")
    cmd.add_argument("--stream", default="default")
    cmd.add_argument("--mode", choices=("baseline", "source"), required=True)
    cmd.add_argument("--output", required=True)

    # restore
    cmd = sub.add_parser("restore")
    cmd.add_argument("--archive", required=True)
    cmd.add_argument("--target", required=True)
    cmd.add_argument("--baseline")
    intent = cmd.add_mutually_exclusive_group(required=True)
    intent.add_argument("--apply", action="store_true")
    intent.add_argument("--dry-run", action="store_true", dest="dry_run")
    return p


INLINE_KEYS = (
    "goal", "original_goal", "acceptance", "scope", "non_goals", "done", "in_progress",
    "decisions", "pitfalls", "constraints", "authorization", "architecture",
    "next_actions", "verify", "verify_status", "verify_summary", "gaps",
)


def main(argv=None):
    configure_stdio()
    operation = "unknown"
    try:
        args = vars(parser().parse_args(argv))
        operation = args.pop("operation")
        if operation != "restore":
            args.pop("dry_run", None)
        if operation in ("save", "quick") and not 1 <= args["max_file"] <= MAX_FILE:
            raise HandoffError("--max-file must be between 1 and 67108864 bytes")
        if operation == "save":
            from handoff_core.context import build_inline_compact
            from handoff_core.store import save
            inline = {k: args.pop(k) for k in INLINE_KEYS}
            has_inline = bool(inline["goal"] or inline["done"] or inline["in_progress"]
                              or inline["next_actions"] or inline["decisions"] or inline["pitfalls"])
            if args["context_path"] and has_inline:
                raise HandoffError("Use either --context or inline flags (--goal/--next/...), not both", 2)
            raw_context = None
            if not args["context_path"]:
                if not inline["goal"]:
                    raise HandoffError("save requires --context <file|-> or --goal \"...\"", 2)
                raw_context = build_inline_compact(**inline)
            output = save(raw_context=raw_context, **args)
        elif operation == "quick":
            from handoff_core.quick import quick
            output = quick(**args)
        elif operation == "inspect":
            from handoff_core.store import inspect
            output = inspect(**args)
        elif operation == "verify":
            from handoff_core.store import resolve_entry
            from handoff_core.validate import verify_snapshot
            entry = resolve_entry(snapshot=args["snapshot"], root=args["root"], store=args["store"], stream=args["stream"])
            path, m, _, _ = verify_snapshot(entry)
            output = result(
                operation, integrity="valid", readiness=m["readiness"], portability=m["portability"],
                capture_mode=m.get("capture_mode", "full"), snapshot_path=str(path), gaps=m["gaps"],
                warnings=["Integrity hashes are not source authentication"],
            )
        elif operation == "resume":
            from handoff_core.resume import resume
            output = resume(**args)
        elif operation == "diff":
            from handoff_core.diff import diff
            output = diff(**args)
        elif operation == "draft":
            from handoff_core.draft import draft
            output = draft(**args)
        elif operation == "gc":
            from handoff_core.gc import gc
            output = gc(**args)
        elif operation == "report":
            from handoff_core.report import report
            output, markdown = report(**args)
            if args.get("stdout"):
                sys.stdout.write(markdown)
                return 0
        elif operation == "doctor":
            from handoff_core.doctor import doctor
            output = doctor(**args)
        elif operation == "export":
            from handoff_core.portability import export
            output = export(**args)
        else:
            from handoff_core.portability import restore
            output = restore(**args)
        code = 0
    except HandoffError as exc:
        code = exc.code
        output = result(operation, outcome="failed", integrity="invalid" if code == 3 else "not_checked", readiness="blocked",
                        warnings=[str(exc)], **exc.details)
    except OSError:
        code = 6
        output = result(operation, outcome="failed", readiness="blocked", warnings=["IO/permission failure; inspect access to the specified paths"])
    except (KeyError, TypeError, ValueError):
        code = 2
        output = result(operation, outcome="failed", readiness="blocked", warnings=["Invalid structured input"])
    except Exception as exc:
        # Keep the stdout contract: one JSON document even on unexpected internal errors.
        code = 1
        output = result(operation, outcome="failed", readiness="blocked",
                        warnings=["Unexpected internal error: " + type(exc).__name__])
    print(json.dumps(clean(output), ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
