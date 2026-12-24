"""Shared context operations: handoff state, append-only decisions and lessons."""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path


def _today() -> str:
    return _dt.date.today().isoformat()


def _collapse(value: str) -> str:
    return " ".join(str(value).split())


def _require(**fields: str) -> None:
    for key, value in fields.items():
        if not str(value).strip():
            raise ValueError(f"{key} must not be empty")


def _read(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def _append(path: Path, entry: str) -> None:
    text = _read(path)
    if text and not text.endswith("\n"):
        text += "\n"
    if text and not text.endswith("\n\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + entry.rstrip("\n") + "\n", encoding="utf-8")


EMPTY_STATE_TEMPLATE = """# PROJECT_STATE.md — 空模板兜底

**Last updated:** {date}
**Owner:** project maintainers
**Current phase:** Active
**Current focus:** （未设置）

> 空模板兜底：没有找到项目级 `.context/PROJECT_STATE.md`。这不是全局仓库状态，也不是已存在项目的交接。

## Next actions

1. （空）从用户当前请求开始；如需长期协作，请在项目根运行 `brain init` 建立项目级 `.context/`。

## Blockers & open questions

- None.

## Session log
"""

DEFAULT_STATE = EMPTY_STATE_TEMPLATE


def empty_state_text(date: str | None = None) -> str:
    """Return the empty fallback handoff template (never the global brain repo's own state)."""
    return EMPTY_STATE_TEMPLATE.format(date=date or _today())


def _section_lines(text: str, heading: str) -> list[str] | None:
    """Lines under a level-2 heading, up to the next level-2 heading."""
    lines = text.splitlines()
    target = heading.strip().casefold()
    collecting = False
    out: list[str] = []
    for line in lines:
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if collecting:
                break
            if m.group(1).strip().casefold() == target:
                collecting = True
            continue
        if collecting:
            out.append(line)
    return out if collecting else None


def record_handoff(
    brain_root: Path,
    agent: str,
    did: str,
    next_action: str | None = None,
    blocker: str | None = None,
    focus: str | None = None,
    date: str | None = None,
) -> dict:
    _require(agent=agent, did=did)
    agent = _collapse(agent)
    did = _collapse(did)
    date = date or _today()
    path = Path(brain_root) / ".context" / "PROJECT_STATE.md"
    text = _read(path) or empty_state_text(date)

    if re.search(r"^\*\*Last updated:\*\*.*$", text, flags=re.M):
        text = re.sub(
            r"^\*\*Last updated:\*\*.*$", f"**Last updated:** {date}", text, count=1, flags=re.M
        )
    else:
        text = text.rstrip() + f"\n\n**Last updated:** {date}\n"
    if focus:
        focus = _collapse(focus)
        if re.search(r"^\*\*Current focus:\*\*.*$", text, flags=re.M):
            text = re.sub(
                r"^\*\*Current focus:\*\*.*$", f"**Current focus:** {focus}", text, count=1, flags=re.M
            )
        elif re.search(r"^\*\*Last updated:\*\*.*$", text, flags=re.M):
            text = re.sub(
                r"(^\*\*Last updated:\*\*.*$)",
                lambda m: m.group(1) + f"\n**Current focus:** {focus}",
                text,
                count=1,
                flags=re.M,
            )

    lines = [f"### {date} · {agent}", f"- Did: {did}"]
    if next_action:
        next_action = _collapse(next_action)
        lines.append(f"- Next: {next_action}")
    if blocker:
        blocker = _collapse(blocker)
        lines.append(f"- Blocker: {blocker}")
    block = "\n".join(lines)

    if not re.search(r"^##\s+Session log\s*$", text, flags=re.M):
        text = text.rstrip() + "\n\n## Session log\n"
    text = text.rstrip() + "\n\n" + block + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return {
        "ok": True,
        "path": str(path),
        "date": date,
        "agent": agent,
        "entry": block,
    }


def append_decision(
    brain_root: Path,
    title: str,
    context: str,
    decision: str,
    tradeoffs: str,
    status: str = "Accepted",
    date: str | None = None,
) -> dict:
    _require(title=title, context=context, decision=decision, tradeoffs=tradeoffs)
    title = _collapse(title)
    context = _collapse(context)
    decision = _collapse(decision)
    tradeoffs = _collapse(tradeoffs)
    status = _collapse(status or "Accepted")
    date = date or _today()
    path = Path(brain_root) / ".context" / "DECISIONS.md"
    text = _read(path)
    nums = [int(n) for n in re.findall(r"^##\s+DR-(\d+)\b", text, flags=re.M)]
    number = max(nums, default=0) + 1
    dr_id = f"DR-{number:03d}"
    entry = (
        f"## {dr_id} — {title} ({date})\n\n"
        f"**Status:** {status}\n"
        f"**Context:** {context}\n"
        f"**Decision:** {decision}\n"
        f"**Trade-offs accepted:** {tradeoffs}\n"
    )
    _append(path, entry)
    return {"ok": True, "id": dr_id, "title": title, "date": date, "path": str(path)}


def append_lesson(
    brain_root: Path,
    title: str,
    mistake: str,
    rule: str,
    context: str,
    date: str | None = None,
) -> dict:
    _require(title=title, mistake=mistake, rule=rule, context=context)
    title = _collapse(title)
    mistake = _collapse(mistake)
    rule = _collapse(rule)
    context = _collapse(context)
    date = date or _today()
    path = Path(brain_root) / ".context" / "LESSONS.md"
    entry = (
        f"## [{date}] {title}\n\n"
        f"**Mistake:** {mistake}\n"
        f"**Rule:** {rule}\n"
        f"**Context:** {context}\n"
    )
    _append(path, entry)
    return {"ok": True, "title": title, "date": date, "path": str(path)}


def _heading_entries(text: str, pattern: re.Pattern):
    """Find level-2 headings matching pattern outside fenced code blocks."""
    in_fence = False
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = pattern.match(line)
        if m:
            out.append(m)
    return out


def summarize_state(brain_root: Path) -> dict:
    root = Path(brain_root)
    state_path = root / ".context" / "PROJECT_STATE.md"
    text = _read(state_path)

    def first(pattern: str):
        m = re.search(pattern, text, flags=re.M)
        return m.group(1).strip() if m else None

    last_updated = first(r"^\*\*Last updated:\*\*\s*(.+)$")
    phase = first(r"^\*\*Current phase:\*\*\s*(.+)$")
    focus = first(r"^\*\*Current focus:\*\*\s*(.+)$")
    owner = first(r"^\*\*Owner:\*\*\s*(.+)$")

    stale_days = None
    if last_updated:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", last_updated)
        if m:
            try:
                stale_days = (_dt.date.today() - _dt.date.fromisoformat(m.group(1))).days
            except ValueError:
                stale_days = None

    next_actions: list[str] = []
    for line in _section_lines(text, "Next actions") or []:
        m = re.match(r"^\s*(?:\d+\.|-|\*)\s+(.*\S)\s*$", line)
        if m:
            next_actions.append(m.group(1))
    blockers: list[str] = []
    for line in _section_lines(text, "Blockers & open questions") or []:
        m = re.match(r"^\s*[-*]\s+(.*\S)\s*$", line)
        if m and m.group(1).strip().rstrip(".").casefold() not in ("none", "无"):
            blockers.append(m.group(1).strip())
    session_lines = _section_lines(text, "Session log") or []
    entries = [ln[4:].strip() for ln in session_lines if ln.startswith("### ")]

    decisions_text = _read(root / ".context" / "DECISIONS.md")
    decisions = []
    for m in _heading_entries(
        decisions_text,
        re.compile(r"^##\s+(DR-(\d+))\s+[—–-]\s+(.*?)\s+\((\d{4}-\d{2}-\d{2})\)\s*$"),
    ):
        decisions.append(
            {"id": f"DR-{int(m.group(2)):03d}", "title": m.group(3), "date": m.group(4)}
        )
    lessons_text = _read(root / ".context" / "LESSONS.md")
    lessons = []
    for m in _heading_entries(
        lessons_text,
        re.compile(r"^##\s+\[(\d{4}-\d{2}-\d{2}|bootstrap)\]\s+(.*?)\s*$"),
    ):
        lessons.append({"date": m.group(1), "title": m.group(2)})

    return {
        "path": str(state_path),
        "last_updated": last_updated,
        "stale_days": stale_days,
        "phase": phase,
        "focus": focus,
        "owner": owner,
        "next_actions": next_actions,
        "blockers": blockers,
        "session_log_entries": len(entries),
        "last_session": entries[-1] if entries else None,
        "decisions": decisions,
        "lessons": lessons,
    }
