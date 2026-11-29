# Project Handoff

[![Tests](https://github.com/LURENLEO/project-handoff/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/LURENLEO/project-handoff/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![GitHub release](https://img.shields.io/github/v/release/LURENLEO/project-handoff)](https://github.com/LURENLEO/project-handoff/releases)

[English](README.md) · 简体中文

**给 AI 编程 agent 的轻量、结构化、可核验交接工具——默认亚秒级会话记忆交接，需要时一键升级为跨机逐字节无损迁移。**

当上下文窗口满了、会话中断，或者你在 Claude Code / Codex / Antigravity / Cursor 之间切换时，磁盘上的代码通常并没丢——真正丢失的是 **Agent 的工作记忆**（半成品停在哪一行、试过哪些失败方案、隐性约束是什么、交接之后代码有没有漂移）。而当你需要把未提交的工作带去另一台机器时，`git stash` 会抹平暂存/未暂存区别，`WIP` 提交会污染历史。

Project Handoff 用纯 Python 3.11+ 标准库 CLI + [Agent Skill](project-handoff/SKILL.md)，通过两种明确模式同时解决这两个痛点：

- **默认 `session` 模式（同机换对话/换 Agent，亚秒级）**：一条命令保存结构化工作记忆（目标、已完成、进行中精确位置、**避坑记录**、决策、下一步），同时自动抓取 Git 锚点（`HEAD`、index、脏文件/未跟踪文件、`diff --stat`、diff 预览、最近 commit、项目规则文件），不重复拷贝整库未改源码。
- **按需 `full` 模式（跨机器迁移 / 完整存档）**：用 `git cat-file --batch` 批处理逐字节捕获 **HEAD + 暂存区 + 工作树 + 未跟踪文件**，存入跨快照去重的共享对象池（`.handoff/objects/`），随时可导出防篡改独立 ZIP 并在空目录无损恢复。

不需要模型 API、数据库或常驻服务。

## 真实交接长什么样？

**1. 会话 A 结束前**——对 Agent 说一句“把当前进度交接一下”（Agent 执行一条命令即可，无需手写几百行 JSON）：

```text
python <skill>/scripts/handoff.py save --root . \
  --goal "完成 JWT 刷新中间件并修复 401 并发重试竞态" \
  --done "已在 auth/client.py 实现单飞刷新锁" \
  --in-progress "auth/middleware.py:84 仍在吞掉 TokenExpiredError" \
  --decision "采用单飞 asyncio.Lock 防止并发刷新风暴" \
  --pitfall "不要在 retry hook 里调用 session.refresh()——会导致无限递归（已试过并回退）" \
  --constraint "保持 AuthClient.login() 公开签名不变" \
  --next "修复 auth/middleware.py:84 抛出 TokenExpiredError 并运行 pytest tests/test_auth.py" \
  --verify "pytest tests/test_auth.py" --verify-status failed
```

**2. 会话 B 开始时**——对新 Agent 说“接手上次的工作并继续”（一条命令，无需手动拼路径或 glob）：

```text
python <skill>/scripts/handoff.py resume --root .
```

**单次调用**即可拿到接手所需的完整信息：
- 哈希核验结果 + 交接后精确的代码漂移摘要（完整保留用户中途的新改动）
- `current_goal`、`constraints`、`in_progress`、**`pitfalls`（避坑清单）**、`decisions`、`next_steps`、`validation`（自动更新 `freshness`：`current`/`stale`/`unknown`）
- 自动采集的 `git_summary`（变更文件列表、`diff --stat`、最近提交）与当前工作区规则文件（`AGENTS.md` / `CLAUDE.md` / `GEMINI.md` / `.cursorrules`）
- 接手 Agent 在同一轮直接开始执行第一项有效的 `next_steps`。

查看完整渲染样例：[examples/relay/HANDOFF.example.md](examples/relay/HANDOFF.example.md)。

## 工作原理

```mermaid
flowchart LR
    A[Agent 会话 A] -->|"save（一条命令）"| B[".handoff/ 存储"]
    B --> C["共享对象池 (.handoff/objects/)"]
    B --> D["不可变快照 (manifest + state + SUMMARY.md)"]
    E[Agent 会话 B] -->|"resume（自动定位 CURRENT）"| D
    D -->|"--mode full → export / restore"| F[另一台机器或空目录]
```

每次保存都经过双读一致性校验、原子发布，并通过哈希链核验：`CURRENT.json` → manifest SHA-256 → 文件与共享对象 SHA-256（`full` 模式额外按 Git OID 独立重哈希）。结果始终独立报告 `integrity`、`readiness`、`portability` 三个维度。

## 为什么不用现有方案？

| | 手写 `HANDOFF.md` | 内置 `/compact` | `git stash` / `WIP` | Project Handoff |
|---|---|---|---|---|
| 跨会话 / 跨 Agent 工具 | 手动 | 仅限同一会话 | 仅代码 | **是**（任意 SKILL.md 宿主或 CLI） |
| 结构化工作记忆 + 避坑记录 + 下一步 | 自由散文 | 有损压缩 | 否 | **是**（一条内联命令或紧凑 JSON） |
| 自动采集 Git 变更锚点与接手漂移检测 | 否 | 否 | 手动 diff | **是**（逐文件 + Git 层精确检测） |
| 测试证据时效（区分历史通过与当前代码） | 否 | 否 | 否 | **是**（`current` / `stale` / `unknown`） |
| 跨机器逐字节无损迁移（保留三层 Git 状态） | 否 | 否 | 抹平暂存或污染历史 | **是**（`--mode full` + `export`/`restore`） |
| 绝不自动执行历史命令 / 绝不覆盖现有目录 | 不适用 | 不适用 | 可能冲突 | **是**（只读核验；恢复仅允许空目录） |

## 快速开始

安装：把 `project-handoff` 目录复制到对应宿主的 skills 目录（如 `~/.agents/skills/project-handoff`、`~/.claude/skills/project-handoff` 或 `~/.gemini/config/skills/project-handoff`），或从 [Releases](https://github.com/LURENLEO/project-handoff/releases) 下载带校验和的 ZIP。

```text
# 0. 环境自检（Python/Git/安装位置/宿主/.handoff 忽略状态/存储占用）
python <skill>/scripts/handoff.py doctor --root .

# 1a. 推荐：一条命令保存结构化交接（默认轻量 session 模式，亚秒级）
python <skill>/scripts/handoff.py save --root . \
  --goal "实现解析器错误恢复" \
  --in-progress "parser.py:parse_stmt 遇到首个异常 token 直接中止" \
  --pitfall "递归回溯在深层嵌套块上性能爆炸（已放弃）" \
  --next "在 parser.py 中添加同步 token 并运行 pytest" \
  --verify "pytest tests/test_parser.py"

# 1b. 或通过 stdin 传入紧凑 JSON（零临时文件）
python <skill>/scripts/handoff.py save --root . --context - < handoff.json

# 1c. 极速存档（临时打点，自动附带 Git 变更摘要）
python <skill>/scripts/handoff.py quick --root . --note "解析器接了一半，测试未跑"

# 2. 下个会话 / 下位 agent 接手（自动定位 CURRENT.json，Windows/Linux 通用，无需通配符）
python <skill>/scripts/handoff.py resume --root .
python <skill>/scripts/handoff.py diff --root .

# 3. 人可读报告（自动识别中/英文，适合贴进 PR/issue）
python <skill>/scripts/handoff.py report --root . --out HANDOFF.md

# 4. 跨机器无损迁移（显式启用 --mode full）
python <skill>/scripts/handoff.py save --root . --mode full --goal "..." --next "..."
python <skill>/scripts/handoff.py export --root . --mode source --output handoff.zip
python <skill>/scripts/handoff.py restore --archive handoff.zip --target ./restored-empty-dir --apply
```

## 命令一览

| 命令 | 用途 |
|---|---|
| `save` | 内联参数（`--goal`/`--done`/`--in-progress`/`--pitfall`/`--next`）或 `--context <文件\|->` 保存交接（`--mode session\|full`，默认 `session`） |
| `quick --note "…"` | 一句话极速存档，自动附带 Git 摘要，语义如实标为 `unknown`/`partial` |
| `resume` | 自动定位 `CURRENT.json`、核验哈希、佐证身份、报告漂移并一次性返回完整聚焦上下文（绝不执行历史命令） |
| `diff` | 只读查看快照以来的逐文件与 Git 层漂移摘要（不写 receipt） |
| `report` | 由 `state.json` 确定性渲染 Markdown 报告（支持 `--lang auto\|zh\|en`、`--portable`、`--stdout`） |
| `verify` | 核验 manifest、文件、共享对象池与 Git OID 哈希 |
| `inspect` | 查看历史快照、工作线、孤立包、未发布事务与共享对象计数 |
| `draft` | 在 `.handoff/.drafts/` 生成紧凑/完整草稿（自动继承旧快照，不污染项目根目录） |
| `export` / `restore` | 跨机器独立 ZIP 导出（需 `--mode full` 快照）与空目录安全恢复 |
| `gc` | 清理孤立快照、残余 staging，配合 `--prune-chain --keep-last N` 可清理旧主链历史并自动回收 `.handoff/objects/` 无引用对象 |
| `doctor` | 自检 Python/Git/安装路径/宿主/项目规则文件/`.handoff` Git 忽略状态与磁盘占用 |

stdout 恒为单个 UTF-8 JSON 文档（`ensure_ascii=False`，中文不再转义为 `\uXXXX`）；仅 `--help` 与 `report --stdout` 为人类可读例外。`--root` 默认 `.`，`--snapshot` 默认自动解析当前工作线的 `CURRENT.json`。

## 兼容性

遵循开放的 [SKILL.md](project-handoff/SKILL.md) 格式；CLI 也可在任意 Python 3.11+ 环境独立运行。

| 宿主 | Skill 安装位置 | 自动识别的项目规则文件 |
|---|---|---|
| Antigravity | `~/.gemini/config/skills/` 或项目 `.agents/skills/` | `GEMINI.md`、`AGENTS.md`、`.agents/rules/*.md` |
| Claude Code | `~/.claude/skills/` 或项目 `.claude/skills/` | `CLAUDE.md`、`AGENTS.md` |
| Codex | `~/.agents/skills/` 或 `~/.codex/skills/` | `AGENTS.md` |
| Cursor / Windsurf | `~/.cursor/skills/` 或 `~/.agents/skills/` | `.cursorrules`、`.windsurfrules` |
| ZCode | `~/.zcode/skills/` 或 `~/.agents/skills/` | `AGENTS.md` |
| 其他任意 agent | 仅 CLI（`scripts/handoff.py`） | JSON stdout，无需 LLM |

## 不用自己项目也能试

可用仓库自带的[示例源码包](examples/relay/source.zip)在隔离目录试用 `verify`、`restore`、`resume`（[说明](examples/relay/README.md)），或运行以下命令生成全新样例：

```text
python project-handoff/tests/make_example.py --output <新目录>
```

## 开发与验证

```text
python project-handoff/tests/run_checks.py --report test-results.json
```

集成测试通过 GitHub Actions 在 Windows 与 Ubuntu 上运行：覆盖 `session`/`full` 双模式、`git cat-file --batch` 批处理采集、紧凑与完整上下文规范化、共享对象池去重与 GC 回收、各发布阶段故障注入、硬崩溃恢复、并发锁、路径穿越/碰撞/zip 炸弹拒绝、合并冲突 stage、子模块、LFS 指针与跨平台恢复。可选安装 `jsonschema` 启用 schema 一致性校验。见[验证记录](docs/validation.md)。

## 安全、脱敏与边界

- **凭据过滤**：字面凭据形状（私钥块、`sk-`/`ghp_`/`AKIA` token、URL 内嵌账密、长 `Bearer` token）会从载荷排除并在文本中脱敏；普通代码赋值形状（`api_key = config[...]`）仅记 `secret_suspicious` 审阅缺口，不阻塞 `readiness`/`portability`，也不改写语义说明。`.env.example` / `.env.template` 等常见模板不按文件名误杀（仍做字面凭据扫描）。可通过 `.handoff/redact.json`（`allow_globs`、`strict`）定制规则。
- **Git 整洁性**：默认存储为 `.handoff/`，工具绝不修改 tracked `.gitignore`；建议把 `.handoff/` 写入本机 `.git/info/exclude`（不污染团队仓库）或 `.gitignore`（`doctor --root .` 会自动检查并提示）。
- **边界**：`source` 导出保留原始 HEAD 作为浅历史边界（完整 Git 历史、refs、reflog、外部服务与环境变量不在范围内）。哈希证明完整性但不证明来源——导入包请当作不可信数据处理。

## 许可证

基于 [MIT License](LICENSE) 分发。
