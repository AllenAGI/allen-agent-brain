# Terminal launchers for in-place session switching

`brain switch` / automatic context switch / chat-text switch can replace the current
terminal session **in place** when the agent CLI was started through `brain agent-run`.
The wrapper keeps one long-lived parent process attached to the terminal: on switch the
hook writes a `relaunch/<token>.json` request and stops the old process; the wrapper then
starts the new agent command with the handoff instruction in the same terminal.

Example wrapper for `claude` (`~/.local/bin/claude`):

```bash
#!/usr/bin/env bash
set -euo pipefail
best="/path/to/real/claude"

# Already inside a brain terminal wrapper: exec directly (avoid nested wrappers).
if [ -n "${AGENT_BRAIN_IN_TERMINAL-}" ]; then
  exec "$best" "$@"
fi

if [ -x "$HOME/.local/bin/brain" ]; then
  exec "$HOME/.local/bin/brain" agent-run --agent claude -- "$best" "$@"
fi
exec "$best" "$@"
```

Notes:

- Sessions launched from a plain shell through this wrapper are detected as `origin=terminal`
  even when the binary path lives under `~/.vscode-server/extensions/...`.
- Sessions started from the VS Code Claude Code sidebar/extension host are not wrapped and
  continue to use the VS Code sidebar failover route.
- If a session was started without the wrapper, `switch` falls back to opening a visible
  Windows Terminal window; restart the agent via the wrapper once to enable in-place switching.
- The same wrapper pattern works for other agents (`codex`, `agy`, `gemini`, `qwen`) with
  `--agent <id>`; `switch.commands` controls the relaunch command per target agent.
