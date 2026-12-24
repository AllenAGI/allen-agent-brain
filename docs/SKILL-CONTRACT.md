# Skill Contract

本文件是 `brain lint --contract` 检查的规范。`brain new` 按此生成骨架；hub skill 必须无错误地通过，外部 skill 由 `brain lint <name>` 单独检查、`brain doctor` 汇总但不阻塞。

## 1. Frontmatter

```yaml
---
name: kebab-case-name
description: When this skill applies, one sentence, max 140 chars.
---
```

| 字段 | 规则 | lint |
| --- | --- | --- |
| `name` | kebab-case，且等于 skill 目录名 | `--contract` 下为 error，否则 warning |
| `description` | 20–140 字符，说明**何时**使用（触发条件），不是简介 | 缺失/空/占位符/>140 为 error；<20 在 `--contract` 下为 error，否则 warning |
| 其他字段 | 允许（如 `license`、`metadata`） | 不检查 |

描述可以是单行、引号字符串，或 `description: >-` / `|` 块标量。

## 2. 正文五段（顺序固定）

| 区段 | 必须写清 | 作用 |
| --- | --- | --- |
| `## Activation Contract` | **Use when:** 具体触发；**Not for:** 相邻但不应使用的场景 | 让 agent 一行内决定读还是不读 |
| `## Hard Rules` | 编号的、可检验的硬规则 | 略读时也不丢的底线 |
| `## Decision Gates` | 表格：观察到的信号 → 动作 | 把决策从临场发挥变成查表 |
| `## Execution Steps` | 精确命令、真实路径、按顺序 | 可复制执行，不靠解释 |
| `## Output Contract` | 汇报字段，不是散文 | 调用方能解析结果 |

`--contract` 下：缺区段是 error，标题存在但内容为空也是 error。

## 3. 禁止项（error）

- **凭据**：疑似真实密钥（`sk_live_`、长 `ghp_`、AWS key id、带 base64 正文的 PEM 私钥、完整 JWT）。
- **占位符**：行首 `TODO` / `TBD`，整张表格单元是 `TODO`/`TBD`，或 `description` 本身是占位符。写 `brain new` 产生的 `TODO:` 必须先填掉才能过 gate。教程/规则里提到 "TODO" 这个概念（非行首）不算。
- **重名冲突**：hub 与外部注册表或 hub 内不同目录出现同名 skill；`brain sync` 会拒绝分发冲突项并报告。

## 4. 警告（warning；`--strict` 下失败）

- 正文含绝对本地路径（`/home/...`、`C:\Users\...`）——skill 失去可移植性。
- 正文非空行超过 400 行。
- 提到 `references/`、`scripts/` 等目录但该目录不存在。
- 非 `--contract` 模式下，名称与目录名不一致或不是 kebab-case。
- `description` 长度 < 20 字符（`--contract` 下升为 error）。

## 5. 唯一真实来源与溯源

- 每个 skill 只有一个真实目录：hub 内置的在 `skills/<category>/<name>/`，其他项目拥有的通过 `~/.config/agent-brain/sources.json` 注册为 external 并保持原目录不动。
- 不把 skill 内容复制进 harness 目录；`brain sync` 只建立指向真实目录的符号链接。
- 溯源由 git 历史记录；不额外写入 sidecar 文件。外部 skill 的引用关系记录在机器本地的 `sources.json`。

## 6. 入口

- `brain new <name> --category <cat> --description "..."` — 生成骨架（含 TODO，初始 lint 不通过）。
- 人工或 agent 编辑 `SKILL.md`。
- `brain lint <name> --contract --strict` — 必须通过。
- `brain sync` — 把 skill 链接进各 harness。
- `brain register <name> <path>` — 登记已有目录为 external（不移动、不复制）。
