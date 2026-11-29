"""Render a deterministic, human- and LLM-readable handoff document from a verified snapshot."""
import re
from pathlib import Path
from .common import HandoffError, result, write_bytes

CJK_RE = re.compile(r"[\u4e00-\u9fff]")

LABELS = {
    "zh": {
        "title": "# 项目交接报告",
        "goal": "目标",
        "original_goal": "初始目标",
        "snapshot": "快照",
        "parent": "父快照",
        "mode": "采集模式",
        "captured": "采集时间",
        "fingerprint": "代码指纹",
        "status": "状态",
        "integrity_verified": "已核验",
        "integrity_pending": "待核验",
        "readiness": "接续",
        "portability": "携带",
        "git": "Git",
        "rules": "项目规则文件",
        "scope_acceptance": "范围与验收",
        "acceptance": "验收标准",
        "scope": "涉及范围",
        "non_goals": "非目标",
        "constraints": "约束与禁忌",
        "authorization": "授权范围",
        "in_progress": "进行中",
        "next_actions": "下一步",
        "preconditions": "前提",
        "files": "文件",
        "expected": "预期结果",
        "validation_cmd": "验证",
        "on_failure": "失败处理",
        "pitfalls": "避坑记录（已失败 / 勿重复）",
        "decisions": "关键决策",
        "reason": "原因",
        "alternatives": "已排除方案",
        "work_items": "工作项",
        "col_id": "ID",
        "col_status": "状态",
        "col_desc": "说明",
        "validation": "验证记录",
        "workspace_changes": "工作区变更摘要",
        "recent_commits": "最近提交",
        "staged": "已暂存",
        "unstaged": "未暂存修改",
        "untracked": "未跟踪文件",
        "deleted": "已删除",
        "conflicted": "合并冲突",
        "gaps": "缺口与风险",
        "impact": "影响",
        "resolution": "处理",
        "architecture": "架构要点",
        "external_state": "外部系统状态",
        "how_to_resume": "如何接续",
        "no_records": "（无记录）",
        "none": "无",
        "fallback_hint": "未安装本 Skill 时，按包内 NEXT_AGENT.md 的手动顺序核验。",
        "footer": "本报告由 state.json 确定性渲染，不含新授权；当前用户指令与项目规则文件优先。",
    },
    "en": {
        "title": "# Project Handoff Report",
        "goal": "Goal",
        "original_goal": "Original goal",
        "snapshot": "Snapshot",
        "parent": "parent",
        "mode": "Capture mode",
        "captured": "Captured",
        "fingerprint": "Fingerprint",
        "status": "Status",
        "integrity_verified": "verified",
        "integrity_pending": "unverified",
        "readiness": "readiness",
        "portability": "portability",
        "git": "Git",
        "rules": "Project rules",
        "scope_acceptance": "Scope & Acceptance",
        "acceptance": "Acceptance",
        "scope": "Scope",
        "non_goals": "Non-goals",
        "constraints": "Constraints",
        "authorization": "Authorization",
        "in_progress": "In Progress",
        "next_actions": "Next Actions",
        "preconditions": "Preconditions",
        "files": "Files",
        "expected": "Expected",
        "validation_cmd": "Validation",
        "on_failure": "On failure",
        "pitfalls": "Pitfalls & Dead Ends (Do Not Retry)",
        "decisions": "Decisions",
        "reason": "Reason",
        "alternatives": "Rejected alternatives",
        "work_items": "Work Items",
        "col_id": "ID",
        "col_status": "Status",
        "col_desc": "Statement",
        "validation": "Validation",
        "workspace_changes": "Workspace Changes",
        "recent_commits": "Recent commits",
        "staged": "Staged",
        "unstaged": "Unstaged",
        "untracked": "Untracked",
        "deleted": "Deleted",
        "conflicted": "Conflicted",
        "gaps": "Gaps & Risks",
        "impact": "Impact",
        "resolution": "Resolution",
        "architecture": "Architecture Notes",
        "external_state": "External State",
        "how_to_resume": "How to Resume",
        "no_records": "(none)",
        "none": "none",
        "fallback_hint": "Without this Skill installed, follow the manual verification steps in NEXT_AGENT.md.",
        "footer": "Deterministic render from state.json; grants no new authority. Current user instructions and project rules take precedence.",
    },
}


def detect_lang(state, lang="auto"):
    if lang in ("zh", "en"):
        return lang
    samples = [state.get("intent", {}).get("current_goal", ""), state.get("intent", {}).get("statement", "")]
    for domain in ("in_progress", "next_actions", "decisions", "constraints"):
        for item in state.get(domain, [])[:3]:
            samples.append(item.get("statement", "") or item.get("action", ""))
    return "zh" if any(CJK_RE.search(s) for s in samples if isinstance(s, str)) else "en"


def _section(title, body, empty_label=None):
    if not body:
        if empty_label is None:
            return []
        body = [empty_label]
    return ["## " + title, ""] + body + [""]


