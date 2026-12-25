"""Command-line interface for allen-agent-brain."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import __version__, context, harnesses, hookcfg, paths, projects, quota, skills as skills_mod, switch as switch_mod


class BrainError(Exception):
    pass


def _emit_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _extract_globals(argv: list[str]):
    json_mode = False
    quiet = False
    brain_override = None
    out: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            json_mode = True
        elif a in ("-q", "--quiet"):
            quiet = True
        elif a == "--brain":
            if i + 1 >= len(argv):
                raise BrainError("--brain requires a path")
            brain_override = argv[i + 1]
            i += 1
        elif a.startswith("--brain="):
            brain_override = a.split("=", 1)[1]
        else:
            out.append(a)
        i += 1
    return out, json_mode, quiet, brain_override


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="brain",
        description="Agent Brain: one shared contract, decision log, handoff state and skill hub for every coding agent.",
        epilog="Global flags (before or after the subcommand): --json, --quiet, --brain PATH.",
    )
    p.add_argument("--version", action="version", version=f"brain {__version__} (allen-agent-brain)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("status", help="show contract/skill link state and drift (exit 1 on drift)")

    d = sub.add_parser("doctor", help="status + lint + repo integrity checks (read-only)")
    d.add_argument("--contract", action="store_true", help="also enforce the skill contract on hub skills (default in doctor)")

    s = sub.add_parser("sync", help="link hub/external skills into every installed harness")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--harness", action="append", metavar="ID", help="limit to one harness (repeatable)")

    i = sub.add_parser("install", help="wire the brain into every installed harness (instructions + skills + CLI)")
    i.add_argument("--dry-run", action="store_true")
    i.add_argument("--harness", action="append", metavar="ID")
    i.add_argument("--no-skills", action="store_true", help="skip skill links")
    i.add_argument("--no-instructions", action="store_true", help="skip global instruction links")
    i.add_argument("--no-cli-link", action="store_true", help="skip ~/.local/bin/brain symlink")

    sub.add_parser("list", help="list hub and registered external skills")

    ini = sub.add_parser("init", help="initialize project-local .context/ + AGENTS.md and register the project")
    ini.add_argument("path", nargs="?", default=".")
    ini.add_argument("--name", help="project name (default: directory basename)")

    st = sub.add_parser("state", help="show the shared handoff state (global by default, or one project)")
    st.add_argument("--project", nargs="?", const=".", metavar="DIR", help="show a project-local state instead (default: cwd)")

    prj = sub.add_parser("projects", help="list active projects registered with brain")
    prj.add_argument("--forget", metavar="PATH", help="remove a project from the active registry")

    qg = sub.add_parser("quota-guard", help="hook entry: record active session and warn when the agent's quota is low")
    qg.add_argument("--agent", required=True, help="agent id, e.g. claude or codex")
    qg.add_argument("--project", default=None, metavar="DIR", help="override project directory used in the handoff hint")

    wq = sub.add_parser("watch-quota", help="check quota for the active agent; auto fallback handoff; failover only to Claude")
    wq.add_argument("--once", action="store_true", help="run one check (default)")
    wq.add_argument("--loop", action="store_true", help="keep polling (used by the systemd user service)")
    wq.add_argument("--dry-run", action="store_true")
    wq.add_argument("--interval", type=float, default=None, metavar="SECONDS")

    rp = sub.add_parser("resume-prompt", help="build the continuation prompt used when failing over to Claude")
    rp.add_argument("--project", nargs="?", const=".", default=None, metavar="DIR")
    rp.add_argument("--from", dest="from_agent", default=None, metavar="AGENT")

    ar = sub.add_parser("agent-run", help="run an agent CLI inside a switchable terminal wrapper")
    ar.add_argument("--agent", required=True, choices=switch_mod.SWITCH_AGENTS)
    ar.add_argument("command", nargs=argparse.REMAINDER, help="agent command after --")

    sw = sub.add_parser("switch", help="hand off and open a fresh interactive session for the same or any supported agent")
    sw.add_argument("target", nargs="?", choices=switch_mod.SWITCH_AGENTS, help="target agent (default: same as source)")
    sw.add_argument("--to", dest="to_agent", choices=switch_mod.SWITCH_AGENTS, help="target agent (claude, codex, antigravity, gemini, qwen)")
    sw.add_argument("--from", dest="from_agent", choices=switch_mod.SWITCH_AGENTS, help="source agent (default: active marker)")
    sw.add_argument("--project", nargs="?", const=".", default=None, metavar="DIR", help="project directory for handoff/context")
    sw.add_argument("--cwd", default=None, metavar="DIR", help="working directory for the new session")
    sw.add_argument("--did", default=None, help="custom handoff Did line")
    sw.add_argument("--next", dest="next_action", default=None, help="custom handoff Next line")
    sw.add_argument("--blocker", default=None, help="custom handoff Blocker line")
    sw.add_argument("--focus", default=None, help="update Current focus")
    sw.add_argument("--dry-run", action="store_true", help="plan without writing handoff or launching")

    hk = sub.add_parser("hooks", help="manage quota-guard hooks in harness configs (claude, codex, antigravity)")
    hk.add_argument("action", nargs="?", choices=["status", "install", "uninstall"], default="status")
    hk.add_argument("--agent", action="append", choices=["claude", "codex", "antigravity"], help="limit to one harness (repeatable)")
    hk.add_argument("--dry-run", action="store_true")

    qs = sub.add_parser("quota-service", help="install/uninstall the user systemd watcher for watch-quota")
    qs.add_argument("--uninstall", action="store_true")
    qs.add_argument("--dry-run", action="store_true")

    l = sub.add_parser("lint", help="lint a skill (or all skills) against the contract")
    l.add_argument("name", nargs="?")
    l.add_argument("--contract", action="store_true", help="missing/empty contract sections become errors")
    l.add_argument("--strict", action="store_true", help="warnings fail too")

    n = sub.add_parser("new", help="scaffold a new hub skill")
    n.add_argument("name")
    n.add_argument("--category", default="general")
    n.add_argument("--description", required=True)

    r = sub.add_parser("register", help="register an external skill directory (single source remains its own dir)")
    r.add_argument("name")
    r.add_argument("path")

    u = sub.add_parser("unregister", help="remove an external skill from the registry")
    u.add_argument("name")

    h = sub.add_parser("handoff", help="append a session handoff entry to .context/PROJECT_STATE.md")
    h.add_argument("--agent", required=True)
    h.add_argument("--did", required=True)
    h.add_argument("--next", dest="next_action")
    h.add_argument("--blocker")
    h.add_argument("--focus")
    h.add_argument("--project", nargs="?", const=".", metavar="DIR", help="write to the project-local state instead of global (default: cwd)")

    dec = sub.add_parser("decision", aliases=["decide"], help="append a DR entry to DECISIONS.md (global or project)")
    dec.add_argument("title")
    dec.add_argument("--context", required=True)
    dec.add_argument("--decision", required=True)
    dec.add_argument("--tradeoffs", required=True)
    dec.add_argument("--status", default="Accepted")
    dec.add_argument("--scope", choices=["global", "project"], default=None)
    dec.add_argument("--project", metavar="DIR", default=None, help="project directory (implies --scope project)")

    les = sub.add_parser("lesson", help="append a lesson to LESSONS.md (global or project)")
    les.add_argument("title")
    les.add_argument("--mistake", required=True)
    les.add_argument("--rule", required=True)
    les.add_argument("--context", required=True)
    les.add_argument("--scope", choices=["global", "project"], default=None)
    les.add_argument("--project", metavar="DIR", default=None, help="project directory (implies --scope project)")

    return p


# --------------------------------------------------------------------------- status / doctor


def _status_report(brain: Path, home: Path):
    skills_list, meta = skills_mod.collect_skills(brain, home)
    managed = skills_mod.managed_roots(brain, home)
    state = context.summarize_state(brain)
    h_reports: dict[str, dict] = {}
    drift = 0
    for h in harnesses.all_harnesses():
        inst = harnesses.installed(h, home)
        rep: dict = {"label": h.label, "installed": inst}
        if not inst:
            h_reports[h.id] = rep
            continue
        if h.instructions:
            p = harnesses.home_path(h.instructions, home)
            st, detail = harnesses.link_state(p, (brain / "AGENTS.md").resolve())
            item = {"path": str(p), "state": st}
            if detail:
                item["detail"] = detail
            rep["instructions"] = item
            if st != "ok":
                drift += 1
        if h.skills:
            sdir = harnesses.home_path(h.skills, home)
            okc = 0
            issues = []
            desired = {s.name: s for s in skills_list}
            for s in skills_list:
                st, detail = harnesses.link_state(sdir / s.name, s.path.resolve())
                if st == "ok":
                    okc += 1
                else:
                    entry = {"skill": s.name, "state": st}
                    if detail:
                        entry["detail"] = detail
                    issues.append(entry)
                    drift += 1
            if sdir.is_dir():
                for item in sorted(sdir.iterdir()):
                    if item.name in desired:
                        continue
                    if item.is_symlink() and not item.exists() and harnesses.is_managed_link(item, managed):
                        issues.append({"skill": item.name, "state": "dead-stale"})
                        drift += 1
            rep["skills"] = {
                "dir": str(sdir),
                "linked": okc,
                "expected": len(skills_list),
                "issues": issues,
            }
        elif h.id == "gemini":
            rep["skills"] = {"skipped": "discovers ~/.agents/skills directly"}
        h_reports[h.id] = rep
    proj_summaries, proj_issues = projects.list_projects(home)
    for p in proj_summaries:
        if not p["exists"]:
            proj_issues.append(f"registered project missing: {p['name']} ({p['path']})")
        elif not p["has_state"]:
            proj_issues.append(f"project state missing: {p['name']} ({p['path']}/.context/PROJECT_STATE.md)")
    ok = drift == 0 and not meta["conflicts"] and not meta["issues"] and not proj_issues
    payload = {
        "ok": ok,
        "version": __version__,
        "brain": str(brain),
        "state": state,
        "projects": {"active": proj_summaries, "issues": proj_issues},
        "skills": {
            "hub": meta["hub"],
            "external": meta["external"],
            "total": meta["total"],
            "conflicts": meta["conflicts"],
            "issues": meta["issues"],
        },
        "harnesses": h_reports,
        "drift": drift,
    }
    return payload, skills_list, meta


def _print_drift_lines(payload: dict) -> None:
    for name, rep in payload["harnesses"].items():
        if not rep.get("installed"):
            continue
        inst = rep.get("instructions")
        if inst and inst.get("state") != "ok":
            print(f"  drift: {name} instructions {inst.get('path')}: {inst.get('state')}")
        for iss in rep.get("skills", {}).get("issues", []):
            print(f"  drift: {name}/{iss['skill']}: {iss['state']}")


def cmd_status(ns, brain, home, json_mode):
    payload, _, _ = _status_report(brain, home)
    return payload


def _human_status(payload: dict) -> None:
    sk = payload["skills"]
    print(f"brain {payload['version']}  {payload['brain']}")
    print(
        f"status: {'OK' if payload['ok'] else 'DRIFT'}  drift={payload['drift']}  "
        f"skills={sk['total']} ({sk['hub']} hub + {sk['external']} external)"
    )
    st = payload["state"]
    print(
        f"state: updated {st.get('last_updated') or 'unknown'} ({st.get('stale_days')}d ago)  "
        f"decisions={len(st.get('decisions', []))}  lessons={len(st.get('lessons', []))}"
        + (f"  focus: {st['focus']}" if st.get("focus") else "")
    )
    for name, rep in payload["harnesses"].items():
        if not rep.get("installed"):
            print(f"  {name:<12} not installed")
            continue
        parts = []
        if "instructions" in rep:
            parts.append(f"instructions={rep['instructions']['state']}")
        if "skills" in rep:
            srep = rep["skills"]
            if "skipped" in srep:
                parts.append(f"skills skipped ({srep['skipped']})")
            else:
                text = f"skills={srep['linked']}/{srep['expected']}"
                if srep["issues"]:
                    text += f" issues={len(srep['issues'])}"
                parts.append(text)
        print(f"  {name:<12} " + "  ".join(parts))
    for c in sk["conflicts"]:
        print(f"  conflict: {c['name']} (kept {c['kept']}, ignored {c['ignored']})")
    for issue in sk["issues"]:
        print(f"  skill issue: {issue}")
    pjs = payload.get("projects", {})
    active = pjs.get("active", [])
    if active:
        print(f"projects: {len(active)} active")
        for p in active:
            state_text = (
                f"{p.get('last_updated') or 'unknown'} ({p.get('stale_days')}d ago)"
                if p.get("has_state")
                else "no state"
            )
            print(f"  {p['name']:<20} {state_text}  focus: {p.get('focus') or '-'}")
    for issue in pjs.get("issues", []):
        print(f"  project issue: {issue}")
    _print_drift_lines(payload)


def cmd_doctor(ns, brain, home, json_mode):
    status, skills_list, meta = _status_report(brain, home)
    hub_lint = []
    ext_lint = []
    hub_errors = 0
    for s in skills_list:
        res = skills_mod.lint_skill(s, contract=(s.source == "hub"))
        item = {"name": s.name, "source": s.source, "errors": res["errors"], "warnings": res["warnings"]}
        if s.source == "hub":
            if res["errors"] or res["warnings"]:
                hub_lint.append(item)
            hub_errors += len(res["errors"])
        elif res["errors"] or res["warnings"]:
            ext_lint.append(item)
    required = [
        "AGENTS.md",
        "CLAUDE.md",
        ".context/README.md",
        ".context/PROJECT_STATE.md",
        ".context/ARCHITECTURE.md",
        ".context/DECISIONS.md",
        ".context/LESSONS.md",
    ]
    missing = [rel for rel in required if not (brain / rel).exists()]
    ok = status["ok"] and hub_errors == 0 and not missing
    return {
        "ok": ok,
        "version": __version__,
        "brain": str(brain),
        "missing_files": missing,
        "drift": status["drift"],
        "harnesses": status["harnesses"],
        "skills": status["skills"],
        "state": status["state"],
        "projects": status["projects"],
        "hub_lint": hub_lint,
        "external_lint": {"count": len(ext_lint), "items": ext_lint},
    }


def _human_doctor(payload: dict) -> None:
    print(f"brain doctor  {payload['brain']}")
    print(f"result: {'OK' if payload['ok'] else 'ISSUES'}")
    if payload["missing_files"]:
        print("missing files: " + ", ".join(payload["missing_files"]))
    print(f"drift: {payload['drift']}")
    if payload["drift"]:
        _print_drift_lines(payload)
    for item in payload["hub_lint"]:
        for e in item["errors"]:
            print(f"  hub lint error: {item['name']}: {e}")
        for w in item["warnings"]:
            print(f"  hub lint warning: {item['name']}: {w}")
    ext = payload["external_lint"]
    print(f"external lint: {ext['count']} skill(s) with findings (run `brain lint <name>` for detail)")
    for item in payload["skills"]["conflicts"]:
        print(f"  conflict: {item['name']} (kept {item['kept']}, ignored {item['ignored']})")
    for issue in payload["skills"]["issues"]:
        print(f"  skill issue: {issue}")
    for issue in payload.get("projects", {}).get("issues", []):
        print(f"  project issue: {issue}")


def cmd_sync(ns, brain, home, json_mode):
    return harnesses.sync_skills(
        brain, home, harness_ids=ns.harness, dry_run=ns.dry_run
    )


def _human_sync(payload: dict) -> None:
    mode = " (dry-run)" if payload.get("dry_run") else ""
    print(f"brain sync{mode}: {'OK' if payload['ok'] else 'ISSUES'} — {payload['skills']} skill(s) desired")
    for name, rep in payload["harness"].items():
        if "skipped" in rep:
            print(f"  {name:<12} skipped ({rep['skipped']})")
            continue
        line = (
            f"  {name:<12} ok={rep['ok']} created={len(rep['created'])} "
            f"updated={len(rep['updated'])} removed={len(rep['removed'])} "
            f"collisions={len(rep['collisions'])}"
        )
        print(line)
        if rep["collisions"]:
            for c in rep["collisions"]:
                print(f"      collision: {c['name']} — {c['reason']}")
    for c in payload.get("conflicts", []):
        print(f"  conflict: {c['name']} (kept {c['kept']}, ignored {c['ignored']})")


def cmd_install(ns, brain, home, json_mode):
    brain = Path(brain).resolve()
    dry = bool(ns.dry_run)
    payload: dict = {
        "ok": True,
        "version": __version__,
        "brain": str(brain),
        "dry_run": dry,
    }
    if ns.no_instructions:
        bl = harnesses.ensure_brain_link(brain, home, dry_run=dry)
        payload["brain_link"] = bl
        if bl["state"] == "collision":
            payload["ok"] = False
    else:
        ins = harnesses.install_instructions(brain, home, harness_ids=ns.harness, dry_run=dry)
        payload["brain_link"] = ins["brain_link"]
        payload["instructions"] = {
            "ok": ins["ok"],
            "harness": ins["harness"],
            "collisions": ins["collisions"],
        }
        payload["ok"] = payload["ok"] and ins["ok"]
    if not ns.no_skills:
        syn = harnesses.sync_skills(brain, home, harness_ids=ns.harness, dry_run=dry)
        payload["skills"] = syn
        payload["ok"] = payload["ok"] and syn["ok"]
    if not ns.no_cli_link:
        cli_rep = harnesses.ensure_cli_link(paths.REPO_ROOT, home, dry_run=dry)
        payload["cli"] = cli_rep
        if cli_rep.get("state") == "collision":
            payload["ok"] = False
    return payload


def _human_install(payload: dict) -> None:
    mode = " (dry-run)" if payload.get("dry_run") else ""
    print(f"brain install{mode}: {'OK' if payload['ok'] else 'ISSUES'}  {payload['brain']}")
    bl = payload["brain_link"]
    print(f"  brain link: {bl['state']} {bl['path']} -> {bl['target']}" + (f" ({bl.get('collision')})" if bl.get("collision") else ""))
    if "cli" in payload:
        c = payload["cli"]
        if c["state"] == "skipped":
            print(f"  cli: skipped ({c['reason']})")
        else:
            print(f"  cli: {c['state']} {c['path']} -> {c['target']}" + (f" ({c.get('detail')})" if c.get("detail") else ""))
    if "instructions" in payload:
        print("  instructions:")
        for name, rep in payload["instructions"]["harness"].items():
            if "skipped" in rep:
                print(f"    {name:<12} skipped ({rep['skipped']})")
            elif rep.get("state") == "collision":
                print(f"    {name:<12} collision: {rep.get('detail')} ({rep.get('path')})")
            else:
                print(f"    {name:<12} {rep.get('state')} {rep.get('path')}")
    if "skills" in payload:
        _human_sync(payload["skills"])


# --------------------------------------------------------------------------- list / lint / new / registry


def _link_summary(skill, home: Path) -> list[str]:
    linked = []
    for h in harnesses.all_harnesses():
        if not h.skills or not harnesses.installed(h, home):
            continue
        sdir = harnesses.home_path(h.skills, home)
        st, _ = harnesses.link_state(sdir / skill.name, skill.path.resolve())
        if st == "ok":
            linked.append(h.id)
    return linked


def cmd_list(ns, brain, home, json_mode):
    skills_list, meta = skills_mod.collect_skills(brain, home)
    items = []
    for s in skills_list:
        items.append({
            "name": s.name,
            "category": s.category,
            "source": s.source,
            "description": s.description,
            "path": str(s.path),
            "linked": _link_summary(s, home),
        })
    return {
        "ok": not meta["conflicts"] and not meta["issues"],
        "count": len(items),
        "skills": items,
        "conflicts": meta["conflicts"],
        "issues": meta["issues"],
    }


def _human_list(payload: dict) -> None:
    print(f"{payload['count']} skill(s):")
    for it in payload["skills"]:
        desc = it["description"]
        if len(desc) > 72:
            desc = desc[:69] + "..."
        print(f"  {it['name']:<34} [{it['source']}/{it['category']}]  linked: {','.join(it['linked']) or '-'}")
        if desc:
            print(f"      {desc}")
    for c in payload.get("conflicts", []):
        print(f"  conflict: {c['name']} (kept {c['kept']}, ignored {c['ignored']})")
    for issue in payload.get("issues", []):
        print(f"  issue: {issue}")


def cmd_lint(ns, brain, home, json_mode):
    all_skills, _ = skills_mod.collect_skills(brain, home)
    if ns.name:
        matches = [s for s in all_skills if s.name == ns.name]
        if not matches:
            raise BrainError(f"skill not found: {ns.name}")
    else:
        matches = all_skills
    results = []
    failed = False
    for s in matches:
        res = skills_mod.lint_skill(s, contract=bool(ns.contract))
        ok = not res["errors"] and not (ns.strict and res["warnings"])
        if not ok:
            failed = True
        results.append({
            "name": s.name,
            "source": s.source,
            "ok": ok,
            "errors": res["errors"],
            "warnings": res["warnings"],
        })
    return {
        "ok": not failed,
        "checked": len(results),
        "contract": bool(ns.contract),
        "strict": bool(ns.strict),
        "results": results,
    }


def _human_lint(payload: dict) -> None:
    for r in payload["results"]:
        status = "OK" if r["ok"] else "FAIL"
        print(f"{status}  {r['name']} ({r['source']})")
        for e in r["errors"]:
            print(f"    error: {e}")
        for w in r["warnings"]:
            print(f"    warning: {w}")


def cmd_new(ns, brain, home, json_mode):
    all_skills, _ = skills_mod.collect_skills(brain, home)
    if any(s.name == ns.name for s in all_skills):
        raise BrainError(f"skill already exists: {ns.name}")
    target = skills_mod.new_skill(brain, ns.name, ns.category, ns.description)
    return {
        "ok": True,
        "name": ns.name,
        "category": ns.category,
        "path": str(target),
        "skill_md": str(target / "SKILL.md"),
    }


def _human_new(payload: dict) -> None:
    print(f"created {payload['skill_md']}")
    print("fill every TODO, then run:")
    print(f"  brain lint {payload['name']} --contract --strict")
    print(f"  brain sync")


def cmd_register(ns, brain, home, json_mode):
    name = ns.name.strip()
    if not name or any(c in name for c in "/\\") or name in (".", ".."):
        raise BrainError("invalid skill name")
    target = Path(os.path.expanduser(ns.path))
    if not target.is_absolute():
        target = Path.cwd() / target
    target = target.resolve()
    if not (target / "SKILL.md").is_file():
        raise BrainError(f"not a skill directory (missing SKILL.md): {target}")
    hub_skills = skills_mod.load_hub_skills(brain)
    if any(s.name == name for s in hub_skills):
        raise BrainError(f"'{name}' is already a hub skill in this repo")
    external, issues = skills_mod.read_sources(home)
    if issues:
        raise BrainError("; ".join(issues))
    fm, _ = skills_mod.parse_frontmatter((target / "SKILL.md").read_text(encoding="utf-8"))
    declared = str(fm.get("name", "")).strip()
    warning = None
    if declared and declared != name:
        warning = f"frontmatter.name '{declared}' differs from registered name '{name}'"
    changed = external.get(name) != str(target)
    external[name] = str(target)
    sf = skills_mod.write_sources(external, home)
    payload = {
        "ok": True,
        "name": name,
        "path": str(target),
        "changed": changed,
        "sources_file": str(sf),
    }
    if warning:
        payload["warning"] = warning
    return payload


def _human_register(payload: dict) -> None:
    print(f"registered external skill {payload['name']} -> {payload['path']}")
    if payload.get("warning"):
        print(f"warning: {payload['warning']}")
    print(f"registry: {payload['sources_file']}")
    print("run `brain sync` to link it into every harness.")


def cmd_unregister(ns, brain, home, json_mode):
    external, issues = skills_mod.read_sources(home)
    if issues:
        raise BrainError("; ".join(issues))
    if ns.name not in external:
        raise BrainError(f"not registered: {ns.name}")
    old = external.pop(ns.name)
    sf = skills_mod.write_sources(external, home)
    old_path = paths.expand_path(old, home)
    removed_links = []
    for h in harnesses.all_harnesses():
        if not h.skills or not harnesses.installed(h, home):
            continue
        sdir = harnesses.home_path(h.skills, home)
        link = sdir / ns.name
        if not link.is_symlink():
            continue
        target = harnesses.link_target(link)
        if target is None:
            continue
        matches = target == old_path or old_path in target.parents
        if not matches and link.exists():
            try:
                resolved = link.resolve()
                matches = resolved == old_path or old_path in resolved.parents
            except OSError:
                matches = False
        if matches:
            try:
                harnesses.remove_link(link)
                removed_links.append({"harness": h.id, "path": str(link)})
            except OSError as exc:
                raise BrainError(f"could not remove link {link}: {exc}")
    return {
        "ok": True,
        "name": ns.name,
        "removed_path": old,
        "sources_file": str(sf),
        "removed_links": removed_links,
    }


def _human_unregister(payload: dict) -> None:
    print(f"unregistered {payload['name']} (was {payload['removed_path']})")
    links = payload.get("removed_links") or []
    if links:
        print(f"removed {len(links)} link(s): " + ", ".join(f"{x['harness']}:{x['path']}" for x in links))
    print("run `brain sync` to prune any remaining dead links.")


# --------------------------------------------------------------------------- context commands


def cmd_state(ns, brain, home, json_mode):
    project_arg = getattr(ns, "project", None)
    if project_arg is not None:
        root = projects.resolve_project(project_arg)
        summary = context.summarize_state(root)
        return {"ok": True, "version": __version__, "scope": "project", "project": str(root), **summary}
    summary = context.summarize_state(brain)
    active, issues = projects.list_projects(home)
    return {
        "ok": True,
        "version": __version__,
        "scope": "global",
        "projects": {"active": active, "issues": issues},
        **summary,
    }


def _human_state(payload: dict) -> None:
    if payload.get("scope") == "project":
        print(f"Project: {payload.get('project')}")
    else:
        pjs = payload.get("projects") or {}
        active = pjs.get("active") or []
        if active:
            print(f"Active projects ({len(active)}):")
            for p in active:
                state_text = (
                    f"{p.get('last_updated') or 'unknown'} ({p.get('stale_days')}d ago)"
                    if p.get("has_state")
                    else "no state"
                )
                print(f"  {p['name']:<20} {state_text}  focus: {p.get('focus') or '-'}")
            print()
    print(f"Last updated: {payload.get('last_updated') or 'unknown'} ({payload.get('stale_days')}d ago)")
    if payload.get("phase"):
        print(f"Phase: {payload['phase']}")
    if payload.get("focus"):
        print(f"Focus: {payload['focus']}")
    if payload.get("owner"):
        print(f"Owner: {payload['owner']}")
    acts = payload.get("next_actions") or []
    if acts:
        print("Next actions:")
        for idx, action in enumerate(acts, 1):
            print(f"  {idx}. {action}")
    blockers = payload.get("blockers") or []
    print("Blockers: " + ("; ".join(blockers) if blockers else "none"))
    dec = payload.get("decisions") or []
    print(f"Decisions ({len(dec)}): " + (", ".join(f"{d['id']} {d['title']}" for d in dec[-3:]) if dec else "none"))
    les = payload.get("lessons") or []
    print(f"Lessons ({len(les)}): " + (", ".join(f"{d['title']}" for d in les[-3:]) if les else "none"))
    print(f"Session log: {payload.get('session_log_entries', 0)} entry(ies)" + (
        f", last: {payload['last_session']}" if payload.get("last_session") else ""
    ))


def cmd_handoff(ns, brain, home, json_mode):
    project_arg = getattr(ns, "project", None)
    if project_arg is not None:
        target = projects.resolve_project(project_arg)
        result = context.record_handoff(
            target,
            agent=ns.agent,
            did=ns.did,
            next_action=ns.next_action,
            blocker=ns.blocker,
            focus=ns.focus,
        )
        result["scope"] = "project"
        result["project"] = str(target)
        return result
    result = context.record_handoff(
        brain,
        agent=ns.agent,
        did=ns.did,
        next_action=ns.next_action,
        blocker=ns.blocker,
        focus=ns.focus,
    )
    result["scope"] = "global"
    return result


def _human_handoff(payload: dict) -> None:
    print(f"handoff recorded ({payload.get('scope', 'global')}) in {payload['path']}:")
    print(payload["entry"])


def _scope_target(ns, brain: Path):
    scope = getattr(ns, "scope", None)
    project_arg = getattr(ns, "project", None)
    if scope is None:
        scope = "project" if project_arg is not None else "global"
    if scope == "global":
        if project_arg is not None:
            raise BrainError("--project cannot be combined with --scope global")
        return "global", brain, None
    start = project_arg if project_arg is not None else "."
    root = projects.resolve_project(start)
    return "project", root, str(root)


def cmd_decision(ns, brain, home, json_mode):
    scope, target, proj = _scope_target(ns, brain)
    result = context.append_decision(
        target,
        title=ns.title,
        context=ns.context,
        decision=ns.decision,
        tradeoffs=ns.tradeoffs,
        status=ns.status,
    )
    result["scope"] = scope
    if proj:
        result["project"] = proj
    return result


def _human_decision(payload: dict) -> None:
    where = f" ({payload.get('scope', 'global')}"
    where += f": {payload['project']})" if payload.get("project") else ")"
    print(f"appended {payload['id']} — {payload['title']} ({payload['date']}){where} to {payload['path']}")


def cmd_lesson(ns, brain, home, json_mode):
    scope, target, proj = _scope_target(ns, brain)
    result = context.append_lesson(
        target,
        title=ns.title,
        mistake=ns.mistake,
        rule=ns.rule,
        context=ns.context,
    )
    result["scope"] = scope
    if proj:
        result["project"] = proj
    return result


def _human_lesson(payload: dict) -> None:
    where = f" ({payload.get('scope', 'global')}"
    where += f": {payload['project']})" if payload.get("project") else ")"
    print(f"appended lesson [{payload['date']}] {payload['title']}{where} to {payload['path']}")


def cmd_init(ns, brain, home, json_mode):
    return projects.init_project(ns.path, name=ns.name, home=home)


def _human_init(payload: dict) -> None:
    print(f"brain init: {payload['name']}  {payload['project']}")
    print("  created: " + (", ".join(payload["created"]) if payload["created"] else "none"))
    if payload["existing"]:
        print("  existing (preserved): " + ", ".join(payload["existing"]))
    if payload.get("warning"):
        print("  warning: " + payload["warning"])
    print("  registered: " + ("yes" if payload["registered"] else "already registered"))
    print("next: edit .context/PROJECT_STATE.md; session end: brain handoff --project . --agent <name> --did ... --next ...")


def cmd_projects(ns, brain, home, json_mode):
    if ns.forget:
        removed = projects.forget_project(ns.forget, home)
        return {"ok": True, "forgotten": removed}
    items, issues = projects.list_projects(home)
    return {"ok": not issues, "count": len(items), "projects": items, "issues": issues}


def _human_projects(payload: dict) -> None:
    if "forgotten" in payload:
        f = payload["forgotten"]
        print(f"forgot project {f.get('name')} ({f.get('path')})")
        return
    print(f"{payload['count']} active project(s):")
    for p in payload["projects"]:
        if not p["exists"]:
            state_text = "MISSING directory"
        elif not p["has_state"]:
            state_text = "NO .context/PROJECT_STATE.md"
        else:
            state_text = f"updated {p.get('last_updated') or '?'} ({p.get('stale_days')}d ago)  focus: {p.get('focus') or '-'}"
        print(f"  {p['name']:<20} {state_text}")
        print(f"      {p['path']}")
        for act in p.get("next_actions", [])[:2]:
            print(f"      next: {act}")
    for issue in payload.get("issues", []):
        print(f"  issue: {issue}")


# --------------------------------------------------------------------------- quota guard / watcher / hooks


def cmd_quota_guard(ns, brain, home, json_mode):
    payload = quota.read_hook_payload()
    return quota.guard(ns.agent, home=home, project_arg=ns.project, payload=payload)


def _human_quota_guard(payload: dict) -> None:
    hook_output = payload.get("hook_output")
    if hook_output:
        print(json.dumps(hook_output, ensure_ascii=False, separators=(",", ":")))


def cmd_watch_quota(ns, brain, home, json_mode):
    if not ns.loop:
        return quota.watch_once(home, dry_run=bool(ns.dry_run))
    try:
        cfg = quota.load_config(home)
        interval = ns.interval or float(cfg.get("quota", {}).get("poll_seconds", 30))
    except (OSError, ValueError) as exc:
        return {"ok": False, "status": "error", "reason": str(exc)}
    interval = max(1.0, float(interval))
    try:
        while True:
            try:
                result = quota.watch_once(home, dry_run=bool(ns.dry_run))
                if not json_mode and (result.get("status") == "triggered" or not result.get("ok", True)):
                    _human_watch_quota(result)
                    sys.stdout.flush()
            except Exception as exc:  # keep the daemon alive
                try:
                    quota._log(home, "watch", f"loop error: {exc}")
                except OSError:
                    pass
            time.sleep(interval)
    except KeyboardInterrupt:
        return {"ok": True, "status": "stopped"}


def _human_watch_quota(payload: dict) -> None:
    status = payload.get("status")
    agent = payload.get("agent") or "-"
    pct = quota.fmt_pct(payload["remaining"]) if isinstance(payload.get("remaining"), (int, float)) else "?"
    if status == "triggered":
        print(f"quota watcher: triggered for {agent} (remaining {pct}, project {payload.get('project') or '-'})")
        for action in payload.get("actions", []):
            kind = action.get("type")
            st = action.get("status", "ok")
            if kind == "handoff":
                print(f"  handoff [{action.get('scope')}]: {action.get('path')} (ok={action.get('ok')})")
            elif kind == "failover":
                extra = action.get("reason") or action.get("log") or action.get("error") or ""
                print(f"  failover -> {action.get('target')}: {st} {extra}".rstrip())
            elif kind == "switch":
                extra = action.get("log") or action.get("error") or action.get("mode") or ""
                print(f"  switch -> {action.get('target')}: {st} {extra}".rstrip())
    elif status == "already-triggered":
        print(f"quota watcher: already handled for current {agent} session ({payload.get('project') or '-'})")
    elif status in ("idle", "healthy", "no-quota-data", "error"):
        print(f"quota watcher: {status} ({payload.get('reason') or payload.get('remaining') or ''})".rstrip(" ()"))


def cmd_resume_prompt(ns, brain, home, json_mode):
    project_root = None
    if ns.project is not None:
        project_root = projects.resolve_project(ns.project)
    else:
        try:
            project_root = projects.resolve_project(".")
        except ValueError:
            project_root = None
    prompt = quota.build_resume_prompt(project_root, ns.from_agent, home=home)
    return {
        "ok": True,
        "project": str(project_root) if project_root else None,
        "from": ns.from_agent,
        "prompt": prompt,
    }


def _human_resume_prompt(payload: dict) -> None:
    print(payload["prompt"])


def cmd_switch(ns, brain, home, json_mode):
    if ns.to_agent and ns.target and ns.to_agent != ns.target:
        raise BrainError("conflicting target agents; pass only one of positional target or --to")
    target = ns.to_agent or ns.target
    return switch_mod.switch_session(
        home=home,
        to_agent=target,
        from_agent=ns.from_agent,
        cwd=ns.cwd,
        project_arg=ns.project,
        reason="manual",
        did=ns.did,
        next_action=ns.next_action,
        blocker=ns.blocker,
        focus=ns.focus,
        dry_run=bool(ns.dry_run),
    )


def _human_switch(payload: dict) -> None:
    status = payload.get("status")
    src = payload.get("from") or "?"
    target = payload.get("target") or "?"
    print(f"switch ({status}): {src} -> {target}  project={payload.get('project') or '(global)'}  cwd={payload.get('cwd')}")
    handoff = payload.get("handoff") or {}
    if handoff.get("path"):
        print(f"  handoff [{handoff.get('scope', 'global')}]: {handoff.get('path')}")
    launch = payload.get("launch") or {}
    if launch:
        extra = launch.get("log") or launch.get("error") or ""
        print(f"  launch [{launch.get('status', '?')}/{launch.get('mode', '?')}]: {extra}".rstrip())
        for key in ("prompt_file", "script", "uri"):
            if launch.get(key):
                print(f"    {key}: {launch[key]}")
    if payload.get("error"):
        print(f"  error: {payload['error']}")


def cmd_hooks(ns, brain, home, json_mode):
    agents = ns.agent
    if ns.action == "install":
        return hookcfg.install_hooks(home, agents=agents, dry_run=bool(ns.dry_run))
    if ns.action == "uninstall":
        return hookcfg.uninstall_hooks(home, agents=agents, dry_run=bool(ns.dry_run))
    return hookcfg.hooks_status(home, agents=agents)


def _human_hooks(payload: dict) -> None:
    if "dry_run" in payload:
        print(f"brain hooks (dry-run={payload.get('dry_run')}): {'OK' if payload.get('ok') else 'ISSUES'}")
    for agent, info in payload.get("harness", {}).items():
        if "action" in info:
            extra = info.get("backup") or info.get("reason") or info.get("error") or ""
            print(f"  {agent:<8} {info['action']} {extra}".rstrip())
        else:
            state = "installed" if info.get("installed") else "not installed"
            print(f"  {agent:<8} {state} ({info.get('path')})")
            if info.get("error"):
                print(f"      error: {info['error']}")


def cmd_quota_service(ns, brain, home, json_mode):
    if ns.uninstall:
        return hookcfg.uninstall_service(home, dry_run=bool(ns.dry_run))
    return hookcfg.install_service(home, dry_run=bool(ns.dry_run))


def _human_quota_service(payload: dict) -> None:
    print(f"quota service: {'OK' if payload.get('ok') else 'ISSUES'}  unit={payload.get('unit')}")
    if payload.get("dry_run"):
        print(payload.get("content", "").rstrip())
        return
    for key in ("daemon_reload", "enable", "disable"):
        if key in payload:
            rep = payload[key]
            print(f"  {key}: rc={rep.get('rc')} {rep.get('stderr') or ''}".rstrip())
    if payload.get("error"):
        print(f"  error: {payload['error']}")


# --------------------------------------------------------------------------- dispatch

HANDLERS = {
    "status": cmd_status,
    "doctor": cmd_doctor,
    "sync": cmd_sync,
    "install": cmd_install,
    "list": cmd_list,
    "lint": cmd_lint,
    "new": cmd_new,
    "register": cmd_register,
    "unregister": cmd_unregister,
    "state": cmd_state,
    "handoff": cmd_handoff,
    "decision": cmd_decision,
    "decide": cmd_decision,
    "lesson": cmd_lesson,
    "init": cmd_init,
    "projects": cmd_projects,
    "quota-guard": cmd_quota_guard,
    "watch-quota": cmd_watch_quota,
    "resume-prompt": cmd_resume_prompt,
    "switch": cmd_switch,
    "hooks": cmd_hooks,
    "quota-service": cmd_quota_service,
}

HUMAN = {
    "status": _human_status,
    "doctor": _human_doctor,
    "sync": _human_sync,
    "install": _human_install,
    "list": _human_list,
    "lint": _human_lint,
    "new": _human_new,
    "register": _human_register,
    "unregister": _human_unregister,
    "state": _human_state,
    "handoff": _human_handoff,
    "decision": _human_decision,
    "decide": _human_decision,
    "lesson": _human_lesson,
    "init": _human_init,
    "projects": _human_projects,
    "quota-guard": _human_quota_guard,
    "watch-quota": _human_watch_quota,
    "resume-prompt": _human_resume_prompt,
    "switch": _human_switch,
    "hooks": _human_hooks,
    "quota-service": _human_quota_service,
}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    try:
        args, json_mode, quiet, brain_override = _extract_globals(list(argv))
    except BrainError as exc:
        print(f"brain: {exc}", file=sys.stderr)
        return 2
    if brain_override:
        os.environ["AGENT_BRAIN_HOME"] = brain_override
    parser = build_parser()
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2
    if not getattr(ns, "cmd", None):
        parser.print_help()
        return 0
    if ns.cmd == "agent-run":
        try:
            return switch_mod.run_agent_terminal(ns.agent, ns.command, home=paths.user_home())
        except (ValueError, OSError) as exc:
            print(f"brain: {exc}", file=sys.stderr)
            return 1
    handler = HANDLERS[ns.cmd]
    try:
        payload = handler(ns, paths.brain_root(), paths.user_home(), json_mode)
    except (BrainError, ValueError, OSError) as exc:
        if json_mode:
            _emit_json({"ok": False, "error": str(exc)})
        else:
            print(f"brain: {exc}", file=sys.stderr)
        return 1
    if json_mode:
        _emit_json(payload)
    elif not quiet:
        HUMAN[ns.cmd](payload)
    return 0 if payload.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
