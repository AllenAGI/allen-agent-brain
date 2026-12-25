# allen-agent-brain

**给同一台开发机上所有 coding agent 共用的一个大脑：同一套准则、同一份决策记录、同一份交接状态、同一套 Skills。**

本仓库把两个开源项目的思路合成一个可直接运行的实现：

- [**linkspawn-create-context**](https://github.com/LinkSpawnDev/linkspawn-create-context)：`AGENTS.md` 操作契约 + `.context/` 持久记忆（`PROJECT_STATE` 交接状态、`ARCHITECTURE`、只追加的 `DECISIONS` 与 `LESSONS`）。
- [**skillgram**](https://github.com/Xhuk/skillgram)：skill 的单一真实来源 + 链接式分发（绝不复制、不覆盖原生、契约 lint 把关）。

最后落地成：一个仓库 + 一个零依赖的 `brain` CLI + 每个 agent harness 里的软链接。

## 为什么

同一台开发机上可能同时用 **Claude Code、Codex、Antigravity、Gemini CLI、Qwen Code**。每个 agent 会话都是冷启动：

- 准则要重新说一遍，决策被反复推翻，上个 agent 做到哪了下一个不知道；
- 20 个 skill 散落在 `~/.agents/skills`、`~/.claude/skills`、`~/.codex/skills`、`~/.gemini/config/skills`、`~/.qwen/skills`，Claude 看得到 20 个，Codex 只有 7 个，Antigravity 只有 6 个；
- 复制一份到另一个 harness？马上出现两份内容、两个版本，也就是 drift。

`allen-agent-brain` 的做法：

1. 把全局契约写成根 `AGENTS.md`（跨工具标准），把共享记忆写成 `.context/` 下的纯 Markdown；
2. `brain install` 把每个 harness 的**全局指令文件**和 `~/.agents/brain` 软链接到本仓库 → 任何项目里的任何 agent 会话都自动读到同一份全局契约与跨项目规则；项目任务交接读该项目自己的 `.context/PROJECT_STATE.md`；
3. 每个 skill 只保留一个真实目录（仓库 `skills/` 或注册的外部目录），`brain sync` 只建符号链接 → 所有 harness 看到同一个 skill 集合，不复制、不漂移。

## 两个参考的映射

| 能力 | 来自 | 本仓库实现 |
| --- | --- | --- |
| 准则 / 操作契约 | linkspawn-create-context | `AGENTS.md` + `CLAUDE.md`（`@AGENTS.md` 别名） |
| 交接状态 | linkspawn-create-context | 项目级 `.context/PROJECT_STATE.md` + `brain handoff` / `brain state`；全局 `PROJECT_STATE.md` 只记 brain 仓库自身，缺项目交接用空模板兜底 |
| 决策日志（append-only） | linkspawn-create-context | `.context/DECISIONS.md` + `brain decision` |
| 教训日志（append-only） | linkspawn-create-context | `.context/LESSONS.md` + `brain lesson` |
| Skill 单一真实来源 | skillgram | 仓库 `skills/` hub + 机器本地外部注册表 `sources.json` |
| 链接式分发 | skillgram | `brain sync` / `brain install`（POSIX symlink；Windows junction 回退） |
| 契约与 lint 关卡 | skillgram | `docs/SKILL-CONTRACT.md` + `brain lint --contract --strict` |
| 冲突不覆盖 | skillgram | 原生目录/普通文件保留并报告 collision，只修复受管死链 |
| 新 skill 脚手架 | skillgram | `brain new <name> --category <cat> --description "..."` |

## 架构

```text
                        ~/.agents/brain  ──symlink──▶  allen-agent-brain/ (git repo)
                                                     ├── AGENTS.md          ← 全局准则（唯一来源）
                                                     ├── CLAUDE.md          ← @AGENTS.md 薄别名
                                                     ├── .context/          ← 交接状态 / 架构 / 决策 / 教训
                                                     │   ├── PROJECT_STATE.md
                                                     │   ├── ARCHITECTURE.md
                                                     │   ├── DECISIONS.md   (append-only)
                                                     │   └── LESSONS.md     (append-only)
                                                     ├── skills/            ← hub skills（唯一真实来源）
                                                     │   └── meta/agent-brain/SKILL.md
                                                     └── bin/brain + brain/ ← 零依赖 Python CLI

harness 全局指令链接:                          harness skills 目录:
  ~/.claude/CLAUDE.md      ──▶ ~/.agents/brain/AGENTS.md      ~/.claude/skills/<skill>       ──▶ 唯一真实目录
  ~/.codex/AGENTS.md       ──▶ ~/.agents/brain/AGENTS.md      ~/.codex/skills/<skill>        ──▶ 唯一真实目录
  ~/.gemini/config/AGENTS.md ─▶ ~/.agents/brain/AGENTS.md     ~/.gemini/config/skills/<skill>──▶ 唯一真实目录
  ~/.gemini/GEMINI.md      ──▶ ~/.agents/brain/AGENTS.md      ~/.agents/skills/<skill>       ──▶ 唯一真实目录（Gemini 直接发现）
  ~/.qwen/QWEN.md          ──▶ ~/.agents/brain/AGENTS.md      ~/.qwen/skills/<skill>         ──▶ 唯一真实目录
```

外部 skill 的唯一真实目录不搬进仓库，只登记到 `~/.config/agent-brain/sources.json`（机器本地、不进 git），然后同样被链接进每个 harness。

**两层结构（推荐）**：全局 brain 放跨项目共享的准则、决策、教训、skills，以及 `allen-agent-brain` 仓库自身的 `PROJECT_STATE.md`；每个活跃项目用 `brain init` 生成一份很轻的项目级文件，只放该项目自己的交接状态以及项目专属的决策/教训：

```text
~/.agents/brain/                 全局：AGENTS.md、跨项目 DECISIONS/LESSONS、skill hub
<project>/                       项目：仅当需要项目独立上下文时由 brain init 生成
  AGENTS.md                      ← 项目特有规则 + 指向全局契约（已存在则不覆盖）
  CLAUDE.md                      ← @AGENTS.md 薄别名（已存在则不覆盖）
  .context/PROJECT_STATE.md      ← 本项目交接状态（brain handoff --project .）
  .context/PLAN.md               ← 多步骤计划/待确认/已完成 checkbox（brain init 自动生成）
  .context/DECISIONS.md          ← 项目决策（brain decision --scope project）
  .context/LESSONS.md            ← 项目教训（brain lesson --scope project）
  .context/README.md
```

活跃项目登记在 `~/.config/agent-brain/projects.json`（机器本地配置）；`brain state` / `brain status` 会列出它们的状态、过期天数、焦点与下一步。

## 支持的 Harness

| id | 工具 | 已安装判定 | 全局指令文件 | skills 链接目录 |
| --- | --- | --- | --- | --- |
| `claude` | Claude Code | `~/.claude/` | `~/.claude/CLAUDE.md` | `~/.claude/skills/` |
| `codex` | Codex | `~/.codex/` | `~/.codex/AGENTS.md` | `~/.codex/skills/` |
| `antigravity` | Antigravity | `~/.gemini/config/` | `~/.gemini/config/AGENTS.md` | `~/.gemini/config/skills/` |
| `gemini` | Gemini CLI | `~/.gemini/` | `~/.gemini/GEMINI.md` | 无（直接发现 `~/.agents/skills`） |
| `qwen` | Qwen Code | `~/.qwen/` | `~/.qwen/QWEN.md` | `~/.qwen/skills/` |
| `agents` | Cross-tool hub | `~/.agents/` | 无 | `~/.agents/skills/` |

> 路径表只写在 `brain/harnesses.py` 的 `HARNESSES` 一处。工具换了约定就改表并重跑 `brain install`。只覆盖 WSL/Linux 侧 harness；Windows 原生 agent 目录不在当前范围内。

## 快速开始

```bash
cd /path/to/allen-agent-brain

./bin/brain install --dry-run      # 预演：会建哪些链接、有哪些 collision
./bin/brain install                # 建 ~/.agents/brain、~/.local/bin/brain、全局指令与 skill 链接
./bin/brain status                 # 查看 drift；退出码 0=健康，1=有漂移

# 把现有散落的 skill 目录登记为外部来源（只登记，不移动、不复制）
./bin/brain register example-skill ~/.agents/skills/example-skill
./bin/brain register another-skill ~/.claude/skills/another-skill
# ...
./bin/brain sync --dry-run         # 看会补哪些链接
./bin/brain sync
./bin/brain status
```

安装后可以直接用 `brain`（如果 `~/.local/bin` 在 `PATH` 中），或始终用 `./bin/brain`。

## 项目级使用（两层结构，推荐）

每个活跃项目做一次 `brain init` 即可（幂等、不覆盖已有 `AGENTS.md` / `CLAUDE.md` / `.context` 文件）：

```bash
cd /path/to/my-project
brain init                         # 建轻量 .context/ + 项目 AGENTS.md/CLAUDE.md，并登记为活跃项目
brain state --project .            # 看项目自己的交接状态
brain projects                     # 列出所有活跃项目及状态
```

会话中/结束时把**项目专属**内容写进项目，把**跨项目**内容写进全局：

```bash
# 项目专属
brain handoff --project . --agent codex --did "做了什么" --next "下一步" --focus "本项目焦点"
brain decision --scope project "项目决策标题" --context "..." --decision "..." --tradeoffs "..."
brain lesson --scope project "项目教训" --mistake "..." --rule "..." --context "..."

# 跨项目（不写 --project / --scope project）
brain handoff --agent codex --did "..." --next "..."
brain decision "跨项目决策" ...
brain lesson "跨项目教训" ...
```

- `.context/` 解析：`--scope project` 或 `--project` 不给路径时从当前目录向上找最近的 `.context/PROJECT_STATE.md`；在项目子目录里也能用。
- 项目迁移/删除后：`brain projects --forget <path>` 从活跃清单移除（它不会删除项目文件）。
- 没有 `brain init` 的项目照常继承全局准则/技能，不需要任何项目文件。
- 全局 `brain state` 只保留 `allen-agent-brain` 仓库自身状态 + 活跃项目索引；每个项目有自己的 `PROJECT_STATE.md` / `PLAN.md` / `DECISIONS.md` / `LESSONS.md`；没有项目交接时使用 `EMPTY_STATE_TEMPLATE` 空模板兜底，不读取全局 `PROJECT_STATE.md` 冒充项目交接。

## 命令

| 命令 | 作用 |
| --- | --- |
| `brain status` | 汇总交接状态、skill 数量、每个 harness 的指令/skill 链接状态与 drift；有漂移退出 1 |
| `brain doctor` | `status` + 仓库完整性 + hub skill 完整契约 lint + 外部 lint 汇总（只读） |
| `brain sync [--dry-run] [--harness ID]` | 把 hub + 外部 skill 链接进已安装 harness；只建/修复/清理受管链接 |
| `brain install [--dry-run] [--harness ID] [--no-skills] [--no-instructions] [--no-cli-link]` | 一次接好全局指令、brain 链接、CLI 链接和 skills |
| `brain list` | 列出所有 skill（来源、路径、已链接到哪些 harness） |
| `brain lint [name] [--contract] [--strict]` | 检查 skill 契约；`--contract` 强制五段结构，`--strict` 警告也失败 |
| `brain new <name> --category <cat> --description "..."` | 在 `skills/<cat>/<name>/` 生成带占位符的 `SKILL.md` |
| `brain register <name> <path>` / `brain unregister <name>` | 登记 / 取消登记外部 skill 目录（存 `~/.config/agent-brain/sources.json`） |
| `brain init [path] [--name NAME]` | 在项目里建轻量 `.context/` + 项目 `AGENTS.md`/`CLAUDE.md`，登记为活跃项目 |
| `brain projects [--forget PATH]` | 列出活跃项目（状态、焦点、下一步），或从活跃清单移除 |
| `brain state [--project [DIR]]` | 查看全局交接状态（默认；含活跃项目索引），或某个项目的交接状态 |
| `brain handoff --agent <name> --did "..." [--next ...] [--blocker ...] [--focus ...] [--project [DIR]]` | 更新 `Last updated` 并在 `PROJECT_STATE.md` 追加会话交接；带 `--project` 写项目级状态 |
| `brain decision "<title>" --context ... --decision ... --tradeoffs ... [--scope project] [--project DIR]` | 在 `DECISIONS.md` 追加 `DR-NNN`（全局或项目级） |
| `brain lesson "<title>" --mistake ... --rule ... --context ... [--scope project] [--project DIR]` | 在 `LESSONS.md` 追加 lesson（全局或项目级） |
| `brain quota-guard --agent <id>` | hook 入口：记录活跃会话标记，额度低于阈值时输出注入提醒（JSON 供 hook 读取） |
| `brain watch-quota [--loop] [--dry-run]` | 检查活跃 agent 额度；耗尽时写兜底交接，并在源 agent 非 Claude 时自动接力到 Claude（目标仅允许 claude） |
| `brain resume-prompt [--project [DIR]] [--from AGENT]` | 生成接力给 Claude 的续跑提示 |
| `brain switch [target] [--to AGENT] [--from AGENT] [--project DIR] [--cwd DIR] [--did/--next/--blocker/--focus ...] [--dry-run]` | 写交接并打开新的交互会话继续任务；默认同 agent，可切到 claude/codex/antigravity/gemini/qwen |
| `brain agent-run --agent <id> -- <cmd...>` | 终端启动器包装器：登记当前终端会话，`switch` 时在当前终端原地重启新 agent（通常由 `claude` 等 launcher 脚本自动调用） |
| `brain hooks <status\|install\|uninstall> [--agent claude\|codex\|antigravity] [--dry-run]` | 在 harness 配置中管理 `quota-guard` hook（追加、备份、可逆；Antigravity 写 `~/.gemini/config/hooks.json` 的 `agent-brain-quota-guard` 命名 hook） |
| `brain quota-service [--dry-run] [--uninstall]` | 安装/卸载 systemd 用户服务启动 `watch-quota --loop` |

全局参数（可写在子命令前后）：`--json`（stdout 恰好一行 JSON）、`--quiet`、`--brain PATH`（临时指定另一个 brain 仓库，或用环境变量 `AGENT_BRAIN_HOME`）。退出码：`0` 健康/成功，`1` 漂移或错误，`2` 参数错误。

## 多 Agent 工作流

**会话开始**（已通过全局指令自动加载 `AGENTS.md` 后）：

```bash
brain state           # 全局交接状态 + 活跃项目索引
brain state --project .   # 若当前项目由 brain init 建立了项目级 .context：看项目状态
brain status          # 看链接/项目是否漂移
```

**会话中**：

```bash
# 锁定了一个决策（append-only，自动编号）；项目内决策加 --scope project
brain decision "标题" --context "..." --decision "..." --tradeoffs "..."

# 被纠正后沉淀规则（项目内教训加 --scope project）
brain lesson "标题" --mistake "..." --rule "..." --context "..."

# 新 skill：脚手架 → 填写 → 过契约 → 同步
brain new my-skill --category general --description "当……时使用"
brain lint my-skill --contract --strict
brain sync
```

**会话结束**（也是下一个 agent 的起点）：

```bash
# 有项目级 .context 的项目：写项目交接
brain handoff --project . --agent claude --did "完成了什么" --next "下一步" --blocker "如有" --focus "当前焦点"
# 没有项目级 .context：写全局交接
brain handoff --agent claude --did "完成了什么" --next "下一步"
brain status          # 确认 drift=0、项目状态完整
```

因为每个 agent 的全局指令文件都指向同一个 `AGENTS.md`，契约里明确要求：开始时读全局 + 项目级 `.context/` 级联、结束时用 `brain handoff`（项目级或全局）、纠正后用 `brain lesson`，项目决策/教训用 `--scope project`。不同 agent、不同项目之间交接都不再依赖聊天记录。

## 额度自动交接与接力（Claude-only）

基于外部额度工具 `ai-capacity --json` 的数据，自动做两件事：

1. **进度提示（可选，默认关闭）**：`brain hooks install` 在 Claude Code 和 Codex 的 `UserPromptSubmit` + `Stop`、Antigravity 的 `PreInvocation` + `Stop` hook 里加入 `brain quota-guard`（`Stop` 用于记录任务结束，并在上下文达阈值时等当前任务结束后再切换）。每次提交 prompt / 模型调用前它记录活跃会话，并检查当前 agent 最紧张的额度窗口：
   - 默认 `warn_below = 0` / `critical_below = 0`：**不注入任何提前提示**，让 agent 把额度跑满；避免在 10% 左右就提前收尾。
   - 若手动设成正数（如 15 / 5）：低于阈值时注入**非停止信号**的进度提示（“继续当前任务，不要提前收尾/切换”），同一 conversation 同一级别只注入一次。
2. **耗尽兜底 + 只跨到 Claude 的自动接力**：`brain quota-service` 安装并启用 systemd 用户服务 `agent-brain-quota-watch.service`，每 30 秒跑 `brain watch-quota --loop`：
   - 用 hook 记录的活跃会话标记（`~/.local/state/agent-brain/active.json`）找到当前 agent 和项目；
   - 当前 agent 剩余 ≤ `exhausted_below`（默认 0，即真正耗尽；被 `limit_reached` 视为 0）时，自动向项目 `PROJECT_STATE.md`（无项目级则全局）追加一条兜底交接（`(auto) 会话因额度耗尽中断...`）；
   - **只有当当前 agent 不是 Claude、且目标是 Claude 时**才自动接力：先确认 Claude 自身剩余 ≥ 5%（`min_target_remaining`），再用 `brain resume-prompt` 生成续跑提示。默认 `mode: "auto"` 会按源会话环境（hook 从 `/proc` 祖先链记录 `origin`: `vscode` 或 `terminal`）选择接力方式：
     - **VS Code 启动的源会话（`origin=vscode`）**：先按项目目录名查找并聚焦**原来的 VS Code 窗口**（不会调用 `code -r` 或打开新窗口；找不到原窗口就报错失败并保留 prompt 文件）。然后派发 `vscode://allen-local.agent-brain-failover/open?prompt=<短指令>&nonce=<id>`；短指令先说明**全局契约/跨项目规则始终生效**（全局 `AGENTS.md` / `DECISIONS.md` / `LESSONS.md`），再让新会话以**项目自己的** `.context/PROJECT_STATE.md`（及 PLAN/DECISIONS/LESSONS）为项目交接主来源；不再指向状态目录里的交接文件，也不把全局 brain 的 `PROJECT_STATE.md` 当项目交接读；无项目交接时使用空模板兜底。helper 调官方 `claude-vscode.sidebar.open({prompt})` 在**右侧 Secondary Side Bar** 新开会话，等 webview 加载后再次聚焦侧栏并写 ready 标记；watcher 等到 ready 后聚焦同一窗口发送 Ctrl+Enter 自动发出。依赖已安装 helper 扩展（源码 `contrib/vscode/agent-brain-failover/`，安装/升级步骤见 `contrib/vscode/README.md`；一个已打开的 VS Code 窗口需 Reload Window 一次才会加载它）。
     - **终端启动的源会话（`origin=terminal`）**：弹出一个可见的 Windows Terminal 窗口（`wt.exe -w -1 new-tab wsl.exe -d Ubuntu -- bash launch-*.sh`），运行新的交互式 `claude` 会话。
     - 启动脚本/日志 `launch-*.sh` / `terminal-*.log` / `vscode-*.log` 同在 `failover/` 目录；VS Code 桥接成功的日志会记录 `focus` / `uri` / `bridge_ready` / `submit` 各步 rc。
   - Claude 自己额度耗尽时**不会**自动切到其他 agent；任何其他 target 都会被拒绝执行。
   - 也可显式设置 `mode: "terminal"`（总弹终端）、`"vscode"`（总开 VS Code）或 `"background"`；`background` 使用 `background_command`（默认 `claude -p --permission-mode acceptEdits {prompt}`），日志在 `failover/claude-*.log`。
   - 同一 session 只触发一次；额度恢复后清除触发记录，允许下次耗尽再次触发。

```bash
brain hooks install --dry-run     # 预演对 ~/.claude/settings.json 与 ~/.codex/hooks.json 的改动
brain hooks install               # 追加 quota-guard hook（保留已有 hook，写 .bak-agent-brain-* 备份）
brain hooks status
brain quota-service --dry-run     # 查看 systemd unit 内容
brain quota-service               # 安装并立即启用 agent-brain-quota-watch.service
brain watch-quota --json          # 手动跑一次检查
brain resume-prompt --project . --from codex   # 查看接力给 Claude 的续跑提示
```

可选配置 `~/.config/agent-brain/config.json`（缺省值见下，按需覆盖）：

```json
{
  "schema": 1,
  "quota": {
    "command": ["ai-capacity", "--json"],
    "warn_below": 0,
    "critical_below": 0,
    "exhausted_below": 0,
    "poll_seconds": 30,
    "active_max_age_seconds": 7200,
    "failover": {
      "enabled": true,
      "target": "claude",
      "min_target_remaining": 5,
      "mode": "auto",
      "command": ["claude", "{prompt}"],
      "background_command": ["claude", "-p", "--permission-mode", "acceptEdits", "{prompt}"],
      "terminal_command": ["wt.exe", "-w", "-1", "new-tab", "wsl.exe", "-d", "{distro}", "--", "bash", "{script}"],
      "vscode_focus_command": ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "{script}", "{title}"],
      "vscode_uri_template": "vscode://allen-local.agent-brain-failover/open?prompt={prompt}&nonce={nonce}",
      "vscode_uri_command": ["powershell.exe", "-NoProfile", "-Command", "Start-Process '{uri}'"],
      "vscode_ready_timeout_seconds": 10,
      "vscode_submit_command": ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "{script}", "{title}"]
    }
  }
}
```

说明与边界：进度提示 hook 每次用 `ai-capacity --json` 缓存数据（≤60s），watcher 用 `--force` 取最新数据；`quota-guard` 已接入 Claude Code、Codex 与 Antigravity（Antigravity 走 `PreInvocation` 严格 JSON 输出、同一 conversation 同一告警级别只注入一次；Gemini CLI/Qwen 暂无额度接口，未接入）；自动接力默认 `mode: "auto"` 按 origin 选 VS Code 右侧 Claude Code 侧边栏（聚焦原窗口、自动发送）或可见 Windows Terminal 交互会话（可显式切 `terminal` / `vscode` / `background`）；VS Code helper 扩展未安装/未 Reload 时 bridge 不会 ready，watcher 记录 failed 而不是改开新窗口；Claude 自己耗尽时只写兜底交接并停下，不跨到其他 agent。

## 上下文过长 / 手动切换会话与任意 Agent

会话太长、想换新会话，或想换一个 agent 接着做同一件事时，`brain switch` 会先写 handoff，再生成续跑提示并打开新的可见交互会话。任何时刻可用，不要求额度耗尽。

### 触发方式

```bash
brain switch                         # 默认切回当前 agent 的新会话（来源读 active.json）
brain switch codex                   # 指定目标 agent
brain switch --to gemini --project .
brain switch --dry-run               # 只生成计划/prompt，不写交接、不启动
# 可自定义交接字段：--did "..." --next "..." --blocker "..." --focus "..."
```

- **聊天文字触发**（Claude Code / Codex 的 `UserPromptSubmit` hook；Antigravity `PreInvocation` 也注入提示）：在会话里输入完整短命令即可，例如 `切换会话`、`切换会话继续任务`、`切到 codex`、`切换到 gemini`、`/switch qwen`、`switch to claude`。普通句子中提到“切换会话”不会触发，必须整句就是触发命令。
  - hook 直接写交接并启动新会话，然后 block 旧 prompt（`{"decision":"block","reason":"已切换..."}`）；Antigravity 按严格 schema 注入 systemMessage。
  - 目标别名：`claude` / `claude code` / `克劳德`、`codex`、`antigravity` / `agy` / `反重力`、`gemini`、`qwen` / `qwen code`。
- **自动上下文长度检测**（`switch.auto` 且 `switch.enabled`）：
  - `quota-guard` 从 hook payload / `transcript_path` 提取上下文 tokens（Claude JSONL 取最新 assistant usage 的 `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`）并写入 `active.json`。
  - **等当前任务结束再切换**：`quota-guard` 的 `Stop` hook 把 `active.json` 标为 `task_state=finished`，`UserPromptSubmit`/`PreInvocation` 标为 `running`；判断任务是否结束优先看 transcript（Claude JSONL 最后一条 assistant `stop_reason=end_turn` 为结束、`tool_use`/user tool_result 为运行中；Codex rollout 看 `event_msg.task_started/task_complete`），没有 transcript 时看 `task_state`。
  - 超过阈值时：`quota-guard` 在 `Stop`（任务完成）直接自动切换到**同 agent** 新会话；在 `UserPromptSubmit`（新一轮提交、上一任务已结束）自动切换并 block 旧 prompt，把用户刚提交但尚未处理的请求带入新会话续跑提示，如果同一 session 上一任务仍在运行则顺延不打断；Antigravity 的 `PreInvocation` 每次模型调用前都会触发，只记录不切换，等到 `Stop` 再切。`watch-quota` 也在会话任务已结束（或空闲达到 `auto_context_idle_seconds` 且无法判断任务状态）时才触发同 agent 切换；任务运行中则写 `context_waiting_for_task` 等待。
  - 阈值：`switch.context_switch_tokens` 正数直接指定；否则 `context_window_tokens × context_switch_percent / 100`。默认 `context_switch_tokens = 600,000 tokens`（设为 0 时回退到 `1,000,000 × 80% = 800,000`），可按模型调整。
  - 同一 session 只自动触发一次；去重状态在 `~/.local/state/agent-brain/switch.json`。
  - 其他 agent 只有在 hook payload/transcript 能提供 token usage 时才自动检测；否则用聊天文字或 CLI 手动切换。

### 目标与启动方式

- 目标 agent：`claude`、`codex`、`antigravity`、`gemini`、`qwen`；默认同源 agent。
- **自动进入新会话（免 trust/更新提示）**：切换 launch 前会自动准备目标 agent 的信任配置——`codex` 在 `~/.codex/config.toml` 追加缺失的 `[projects."<git根或cwd>"] trust_level = "trusted"`（已存在的段不覆盖），默认命令带 `--dangerously-bypass-hook-trust -c check_for_update_on_startup=false` 跳过 hooks 复核与更新弹窗；`antigravity` 把 cwd 加入 `~/.gemini/antigravity-cli/settings.json` 的 `trustedWorkspaces`（保留其它键）；`gemini` 默认命令带 `--skip-trust`。`--dry-run` 不改任何配置。
- **终端原位切换（推荐）**：由 `brain agent-run` 包装器启动的终端会话（例如 `~/.local/bin/claude` 里 `exec brain agent-run --agent claude -- <真实 claude 二进制> "$@"`，示例见 `contrib/launchers/README.md`）会记录 `terminal_token`/`agent_pid`；触发自动上下文切换、聊天文字切换或 `brain switch` 时，brain 写 `relaunch/<token>.json` 并让旧进程退出，包装器在**同一终端**直接 exec 新的 agent 命令和首条指令（Claude 的 `UserPromptSubmit` 返回 `{"continue":false,...}` 停止旧 prompt），不新开窗口、不进 VS Code。包装器已设 `AGENT_BRAIN_IN_TERMINAL=1`，递归启动时不会嵌套。
- 未走包装器的会话沿用原路由：目标 `claude` 走 failover 路由（`origin=vscode` 聚焦原窗口右侧 Claude Code 侧边栏 helper 自动发送；`origin=terminal` 弹可见 Windows Terminal 交互 `claude`）；其他目标 agent 在可见 Windows Terminal 交互窗口启动对应 CLI（默认命令见下）。
- `origin` 检测只认真正的 VS Code server/extensionHost/ptyHost/集成终端 shell/wslServer/code-server 进程；agent 原生二进制位于 `~/.vscode-server/extensions/...` 时不会被误判为 VS Code（终端启动的 Claude 仍是 `terminal`）。
- 新会话第一条指令同时列出全局 `AGENTS.md` / `DECISIONS.md` / `LESSONS.md`（全局契约始终生效）与本项目的 `.context/PROJECT_STATE.md`、`PLAN.md`、`DECISIONS.md`、`LESSONS.md`（项目交接主来源）；有项目交接时不读取全局 brain 的 `PROJECT_STATE.md`，也不再把 `~/.local/state/agent-brain/.../prompt-*.md` 当交接文件；没有项目交接时使用空模板兜底。指令里还直接附带简洁任务摘要：当前焦点、前 3 条有意义的 Next actions（跳过占位/模板项，过长截断）、最近一次非模板交接的 Next 行动与已知阻塞，新会话不用先翻文件就知道下一步做什么。完整续跑提示仍写 `~/.local/state/agent-brain/switch/prompt-*.md` 作为日志/排障备份；脚本与日志同目录。
- 交接默认追加 `(switch) 会话因聊天文字切换：from → to` / `(switch) 会话切换：from → to（手动/CLI）` / `(auto) 会话因上下文过长切换：from → to（约 N tokens，阈值 T）`。

可选配置（`~/.config/agent-brain/config.json`，缺省见 `brain/quota.py` 的 `DEFAULT_SWITCH`）：

```json
{
  "switch": {
    "enabled": true,
    "auto": true,
    "context_window_tokens": 1000000,
    "context_switch_percent": 80,
    "context_switch_tokens": 600000,
    "auto_context_idle_seconds": 5,
    "commands": {
      "claude": ["claude", "{prompt}"],
      "codex": ["codex", "--dangerously-bypass-hook-trust", "-c", "check_for_update_on_startup=false", "{prompt}"],
      "antigravity": ["agy", "-i", "{prompt}"],
      "gemini": ["gemini", "--skip-trust", "-i", "{prompt}"],
      "qwen": ["qwen", "-i", "{prompt}"]
    },
    "terminal_command": ["wt.exe", "-w", "-1", "new-tab", "wsl.exe", "-d", "{distro}", "--", "bash", "{script}"]
  }
}
```

## Skills：唯一真实来源与分发规则

- **hub skill**：在仓库 `skills/<category>/<name>/SKILL.md`，随 git 版本管理，单一真实来源在仓库里。
- **external skill**：已经属于某个项目/仓库/工具目录的 skill（例如 `example-publish-skill` 在项目仓库里、`another-skill` 在工具目录里），保持原目录不动，用 `brain register <name> <path>` 登记；`sources.json` 是机器本地配置（不提交，避免硬编码本机路径）。
- **分发**：`brain sync` 为每个已安装 harness 的 skills 目录创建 `<skill>` → 唯一真实目录 的符号链接。
- **绝不**：
  - 不复制 skill 内容到 harness 目录；
  - 不覆盖已有原生目录/文件（报 collision，交给人）；
  - 不删除任何真实目录；只清理指向受管根（本仓库 `skills/` 或已注册外部目录）且已断掉的旧链接；
  - 不手改 harness 配置来"修"问题；只通过 `brain install` / `sync` 并读回结果验证。
- **契约**：hub 新 skill 必须通过 `brain lint <name> --contract --strict`，内容要求见 [`docs/SKILL-CONTRACT.md`](docs/SKILL-CONTRACT.md)。

## 仓库文件职责

| 路径 | 职责 |
| --- | --- |
| `AGENTS.md` | 全局操作契约：护栏、完成定义、多 agent 协作规则、会话流程 |
| `CLAUDE.md` | 只给读 `CLAUDE.md` 的工具的薄别名（`@AGENTS.md`） |
| `.context/PROJECT_STATE.md` | `allen-agent-brain` 仓库自身状态/交接（精简；不作为项目交接；缺项目交接用 `EMPTY_STATE_TEMPLATE` 空模板兜底） |
| `.context/ARCHITECTURE.md` | 系统设计、模块边界、harness 路径表、数据流 |
| `.context/DECISIONS.md` | append-only 决策日志（DR-NNN） |
| `.context/LESSONS.md` | append-only 教训日志 |
| `skills/` | hub skills；目前内置元 skill `meta/agent-brain`（教 agent 使用 brain） |
| `docs/SKILL-CONTRACT.md` | skill 规范，lint 的规范来源 |
| `brain/` | 零依赖 Python 3.9+ CLI 实现（`paths` / `skills` / `harnesses` / `context` / `projects` / `quota` / `switch` / `hookcfg` / `cli`） |
| `tests/` | `unittest` 测试，覆盖链接状态机、lint、context 追加与 CLI |

运行时路径：

| 路径 | 说明 |
| --- | --- |
| `~/.agents/brain` | → 本仓库根目录（稳定别名；文档与契约引用它） |
| `~/.config/agent-brain/sources.json` | 外部 skill 注册表（机器本地） |
| `~/.config/agent-brain/projects.json` | 活跃项目注册表（机器本地） |
| `~/.config/agent-brain/config.json` | 可选：额度阈值 / watcher / failover 配置（机器本地） |
| `~/.local/state/agent-brain/active.json` | 最近一次 hook 记录的活跃 agent/项目/session |
| `~/.local/state/agent-brain/watch.json` | watcher 去重状态（同一 session 只触发一次） |
| `~/.local/state/agent-brain/{guard,watch}.log`、`failover/claude-*.log` | 警告/触发/failover 日志 |
| `~/.local/state/agent-brain/terminal/`、`relaunch/` | `brain agent-run` 终端包装器的运行登记与同终端重启请求 |
| `~/.local/state/agent-brain/switch/`、`switch.json` | 会话切换的 prompt/脚本/日志，以及自动上下文切换的 per-session 去重状态 |
| `~/.config/systemd/user/agent-brain-quota-watch.service` | watcher 用户服务（`brain quota-service` 管理） |
| `~/.local/bin/brain` | → `bin/brain`（若 `~/.local/bin` 存在） |

## 测试

```bash
python3 -m unittest discover -s tests -v
./bin/brain doctor
./bin/brain status
```

## 设计限制（诚实说明）

- 不做 daemon、不做 MCP server、不调 LLM、不做向量检索；同步是显式命令（会话里执行即可）。
- 不自动迁移现有 skill：散落在各 harness 的 skill 目录保持原位，由 `brain register` 登记（登记只写路径，不移动内容）。
- 原生冲突一律报告不处理；`brain doctor` 的 hub 契约检查是硬门槛，外部 skill 的 lint 发现只汇总报告（不强行修改别人的 skill）。
- Windows 原生 harness 路径、跨机器同步、并发写锁不在 v0.1.0 范围；`AGENTS.md` 靠"先读后写、只追加"约定避免多 agent 互相覆盖。

## 致谢 / 参考

- [LinkSpawnDev/linkspawn-create-context](https://github.com/LinkSpawnDev/linkspawn-create-context) — `AGENTS.md` + `.context/` 的契约与记忆模型、Context Cascade、append-only 决策/教训格式。
- [Xhuk/skillgram](https://github.com/Xhuk/skillgram) — skill hub + links 分发模型、不覆盖原生、skill 契约、单行 JSON 输出与退出码约定。

## License

MIT
