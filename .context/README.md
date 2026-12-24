# `.context/` — allen-agent-brain

这个目录是跨 agent 共享的持久记忆：brain 本身是什么、怎么搭的、已经决定了什么、踩过什么坑，以及**当前交接状态**。操作契约（护栏、完成定义、流程）在仓库根目录的 `AGENTS.md`（通过 `~/.agents/brain/AGENTS.md` 对所有已接入 agent 生效）；先读契约，再读本目录。

## 读取顺序（Context Cascade）

全局契约与跨项目规则始终生效；任何一个 agent（Claude Code、Codex、Antigravity、Gemini CLI、Qwen Code 或未来工具）开始会话时先读：

1. **`AGENTS.md`**（repo root / `~/.agents/brain/AGENTS.md`）— 全局操作契约：护栏、完成定义、协作流程
2. **`DECISIONS.md`** — 全局跨项目决策（append-only；不要重新争论）
3. **`LESSONS.md`** — 从纠正中沉淀的全局规则
4. **`ARCHITECTURE.md`** — 系统设计、模块边界、harness 路径表、数据流（按需）

本目录的 **`PROJECT_STATE.md` 只记录 `allen-agent-brain` 仓库自身的状态/交接**，不作为项目交接读取：
- 有项目级 `.context/PROJECT_STATE.md` 时，**项目任务交接以项目 `.context/` 为准**（项目 `AGENTS.md` → `PROJECT_STATE.md` → `PLAN.md` → `DECISIONS.md` → `LESSONS.md`）。
- 没有项目级 `.context/` 时使用 `brain/context.py` 的 `EMPTY_STATE_TEMPLATE` 空模板兜底，不读取本文件的当前状态冒充项目交接。

`CLAUDE.md` 是给只读该文件名的工具的薄别名（`@AGENTS.md`）。具体技能在 `skills/`（hub）或注册的外部目录，通过 `brain sync` 软链接进各个 harness；skill 是 how-to 知识，不是法律，与本文件或 `.context/` 冲突时以契约为准。

## 更新规则

- **`PROJECT_STATE.md`**：本文件只维护 `allen-agent-brain` 仓库自身状态，保持精简；项目任务交接写到各自项目 `.context/PROJECT_STATE.md`。每次会话结束、以及每个列出的 Next action 完成时由执行它的 agent **立即更新**。必须诚实：什么能用、什么不能用、什么是 stub。推荐用 `brain handoff` 追加，不覆盖历史。
- **`DECISIONS.md` / `LESSONS.md`**：**只追加**，不重写历史；要推翻旧决策就新增一条 superseding 的 DR 并引用旧编号。用 `brain decision` / `brain lesson` 写入。
- 其他文档（本文件、`ARCHITECTURE.md`）很少改；改它们是刻意行为，不是顺手副作用。
- 状态与磁盘事实矛盾时以磁盘为准，并在交接里说明。

## Voice

本仓库由项目维护者维护，是这套多 agent 共享方法本身的可运行实现。README 与文档里的每条声明都要对得起真实行为；不确定就明确标注，不粉饰。
