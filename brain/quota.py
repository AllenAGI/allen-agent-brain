"""Quota-aware guard, watcher, fallback handoff and Claude-only failover."""

from __future__ import annotations

import copy
import datetime as _dt
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from . import context, paths, projects

DEFAULT_QUOTA = {
    "command": ["ai-capacity", "--json"],
    "warn_below": 0,
    "critical_below": 0,
    "exhausted_below": 0,
    "poll_seconds": 30,
    "active_max_age_seconds": 7200,
    "failover": {
        "enabled": True,
        "target": "claude",
        "min_target_remaining": 5,
        "mode": "auto",
        "command": ["claude", "{prompt}"],
        "background_command": ["claude", "-p", "--permission-mode", "acceptEdits", "{prompt}"],
        "terminal_command": [
            "wt.exe", "-w", "-1", "new-tab",
            "wsl.exe", "-d", "{distro}", "--", "bash", "{script}",
        ],
        "vscode_focus_command": [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", "{script}", "{title}",
        ],
        "vscode_uri_command": [
            "powershell.exe", "-NoProfile", "-Command", "Start-Process '{uri}'",
        ],
        "vscode_uri_template": (
            "vscode://allen-local.agent-brain-failover/open?prompt={prompt}&nonce={nonce}"
        ),
        "vscode_ready_timeout_seconds": 10,
        "vscode_submit_command": [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", "{script}", "{title}",
        ],
    },
}


DEFAULT_SWITCH = {
    "enabled": True,
    "auto": True,
    "context_window_tokens": 1000000,
    "context_switch_percent": 80,
    "context_switch_tokens": 600000,
    "auto_context_idle_seconds": 5,
    "commands": {
        "claude": ["claude", "{prompt}"],
        "codex": [
            "codex",
            "--dangerously-bypass-hook-trust",
            "-c",
            "check_for_update_on_startup=false",
            "{prompt}",
        ],
        "antigravity": ["agy", "-i", "{prompt}"],
        "gemini": ["gemini", "--skip-trust", "-i", "{prompt}"],
        "qwen": ["qwen", "-i", "{prompt}"],
    },
    "terminal_command": [
        "wt.exe", "-w", "-1", "new-tab",
        "wsl.exe", "-d", "{distro}", "--", "bash", "{script}",
    ],
}



# --------------------------------------------------------------------------- config


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def config_file(home: Path | None = None) -> Path:
    return paths.config_dir(home) / "config.json"


def load_config(home: Path | None = None) -> dict:
    home = home or paths.user_home()
    cfg = {
        "schema": 1,
        "quota": copy.deepcopy(DEFAULT_QUOTA),
        "switch": copy.deepcopy(DEFAULT_SWITCH),
    }
    path = config_file(home)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"{path}: unreadable config ({exc})")
        if not isinstance(data, dict):
            raise ValueError(f"{path}: config must be a JSON object")
        cfg = _deep_merge(cfg, data)
    return cfg


# --------------------------------------------------------------------------- state paths


def state_dir(home: Path | None = None) -> Path:
    return (home or paths.user_home()) / ".local" / "state" / "agent-brain"


def active_file(home: Path | None = None) -> Path:
    return state_dir(home) / "active.json"


def watch_state_file(home: Path | None = None) -> Path:
    return state_dir(home) / "watch.json"


def preinv_state_file(home: Path | None = None) -> Path:
    return state_dir(home) / "preinv.json"


def _iso(ts: float | None = None) -> str:
    return _dt.datetime.fromtimestamp(ts if ts is not None else time.time()).isoformat(timespec="seconds")


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def read_active(home: Path | None = None) -> dict | None:
    data = _read_json(active_file(home))
    return data if isinstance(data, dict) else None


def write_active(home: Path, record: dict) -> None:
    _atomic_write_json(active_file(home), record)


def _read_watch_state(home: Path) -> dict:
    data = _read_json(watch_state_file(home))
    if not isinstance(data, dict):
        return {}
    return data


def _write_watch_state(home: Path, state: dict) -> None:
    _atomic_write_json(watch_state_file(home), state)


def _read_preinv_state(home: Path) -> dict:
    data = _read_json(preinv_state_file(home))
    return data if isinstance(data, dict) else {}


def _preinv_claim(home: Path, conversation: str, level: str, dry_run: bool = False) -> bool:
    """True when this conversation has not yet been warned at this level (prevents per-model-call repeats)."""
    state = _read_preinv_state(home)
    convs = state.get("conversations")
    if not isinstance(convs, dict):
        convs = {}
    if convs.get(conversation) == level:
        return False
    if not dry_run:
        convs[conversation] = level
        if len(convs) > 200:
            # keep the most recent 200 entries (insertion order)
            convs = dict(list(convs.items())[-200:])
        state["conversations"] = convs
        try:
            _atomic_write_json(preinv_state_file(home), state)
        except OSError:
            pass
    return True


def _preinv_clear(home: Path, conversation: str) -> None:
    state = _read_preinv_state(home)
    convs = state.get("conversations")
    if isinstance(convs, dict) and conversation in convs:
        convs.pop(conversation, None)
        state["conversations"] = convs
        try:
            _atomic_write_json(preinv_state_file(home), state)
        except OSError:
            pass


def _log(home: Path, name: str, message: str) -> None:
    d = state_dir(home)
    d.mkdir(parents=True, exist_ok=True)
    line = f"{_iso()} [{name}] {message}\n"
    with open(d / f"{name}.log", "a", encoding="utf-8") as fh:
        fh.write(line)


# --------------------------------------------------------------------------- quota data


def _resolve_exe(name: str, home: Path) -> str:
    if os.sep in name or (os.altsep and os.altsep in name) or name.startswith("."):
        p = Path(name).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        return str(p) if p.exists() else name
    found = shutil.which(name)
    if found:
        return found
    for candidate in (
        home / ".local" / "bin" / name,
        home / ".local" / "nodejs" / "current" / "bin" / name,
    ):
        if candidate.exists():
            return str(candidate)
    low = name.lower()
    if low == "wt.exe":
        for candidate in sorted(Path("/mnt/c/Users").glob("*/AppData/Local/Microsoft/WindowsApps/wt.exe")):
            if candidate.exists():
                return str(candidate)
    if low in ("wsl.exe", "cmd.exe"):
        candidate = Path("/mnt/c/Windows/System32") / low
        if candidate.exists():
            return str(candidate)
    if low == "powershell.exe":
        candidate = Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
        if candidate.exists():
            return str(candidate)
    if low == "code":
        for candidate in sorted(Path("/mnt/c/Users").glob("*/AppData/Local/Programs/Microsoft VS Code/bin/code")):
            if candidate.exists():
                return str(candidate)
    return name


def run_quota_json(cfg: dict, home: Path, force: bool = False) -> tuple[dict | None, str | None]:
    quota_cfg = cfg.get("quota", {}) if isinstance(cfg, dict) else {}
    cmd = quota_cfg.get("command", DEFAULT_QUOTA["command"])
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    if not isinstance(cmd, list) or not cmd:
        return None, "quota.command must be a non-empty list"
    argv = [str(x) for x in cmd]
    if force and "--force" not in argv:
        argv.append("--force")
    argv[0] = _resolve_exe(argv[0], home)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=25)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"quota command failed: {exc}"
    if proc.returncode != 0:
        return None, f"quota command exited {proc.returncode}: {proc.stderr.strip()[:200]}"
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, f"quota output is not JSON: {exc}"
    if not isinstance(data, dict):
        return None, "quota output must be a JSON object"
    return data, None