def _format_files(files):
    formatted = []
    for f in files or []:
        if isinstance(f, str):
            formatted.append("`" + f + "`")
        elif isinstance(f, dict) and f.get("path"):
            sym = f.get("symbol")
            formatted.append("`" + f["path"] + (":" + sym if sym else "") + "`")
    return ", ".join(formatted)


def render_markdown(state, m, capture=None, snapshot_ref=None, verified=True, lang="auto"):
    """Deterministically render a crisp, high-signal Markdown handoff briefing."""
    code = detect_lang(state, lang)
    L = LABELS[code]
    sep = "；" if code == "zh" else "; "
    colon = "：" if code == "zh" else ": "

    intent = state["intent"]
    git = (capture or {}).get("git")
    summary = (capture or {}).get("summary") or {}
    capture_mode = m.get("capture_mode") or (capture or {}).get("capture_mode") or "full"

    lines = [L["title"], ""]
    lines.append("- " + L["goal"] + colon + intent["current_goal"])
    if intent.get("original_goal") and intent["original_goal"] != intent["current_goal"]:
        lines.append("- " + L["original_goal"] + colon + intent["original_goal"])
    parent_note = f" ({L['parent']}: {m['parent_snapshot_id']})" if m.get("parent_snapshot_id") else ""
    lines.append("- " + L["snapshot"] + colon + m["snapshot_id"] + parent_note)
    lines.append(
        "- " + L["mode"] + colon + f"`{capture_mode}`"
        + sep + L["captured"] + colon + m.get("captured_ended_at", "")
        + sep + L["fingerprint"] + colon + "`" + m["code_fingerprint"][:16] + "`"
    )
    integrity_label = L["integrity_verified"] if verified else L["integrity_pending"]
    lines.append(
        "- " + L["status"] + colon
        + f"integrity=`{integrity_label}`{sep}{L['readiness']}=`{m['readiness']}`{sep}{L['portability']}=`{m['portability']}`"
    )
    if git:
        branch = git.get("branch") or "detached HEAD"
        if branch.startswith("refs/heads/"):
            branch = branch[len("refs/heads/"):]
        lines.append("- " + L["git"] + colon + f"`{branch}` @ `{(git.get('head') or 'unborn')[:12]}`")
    if summary.get("instruction_files"):
        lines.append("- " + L["rules"] + colon + ", ".join("`" + p + "`" for p in summary["instruction_files"]))
    lines.append("")

    # Scope & Acceptance (only if populated)
    scope_body = []
    if intent.get("acceptance"):
        scope_body.append("- **" + L["acceptance"] + "**" + colon + sep.join(intent["acceptance"]))
    if intent.get("scope"):
        scope_body.append("- **" + L["scope"] + "**" + colon + ", ".join("`" + s + "`" for s in intent["scope"]))
    if intent.get("non_goals"):
        scope_body.append("- **" + L["non_goals"] + "**" + colon + sep.join(intent["non_goals"]))
    lines += _section(L["scope_acceptance"], scope_body)

    # Constraints & Authorization
    lines += _section(L["constraints"], ["- " + x["statement"] for x in state.get("constraints", []) if not x.get("superseded_by")])
    lines += _section(L["authorization"], ["- " + x["statement"] for x in state.get("authorization", []) if not x.get("superseded_by")])

    # In Progress
    in_prog_body = []
    for x in state.get("in_progress", []):
        loc = ""
        if x.get("path"):
            loc = " (`" + x["path"] + (":" + x["symbol"] if x.get("symbol") else "") + "`)"
        in_prog_body.append("- " + x["statement"] + loc)
    lines += _section(L["in_progress"], in_prog_body, empty_label=L["no_records"])

    # Next Actions
    next_body = []
    for x in state.get("next_actions", []):
        next_body.append("- [ ] " + x["action"])
        files_text = _format_files(x.get("files"))
        if files_text:
            next_body.append("  - " + L["files"] + colon + files_text)
        if x.get("preconditions"):
            next_body.append("  - " + L["preconditions"] + colon + sep.join(x["preconditions"]))
        if x.get("expected_result"):
            next_body.append("  - " + L["expected"] + colon + x["expected_result"])
        next_body.append("  - " + L["validation_cmd"] + colon + "`" + x["validation"] + "`")
        next_body.append("  - " + L["on_failure"] + colon + x["on_failure"])
    lines += _section(L["next_actions"], next_body, empty_label=L["no_records"])

    # Pitfalls vs Decisions
    pitfalls = [x for x in state.get("decisions", []) if x.get("kind") == "pitfall" and not x.get("superseded_by")]
    decisions = [x for x in state.get("decisions", []) if x.get("kind") != "pitfall" and not x.get("superseded_by")]
    if pitfalls:
        pit_body = []
        for x in pitfalls:
            detail = f" ({L['reason']}{colon}{x['reason']})" if x.get("reason") else ""
            pit_body.append("- " + x["statement"] + detail)
        lines += _section(L["pitfalls"], pit_body)
    dec_body = []
    for x in decisions:
        line = "- " + x["statement"]
        extras = []
        if x.get("reason"):
            extras.append(L["reason"] + colon + x["reason"])
        if x.get("alternatives"):
            extras.append(L["alternatives"] + colon + sep.join(x["alternatives"]))
        if extras:
            line += " (" + sep.join(extras) + ")"
        dec_body.append(line)
    lines += _section(L["decisions"], dec_body, empty_label=L["no_records"])

    # Architecture & External State (only if populated)
    lines += _section(L["architecture"], ["- " + x["statement"] for x in state.get("architecture", [])])
    lines += _section(L["external_state"], [
        "- [" + x.get("status", "unknown") + "] " + x["statement"] for x in state.get("external_state", [])
    ])

    # Work Items
    work_items = state.get("work_items", [])
    work_body = []
    if work_items:
        work_body = [f"| {L['col_id']} | {L['col_status']} | {L['col_desc']} |", "|---|---|---|"]
        for x in work_items:
            stmt = x["statement"].replace("|", "\\|")
            work_body.append(f"| {x['id']} | `{x.get('status', '')}` | {stmt} |")
    lines += _section(L["work_items"], work_body, empty_label=L["no_records"])

    # Validation
    val_body = []
    for x in state.get("validation", []):
        cmd_str = " ".join((x.get("command") or {}).get("argv") or [])
        suffix = f" (`{cmd_str}`)" if cmd_str else ""
        val_body.append(f"- [`{x['result']}/{x['freshness']}`] {x['statement']}{suffix}")
    lines += _section(L["validation"], val_body, empty_label=L["no_records"])

    # Workspace Changes (from auto-collected capture summary)
    ws_body = []
    changed = summary.get("changed_files") or {}
    for key in ("conflicted", "staged", "unstaged", "untracked", "deleted"):
        items = changed.get(key) or []
        if items:
            preview = ", ".join("`" + p + "`" for p in items[:15])
            if len(items) > 15:
                preview += f" (+{len(items) - 15})"
            ws_body.append("- **" + L[key] + "**" + colon + preview)
    if summary.get("recent_commits"):
        ws_body.append("- **" + L["recent_commits"] + "**" + colon + "; ".join("`" + c + "`" for c in summary["recent_commits"][:3]))
    if summary.get("diff_stat"):
        ws_body += ["", "```text", summary["diff_stat"], "```"]
    if summary.get("staged_diff_stat"):
        ws_body += ["", "```text", summary["staged_diff_stat"], "```"]
    if summary.get("diff_preview"):
        ws_body += ["", "<details><summary>Diff preview</summary>", "", "```diff", summary["diff_preview"], "```", "", "</details>"]
    lines += _section(L["workspace_changes"], ws_body)

    # Gaps
    gap_body = [
        f"- {x['statement']} ({L['impact']}{colon}{x.get('impact', '')}{sep}{L['resolution']}{colon}{x.get('resolution', '')})"
        for x in state.get("gaps", []) if not x.get("resolved", False)
    ]
    for g in m.get("gaps", []):
        if g.get("kind") in ("excluded", "git_operation", "conflict", "submodule", "lfs_pointer", "missing_asset", "secret_suspicious"):
            desc = g.get("path") or g.get("reason") or g.get("kind")
            gap_body.append(f"- [`{g.get('kind')}`] {desc}: {g.get('reason', '')}")
    lines += _section(L["gaps"], gap_body, empty_label=L["no_records"])

    # How to Resume
    snap_arg = f" --snapshot {snapshot_ref}" if snapshot_ref else ""
    resume_cmds = [
        "```text",
        f"python <skill>/scripts/handoff.py resume --root <project>{snap_arg}",
        f"python <skill>/scripts/handoff.py diff --root <project>{snap_arg}",
        f"python <skill>/scripts/handoff.py verify --root <project>{snap_arg}",
        "```",
        L["fallback_hint"],
    ]
    lines += _section(L["how_to_resume"], resume_cmds)
    lines += ["---", "", L["footer"], ""]
    return "\n".join(lines)


