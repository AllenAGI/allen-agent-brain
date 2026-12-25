# DECISIONS.md — allen-agent-brain

Append-only log of locked decisions. Don't rewrite history — supersede with a new entry that references the old one. Agents: do not relitigate a decision recorded here; if you believe one is wrong, say so explicitly and wait for the owner to re-open it.

Entry format:

```markdown
## DR-NNN — <title> (YYYY-MM-DD)

**Status:** Accepted | Superseded by DR-MMM
**Context:** the situation and the options that were on the table.
**Decision:** what was chosen.
**Trade-offs accepted:** what this costs us, stated honestly.
```

---

## DR-001 — 采用根 `AGENTS.md` + `.context/` 作为多 agent 共享准则与交接状态 (2026-12-23)

**Status:** Accepted
**Context:** 本机同时使用 Claude Code、Codex、Antigravity、Gemini CLI、Qwen Code；每个 agent 会话都是无状态的，没有共享的全局准则、决策记录和交接状态。可直接借鉴 linkspawn-create-context 的 `AGENTS.md` + `.context/`（PROJECT_STATE / ARCHITECTURE / DECISIONS / LESSONS + 薄 CLAUDE.md 别名）模型；可选方案是每个 agent 各自维护记忆，或做一个服务/MCP 来提供状态。
**Decision:** 仓库根 `AGENTS.md` 是唯一全局操作契约，`.context/` 保存共享状态、架构、只追加的决策（DR）和 lesson；`CLAUDE.md` 只为 `@AGENTS.md` 别名。`brain install` 把每个已安装 harness 的全局指令文件软链接到 `~/.agents/brain/AGENTS.md`（`~/.agents/brain` 指向仓库根），从而任何项目里的任何会话都读到同一份契约与状态，而无需把内容复制到各 harness。
**Trade-offs accepted:** 依赖 harness 全局指令文件路径表（写入 `brain/harnesses.py`，工具更新可能需要改表）；已有的普通指令文件绝不覆盖，会报 collision 留给人工处理；Antigravity 对单个规则文件有 24 KB 上限，因此契约必须保持精简。

## DR-002 — skill 采用「hub + 外部注册表 + 符号链接分发」模型 (2026-12-23)

**Status:** Accepted
**Context:** 现有 skill 分散在 `~/.agents/skills`、`~/.claude/skills`、`~/.codex/skills`、`~/.gemini/config/skills`、`~/.qwen/skills`，各 harness 看到的集合不一致（有的 6 个、有的 7 个、有的 20 个），且包含 500 MB～1 GB 级的大 skill，不适合整体搬进 git 仓库。参考 skillgram 的「一个 hub、链接而非复制、契约把关、冲突不覆盖」。
**Decision:** 仓库 `skills/` 是 brain 自有 hub skill 的唯一真实来源；其他仓库/项目拥有的 skill 保持原目录为唯一真实来源，通过机器本地的 `~/.config/agent-brain/sources.json` 注册为 external；`brain sync` 为每个已安装 harness 的 skills 目录创建指向唯一真实目录的逐 skill 符号链接。永远不复制内容、不覆盖原生 skill；只清理属于自己的死链；新增 hub skill 必须通过 `brain lint --contract --strict`。
**Trade-offs accepted:** 外部注册表是机器本地配置、不随仓库迁移，换机器需重新 `brain register`；外部 skill 的 lint 发现不阻塞 `doctor`（先报告，不强行改别人的 skill）；受管链接安全清理只覆盖受管根目录下的链接，可能留下少量不受管的旧链接需人工处理。

## DR-003 — 纯标准库 Python CLI + 纯文本数据，不做 MCP/daemon/LLM (2026-12-23)

**Status:** Accepted
**Context:** linkspawn-create-context 是 Go CLI，skillgram 是 Python stdlib CLI；本仓库只需要文件操作、frontmatter 解析和符号链接，不想引入构建链、第三方依赖、服务进程或被网络/模型调用绑定。也可选做成 MCP server 或 agent 插件。
**Decision:** 单仓库 Python 3.9+ 标准库实现，`bin/brain` 作为 CLI；持久数据只有 Markdown 和 JSON；无 daemon、无网络、无 LLM、无 embedding。`brain doctor`、`status` 作为 CI 可用的只读关卡，`--json` 给机器消费。
**Trade-offs accepted:** 没有自动同步 daemon（需要手动/会话中运行 `brain sync`；后续可作为独立扩展，不进入核心）；没有全文搜索/向量检索；跨平台支持以 POSIX 符号链接为主，Windows 仅提供 junction 回退且未在 Windows 原生 harness 上验证。

