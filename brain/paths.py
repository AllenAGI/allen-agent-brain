"""Path helpers. HOME is read at call time, never captured at import time."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def user_home() -> Path:
    return Path(os.environ.get("HOME") or os.path.expanduser("~")).resolve()


def brain_root() -> Path:
    """Repository root; override with AGENT_BRAIN_HOME (used by tests and alternate clones)."""
    override = os.environ.get("AGENT_BRAIN_HOME")
    if override:
        return Path(override).expanduser().resolve()
    return REPO_ROOT


def config_dir(home: Path | None = None) -> Path:
    return (home or user_home()) / ".config" / "agent-brain"


def sources_file(home: Path | None = None) -> Path:
    return config_dir(home) / "sources.json"


def projects_file(home: Path | None = None) -> Path:
    return config_dir(home) / "projects.json"


def expand_path(raw: str, home: Path | None = None) -> Path:
    """Expand ~ and resolve a stored path. Relative paths are relative to HOME."""
    home = home or user_home()
    p = Path(os.path.expanduser(str(raw)))
    if not p.is_absolute():
        p = home / p
    return p.resolve()


def context_dir(brain: Path) -> Path:
    return Path(brain) / ".context"
