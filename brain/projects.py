"""Project scope: lightweight per-project .context, active-project registry and resolution."""

from __future__ import annotations

import datetime as _dt
import json
import os
from pathlib import Path

from . import context, paths

PROJECT_STATE_TEMPLATE = """# PROJECT_STATE.md — {name}

**Last updated:** {date}
**Owner:** {owner}
**Current phase:** Active
**Current focus:** project onboarded to allen-agent-brain

This is the **project-local** handoff state. Global shared rules, cross-project decisions/lessons and the skill hub live under `~/.agents/brain/` (read `~/.agents/brain/AGENTS.md` first). Read this file at session start and append a handoff at session end with `brain handoff --project . --agent <name> --did "..." --next "..."`.

---

## Phase status

| Phase | Description | Status |
| --- | --- | --- |
| Current | <!-- fill: what this project is doing now --> | Active |

## Active work

<!-- fill: what is being worked on right now -->

## Next actions

1. <!-- fill: next concrete step for this project -->

## Blockers & open questions

- None.

## Session log
"""

PROJECT_DECISIONS_TEMPLATE = """# DECISIONS.md — {name}

Project-scoped, append-only decisions. Cross-project decisions live in `~/.agents/brain/.context/DECISIONS.md`.
Append with `brain decision --scope project "<title>" --context "..." --decision "..." --tradeoffs "..."`; never rewrite history — supersede with a new entry that references the old one.

Entry format:

```markdown
## DR-NNN — <title> (YYYY-MM-DD)

**Status:** Accepted | Superseded by DR-MMM
**Context:** the situation and the options that were on the table.
**Decision:** what was chosen.
**Trade-offs accepted:** what this costs us, stated honestly.
```
"""

PROJECT_LESSONS_TEMPLATE = """# {name} — Project Lessons Learned

Project-scoped corrections. Cross-project lessons live in `~/.agents/brain/.context/LESSONS.md`.
Append with `brain lesson --scope project "<title>" --mistake "..." --rule "..." --context "..."`.

Entry format:

```markdown
## [YYYY-MM-DD] Short title

**Mistake:** what went wrong, one sentence — the class of error, not the symptom.
**Rule:** the specific behaviour that prevents recurrence.
**Context:** where this applies (paths, layers, situations).
```
"""

PROJECT_PLAN_TEMPLATE = """# PLAN.md — {name}

Project-local plan / backlog for multi-step work. Keep it current: big items become checkboxes, decisions that are settled move to `DECISIONS.md`, and completed milestones are summarized in `PROJECT_STATE.md` session log.

## 待实施

- [ ] <!-- fill: planned work item; link specs/docs when they exist -->

## 待确认

- <!-- fill: open questions that need the owner's decision -->

## 已完成

<!-- move finished items here with a date; do not silently delete history -->
"""

PROJECT_README_TEMPLATE = """# `.context/` — {name}

Project-local memory for **{name}**. The global operating contract lives at `~/.agents/brain/AGENTS.md` and wins on conflict.

Read order:

1. `~/.agents/brain/AGENTS.md` + global `.context/` (shared rules, cross-project decisions/lessons)
2. `.context/PROJECT_STATE.md` — project handoff state (read at start, update with `brain handoff --project . ...` at end)
3. `.context/PLAN.md` — planned multi-step work, checkboxes and open questions
4. `.context/DECISIONS.md` — project-only locked decisions (`brain decision --scope project ...`)
5. `.context/LESSONS.md` — project-only lessons (`brain lesson --scope project ...`)
"""