def _collect_remaining(obj) -> list[float]:
    values: list[float] = []

    def walk(x):
        if isinstance(x, dict):
            rp = x.get("remaining_percent")
            if isinstance(rp, (int, float)) and not isinstance(rp, bool):
                values.append(float(rp))
            for v in x.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return values


def _clamp(values: list[float]) -> float | None:
    if not values:
        return None
    return max(0.0, min(100.0, min(values)))


def extract_remaining(data: dict, agent: str) -> float | None:
    """Minimum remaining percent relevant to the currently active account of `agent`."""
    agent = (agent or "").strip().lower()
    if agent == "codex":
        accounts = data.get("codex")
        if not isinstance(accounts, list) or not accounts:
            return None
        acct = next((a for a in accounts if isinstance(a, dict) and a.get("active")), accounts[0])
        if not isinstance(acct, dict):
            return None
        values = _collect_remaining(acct)
        if acct.get("limit_reached"):
            return 0.0
        if acct.get("error") and not values:
            return None
        return _clamp(values)
    slot = data.get(agent)
    if slot is None:
        return None
    values = _collect_remaining(slot)
    if isinstance(slot, dict) and slot.get("error") and not values:
        return None
    return _clamp(values)


def query_remaining(agent: str, cfg: dict, home: Path, force: bool = False) -> tuple[float | None, str | None]:
    data, error = run_quota_json(cfg, home, force=force)
    if error:
        return None, error
    assert data is not None
    return extract_remaining(data, agent), None


def fmt_pct(value: float) -> str:
    if abs(value - round(value)) < 0.05:
        return f"{int(round(value))}%"
    return f"{value:.1f}%"


# --------------------------------------------------------------------------- origin detection


_VSCODE_CMDLINE_MARKERS = (
    "extensionhost", "server-main.js", "bootstrap-fork --type=ptyhost",
    "shellintegration-bash.sh", "shellintegration-zsh.sh", "shellintegration-fish.sh",
    "wslserver.sh", "microsoft vs code", "visual studio code", "vscode-remote",
)
_CODE_SERVER_RE = re.compile(r"(?:^|[/\s])code-server(?:[/\s]|$)")


def _cmdline_is_vscode(cmdline: str) -> bool:
    """True only for VS Code server/extension-host/terminal-integration processes.

    Not for an agent CLI binary that merely lives under ~/.vscode-server/extensions/...
    (e.g. the ~/.local/bin/claude wrapper execs that native binary in a plain terminal).
    """
    low = cmdline.lower()
    if any(mark in low for mark in _VSCODE_CMDLINE_MARKERS):
        return True
    return bool(_CODE_SERVER_RE.search(low))


def detect_origin() -> str:
    """Return 'vscode' when this process descends from a VS Code server/extension host, else 'terminal'."""
    pid = os.getpid()
    seen: set[int] = set()
    while pid and pid not in seen and pid > 1:
        seen.add(pid)
        cmdline = ""
        ppid = 0
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            cmdline = raw.replace(b"\x00", b" ").decode("utf-8", "replace")
        except OSError:
            pass
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            after = stat.rsplit(")", 1)[1].strip().split()
            ppid = int(after[1])
        except (OSError, ValueError, IndexError):
            break
        if _cmdline_is_vscode(cmdline):
            return "vscode"
        pid = ppid
    return "terminal"


# --------------------------------------------------------------------------- hook guard


def read_hook_payload(stream=None) -> dict:
    stream = stream or sys.stdin
    try:
        if stream.isatty():
            return {}
    except Exception:
        return {}
    try:
        ready, _, _ = select.select([stream], [], [], 0.2)
    except Exception:
        return {}
    if not ready:
        return {}
    try:
        raw = stream.read()
    except Exception:
        return {}
    if not raw.strip():
        return {}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _project_for(start, explicit=None) -> Path | None:
    try:
        root = projects.resolve_project(explicit if explicit is not None else start)
    except ValueError:
        return None
    if root == paths.brain_root().resolve():
        return None
    return root


def _handoff_command(agent: str, project_root: Path | None, pct: str) -> str:
    blocker = f"额度剩余 {pct}"
    if project_root is not None:
        return (
            f'brain handoff --project {shlex.quote(str(project_root))} --agent {agent} '
            f'--did "..." --next "..." --blocker "{blocker}"'
        )
    return f'brain handoff --agent {agent} --did "..." --next "..." --blocker "{blocker}"'


def build_warning_message(agent: str, remaining: float, level: str, warn: float, crit: float, project_root: Path | None) -> str:
    pct = fmt_pct(remaining)
    kind = "即将耗尽" if level == "critical" else "进度提示"
    return (
        f"ℹ 额度{kind}（{agent}）：当前最紧张的额度窗口剩余 {pct}。"
        f"这不是停止信号：请继续当前任务，不要提前收尾、不要切换 agent；"
        f"额度真正耗尽后由 watcher 自动写兜底交接并只接力到 Claude。"
    )


def _switch_hook_output(event: str, message: str, block: bool = False) -> dict:
    if event == "PreInvocation":
        steps = [{"systemMessage": {"systemMessage": message}}] if message else []
        return {"injectSteps": steps, "terminationBehavior": ""}
    if block and event == "UserPromptSubmit":
        return {"decision": "block", "reason": message}
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": message,
        }
    }


def _switch_block_output(agent: str, event: str, message: str, switch_res: dict | None) -> dict:
    launch = (switch_res or {}).get("launch") or {}
    if launch.get("mode") == "in-terminal" and agent == "claude" and event == "UserPromptSubmit":
        # Stop processing this prompt in the old Claude process; the wrapper relaunches in the same terminal.
        return {"continue": False, "stopReason": message}
    return _switch_hook_output(event, message, block=True)


