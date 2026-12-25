---
name: gemini-desktop-task
description: Route heavyweight standalone research, long copy, or non-repo code drafts to desktop Gemini Task Mode (Neon); keep Q&A and repo work here.
---

# gemini-desktop-task

Dispatch heavyweight, standalone, non-sensitive tasks — multi-source research, long-form writing, and non-repo-editing code deliverables — to the running Windows desktop `Gemini.exe` app in Task Mode (`任务`, default model **`Neon`**) over WSL2 → PowerShell UI Automation, read the completed reply back as JSON, and automatically minimize the desktop window afterward. Keep trivial 1-turn Q&A (relaying wastes context-replay quota) and all direct repository engineering work in the current Antigravity session.

## Activation Contract

- **Use when:** the task is heavy enough to justify a relay AND needs no direct local repository edits or test execution — e.g. multi-round web research / source synthesis, long-form copywriting, summarizing or translating long inline text, inspecting Gemini's own scheduled items (`已安排`), or **self-contained, non-sensitive code deliverables that do not directly modify the repo** (standalone scripts/single-file prototypes, sanitized error-stack web lookup, library/architecture comparisons, test-case checklists, or design doc drafts; Antigravity lands and verifies any output before saving). Also use when the user explicitly asks to invoke desktop Gemini Task Mode.
- **Not for:** trivial one-line / quick Q&A that Antigravity can answer directly in 1 turn (relaying triggers 2 context-replay turns and wastes Antigravity quota); direct edits to local WSL/Linux repositories; multi-file code reading or refactoring; iterative debugging or root-cause investigation; running builds, tests, git commands, or video/render pipelines; anything modifying guarded files or `.context/`; tasks involving secrets, API keys, passwords, private account data, or sensitive proprietary code; or any task when Windows desktop `Gemini.exe` is unavailable (handle directly in Antigravity instead).

## Hard Rules

1. **Never send secrets or private repo contents.** Do not pass tokens, API keys, credentials, passwords, `.env` values, proprietary business code, or private local files into desktop Gemini prompts.
2. **Only relay tasks worth the round-trip.** Do not dispatch trivial 1-turn factual questions to desktop Gemini — answer them directly in Antigravity. Reserve desktop Gemini (`Neon`) for heavyweight research, long copy, or standalone code drafts/lookups.
3. **Default to clean round-trip execution.** Use `--new --wait --timeout 120` so each task runs in a fresh Task Mode conversation using model **`Neon`** by default (auto-switching before submitting; override with `--model <name|keep>`), waits for completion, returns the reply text as JSON, and restores/minimizes `Gemini.exe` afterward (do not pass `--keep-open` unless the user explicitly asks to leave the window visible).
4. **Never let desktop Gemini directly edit guarded repos.** All repo edits, terminal operations, git inspection, testing, architecture decisions, and project-guarded workflows stay in Antigravity (or switch to Claude/Codex via `brain switch` when offloading coding quota). Code returned by desktop Gemini is treated as a draft to be reviewed and verified locally.
5. **Verify Task Mode and model before relying on the reply.** Check the returned JSON fields (`ok`, `mode == "task"`, `model == "Neon"` unless overridden, `response`, `timed_out`). If `ok` is `false`, `timed_out` is `true`, or `Gemini.exe` is not running, fall back directly to answering or executing in Antigravity and note the fallback reason.
6. **Respect user desktop focus.** Only call `send` when routing a real task (do not spam UI focus steals in tight polling loops). Always pass prompts safely through the wrapper (UTF-8 base64 or `--file` / stdin) to preserve Chinese text.
7. **Do not bypass gates.** If desktop Gemini displays a login screen, 2FA prompt, CAPTCHA, or permission dialog, stop and ask the user to handle it directly in `Gemini.exe`.
8. **Keep the script dependency-free.** Use only built-in WSL bash and Windows PowerShell UIA/Win32 APIs (`scripts/gemini-desktop` and `scripts/gemini_desktop.ps1`).

## Decision Gates

| Observation | Action |
| --- | --- |
| Heavyweight standalone web research, multi-source synthesis, long copy, or long inline summary/translation | Run `gemini-desktop send --new --wait --timeout 120 "<prompt>"` (default `Neon`) and return its reply |
| Non-sensitive, non-repo-editing code deliverable (standalone script/prototype, sanitized error-stack web lookup, library/design comparison, test-case list, or doc draft) | Run `gemini-desktop send --new --wait --timeout 120 "<prompt>"`; review and verify locally in Antigravity before landing |
| User asks to view Gemini desktop scheduled tasks (`已安排`) | Run `gemini-desktop scheduled` |
| Trivial one-line / quick Q&A Antigravity can answer directly in 1 turn | Answer directly in current Antigravity session (do not relay; saves quota) |
| Direct repo editing, multi-file refactoring, iterative debug, builds, tests, render pipelines, or project `.context/` updates | Stay in current Antigravity session (or use `brain switch` to Claude/Codex to offload coding quota) |
| Task contains credentials, private keys, proprietary code, or sensitive local files | Stay in current Antigravity session (never paste into desktop Gemini) |
| `gemini-desktop status` reports `running: false` or exits non-zero | Fall back to current Antigravity session and report `Gemini.exe` unavailable |
| `gemini-desktop send` returns `ok: false`, `timed_out: true`, or empty `response` | Run `gemini-desktop read` once if the task likely finished; otherwise fall back to Antigravity and note why |
| UIA selector breaks after a Gemini desktop app update | Run `gemini-desktop inspect` (read-only) to confirm updated control names before updating `scripts/gemini_desktop.ps1` |

## Execution Steps

1. Check whether the desktop app is alive (fast, read-only, does not steal focus):
   ```bash
   ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop status
   ```
2. If the task is simple and `running` is `true`, send it in a new Task Mode conversation (model defaults to `Neon`, auto-switched before sending; pass `--model keep` to keep the active selection), wait for completion, read the reply back, and auto-minimize `Gemini.exe`:
   ```bash
   ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop send --new --wait --timeout 120 "<prompt>"
   ```
   For long or multiline prompts, pipe via stdin or pass a file:
   ```bash
   ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop send --new --wait --file ./prompt.txt
   printf '%s' "$PROMPT" | ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop send --new --wait -
   ```
3. Parse the returned JSON output (`ok`, `mode`, `model`, `response`, `elapsed_sec`, `minimized_after`).
4. Optional utilities:
   - Read current conversation text:
     ```bash
     ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop read
     ```
   - List scheduled items (`已安排`):
     ```bash
     ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop scheduled
     ```
   - Inspect current UIA element names/patterns for troubleshooting:
     ```bash
     ~/.agents/skills/gemini-desktop-task/scripts/gemini-desktop inspect
     ```
5. If `gemini-desktop` fails or times out, fall back to solving the request directly in the current Antigravity session without stalling the user.

## Output Contract

Report back with these fields:

- route: `gemini-desktop-task` or `antigravity` (with a one-line reason)
- status: `ok`, `timed_out`, or `fallback` (including command exit code when invoked)
- mode: `task` (or `n/a` when handled in Antigravity)
- model: active desktop model (`Neon` by default, or overridden value; `n/a` when handled in Antigravity)
- window: whether `Gemini.exe` was restored and minimized back (`minimized_after`)
- elapsed_sec: seconds waited for the desktop reply (when invoked)
- result: the extracted reply from desktop Gemini, or the fallback response from Antigravity