## DR-004 — `DECISIONS.md` / `LESSONS.md` 只追加；交接状态用 `handoff` 追加 (2026-12-23)

**Status:** Accepted
**Context:** 多个 agent 轮流写共享状态和决策，直接重写整个文件会互相覆盖、丢失「谁在什么时候决定了什么」的审计线；但 `PROJECT_STATE.md` 又必须能表达最新状态。
**Decision:** 决策和经验日志严格 append-only（`brain decision` / `brain lesson` 自动编号与格式化，推翻旧决策必须新开 DR 引用旧编号）；`PROJECT_STATE.md` 通过 `brain handoff` 只更新 `Last updated`/可选 `Current focus` 并在 `## Session log` 末尾追加带日期与 agent 名的记录，不覆盖旧记录。
**Trade-offs accepted:** 文件会随会话增多而变长，需要偶尔人工归档（归档不能删除历史决策）；`brain handoff` 的字段是固定模板，复杂的多段交接仍可直接编辑 Markdown，但必须遵守不覆盖他人记录的规则。

## DR-005 — 采用两层作用域：全局准则/技能 + 项目本地交接与决策 (2026-12-23)

**Status:** Accepted
**Context:** 此前 brain 只有一份全局 .context/。多个项目共用会混在一条交接时间线里，context 膨胀且无关信息多；纯每项目复制又会让准则和 skills 漂移。全局状态保留准则、跨项目决策/教训、skill hub 与活跃项目索引，每个活跃项目只需项目自己的交接和项目级决策/教训。
**Decision:** 新增 project scope：brain init 在项目里创建轻量 .context/（PROJECT_STATE/DECISIONS/LESSONS/README）以及项目 AGENTS.md/CLAUDE.md（已存在不覆盖），并登记到机器本地 ~/.config/agent-brain/projects.json。brain handoff --project .、brain decision/lesson --scope project 写项目级文件；不带这些参数仍写全局。brain projects 列出活跃项目，status/doctor 检查注册项目完整性。
**Trade-offs accepted:** 每个活跃项目需要执行一次 brain init（幂等）；项目级和全局的决策/教训独立编号，不自动汇总；项目移动/删除需 brain projects --forget 清理；未初始化的项目仍只继承全局内容。

## DR-006 — 额度阈值预警 + 自动兜底交接 + 仅允许自动接力到 Claude (2026-12-23)

**Status:** Accepted
**Context:** agent 常在会话中途撞到额度上限，来不及写交接；已有外部额度工具 ai-capacity --json 提供 Claude/Codex/Antigravity 剩余额度，Claude/Codex 已有 UserPromptSubmit hook 能力。需要自动交接，且跨 agent 自动接力严格只允许进入 Claude，不能自动跳到其他 agent。
**Decision:** 新增 brain/quota.py 与 brain/hookcfg.py：hooks install 向 Claude Code(~/.claude/settings.json) 与 Codex(~/.codex/hooks.json) 的 UserPromptSubmit 追加 quota-guard（保留已有 hook、写备份）；quota-guard 记录活跃会话并读 ai-capacity 缓存数据，在 ≤15%/≤5% 注入收尾和 brain handoff 指令。quota-service 安装 systemd 用户服务 agent-brain-quota-watch.service 运行 watch-quota --loop（每30秒用 --force 查询）；活跃 agent 剩余 ≤1% 时自动写 (auto) 兜底交接（项目级优先）并在同一 session 去重。failover 仅允许 source!=claude 且 target==claude，且 Claude 自身剩余 ≥5%，用 resume-prompt 生成续跑提示并后台启动 claude -p --permission-mode acceptEdits；Claude 自己耗尽只写兜底交接不切其他 agent，target!=claude 一律跳过。
**Trade-offs accepted:** 预警 hook 目前只接入 Claude Code 与 Codex（Antigravity/Gemini/Qwen 的 hook 事件不同，尚未接入）；自动接力为 headless claude -p，部分需要交互授权的工具可能受权限模式限制；真正 0% 的兜底交接只含自动生成的简短 did/blocker，质量不如阈值内由 agent 自己写的交接；依赖 ai-capacity 的额度接口与 watcher systemd 服务常驻。

