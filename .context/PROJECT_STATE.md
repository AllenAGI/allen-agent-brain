# PROJECT_STATE.md — allen-agent-brain（全局/仓库自身状态）

**Last updated:** 2026-12-24
**Owner:** project maintainers
**Current phase:** v0.1.0 已上线（共享契约 + 交接状态 + 额度/会话接力）
**Current focus:** 终端原地切换、任务结束再切换、切换首条指令任务摘要与桌面端 Gemini 任务分流

> 本文件只记录 `allen-agent-brain` 仓库自身的状态与全局级事项；具体项目的任务交接写在各项目的 `.context/PROJECT_STATE.md`。
> 项目会话不把本文件当项目交接；找不到项目级交接时使用 `brain/context.py` 的 `EMPTY_STATE_TEMPLATE` 空模板兜底（不读取本文件当前状态）。

## Active work

- `brain` CLI（纯 Python 标准库）：`status` / `doctor` / `sync` / `install` / `list` / `lint` / `new` / `register` / `unregister` / `init` / `projects` / `state` / `handoff` / `decision` / `lesson` / `quota-guard` / `watch-quota` / `resume-prompt` / `switch` / `agent-run` / `hooks` / `quota-service`。
- 全局契约 `AGENTS.md` 通过符号链接接入 Claude Code / Codex / Antigravity / Gemini CLI / Qwen Code；活跃项目登记在机器本地 `~/.config/agent-brain/projects.json`，项目交接在各自 `.context/`。
- 额度自动化：`quota-guard` hooks（Claude Code/Codex 的 UserPromptSubmit + Stop、Antigravity 的 PreInvocation + Stop）、`watch-quota` systemd 服务、耗尽兜底 handoff、仅允许目标 Claude 的 failover、VS Code 原窗口右侧栏 helper 自动发送。
- 会话/Agent 切换（`brain/switch.py`）：聊天文字触发（`切换会话` / `切到 <agent>` / `/switch`）、CLI `brain switch [target]`、自动上下文阈值（默认 600,000 tokens）且在任务结束后才切换；`brain agent-run` 终端包装器内的会话在当前终端原地重启；切换启动前准备 codex/antigravity/gemini 免 trust/更新提示；新会话首条指令列出全局契约/决策/教训与项目 `.context` 交接，并附带当前焦点、前 3 条 Next actions、最近有效 handoff 的 Next 行动与已知阻塞摘要。
- VS Code helper 扩展 `contrib/vscode/agent-brain-failover` 等待 webview 加载并重新聚焦侧栏后写 ready，由 watcher 自动发送；已打开窗口需 Reload Window 加载新版。
- `skills/ops/gemini-desktop-task`：把中长独立联网调研、长文案/摘要翻译与非涉密、不直接改仓的代码草案路由到桌面端 Gemini 任务模式（默认 Neon，完成后自动最小化；其余任务留在当前会话）。
- 测试：66 项 stdlib `unittest`，覆盖链接状态机、lint、项目作用域、hooks、额度与上下文切换、任务结束等待、终端原地切换、任意 agent 启动、提示词摘要/全局规则/空模板兜底、VS Code bridge 自动发送流程。

## Next actions

1. 已打开的 VS Code 窗口执行 `Developer: Reload Window` 加载新版 helper；终端启动的 Claude 会话经 `brain agent-run` 包装器后可在当前终端原地切换。
2. 新项目或临时目录没有 `.context/PROJECT_STATE.md` 时使用空模板兜底；需要长期协作时先 `brain init`。
3. 保持全局 `PROJECT_STATE.md` 精简，只记仓库自身状态/全局事项；项目进展写项目级 `.context`。
4. 按需查看 `~/.local/state/agent-brain/{watch,switch}.log` 验证自动上下文切换、任务结束等待与终端原地切换。

## Blockers & open questions

- Windows 原生 harness 目录尚未纳入 WSL/Linux 符号链接覆盖范围。
- 未安装的 agent CLI 会在启动前返回 not found；非 Claude agent 的自动上下文检测依赖对应 hook/transcript 暴露 token usage。

## Session log

### 2026-12-24 · claude
- Did: 增加终端会话原地切换（brain agent-run 包装器 + 精确 origin 检测）、自动上下文切换等待当前任务结束、切换启动免 trust/更新弹窗、切换首条指令附带简洁焦点/下一步/阻塞摘要、桌面端 Gemini 任务模式分流 skill；66 项测试全过，lint/doctor/status 通过。
- Next: 保持仓库为干净快照；后续更新按脱敏快照同步。
