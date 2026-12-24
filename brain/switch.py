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
import shlex
import shutil
import subprocess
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
    status = "dry-run"
    ok = True
    if not dry_run:
        if target == "claude":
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
    if launch and launch.get("status") != "launched":
        result["error"] = launch.get("error") or "launch failed"
    if dry_run:
        result["dry_run"] = True
    return result
