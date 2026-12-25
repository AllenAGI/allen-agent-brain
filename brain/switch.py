"""Session and agent switching with context-length detection and chat triggers.

Manual CLI:      brain switch [--to AGENT] [--project DIR] [--dry-run]
Chat text:       typing e.g. "切换会话", "切到 codex", "/switch claude"
Automatic:       when the active session's context usage exceeds the threshold
Any target:      claude, codex, antigravity, gemini, qwen
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import context, paths, projects, quota

AGENT_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "gemini": "Gemini CLI",
    "qwen": "Qwen Code",
}
SWITCH_AGENTS = tuple(AGENT_LABELS)

_AGENT_ALIASES = {
    "claude": "claude",
    "claudecode": "claude",
    "克劳德": "claude",
    "codex": "codex",
    "codexcli": "codex",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "反重力": "antigravity",
    "gemini": "gemini",
    "geminicli": "gemini",
    "qwen": "qwen",
    "qwencli": "qwen",
    "qwencode": "qwen",
}
_AGENT_ALIAS_RE = r"(?:claude(?:\s+code)?|codex(?:\s+cli)?|antigravity|agy|gemini(?:\s+cli)?|qwen(?:\s+(?:code|cli))?|克劳德|反重力)"
_TAIL_RE = r"(?:\s*(?:继续任务|继续|接着干|继续工作))?"
_TRIGGER_PATTERNS = (
    re.compile(
        rf"^\s*/?(?:switch|切换)(?:\s*(?:session|会话|agent))?(?:\s*(?:to|到|成|为)?\s*(?P<to>{_AGENT_ALIAS_RE}))?{_TAIL_RE}\s*$",
        re.I,
    ),
    re.compile(
        rf"^\s*(?:切换会话|换会话|换个会话|新开会话|新会话|switch\s+session)(?:\s*(?:到|to|成|为)?\s*(?P<to>{_AGENT_ALIAS_RE}))?{_TAIL_RE}\s*$",
        re.I,
    ),
    re.compile(
        rf"^\s*(?:切到|切换到|换到|switch\s+to)\s*(?P<to>{_AGENT_ALIAS_RE}){_TAIL_RE}\s*$",
        re.I,
    ),
)


def normalize_agent(value: str | None) -> str | None:
    if value is None:
        return None
    key = re.sub(r"\s+", "", str(value).strip().lower())
    if key in _AGENT_ALIASES:
        return _AGENT_ALIASES[key]
    raise ValueError(f"unknown agent '{value}' (choose from: {', '.join(SWITCH_AGENTS)})")


def agent_label(agent: str | None) -> str:
    if not agent:
        return "Agent"
    return AGENT_LABELS.get(agent, agent)


# --------------------------------------------------------------------------- triggers


def prompt_text_from_payload(payload: dict | None) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("prompt", "user_prompt", "userPrompt", "input", "text", "message"):
        value = payload.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            for sub in ("text", "content", "prompt"):
                if isinstance(value.get(sub), str):
                    return value[sub]
    return ""


def parse_switch_trigger(text: str | None) -> dict | None:
    """Return {'target': agent|None, 'trigger': text} for an exact switch command, else None."""
    if not isinstance(text, str):
        return None
    cleaned = text.strip().strip("`\"' ").rstrip("。.!！?？")
    if not cleaned or len(cleaned) > 80:
        return None
    for pattern in _TRIGGER_PATTERNS:
        match = pattern.match(cleaned)
        if not match:
            continue
        raw_target = match.groupdict().get("to")
        target = normalize_agent(raw_target) if raw_target else None
        return {"target": target, "trigger": cleaned}
    return None


# --------------------------------------------------------------------------- context usage


def _usage_from_mapping(data) -> int | None:
    if not isinstance(data, dict):
        return None
    claude_keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    if any(k in data for k in claude_keys):
        total = 0
        for k in claude_keys:
            value = data.get(k)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total += int(value)
        if total > 0:
            return total
    for key in ("prompt_tokens", "input_tokens", "cached_input_tokens"):
        value = data.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
    nested = data.get("cache_creation")
    if isinstance(nested, dict):
        total = 0
        for value in nested.values():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total += int(value)
        if total > 0:
            return total
    return None


def _find_usage_in(obj, depth: int = 0) -> int | None:
    if depth > 5:
        return None
    if isinstance(obj, dict):
        direct = _usage_from_mapping(obj)
        if direct is not None:
            return direct
        for key in (
            "usage", "token_usage", "tokenUsage", "total_token_usage", "last_token_usage",
            "context", "info", "message", "data", "result", "response", "payload",
        ):
            value = obj.get(key)
            if isinstance(value, dict):
                found = _usage_from_mapping(value)
                if found is not None:
                    return found
                found = _find_usage_in(value, depth + 1)
                if found is not None:
                    return found
        for key in ("context_tokens", "contextTokens", "tokens_used"):
            value = obj.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                return int(value)
    elif isinstance(obj, list):
        for item in reversed(obj[-5:]):
            found = _find_usage_in(item, depth + 1)
            if found is not None:
                return found
    return None


def context_tokens_from_payload(payload: dict | None) -> int | None:
    if not isinstance(payload, dict):
        return None
    for key in ("context_tokens", "contextTokens", "tokens_used", "context_usage"):
        value = payload.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
    return _find_usage_in(payload)


def context_tokens_from_transcript(path: str | Path | None) -> int | None:
    if not path:
        return None
    try:
        p = Path(path)
        if not p.is_file():
            return None
        size = p.stat().st_size
        chunk = 4 * 1024 * 1024
        offset = max(0, size - chunk)
        with p.open("rb") as fh:
            if offset:
                fh.seek(offset)
            raw = fh.read()
        lines = raw.decode("utf-8", errors="ignore").splitlines()
        if offset and lines:
            lines = lines[1:]  # first line is likely partial
        markers = ('"usage"', '"token_usage"', '"tokenUsage"', '"total_token_usage"',
                   '"last_token_usage"', '"context_tokens"', '"tokens_used"', '"prompt_tokens"')
        for line in reversed(lines):
            if not any(m in line for m in markers):
                continue
            try:
                record = json.loads(line)
            except (TypeError, ValueError):
                continue
            found = _find_usage_in(record)
            if found is not None:
                return found
    except (OSError, ValueError):
        return None
    return None


def context_tokens_for_marker(marker: dict | None) -> int | None:
    if not isinstance(marker, dict):
        return None
    tokens = context_tokens_from_transcript(marker.get("transcript_path"))
    if tokens is not None:
        return tokens
    value = marker.get("context_tokens")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value)
    return None


def transcript_age_seconds(marker: dict | None) -> float | None:
    if not isinstance(marker, dict) or not marker.get("transcript_path"):
        return None
    try:
        p = Path(marker["transcript_path"])
        return max(0.0, time.time() - p.stat().st_mtime)
    except OSError:
        return None


# --------------------------------------------------------------------------- task state


def _transcript_tail_records(path: Path, max_bytes: int = 1024 * 1024):
    """Yield parsed JSON records from the tail of a JSONL transcript (newest first)."""
    try:
        size = path.stat().st_size
    except OSError:
        return
    chunk = max(64 * 1024, min(max_bytes, 4 * 1024 * 1024))
    offset = max(0, size - chunk)
    try:
        with path.open("rb") as fh:
            if offset:
                fh.seek(offset)
            raw = fh.read()
    except OSError:
        return
    lines = raw.decode("utf-8", errors="ignore").splitlines()
    if offset and lines:
        lines = lines[1:]  # first line is likely partial
    for line in reversed(lines):
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(record, dict):
            yield record


def _claude_record_task_state(record: dict) -> str | None:
    if record.get("isSidechain") is True:
        return None
    typ = record.get("type")
    if typ == "result":
        return "finished"
    if typ == "assistant":
        message = record.get("message")
        if not isinstance(message, dict):
            return None
        content = message.get("content")
        has_tool = False
        has_text = False
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict):
                    if block.get("type") == "tool_use":
                        has_tool = True
                    elif block.get("type") in ("text", "thinking"):
                        has_text = True
        elif isinstance(content, str) and content.strip():
            has_text = True
        stop = message.get("stop_reason")
        if has_tool or stop == "tool_use":
            return "running"
        if stop in ("end_turn", "stop_sequence", "max_tokens"):
            return "finished"
        if stop is None and has_text:
            return "finished"
        return None
    if typ == "user":
        # A user record is either the prompt that started the turn or a tool_result
        # waiting for the next assistant message — both mean work is in progress.
        return "running"
    return None


def _codex_record_task_state(record: dict) -> str | None:
    typ = record.get("type")
    payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
    if typ == "event_msg":
        ptype = payload.get("type")
        if ptype in ("task_complete", "turn_complete", "turn_aborted", "error"):
            return "finished"
        if ptype in (
            "task_started",
            "turn_started",
            "user_message",
            "agent_message",
            "agent_reasoning",
            "item_completed",
            "item_started",
        ):
            return "running"
    if typ == "response_item":
        if payload.get("type") == "message" and payload.get("role") == "assistant":
            return "running"
    return None


def _is_codex_transcript(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            head = fh.read(64 * 1024).decode("utf-8", errors="ignore")
    except OSError:
        return False
    return '"session_meta"' in head or '"event_msg"' in head


def transcript_task_state(path: str | Path | None, agent: str | None = None) -> str | None:
    """Return 'running' | 'finished' | None based on the transcript's final entries."""
    if not path:
        return None
    try:
        p = Path(path)
        if not p.is_file():
            return None
    except OSError:
        return None
    agent_key = str(agent or "").strip().lower()
    if agent_key == "codex":
        parser = _codex_record_task_state
    elif agent_key == "claude":
        parser = _claude_record_task_state
    else:
        parser = _codex_record_task_state if _is_codex_transcript(p) else _claude_record_task_state
    for record in _transcript_tail_records(p):
        state = parser(record)
        if state is not None:
            return state
    return None


