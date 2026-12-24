"""Skill hub: scan SKILL.md packages, external registry, contract lint, linkage model."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

CONTRACT_SECTIONS = [
    "Activation Contract",
    "Hard Rules",
    "Decision Gates",
    "Execution Steps",
    "Output Contract",
]

KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SECRET_PATTERNS = [
    re.compile(r"sk_live_[A-Za-z0-9]{10,}"),
    re.compile(r"ghp_[A-Za-z0-9]{36,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n\s*[A-Za-z0-9+/=]{20,}"),
]


@dataclass
class Skill:
    name: str
    category: str
    path: Path
    skill_md: Path
    description: str
    source: str  # "hub" | "external"
    declared_name: str = ""
    frontmatter: dict = field(default_factory=dict)
    body: str = ""
    text: str = ""


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Minimal YAML frontmatter parser: enough for name/description scalars and block scalars."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        return {}, text
    fm_lines = lines[1:end]
    body = "\n".join(lines[end + 1:])
    data: dict[str, str] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.lstrip().startswith("#") or line[:1].isspace():
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if value in (">", ">-", ">+", "|", "|-", "|+"):
            folded = value.startswith(">")
            block: list[str] = []
            i += 1
            while i < len(fm_lines):
                ln = fm_lines[i]
                if ln.strip() == "":
                    block.append("")
                    i += 1
                elif ln[:1].isspace():
                    block.append(ln.strip())
                    i += 1
                else:
                    break
            if folded:
                data[key] = " ".join(x for x in block if x).strip()
            else:
                data[key] = "\n".join(block).strip()
        else:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            i += 1
            parts = [value] if value else []
            while i < len(fm_lines) and fm_lines[i][:1].isspace():
                parts.append(fm_lines[i].strip())
                i += 1
            data[key] = " ".join(p for p in parts if p).strip()
    return data, body


def _read_skill(skill_dir: Path, name: str, category: str, source: str) -> Skill | None:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return None
    try:
        text = skill_md.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    fm, body = parse_frontmatter(text)
    desc = " ".join(str(fm.get("description", "")).split())
    return Skill(
        name=name,
        category=category,
        path=skill_dir.resolve(),
        skill_md=skill_md.resolve(),
        description=desc,
        source=source,
        declared_name=str(fm.get("name", "")).strip(),
        frontmatter=fm,
        body=body,
        text=text,
    )


def scan_skill_tree(root: Path, source: str) -> list[Skill]:
    """Scan a skills directory: supports <root>/<name>/SKILL.md and <root>/<category>/<name>/SKILL.md."""
    skills: list[Skill] = []
    root = Path(root)
    if not root.is_dir():
        return skills
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")):
            continue
        if (child / "SKILL.md").is_file():
            s = _read_skill(child, child.name, "uncategorized", source)
            if s:
                skills.append(s)
            continue
        for sub in sorted(child.iterdir()):
            if not sub.is_dir() or sub.name.startswith((".", "_")):
                continue
            if (sub / "SKILL.md").is_file():
                s = _read_skill(sub, sub.name, child.name, source)
                if s:
                    skills.append(s)
    return skills


def load_hub_skills(brain_root: Path) -> list[Skill]:
    return scan_skill_tree(Path(brain_root) / "skills", "hub")


def read_sources(home: Path | None = None) -> tuple[dict[str, str], list[str]]:
    """Return (external name -> configured path, issues)."""
    sf = paths.sources_file(home)
    issues: list[str] = []
    if not sf.exists():
        return {}, issues
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"{sf}: unreadable sources file ({exc})"]
    raw = data.get("external", {}) if isinstance(data, dict) else {}
    if not isinstance(raw, dict):
        return {}, [f"{sf}: 'external' must be an object"]
    out: dict[str, str] = {}
    for name, value in raw.items():
        if isinstance(value, str):
            out[name] = value
        elif isinstance(value, dict) and isinstance(value.get("path"), str):
            out[name] = value["path"]
        else:
            issues.append(f"{sf}: external '{name}' has no path")
    return out, issues


def write_sources(external: dict[str, str], home: Path | None = None) -> Path:
    sf = paths.sources_file(home)
    sf.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": 1, "external": dict(sorted(external.items()))}
    sf.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return sf


def load_external_skills(home: Path | None = None) -> tuple[list[Skill], list[str]]:
    external, issues = read_sources(home)
    skills: list[Skill] = []
    for name in sorted(external):
        configured = paths.expand_path(external[name], home)
        if not (configured / "SKILL.md").is_file():
            issues.append(f"external skill '{name}': missing {configured / 'SKILL.md'}")
            continue
        s = _read_skill(configured, name, "external", "external")
        if s is None:
            issues.append(f"external skill '{name}': unreadable {configured / 'SKILL.md'}")
            continue
        skills.append(s)
    return skills, issues


def collect_skills(brain_root: Path, home: Path | None = None) -> tuple[list[Skill], dict]:
    """Return unique skills by name plus metadata (hub/external counts, conflicts, issues)."""
    hub = load_hub_skills(brain_root)
    external, ext_issues = load_external_skills(home)
    conflicts: list[dict] = []
    seen: dict[str, Skill] = {}
    for s in hub + external:
        if s.name in seen:
            if seen[s.name].path != s.path:
                conflicts.append({
                    "name": s.name,
                    "kept": str(seen[s.name].path),
                    "ignored": str(s.path),
                })
            continue
        seen[s.name] = s
    skills = sorted(seen.values(), key=lambda s: s.name.lower())
    meta = {
        "hub": len(hub),
        "external": len(external),
        "total": len(skills),
        "conflicts": conflicts,
        "issues": ext_issues,
    }
    return skills, meta


def managed_roots(brain_root: Path, home: Path | None = None) -> list[Path]:
    """Every canonical root the tool is allowed to create/repair links into."""
    roots = [(Path(brain_root).resolve() / "skills")]
    external, _ = read_sources(home)
    for raw in external.values():
        try:
            roots.append(paths.expand_path(raw, home))
        except (OSError, RuntimeError):
            continue
    return roots


def _iter_headings(body: str):
    """Yield (level, title, content) for markdown headings outside fenced code blocks."""
    lines = body.splitlines()
    in_fence = False
    headings: list[tuple[int, int, str]] = []  # line index, level, title
    for idx, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m:
            headings.append((idx, len(m.group(1)), m.group(2).strip()))
    for pos, (idx, level, title) in enumerate(headings):
        end = len(lines)
        for nxt in headings[pos + 1:]:
            if nxt[1] <= level:
                end = nxt[0]
                break
        content = "\n".join(lines[idx + 1:end]).strip()
        yield level, title, content


def ascii_sections(body: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    for level, title, content in _iter_headings(body):
        if level == 2:
            sections[title.strip().casefold()] = content
    return sections


def lint_skill(skill: Skill, contract: bool = False) -> dict:
    """Quality gate. Returns {"errors": [...], "warnings": [...]}."""
    errors: list[str] = []
    warnings: list[str] = []
    fm = skill.frontmatter
    if not fm:
        errors.append("missing YAML frontmatter")
    declared = skill.declared_name
    if not declared:
        errors.append("frontmatter.name is missing")
    else:
        if declared != skill.name:
            msg = f"frontmatter.name '{declared}' != folder name '{skill.name}'"
            (errors if contract else warnings).append(msg)
        if not KEBAB_RE.match(declared):
            msg = f"frontmatter.name '{declared}' is not kebab-case"
            (errors if contract else warnings).append(msg)
    desc = skill.description
    if not desc:
        errors.append("frontmatter.description is missing")
    else:
        if desc.upper() in ("TODO", "TBD"):
            errors.append("frontmatter.description is a placeholder")
        if len(desc) > 140:
            errors.append(f"frontmatter.description is {len(desc)} chars (max 140)")
        if len(desc) < 20:
            (errors if contract else warnings).append(
                f"frontmatter.description is {len(desc)} chars (min 20)"
            )
    sections = ascii_sections(skill.body)
    for heading in CONTRACT_SECTIONS:
        content = sections.get(heading.casefold())
        if content is None:
            (errors if contract else warnings).append(f"missing section: ## {heading}")
        elif not content.strip():
            (errors if contract else warnings).append(f"empty section: ## {heading}")
    # placeholders: line starts with TODO/TBD, or a whole table cell
    for lineno, line in enumerate(skill.text.splitlines(), 1):
        stripped = line.strip()
        if re.match(r"^(TODO|TBD)\b", stripped, flags=re.IGNORECASE):
            errors.append(f"line {lineno}: placeholder marker ({stripped[:40]})")
            continue
        if stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if any(c.upper() in ("TODO", "TBD") for c in cells):
                errors.append(f"line {lineno}: placeholder table cell")
    for pattern in SECRET_PATTERNS:
        if pattern.search(skill.text):
            errors.append("possible live credential in skill text")
            break
    if re.search(r"(?:^|[\s(])/(?:home|Users)/[A-Za-z0-9._-]+", skill.body) or re.search(
        r"[A-Za-z]:\\Users\\", skill.body
    ):
        warnings.append("contains an absolute local path (skill stops being portable)")
    non_empty = sum(1 for ln in skill.text.splitlines() if ln.strip())
    if non_empty > 400:
        warnings.append(f"{non_empty} non-empty lines (max 400)")
    if "references/" in skill.body and not (skill.path / "references").exists():
        warnings.append("mentions references/ but the folder does not exist")
    return {"errors": errors, "warnings": warnings}


SKILL_TEMPLATE = """---
name: {name}
description: {description}
---

# {name}

## Activation Contract

- **Use when:** TODO: the concrete trigger for this skill.
- **Not for:** TODO: the neighbouring case this skill should not handle.

## Hard Rules

1. TODO: a testable rule.

## Decision Gates

| Observation | Action |
| --- | --- |
| TODO | TODO |

## Execution Steps

1. TODO: exact command or path, in order.

## Output Contract

- TODO: the fields the caller gets back.
"""


def new_skill(brain_root: Path, name: str, category: str, description: str) -> Path:
    if not KEBAB_RE.match(name):
        raise ValueError(f"skill name must be kebab-case: {name!r}")
    if not KEBAB_RE.match(category):
        raise ValueError(f"category must be kebab-case: {category!r}")
    if not description.strip():
        raise ValueError("description must not be empty")
    target = Path(brain_root) / "skills" / category / name
    if target.exists():
        raise ValueError(f"skill already exists: {target}")
    target.mkdir(parents=True)
    text = SKILL_TEMPLATE.format(name=name, description=description.strip())
    (target / "SKILL.md").write_text(text, encoding="utf-8")
    return target