def render(path, m, state, capture, lang="auto", portable_ref=False):
    ref = None if portable_ref else str(path)
    return render_markdown(state, m, capture=capture, snapshot_ref=ref, verified=True, lang=lang)


def report(snapshot=None, out=None, stdout=False, root=".", store=None, stream="default", lang="auto", portable=False):
    from .store import resolve_entry
    from .validate import verify_snapshot
    entry = resolve_entry(snapshot=snapshot, root=root, store=store, stream=stream)
    path, m, state, capture = verify_snapshot(entry)
    markdown = render(path, m, state, capture, lang=lang, portable_ref=portable)
    payload = result("report", integrity="valid", readiness="not_applicable", portability=m["portability"],
                     snapshot_path=str(path), report_path=None,
                     warnings=["Deterministic render from state.json; the report grants no authority"],
                     next_steps=["Read Next Actions first; corroborate with resume/diff before acting"])
    if stdout:
        # Documented human-readable exception to the single-JSON stdout contract, like --help.
        return payload, markdown
    target = Path(out or "HANDOFF.md").absolute()
    try:
        write_bytes(target, markdown.encode("utf-8"))
    except FileExistsError as exc:
        raise HandoffError("Report output exists; choose another --out or remove the file first", 4) from exc
    payload["report_path"] = str(target)
    return payload, None
