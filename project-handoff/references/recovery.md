# 导出、恢复与存储治理

## 1. 跨机器导出与恢复

跨机器迁移需要完整字节镜像，因此导出前请先使用 `--mode full` 创建快照：

```text
python <skill>/scripts/handoff.py save --root <project> --mode full --goal "..." --next "..."
python <skill>/scripts/handoff.py export --root <project> --mode source --output <handoff.zip>
python <skill>/scripts/handoff.py restore --archive <handoff.zip> --target <empty-dir> --dry-run
python <skill>/scripts/handoff.py restore --archive <handoff.zip> --target <empty-dir> --apply
```

* **`source` 模式**：生成完全自包含的独立 ZIP（内联所有 `payload/<sha256>`，不依赖原机 `.handoff/objects/`），保留原 HEAD commit 作为浅历史边界（不含完整历史、refs 或 reflog）。
* **`baseline` 模式**：恢复时需传入 `--baseline <本地Git仓库>` 核对精确基线对象，不执行网络 `fetch`。为保持可独立审计，ZIP 仍携带完整快照。
* **安全恢复约束**：
  * 目标目录必须不存在或完全为空，**绝不覆盖**现有工作目录。
  * 流程：ZIP 清单与配额/炸弹检查 → 私有临时目录解包 → 全部哈希与 Git OID 核验 → 路径/符号链接安全检查 → 同级临时目录重建 → HEAD/index/工作字节逐一复验 → 原子发布到目标目录。
  * 以下情况会明确阻断完整自动恢复：必需文件因凭据/超限排除、未递归子模块、缺实体的 LFS 指针、进行中的 merge/rebase 冲突、特殊 index 标志、Git SHA-256 对象格式、Windows 符号链接。

## 2. 存储清理与对象回收（`gc`）

本地快照通过 `<store>/objects/` 共享对象池自动去重。长期项目如需释放历史空间：

```text
# 仅清理孤立快照与未发布 staging（默认保护 CURRENT 整条祖先链）
python <skill>/scripts/handoff.py gc --root <project> --prune-staging --dry-run

# 保留最近 5 次历史（含 CURRENT），清理更早的主链旧快照并回收无引用共享对象
python <skill>/scripts/handoff.py gc --root <project> --keep-last 5 --prune-chain --prune-staging --dry-run
python <skill>/scripts/handoff.py gc --root <project> --keep-last 5 --prune-chain --prune-staging --apply
```

* `CURRENT` 指向的当前快照和 `receipts/` 永远不会被删除。
* `--apply` 时会自动扫描整个 `<store>` 下所有工作区和工作线，安全回收不再被任何快照引用的 `<store>/objects/` 孤立对象；若存在未清理的 `.staging` 事务或损坏 manifest，会保守跳过对象回收并提示。

## 3. 失败事务与写锁

* `inspect` 会列出未发布 `.staging` 事务和不在 `CURRENT` 祖先链上的孤立快照。不要把它们自动视为 `CURRENT`。
* 写锁（`.writer.lock` / `.config.lock`）包含随机 token、PID、主机名与创建时间，不会按超时自动删除；同主机确认 PID 已退出且无其他写者后，再手动移除具体锁文件。
