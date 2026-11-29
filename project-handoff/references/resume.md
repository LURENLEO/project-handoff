# 接手流程指南

## 1. 一条命令接手

```text
# 自动定位当前项目默认工作线的 CURRENT.json，核验并返回完整上下文
python <skill>/scripts/handoff.py resume --root <project>

# 仅查看汇报，不写 receipt、不修改项目
python <skill>/scripts/handoff.py resume --root <project> --read-only

# 只看交接以来的代码漂移明细（只读）
python <skill>/scripts/handoff.py diff --root <project>
```

如需指定特定工作线或显式快照目录，可附加 `--stream <name>` 或 `--snapshot <path>`。

## 2. 单次调用已包含的信息

`resume` 的 JSON 返回已一次性汇总接手所需的全部核心信息：
* **目标与边界**：`current_goal`、`original_goal`、`acceptance`、`scope`、`non_goals`、`constraints`、`authorization`
* **工作记忆**：`in_progress`、`pitfalls`（避坑记录）、`decisions`、`work_items`、`next_steps`、`validation`（已自动更新 `freshness`）
* **代码现场**：`git_summary`（保存时的分支、修改文件、`diff --stat`、最近 commit）、`drift_summary`（交接后的新增/修改/删除文件与 Git 变化）、`instruction_files`（当前工作区检出的规则文件）

一般无需再去额外打开 `state.json`；需要长文档视图或完整 diff 预览时，再按需阅读 `summary_path`（`SUMMARY.md`）。

## 3. 接手后的标准步骤

1. **校验与规则优先**：确认 `integrity == "valid"`。读取 `instruction_files` 列出的当前项目规则（`AGENTS.md` / `CLAUDE.md` / `GEMINI.md` / `.cursorrules`）。当前用户指令和当前项目规则高于快照历史数据。
2. **消化避坑与约束**：先看 `pitfalls` 和 `constraints`，避免走回头路或破坏既有契约。
3. **评估漂移**：
   * `drift_summary.identical == true`：代码与交接时完全一致，可直接按计划执行。
   * 存在漂移时：若漂移与下一步目标文件无关，保留用户改动并继续；若涉及下一步目标文件，先读当前文件最新内容并调整方案，**绝不**用快照覆盖当前工作区。
4. **核实外部状态与测试时效**：`external_state` 中状态为 `unknown/in_progress` 的远程动作（push/部署/迁移）先查询再决定；历史 `passed` 测试若 `freshness == "stale"`，改动后应重新验证。
5. **同轮直接干活**：当用户要求“接手并继续”且无真实 `blocked` 缺口时，**在同一轮直接实施第一项有效的 `next_steps` 并运行验证**，完成后向用户汇报实际进展与验证结果。若用户只问情况，则保持只读汇报。

## 4. 跨目录 / 独立 Clone 接手

* 经 `restore` 恢复的新目录已自动登记工作区身份，直接 `resume --root <new-dir>` 即可。
* 在独立 `git clone` 的同项目目录接手外部快照时，人工确认项目一致后可传 `--allow-remap`（仍会核对 HEAD 与共享内容证据，绝不盲目信任 project_id）。