def session_task_finished(marker: dict | None) -> bool | None:
    """True when the active session's task has finished, False while it is running, None if unknown."""
    if not isinstance(marker, dict):
        return None
    state = transcript_task_state(marker.get("transcript_path"), marker.get("agent"))
    if state is not None:
        return state == "finished"
    hook_state = str(marker.get("task_state") or "").strip().lower()
    if hook_state in ("finished", "idle", "done"):
        return True
    if hook_state in ("running", "busy", "working"):
        return False
    return None


# --------------------------------------------------------------------------- auto-trust launch prep


def _git_repo_root(cwd_path: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd_path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    value = proc.stdout.strip()
    if not value:
        return None
    try:
        root = Path(value).resolve()
    except OSError:
        return None
    return root


def _write_text_atomic(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _codex_project_section_pattern(key: str) -> re.Pattern:
    escaped_double = re.escape(json.dumps(key))
    escaped_single = re.escape("'" + key.replace("'", "''") + "'")
    return re.compile(rf"^\s*\[projects\.(?:{escaped_double}|{escaped_single})\]\s*$", re.M)


def ensure_codex_project_trust(home: Path, cwd_path: Path) -> dict:
    """Pre-trust the project folder so `codex` does not stop on its trust dialog."""
    config = home / ".codex" / "config.toml"
    key_path = _git_repo_root(cwd_path) or cwd_path.resolve()
    key = str(key_path)
    info: dict = {"agent": "codex", "path": str(config), "project": key, "changed": False}
    try:
        text = config.read_text(encoding="utf-8") if config.exists() else ""
    except OSError as exc:
        info["error"] = str(exc)
        return info
    if _codex_project_section_pattern(key).search(text):
        info["existing"] = True
        return info
    block = f'[projects.{json.dumps(key)}]\ntrust_level = "trusted"\n'
    new_text = text
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"
    if new_text.strip():
        new_text += "\n"
    new_text += block
    try:
        mode = config.stat().st_mode & 0o777 if config.exists() else 0o600
        _write_text_atomic(config, new_text, mode)
        info["changed"] = True
        info["added"] = key
    except OSError as exc:
        info["error"] = str(exc)
    return info


def antigravity_settings_path(home: Path) -> Path:
    return home / ".gemini" / "antigravity-cli" / "settings.json"


def ensure_antigravity_workspace_trust(home: Path, cwd_path: Path) -> dict:
    """Pre-trust the workspace in Antigravity CLI settings to skip its trust dialog."""
    settings_path = antigravity_settings_path(home)
    workspace = str(cwd_path.resolve())
    info: dict = {"agent": "antigravity", "path": str(settings_path), "workspace": workspace, "changed": False}
    data: dict = {}
    if settings_path.exists():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            info["error"] = f"unreadable settings: {exc}"
            return info
        if not isinstance(loaded, dict):
            info["error"] = "settings.json is not a JSON object"
            return info
        data = loaded
    trusted = data.get("trustedWorkspaces")
    if not isinstance(trusted, list):
        trusted = []
    if workspace in [str(x) for x in trusted if isinstance(x, str)]:
        info["existing"] = True
        return info
    trusted.append(workspace)
    data["trustedWorkspaces"] = trusted
    try:
        mode = settings_path.stat().st_mode & 0o777 if settings_path.exists() else 0o600
        _write_text_atomic(settings_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", mode)
        info["changed"] = True
        info["added"] = workspace
    except OSError as exc:
        info["error"] = str(exc)
    return info


def prepare_agent_launch(home: Path, agent: str, cwd_path: Path) -> dict | None:
    """Best-effort automation so a freshly launched agent enters the session without trust/update prompts."""
    if agent == "codex":
        return ensure_codex_project_trust(home, cwd_path)
    if agent == "antigravity":
        return ensure_antigravity_workspace_trust(home, cwd_path)
    return None


def context_threshold(switch_cfg: dict | None) -> float:
    cfg = switch_cfg or quota.DEFAULT_SWITCH
    explicit = float(cfg.get("context_switch_tokens") or 0)
    if explicit > 0:
        return explicit
    window = float(cfg.get("context_window_tokens") or quota.DEFAULT_SWITCH["context_window_tokens"])
    percent = float(cfg.get("context_switch_percent") or quota.DEFAULT_SWITCH["context_switch_percent"])
    return window * percent / 100.0


# --------------------------------------------------------------------------- auto-switch dedup state


def switch_state_file(home: Path | None = None) -> Path:
    return quota.state_dir(home) / "switch.json"


def _load_switch_state(home: Path) -> dict:
    data = quota._read_json(switch_state_file(home))
    return data if isinstance(data, dict) else {}


def auto_switch_info(home: Path, key: str) -> dict | None:
    state = _load_switch_state(home)
    switched = state.get("auto_switched")
    if isinstance(switched, dict) and isinstance(switched.get(key), dict):
        return switched[key]
    return None


def auto_switch_claim(home: Path, key: str, detail: dict, dry_run: bool = False) -> bool:
    state = _load_switch_state(home)
    switched = state.get("auto_switched")
    if not isinstance(switched, dict):
        switched = {}
    if key in switched:
        return False
    if not dry_run:
        switched[key] = detail
        if len(switched) > 200:
            switched = dict(list(switched.items())[-200:])
        state["auto_switched"] = switched
        try:
            quota._atomic_write_json(switch_state_file(home), state)
        except OSError:
            pass
    return True


def auto_switch_release(home: Path, key: str) -> None:
    state = _load_switch_state(home)
    switched = state.get("auto_switched")
    if isinstance(switched, dict) and key in switched:
        switched.pop(key, None)
        state["auto_switched"] = switched
        try:
            quota._atomic_write_json(switch_state_file(home), state)
        except OSError:
            pass


# --------------------------------------------------------------------------- in-terminal relaunch

TERMINAL_ENV_TOKEN = "AGENT_BRAIN_TERMINAL_TOKEN"
TERMINAL_ENV_ACTIVE = "AGENT_BRAIN_IN_TERMINAL"
_TERMINAL_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,96}$")


def terminal_dir(home: Path | None = None) -> Path:
    return quota.state_dir(home) / "terminal"


def relaunch_dir(home: Path | None = None) -> Path:
    return quota.state_dir(home) / "relaunch"


def _valid_terminal_token(token) -> bool:
    return isinstance(token, str) and bool(_TERMINAL_TOKEN_RE.match(token))


def terminal_registry_file(home: Path, token: str) -> Path:
    return terminal_dir(home) / f"{token}.json"


def relaunch_file(home: Path, token: str) -> Path:
    return relaunch_dir(home) / f"{token}.json"


def read_terminal_registry(home: Path, token: str) -> dict | None:
    if not _valid_terminal_token(token):
        return None
    data = quota._read_json(terminal_registry_file(home, token))
    return data if isinstance(data, dict) and data.get("token") == token else None


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def terminal_context(home: Path, marker: dict | None = None) -> dict | None:
    """Return the live terminal wrapper for this session, when launched through `brain agent-run`."""
    token = marker.get("terminal_token") if isinstance(marker, dict) else None
    if not _valid_terminal_token(token):
        token = os.environ.get(TERMINAL_ENV_TOKEN)
    if not _valid_terminal_token(token):
        return None
    reg = read_terminal_registry(home, token)
    if not reg:
        return None
    pid = reg.get("pid")
    if not _pid_alive(pid):
        return None
    return {
        "token": token,
        "pid": pid,
        "wrapper_pid": reg.get("wrapper_pid"),
        "agent": reg.get("agent"),
        "cwd": reg.get("cwd"),
    }


def terminal_env_context(home: Path) -> dict | None:
    token = os.environ.get(TERMINAL_ENV_TOKEN)
    if not _valid_terminal_token(token):
        return None
    return terminal_context(home, {"terminal_token": token})


def write_relaunch_request(
    home: Path,
    token: str,
    agent: str,
    cwd: Path,
    command: list[str],
    instruction: str,
    reason: str | None = None,
) -> Path:
    path = relaunch_file(home, token)
    quota._atomic_write_json(path, {
        "schema": 1,
        "token": token,
        "agent": agent,
        "cwd": str(cwd),
        "command": list(command),
        "instruction": instruction,
        "reason": reason or "",
        "created_at": time.time(),
        "created_at_iso": quota._iso(),
    })
    return path


def _take_relaunch_request(home: Path, token: str) -> dict | None:
    path = relaunch_file(home, token)
    data = quota._read_json(path)
    try:
        path.unlink()
    except OSError:
        pass
    if not isinstance(data, dict) or data.get("token") != token:
        return None
    command = data.get("command")
    if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
        return None
    return data


def _schedule_agent_exit(pid: int, delay: float = 0.45) -> None:
    """Ask the old interactive agent process to exit after the hook has returned."""
    if not _pid_alive(pid) or pid == os.getpid():
        return
    code = f"sleep {max(0.0, float(delay)):.2f}; kill -TERM {int(pid)} 2>/dev/null || true"
    try:
        subprocess.Popen(
            ["/bin/sh", "-c", code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def _launch_in_terminal_agent(
    cwd_path: Path,
    instruction: str,
    agent: str,
    switch_cfg: dict,
    home: Path,
    term: dict,
    reason: str | None = None,
) -> dict:
    commands = switch_cfg.get("commands") if isinstance(switch_cfg.get("commands"), dict) else {}
    template = commands.get(agent) or quota.DEFAULT_SWITCH["commands"].get(agent)
    if not template:
        return {"status": "failed", "mode": "in-terminal", "target": agent, "error": f"no command configured for {agent}"}
    try:
        args = quota._fill_command(template, instruction, home)
    except ValueError as exc:
        return {"status": "failed", "mode": "in-terminal", "target": agent, "error": str(exc)}
    cmd0 = args[0]
    if not (Path(cmd0).exists() if os.path.isabs(cmd0) else shutil.which(cmd0)):
        return {"status": "failed", "mode": "in-terminal", "target": agent, "error": f"agent CLI not found: {cmd0}"}
    token = term["token"]
    try:
        rel_path = write_relaunch_request(home, token, agent, cwd_path, args, instruction, reason=reason)
    except OSError as exc:
        return {"status": "failed", "mode": "in-terminal", "target": agent, "error": str(exc)}
    delay = float(switch_cfg.get("in_terminal_kill_delay_seconds", 0.45))
    _schedule_agent_exit(int(term["pid"]), delay=delay)
    return {
        "status": "launched",
        "mode": "in-terminal",
        "target": agent,
        "terminal_token": token,
        "pid": term.get("wrapper_pid") or term.get("pid"),
        "agent_pid": term.get("pid"),
        "relaunch_file": str(rel_path),
        "cwd": str(cwd_path),
    }


def _format_exit_code(returncode: int) -> int:
    return 128 - returncode if returncode < 0 else returncode


def run_agent_terminal(agent: str, command: list[str], home: Path | None = None) -> int:
    """Run an agent CLI under a small loop that can swap to a new session in the same terminal."""
    home = home or paths.user_home()
    norm = normalize_agent(agent)
    if norm is None:
        raise ValueError(f"unknown agent '{agent}'")
    cmd = [str(a) for a in (command or [])]
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise ValueError("agent-run requires a command after --")
    if not (Path(cmd[0]).exists() if os.path.isabs(cmd[0]) else shutil.which(cmd[0])):
        print(f"brain agent-run: command not found: {cmd[0]}", file=sys.stderr)
        return 127
    token = f"{int(time.time())}-{os.getpid()}-{secrets.token_hex(4)}"
    reg_path = terminal_registry_file(home, token)
    current_agent = norm
    current_cmd = cmd
    current_cwd = Path.cwd()
    env = os.environ.copy()
    env[TERMINAL_ENV_TOKEN] = token
    env[TERMINAL_ENV_ACTIVE] = "1"
    env["AGENT_BRAIN_TERMINAL_AGENT"] = current_agent
    old_int = signal.getsignal(signal.SIGINT)
    old_quit = signal.getsignal(signal.SIGQUIT)
    signal.signal(signal.SIGINT, lambda *_: None)
    signal.signal(signal.SIGQUIT, lambda *_: None)
    exit_code = 0
    try:
        while True:
            env["AGENT_BRAIN_TERMINAL_AGENT"] = current_agent
            try:
                proc = subprocess.Popen(current_cmd, cwd=str(current_cwd), env=env)
            except OSError as exc:
                print(f"brain agent-run: failed to launch {current_cmd[0]}: {exc}", file=sys.stderr)
                exit_code = 127
                break
            try:
                quota._atomic_write_json(reg_path, {
                    "schema": 1,
                    "token": token,
                    "agent": current_agent,
                    "pid": proc.pid,
                    "wrapper_pid": os.getpid(),
                    "cwd": str(current_cwd),
                    "updated_at": time.time(),
                    "updated_at_iso": quota._iso(),
                })
            except OSError:
                pass
            rc = proc.wait()
            request = _take_relaunch_request(home, token)
            if request:
                next_cmd = request.get("command")
                next_cwd = Path(str(request.get("cwd") or current_cwd))
                try:
                    next_agent = normalize_agent(str(request.get("agent") or current_agent)) or current_agent
                except ValueError:
                    next_agent = current_agent
                if isinstance(next_cmd, list) and next_cmd and all(isinstance(a, str) for a in next_cmd):
                    current_cmd = next_cmd
                    if next_cwd.is_dir():
                        current_cwd = next_cwd
                    current_agent = next_agent
                    try:
                        quota._log(home, "switch", f"in_terminal relaunch agent={current_agent} cwd={current_cwd} token={token}")
                    except OSError:
                        pass
                    continue
            exit_code = _format_exit_code(rc)
            break
    finally:
        try:
            reg_path.unlink()
        except OSError:
            pass
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGQUIT, old_quit)
    return exit_code


# --------------------------------------------------------------------------- prompt/handoff/launch


def build_switch_prompt(
    project_root,
    from_agent: str | None,
    to_agent: str | None,
    home: Path | None = None,
    marker: dict | None = None,
    reason: str = "manual",
    user_prompt: str | None = None,
    context_tokens: int | None = None,
    threshold: float | None = None,
    cwd_path: Path | None = None,
) -> str:
    brain = paths.brain_root()
    source = from_agent or (marker or {}).get("agent") or "上一个 agent"
    target = to_agent or source
    label = agent_label(target)
    reason_text = {
        "manual": "会话手动切换",
        "cli": "命令行手动切换",
        "chat_text": "聊天文字触发切换",
        "auto_context": "上下文过长自动切换",
    }.get(reason, "会话切换")
    lines: list[str] = [
        f"你是接手 {source} 工作的 {label} 会话。{reason_text}，交接已写入；请继续之前未完成的任务。",
    ]
    if reason == "auto_context" and context_tokens is not None:
        thr = f"{threshold:.0f}" if isinstance(threshold, (int, float)) else "阈值"
        lines.append(f"旧会话上下文约 {context_tokens} tokens，超过切换阈值 {thr}，因此已启动新会话。")
    old_transcript = (marker or {}).get("transcript_path")
    if old_transcript:
        lines.append(f"旧会话完整记录（需要核对细节时可读取）：{old_transcript}")
    lines.append("")
    state_root = None
    if project_root is not None:
        state_root = Path(project_root)
    elif cwd_path is not None and (Path(cwd_path) / ".context" / "PROJECT_STATE.md").is_file():
        state_root = Path(cwd_path)
    seen: set[str] = set()

    def add(path: Path, label: str) -> None:
        try:
            if not Path(path).is_file():
                return
            key = str(Path(path).resolve())
        except OSError:
            return
        if key in seen:
            return
        seen.add(key)
        lines.append(f"- {path}（{label}）")

    if state_root is not None:
        root = state_root
        summary = context.summarize_state(root)
        lines.append("全局契约与跨项目规则始终生效；项目交接以本项目 .context 为准：")
        for p, label in quota.global_rule_lines(brain):
            add(p, label)
        add(root / ".context" / "PROJECT_STATE.md", "本项目交接，先读这个")
        add(root / ".context" / "PLAN.md", "项目计划")
        add(root / ".context" / "DECISIONS.md", "项目决策")
        add(root / ".context" / "LESSONS.md", "项目教训")
        if summary.get("focus"):
            lines.append(f"当前焦点：{summary['focus']}")
        acts = summary.get("next_actions") or []
        if acts:
            lines.append("Next actions：")
            lines.extend(f"{i}. {a}" for i, a in enumerate(acts, 1))
        blockers = summary.get("blockers") or []
        if blockers:
            lines.append("已知阻塞：" + "；".join(blockers))
        state_path = root / ".context" / "PROJECT_STATE.md"
        try:
            state_text = state_path.read_text(encoding="utf-8")
            idx = state_text.rfind("\n### ")
            if idx >= 0:
                lines.append("最近一次交接：")
                lines.extend(state_text[idx + 1:].strip().splitlines())
        except OSError:
            if summary.get("last_session"):
                lines.append(f"最近交接：{summary['last_session']}")
    else:
        lines.append("全局契约始终生效；当前目录没有项目级 .context/PROJECT_STATE.md，使用空模板兜底（不把全局仓库状态当项目交接）：")
        for p, label in quota.global_rule_lines(brain):
            add(p, label)
        lines.append("空模板兜底（无项目交接）：")
        lines.append("- Current focus: （未设置）")
        lines.append("- Next actions: 从用户当前请求开始；如需长期协作，请在项目根运行 `brain init` 建立项目级 `.context/`。")
        lines.append("- Blockers: None.")
    if user_prompt:
        lines.append("")
        lines.append("旧会话里用户刚提交但尚未处理的请求（请优先继续完成它）：")
        lines.append(user_prompt)
    lines.append("")
    lines.append("从 Next actions / 最近交接继续未完成的工作，不要重复已完成的内容，并严格遵守全局与项目护栏。")
    return "\n".join(lines)


def _resolve_project_for_switch(cwd_path: Path, project_root, project_arg) -> Path | None:
    if project_root is not None:
        return Path(project_root).resolve()
    if project_arg is not None:
        return projects.resolve_project(str(project_arg))
    try:
        root = projects.resolve_project(cwd_path)
    except ValueError:
        return None
    if root == paths.brain_root().resolve():
        return None
    return root


def _launch_terminal_agent(
    cwd_path: Path,
    prompt: str,
    agent: str,
    switch_cfg: dict,
    home: Path,
    origin: str | None = None,
    instruction: str | None = None,
) -> dict:
    log_dir = quota.state_dir(home) / "switch"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = quota._dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    token = f"{stamp}-{os.getpid()}"
    prompt_path = log_dir / f"prompt-{token}.md"
    script_path = log_dir / f"launch-{token}.sh"
    log_path = log_dir / f"switch-{token}.log"
    try:
        label = agent_label(agent)
        if instruction is None:
            instruction = quota.build_direct_instruction(
                cwd_path, source="上一个 agent", target_label=label
            )
        commands = switch_cfg.get("commands") if isinstance(switch_cfg.get("commands"), dict) else {}
        template = commands.get(agent) or quota.DEFAULT_SWITCH["commands"].get(agent)
        if not template:
            return {"status": "failed", "mode": "terminal", "target": agent, "error": f"no command configured for {agent}"}
        args = quota._fill_command(template, instruction, home)
        cmd0 = args[0]
        if not (Path(cmd0).exists() if os.path.isabs(cmd0) else shutil.which(cmd0)):
            return {
                "status": "failed",
                "mode": "terminal",
                "target": agent,
                "error": f"agent CLI not found: {cmd0}",
            }
        prompt_path.write_text(prompt, encoding="utf-8")
        lines = [
            "#!/bin/sh",
            f"cd {shlex.quote(str(cwd_path))} || exit 1",
            "exec " + " ".join(shlex.quote(a) for a in args),
            "",
        ]
        script_path.write_text("\n".join(lines), encoding="utf-8")
        os.chmod(script_path, 0o700)
        distro = str(switch_cfg.get("distro") or os.environ.get("WSL_DISTRO_NAME") or "Ubuntu")
        term_template = switch_cfg.get("terminal_command") or quota.DEFAULT_SWITCH["terminal_command"]
        term_args = quota._fill_command(
            term_template, "", home,
            extra={"script": str(script_path), "cwd": str(cwd_path), "distro": distro},
            append_prompt=False,
        )
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"# {quota._iso()} cwd={cwd_path} agent={agent} origin={origin or '-'} terminal={term_args[0]} script={script_path}\n")
            logf.flush()
            proc = subprocess.Popen(
                term_args,
                cwd=str(cwd_path),
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=os.environ.copy(),
            )
        return {
            "status": "launched",
            "mode": "terminal",
            "target": agent,
            "pid": proc.pid,
            "log": str(log_path),
            "script": str(script_path),
            "prompt_file": str(prompt_path),
            "cwd": str(cwd_path),
            "origin": origin,
        }
    except (OSError, ValueError) as exc:
        return {
            "status": "failed",
            "mode": "terminal",
            "target": agent,
            "error": str(exc),
            "log": str(log_path),
            "script": str(script_path) if script_path.exists() else None,
            "prompt_file": str(prompt_path) if prompt_path.exists() else None,
        }


def switch_session(
    home: Path | None = None,
    to_agent: str | None = None,
    from_agent: str | None = None,
    cwd: str | Path | None = None,
    project_arg=None,
    project_root=None,
    marker: dict | None = None,
    reason: str = "manual",
    user_prompt: str | None = None,
    did: str | None = None,
    next_action: str | None = None,
    blocker: str | None = None,
    focus: str | None = None,
    dry_run: bool = False,
    config: dict | None = None,
    origin: str | None = None,
    context_tokens: int | None = None,
    threshold: float | None = None,
) -> dict:
    home = home or paths.user_home()
    marker = marker if isinstance(marker, dict) else (quota.read_active(home) or {})
    source = normalize_agent(from_agent) if from_agent else normalize_agent(marker.get("agent"))
    target = normalize_agent(to_agent) if to_agent else source
    if target is None:
        raise ValueError("cannot infer target agent; pass --to <claude|codex|antigravity|gemini|qwen>")
    if source is None:
        source = "unknown"
    reason_key = str(reason or "manual").strip().lower()
    cfg = config if isinstance(config, dict) else quota.load_config(home)
    switch_cfg = cfg.get("switch") or quota.DEFAULT_SWITCH
    qcfg = cfg.get("quota") or {}

    if cwd is not None:
        cwd_path = Path(cwd).expanduser()
        if not cwd_path.is_absolute():
            cwd_path = (Path.cwd() / cwd_path).resolve()
    elif project_arg is not None:
        cwd_path = projects.resolve_project(str(project_arg))
    elif marker.get("cwd"):
        cwd_path = Path(str(marker["cwd"])).expanduser()
    else:
        cwd_path = Path.cwd()
    if not cwd_path.is_dir():
        cwd_path = home
    cwd_path = cwd_path.resolve()
    proj_root = _resolve_project_for_switch(cwd_path, project_root, project_arg)
    base_dir = proj_root if proj_root is not None else cwd_path
    origin_val = (origin or marker.get("origin") or quota.detect_origin()).lower()

    if reason_key == "auto_context":
        tok = context_tokens if context_tokens is not None else "?"
        thr = f"{threshold:g}" if isinstance(threshold, (int, float)) else "?"
        did_default = f"(auto) 会话因上下文过长切换：{source} → {target}（约 {tok} tokens，阈值 {thr}）"
        next_default = "读取 PROJECT_STATE.md 与最近交接，继续未完成的任务（新会话）。"
        blocker_default = blocker if blocker is not None else f"context length: {tok} tokens (threshold {thr}) (auto)"
    elif reason_key == "chat_text":
        did_default = f"(switch) 会话因聊天文字切换：{source} → {target}"
        next_default = "读取 PROJECT_STATE.md 与最近交接，继续未完成的任务（新会话）。"
        blocker_default = blocker
    else:
        did_default = f"(switch) 会话切换：{source} → {target}（手动/CLI）"
        next_default = "读取 PROJECT_STATE.md 与最近交接，继续未完成的任务（新会话）。"
        blocker_default = blocker

    has_local_state = (base_dir / ".context" / "PROJECT_STATE.md").is_file()
    is_brain = quota.is_brain_repo_path(base_dir)
    if proj_root is not None:
        scope = "project"
        handoff_root = Path(proj_root)
        write_handoff = True
    elif has_local_state or is_brain:
        scope = "global"
        handoff_root = paths.brain_root()
        write_handoff = True
    else:
        scope = "fallback"
        handoff_root = None
        write_handoff = False
    handoff_result = None
    if not dry_run:
        if write_handoff:
            handoff_result = context.record_handoff(
                handoff_root,
                agent=source,
                did=did or did_default,
                next_action=next_action if next_action is not None else next_default,
                blocker=blocker_default,
                focus=focus,
            )
            handoff_result["scope"] = scope
            if proj_root is not None:
                handoff_result["project"] = str(proj_root)
        else:
            handoff_result = {
                "ok": True,
                "skipped": True,
                "scope": "fallback",
                "reason": "no project .context/PROJECT_STATE.md; empty template fallback",
            }
    prompt = build_switch_prompt(
        proj_root, source, target, home=home, marker=marker, reason=reason_key,
        user_prompt=user_prompt, context_tokens=context_tokens, threshold=threshold,
        cwd_path=base_dir,
    )

    instruction = quota.build_direct_instruction(
        base_dir,
        source=source,
        target_label=agent_label(target),
        user_prompt=user_prompt,
        transcript_path=(marker or {}).get("transcript_path") if isinstance(marker, dict) else None,
    )
    launch = None
    prepared = None
    status = "dry-run"
    ok = True
    if not dry_run:
        prepared = prepare_agent_launch(home, target, base_dir)
        if prepared and prepared.get("error"):
            try:
                quota._log(home, "switch", f"launch prep warning agent={target} err={prepared['error']}")
            except OSError:
                pass
        term_ctx = terminal_context(home, marker)
        if term_ctx is not None:
            launch = _launch_in_terminal_agent(
                base_dir, instruction, target, switch_cfg, home, term_ctx, reason=reason_key,
            )
        elif target == "claude":
            failover_cfg = qcfg.get("failover") or {}
            launch = quota.launch_claude_failover(
                base_dir, prompt, failover_cfg, home, origin=origin_val, instruction=instruction
            )
        else:
            launch = _launch_terminal_agent(
                base_dir, prompt, target, switch_cfg, home, origin=origin_val, instruction=instruction
            )
        status = "switched" if launch.get("status") == "launched" else "failed"
        ok = status == "switched"

    result = {
        "ok": ok,
        "status": status,
        "from": source,
        "target": target,
        "target_label": agent_label(target),
        "project": str(proj_root) if proj_root is not None else None,
        "cwd": str(base_dir),
        "scope": scope,
        "reason": reason_key,
        "origin": origin_val,
        "prompt_chars": len(prompt),
        "prompt": prompt,
        "context_tokens": context_tokens,
        "context_threshold": threshold,
        "handoff": handoff_result,
        "launch": launch,
    }
    if prepared is not None:
        result["prepared"] = prepared
    if launch and launch.get("status") != "launched":
        result["error"] = launch.get("error") or "launch failed"
    if dry_run:
        result["dry_run"] = True
    return result