def guard(
    agent: str,
    home: Path | None = None,
    project_arg: str | None = None,
    payload: dict | None = None,
    dry_run: bool = False,
    now: float | None = None,
) -> dict:
    home = home or paths.user_home()
    agent = (agent or "").strip().lower()
    payload = payload if isinstance(payload, dict) else {}
    event = str(payload.get("hook_event_name") or payload.get("hookEventName") or "UserPromptSubmit")
    cwd_raw = payload.get("cwd") or os.getcwd()
    try:
        cwd_path = Path(cwd_raw).expanduser()
        if not cwd_path.is_absolute():
            cwd_path = (Path.cwd() / cwd_path).resolve()
    except (OSError, ValueError):
        cwd_path = Path.cwd()
    project_root = _project_for(cwd_path, explicit=project_arg)
    session_id = (
        payload.get("session_id")
        or payload.get("sessionId")
        or payload.get("conversation_id")
        or payload.get("conversationId")
        or payload.get("thread_id")
    )
    transcript = payload.get("transcript_path") or payload.get("transcriptPath")
    ts = time.time() if now is None else now
    origin = detect_origin()

    # Lazy import avoids a quota <-> switch import cycle.
    try:
        from . import switch as switch_mod
    except Exception:  # pragma: no cover - defensive
        switch_mod = None  # type: ignore[assignment]

    context_tokens = None
    if switch_mod is not None:
        try:
            context_tokens = switch_mod.context_tokens_from_payload(payload)
            if context_tokens is None and transcript:
                context_tokens = switch_mod.context_tokens_from_transcript(transcript)
        except Exception:
            context_tokens = None

    event_key = str(event).strip().lower()
    is_stop = event_key == "stop"
    is_preinvocation = event_key == "preinvocation"
    is_user_prompt = event_key == "userpromptsubmit"
    is_session_start = event_key == "sessionstart"

    # Was the previous task in this session still running when a new event arrived?
    prev_task_running = False
    if switch_mod is not None and not is_stop and not dry_run:
        try:
            prev_marker = read_active(home)
        except Exception:
            prev_marker = None
        if isinstance(prev_marker, dict):
            same_session = True
            if session_id and prev_marker.get("session_id"):
                same_session = str(prev_marker.get("session_id")) == str(session_id)
            elif transcript and prev_marker.get("transcript_path"):
                same_session = str(prev_marker.get("transcript_path")) == str(transcript)
            age = ts - float(prev_marker.get("updated_at") or 0)
            if same_session and 0 <= age < 3 * 3600:
                prev_task_running = switch_mod.session_task_finished(prev_marker) is False

    if is_stop or is_session_start:
        task_state = "finished"
    elif is_user_prompt or is_preinvocation:
        task_state = "running"
    else:
        task_state = None

    marker = {
        "agent": agent,
        "event": event,
        "cwd": str(cwd_path),
        "project": str(project_root) if project_root else None,
        "session_id": str(session_id) if session_id else None,
        "transcript_path": str(transcript) if transcript else None,
        "origin": origin,
        "updated_at": ts,
        "updated_at_iso": _iso(ts),
    }
    if task_state:
        marker["task_state"] = task_state
        marker["task_state_at"] = ts
    if context_tokens is not None:
        marker["context_tokens"] = context_tokens
    if switch_mod is not None:
        try:
            term = switch_mod.terminal_env_context(home)
        except Exception:
            term = None
        if term:
            marker["terminal_token"] = term["token"]
            marker["agent_pid"] = term["pid"]
    if not dry_run:
        try:
            write_active(home, marker)
        except OSError:
            pass
    result: dict = {
        "ok": True,
        "agent": agent,
        "event": event,
        "project": marker["project"],
        "session_id": marker["session_id"],
        "remaining": None,
        "level": "unknown",
        "hook_output": None,
        "origin": origin,
        "context_tokens": context_tokens,
    }
    if is_stop and agent == "antigravity":
        # Antigravity StopHookResult: "continue" blocks the stop; any other decision allows it.
        result["hook_output"] = {"decision": "allow", "reason": ""}
    try:
        cfg = load_config(home)
    except (OSError, ValueError) as exc:
        result["quota_error"] = f"config error: {exc}"
        return result

    # Text-triggered or automatic-context session/agent switching happens before quota checks.
    if switch_mod is not None:
        switch_cfg = cfg.get("switch") or DEFAULT_SWITCH
        prompt_text = switch_mod.prompt_text_from_payload(payload)
        trigger = switch_mod.parse_switch_trigger(prompt_text) if prompt_text else None
        if trigger is not None:
            target = trigger.get("target") or agent
            try:
                switch_res = switch_mod.switch_session(
                    home=home,
                    to_agent=target,
                    from_agent=agent,
                    cwd=cwd_path,
                    project_root=project_root,
                    marker=marker,
                    reason="chat_text",
                    dry_run=dry_run,
                    config=cfg,
                )
            except Exception as exc:
                switch_res = {"ok": False, "status": "failed", "error": str(exc), "target": target}
            result["switch"] = switch_res
            result["level"] = "switch"
            if switch_res.get("ok") and switch_res.get("status") in ("switched", "dry-run"):
                msg = (
                    f"已切换到新的 {switch_res.get('target_label') or target} 会话"
                    f"（{agent} → {switch_res.get('target') or target}，{switch_res.get('status')}）。"
                )
                if dry_run:
                    msg = f"将切换会话：{agent} → {switch_res.get('target') or target}（dry-run）。"
                    result["hook_output"] = _switch_hook_output(event, msg, block=False)
                else:
                    result["hook_output"] = _switch_block_output(agent, event, msg, switch_res)
                    if not dry_run:
                        try:
                            _log(home, "switch", f"chat_text {agent}->{switch_res.get('target')} status={switch_res.get('status')} project={marker['project']}")
                        except OSError:
                            pass
            else:
                err = switch_res.get("error") or "切换失败"
                msg = f"⚠ 会话切换失败（{agent} → {target}）：{err}。当前会话继续，可手动运行 brain switch。"
                result["hook_output"] = _switch_hook_output(event, msg, block=False)
            return result

        if switch_cfg.get("enabled", True) and switch_cfg.get("auto", True) and context_tokens is not None:
            threshold = switch_mod.context_threshold(switch_cfg)
            result["context_threshold"] = threshold
            if threshold > 0 and context_tokens >= threshold:
                session_src = marker.get("session_id") or marker.get("transcript_path") or marker.get("cwd") or "-"
                key = f"{agent}|{marker.get('project') or ''}|{session_src}"
                info = switch_mod.auto_switch_info(home, key)
                if info is not None:
                    result["level"] = "auto_switch_duplicate"
                    result["switch"] = info
                    if not is_stop:
                        msg = (
                            f"本会话上下文约 {info.get('context_tokens', context_tokens)} tokens，"
                            "已超过阈值并自动切换到新会话；请在新会话继续，不要继续使用旧会话。"
                        )
                        if is_session_start:
                            result["hook_output"] = _switch_hook_output(event, msg, block=False)
                        else:
                            result["hook_output"] = _switch_hook_output(event, msg, block=True)
                    return result
                if is_preinvocation:
                    # PreInvocation fires before every model call, including mid-task tool loops.
                    # Never switch here; the Stop hook performs the switch once the task finishes.
                    result["level"] = "auto_switch_deferred"
                    result["auto_switch_deferred"] = "task_running"
                    try:
                        _log(home, "switch", f"auto_context deferred {agent} tokens={context_tokens} threshold={threshold:.0f} reason=preinvocation project={marker['project']}")
                    except OSError:
                        pass
                elif is_user_prompt and prev_task_running:
                    result["level"] = "auto_switch_deferred"
                    result["auto_switch_deferred"] = "task_running"
                    try:
                        _log(home, "switch", f"auto_context deferred {agent} tokens={context_tokens} threshold={threshold:.0f} reason=task_running project={marker['project']}")
                    except OSError:
                        pass
                else:
                    detail = {
                        "agent": agent,
                        "project": marker.get("project"),
                        "session_id": marker.get("session_id"),
                        "context_tokens": context_tokens,
                        "threshold": threshold,
                        "at": _iso(ts),
                    }
                    claimed = switch_mod.auto_switch_claim(home, key, detail, dry_run=dry_run)
                    if claimed:
                        try:
                            switch_res = switch_mod.switch_session(
                                home=home,
                                to_agent=agent,
                                from_agent=agent,
                                cwd=cwd_path,
                                project_root=project_root,
                                marker=marker,
                                reason="auto_context",
                                user_prompt=prompt_text or None,
                                dry_run=dry_run,
                                config=cfg,
                                context_tokens=context_tokens,
                                threshold=threshold,
                            )
                        except Exception as exc:
                            switch_res = {"ok": False, "status": "failed", "error": str(exc), "target": agent}
                        result["switch"] = switch_res
                        if switch_res.get("ok") and switch_res.get("status") in ("switched", "dry-run"):
                            result["level"] = "auto_switch"
                            msg = (
                                f"旧会话上下文约 {context_tokens} tokens，达到阈值 {threshold:.0f}；"
                                f"已自动切换到新的 {agent} 会话继续任务。"
                            )
                            if dry_run:
                                msg = f"将因上下文过长自动切换：{agent}（{context_tokens} tokens ≥ {threshold:.0f}，dry-run）。"
                                if not is_stop:
                                    result["hook_output"] = _switch_hook_output(event, msg, block=False)
                            elif is_stop:
                                # Task finished and the switch has been launched; let the old agent stop.
                                if agent != "antigravity":
                                    result["hook_output"] = None
                                try:
                                    _log(home, "switch", f"auto_context_stop {agent} tokens={context_tokens} threshold={threshold:.0f} project={marker['project']} status={switch_res.get('status')}")
                                except OSError:
                                    pass
                            else:
                                result["hook_output"] = _switch_block_output(agent, event, msg, switch_res)
                                try:
                                    _log(home, "switch", f"auto_context {agent} tokens={context_tokens} threshold={threshold:.0f} project={marker['project']} status={switch_res.get('status')}")
                                except OSError:
                                    pass
                            return result
                        if not dry_run:
                            switch_mod.auto_switch_release(home, key)
                        err = switch_res.get("error") or "切换失败"
                        result["switch_error"] = err
                        try:
                            _log(home, "switch", f"auto_context failed {agent} tokens={context_tokens} err={err}")
                        except OSError:
                            pass
                    else:
                        result["level"] = "auto_switch_duplicate"
                        result["switch"] = info
                        if is_stop:
                            return result

    qcfg = cfg.get("quota", {})
    remaining, error = query_remaining(agent, cfg, home)
    if error:
        result["quota_error"] = error
        return result
    result["remaining"] = remaining
    if remaining is None:
        return result
    warn = float(qcfg.get("warn_below", DEFAULT_QUOTA["warn_below"]))
    crit = float(qcfg.get("critical_below", DEFAULT_QUOTA["critical_below"]))
    if crit > 0 and remaining <= crit:
        level = "critical"
    elif warn > 0 and remaining <= warn:
        level = "warn"
    else:
        level = "ok"
    result["level"] = level
    result["thresholds"] = {"warn_below": warn, "critical_below": crit}
    message = None
    if level in ("warn", "critical"):
        message = build_warning_message(agent, remaining, level, warn, crit, project_root)
        result["message"] = message
    if is_user_prompt or is_session_start:
        if message is not None and not is_stop:
            result["hook_output"] = {
                "hookSpecificOutput": {
                    "hookEventName": event,
                    "additionalContext": message,
                }
            }
            if not dry_run:
                try:
                    _log(home, "guard", f"{agent} remaining={fmt_pct(remaining)} level={level} event={event} project={marker['project']}")
                except OSError:
                    pass
    elif is_preinvocation:
        # Antigravity contract: strict protojson shape, must always emit a valid object.
        conversation = str(session_id or transcript or cwd_path)
        steps: list[dict] = []
        if message is not None:
            if _preinv_claim(home, conversation, level, dry_run=dry_run):
                steps = [{"systemMessage": {"systemMessage": message}}]
                result["injected"] = True
                if not dry_run:
                    try:
                        _log(home, "guard", f"{agent} remaining={fmt_pct(remaining)} level={level} event={event} project={marker['project']} origin={origin} injected=1")
                    except OSError:
                        pass
            else:
                result["injected"] = False
        else:
            if not dry_run:
                _preinv_clear(home, conversation)
        result["hook_output"] = {"injectSteps": steps, "terminationBehavior": ""}
    return result