## DR-007 — Antigravity 接入 PreInvocation quota-guard（严格 schema + 注入去重） (2026-12-23)

**Status:** Accepted
**Context:** 一个私有项目 的 Antigravity 会话额度接近用尽时，原有额度 hook 只接了 Claude Code/Codex 的 UserPromptSubmit，Antigravity 没有 hook，active.json 不会记录它，watcher 看不到，所以预警和自动交接对 Antigravity 没生效。Antigravity 的全局 hooks.json 支持 PreInvocation（每次模型调用前）但要求严格 protojson 输出 injectSteps。
**Decision:** hooks 安装器新增 antigravity：在 ~/.gemini/config/hooks.json 写入命名 hook agent-brain-quota-guard 的 PreInvocation handler（保留其它 hook）。quota-guard 识别 PreInvocation：输出严格 {"injectSteps":[{"systemMessage":{"systemMessage":...}}],"terminationBehavior":""}（无告警时输出空 injectSteps），按 conversationId+告警级别去重（preinv.json），跨级或恢复健康后重置；仍写入 active.json 供 watch-quota 使用。自动接力规则不变：仅允许目标 Claude，且源 agent 不能是 Claude。
**Trade-offs accepted:** Antigravity 当前已启动的会话可能不会热加载新建的 hooks.json，需要新会话/重启；ai-capacity 读取 Antigravity 额度读取依赖其 CLI 的登录态；登录失效时 quota-guard/watch 拿不到额度数据，需重新登录后才生效；PreInvocation 在每次模型调用前运行，依赖 60s 缓存与去重避免重复注入。

## DR-008 — 改为跑满额度再自动切新 Claude：默认关闭提前预警，耗尽阈值为 0 (2026-12-23)

**Status:** Accepted
**Context:** 2026-12-23 一个私有项目的 Antigravity 会话在剩余 11% 时收到 15% 预警提示，并按原共享契约提前停止、写了交接；项目维护者实际希望先把额度全部用完，真正耗尽后再自动切到新的 Claude 会话。
**Decision:** 默认配置改为 warn_below=0、critical_below=0、exhausted_below=0：quota-guard 只记录活跃会话，不再在 15%/5% 阈值提前催促停止（若手动设正值，只输出非停止的进度提示，不再要求提前 handoff/停止）；watch-quota 只在剩余 <= 0（或 limit_reached）真正耗尽时触发 (auto) 兜底交接，并在源 agent 非 Claude 且 Claude 剩余 >=5% 时自动启动新的 claude -p 会话；Claude 自己耗尽仍只写交接不跨出。同步更新 AGENTS.md / agent-brain skill / README / ARCHITECTURE，并新增默认流程测试。
**Trade-offs accepted:** 耗尽时才触发，自动兜底 handoff 只有简短摘要（缺少 agent 在 10% 时自己写的完整交接）；Claude 自动接力是 headless claude -p（不打开交互界面，日志在 failover/）；若需要提前提醒可在 config.json 自定义阈值，但提示文案不会指示停止。

## DR-009 — 默认 failover 改为弹出可见的 Windows Terminal 交互式 Claude 会话 (2026-12-23)

**Status:** Accepted
**Context:** 项目维护者希望额度耗尽后自动接力的 Claude 是可见的交互窗口，而不是后台无窗口的 claude -p 会话，方便直接接手查看/审批/继续。
**Decision:** failover.mode 默认改为 terminal：resume prompt 完整写入 ~/.local/state/agent-brain/failover/prompt-*.md，生成 launch-*.sh（cd 项目目录后 exec 交互式 claude <读取 prompt 文件的短指令>），通过 terminal_command（默认 wt.exe -w -1 new-tab wsl.exe -d {distro} -- bash {script}）弹出新的 Windows Terminal 窗口；保留 mode=background 与 background_command 供无窗口后台运行。支持 systemd 服务环境（绝对路径解析 wt.exe/wsl.exe，distro 缺省 Ubuntu），并已用真实 wt.exe + fake claude 端到端验证可见窗口启动、cwd 与 prompt 文件。
**Trade-offs accepted:** 依赖 WSL 与 Windows 的 interop 以及 Windows Terminal 的 wt.exe；交互窗口可能出现目录信任/权限确认，需要用户点击；窗口关闭或 claude 退出后会话结束，不会自动重试；配置/日志/prompt 文件留在 failover/ 目录需定期清理。

