---
name: agent-brain
description: Use at session start/end: read shared handoff state, record decisions and lessons, and sync skills across all coding agents.
---

# agent-brain

The shared brain lives at `~/.agents/brain/` (symlink to the `allen-agent-brain` repository). Its contract is `AGENTS.md`; its durable memory is `.context/`; its skill library is `skills/` plus registered external skill directories.

## Activation Contract

- **Use when:** starting or closing any agent session on this machine; reading the shared handoff state; recording a decision or a lesson; initializing or using a project-local brain (`brain init`, `--project`, `--scope project`); responding to a quota warning or the automatic handoff watcher; switching to a fresh session of the same or another agent when context is long or the user asks to switch (`brain switch`, chat triggers like `切换会话` / `切到 codex`, automatic context threshold); adding, registering, linting or distributing a skill; checking why one harness sees a different skill set than another.
- **Not for:** project-specific coding rules (those live in that project's own `AGENTS.md` / `.context/`); editing a project's code; writing the content of a normal skill (load that skill instead).

## Hard Rules

1. Read `~/.agents/brain/.context/PROJECT_STATE.md` before modifying any shared file; the latest state wins over memory from earlier sessions.
2. `DECISIONS.md` and `LESSONS.md` are append-only, globally and per project. Use `brain decision` / `brain lesson`; never rewrite or delete past entries. Supersede a decision with a new DR that references the old id.
3. Close every session with `brain handoff --project . --agent <name> --did "..." --next "..."` when the current project has `.context/PROJECT_STATE.md`; otherwise use the global `brain handoff --agent <name> --did "..." --next "..."`. Update state immediately when a listed action completes, not only at session end.
4. A skill has exactly one canonical directory: `~/.agents/brain/skills/<category>/<name>/` for hub skills, or its registered external directory. Never copy skill content into a harness folder.
5. Never overwrite a native skill or an existing instruction file. `brain sync` reports collisions for the human to resolve; do not delete them yourself.
6. Never hand-edit harness instruction files (`CLAUDE.md`, `AGENTS.md`, configs) to work around the brain; use `brain install` and `brain sync`, then verify with `brain status`.
7. A new hub skill must state when to use it and pass `brain lint <name> --contract --strict` before `brain sync`.
8. Never write credentials, tokens or private account data into this repository or any skill.

## Decision Gates

| Observation | Action |
| --- | --- |
| `brain status` exits 1 with drift | Report which harness/skill drifted, then run `brain sync` or `brain install` to repair links |
| A project has no `.context/PROJECT_STATE.md` but is actively worked on | Run `brain init` (or `brain init <dir>`) once; existing `AGENTS.md` is preserved, never overwritten |
| Working inside an initialized project | Use project-scoped writes: `brain handoff --project .`, `brain decision --scope project`, `brain lesson --scope project` |
| Need to see which projects are active or stale | `brain projects`; forget a moved/deleted project with `brain projects --forget <path>` |
| A quota notice was injected (`额度进度提示` / `额度即将耗尽`) | It is informational, not a stop signal: keep working on the current task until quota is actually exhausted; the watcher then writes the fallback handoff and fails over only to Claude |
| Quota is exhausted and the watcher wrote an `(auto)` handoff | Read `PROJECT_STATE.md` Next actions and continue; automatic failover exists only to Claude and matches the source environment (original VS Code window's Claude Code Secondary Side Bar with auto-sent prompt for origin=vscode, Windows Terminal window for origin=terminal); never from Claude to another agent |
| Need to inspect or build the Claude continuation prompt | `brain resume-prompt --project . --from <agent>`; hooks status: `brain hooks status` |
| Context is too long, or the user types `切换会话` / `切到 <agent>` / asks to switch agent | Let the hook handle chat text (it writes handoff, opens the new interactive session, blocks the old prompt); for manual CLI use `brain switch [--to claude\|codex\|antigravity\|gemini\|qwen] [--project .] [--dry-run]`. Sessions started via a `brain agent-run` launcher wrapper (e.g. `~/.local/bin/claude`) relaunch in the current terminal; others fall back to the VS Code sidebar or a new Windows Terminal window. Auto context threshold and chat triggers live in `brain/switch.py`; threshold auto-switch waits for the current task to finish (Stop hook marks finished, transcripts are checked) and switch launch auto-prepares codex project trust / antigravity trustedWorkspaces so new sessions enter without trust or update dialogs; logs in `~/.local/state/agent-brain/switch/`, state in `switch.json` |
| User wants a new session of any agent but quota is not exhausted | `brain switch --to <agent>` writes `(switch)` handoff to the project (or empty template fallback if uninitialized) and launches; new session reads global `AGENTS.md`/`DECISIONS.md`/`LESSONS.md` + project `.context`; do not wait for quota exhaustion and do not change the quota failover target restriction |
| `brain sync` reports a collision | Leave the native file/dir untouched and tell the user which name collides |
| Existing skill lives in another repo or harness dir | `brain register <name> <path>` then `brain sync`; do not move or copy it |
| `brain lint` fails on a skill | Fix the reported frontmatter/section/placeholder issue, then re-run with `--contract --strict` |
| A decision needs to change | Append a new DR with status superseding the old, via `brain decision` |
| User corrects the agent | Record it with `brain lesson` before continuing |
| `PROJECT_STATE.md` contradicts the disk | Trust the disk, note the discrepancy in the handoff entry |
| Unclear whether a change is shared vs project-local | Ask; default to project-local and do not touch the brain |

## Execution Steps

1. Read the cascade in order: `~/.agents/brain/AGENTS.md` → global `.context/PROJECT_STATE.md` → `.context/ARCHITECTURE.md` → `.context/DECISIONS.md` → `.context/LESSONS.md`. If the current project has its own `.context/PROJECT_STATE.md`, read the project `AGENTS.md` and project `.context/` files after the global ones (including `.context/PLAN.md` when present; check off completed plan items and keep it current).
2. Check health: `brain status` (add `--json` when parsing programmatically). Install or repair if needed: `brain install --dry-run`, then `brain install`. If a quota notice is present, treat it as informational: keep working until quota is actually exhausted; the watcher handles fallback handoff and Claude-only failover. If context is excessive or a switch command arrives, let the switch hook handle it (or run `brain switch`); the new session reads the latest `PROJECT_STATE.md` handoff.
3. Do the work under the contract; when appending shared knowledge:
   - Decision: `brain decision "<title>" --context "..." --decision "..." --tradeoffs "..."` (add `--scope project` for project-only decisions)
   - Lesson: `brain lesson "<title>" --mistake "..." --rule "..." --context "..."` (add `--scope project` for project-only lessons)
4. For a new hub skill: `brain new <name> --category <category> --description "<when to use it>"`; fill every section; `brain lint <name> --contract --strict`; then `brain sync`.
5. Before closing: run the repository checks (`python3 -m unittest discover -s tests -v`, `./bin/brain doctor` when working in the brain repo); then update handoff with `brain handoff --project . --agent <name> --did "..." --next "..."` in an initialized project, or global `brain handoff --agent <name> --did "..." --next "..."` otherwise.

## Output Contract

Report back with these fields:

- state: `last_updated`, current phase/focus, open blockers read from the applicable `PROJECT_STATE.md` (project-local when present, otherwise global)
- scope: whether writes went to `global` or `project` (include the project path)
- actions: commands run and their exit status, including any `brain sync` created/updated/removed/collision counts
- drift: remaining `brain status` drift count, or `0`
- decisions/lessons: ids or titles appended this session, or `none`
- next: the entry written by `brain handoff`
