---
name: project-handoff
description: 保存可核验的项目交接快照，或接手之前的开发工作并无缝继续。当用户要切换对话、上下文将满、更换/重启 agent、保存阶段进度、把未提交工作迁移到另一台机器，或说"交接/存档/接手/继续上次的工作"时使用。Use when switching sessions or agents, hitting context limits, handing off progress, resuming prior work, or exporting uncommitted changes across machines. 不用于普通开发中的每轮自动备份。
---

# Project Handoff

让下一位独立 agent 仅凭一条命令拿到可信状态、关键避坑记录与代码锚点，并直接继续开发。
纯 Python 3.11+ 标准库实现（Git 项目需 Git）。

> **脚本路径提示**：`scripts/handoff.py` 位于**本 `SKILL.md` 所在目录**下（记为 `<skill>`）。执行命令时请使用 `<skill>/scripts/handoff.py` 的绝对路径，不要假设当前工作目录就是 Skill 目录。

---

## 工作流 1：保存交接（Save Handoff）

默认使用轻量 `session` 模式：秒级捕获未提交改动、`git status` / `diff --stat` / diff 预览、最近 commit、项目规则文件与结构化语义，不整库拷贝未改源码，且自动继承上次快照的连续 ID。

### 推荐：一条命令内联保存（无需手写临时 JSON）

```text
python <skill>/scripts/handoff.py save --root <project> \
  --goal "<当前目标>" \
  --done "<已完成事项>" \
  --in-progress "<当前精确停在哪个文件/函数/行号>" \
  --decision "<关键设计决策与理由>" \
  --pitfall "<试过但失败的方案/踩坑，防下一位重踩>" \
  --constraint "<绝不能破坏的约束>" \
  --next "<下一步具体动作与目标文件>" \
  --verify "<验证命令>" --verify-status not_run|passed|failed
```

* `--done`、`--in-progress`、`--decision`、`--pitfall`、`--constraint`、`--auth`、`--next`、`--gap`、`--verify` 均可重复传入。
* 多条目复杂交接也可用紧凑 JSON（参考 [context.compact.example.json](assets/context.compact.example.json)）通过 `--context -`（stdin）或文件传入；详见 [save.md](references/save.md)。
* **极速存档**（用户只要随手存个点）：`python <skill>/scripts/handoff.py quick --root <project> --note "<一句话现状>"`（仍自动附带 Git 变更摘要，语义域诚实记为 unknown/partial）。
* **跨机器迁移 / 完整备份**：加上 `--mode full` 捕获三层完整 Git 字节，再按 [recovery.md](references/recovery.md) 执行 `export` / `restore`。

**保存后交付给用户**：
1. 简要状态（快照 ID、`capture_mode`、`readiness`、重要缺口）。
2. 一段可直接复制给新对话的接手提示词（例如：`请使用 project-handoff 接手当前项目并继续：<目标>`）。
3. 若用户要贴 PR/issue 的文档，运行 `report --root <project> --out HANDOFF.md`（或直接引用快照内 `SUMMARY.md`）。

---

## 工作流 2：接手并继续（Resume & Continue）

### 一条命令核验并获取完整交接上下文

```text
python <skill>/scripts/handoff.py resume --root <project>
```

* 无需手动拼接或 glob `CURRENT.json`——省略 `--snapshot` 会自动定位当前工作线的最新快照。
* `resume` 在**单次调用**内返回全部聚焦信息：`current_goal`、`constraints`、`authorization`、`in_progress`、`decisions`、`pitfalls`、`next_steps`、`validation`、`git_summary`、`drift_summary`、`instruction_files` 与核验结果。
* 若用户**只问现状/介绍**而非继续开发，加 `--read-only` 保持只读。

### 接手后的执行原则

1. **先读当前规则**：阅读 `instruction_files` 中列出的当前项目规则文件（`AGENTS.md` / `CLAUDE.md` / `GEMINI.md` / `.cursorrules`）。当前用户指令和当前项目规则优先于快照历史数据。
2. **先看避坑与漂移**：重点检查 `pitfalls`（切勿重复已失败路线）、`constraints` 和 `drift_summary`。若有与下一步相关的代码漂移，先看具体改动再调整计划；保留用户无关改动。
3. **要求“继续”就立刻动手**：当用户要求**接手并继续**且无真实阻塞项时，**在同一轮直接实施第一项有效的 `next_steps` 并运行验证**，不要只输出一堆状态总结然后停下来反复确认。详见 [resume.md](references/resume.md)。

---

## 常用辅助命令

| 命令 | 用途 | 详细文档 |
|---|---|---|
| `diff --root <project>` | 只读查看快照以来的漂移明细（不写 receipt） | [resume.md](references/resume.md) |
| `report --root <project> [--out HANDOFF.md \| --stdout]` | 确定性渲染人可读 Markdown 报告（支持 `--lang auto\|zh\|en`、`--portable`） | [protocol.md](references/protocol.md) |
| `verify --root <project>` | 核验快照 manifest 与全部对象哈希 | [protocol.md](references/protocol.md) |
| `inspect --root <project>` | 查看快照历史、孤立包、工作线与共享对象池统计 | [save.md](references/save.md) |
| `draft --root <project>` | 在 `.handoff/.drafts/` 生成可编辑草稿（自动继承旧快照） | [save.md](references/save.md) |
| `export` / `restore` | 跨机器 ZIP 导出与空目录无损恢复（需 `--mode full` 快照） | [recovery.md](references/recovery.md) |
| `gc --root <project> --keep-last 5 --prune-chain --prune-staging --dry-run\|--apply` | 清理旧快照、残余 staging 与无引用共享对象 | [recovery.md](references/recovery.md) |
| `doctor --root <project>` | 自检 Python/Git/Skill 安装/宿主/`.handoff` 忽略规则与存储健康 | [protocol.md](references/protocol.md) |

---

## 核心不变量

1. **当前指令优先，永不自动执行历史命令**：CLI 只核验与报告，不运行包内脚本或历史测试；外部状态未知的推送/部署/迁移先查询再决定，不盲目重试。
2. **保存只读采集**：绝不自动 `git stash`、`commit`、`push` 或改动业务文件与 tracked `.gitignore`。
3. **事实诚实**：绝不把未运行或已过期的测试标为已验证；未知或受阻项写入 `gaps`。
4. **绝不覆盖现有工作**：`restore` 仅允许空目录；`resume` 始终保留交接后用户的新改动。
5. **凭据保护**：不要把真实密钥写入语义字段；字面凭据会被自动排除。需要放行测试 fixture 等路径时，配置 `.handoff/redact.json`（`allow_globs` / `strict`）。
