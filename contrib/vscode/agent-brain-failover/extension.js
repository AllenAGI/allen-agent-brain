// Agent Brain Failover bridge (remote VS Code extension).
// URI shape: vscode://allen-local.agent-brain-failover/open?prompt=<encoded>&nonce=<id>
// It asks the official Claude Code extension to open a fresh side bar session
// with the prompt prefilled, then writes a ready marker under
// ~/.local/state/agent-brain/vscode-ready/<nonce>.json. The brain watcher waits
// for that marker before submitting the prompt with OS-level keyboard input.
const vscode = require('vscode');
const fs = require('fs');
const os = require('os');
const path = require('path');

const STATE_DIR = path.join(os.homedir(), '.local', 'state', 'agent-brain');
const READY_DIR = path.join(STATE_DIR, 'vscode-ready');
const LOG_PATH = path.join(STATE_DIR, 'failover', 'vscode-bridge.log');

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function logLine(message) {
  try {
    fs.mkdirSync(path.dirname(LOG_PATH), { recursive: true });
    fs.appendFileSync(LOG_PATH, `${new Date().toISOString()} ${message}\n`);
  } catch (_) {
    // Logging must never break failover.
  }
}

async function focusSidebarView() {
  // Focus the Claude Code side bar view (not an editor panel). Repeating this
  // after the webview has attached keeps the composer input focused.
  for (const command of ['claudeVSCodeSidebarSecondary.focus', 'claudeVSCodeSidebar.focus']) {
    try {
      await vscode.commands.executeCommand(command);
      return command;
    } catch (_) {
      // Try the other side bar location.
    }
  }
  return '';
}

async function handleOpen(uri) {
  const query = new URLSearchParams(uri.query);
  const prompt = query.get('prompt');
  const nonce = query.get('nonce') || '';
  if (!prompt) {
    return;
  }
  logLine(`open nonce=${nonce} chars=${prompt.length}`);
  try {
    await vscode.commands.executeCommand('claude-vscode.sidebar.open', { prompt });
    // Wait for the fresh side bar webview to load; a short fixed delay was
    // flaky under load and could submit before the composer existed.
    await sleep(2500);
    const focus1 = await focusSidebarView();
    await sleep(1000);
    const focus2 = await focusSidebarView();
    await sleep(500);
    logLine(`focus nonce=${nonce} ${focus1 || '-'} -> ${focus2 || '-'}`);
    if (/^[A-Za-z0-9._-]+$/.test(nonce)) {
      fs.mkdirSync(READY_DIR, { recursive: true });
      const tmp = path.join(READY_DIR, `.${nonce}.${process.pid}.tmp`);
      const target = path.join(READY_DIR, `${nonce}.json`);
      fs.writeFileSync(
        tmp,
        JSON.stringify({ nonce, promptLength: prompt.length, readyAt: Date.now() }) + '\n',
        'utf8',
      );
      fs.renameSync(tmp, target);
    }
    logLine(`ready nonce=${nonce}`);
  } catch (err) {
    logLine(`error nonce=${nonce} ${err && err.stack ? err.stack : String(err)}`);
  }
}

function activate(context) {
  logLine('activated');
  context.subscriptions.push(
    vscode.window.registerUriHandler({
      handleUri(uri) {
        if (uri.path === '/open') {
          return handleOpen(uri);
        }
        return undefined;
      },
    }),
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