# --------------------------------------------------------------------------- resume prompt / failover


def global_rule_lines(brain: Path | None = None) -> list[tuple[Path, str]]:
    """Global contract/decision/lesson files (never the global PROJECT_STATE as a project handoff)."""
    brain = Path(brain) if brain is not None else paths.brain_root()
    items = [
        (brain / "AGENTS.md", "全局契约/护栏，始终生效，先读"),
        (brain / ".context" / "DECISIONS.md", "全局跨项目决策"),
        (brain / ".context" / "LESSONS.md", "全局跨项目教训"),
    ]
    return [(p, label) for p, label in items if p.is_file()]


def is_brain_repo_path(path: Path | str) -> bool:
    try:
        p = Path(path).expanduser().resolve()
        brain = paths.brain_root().resolve()
        return p == brain or brain in p.parents
    except OSError:
        return False


def build_resume_prompt(project_root, from_agent: str | None = None, home: Path | None = None, marker: dict | None = None) -> str:
    brain = paths.brain_root()
    source = from_agent or (marker or {}).get("agent") or "上一个 agent"
    lines: list[str] = []
    if project_root is not None:
        root = Path(project_root)
        summary = context.summarize_state(root)
        lines.append(f"你是接手 {source} 的 Claude 会话。{source} 的额度已耗尽，自动兜底交接已写入项目状态。")
        lines.append(f"当前项目：{root}")
        lines.append("")
        lines.append("全局契约与跨项目规则始终生效；请先读全局规则，再以本项目 .context 为交接主来源：")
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

        for p, label in global_rule_lines(brain):
            add(p, label)
        add(root / ".context" / "PROJECT_STATE.md", "本项目交接，先读这个")
        add(root / ".context" / "PLAN.md", "项目计划")
        add(root / ".context" / "DECISIONS.md", "项目决策")
        add(root / ".context" / "LESSONS.md", "项目教训")
        if summary.get("focus"):
            lines.append(f"当前焦点：{summary['focus']}")
        acts = summary.get("next_actions") or []
        if acts:
            lines.append("本项目 Next actions：")
            lines.extend(f"{i}. {a}" for i, a in enumerate(acts, 1))
        blockers = summary.get("blockers") or []
        if blockers:
            lines.append("已知阻塞：" + "；".join(blockers))
        if summary.get("last_session"):
            lines.append(f"最近交接：{summary['last_session']}")
        lines.append("")
        lines.append("从 Next actions / 最近交接继续未完成的工作，不要重复已完成的内容，并严格遵守全局与项目护栏。")
        lines.append(
            f'结束时运行：brain handoff --project {shlex.quote(str(root))} --agent claude --did "..." --next "..."。'
        )
    else:
        lines.append(
            f"你是接手 {source} 的 Claude 会话。{source} 的额度已耗尽；未找到项目级 .context/PROJECT_STATE.md，"
            "使用空模板兜底（不把全局仓库状态当项目交接）。"
        )
        lines.append("")
        lines.append("全局契约与跨项目规则始终生效：")
        for p, label in global_rule_lines(brain):
            lines.append(f"- {p}（{label}）")
        lines.append("")
        lines.append("空模板兜底（无项目交接）：")
        lines.append("- Current focus: （未设置）")
        lines.append("- Next actions: 从用户当前请求/最近上下文开始；如需长期协作，请在项目根运行 brain init 建立项目级 .context/。")
        lines.append("- Blockers: None.")
        lines.append("")
        lines.append("严格遵守全局护栏；继续完成当前任务。")
        lines.append('结束时运行：brain handoff --agent claude --did "..." --next "..."。')
    return "\n".join(lines)


_GENERIC_HANDOFF_NEXT_PREFIXES = (
    "读取 project_state.md 与最近交接，继续未完成的任务",
)


