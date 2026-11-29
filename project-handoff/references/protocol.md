# 协议 1.2（Tool v2.0）

JSON Schema 位于 [context.schema.json](../assets/context.schema.json)、[state.schema.json](../assets/state.schema.json)、[manifest.schema.json](../assets/manifest.schema.json)。紧凑输入示例见 [context.compact.example.json](../assets/context.compact.example.json)。运行时使用零依赖显式校验，支持 1.0/1.1/1.2 全部 1.x 快照向后读取。

## 核心演进（1.2 / v2.0）

* **双采集模式**：`--mode session`（默认，快速轻量本地会话交接，仅捕获未提交/脏文件 + 完整 index 元数据 + 自动 Git 摘要）与 `--mode full`（三层完整字节镜像，使用 `git cat-file --batch` 批处理读取，支持跨机 `export` / `restore`）。
* **共享内容寻址对象池**：本地存储将 payload 写入 `<store>/objects/<ab>/<sha256>`（`payload_storage: "shared"`），跨快照、跨工作线自动去重；独立导出的 ZIP 仍内联打包为 `payload/<sha256>`（`payload_storage: "inline"`）以保证自包含。
* **紧凑语义输入与内联参数**：`save` 支持 `--goal / --done / --in-progress / --decision / --pitfall / --constraint / --next / --verify` 内联参数及紧凑 JSON（含 `--context -` stdin），脚本自动规范化为完整 `state.json` 并维护连续 ID。同时完整保留 1.0 18 域严格输入格式。
* **自动入口解析与 UTF-8 输出**：`resume` / `diff` / `verify` / `report` / `export` 省略 `--snapshot` 时自动解析当前工作线 `CURRENT.json`；CLI stdout 固定输出单个 UTF-8 JSON（`ensure_ascii=False`），人类可读例外仍仅限 `--help` 与 `report --stdout`。
* **精准状态维度**：审阅型缺口（`secret_suspicious`、`secret_allowlisted`）保留在 `gaps` 供审查，但不再误伤 `readiness` 或 `portability`。

## 三个独立结果维度

| 维度 | 取值 | 含义 |
|---|---|---|
| `integrity` | `valid` / `invalid` / `not_checked` | manifest、文件、共享对象与 Git OID 哈希链完整性（不是来源签名） |
| `readiness` | `ready` / `conditional` / `blocked` / `not_applicable` | 声明的下一步是否具备接续条件；辅助命令返回 `not_applicable` |
| `portability` | `local_only` / `portable_with_prerequisites` / `self_contained` | 声明源码/材料的跨机携带能力（`session` 模式恒为 `local_only`） |

## 凭据过滤三级策略

1. **字面凭据形状**（私钥块、`sk-...`/`ghp_...`/`AKIA...`、URL 内嵌账密、`Bearer <12+ token>`、查询串密钥）：从源载荷排除字节，并在语义文本/stdout 中脱敏为 `[REDACTED]`。
2. **赋值形状代码**（如 `api_key = config[...]`）：源字节保留并记 `secret_suspicious` 待审，**不降低** `readiness` 或 `portability`，也**不改写**语义文本。
3. **显式放行与严格模式**：`<store>/redact.json` 支持 `allow_globs`（优先于高危文件名检查，命中记 `secret_allowlisted`）与 `strict: true`（将赋值形状也视为排除项）。`.env.example` / `.env.sample` / `.env.template` 默认不按文件名排除，仍做字面凭据内容扫描。

## 哈希链与退出码

* 校验链：`CURRENT.json` → `manifest.json` SHA-256 → `manifest.files` 逐文件 SHA-256 + `manifest.objects` 共享对象 SHA-256 → Git 对象 OID 独立重哈希。
* 限制：单快照最多 20,000 文件、总计 512 MiB、单文件 64 MiB、ZIP 压缩比上限 1000:1。

| 退出码 | 含义 |
|---|---|
| `0` | 操作完成（`readiness` 仍可能为 `conditional`/`blocked`） |
| `1` | 未预期的内部错误（stdout 仍保持单 JSON 契约） |
| `2` | 参数或 context schema 不合法 / 草稿含未替换 TODO |
| `3` | 包损坏、对象缺失、哈希/引用断裂、导入路径或压缩限制失败 |
| `4` | 身份、基线、模式或恢复前提不满足（如对 `session` 快照调用 `export`） |
| `5` | 锁冲突或三轮双读采集均不稳定 |
| `6` | IO / 权限 / 故障注入错误 |
| `7` | 不支持的主版本或平台能力 |
