"""Agent harness conventions and safe, link-only installation into them."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import paths, skills as skills_mod


@dataclass(frozen=True)
class Harness:
    id: str
    label: str
    home: str
    instructions: str | None = None
    skills: str | None = None
    note: str = ""


HARNESSES: tuple[Harness, ...] = (
    Harness("claude", "Claude Code", "~/.claude", "~/.claude/CLAUDE.md", "~/.claude/skills"),
    Harness("codex", "Codex", "~/.codex", "~/.codex/AGENTS.md", "~/.codex/skills"),
    Harness(
        "antigravity",
        "Antigravity",
        "~/.gemini/config",
        "~/.gemini/config/AGENTS.md",
        "~/.gemini/config/skills",
        "global customization root; also reads ~/.agents/skills via skills.json",
    ),
    Harness(
        "gemini",
        "Gemini CLI",
        "~/.gemini",
        "~/.gemini/GEMINI.md",
        None,
        "discovers ~/.agents/skills directly",
    ),
    Harness("qwen", "Qwen Code", "~/.qwen", "~/.qwen/QWEN.md", "~/.qwen/skills"),
    Harness(
        "agents",
        "Cross-tool hub",
        "~/.agents",
        None,
        "~/.agents/skills",
        "shared skill directory for cross-tool harnesses",
    ),
)

_BY_ID = {h.id: h for h in HARNESSES}


def all_harnesses() -> tuple[Harness, ...]:
    return HARNESSES


def get_harness(hid: str) -> Harness:
    if hid not in _BY_ID:
        raise ValueError(f"unknown harness '{hid}' (choose from: {', '.join(_BY_ID)})")
    return _BY_ID[hid]


def home_path(spec: str, home: Path | None = None) -> Path:
    home = home or paths.user_home()
    if spec.startswith("~/"):
        return home / spec[2:]
    return Path(spec)


def installed(h: Harness, home: Path | None = None) -> bool:
    return home_path(h.home, home).is_dir()


def link_target(link: Path) -> Path | None:
    """Absolute, normalized target of a symlink (works even when the target is missing)."""
    try:
        raw = os.readlink(link)
    except OSError:
        return None
    target = Path(raw)
    if not target.is_absolute():
        target = link.parent / target
    return Path(os.path.normpath(str(target)))


def link_state(link: Path, canonical: Path | None) -> tuple[str, str | None]:
    """State of `link` relative to expected `canonical` path.

    ok / missing / dead / mispointed / native.
    """
    is_link = link.is_symlink()
    exists = link.exists()
    if not exists and not is_link:
        return "missing", None
    if is_link:
        target = link_target(link)
        assert target is not None
        if not target.exists():
            return "dead", str(target)
        if canonical is not None and target.resolve() == Path(canonical).resolve():
            return "ok", str(target)
        return "mispointed", str(target)
    if canonical is not None and link.resolve() == Path(canonical).resolve():
        return "ok", None
    return "native", None


def is_managed_target(target: Path, managed_roots: list[Path]) -> bool:
    t = Path(os.path.normpath(str(target)))
    for root in managed_roots:
        r = Path(os.path.normpath(str(root)))
        if t == r or r in t.parents:
            return True
    return False


def is_managed_link(link: Path, managed_roots: list[Path]) -> bool:
    target = link_target(link)
    if target is None:
        return False
    if is_managed_target(target, managed_roots):
        return True
    try:
        if link.exists() and is_managed_target(link.resolve(), managed_roots):
            return True
    except OSError:
        pass
    return False


def _remove_link(link: Path) -> None:
    if os.name == "nt":
        try:
            os.rmdir(link)  # junction
            return
        except OSError:
            pass
    os.unlink(link)


remove_link = _remove_link


def _create_link(link: Path, target: Path, is_dir: bool = True) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    target = Path(target)
    if os.name == "nt":
        try:
            os.symlink(str(target), str(link), target_is_directory=is_dir)
            return
        except OSError:
            if is_dir:
                proc = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                    capture_output=True,
                    text=True,
                )
                if proc.returncode == 0:
                    return
                raise OSError(f"could not create link {link} -> {target}: {proc.stderr.strip()}")
            raise
    if is_dir:
        os.symlink(str(target), str(link), target_is_directory=True)
    else:
        os.symlink(str(target), str(link))


def _select_harnesses(harness_ids: list[str] | None, home: Path):
    explicit = bool(harness_ids)
    if harness_ids:
        selected = [get_harness(h) for h in harness_ids]
    else:
        selected = list(HARNESSES)
    return explicit, selected


def sync_skills(
    brain_root: Path,
    home: Path | None = None,
    harness_ids: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    """Create/repair per-skill links from each harness skills dir to the canonical skill dirs."""
    home = home or paths.user_home()
    brain_root = Path(brain_root).resolve()
    skills_list, meta = skills_mod.collect_skills(brain_root, home)
    managed = skills_mod.managed_roots(brain_root, home)
    explicit, selected = _select_harnesses(harness_ids, home)
    report: dict = {
        "ok": True,
        "dry_run": bool(dry_run),
        "skills": len(skills_list),
        "conflicts": meta["conflicts"],
        "harness": {},
        "collisions": [],
    }
    if meta["conflicts"]:
        report["ok"] = False

    for h in selected:
        entry: dict = {
            "label": h.label,
            "installed": installed(h, home),
            "ok": 0,
            "created": [],
            "updated": [],
            "removed": [],
            "collisions": [],
        }
        report["harness"][h.id] = entry
        if h.skills is None:
            entry["skipped"] = "no skills directory (uses another harness target)"
            continue
        is_installed = entry["installed"]
        if not is_installed and not explicit:
            entry["skipped"] = "not installed"
            continue
        sdir = home_path(h.skills, home)
        desired = {s.name: s for s in skills_list}
        if not sdir.is_dir() and not dry_run:
            sdir.mkdir(parents=True, exist_ok=True)

        for name in sorted(desired):
            s = desired[name]
            canonical = s.path.resolve()
            link = sdir / name
            if Path(os.path.normpath(str(link))) == Path(os.path.normpath(str(canonical))):
                entry["ok"] += 1
                continue
            state, detail = link_state(link, canonical)
            try:
                if state == "ok":
                    entry["ok"] += 1
                elif state == "missing":
                    if not dry_run:
                        _create_link(link, canonical, is_dir=True)
                    entry["created"].append(name)
                elif state in ("dead", "mispointed"):
                    if is_managed_link(link, managed):
                        if not dry_run:
                            _remove_link(link)
                            _create_link(link, canonical, is_dir=True)
                        entry["updated"].append(name)
                    else:
                        entry["collisions"].append(
                            {"name": name, "reason": f"{state} symlink to unmanaged target", "target": detail}
                        )
                else:  # native
                    entry["collisions"].append(
                        {"name": name, "reason": "native skill exists (not overwritten)", "path": str(link)}
                    )
            except OSError as exc:
                entry["collisions"].append({"name": name, "reason": f"link error: {exc}"})

        # prune dead links that ours/managed and no longer backed by a skill
        if sdir.is_dir():
            for item in sorted(sdir.iterdir()):
                if item.name in desired:
                    continue
                if item.is_symlink() and not item.exists() and is_managed_link(item, managed):
                    try:
                        if not dry_run:
                            _remove_link(item)
                        entry["removed"].append(item.name)
                    except OSError as exc:
                        entry["collisions"].append(
                            {"name": item.name, "reason": f"remove error: {exc}"}
                        )

        if entry["collisions"]:
            report["ok"] = False
            report["collisions"].extend(
                dict(c, harness=h.id) for c in entry["collisions"]
            )
    return report


def ensure_brain_link(brain_root: Path, home: Path, dry_run: bool = False) -> dict:
    """Maintain ~/.agents/brain -> repository root."""
    brain_root = Path(brain_root).resolve()
    link = home / ".agents" / "brain"
    state, detail = link_state(link, brain_root)
    rep = {"path": str(link), "target": str(brain_root), "state": state}
    if state == "ok":
        rep["state"] = "ok"
    elif state == "missing":
        if not dry_run:
            _create_link(link, brain_root, is_dir=True)
        rep["state"] = "created"
    elif state == "dead":
        if not dry_run:
            _remove_link(link)
            _create_link(link, brain_root, is_dir=True)
        rep["state"] = "updated"
    elif state == "mispointed":
        if is_managed_link(link, [brain_root.parent]):
            if not dry_run:
                _remove_link(link)
                _create_link(link, brain_root, is_dir=True)
            rep["state"] = "updated"
        else:
            rep["state"] = "collision"
            rep["collision"] = f"existing symlink to {detail} preserved"
    else:  # native directory
        rep["state"] = "collision"
        rep["collision"] = "existing directory/file preserved"
    return rep


def install_instructions(
    brain_root: Path,
    home: Path | None = None,
    harness_ids: list[str] | None = None,
    dry_run: bool = False,
) -> dict:
    """Link each installed harness's global instruction file to the brain's AGENTS.md."""
    home = home or paths.user_home()
    brain_root = Path(brain_root).resolve()
    canonical = brain_root / "AGENTS.md"
    if not canonical.is_file():
        raise ValueError(f"missing {canonical}")
    brain_link = ensure_brain_link(brain_root, home, dry_run=dry_run)
    brain_link_ok = brain_link["state"] in ("ok", "created", "updated")
    target = (home / ".agents" / "brain" / "AGENTS.md") if brain_link_ok else canonical
    managed = [brain_root] + skills_mod.managed_roots(brain_root, home)
    explicit, selected = _select_harnesses(harness_ids, home)
    report: dict = {
        "ok": brain_link["state"] != "collision",
        "dry_run": bool(dry_run),
        "brain_link": brain_link,
        "harness": {},
        "collisions": [],
    }
    for h in selected:
        entry: dict = {"label": h.label, "installed": installed(h, home)}
        report["harness"][h.id] = entry
        if h.instructions is None:
            entry["skipped"] = "no global instruction file"
            continue
        if not entry["installed"] and not explicit:
            entry["skipped"] = "not installed"
            continue
        path = home_path(h.instructions, home)
        state, detail = link_state(path, canonical)
        try:
            if state == "ok":
                entry["state"] = "ok"
            elif state == "missing":
                if not dry_run:
                    _create_link(path, target, is_dir=False)
                entry["state"] = "created"
            elif state in ("dead", "mispointed"):
                if is_managed_link(path, managed):
                    if not dry_run:
                        _remove_link(path)
                        _create_link(path, target, is_dir=False)
                    entry["state"] = "updated"
                else:
                    entry["state"] = "collision"
                    entry["detail"] = f"existing symlink to unmanaged target preserved ({detail})"
            else:  # native existing file
                entry["state"] = "collision"
                entry["detail"] = "existing instruction file preserved"
        except OSError as exc:
            entry["state"] = "collision"
            entry["detail"] = f"link error: {exc}"
        entry["path"] = str(path)
        if entry["state"] == "collision":
            report["ok"] = False
            report["collisions"].append({"harness": h.id, "path": str(path), "reason": entry.get("detail")})
    return report


def ensure_cli_link(repo_root: Path, home: Path, dry_run: bool = False) -> dict:
    """Expose bin/brain on PATH via ~/.local/bin/brain when ~/.local/bin exists."""
    bin_dir = home / ".local" / "bin"
    if not bin_dir.is_dir():
        return {"state": "skipped", "reason": f"{bin_dir} not found"}
    link = bin_dir / "brain"
    target = Path(repo_root).resolve() / "bin" / "brain"
    state, detail = link_state(link, target)
    rep = {"path": str(link), "target": str(target)}
    if state == "ok":
        rep["state"] = "ok"
    elif state == "missing":
        if not dry_run:
            _create_link(link, target, is_dir=False)
        rep["state"] = "created"
    elif state in ("dead", "mispointed") and is_managed_link(link, [Path(repo_root).resolve()]):
        if not dry_run:
            _remove_link(link)
            _create_link(link, target, is_dir=False)
        rep["state"] = "updated"
    else:
        rep["state"] = "collision"
        rep["detail"] = f"existing entry preserved ({detail or 'regular file'})"
    return rep