def _brief_text(text, limit: int = 320) -> str:
    """Single-line, placeholder-filtered, length-capped summary text for briefs in prompts."""
    if not text:
        return ""
    s = re.sub(r"\s+", " ", str(text)).strip()
    if not s:
        return ""
    low = s.casefold()
    if s.startswith("<!--") or "<!-- fill" in low:
        return ""
    if s.strip("（）() .。").casefold() in ("未设置", "none", "无", ""):
        return ""
    if low.startswith(_GENERIC_HANDOFF_NEXT_PREFIXES):
        return ""
    if limit and len(s) > limit:
        s = s[: max(0, limit - 1)].rstrip() + "…"
    return s


def _recent_handoff_next(root: Path, limit: int = 320) -> str:
    """Latest meaningful `Next` line from the project Session log (skipping generic switch entries)."""
    path = Path(root) / ".context" / "PROJECT_STATE.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    marker = re.search(r"^##\s+Session log\s*$", text, flags=re.M)
    if not marker:
        return ""
    parts = re.split(r"(?m)^###\s+", text[marker.end():])[1:]
    for part in reversed(parts):
        fields: dict[str, str] = {}
        current = None
        for line in part.splitlines()[1:]:
            fm = re.match(r"^\s*[-*]\s*(Did|Next|Blocker)\s*[:：]\s*(.*)$", line, flags=re.I)
            if fm:
                current = fm.group(1).lower()
                fields[current] = fm.group(2).strip()
            elif current and line[:1].isspace() and line.strip():
                fields[current] = (fields[current] + " " + line.strip()).strip()
            elif line.startswith("#"):
                break
        hint = _brief_text(fields.get("next"), limit=limit)
        if hint:
            return hint
    return ""


def build_direct_instruction(
    cwd_path: Path,
    source: str | None = None,
    target_label: str = "Claude Code",
    user_prompt: str | None = None,
    transcript_path: str | None = None,
) -> str:
    """Short first message for a new session that reads global rules and project handoff directly."""
    cwd_path = Path(cwd_path)
    brain = paths.brain_root()
    source_label = source or "上一个 agent"
    project_state = cwd_path / ".context" / "PROJECT_STATE.md"
    lines: list[str] = []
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

    if project_state.is_file():
        root = cwd_path
        lines.append(
            f"你是接手 {source_label} 工作的 {target_label} 会话。"
            "全局契约与跨项目规则始终生效；项目交接以本项目 .context 为准："
        )
        for p, label in global_rule_lines(brain):
            add(p, label)
        add(root / ".context" / "PROJECT_STATE.md", "本项目交接，先读这个")
        add(root / ".context" / "PLAN.md", "项目计划")
        add(root / ".context" / "DECISIONS.md", "项目决策")
        add(root / ".context" / "LESSONS.md", "项目教训")
        summary = context.summarize_state(root)
        focus = _brief_text(summary.get("focus"), limit=200)
        if focus:
            lines.append(f"当前焦点：{focus}")
        acts = [_brief_text(a, limit=240) for a in (summary.get("next_actions") or [])]
        acts = [a for a in acts if a]
        if acts:
            lines.append("下一步任务（Next actions）：")
            lines.extend(f"{i}. {a}" for i, a in enumerate(acts[:3], 1))
            if len(acts) > 3:
                lines.append(f"（其余 {len(acts) - 3} 项见 PROJECT_STATE.md）")
        handoff_next = _recent_handoff_next(root, limit=320)
        if handoff_next and handoff_next not in acts[:3]:
            lines.append(f"最近交接下一步：{handoff_next}")
        blockers = [_brief_text(b, limit=200) for b in (summary.get("blockers") or [])]
        blockers = [b for b in blockers if b]
        if blockers:
            lines.append("已知阻塞：" + _brief_text("；".join(blockers), limit=320))
    else:
        lines.append(
            f"你是接手 {source_label} 工作的 {target_label} 会话。"
            "全局契约始终生效；当前目录没有项目级 .context/PROJECT_STATE.md，使用空模板兜底："
        )
        for p, label in global_rule_lines(brain):
            add(p, label)
        lines.append("空模板兜底（无项目交接）：")
        lines.append("- Current focus: （未设置）")
        lines.append("- Next actions: 从用户当前请求开始；如需长期协作，请在项目根运行 `brain init` 建立项目级 `.context/`。")
        lines.append("- Blockers: None.")
    lines.append("从交接里的 Next actions / 最近交接继续未完成的任务，不要重复已完成的内容，并严格遵守全局与项目护栏。")
    if user_prompt:
        lines.append("")
        lines.append("旧会话里用户刚提交但尚未处理的请求（请优先继续完成）：")
        lines.append(user_prompt)
    if transcript_path:
        lines.append("")
        lines.append(f"旧会话完整记录（需要核对细节时可读取）：{transcript_path}")
    return "\n".join(lines)


def _fill_command(template, prompt: str, home: Path, extra: dict | None = None, append_prompt: bool = True) -> list[str]:
    if isinstance(template, str):
        template = shlex.split(template)
    if not isinstance(template, list) or not template:
        raise ValueError("command must be a non-empty list")
    args: list[str] = []
    replaced = False
    for part in template:
        text = str(part)
        for key, value in (extra or {}).items():
            text = text.replace("{" + key + "}", str(value))
        if "{prompt}" in text:
            text = text.replace("{prompt}", prompt)
            replaced = True
        args.append(text)
    if append_prompt and not replaced:
        args.append(prompt)
    args[0] = _resolve_exe(args[0], home)
    return args


def _launch_background(cwd_path: Path, prompt: str, failover_cfg: dict, home: Path) -> dict:
    template = failover_cfg.get("background_command") or DEFAULT_QUOTA["failover"]["background_command"]
    try:
        args = _fill_command(template, prompt, home)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    log_dir = state_dir(home) / "failover"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"claude-{stamp}-{os.getpid()}.log"
    try:
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"# {_iso()} cwd={cwd_path} argv0={args[0]}\n")
            logf.flush()
            proc = subprocess.Popen(
                args,
                cwd=str(cwd_path),
                stdin=subprocess.DEVNULL,
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=os.environ.copy(),
            )
        return {"status": "launched", "mode": "background", "pid": proc.pid, "log": str(log_path), "cwd": str(cwd_path)}
    except OSError as exc:
        return {"status": "failed", "mode": "background", "error": str(exc), "log": str(log_path)}


def _launch_terminal(cwd_path: Path, prompt: str, failover_cfg: dict, home: Path, instruction: str | None = None) -> dict:
    log_dir = state_dir(home) / "failover"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    token = f"{stamp}-{os.getpid()}"
    prompt_path = log_dir / f"prompt-{token}.md"
    script_path = log_dir / f"launch-{token}.sh"
    log_path = log_dir / f"terminal-{token}.log"
    try:
        prompt_path.write_text(prompt, encoding="utf-8")
        if instruction is None:
            instruction = build_direct_instruction(cwd_path, source="上一个 agent", target_label="Claude Code")
        template = failover_cfg.get("command") or DEFAULT_QUOTA["failover"]["command"]
        claude_args = _fill_command(template, instruction, home)
        lines = [
            "#!/bin/sh",
            f"cd {shlex.quote(str(cwd_path))} || exit 1",
            "exec " + " ".join(shlex.quote(a) for a in claude_args),
            "",
        ]
        script_path.write_text("\n".join(lines), encoding="utf-8")
        os.chmod(script_path, 0o700)
        distro = str(failover_cfg.get("distro") or os.environ.get("WSL_DISTRO_NAME") or "Ubuntu")
        term_template = failover_cfg.get("terminal_command") or DEFAULT_QUOTA["failover"]["terminal_command"]
        term_args = _fill_command(
            term_template,
            "",
            home,
            extra={"script": str(script_path), "cwd": str(cwd_path), "distro": distro},
            append_prompt=False,
        )
        with open(log_path, "a", encoding="utf-8") as logf:
            logf.write(f"# {_iso()} cwd={cwd_path} terminal={term_args[0]} script={script_path}\n")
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
            "pid": proc.pid,
            "log": str(log_path),
            "script": str(script_path),
            "prompt_file": str(prompt_path),
            "cwd": str(cwd_path),
        }
    except (OSError, ValueError) as exc:
        return {
            "status": "failed",
            "mode": "terminal",
            "error": str(exc),
            "log": str(log_path),
            "script": str(script_path) if script_path.exists() else None,
            "prompt_file": str(prompt_path) if prompt_path.exists() else None,
        }