## DR-010 — 按源会话环境自动选择 Claude 接力方式：VS Code 源 → VS Code Claude Code 面板，终端源 → Windows Terminal 窗口 (2026-12-23)

**Status:** Accepted
**Context:** 项目维护者希望从 VS Code 启动的 Antigravity 会话耗尽后自动接到 VS Code 的 Claude Code，而终端启动的会话继续弹终端 Claude 窗口；原实现一律弹 Windows Terminal，且 active marker 未记录源环境。
**Decision:** quota-guard 通过 /proc 祖先链检测并记录 origin=vscode（存在 .vscode-server/extensionHost/code-server 祖先）或 origin=terminal。failover.mode 默认改为 auto：origin=vscode 时先 code -r {cwd} 聚焦/打开项目窗口，再用 powershell Start-Process 'vscode://anthropic.claude-code/open?prompt=<urlencoded 短指令>' 在 VS Code Claude Code 扩展新开面板（完整 prompt 写入 failover/prompt-*.md）；origin=terminal 时保持 wt.exe 弹出 Windows Terminal 交互式 claude。mode 仍可显式设 vscode/terminal/background；配置项 vscode_open_command / vscode_uri_command 可覆盖。watcher 服务已重启加载。
**Trade-offs accepted:** origin 检测依赖 /proc 祖先 cmdline；VS Code 的 vscode:// 外部 prompt 受扩展安全限制通常是在新会话里预填并提示 review 后发送（可能需点一次发送），不是完全静默自动执行；需要 VS Code 已安装 Claude Code 扩展并注册 vscode:// handler；终端模式仍依赖 Windows Terminal wt.exe 与 WSL interop。

## DR-011 — VS Code 接力改为原窗口右侧栏自动发送（helper 扩展 + 聚焦原窗口） (2026-12-23)

**Status:** Accepted
**Context:** 项目维护者截图指出原实现 vscode://anthropic.claude-code/open?prompt= 打开的是编辑器标签页(1)且只预填不发送，要求只在右侧 Claude Code 侧边栏(2)打开并自动发送；随后补充必须在原 VS Code 窗口打开、不要新开窗口。Claude Code 扩展内部 vGe 在有 prompt 时强制 pin-to-panel；公共命令 claude-vscode.sidebar.open({prompt}) 可只在 Secondary Side Bar 预填，但没有公开的自动发送命令。
**Decision:** 新增仓库内 helper 扩展 contrib/vscode/agent-brain-failover（ID allen-local.agent-brain-failover）：接收 vscode://allen-local.agent-brain-failover/open?prompt=...&nonce=...，调用 claude-vscode.sidebar.open({prompt}) 在右侧 Secondary Side Bar 新开 Claude 会话、聚焦输入并写 ~/.local/state/agent-brain/vscode-ready/<nonce>.json。brain/quota.py 的 _launch_vscode 不再调用 code -r：先写并运行 focus-*.ps1（Win32 EnumWindows + SetForegroundWindow 按项目目录名标题聚焦原 VS Code 窗口；找不到/无法聚焦则 failed，不打开新窗口），再派发 helper URI；等 ready 后运行 submit-*.ps1（聚焦同一窗口并 WScript.Shell SendKeys Ctrl+Enter）自动发送。新增配置 vscode_focus_command / vscode_uri_template / vscode_ready_timeout_seconds / vscode_submit_command；移除 vscode_open_command。已用 VSIX 安装 helper，并在原窗口实测右侧栏预填、焦点、Ctrl+Enter 自动发送（io_message 日志与截图）。DR-010 的编辑器面板+人工 review 做法被本决策取代。
**Trade-offs accepted:** 已打开的 VS Code 窗口需 Reload Window 一次才加载 helper；依赖官方 claude-vscode.sidebar.open 命令、Windows PowerShell、Win32 SetForegroundWindow 与 SendKeys；窗口匹配按项目目录名标题，多个同名窗口只会匹配第一个；自动发送会抢占前台焦点并可能向错误窗口送键（submit 脚本会校验前台窗口标题后才发送）。

