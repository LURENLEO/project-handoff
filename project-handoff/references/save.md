# 保存交接指南

## 1. 选择保存方式

| 方式 | 适用场景 | 命令 |
|---|---|---|
| **内联一条命令（推荐）** | 90% 的日常换对话 / 换 Agent | `save --root <project> --goal "..." --in-progress "..." --pitfall "..." --next "..."` |
| **紧凑 JSON（stdin 或文件）** | 多任务、多决策、带详细验收标准 | `save --root <project> --context -`（参考 [context.compact.example.json](../assets/context.compact.example.json)） |
| **极速存档 `quick`** | 临时打个检查点、来不及整理语义 | `quick --root <project> --note "<一句话现状>"` |
| **先生成草稿 `draft`** | 想查看继承的旧项后再逐项编辑 | `draft --root <project>` → 编辑 `.handoff/.drafts/context.draft.json` → `save --context <path>` |

### 模式选择：`session`（默认） vs `full`

* **`--mode session`（默认）**：适合同机换对话、换 Agent。仅捕获 Git 元数据、完整 index 元数据、脏文件/未跟踪文件字节及 `git diff --stat` / diff 预览，速度在亚秒级、磁盘占用极小。`portability` 为 `local_only`。
* **`--mode full`**：适合跨机器迁移（`export` / `restore`）或保留三层 Git 完整原始字节镜像。使用 `git cat-file --batch` 批处理采集，并通过 `<store>/objects/` 跨快照去重。

## 2. 高信噪比交接写法（最影响下一位接手质量）

填语义时优先写**无法从代码一眼看出来的隐性工作记忆**：
1. **`--in-progress`**：精确到 `文件:函数/行号` 和半成品状态（如 `auth/middleware.py:84 仍在吞掉 TokenExpiredError`）。
2. **`--pitfall`**：试过但行不通的方案、踩过的环境/依赖坑，避免下个会话白跑一圈。
3. **`--decision`**：为什么选方案 A 而不选 B（附简短理由）。
4. **`--constraint`**：用户反复强调不能改的接口、兼容边界或文件。
5. **`--next` + `--verify`**：下一步直接要做什么、跑什么命令验证、当前测试是 `passed` / `failed` / `not_run`。

机械信息（项目根名、分支/HEAD、最近提交、修改文件列表、`diff --stat`、Python/OS 环境、`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`）均由脚本自动采集，无需手动重复抄写。

## 3. 连续性与多工作线

* 使用**紧凑格式或内联参数**连续多次 `save` 时，脚本会自动继承上一快照中未解决的 `constraints`、`work_items`、`decisions`（含 `pitfalls`）与 `gaps` 的稳定 ID，不会报连续性冲突。如需开启全新任务线，可切新 `--stream <name>` 或显式加 `--reset-history`。
* 使用 **1.x 完整 18 域格式**（[context.schema.json](../assets/context.schema.json) / [context.example.json](../assets/context.example.json)）时，仍执行严格的 ID 连续性与字段校验。
* 默认 `draft` 写入 `<store>/.drafts/context.draft.json`（自动被采集排除，不会污染项目目录或导致 `observed_fingerprint` 不一致）。含 `TODO:` 或 `draft_template` 的未填草稿会被 `save` 以退出码 2 拒绝。

## 4. 排除、脱敏与 Git 忽略

* 默认排除常见依赖/缓存目录（`node_modules`、`__pycache__`、`.venv`、`dist`、`build` 等）与 `.handoff/` 自身。
* `.env.example` / `.env.sample` / `.env.template` 不再按文件名误杀，但文件内容仍会扫描字面密钥。
* 字面凭据（私钥块、`sk-...`、`ghp_...`、`AKIA...`、URL 内嵌账密）会被排除；普通代码赋值形状（`api_key = config[...]`）仅记 `secret_suspicious` 审阅缺口，不破坏 `readiness` 或 `portability`，也不篡改语义文本。
* 需放行特定测试文件（如 `tests/fixtures/*.pem`）时，在 `.handoff/redact.json` 配置：`{"allow_globs": ["tests/fixtures/*.pem"], "strict": false}`。
* 如不想在 `git status` 中看到 `.handoff/` 且不想修改仓库 tracked 的 `.gitignore`，可把 `.handoff/` 加入本机 `.git/info/exclude`。