_VSCODE_WINDOW_SCRIPT = """param([string]$Title)
$ErrorActionPreference = 'Stop'
Add-Type @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public class AgentBrainWin {
 public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
 [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
}
'@
$found = [IntPtr]::Zero
$foundTitle = ''
[AgentBrainWin]::EnumWindows({ param($h,$l)
  if([AgentBrainWin]::IsWindowVisible($h)){
    $sb = New-Object System.Text.StringBuilder 512
    [void][AgentBrainWin]::GetWindowText($h,$sb,512)
    $t = $sb.ToString()
    if($t.Contains($Title) -and $t.Contains('Visual Studio Code')){
      $script:found = $h
      $script:foundTitle = $t
      return $false
    }
  }
  return $true
}, [IntPtr]::Zero) | Out-Null
if($found -eq [IntPtr]::Zero){ Write-Error "VS Code window not found for: $Title"; exit 3 }
if([AgentBrainWin]::IsIconic($found)){ [void][AgentBrainWin]::ShowWindow($found, 9) }
[void][AgentBrainWin]::BringWindowToTop($found)
if(-not [AgentBrainWin]::SetForegroundWindow($found)){ Write-Error "Could not focus VS Code window: $foundTitle"; exit 4 }
Start-Sleep -Milliseconds 400
if([AgentBrainWin]::GetForegroundWindow() -ne $found){ Write-Error "VS Code window is not foreground: $foundTitle"; exit 4 }
"""

_VSCODE_FOCUS_SCRIPT = _VSCODE_WINDOW_SCRIPT

_VSCODE_SUBMIT_SCRIPT = _VSCODE_WINDOW_SCRIPT + """$w = New-Object -ComObject WScript.Shell
$w.SendKeys('^{ENTER}')
Start-Sleep -Milliseconds 250
"""


def _launch_vscode(cwd_path: Path, prompt: str, failover_cfg: dict, home: Path, instruction: str | None = None) -> dict:
    log_dir = state_dir(home) / "failover"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    token = f"{stamp}-{os.getpid()}"
    prompt_path = log_dir / f"prompt-{token}.md"
    log_path = log_dir / f"vscode-{token}.log"
    focus_path = log_dir / f"focus-{token}.ps1"
    submit_path = log_dir / f"submit-{token}.ps1"
    try:
        prompt_path.write_text(prompt, encoding="utf-8")
        if instruction is None:
            instruction = build_direct_instruction(cwd_path, source="上一个 agent", target_label="Claude Code")
        title = cwd_path.name
        focus_template = failover_cfg.get("vscode_focus_command") or DEFAULT_QUOTA["failover"]["vscode_focus_command"]
        uri_template = failover_cfg.get("vscode_uri_template") or DEFAULT_QUOTA["failover"]["vscode_uri_template"]
        usi_template = failover_cfg.get("vscode_uri_command") or DEFAULT_QUOTA["failover"]["vscode_uri_command"]
        uri = str(uri_template).replace("{prompt}", quote(instruction, safe="")).replace("{nonce}", token)
        ready_path = state_dir(home) / "vscode-ready" / f"{token}.json"
        try:
            ready_path.unlink()
        except OSError:
            pass
        focus_path.write_text(_VSCODE_FOCUS_SCRIPT, encoding="utf-8-sig")
        focus_args = _fill_command(
            focus_template, "", home,
            extra={"script": str(focus_path), "title": title, "cwd": str(cwd_path)},
            append_prompt=False,
        )
        uri_args = _fill_command(
            usi_template, "", home,
            extra={
                "uri": uri, "cwd": str(cwd_path), "nonce": token, "title": title,
                "ready_file": str(ready_path), "ready_dir": str(ready_path.parent),
            },
            append_prompt=False,
        )
        log_lines = [
            f"# {_iso()} cwd={cwd_path} origin=vscode",
            f"# focus: {focus_args}",
            f"# uri: {uri}",
            f"# ready: {ready_path}",
        ]
        rc_focus = None
        rc_uri = None
        rc_submit = None
        focus_err = ""
        uri_err = ""
        submit_err = ""
        try:
            proc = subprocess.run(focus_args, cwd=str(cwd_path), capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=15)
            rc_focus = proc.returncode
            focus_err = (proc.stderr or "").strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            focus_err = str(exc)
        log_lines.append(f"focus rc={rc_focus} err={focus_err[:400]}")
        if rc_focus != 0:
            log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
            return {
                "status": "failed",
                "mode": "vscode",
                "error": (
                    f"original VS Code window for {title!r} not found or could not be focused "
                    f"(not opening a new window): {focus_err or rc_focus}"
                ),
                "log": str(log_path),
                "prompt_file": str(prompt_path),
                "focus_script": str(focus_path),
                "focus_rc": rc_focus,
                "cwd": str(cwd_path),
            }
        try:
            proc = subprocess.run(uri_args, cwd=str(cwd_path), capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=15)
            rc_uri = proc.returncode
            uri_err = (proc.stderr or "").strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            uri_err = str(exc)
        log_lines.append(f"uri rc={rc_uri} err={uri_err[:400]}")
        if rc_uri != 0:
            log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
            return {
                "status": "failed",
                "mode": "vscode",
                "error": f"vscode uri dispatch failed: {uri_err or rc_uri}",
                "log": str(log_path),
                "prompt_file": str(prompt_path),
                "focus_script": str(focus_path),
                "focus_rc": rc_focus,
                "uri_rc": rc_uri,
            }
        ready_timeout = float(
            failover_cfg.get("vscode_ready_timeout_seconds")
            or DEFAULT_QUOTA["failover"]["vscode_ready_timeout_seconds"]
        )
        deadline = time.monotonic() + max(0.0, ready_timeout)
        ready = False
        while True:
            if ready_path.exists():
                ready = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)
        log_lines.append(f"bridge_ready={ready} timeout={ready_timeout:g}s")
        if not ready:
            log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
            return {
                "status": "failed",
                "mode": "vscode",
                "error": (
                    f"VS Code failover bridge did not acknowledge within {ready_timeout:g}s; "
                    "install/enable the allen-local.agent-brain-failover extension and reload the VS Code window"
                ),
                "log": str(log_path),
                "prompt_file": str(prompt_path),
                "uri": uri,
                "cwd": str(cwd_path),
                "focus_script": str(focus_path),
                "focus_rc": rc_focus,
                "uri_rc": rc_uri,
                "ready": False,
            }
        submit_path.write_text(_VSCODE_SUBMIT_SCRIPT, encoding="utf-8-sig")
        submit_template = failover_cfg.get("vscode_submit_command") or DEFAULT_QUOTA["failover"]["vscode_submit_command"]
        submit_args = _fill_command(
            submit_template, "", home,
            extra={"script": str(submit_path), "title": title, "cwd": str(cwd_path), "nonce": token},
            append_prompt=False,
        )
        log_lines.append(f"submit: {submit_args}")
        try:
            proc = subprocess.run(submit_args, cwd=str(cwd_path), capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=15)
            rc_submit = proc.returncode
            submit_err = (proc.stderr or "").strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            submit_err = str(exc)
        log_lines.append(f"submit rc={rc_submit} err={submit_err[:400]}")
        log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        if rc_submit == 0:
            return {
                "status": "launched",
                "mode": "vscode",
                "submitted": True,
                "log": str(log_path),
                "prompt_file": str(prompt_path),
                "focus_script": str(focus_path),
                "submit_script": str(submit_path),
                "uri": uri,
                "cwd": str(cwd_path),
                "focus_rc": rc_focus,
                "uri_rc": rc_uri,
                "submit_rc": rc_submit,
            }
        return {
            "status": "failed",
            "mode": "vscode",
            "submitted": False,
            "error": f"vscode submit command failed: {submit_err or rc_submit}",
            "log": str(log_path),
            "prompt_file": str(prompt_path),
            "focus_script": str(focus_path),
            "submit_script": str(submit_path),
            "uri": uri,
            "cwd": str(cwd_path),
            "focus_rc": rc_focus,
            "uri_rc": rc_uri,
            "submit_rc": rc_submit,
        }
    except (OSError, ValueError) as exc:
        return {
            "status": "failed",
            "mode": "vscode",
            "error": str(exc),
            "log": str(log_path),
            "prompt_file": str(prompt_path) if prompt_path.exists() else None,
        }