## DR-012 — 新增会话切换：上下文过长自动/聊天文字/CLI，默认同 agent 且支持任意目标 agent (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 提出会话上下文太长时希望能在同 agent 下切换新会话继续任务，后续明确要求同时支持两种触发（聊天文字 + 自动上下文阈值）、终端 CLI 文本命令、新会话保留交互输入、默认同 agent 并可指定其他且支持任意受支持 agent。原有机制只有额度耗尽 failover 到 Claude，没有上下文/手动切换。
**Decision:** 新增 brain/switch.py 与 CLI brain switch [target] [--to/--from/--project/--cwd/--did/--next/--blocker/--focus/--dry-run]；quota.DEFAULT_SWITCH 配置 enabled/auto、context_window_tokens=1,000,000、context_switch_percent=80、context_switch_tokens、auto_context_idle_seconds=5、各 agent 命令和 terminal_command。目标 agent 支持 claude/codex/antigravity/gemini/qwen，默认同源 agent。聊天文字触发：quota-guard 从 UserPromptSubmit/PreInvocation prompt 匹配整句命令（切换会话、切换会话继续任务、切到/切换到 <agent>、/switch、switch to 等，支持别名），直接写交接并启动新会话；Claude/Codex 输出 decision=block 阻止旧 prompt，Antigravity 输出严格 injectSteps。自动上下文：quota-guard 从 payload/transcript 提取 token usage 写入 active.json.context_tokens；超过阈值时在 hook 内切换同 agent 新会话、把当前未处理用户请求带入新提示并 block 旧会话，同一 session 用 switch.json 去重；watch-quota 在 transcript 空闲后也触发同 agent 切换作为兜底。目标 claude 复用 failover 路由（原 VS Code 窗口右侧栏 helper 自动发送或可见终端），其他目标用 Windows Terminal 交互 CLI（codex/agy -i/gemini -i/qwen -i）。新增 7 类测试，55 项全过；README/ARCHITECTURE/SKILL/AGENTS 同步。
**Trade-offs accepted:** 自动上下文检测依赖 payload/transcript 暴露 token usage（Claude JSONL 支持充分，其他 agent 视其 hook/transcript 而定）；默认阈值 800k 按 1M 窗口设定，不同模型需调整配置；非 Claude 目标在可见 Windows Terminal 启动而非 VS Code 原窗口；Antigravity PreInvocation 无 block 语义，只注入提示；切换自动 handoff 无法替代 agent 自写的完整总结，但新提示引用旧 transcript 路径与最近交接；未安装的 agent CLI 会在启动前返回失败；新 watcher 代码需重启 systemd 服务加载。

## DR-013 — 默认会话切换上下文阈值改为 600,000 tokens (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 要求把会话切换的上下文阈值从默认 800,000（1,000,000 × 80%）改为 600,000 tokens。
**Decision:** quota.DEFAULT_SWITCH 的 context_switch_tokens 默认值改为 600000：context_threshold 优先使用正数 context_switch_tokens=600000；若手动设为 0 才回退到 context_window_tokens × context_switch_percent / 100（默认 1,000,000 × 80% = 800,000）。同步更新 README/ARCHITECTURE/测试阈值断言；watcher 服务已重启加载。DR-012 其余设计不变。
**Trade-offs accepted:** 当前默认模型按 1M 窗口调低到 60%；其他模型/更小窗口仍需在 config switch 中自行调整；阈值降低会更早触发自动切换，可能更快换到新会话但更早丢失旧会话上下文（新提示会引用旧 transcript 路径与最近交接）。

## DR-014 — 交接提示直接读项目 .context；VS Code 自动发送等 webview 加载并重新聚焦侧栏 (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 反馈切换后的新会话读了 ~/.local/state/agent-brain/failover/prompt-*.md 和全局 allen-agent-brain/.context/PROJECT_STATE.md，而不是项目自己的 .context/PROJECT_STATE.md；且 某项目 03:14 的切换停在前台预填 prompt 未自动发出去。原因：短指令引导读状态目录 prompt 文件，build_switch_prompt 把全局 PROJECT_STATE 列在项目交接前；helper 固定等 1.2s 后调用 claude-vscode.focus 可能过早/导致侧栏失焦，webview 尚未 attach 时 Enter 丢失。
**Decision:** 新增 build_direct_instruction 作为 failover/switch 新会话首条指令：有项目时直接列项目 .context/PROJECT_STATE.md（先读）、PLAN.md、DECISIONS.md、LESSONS.md 和全局 AGENTS.md，不列全局 brain 的 PROJECT_STATE.md，不提状态目录 prompt 文件；build_resume_prompt 和 build_switch_prompt 同步 project-first；prompt-*.md 仅保留为日志/排障备份。launch_claude_failover/_launch_terminal/_launch_vscode/_launch_terminal_agent 传递 instruction/user_prompt/transcript。VS Code helper 改为 sidebar.open 后等 2.5s，再连续两次执行 claudeVSCodeSidebarSecondary.focus（回退 claudeVSCodeSidebar.focus），每次间隔 1s/0.5s 后写 ready；移除 claude-vscode.focus；submit 仍聚焦原窗口 SendKeys Ctrl+Enter。VSIX 已重装，真实新窗口测试切换自动发出 io_message（text(389)），55 项测试全过。
**Trade-offs accepted:** 新会话首条消息不再包含状态目录 prompt 文件全文，依赖项目 .context 交接完整性；helper ready 延迟约 4s（仍低于 10s 超时）；已打开的 VS Code 窗口需 Reload Window 加载新版 helper；用户应确保切换前项目交接已更新。

