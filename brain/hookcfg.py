"""Install quota-guard hooks into harness configs and manage the watcher systemd unit."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from . import paths

HARNESS_CONFIGS = {
    "claude": "~/.claude/settings.json",
    "codex": "~/.codex/hooks.json",
    "antigravity": "~/.gemini/config/hooks.json",
}

ANTIGRAVITY_HOOK_NAME = "agent-brain-quota-guard"

UNIT_NAME = "agent-brain-quota-watch.service"

# Events quota-guard must be attached to per harness. UserPromptSubmit/PreInvocation
# record the active session and task start; Stop marks the task finished and is where
# a threshold auto-switch waits for the current task to end.
HOOK_EVENTS = {
    "claude": ["UserPromptSubmit", "Stop"],
    "codex": ["UserPromptSubmit", "Stop"],
    "antigravity": ["PreInvocation", "Stop"],
}


def config_path(agent: str, home: Path) -> Path:
    if agent not in HARNESS_CONFIGS:
        raise ValueError(f"hooks are supported for: {', '.join(HARNESS_CONFIGS)}")
    spec = HARNESS_CONFIGS[agent]
    return home / spec[2:] if spec.startswith("~/") else Path(spec)


def _cli_path(home: Path) -> Path:
    candidate = home / ".local" / "bin" / "brain"
    if candidate.exists():
        return candidate
    return paths.REPO_ROOT / "bin" / "brain"


def hook_command(agent: str, home: Path) -> str:
    return f"{shlex.quote(str(_cli_path(home)))} quota-guard --agent {agent}"


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: invalid JSON ({exc})")
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return data


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if path.exists():
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = None
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)


def _event_has_quota_hook(hooks: dict, event: str, agent: str) -> bool:
    entries = hooks.get(event)
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for hook in entry.get("hooks", []) or []:
            command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
            if "quota-guard" in command and f"--agent {agent}" in command:
                return True
    return False


def _matching_entries(hooks: dict, agent: str) -> bool:
    return all(_event_has_quota_hook(hooks, event, agent) for event in HOOK_EVENTS.get(agent, ["UserPromptSubmit"]))


def _filter_event_entries(entries, agent: str):
    if not isinstance(entries, list):
        return entries, False
    kept = []
    removed = False
    for entry in entries:
        if not isinstance(entry, dict):
            kept.append(entry)
            continue
        inner = entry.get("hooks", []) or []
        filtered = []
        for hook in inner:
            command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
            if "quota-guard" in command and f"--agent {agent}" in command:
                removed = True
                continue
            filtered.append(hook)
        if filtered:
            kept.append(dict(entry, hooks=filtered))
        else:
            removed = True
    return kept, removed


def _filter_entries(hooks: dict, agent: str):
    removed_any = False
    for event in HOOK_EVENTS.get(agent, ["UserPromptSubmit"]):
        entries = hooks.get(event)
        if not isinstance(entries, list):
            continue
        kept, removed = _filter_event_entries(entries, agent)
        if not removed:
            continue
        removed_any = True
        if kept:
            hooks[event] = kept
        else:
            hooks.pop(event, None)
    return removed_any


def _matches_quota_command(command: str, agent: str) -> bool:
    return "quota-guard" in command and f"--agent {agent}" in command


def _antigravity_event_present(node: dict, event: str, agent: str = "antigravity") -> bool:
    entries = node.get(event)
    if not isinstance(entries, list):
        return False
    for hook in entries:
        command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
        if _matches_quota_command(command, agent):
            return True
    return False


def _antigravity_entry_present(data: dict, agent: str = "antigravity") -> bool:
    node = data.get(ANTIGRAVITY_HOOK_NAME)
    if not isinstance(node, dict):
        return False
    return all(_antigravity_event_present(node, event, agent) for event in HOOK_EVENTS["antigravity"])


def _antigravity_remove(data: dict, agent: str = "antigravity") -> bool:
    node = data.get(ANTIGRAVITY_HOOK_NAME)
    if not isinstance(node, dict):
        return False
    removed = False
    for event in HOOK_EVENTS["antigravity"]:
        entries = node.get(event)
        if not isinstance(entries, list):
            continue
        kept = []
        for hook in entries:
            command = str(hook.get("command", "")) if isinstance(hook, dict) else ""
            if _matches_quota_command(command, agent):
                removed = True
                continue
            kept.append(hook)
        if kept:
            node[event] = kept
        else:
            node.pop(event, None)
    if not removed:
        return False
    if not node:
        data.pop(ANTIGRAVITY_HOOK_NAME, None)
    return True


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-agent-brain-{stamp}")
    if backup.exists():
        backup = path.with_name(f"{path.name}.bak-agent-brain-{stamp}-{os.getpid()}")
    shutil.copy2(path, backup)
    return backup


def install_hooks(home: Path | None = None, agents: list[str] | None = None, dry_run: bool = False) -> dict:
    home = home or paths.user_home()
    agents = agents or list(HARNESS_CONFIGS)
    result: dict = {"ok": True, "dry_run": bool(dry_run), "harness": {}}
    for agent in agents:
        path = config_path(agent, home)
        info: dict = {"path": str(path), "command": hook_command(agent, home)}
        result["harness"][agent] = info
        if not path.parent.is_dir():
            info["action"] = "skipped"
            info["reason"] = "harness config directory not found"
            continue
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            info["action"] = "error"
            info["error"] = str(exc)
            result["ok"] = False
            continue
        if agent == "antigravity":
            if _antigravity_entry_present(data):
                info["action"] = "present"
                continue
            if dry_run:
                info["action"] = "would-install"
                continue
            node = data.get(ANTIGRAVITY_HOOK_NAME)
            if node is None:
                node = {}
                data[ANTIGRAVITY_HOOK_NAME] = node
            if not isinstance(node, dict):
                info["action"] = "error"
                info["error"] = f"{ANTIGRAVITY_HOOK_NAME} must be a JSON object"
                result["ok"] = False
                continue
            # Present entries are checked before reaching here; add any missing required events.
            for event in HOOK_EVENTS["antigravity"]:
                if _antigravity_event_present(node, event, agent):
                    continue
                entries = node.get(event)
                if not isinstance(entries, list):
                    entries = []
                    node[event] = entries
                entries.append({"type": "command", "command": info["command"], "timeout": 15})
            try:
                backup = _backup(path)
                if backup:
                    info["backup"] = str(backup)
                _write_json(path, data)
                info["action"] = "installed"
            except OSError as exc:
                info["action"] = "error"
                info["error"] = str(exc)
                result["ok"] = False
            continue
        hooks = data.get("hooks")
        if hooks is None:
            hooks = {}
            data["hooks"] = hooks
        if not isinstance(hooks, dict):
            info["action"] = "error"
            info["error"] = "'hooks' must be a JSON object"
            result["ok"] = False
            continue
        if _matching_entries(hooks, agent):
            info["action"] = "present"
            continue
        if dry_run:
            info["action"] = "would-install"
            continue
        hook = {"type": "command", "command": info["command"], "timeout": 15}
        if agent == "codex":
            hook["statusMessage"] = "quota guard"
        for event in HOOK_EVENTS.get(agent, ["UserPromptSubmit"]):
            if _event_has_quota_hook(hooks, event, agent):
                continue
            entries = hooks.get(event)
            if not isinstance(entries, list):
                entries = []
                hooks[event] = entries
            entries.append({"hooks": [dict(hook)]})
        try:
            backup = _backup(path)
            if backup:
                info["backup"] = str(backup)
            _write_json(path, data)
            info["action"] = "installed"
        except OSError as exc:
            info["action"] = "error"
            info["error"] = str(exc)
            result["ok"] = False
    return result


def uninstall_hooks(home: Path | None = None, agents: list[str] | None = None, dry_run: bool = False) -> dict:
    home = home or paths.user_home()
    agents = agents or list(HARNESS_CONFIGS)
    result: dict = {"ok": True, "dry_run": bool(dry_run), "harness": {}}
    for agent in agents:
        path = config_path(agent, home)
        info: dict = {"path": str(path)}
        result["harness"][agent] = info
        if not path.exists():
            info["action"] = "absent"
            continue
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            info["action"] = "error"
            info["error"] = str(exc)
            result["ok"] = False
            continue
        if agent == "antigravity":
            if not _antigravity_entry_present(data):
                info["action"] = "absent"
                continue
            if dry_run:
                info["action"] = "would-remove"
                continue
            try:
                backup = _backup(path)
                if backup:
                    info["backup"] = str(backup)
                _antigravity_remove(data)
                _write_json(path, data)
                info["action"] = "removed"
            except OSError as exc:
                info["action"] = "error"
                info["error"] = str(exc)
                result["ok"] = False
            continue
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            info["action"] = "absent"
            continue
        removed = _filter_entries(hooks, agent)
        if not removed:
            info["action"] = "absent"
            continue
        if dry_run:
            info["action"] = "would-remove"
            continue
        try:
            backup = _backup(path)
            if backup:
                info["backup"] = str(backup)
            _write_json(path, data)
            info["action"] = "removed"
        except OSError as exc:
            info["action"] = "error"
            info["error"] = str(exc)
            result["ok"] = False
    return result


def hooks_status(home: Path | None = None, agents: list[str] | None = None) -> dict:
    home = home or paths.user_home()
    agents = agents or list(HARNESS_CONFIGS)
    result: dict = {"ok": True, "harness": {}}
    for agent in agents:
        path = config_path(agent, home)
        info: dict = {"path": str(path), "file_exists": path.exists()}
        if path.exists():
            try:
                data = _load_json(path)
                if agent == "antigravity":
                    node = data.get(ANTIGRAVITY_HOOK_NAME) if isinstance(data.get(ANTIGRAVITY_HOOK_NAME), dict) else {}
                    info["installed"] = _antigravity_entry_present(data)
                    info["events"] = {
                        event: _antigravity_event_present(node, event, agent)
                        for event in HOOK_EVENTS["antigravity"]
                    }
                else:
                    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
                    info["installed"] = _matching_entries(hooks, agent)
                    info["events"] = {
                        event: _event_has_quota_hook(hooks, event, agent)
                        for event in HOOK_EVENTS.get(agent, ["UserPromptSubmit"])
                    }
                info["command"] = hook_command(agent, home)
            except (OSError, ValueError) as exc:
                info["installed"] = False
                info["error"] = str(exc)
                result["ok"] = False
        else:
            info["installed"] = False
        result["harness"][agent] = info
    return result


# --------------------------------------------------------------------------- systemd service


def service_unit_path(home: Path | None = None) -> Path:
    home = home or paths.user_home()
    return home / ".config" / "systemd" / "user" / UNIT_NAME


def service_unit_text(home: Path | None = None) -> str:
    home = home or paths.user_home()
    cli = _cli_path(home)
    return (
        "[Unit]\n"
        "Description=allen-agent-brain quota watcher (auto handoff; failover only to Claude)\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={cli} watch-quota --loop\n"
        "Restart=always\n"
        "RestartSec=5\n"
        "Environment=PATH=%h/.local/bin:%h/.local/nodejs/current/bin:/usr/local/bin:/usr/bin:/bin\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _systemctl_user(args: list[str]) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=20)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)


def install_service(home: Path | None = None, dry_run: bool = False) -> dict:
    home = home or paths.user_home()
    path = service_unit_path(home)
    text = service_unit_text(home)
    result: dict = {"ok": True, "dry_run": bool(dry_run), "unit": str(path), "content": text}
    if dry_run:
        return result
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        result["ok"] = False
        result["error"] = str(exc)
        return result
    rc, out, err = _systemctl_user(["daemon-reload"])
    result["daemon_reload"] = {"rc": rc, "stdout": out, "stderr": err}
    if rc != 0:
        result["ok"] = False
        return result
    rc, out, err = _systemctl_user(["enable", "--now", UNIT_NAME])
    result["enable"] = {"rc": rc, "stdout": out, "stderr": err}
    if rc != 0:
        result["ok"] = False
    return result


def uninstall_service(home: Path | None = None, dry_run: bool = False) -> dict:
    home = home or paths.user_home()
    path = service_unit_path(home)
    result: dict = {"ok": True, "dry_run": bool(dry_run), "unit": str(path)}
    if dry_run:
        result["action"] = "would-uninstall"
        return result
    if path.exists():
        rc, out, err = _systemctl_user(["disable", "--now", UNIT_NAME])
        result["disable"] = {"rc": rc, "stdout": out, "stderr": err}
        try:
            path.unlink()
            result["action"] = "removed"
        except OSError as exc:
            result["ok"] = False
            result["error"] = str(exc)
        _systemctl_user(["daemon-reload"])
    else:
        result["action"] = "absent"
    return result