def launch_claude_failover(
    cwd,
    prompt: str,
    failover_cfg: dict,
    home: Path,
    origin: str | None = None,
    instruction: str | None = None,
    source: str | None = None,
    user_prompt: str | None = None,
    transcript_path: str | None = None,
) -> dict:
    cwd_path = Path(cwd) if cwd and Path(cwd).is_dir() else home
    mode = str(failover_cfg.get("mode") or "auto").strip().lower()
    origin = (origin or "terminal").lower()
    if mode == "auto":
        mode = "vscode" if origin == "vscode" else "terminal"
    if instruction is None:
        instruction = build_direct_instruction(
            cwd_path,
            source=source,
            target_label="Claude Code",
            user_prompt=user_prompt,
            transcript_path=transcript_path,
        )
    result: dict
    if mode == "background":
        result = _launch_background(cwd_path, prompt, failover_cfg, home)
    elif mode == "terminal":
        result = _launch_terminal(cwd_path, prompt, failover_cfg, home, instruction=instruction)
    elif mode == "vscode":
        result = _launch_vscode(cwd_path, prompt, failover_cfg, home, instruction=instruction)
    else:
        result = {"status": "failed", "error": f"unknown failover mode: {mode}"}
    result["origin"] = origin
    return result


# --------------------------------------------------------------------------- quota watcher