## DR-015 — 全局 PROJECT_STATE 收敛为仓库自身状态；缺失项目交接用空模板兜底且新会话同时读全局规则 (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 指出全局 PROJECT_STATE 是否仍有必要、且新会话提示词只突出项目交接会让人担心看不到全局准则。原实现全局 PROJECT_STATE 堆了私有项目/机器交接历史；无项目 fallback 的提示指向全局 PROJECT_STATE 冒充项目交接；prompt 只列 global AGENTS.md，没列全局 DECISIONS/LESSONS。
**Decision:** 重写全局 allen-agent-brain/.context/PROJECT_STATE.md 为精简的仓库自身状态（仅记录 brain 仓库自身/全局事项）。context.py 新增 EMPTY_STATE_TEMPLATE 和 empty_state_text()，DEFAULT_STATE 改为空模板兜底。build_direct_instruction/build_resume_prompt/build_switch_prompt：有项目时全局 AGENTS.md + 全局 DECISIONS.md + 全局 LESSONS.md 始终在前，随后项目 .context/PROJECT_STATE.md/PLAN/DECISIONS/LESSONS，不列全局 PROJECT_STATE；无项目 .context 时使用空模板兜底（不把全局状态当项目交接）。switch_session 对未初始化目录 scope=fallback 且不写全局 handoff；watch_once 额度兜底同样不污染全局；brain 仓库自身仍写全局 state。AGENTS.md/.context/README.md/README/ARCHITECTURE/skill 同步；新增 2 项测试，57 项全过。
**Trade-offs accepted:** 未初始化目录不持久化切换/兜底 handoff（需要长期协作先 brain init）；全局状态不再承担跨项目交接日志；项目会话仍需读全局规则 + 项目交接两处；全局 PROJECT_STATE 仍被 status/doctor 视为必需文件。

## DR-016 — 终端会话经 brain agent-run 原地切换并修正 VS Code origin 误判 (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 在独立终端（非 VS Code 集成终端）启动 claude，上下文超 600k 自动切换时新会话却进了 VS Code。两个原因：detect_origin 以子串 .vscode-server 匹配进程 cmdline，而 ~/.local/bin/claude 包装器 exec 的原生二进制就在 ~/.vscode-server/extensions/... 下，导致 origin 误判为 vscode；同时原 switch 在 terminal origin 也一律通过 wt.exe 弹新 Windows Terminal 窗口，不会在当前终端原地替换。
**Decision:** 新增 brain agent-run --agent <id> -- <cmd...>：登记 terminal/<token>.json（pid/wrapper pid/agent/cwd），环境注入 AGENT_BRAIN_TERMINAL_TOKEN 与 AGENT_BRAIN_IN_TERMINAL=1，循环运行子进程并在子进程退出后消费 relaunch/<token>.json 重新启动新 agent 命令。quota-guard 检测到有效终端包装器时在 active.json 记录 terminal_token/agent_pid；switch_session 对有效包装器优先走同终端原地切换：按 switch.commands[target] 生成命令、写 relaunch 请求、安排 0.45s 后 SIGTERM 旧 agent 进程；Claude UserPromptSubmit 在 in-terminal 模式下返回 {continue:false,stopReason:...} 而不是 block。detect_origin 改为精确匹配 extensionhost/server-main.js/bootstrap-fork --type=ptyhost/shellIntegration-*.sh/wslServer.sh/code-server 等真正 VS Code/Codex 进程标记，不再用裸 .vscode-server 子串；/usr/lib/code-server 仍用边界正则匹配。~/.local/bin/claude 改为 exec brain agent-run（已在包装器内则直接 exec 真实二进制避免嵌套）；仓库新增 contrib/launchers/README.md 说明与示例。无包装器的终端/VS Code 会话保留原 failover 路由。
**Trade-offs accepted:** 旧包装器已启动的 claude 会话（无 terminal_token）需退出重开一次才具备原地切换；同一终端原地切换会向旧 agent 发 SIGTERM（Claude 已实测能恢复终端状态），未保存输入可能丢失；其他 agent 需各自 launcher 走 agent-run 才具备同终端切换，否则回退新窗口；relaunch 请求与 terminal 注册文件留在状态目录，异常退出可能留下对象（终端上下文检查存活 pid 后忽略）。

