# PROJECT_STATE.md — allen-agent-brain

**Last updated:** 2026-12-24
**Owner:** project maintainers
**Current focus:** v0.1.0 release snapshot — shared contract, handoff state, quota-aware failover, session/agent switching and skill hub

This file is the shared handoff state across agents. The sanitized release
snapshot contains the project-level state only; personal machine state and
private project handoffs stay outside the published repository.

## Current state

- `brain` CLI (Python 3.9+ stdlib only): `status`, `doctor`, `sync`, `install`, `list`, `lint`, `new`, `register` / `unregister`, `init`, `projects`, `state`, `handoff`, `decision`, `lesson`, `quota-guard`, `watch-quota`, `resume-prompt`, `switch`, `hooks`, `quota-service`.
- Two scopes: global brain in `.context/` plus per-project `.context/{PROJECT_STATE,PLAN,DECISIONS,LESSONS}.md` created by `brain init`; state is append-friendly and append-only for decisions/lessons.
- Quota guard / watcher: hooks for Claude Code, Codex and Antigravity; quota exhausted triggers fallback handoff and Claude-only failover; default run-to-exhaustion thresholds; origin-aware routing (`vscode` → original VS Code window's Claude Code Secondary Side Bar with auto-submit via helper extension; `terminal` → visible Windows Terminal `claude` window).
- Session / agent switching (`brain switch` + `brain/switch.py`): chat text triggers (`切换会话`, `切换会话继续任务`, `切到 <agent>`, `切换到 <agent>`, `/switch`, `switch to`), CLI `brain switch [target] [--to ...]`, and automatic context-length switch. Defaults to same agent and supports `claude`, `codex`, `antigravity`, `gemini`, `qwen`; default context switch threshold is `600,000` tokens (`context_switch_tokens=600000`, configurable; set 0 to use 1M × 80% fallback). Hook switches block the old prompt with `decision=block` and carry the pending request; watcher switches after transcript idle; per-session dedup in `switch.json`; non-Claude targets launch visible Windows Terminal interactive CLI sessions.
- VS Code bridge extension source lives in `contrib/vscode/agent-brain-failover/` with a stdlib-only VSIX builder in `contrib/vscode/build_vsix.py`.
- Tests: 55 stdlib `unittest` tests cover link state machine, lint, project scope, hooks, quota guard, failover routing, VS Code bridge readiness/timeout, switch triggers, context thresholds and any-agent launch.

## Next actions

1. Review the sanitized repository and push updates to the chosen GitHub remote.
2. Add CI badge / release notes if needed; keep live machine handoff state out of the public repository.
3. Continue hardening Windows-native harness coverage and cross-machine sync on demand.
