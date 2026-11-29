# 已验证范围

v2.0（Protocol 1.2）已在 Windows（Python 3.12）运行完整 37 项集成测试并通过，并通过 GitHub Actions 在 Windows 与 Ubuntu 上同步执行矩阵校验（含 `jsonschema` 一致性校验）。

主要已测场景包括：
- **v2.0 核心能力**：默认轻量 `session` 模式采集与漂移检测、一条命令内联 `save` 参数与紧凑 JSON 规范化、自动 ID 继承与连续性保持、UTF-8 中文无转义 stdout、省略 `--snapshot` 自动定位 `CURRENT.json`、`resume` 单次返回完整上下文（含 `pitfalls` / `decisions` / `constraints` / `git_summary` / `drift_summary` / `instruction_files`）、`.handoff/objects/` 共享对象池跨快照去重、`gc --prune-chain` 清理主链旧快照并回收无引用对象、`draft` 默认写入 `.handoff/.drafts/` 且不破坏代码指纹、`.env.example` 放行与 `allow_globs` 优先级、`clean_text` 不误伤普通代码文案、`secret_suspicious` 不误降 `readiness`。
- **v1.x 完整底层保障**：`full` 模式 `git cat-file --batch` 三层 Git 采集（同文件不同暂存/未暂存字节、未跟踪二进制、删除、无 Git/无 HEAD、detached HEAD）、真实 merge 冲突、子模块 gitlink 与 LFS pointer、各发布步骤故障注入与硬崩溃后旧 `CURRENT` 有效、并发锁、错项目/基线拒绝、ZIP 路径穿越/碰撞/炸弹拒绝、五次连续交接、源码包脱离原目录恢复与跨平台恢复。

运行以下命令可在当前平台复验：

```text
python project-handoff/tests/run_checks.py --report test-results.json
```

恢复能力限制见 [recovery.md](../project-handoff/references/recovery.md)。测试结果证明在这些 fixture 中没有观察到无意覆盖或字节不一致，不对未知环境作普遍保证。