## DR-017 — 阈值切换等当前任务结束再切；切换启动自动准备 codex/antigravity/gemini 免 trust 与免更新提示 (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 反馈：① 聊天文字切到 codex/antigravity 后新会话停在 trust / hooks review / 更新 / trust this folder 等弹窗，需要手动点；② 上下文阈值自动切换会在当前任务未结束时打断任务，要求检查任务是否结束，未结束就等结束后再切。实测 codex 0.179 启动有文件夹信任、hooks 复核（1 hook is new or changed）、更新可用（startup/update）三类阻断；agy 1.6.4 启动有 'Do you trust the contents of this project?' 并信任保存在 ~/.gemini/antigravity-cli/settings.json trustedWorkspaces；gemini 支持 --skip-trust。
**Decision:** ① hookcfg：quota-guard 在 Claude/Codex 安装到 UserPromptSubmit + Stop，Antigravity 安装到 PreInvocation + Stop；guard 记录 active.json task_state=running（UserPromptSubmit/PreInvocation）或 finished（Stop/SessionStart）。② switch.py 新增 transcript_task_state/session_task_finished：Claude JSONL 看最后非 sidechain assistant stop_reason（end_turn=finished、tool_use 或 user tool_result=running），Codex rollout 看 event_msg task_started/task_complete，无 transcript 用 task_state。③ 阈值切换策略：PreInvocation 只记录不切换；UserPromptSubmit 若同 session 上一任务仍运行则顺延（auto_switch_deferred），否则切换并 block；Stop 任务结束时立即自动切换；watch-quota 仅在 session_task_finished 为真时切换，运行中写 context_waiting_for_task 等待，未知状态才沿用 auto_context_idle_seconds 兜底。④ 启动免弹窗：switch_session 在非 dry-run 启动前调用 prepare_agent_launch（codex 在 ~/.codex/config.toml 追加缺失的 [projects."<git根或cwd>"] trust_level="trusted"，已有段不覆盖；antigravity 将 cwd 加入 ~/.gemini/antigravity-cli/settings.json trustedWorkspaces）；DEFAULT_SWITCH 默认 codex 命令加 --dangerously-bypass-hook-trust -c check_for_update_on_startup=false，gemini 加 --skip-trust。已执行 brain hooks install 并重启 watcher 服务；65 项测试全过。
**Trade-offs accepted:** 自动信任项目与跳过 codex hooks 复核放宽了启动前安全确认（仅本地用户自己的目录/hooks，可用自定义 switch.commands 去掉 flag）；codex hooks.json 变更后手动启动 codex（不经 brain switch）可能仍弹一次 Hooks need review；transcript 解析依赖 Claude/Codex 现有 JSONL 记录格式，升级变化时退回 task_state 或空闲兜底；PreInvocation 不再触发阈值切换，Antigravity 若 Stop hook 未加载会等不到即时切换（watcher 仍按 task_state/空闲处理）；Stop hook 触发非包装器会话时旧会话仍保留（后续消息由 duplicate 逻辑阻止继续）。

