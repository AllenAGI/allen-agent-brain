# ARCHITECTURE.md — allen-agent-brain

系统设计、模块边界与数据流。很少修改；修改是刻意行为。它描述已经决定的实现，不是愿望清单。

---

## 概览

`allen-agent-brain` 把两件事合进一个仓库，作为一台开发机上所有 coding agent 的共享大脑：

1. **Context 层**（借鉴 [linkspawn-create-context](https://github.com/LinkSpawnDev/linkspawn-create-context)）：根目录 `AGENTS.md` 是全局操作契约，`.context/` 存放全局架构（`ARCHITECTURE.md`）、全局只追加的决策日志（`DECISIONS.md`）和经验（`LESSONS.md`），以及仅记录 `allen-agent-brain` 仓库自身状态的 `PROJECT_STATE.md`。项目任务交接写在项目级 `.context/PROJECT_STATE.md`；缺项目交接时由 `EMPTY_STATE_TEMPLATE` 空模板兜底。`CLAUDE.md` 是 `@AGENTS.md` 薄别名。
2. **Skill 层**（借鉴 [skillgram](https://github.com/Xhuk/skillgram) 的 hub + links 模型）：仓库 `skills/` 是 brain 自有 skill 的唯一真实来源；其他项目拥有的 skill 通过本机注册表登记其唯一真实目录；`brain sync` 只创建/修复**符号链接**，把每个 skill 分发到每个已安装的 harness，从不复制内容、从不覆盖原生 skill。

两个层通过一个纯标准库 Python CLI（`bin/brain`）管理；所有数据都是 Markdown / JSON，任何 agent 都能直接读写。

## 目录结构

```
allen-agent-brain/
├── AGENTS.md                 # 全局契约（被各 harness 的全局指令文件软链接）
├── CLAUDE.md                 # @AGENTS.md 薄别名
├── README.md
├── bin/brain                 # CLI 入口（~/.local/bin/brain 软链接到此）
├── brain/                    # Python 包（stdlib only）
│   ├── paths.py              # HOME / brain root / 配置路径；导入时不捕获 HOME
│   ├── skills.py             # 扫描 hub、外部注册表、frontmatter、lint、new
│   ├── harnesses.py          # harness 路径表、链接状态机、sync、install
│   ├── context.py            # handoff / decision / lesson 追加与状态解析
│   ├── projects.py           # 项目级 scope：.context 模板、活跃项目注册表、目录向上解析
│   ├── quota.py              # quota-guard hook、watch-quota 守护、兜底交接、Claude-only failover、resume prompt
│   ├── switch.py             # 同/跨 agent 会话切换：上下文长度检测、聊天文字触发解析、handoff/任意 agent 启动
│   ├── hookcfg.py            # 向 ~/.claude/settings.json / ~/.codex/hooks.json 增减 quota hook；systemd unit
│   └── cli.py                # argparse 命令分发与人类/JSON 输出
├── skills/
│   └── meta/agent-brain/SKILL.md   # 随仓库分发的元 skill（教 agent 使用 brain）
├── .context/                 # 共享持久记忆
│   ├── README.md             # Context Cascade 与更新规则
│   ├── PROJECT_STATE.md      # 仅 allen-agent-brain 仓库自身状态/交接（精简；不是项目交接）
│   ├── ARCHITECTURE.md       # 本文件
│   ├── DECISIONS.md          # 只追加的决策日志（DR-NNN）
│   └── LESSONS.md            # 只追加的教训日志
├── docs/SKILL-CONTRACT.md    # skill 规范（lint --contract 检查的对象）
└── tests/test_brain.py       # unittest，无第三方依赖
```

运行时机器本地状态（不进 git）：

| 路径 | 内容 |
| --- | --- |
| `~/.agents/brain` | 指向本仓库根目录的符号链接（稳定别名；文档引用它） |
| `~/.config/agent-brain/sources.json` | 外部 skill 注册表 `{"schema":1,"external":{"<name>":"<abs path>"}}` |
| `~/.config/agent-brain/projects.json` | 活跃项目注册表 `{"schema":1,"projects":[{"name","path","added_at"}]}`（机器本地，不进 git） |
| `~/.config/agent-brain/config.json` | 可选：`quota` 阈值/命令、`failover` 配置（机器本地；缺省值在 `brain/quota.py` 的 `DEFAULT_QUOTA`） |
| `~/.local/state/agent-brain/active.json` | 最近一次 `quota-guard` hook 记录的活跃 agent/cwd/project/session/updated_at；经 `brain agent-run` 启动时还含 `terminal_token` / `agent_pid` |
| `~/.local/state/agent-brain/watch.json` | watcher 去重状态 `last_trigger`（同一 session 只触发一次） |
| `~/.local/state/agent-brain/preinv.json` | Antigravity `PreInvocation` 告警注入去重状态（conversation → 已注入级别） |
| `~/.local/state/agent-brain/switch.json` | 自动上下文切换去重状态（`auto_switched[agent\|project\|session]`） |
| `~/.local/state/agent-brain/terminal/` | `brain agent-run` 当前终端包装器的运行登记（token → 当前子进程 pid/wrapper pid/agent/cwd） |
| `~/.local/state/agent-brain/relaunch/` | 同终端切换的待执行重启请求（token → 新 agent/命令/cwd/instruction） |
| `~/.local/state/agent-brain/switch/` | 会话切换的 `prompt-*.md`、`launch-*.sh`、`switch-*.log` |
| `~/.local/state/agent-brain/{guard,watch}.log`、`failover/claude-*.log` | 警告、自动触发与 failover 子进程日志 |
| `~/.gemini/config/hooks.json` | Antigravity 全局 hooks（含命名 hook `agent-brain-quota-guard`，由 `brain hooks install --agent antigravity` 管理） |
| `~/.config/systemd/user/agent-brain-quota-watch.service` | `brain quota-service` 管理的用户服务，运行 `brain watch-quota --loop` |
| `~/.local/bin/brain` | 指向 `bin/brain` 的符号链接（若 `~/.local/bin` 存在） |

项目级文件（仅在执行过 `brain init` 的项目里；不放进全局仓库）：

```
<project>/
├── AGENTS.md                  # 项目补充；指向全局契约；不覆盖已有文件
├── CLAUDE.md                  # @AGENTS.md 薄别名；不覆盖已有文件
└── .context/
    ├── PROJECT_STATE.md       # 项目交接状态（brain handoff --project .）
    ├── PLAN.md                # 多步骤计划/待确认/已完成 checkbox（brain init 生成）
    ├── DECISIONS.md           # 项目决策（brain decision --scope project）
    ├── LESSONS.md             # 项目教训（brain lesson --scope project）
    └── README.md              # 项目级 load order 说明
```

## Stack 与约束

- **Python 3.9+ 标准库**，零第三方依赖、零网络调用。
- 所有持久数据是纯 Markdown / JSON。
- 分发机制是 POSIX 符号链接；Windows 上降级为目录 junction（`mklink /J`）；不在本仓库范围内的 Windows 原生 harness 不保证。
- 没有 daemon、没有 MCP server、没有 embedding/搜索引擎、没有 LLM 调用。

## 模块边界

依赖方向（单向，无环）：

```
bin/brain → brain/cli.py → brain/harnesses.py → brain/skills.py → brain/paths.py
                         ↘ brain/context.py  → brain/paths.py
                         ↘ brain/projects.py → brain/context.py, brain/paths.py
```

- `paths.py` 只负责路径解析；`HOME` 与 `AGENT_BRAIN_HOME` 在调用时读取，导入时绝不固化。
- `skills.py` 不认识 harness；只管 skill 目录、注册表、frontmatter 解析、契约 lint。
- `harnesses.py` 拥有唯一的 harness 路径表与所有链接操作；不解析 Markdown。
- `context.py` 只操作某个根目录的 `.context/` 的追加和解析（全局 brain 仓库和项目目录共用同一套函数），不碰链接。
- `projects.py` 负责项目级 scope：生成项目模板、维护 `~/.config/agent-brain/projects.json`、从目录向上找 `.context/PROJECT_STATE.md`；不直接写 harness 链接。
- `quota.py` 读取 `ai-capacity --json` 额度数据、实现 `quota-guard` 判定与提示文本、`watch-quota` 状态机、兜底 handoff 和仅允许目标 `claude` 的 failover 子进程；`quota-guard` 与 `watch-quota` 在入口处延迟 import `switch.py`，把聊天文字触发、上下文过长切换接到 guard/watcher；不直接改 harness 配置。
- `switch.py` 负责同/跨 agent 会话切换：解析聊天文字触发（`切换会话`/`切到 codex`/`/switch claude` 等）、从 payload/transcript 提取上下文 token 数、解析 transcript/`task_state` 判断当前任务是否结束（`transcript_task_state` / `session_task_finished`）、计算阈值与 per-session 去重、追加切换 handoff、构建通用续跑提示、启动前准备目标 agent 的免信任/免更新配置（`prepare_agent_launch`：codex 写 `~/.codex/config.toml` 的 `[projects."<root>"] trust_level="trusted"`，antigravity 写 `~/.gemini/antigravity-cli/settings.json` 的 `trustedWorkspaces`）、启动同 agent 或任意目标 agent（`brain agent-run` 终端包装器内的会话写 `relaunch/<token>.json` 并在当前终端原地重启；其余 claude 复用 failover 路由，codex/antigravity/gemini/qwen 走可见 Windows Terminal 交互命令）、`agent-run` 主循环；不解析额度窗口。
- `hookcfg.py` 只管理 harness hook 配置：`~/.claude/settings.json`、`~/.codex/hooks.json`（`UserPromptSubmit` + `Stop`，保留已有条目、写备份、幂等）和 `~/.gemini/config/hooks.json`（命名 hook `agent-brain-quota-guard` 的 `PreInvocation` + `Stop` 条目）以及 systemd 用户 unit；不解析额度。
- `cli.py` 只做参数解析、组合调用与渲染；不直接写业务文件。

## Harness 路径表

`brain/harnesses.py` 的 `HARNESSES` 是唯一登记处：

| id | 名称 | 判定已安装 | 全局指令文件（→ `AGENTS.md`） | skills 链接目录 |
| --- | --- | --- | --- | --- |
| `claude` | Claude Code | `~/.claude/` 存在 | `~/.claude/CLAUDE.md` | `~/.claude/skills` |
| `codex` | Codex | `~/.codex/` 存在 | `~/.codex/AGENTS.md` | `~/.codex/skills` |
| `antigravity` | Antigravity | `~/.gemini/config/` 存在 | `~/.gemini/config/AGENTS.md` | `~/.gemini/config/skills` |
| `gemini` | Gemini CLI | `~/.gemini/` 存在 | `~/.gemini/GEMINI.md` | 无（直接发现 `~/.agents/skills`） |
| `qwen` | Qwen Code | `~/.qwen/` 存在 | `~/.qwen/QWEN.md` | `~/.qwen/skills` |
| `agents` | Cross-tool hub | `~/.agents/` 存在 | 无 | `~/.agents/skills` |

`gemini` 不单独建 skills 目录：`gemini skills list` 直接发现 `~/.agents/skills`，所以 `agents` 目标就是它的技能来源。Antigravity 同时通过 `~/.gemini/config/skills.json` 声明 `~/.agents/skills` 并扫描 `~/.gemini/config/skills`。

## 数据流

### `brain install`

1. `ensure_brain_link`：维护 `~/.agents/brain` → 仓库根的符号链接（已存在普通目录/文件则 collision，保留）。
2. `install_instructions`：对每个已安装且声明了全局指令文件的 harness，把该路径做成指向 `~/.agents/brain/AGENTS.md` 的符号链接。
   - 目标是缺失 → 创建；是自己的死链/错链 → 重建；是普通文件或不受管软链接 → **保留并报 collision**。
3. `sync_skills`：见下。
4. `ensure_cli_link`（默认开启，可 `--no-cli-link`）：若 `~/.local/bin` 存在，建立/修复 `brain` 链接；已有普通文件保留并报 collision。

### `brain sync`（skill 分发）

1. `collect_skills`：
   - hub：扫描 `skills/<name>/SKILL.md` 或 `skills/<category>/<name>/SKILL.md`（跳过 `.`/`_` 开头目录）。
   - external：读取 `~/.config/agent-brain/sources.json`，每个目录必须有 `SKILL.md`；缺失记入 issues。
   - 同名冲突：保留先出现的（hub 优先），记录 conflicts，并使 `ok=false`。
2. 对每个有 skills 目录且已安装的 harness，对每个 skill 路径 `<skills_dir>/<name>`：
   - 与 canonical 路径完全相同（外部源恰好就在该 harness 内）→ 视为 ok，不自链；
   - `missing` → 创建目录符号链接；
   - `dead` / `mispointed` 且**属于受管根**（`<brain>/skills` 或任一已注册外部目录，含其子路径；或 symlink 的真实解析结果落在受管根内）→ 删除并重建；
   - 其他死链/错链（指向不受管目标）→ 保留并报 collision；
   - `native`（真实目录/文件）→ **绝不覆盖**，报 collision；
   - `ok` → 计数通过。
3. 清理：只删除 skill 名已不在期望集合中、已断、且属于受管根的符号链接；**不删除任何真实目录或仍存活的非受管链接**。
4. 输出每个 harness 的 `ok / created / updated / removed / collisions`；有 collision 或冲突则 `ok=false`、退出码 1。

### `brain status` / `brain doctor`

只读。`status` 汇总：state 摘要、hub/external skill 计数、每个 harness 的 instructions 状态与 skills 链接状态、drift 计数；有任何漂移/冲突/注册表问题则退出码 1。`doctor` 额外检查仓库必需文件、对 hub skill 执行 `contract=True` 的完整 lint（必须零错误），并将外部 skill 的 lint 发现列入报告。

### Context 命令

- 默认 scope 是全局 brain 仓库（`~/.agents/brain/.context/`）。
- **项目级 scope**（两层结构）：
  - `brain init [path] [--name NAME]`：在项目里创建轻量 `.context/`（`PROJECT_STATE.md` / `PLAN.md` / `DECISIONS.md` / `LESSONS.md` / `README.md`）和项目 `AGENTS.md`、`CLAUDE.md`；**已有文件一律保留不覆盖**；并登记到 `~/.config/agent-brain/projects.json`。拒绝把全局 brain 仓库本身当项目初始化。
  - `resolve_project(start)`：从 start（默认 cwd）向上查找最近含 `.context/PROJECT_STATE.md` 的目录；找不到时报错并提示 `brain init`；支持在项目子目录里执行。
  - `brain handoff --project [DIR]`：写项目级 `PROJECT_STATE.md`；`--project` 省略 DIR 用 cwd；不带 `--project` 仍写全局。
  - `brain decision/lesson --scope project [--project DIR]`：写项目级日志；`--project` 隐含 project scope；`--scope global --project` 报错；不带 scope 仍写全局。
  - `brain state --project [DIR]`：读项目级状态；全局 `brain state` 额外列出活跃项目索引与摘要。
  - `brain projects [--forget PATH]`：列出活跃项目（状态、过期天数、焦点、下一步）或从注册表移除。
  - `brain status` / `doctor`：把注册表中缺失目录/缺失 `PROJECT_STATE.md` 的项目列入 `projects.issues` 并使 `ok=false`。
- **追加规则**（全局与项目共用 `context.py`）：
  - `record_handoff(...)`：更新根目录 `.context/PROJECT_STATE.md` 的 `**Last updated:**`（以及可选 `**Current focus:**`），并在 `## Session log` 末尾追加 `### <date> · <agent>` 块；文件缺失时以 `EMPTY_STATE_TEMPLATE` 空模板兜底初始化。
  - `EMPTY_STATE_TEMPLATE` / `empty_state_text()`：没有项目级 `.context/PROJECT_STATE.md` 时的空模板兜底内容（`Current focus` 未设置、空 Next actions、Blockers None），不把全局 `PROJECT_STATE.md` 当项目交接。
  - `append_decision(...)`：扫描根目录 `.context/DECISIONS.md` 中已有 `DR-NNN` 取最大编号 + 1（每个作用域独立编号），追加标准格式条目。
  - `append_lesson(...)`：在根目录 `.context/LESSONS.md` 末尾追加 `## [<date>] <title>` 块。
  - `summarize_state(root)`：解析某个根目录的 `PROJECT_STATE.md` 摘要 + 决策/lesson 索引（只解析代码围栏外的标题，避免模板示例被误当条目）。

### 额度自动交接与 Claude-only 接力

数据源是外部额度工具 `ai-capacity --json`：`extract_remaining(data, agent)` 从 claude 的窗口、codex 的**当前 active 账号**（`limit_reached` 即 0）、antigravity 的 groups 中取最小 `remaining_percent`；无额度接口的 agent（gemini/qwen 等）返回 `None`。

1. **hook 侧 `quota-guard`**（Claude Code / Codex 的 `UserPromptSubmit` + `Stop`、Antigravity 的 `PreInvocation` + `Stop`，由 `brain hooks install` 追加；`UserPromptSubmit`/`PreInvocation` 写 `task_state=running`，`Stop`/`SessionStart` 写 `finished`）：
   - 从 stdin 读 hook JSON，用 `/proc` 祖先链检测 `origin`（按精确进程特征判断 extensionHost/ptyHost/server-main.js/shellIntegration/wslServer/code-server；不把位于 `.vscode-server/extensions/...` 下的 agent 原生二进制本身误判为 VS Code，否则 `terminal`），记录 `active.json`（agent、cwd、解析出的项目根、session/conversation、origin、时间；若环境里有有效的 `AGENT_BRAIN_TERMINAL_TOKEN`/`terminal/<token>.json` 还记录 `terminal_token` 与 `agent_pid`）；
   - 调 `ai-capacity --json`（用 60s 缓存，不阻塞 prompt）；默认 `warn_below=0` / `critical_below=0` 表示**关闭提前提示**（让 agent 跑满额度）；设为正数且 `≤ critical_below` / `≤ warn_below` 时输出**非停止信号**的进度提示（继续任务，不要求提前 handoff/停止）：
     - Claude/Codex：输出 `{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"..."}}`；
     - Antigravity：按 `PreInvocation` 严格 schema 输出 `{"injectSteps":[{"systemMessage":{"systemMessage":"..."}}],"terminationBehavior":""}`（无告警时也输出空 `injectSteps` 保持合法）；同一 conversation 同一告警级别只注入一次（去重状态 `preinv.json`），跨级（warn→critical）再注入，恢复健康后清除记录；
   - 提示 agent 收尾并执行带 `--blocker "额度剩余 X%"` 的 `brain handoff`（有项目级 `.context` 用 `--project`，否则全局）。
2. **守护进程侧 `watch-quota`**（`brain quota-service` 安装的 systemd user service，`--loop` 默认每 30 秒）：
   - 读 `active.json`；超过 `active_max_age_seconds` 视为空闲；只处理活跃 session 对应的 agent；
   - 用 `--force` 取最新额度；剩余 > `exhausted_below`（默认 0，即只在真正耗尽时触发；`limit_reached` 视为 0）则健康，并在额度恢复后清除 `last_trigger`；同一 `agent|project|session` 只触发一次；
   - 触发时：向项目级（或全局）`PROJECT_STATE.md` 追加 `(auto)` 兜底交接（`did` 写明耗尽 agent/剩余/项目，`blocker=quota exhausted`）；
   - **failover 仅允许 `target == "claude"` 且源 agent != `claude`**：先查 Claude 自身剩余是否 ≥ `min_target_remaining`（默认 5），否则跳过并记录原因；通过后 `build_resume_prompt()` 生成包含全局+项目状态/Next actions 的续跑提示。`failover.mode` 默认 `auto`：按 `active.json` 的 `origin` 路由 —— `origin=vscode` 时先用 `vscode_focus_command`（默认 PowerShell Win32 EnumWindows/SetForegroundWindow 脚本 `focus-*.ps1`）按项目目录名聚焦**原来的 VS Code 窗口**（不调用 `code -r`、不新开窗口；找不到原窗口则 failed 并保留 prompt），再运行 `vscode_uri_command` 派发 `vscode_uri_template`（默认 `vscode://allen-local.agent-brain-failover/open?prompt={prompt}&nonce={nonce}`）；`prompt` 是由 `build_direct_instruction` 生成的短指令：先列全局 `AGENTS.md` / 全局 `DECISIONS.md` / 全局 `LESSONS.md`（全局契约/跨项目规则始终生效），再直接指向项目自己的 `.context/PROJECT_STATE.md`、PLAN/DECISIONS/LESSONS（有项目时不再指向全局 `PROJECT_STATE.md`，也不指向状态目录 `prompt-*.md`），并附带简洁任务摘要（当前焦点、前 3 条去占位/截断的 Next actions、最近一次非模板 handoff 的 Next 行动、已知阻塞）；没有项目 `.context` 时使用空模板兜底。仓库自带 helper 扩展 `contrib/vscode/agent-brain-failover/` 收到 URI 后调用官方 `claude-vscode.sidebar.open({prompt})` 在**右侧 Secondary Side Bar** 新开侧边栏会话；等 webview 加载后重新调用 `claudeVSCodeSidebarSecondary.focus`（回退 `claudeVSCodeSidebar.focus`）确保侧栏/输入框聚焦，再写 `vscode-ready/<nonce>.json`；watcher 等 ready（`vscode_ready_timeout_seconds`，默认 10s）后运行 `vscode_submit_command`（PowerShell 聚焦同一窗口并 SendKeys Ctrl+Enter）自动发送。完整提示仍写入 `failover/prompt-*.md` 作为日志/排障备份，各步 rc 写入日志 `vscode-*.log`；helper 扩展安装/升级后已打开的窗口需 Reload Window 一次。`origin=terminal` 时把完整提示写进 `prompt-*.md`，生成 `launch-*.sh`（`cd` 到项目后 `exec <claude command>`），再用 `terminal_command`（默认 `wt.exe -w -1 new-tab wsl.exe -d <distro> -- bash <script>`）弹出一个可见的 Windows Terminal 交互式 Claude 会话，日志写入 `terminal-*.log`。也可显式 `mode=terminal` / `mode=vscode` / `mode=background`；`background` 走 `background_command`（默认 `claude -p --permission-mode acceptEdits {prompt}`）后台运行，stdout/stderr 写入 `failover/claude-*.log`。Claude 自身耗尽只写兜底交接、不启动任何其他 agent；`target != claude` 一律跳过。
3. **`resume-prompt`**：可单独生成上述续跑提示供人工/其他脚本使用。

### 会话切换（同 agent / 任意 agent / 文字触发 / 自动上下文长度）

- **手动 CLI**：`brain switch [target] [--to AGENT] [--from AGENT] [--project DIR] [--cwd DIR] [--did ... --next ... --blocker ... --focus ...] [--dry-run]`。默认目标为 `active.json` 的当前 agent；目标可为 `claude`、`codex`、`antigravity`、`gemini`、`qwen`。流程：解析来源/项目/工作目录 → 追加 `(switch)` handoff（项目级优先；brain 仓库自身写全局；无项目 `.context` 时不写全局、记录 fallback）→ `build_switch_prompt` 生成提示（全局契约/跨项目规则 + 项目状态文件/Next actions/最近交接/旧 transcript 路径；无项目时为空模板兜底）→ 启动新会话。`--dry-run` 不写文件不启动。
- **聊天文字触发**：`quota-guard` 从 hook payload 取 `prompt`（Claude/Codex `UserPromptSubmit` 及支持 prompt 字段的 `PreInvocation`），用 `switch.parse_switch_trigger` 匹配整句触发命令（`切换会话`、`切换会话继续任务`、`切到 <agent>`、`/switch <agent>`、`switch to <agent>` 等；普通句子不触发）。命中后直接调用 `switch_session`，Claude/Codex 输出 `{"decision":"block","reason":"已切换到..."}` block 旧 prompt；Antigravity 输出严格 `injectSteps` 提示。
- **自动上下文长度**：`quota-guard` 从 payload 或 `transcript_path` 读取最新 usage（Claude JSONL：`input_tokens + cache_creation_input_tokens + cache_read_input_tokens`），写入 `active.json.context_tokens`；`switch.context_threshold` 为 `context_switch_tokens`（>0 时）或 `context_window_tokens * context_switch_percent / 100`；默认 `context_switch_tokens=600,000`（设为 0 时回退 1M × 80% = 800k）。超过阈值时：
  - `quota-guard`（UserPromptSubmit）按 `agent|project|session` 在 `switch.json` 先占位，切换同 agent 新会话并把当前未处理 prompt 带入续跑提示，再 block 旧 prompt；同一 session 后续 prompt 直接提示已切换并 block；
  - 触发前检查任务是否结束：`UserPromptSubmit` 上一任务仍运行则顺延、`PreInvocation` 只记录不切换；`Stop`（任务结束）或已结束会话的 `UserPromptSubmit` 才自动切换；`watch-quota` 仅在 `session_task_finished` 为真时切换，运行中写 `context_waiting_for_task` 等待，无法判断任务状态时沿用 transcript 空闲 `auto_context_idle_seconds`（默认 5s）兜底；
  - 启动失败会释放占位；成功占位保留；`switch.auto=false` 或 `switch.enabled=false` 时不做自动上下文切换（手动 CLI/聊天文字仍可用）。
- **启动路由**：若 `active.json`/hook 环境带有效 `terminal_token` 且 `terminal/<token>.json` 指向存活子进程，优先**同终端原地切换**：按 `switch.commands[target]` 生成新会话命令、写 `relaunch/<token>.json`，安排旧 agent 进程在 hook 返回后收到 `SIGTERM`；`brain agent-run` 包装器等待旧进程退出后在同一终端按请求命令重新启动（Claude 的 hook 输出 `{"continue":false,"stopReason":"..."}` 停止旧 prompt；其他 agent 输出 block 后由包装器重启），不弹新窗口、不进 VS Code。没有终端包装器时沿用原路由：目标 `claude` 走 `launch_claude_failover`（`origin=vscode` 原 VS Code 窗口右侧栏 helper 自动发送；`origin=terminal` 可见 Windows Terminal 交互 `claude`）；目标其他 agent 走 `switch.commands[target]`（默认 `codex {prompt}`、`agy -i {prompt}`、`gemini -i {prompt}`、`qwen -i {prompt}`）经 `wt.exe` 可见交互终端启动。所有新会话的首条指令由 `build_direct_instruction` 生成：全局 `AGENTS.md` / `DECISIONS.md` / `LESSONS.md` 始终在前，随后是项目 `.context` 交接文件（无项目时为空模板兜底），并附带当前焦点/前 3 条 Next actions/最近一次有意义 handoff 的 Next 行动/已知阻塞等简洁任务摘要（过滤 `<!-- fill -->` 等占位与通用 switch 默认句，过长截断），不再让新会话从状态目录读取交接提示；完整续跑提示仍写 `switch/prompt-*.md` 作为日志/排障备份，脚本/日志同目录。

## Skill 契约（lint）

`docs/SKILL-CONTRACT.md` 为规范；`brain/skills.py:lint_skill` 实现：

- **errors**：缺 frontmatter / `name` 或 `description`；`description` > 140 字符或为占位符；行首 `TODO`/`TBD` 或整格占位符；疑似真实凭据；`--contract` 时：`name` 非 kebab-case / 与目录名不一致、`description` < 20 字符、五段必需区（Activation Contract / Hard Rules / Decision Gates / Execution Steps / Output Contract）缺失或为空。
- **warnings**：名称不匹配/非 kebab-case（未开 `--contract` 时）；含绝对本地路径；正文非空行 > 400；提到 `references/` 但目录不存在。
- `--strict` 把 warning 也当作失败。

`brain new <name> --category <cat> --description ...` 生成带占位符的 skill 骨架；填完并通过 `brain lint <name> --contract --strict` 后才能 `brain sync`。

## 已知边界

- 只覆盖 WSL / Linux 上的 harness 用户目录；Windows 原生 agent 目录（`C:\Users\...`）尚未纳入。
- 项目级文件需要手动 `brain init`；未初始化的项目仍自动继承全局准则与 skills，但不会自动创建 `.context/`（不会在用户项目里擅自写文件）。
- 活跃项目注册表是机器本地配置：项目目录移动/删除后需 `brain projects --forget <path>`，否则 `brain status` 会报 project issue。
- 项目级 `DECISIONS.md` / `LESSONS.md` 与全局各自独立编号（都从 DR-001 / 同日 lesson 开始）；全局与项目级之间没有自动同步/合并。
- 会话切换（`switch.py`）的自动上下文检测依赖 hook payload/transcript 暴露 token usage（Claude JSONL 已支持；其他 agent 视其 payload/transcript 而定），不支持时可用聊天文字/`brain switch` 手动触发；经 `brain agent-run` 包装器启动的终端会话在当前终端原地重启，未走包装器的终端会话/非 Claude 目标回退可见 Windows Terminal 窗口或 VS Code 侧栏（不伪装为 VS Code 扩展面板）。
- 额度自动交接依赖 agent-capacity 的 `ai-capacity --json` 数据与 Claude Code/Codex 的 `UserPromptSubmit`、Antigravity 的 `PreInvocation` hook；Gemini CLI/Qwen 暂无额度接口未接入预警（`quota-guard` 逻辑支持读取 antigravity 额度，也可手动调用）。Antigravity 已在会话开始时加载的 hook 配置可能不会热更新，安装新 hook 后需要新会话/重启 Antigravity 才会调用。自动接力只允许目标 Claude，默认 `mode=auto`：`origin=vscode` 先聚焦原 VS Code 窗口（按项目目录名匹配标题，不新开窗口），再经 `vscode://allen-local.agent-brain-failover/open?...` → helper 扩展调用 `claude-vscode.sidebar.open({prompt})` 在右侧 Secondary Side Bar 新会话预填，ready 后用 PowerShell 向同一窗口前台发送 Ctrl+Enter 自动提交（依赖 helper 扩展 `allen-local.agent-brain-failover` 已安装且窗口已加载；未 ready 则记录 failed 而不会另开新窗口），`origin=terminal` 用 Windows Terminal 弹可见交互窗口；`origin` 来自 hook 进程的 `/proc` 祖先链；也可显式切 `terminal`/`vscode`/`background`。
- 依赖各 harness 当前的全局指令与 skills 目录约定；若某工具改了路径，只需改 `harnesses.py` 的 `HARNESSES` 表并重跑 `install`。
- 符号链接语义：WSL 创建的链接对 Linux 侧 harness 可见；若 harness 在 Windows 侧运行，WSL 路径可能不可见。
- 不做自动迁移：现有 `~/.claude/skills` 等目录里的真实 skill 目录保持原位，需要 `brain register` 登记为 external 后才会同步到其他 harness。
