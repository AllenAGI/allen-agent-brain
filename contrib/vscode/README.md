# VS Code failover bridge

`brain watch-quota` needs a tiny remote VS Code extension to open Claude Code in
the **original VS Code window's Secondary Side Bar** (instead of an editor tab)
and to report when the prefilled prompt is ready to submit.

- Source of truth: `contrib/vscode/agent-brain-failover/`
- Extension ID: `allen-local.agent-brain-failover`
- Build VSIX (stdlib only):
  ```bash
  python3 contrib/vscode/build_vsix.py /tmp/agent-brain-failover.vsix
  ```
- Install/upgrade in WSL's VS Code server (use the executable matching your
  installed server):
  ```bash
  ~/.vscode-server/code-*/ ext install --force /tmp/agent-brain-failover.vsix
  ```
- Reload every VS Code window that was already open before installing/upgrading
  (`Developer: Reload Window`). Newly opened windows load the extension
  automatically.

The extension handles
`vscode://allen-local.agent-brain-failover/open?prompt=<encoded>&nonce=<id>`,
calls `claude-vscode.sidebar.open` with `{ prompt }`, waits for the side bar
webview to finish loading, re-focuses the Claude side bar view (twice, so the
composer input is active) and writes
`~/.local/state/agent-brain/vscode-ready/<nonce>.json`. The watcher then
focuses the matching VS Code window and sends Ctrl+Enter to submit.

After upgrading the extension, reload every already-open VS Code window
(`Developer: Reload Window`) so it loads the new extension code.