PROJECT_AGENTS_TEMPLATE = """<!-- created by brain init on {date} · project-local supplement to ~/.agents/brain/AGENTS.md -->
# {name} — Project Agent Notes

本文件是项目补充。全局契约 **`~/.agents/brain/AGENTS.md`** 优先；本文件不能放宽全局护栏。

## 开始与结束

1. 先读全局契约与全局状态：`~/.agents/brain/AGENTS.md`、`~/.agents/brain/.context/{{PROJECT_STATE,DECISIONS,LESSONS}}.md`。
2. 再读本项目状态：`.context/PROJECT_STATE.md`、`.context/DECISIONS.md`、`.context/LESSONS.md`。
3. 结束时更新本项目交接：`brain handoff --project . --agent <claude|codex|...> --did "..." --next "..."`。
4. 项目内决策/教训：`brain decision --scope project ...` / `brain lesson --scope project ...`。

## Project specifics

<!-- fill: tech stack, build/lint/test commands, architecture constraints, directory conventions -->
"""

PROJECT_CLAUDE_TEMPLATE = """# {name} — agent entry point

Project-local supplement to the global contract at `~/.agents/brain/AGENTS.md` (read that first).
Project handoff state: `.context/PROJECT_STATE.md` (update with `brain handoff --project . ...`).

@AGENTS.md
"""


def _today() -> str:
    return _dt.date.today().isoformat()


def registry_path(home: Path | None = None) -> Path:
    return paths.projects_file(home)


def read_registry(home: Path | None = None) -> tuple[list[dict], list[str]]:
    path = registry_path(home)
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [], [f"{path}: unreadable projects registry ({exc})"]
    raw = data.get("projects", []) if isinstance(data, dict) else []
    if not isinstance(raw, list):
        return [], [f"{path}: 'projects' must be a list"]
    entries: list[dict] = []
    issues: list[str] = []
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            p = item["path"]
            entries.append({
                "name": str(item.get("name") or Path(p).name),
                "path": p,
                "added_at": str(item.get("added_at") or ""),
            })
        else:
            issues.append(f"{path}: invalid project entry {item!r}")
    return entries, issues


def write_registry(entries: list[dict], home: Path | None = None) -> Path:
    path = registry_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": 1, "projects": entries}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _same_path(a: str | Path, b: str | Path) -> bool:
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return str(a) == str(b)


def register_project(root: Path, name: str | None = None, home: Path | None = None, date: str | None = None) -> tuple[dict, bool]:
    entries, issues = read_registry(home)
    if issues:
        raise ValueError("; ".join(issues))
    root = Path(root).expanduser().resolve()
    proj_name = (name or root.name).strip() or root.name
    for entry in entries:
        if _same_path(entry["path"], root):
            changed = False
            if entry["name"] != proj_name:
                entry["name"] = proj_name
                changed = True
            if changed:
                write_registry(entries, home)
            return entry, changed
    entry = {"name": proj_name, "path": str(root), "added_at": date or _today()}
    entries.append(entry)
    entries.sort(key=lambda e: (e["name"].casefold(), e["path"]))
    write_registry(entries, home)
    return entry, True


def forget_project(path_str: str, home: Path | None = None) -> dict:
    entries, issues = read_registry(home)
    if issues:
        raise ValueError("; ".join(issues))
    candidate = Path(path_str).expanduser()
    if not candidate.is_absolute():
        candidate = (Path.cwd() / candidate).resolve()
    for idx, entry in enumerate(entries):
        if _same_path(entry["path"], candidate):
            removed = entries.pop(idx)
            write_registry(entries, home)
            return removed
    raise ValueError(f"project not registered: {path_str}")


def resolve_project(start: str | Path | None = None) -> Path:
    """Find the nearest ancestor directory that has .context/PROJECT_STATE.md."""
    raw = Path(start) if start is not None else Path(os.getcwd())
    raw = raw.expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    p = raw.resolve()
    if p.is_file():
        p = p.parent
    if not p.exists():
        raise ValueError(f"project path does not exist: {raw}")
    for cand in (p, *p.parents):
        if (cand / ".context" / "PROJECT_STATE.md").is_file():
            return cand
    raise ValueError(
        f"not a brain project (missing .context/PROJECT_STATE.md): {raw} — run `brain init` there first"
    )


