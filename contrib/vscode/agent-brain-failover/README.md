# Agent Brain Failover (VS Code bridge)

Small remote VS Code extension used by `brain watch-quota` when an exhausted
non-Claude session originated in VS Code.

URI handler:

    vscode://allen-local.agent-brain-failover/open?prompt=<urlencoded>&nonce=<id>

It calls the official Claude Code command `claude-vscode.sidebar.open` with
`{ prompt }` so the resume prompt opens in the Secondary Side Bar (not an
editor tab), waits for the webview to load, re-focuses the side bar view, and
writes a ready marker under
`~/.local/state/agent-brain/vscode-ready/<nonce>.json`. The brain watcher waits
for that marker, then submits the prefilled prompt via Windows keyboard input.