def watch_once(home: Path | None = None, dry_run: bool = False, now: float | None = None) -> dict:
    home = home or paths.user_home()
    ts = time.time() if now is None else now
    payload: dict = {"ok": True, "dry_run": bool(dry_run), "status": "idle", "actions": []}
    marker = read_active(home)
    if not marker:
        payload["reason"] = "no active marker"
        return payload
    try:
        cfg = load_config(home)
    except (OSError, ValueError) as exc:
        payload["ok"] = False
        payload["reason"] = f"config error: {exc}"
        return payload
    qcfg = cfg.get("quota", {})
    max_age = float(qcfg.get("active_max_age_seconds", DEFAULT_QUOTA["active_max_age_seconds"]))
    age = ts - float(marker.get("updated_at") or 0)
    agent = str(marker.get("agent") or "").strip().lower()
    project_path = marker.get("project")
    payload.update({
        "agent": agent or None,
        "project": project_path,
        "marker_age_seconds": int(age),
    })
    if age > max_age:
        payload["status"] = "idle"
        payload["reason"] = f"active marker stale ({int(age)}s > {int(max_age)}s)"
        return payload
    if not agent:
        payload["status"] = "idle"
        payload["reason"] = "active marker has no agent"
        return payload
    proj_root = (
        Path(project_path)
        if project_path and (Path(project_path) / ".context" / "PROJECT_STATE.md").is_file()
        else None
    )
    session_src = marker.get("session_id") or marker.get("transcript_path") or marker.get("cwd") or "-"
    key = f"{agent}|{project_path or ''}|{session_src}"

    # Context-length auto switch (same agent, new session), independent of quota data.
    switch_cfg = cfg.get("switch") or DEFAULT_SWITCH
    if switch_cfg.get("enabled", True) and switch_cfg.get("auto", True):
        from . import switch as switch_mod

        context_tokens = switch_mod.context_tokens_for_marker(marker)
        if context_tokens is not None:
            threshold = switch_mod.context_threshold(switch_cfg)
            payload["context_tokens"] = context_tokens
            payload["context_threshold"] = threshold
            if threshold > 0 and context_tokens >= threshold:
                idle_need = float(switch_cfg.get("auto_context_idle_seconds", DEFAULT_SWITCH["auto_context_idle_seconds"]))
                transcript_age = switch_mod.transcript_age_seconds(marker)
                task_finished = switch_mod.session_task_finished(marker)
                if task_finished is False:
                    # The agent is still working on the task: do not interrupt it. The Stop
                    # hook switches as soon as the task ends; the watcher re-checks each tick.
                    payload["context_waiting_for_task"] = True
                    payload["reason"] = "task still running; waiting for it to finish before auto switch"
                    try:
                        _log(home, "watch", f"context switch deferred agent={agent} tokens={context_tokens} threshold={threshold:.0f} reason=task_running project={project_path}")
                    except OSError:
                        pass
                elif task_finished is None and transcript_age is not None and idle_need > 0 and transcript_age < idle_need:
                    payload["context_idle_wait_seconds"] = round(idle_need - transcript_age, 1)
                else:
                    detail = {
                        "agent": agent,
                        "project": project_path,
                        "session_id": marker.get("session_id"),
                        "context_tokens": context_tokens,
                        "threshold": threshold,
                        "at": _iso(ts),
                    }
                    info = switch_mod.auto_switch_info(home, key)
                    if info is not None:
                        payload["status"] = "already-switched"
                        payload["reason"] = "context auto-switch already handled for this session"
                        payload["switch"] = info
                        return payload
                    if switch_mod.auto_switch_claim(home, key, detail, dry_run=dry_run):
                        if dry_run:
                            term_ctx = switch_mod.terminal_context(home, marker)
                            payload["status"] = "triggered"
                            payload["trigger_reason"] = "context"
                            payload["actions"] = [{
                                "type": "switch",
                                "status": "dry-run",
                                "from": agent,
                                "target": agent,
                                "reason": "auto_context",
                                "context_tokens": context_tokens,
                                "threshold": threshold,
                                "project": str(proj_root) if proj_root is not None else None,
                                "cwd": str(proj_root or Path(marker.get("cwd") or home)),
                                "origin": str(marker.get("origin") or "terminal"),
                                "mode": "in-terminal" if term_ctx is not None else "terminal",
                            }]
                            return payload
                        try:
                            sw = switch_mod.switch_session(
                                home=home,
                                to_agent=agent,
                                from_agent=agent,
                                cwd=marker.get("cwd"),
                                project_root=proj_root,
                                marker=marker,
                                reason="auto_context",
                                config=cfg,
                                context_tokens=context_tokens,
                                threshold=threshold,
                            )
                        except Exception as exc:
                            sw = {"ok": False, "status": "failed", "error": str(exc), "target": agent}
                        if not sw.get("ok"):
                            switch_mod.auto_switch_release(home, key)
                        action = {
                            "type": "switch",
                            "status": sw.get("status"),
                            "from": agent,
                            "target": agent,
                            "reason": "auto_context",
                            "context_tokens": context_tokens,
                            "threshold": threshold,
                        }
                        if sw.get("handoff"):
                            action["handoff"] = sw["handoff"]
                        launch = sw.get("launch") or {}
                        for field in (
                            "mode", "pid", "agent_pid", "terminal_token", "log", "script",
                            "prompt_file", "uri", "submitted", "relaunch_file", "error",
                        ):
                            if launch.get(field) is not None:
                                action[field] = launch[field]
                        payload["actions"] = [action]
                        payload["status"] = "triggered"
                        payload["trigger_reason"] = "context"
                        payload["switch"] = {
                            "from": sw.get("from"),
                            "target": sw.get("target"),
                            "status": sw.get("status"),
                            "prompt_chars": sw.get("prompt_chars"),
                        }
                        if sw.get("status") != "switched":
                            payload["ok"] = False
                            if sw.get("error"):
                                payload["error"] = sw["error"]
                        try:
                            _log(home, "watch", f"context switch agent={agent} tokens={context_tokens} threshold={threshold:.0f} status={sw.get('status')} project={project_path}")
                        except OSError:
                            pass
                        return payload
    remaining, error = query_remaining(agent, cfg, home, force=True)
    if error:
        payload["status"] = "error"
        payload["reason"] = error
        return payload
    if remaining is None:
        payload["status"] = "no-quota-data"
        return payload
    payload["remaining"] = remaining
    exhausted_below = float(qcfg.get("exhausted_below", DEFAULT_QUOTA["exhausted_below"]))
    warn_below = float(qcfg.get("warn_below", DEFAULT_QUOTA["warn_below"]))
    state = _read_watch_state(home)
    if remaining > exhausted_below:
        payload["status"] = "healthy"
        last = state.get("last_trigger")
        if isinstance(last, dict) and last.get("key") == key and remaining > warn_below and not dry_run:
            state["last_trigger"] = None
            _write_watch_state(home, state)
        return payload
    last = state.get("last_trigger")
    if isinstance(last, dict) and last.get("key") == key and last.get("agent") == agent:
        payload["status"] = "already-triggered"
        return payload

    actions: list[dict] = []
    marker_cwd = Path(str(marker.get("cwd") or paths.brain_root()))
    has_local_state = (marker_cwd / ".context" / "PROJECT_STATE.md").is_file()
    is_brain = is_brain_repo_path(marker_cwd)
    if proj_root is not None:
        root = proj_root
        scope = "project"
        write_handoff = True
    elif has_local_state or is_brain:
        root = paths.brain_root()
        scope = "global"
        write_handoff = True
    else:
        root = paths.brain_root()
        scope = "fallback"
        write_handoff = False
    pct = fmt_pct(remaining)
    auto_did = (
        f"(auto) 会话因额度耗尽中断：{agent} 剩余 {pct}（触发阈值 {exhausted_below:g}%）；"
        f"项目：{project_path or '未知'}。"
    )
    handoff_action = {
        "type": "handoff",
        "scope": scope,
        "path": str(root / ".context" / "PROJECT_STATE.md") if write_handoff else None,
        "ok": True,
    }
    if not dry_run:
        if write_handoff:
            try:
                result = context.record_handoff(
                    root,
                    agent=agent,
                    did=auto_did,
                    next_action="读取 PROJECT_STATE.md 的 Next actions 继续；额度重置后可继续原会话",
                    blocker=f"quota exhausted: {agent} remaining {pct} (auto)",
                )
                handoff_action["path"] = result["path"]
                handoff_action["date"] = result["date"]
            except (OSError, ValueError) as exc:
                handoff_action["ok"] = False
                handoff_action["error"] = str(exc)
                payload["ok"] = False
        else:
            handoff_action["skipped"] = "no project .context/PROJECT_STATE.md; empty template fallback"
    actions.append(handoff_action)

    failover_cfg = qcfg.get("failover") or {}
    if not failover_cfg.get("enabled", True):
        actions.append({"type": "failover", "status": "skipped", "reason": "failover disabled"})
    else:
        target = str(failover_cfg.get("target", "claude")).strip().lower()
        if agent == "claude":
            actions.append({
                "type": "failover",
                "status": "skipped",
                "reason": "source agent is claude; automatic failover target is claude only",
            })
        elif target != "claude":
            actions.append({
                "type": "failover",
                "status": "skipped",
                "reason": "automatic failover target is restricted to claude only",
            })
        else:
            min_target = float(failover_cfg.get("min_target_remaining", 5))
            target_remaining, target_error = query_remaining("claude", cfg, home, force=True)
            if target_error:
                actions.append({"type": "failover", "target": "claude", "status": "skipped", "reason": f"claude quota error: {target_error}"})
            elif target_remaining is None:
                actions.append({"type": "failover", "target": "claude", "status": "skipped", "reason": "claude quota unavailable"})
            elif target_remaining < min_target:
                actions.append({
                    "type": "failover",
                    "target": "claude",
                    "status": "skipped",
                    "reason": f"claude remaining {fmt_pct(target_remaining)} below min_target_remaining {min_target:g}%",
                })
            else:
                base_dir = proj_root if proj_root is not None else Path(marker.get("cwd") or ".")
                prompt_root = proj_root
                if prompt_root is None and (has_local_state or is_brain):
                    prompt_root = paths.brain_root() if is_brain else marker_cwd
                prompt = build_resume_prompt(prompt_root, agent, home=home, marker=marker)
                if dry_run:
                    actions.append({
                        "type": "failover",
                        "target": "claude",
                        "status": "dry-run",
                        "mode": ("vscode" if (str(failover_cfg.get("mode") or "auto").lower() == "vscode" or (str(failover_cfg.get("mode") or "auto").lower() == "auto" and str(marker.get("origin") or "terminal").lower() == "vscode")) else str(failover_cfg.get("mode") or "auto").lower()),
                        "origin": str(marker.get("origin") or "terminal"),
                        "cwd": str(base_dir),
                        "prompt_chars": len(prompt),
                    })
                else:
                    launch = launch_claude_failover(
                        base_dir,
                        prompt,
                        failover_cfg,
                        home,
                        origin=str(marker.get("origin") or "terminal"),
                        source=agent,
                        transcript_path=marker.get("transcript_path"),
                    )
                    action = {"type": "failover", "target": "claude"}
                    action.update(launch)
                    actions.append(action)
                    if launch.get("status") != "launched":
                        payload["ok"] = False
    payload["actions"] = actions
    payload["status"] = "triggered"
    if not dry_run:
        state["last_trigger"] = {
            "key": key,
            "agent": agent,
            "project": project_path,
            "remaining": remaining,
            "at": _iso(ts),
            "actions": actions,
        }
        try:
            _write_watch_state(home, state)
        except OSError as exc:
            payload["ok"] = False
            payload["state_error"] = str(exc)
        try:
            summary = ",".join(f"{a.get('type')}:{a.get('status', 'ok')}" for a in actions)
            _log(home, "watch", f"triggered agent={agent} remaining={pct} project={project_path} {summary}")
        except OSError:
            pass
    return payload
