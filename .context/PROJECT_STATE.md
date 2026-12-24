# PROJECT_STATE.md — allen-agent-brain

**Last updated:** 2026-12-23
**Owner:** project maintainers
**Current focus:** v0.1.0 release snapshot — shared contract, handoff state, quota-aware failover and skill hub

This file is the shared handoff state across agents. The sanitized release
snapshot contains the project-level state only; personal machine state and
private project handoffs stay outside the published repository.

## Current state

- `brain` CLI (Python 3.9+ stdlib only): `status`, `doctor`, `sync`, `install`, `list`, `lint`, `new`, `register` / `unregister`, `init`, `projects`, `state`, `handoff`, `decision`, `lesson`, `quota-guard`, `watch-quota`, `resume-prompt`, `hooks`, `quota-service`.
- Two scopes: global brain in `.context/` plus per-project `.context/{PROJECT_STATE,PLAN,DECISIONS,LESSONS}.md` created by `brain init`; state is append-friendly and append-only for decisions/lessons.
- Quota guard / watcher: hooks for Claude Code, Codex and Antigravity; quota exhausted triggers fallback handoff and Claude-only failover; default run-to-exhaustion thresholds; origin-aware routing (`vscode` → original VS Code window's Claude Code Secondary Side Bar with auto-submit via helper extension; `terminal` → visible Windows Terminal `claude` window).
- VS Code bridge extension source lives in `contrib/vscode/agent-brain-failover/` with a stdlib-only VSIX builder in `contrib/vscode/build_vsix.py`.
- Tests: 48 stdlib `unittest` tests cover link state machine, lint, project scope, hooks, quota guard, failover routing and VS Code bridge readiness/timeout.

## Next actions

1. Review the sanitized repository and push to the chosen GitHub remote.
2. Add CI badge / release notes if needed; keep live machine handoff state out of the public repository.
3. Continue hardening Windows-native harness coverage and cross-machine sync on demand.