## DR-018 — 简单任务路由到 Windows 桌面端 Gemini 任务模式，复杂任务保留在当前 Antigravity (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 希望在不额外购买 Gemini API 的前提下直接利用已登录的 Windows 桌面端 Gemini.exe 任务模式分担简单任务，复杂工程任务继续留在当前 Antigravity。已确认三项选项：A1 建 Skill 并写入全局决策、A2 默认新建任务等待完成并读回结果、A3 发送后自动恢复/最小化窗口。
**Decision:** 新增 hub skill gemini-desktop-task（skills/ops/gemini-desktop-task/，经 WSL2 + PowerShell UIA 零依赖封装），并作为默认分流规则：独立查询、摘要、翻译、短文案起草、查看 Gemini 已安排任务等简单非敏感任务走 gemini-desktop send --new --wait（新建任务、确认任务模式、粘贴发送、等待读回 JSON 并自动最小化窗口）；多文件代码读写、调试、构建/测试、渲染管线、受护栏工程任务或含凭据/隐私文件的任务一律留在当前 Antigravity；Gemini.exe 未运行、超时或 UIA 失效时自动回退 Antigravity。
**Trade-offs accepted:** 依赖 Windows 桌面端 Gemini.exe 已运行且已登录，发送与取回需短暂置顶窗口约 1 秒；受 Electron 更新影响 UIA 控件名可能变动（可用 inspect 子命令排查）；单次任务耗时取决于桌面端模型响应（实测约 35–46 秒）。

## DR-019 — 收紧 gemini-desktop-task 路由门槛：仅外包中长独立任务与非改仓代码草案（取代 DR-018 中极简问答分流） (2026-12-24)

**Status:** Accepted
**Context:** DR-018 实测后复盘：经 Antigravity 中转一句话问答需要 2 轮上下文重放，反而比 Antigravity 直接回答更费额度；同时桌面端 Gemini（默认 Neon，Carbon 锁定）位于 Windows 侧，不适合直接读写 WSL 仓库或跑测试，但适合分担非涉密、只出代码草案或联网排查的工作。
**Decision:** 在保留 DR-018 桌面端基础设施（gemini-desktop-task、默认模型 Neon、--new --wait --timeout 120、自动最小化）的基础上收紧路由口径：1) 走桌面端 Neon：中长独立联网调研/资料整合、长文案/长摘要翻译，以及非涉密且不直接改仓的代码交付物（独立脚本/单文件原型、脱敏报错联网排查、库选型/架构方案对比、测试用例清单、设计文档初稿，拿回本地审阅验证后落盘）及查看已安排任务；2) 直接由当前 Antigravity 回答：一句话极简问答（省掉中转开销）；3) 留在 Antigravity（或 brain switch 到 Claude/Codex）：所有直接读写本地仓库、多文件重构、迭代调试、构建/测试、渲染管线、受护栏 .context/ 与含凭据/隐私代码的任务。
**Trade-offs accepted:** 不再把一句话简单问题转给桌面端，Antigravity 会承担这部分极小开销但省下 2 轮长上下文中转；桌面端产出的代码仅为草案，仍需 Antigravity 审阅与本地验证；不同账号的配额池规则不同，消费端是否完全独立仍以实测 agy usage 为准。

## DR-020 — 会话切换首条指令直接附带简洁的下一步任务摘要 (2026-12-24)

**Status:** Accepted
**Context:** 项目维护者 反馈会话切换后的 prompt 只有全局规则/项目交接文件路径和‘继续未完成的任务’泛化说明，新会话需先读文件才知道下一步具体做什么，要求 prompt 直接带简单下一个 action 任务描述。
**Decision:** build_direct_instruction 在有项目 .context/PROJECT_STATE.md 时，除文件清单外附加简洁任务摘要：当前焦点（限 200 字）、前 3 条有意义的 Next actions（单条限 240 字，过滤 <!-- fill --> 占位与空/未设置项，超出注明其余见 PROJECT_STATE.md）、最近一次有意义的交接 Next 行动（从 Session log 逆序找，跳过通用 switch 默认句‘读取 PROJECT_STATE.md 与最近交接，继续未完成的任务’，限 320 字；若与已列 actions 重复则不重复）、已知阻塞（限 320 字）；所有摘要折叠空白、超长以 … 截断。build_switch_prompt 仍保留完整交接日志，build_resume_prompt 不变。同步 README/ARCHITECTURE 并新增测试覆盖摘要内容、占位过滤、通用 switch 句跳过、截断以及原地切换启动的新会话 prompt 实测。
**Trade-offs accepted:** prompt 比原来略长（仍控制在几百字摘要内），latest handoff Next 可能较长被截断需查 PROJECT_STATE.md 原文；Next actions 按文件静态内容读取，可能与最新 handoff 有出入，故两者都展示；过滤规则依赖固定占位/默认句文本，模板文案变更时需同步。