def list_projects(home: Path | None = None) -> tuple[list[dict], list[str]]:
    entries, issues = read_registry(home)
    result: list[dict] = []
    for entry in entries:
        root = Path(entry["path"])
        state_file = root / ".context" / "PROJECT_STATE.md"
        item: dict = {
            "name": entry["name"],
            "path": entry["path"],
            "added_at": entry.get("added_at") or "",
            "exists": root.is_dir(),
            "has_state": state_file.is_file(),
        }
        if item["has_state"]:
            summary = context.summarize_state(root)
            item.update({
                "last_updated": summary.get("last_updated"),
                "stale_days": summary.get("stale_days"),
                "phase": summary.get("phase"),
                "focus": summary.get("focus"),
                "next_actions": summary.get("next_actions", []),
                "blockers": summary.get("blockers", []),
                "session_log_entries": summary.get("session_log_entries", 0),
                "decisions": len(summary.get("decisions", [])),
                "lessons": len(summary.get("lessons", [])),
            })
        else:
            item.update({
                "last_updated": None,
                "stale_days": None,
                "phase": None,
                "focus": None,
                "next_actions": [],
                "blockers": [],
                "session_log_entries": 0,
                "decisions": 0,
                "lessons": 0,
            })
        result.append(item)
    return result, issues


def init_project(
    root: str | Path,
    name: str | None = None,
    home: Path | None = None,
    date: str | None = None,
) -> dict:
    root_path = Path(root).expanduser()
    if not root_path.is_absolute():
        root_path = Path.cwd() / root_path
    root_path = root_path.resolve()
    if not root_path.is_dir():
        raise ValueError(f"project directory does not exist: {root_path}")
    brain = paths.brain_root().resolve()
    if root_path == brain:
        raise ValueError("this is the global brain repository itself; run `brain init` in a project directory instead")
    proj_name = (name or root_path.name).strip() or root_path.name
    date = date or _today()
    owner = os.environ.get("USER") or os.environ.get("USERNAME") or "maintainers"
    files = {
        ".context/PROJECT_STATE.md": PROJECT_STATE_TEMPLATE.format(name=proj_name, date=date, owner=owner),
        ".context/PLAN.md": PROJECT_PLAN_TEMPLATE.format(name=proj_name),
        ".context/DECISIONS.md": PROJECT_DECISIONS_TEMPLATE.format(name=proj_name),
        ".context/LESSONS.md": PROJECT_LESSONS_TEMPLATE.format(name=proj_name),
        ".context/README.md": PROJECT_README_TEMPLATE.format(name=proj_name),
        "AGENTS.md": PROJECT_AGENTS_TEMPLATE.format(name=proj_name, date=date),
        "CLAUDE.md": PROJECT_CLAUDE_TEMPLATE.format(name=proj_name),
    }
    created: list[str] = []
    existing: list[str] = []
    for rel in (
        ".context/PROJECT_STATE.md",
        ".context/PLAN.md",
        ".context/DECISIONS.md",
        ".context/LESSONS.md",
        ".context/README.md",
        "AGENTS.md",
        "CLAUDE.md",
    ):
        target = root_path / rel
        if target.exists() or target.is_symlink():
            existing.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(files[rel], encoding="utf-8")
        created.append(rel)
    entry, registry_changed = register_project(root_path, name=proj_name, home=home, date=date)
    payload: dict = {
        "ok": True,
        "project": str(root_path),
        "name": proj_name,
        "created": created,
        "existing": existing,
        "registered": registry_changed,
        "project_state": str(root_path / ".context" / "PROJECT_STATE.md"),
        "registry_file": str(registry_path(home)),
    }
    if "AGENTS.md" in existing:
        payload["warning"] = "AGENTS.md already existed and was preserved; make sure it points to ~/.agents/brain/AGENTS.md and .context/PROJECT_STATE.md"
    return payload
