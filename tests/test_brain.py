"""Tests for allen-agent-brain. Stdlib unittest only."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRAIN_BIN = REPO / "bin" / "brain"
sys.path.insert(0, str(REPO))

from brain import context, harnesses, quota, skills, switch as switch_mod  # noqa: E402


def _run(args, home, brain_repo=None, cwd=None, stdin=None, env_extra=None):
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["AGENT_BRAIN_HOME"] = str(brain_repo or REPO)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for key in ("AGENT_BRAIN_TERMINAL_TOKEN", "AGENT_BRAIN_IN_TERMINAL", "AGENT_BRAIN_TERMINAL_AGENT"):
        env.pop(key, None)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(BRAIN_BIN), *args],
        capture_output=True,
        text=True,
        input=stdin,
        env=env,
        cwd=str(cwd or REPO),
    )


def _wait_for(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _json(p):
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, f"expected exactly one JSON line, got {lines!r} stderr={p.stderr!r}"
    return json.loads(lines[0])


SKILL_TEMPLATE = """---
name: {name}
description: {desc}
---

# {name}

## Activation Contract

- **Use when:** the test needs this fixture skill.
- **Not for:** anything else.

## Hard Rules

1. Keep it simple.

## Decision Gates

| Observation | Action |
| --- | --- |
| fixture requested | return fixture |

## Execution Steps

1. Do the fixture thing.

## Output Contract

- result: fixture
"""


class BrainTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agent-brain-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()

    def make_home(self, *, claude=True, codex=True, gemini=True, antigravity=True, qwen=True, agents=True):
        flags = {
            "claude": claude,
            "codex": codex,
            "gemini": gemini,
            "antigravity": antigravity,
            "qwen": qwen,
            "agents": agents,
        }
        mapping = {
            "claude": self.home / ".claude",
            "codex": self.home / ".codex",
            "gemini": self.home / ".gemini",
            "antigravity": self.home / ".gemini" / "config",
            "qwen": self.home / ".qwen",
            "agents": self.home / ".agents",
        }
        for key, path in mapping.items():
            if flags[key]:
                path.mkdir(parents=True, exist_ok=True)
        (self.home / ".local" / "bin").mkdir(parents=True, exist_ok=True)

    def make_brain(self):
        b = self.tmp / "brain-repo"
        shutil.copytree(REPO / ".context", b / ".context")
        shutil.copytree(REPO / "skills", b / "skills")
        for name in ("AGENTS.md", "CLAUDE.md"):
            shutil.copy2(REPO / name, b / name)
        return b

    def make_external_skill(self, name="ext-skill", desc="Use when testing external registry linking."):
        d = self.tmp / "external" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(SKILL_TEMPLATE.format(name=name, desc=desc), encoding="utf-8")
        return d


class TestFrontmatter(unittest.TestCase):
    def test_single_line_and_quotes(self):
        fm, body = skills.parse_frontmatter("---\nname: my-skill\ndescription: \"Use when x happens.\"\n---\n# Body\n")
        self.assertEqual(fm["name"], "my-skill")
        self.assertEqual(fm["description"], "Use when x happens.")
        self.assertEqual(body, "# Body")

    def test_folded_block_scalar(self):
        text = "---\nname: x\ndescription: >-\n  Use when the user asks\n  for a folded description.\nlicense: MIT\n---\nBody\n"
        fm, body = skills.parse_frontmatter(text)
        self.assertEqual(fm["description"], "Use when the user asks for a folded description.")
        self.assertEqual(fm["license"], "MIT")
        self.assertEqual(body.strip(), "Body")

    def test_block_scalar_keeps_newlines(self):
        text = "---\nname: x\ndescription: |\n  line one\n  line two\n---\n"
        fm, _ = skills.parse_frontmatter(text)
        self.assertEqual(fm["description"], "line one\nline two")

    def test_no_frontmatter(self):
        fm, body = skills.parse_frontmatter("# Just markdown\n")
        self.assertEqual(fm, {})
        self.assertEqual(body, "# Just markdown\n")


class TestHubAndLint(BrainTestCase):
    def test_repo_hub_skill_passes_contract_strict(self):
        hub = skills.load_hub_skills(REPO)
        names = [s.name for s in hub]
        self.assertIn("agent-brain", names)
        s = next(x for x in hub if x.name == "agent-brain")
        res = skills.lint_skill(s, contract=True)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])
        self.assertLessEqual(len(s.description), 140)

    def test_new_skill_scaffold_fails_until_filled(self):
        tmp = Path(tempfile.mkdtemp(prefix="agent-brain-new-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "skills").mkdir()
        target = skills.new_skill(tmp, "demo-skill", "general", "Use when demonstrating the scaffold gate.")
        self.assertTrue((target / "SKILL.md").is_file())
        s = skills.load_hub_skills(tmp)[0]
        res = skills.lint_skill(s, contract=True)
        self.assertTrue(any("placeholder" in e for e in res["errors"]))
        (target / "SKILL.md").write_text(
            SKILL_TEMPLATE.format(name="demo-skill", desc="Use when demonstrating the scaffold gate."),
            encoding="utf-8",
        )
        s = skills.load_hub_skills(tmp)[0]
        res = skills.lint_skill(s, contract=True)
        self.assertEqual(res["errors"], [])

    def test_lint_catches_contract_violations(self):
        tmp = Path(tempfile.mkdtemp(prefix="agent-brain-lint-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        d = tmp / "skills" / "general" / "bad-skill"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(
            "---\nname: wrong-name\ndescription: " + "x" * 160 + "\n---\n\n"
            "# Bad\n\nTODO: finish me\n\n## Hard Rules\n\n1. rule\n",
            encoding="utf-8",
        )
        s = skills.load_hub_skills(tmp)[0]
        res = skills.lint_skill(s, contract=True)
        errs = " | ".join(res["errors"])
        self.assertIn("folder name", errs)
        self.assertIn("max 140", errs)
        self.assertIn("placeholder", errs)
        self.assertIn("missing section", errs)

    def test_lint_detects_secret_and_absolute_path(self):
        tmp = Path(tempfile.mkdtemp(prefix="agent-brain-secret-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        d = tmp / "skills" / "general" / "leaky"
        d.mkdir(parents=True)
        body = SKILL_TEMPLATE.format(name="leaky", desc="Use when testing secret detection works.") + (
            "\nToken ghp_" + "A" * 36 + "\nPath /home/someone/private\n"
        )
        (d / "SKILL.md").write_text(body, encoding="utf-8")
        s = skills.load_hub_skills(tmp)[0]
        res = skills.lint_skill(s, contract=True)
        self.assertTrue(any("credential" in e for e in res["errors"]))
        self.assertTrue(any("absolute local path" in w for w in res["warnings"]))

    def test_cli_lint_exit_codes_and_json(self):
        self.make_home()
        p = _run(["lint", "agent-brain", "--contract", "--strict", "--json"], self.home)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["checked"], 1)


class TestSyncAndInstall(BrainTestCase):
    def test_install_dry_run_changes_nothing_then_install_links_everything(self):
        self.make_home()
        brain = self.make_brain()
        ext = self.make_external_skill("ext-skill")
        r = _run(["register", "ext-skill", str(ext), "--json"], self.home, brain)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(_json(r)["ok"])

        p = _run(["install", "--dry-run", "--no-cli-link", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["brain_link"]["state"], "created")
        self.assertFalse((self.home / ".agents" / "brain").exists())
        self.assertFalse((self.home / ".claude" / "CLAUDE.md").exists())
        self.assertFalse((self.home / ".claude" / "skills").exists())
        self.assertFalse(data["dry_run"] is False)

        p = _run(["install", "--no-cli-link", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["brain_link"]["state"], "created")
        self.assertEqual((self.home / ".agents" / "brain").resolve(), brain.resolve())
        for rel in (
            ".claude/CLAUDE.md",
            ".codex/AGENTS.md",
            ".gemini/config/AGENTS.md",
            ".gemini/GEMINI.md",
            ".qwen/QWEN.md",
        ):
            link = self.home / rel
            self.assertTrue(link.is_symlink(), rel)
            self.assertEqual(link.resolve(), (brain / "AGENTS.md").resolve(), rel)
        for rel in (
            ".claude/skills/agent-brain",
            ".codex/skills/agent-brain",
            ".gemini/config/skills/agent-brain",
            ".qwen/skills/agent-brain",
            ".agents/skills/agent-brain",
        ):
            link = self.home / rel
            self.assertTrue(link.is_symlink(), rel)
            self.assertEqual(link.resolve(), (brain / "skills/meta/agent-brain").resolve(), rel)
        for rel in (
            ".claude/skills/ext-skill",
            ".codex/skills/ext-skill",
            ".gemini/config/skills/ext-skill",
            ".qwen/skills/ext-skill",
            ".agents/skills/ext-skill",
        ):
            self.assertEqual((self.home / rel).resolve(), ext.resolve(), rel)

        s = _run(["status", "--json"], self.home, brain)
        self.assertEqual(s.returncode, 0, s.stdout + s.stderr)
        sdata = _json(s)
        self.assertTrue(sdata["ok"])
        self.assertEqual(sdata["drift"], 0)
        expected_hub = len(list((brain / "skills").rglob("SKILL.md")))
        self.assertGreaterEqual(expected_hub, 2)
        self.assertEqual(sdata["skills"]["hub"], expected_hub)
        self.assertEqual(sdata["skills"]["external"], 1)
        self.assertEqual(sdata["skills"]["total"], expected_hub + 1)

    def test_install_is_idempotent(self):
        self.make_home()
        brain = self.make_brain()
        first = _run(["install", "--no-cli-link", "--json"], self.home, brain)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        second = _run(["install", "--no-cli-link", "--json"], self.home, brain)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        data = _json(second)
        for rep in data["skills"]["harness"].values():
            self.assertEqual(rep.get("created"), [])
            self.assertEqual(rep.get("updated"), [])
            self.assertEqual(rep.get("collisions"), [])
        for rep in data["instructions"]["harness"].values():
            if "skipped" not in rep:
                self.assertEqual(rep["state"], "ok")

    def test_status_detects_and_sync_repairs_missing_and_drift(self):
        self.make_home()
        brain = self.make_brain()
        _run(["install", "--no-cli-link", "--json"], self.home, brain)
        link = self.home / ".codex" / "skills" / "agent-brain"
        link.unlink()
        s = _run(["status", "--json"], self.home, brain)
        self.assertEqual(s.returncode, 1)
        sdata = _json(s)
        self.assertFalse(sdata["ok"])
        self.assertEqual(sdata["drift"], 1)
        p = _run(["sync", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout)
        data = _json(p)
        self.assertIn("agent-brain", data["harness"]["codex"]["created"])
        self.assertTrue(link.is_symlink())
        self.assertEqual(_run(["status", "--json"], self.home, brain).returncode, 0)

        # mispointed but managed link -> repaired
        link.unlink()
        link.symlink_to(brain / "skills" / "meta")
        self.assertEqual(_run(["status", "--json"], self.home, brain).returncode, 1)
        p = _run(["sync", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(link.resolve(), (brain / "skills/meta/agent-brain").resolve())

    def test_native_skill_and_instruction_file_are_never_overwritten(self):
        self.make_home()
        brain = self.make_brain()
        native_skill = self.home / ".codex" / "skills" / "agent-brain"
        native_skill.mkdir(parents=True)
        (native_skill / "SKILL.md").write_text("original native", encoding="utf-8")
        native_instr = self.home / ".claude" / "CLAUDE.md"
        native_instr.write_text("my own rules", encoding="utf-8")

        p = _run(["install", "--no-cli-link", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        data = _json(p)
        self.assertFalse(data["ok"])
        self.assertEqual((native_skill / "SKILL.md").read_text(encoding="utf-8"), "original native")
        self.assertEqual(native_instr.read_text(encoding="utf-8"), "my own rules")
        self.assertEqual(data["instructions"]["harness"]["claude"]["state"], "collision")
        # others still installed
        self.assertTrue((self.home / ".codex" / "AGENTS.md").is_symlink())
        self.assertTrue((self.home / ".claude" / "skills" / "agent-brain").is_symlink())
        # collision reported in sync for codex/agent-brain
        syn = _run(["sync", "--json"], self.home, brain)
        sdata = _json(syn)
        codes = [c for c in sdata["collisions"] if c["harness"] == "codex" and c["name"] == "agent-brain"]
        self.assertEqual(len(codes), 1)

    def test_dead_managed_link_is_pruned_but_foreign_link_preserved(self):
        self.make_home()
        brain = self.make_brain()
        _run(["install", "--no-cli-link", "--json"], self.home, brain)
        sdir = self.home / ".claude" / "skills"
        dead_managed = sdir / "ghost-skill"
        dead_managed.symlink_to(brain / "skills" / "meta" / "ghost-skill")
        foreign = sdir / "foreign-link"
        foreign.symlink_to(self.tmp / "does-not-exist")
        p = _run(["sync", "--json"], self.home, brain)
        data = _json(p)
        self.assertFalse(dead_managed.exists() or dead_managed.is_symlink())
        self.assertIn("ghost-skill", data["harness"]["claude"]["removed"])
        # foreign live/dead link is not managed: preserved untouched
        self.assertTrue(foreign.is_symlink())
        self.assertEqual(os.readlink(foreign), str(self.tmp / "does-not-exist"))
        for rep in data["harness"].values():
            for c in rep.get("collisions", []):
                self.assertNotEqual(c.get("name"), "foreign-link")
        # status counts foreign dead link as not ours / not desired -> ignored (not stale-managed)
        # and it does not block a clean status (only managed links are part of the contract)
        st = _run(["status", "--json"], self.home, brain)
        self.assertEqual(st.returncode, 0, st.stdout)
        # sync again leaves foreign link alone
        _run(["sync", "--json"], self.home, brain)
        self.assertTrue(foreign.is_symlink())

    def test_sync_only_selected_harness(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(["sync", "--harness", "claude", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.home / ".claude" / "skills" / "agent-brain").is_symlink())
        self.assertFalse((self.home / ".codex" / "skills").exists())

    def test_unregister_and_sync_removes_dead_link(self):
        self.make_home()
        brain = self.make_brain()
        ext = self.make_external_skill("ext-skill")
        _run(["register", "ext-skill", str(ext), "--json"], self.home, brain)
        _run(["install", "--no-cli-link", "--json"], self.home, brain)
        link = self.home / ".claude" / "skills" / "ext-skill"
        self.assertTrue(link.is_symlink())
        # remove canonical dir + unregister -> link becomes dead managed -> pruned
        shutil.rmtree(ext)
        p = _run(["unregister", "ext-skill", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        s = _run(["sync", "--json"], self.home, brain)
        self.assertEqual(s.returncode, 0, s.stdout)
        self.assertFalse(link.is_symlink() or link.exists())

    def test_register_rejects_bad_inputs_and_collisions(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(["register", "missing-skill", str(self.tmp / "nope"), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        self.assertFalse(_json(p)["ok"])
        p = _run(["register", "agent-brain", str(Path(REPO / "skills/meta/agent-brain")), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        self.assertIn("hub skill", _json(p)["error"])
        # register twice -> changed false second time
        ext = self.make_external_skill("ext-skill")
        p1 = _json(_run(["register", "ext-skill", str(ext), "--json"], self.home, brain))
        self.assertTrue(p1["changed"])
        p2 = _json(_run(["register", "ext-skill", str(ext), "--json"], self.home, brain))
        self.assertFalse(p2["changed"])

    def test_skill_name_conflict_between_hub_and_external(self):
        self.make_home()
        brain = self.make_brain()
        ext = self.make_external_skill("agent-brain")
        # bypass register's hub guard by writing registry directly
        from brain import paths as brain_paths

        sf = brain_paths.sources_file(self.home)
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text(json.dumps({"schema": 1, "external": {"agent-brain": str(ext)}}), encoding="utf-8")
        p = _run(["status", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        data = _json(p)
        self.assertFalse(data["ok"])
        self.assertEqual(len(data["skills"]["conflicts"]), 1)
        self.assertEqual(data["skills"]["conflicts"][0]["name"], "agent-brain")

    def test_cli_link_and_list(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(["install", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertEqual(data["cli"]["state"], "created")
        link = self.home / ".local" / "bin" / "brain"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), (REPO / "bin" / "brain").resolve())
        l = _run(["list", "--json"], self.home, brain)
        self.assertEqual(l.returncode, 0, l.stdout)
        ldata = _json(l)
        names = [s["name"] for s in ldata["skills"]]
        self.assertIn("agent-brain", names)
        item = next(s for s in ldata["skills"] if s["name"] == "agent-brain")
        self.assertEqual(item["source"], "hub")
        self.assertIn("claude", item["linked"])

    def test_status_ok_with_no_harness_installed(self):
        # empty home -> no harness installed, hub still readable
        p = _run(["status", "--json"], self.home)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["drift"], 0)
        expected_hub = len(list((REPO / "skills").rglob("SKILL.md")))
        self.assertGreaterEqual(expected_hub, 2)
        self.assertEqual(data["skills"]["hub"], expected_hub)

    def test_doctor_ok_after_install_and_reports_missing_files(self):
        self.make_home()
        brain = self.make_brain()
        _run(["install", "--no-cli-link", "--json"], self.home, brain)
        p = _run(["doctor", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["missing_files"], [])
        # remove a required doc -> doctor fails
        (brain / "CLAUDE.md").unlink()
        p = _run(["doctor", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        self.assertIn("CLAUDE.md", _json(p)["missing_files"])


class TestContextCommands(BrainTestCase):
    def test_state_and_handoff_append(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(["state", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stderr)
        state = _json(p)
        self.assertTrue(state["ok"])
        self.assertRegex(state["last_updated"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertGreaterEqual(len(state["decisions"]), 4)
        self.assertGreaterEqual(len(state["lessons"]), 1)
        initial_decisions = len(state["decisions"])
        initial_entries = state["session_log_entries"]

        today = date.today().isoformat()
        p = _run(
            [
                "handoff", "--agent", "codex", "--did", "did the thing\nwith two lines",
                "--next", "do next", "--blocker", "none yet", "--focus", "ship v0.1", "--json",
            ],
            self.home,
            brain,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        res = _json(p)
        self.assertTrue(res["ok"])
        self.assertEqual(res["agent"], "codex")
        text = (brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        self.assertIn(f"**Last updated:** {today}", text)
        self.assertIn("**Current focus:** ship v0.1", text)
        self.assertIn(f"### {today} · codex", text)
        self.assertIn("- Did: did the thing with two lines", text)
        self.assertIn("- Next: do next", text)
        self.assertIn("- Blocker: none yet", text)

        # second handoff appends, doesn't overwrite
        p2 = _run(["handoff", "--agent", "claude", "--did", "second pass", "--json"], self.home, brain)
        self.assertEqual(p2.returncode, 0)
        text = (brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        self.assertIn(f"### {today} · codex", text)
        self.assertIn(f"### {today} · claude", text)
        st = _json(_run(["state", "--json"], self.home, brain))
        self.assertEqual(st["session_log_entries"], initial_entries + 2)
        self.assertIn("claude", st["last_session"])
        self.assertEqual(st["last_updated"], today)
        self.assertEqual(st["focus"], "ship v0.1")

    def test_decision_appends_next_id(self):
        self.make_home()
        brain = self.make_brain()
        initial_decisions = len(context.summarize_state(brain)["decisions"])
        p = _run(
            [
                "decision", "Ship v0.1 as a CLI", "--context", "options a/b",
                "--decision", "chose CLI", "--tradeoffs", "no UI", "--json",
            ],
            self.home,
            brain,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertEqual(data["id"], f"DR-{initial_decisions + 1:03d}")
        p2 = _json(
            _run(
                [
                    "decide", "Second one", "--context", "c", "--decision", "d",
                    "--tradeoffs", "t", "--json",
                ],
                self.home,
                brain,
            )
        )
        self.assertEqual(p2["id"], f"DR-{initial_decisions + 2:03d}")
        text = (brain / ".context" / "DECISIONS.md").read_text(encoding="utf-8")
        self.assertIn(f"## DR-{initial_decisions + 1:03d} — Ship v0.1 as a CLI (" + date.today().isoformat() + ")", text)
        # original entries preserved
        self.assertIn("## DR-001", text)
        self.assertIn("## DR-004", text)
        # decision requiring fields
        p3 = _run(["decision", "No context"], self.home, brain)
        self.assertEqual(p3.returncode, 2)

    def test_lesson_appends(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(
            [
                "lesson", "Check links before claiming success",
                "--mistake", "assumed sync worked",
                "--rule", "run brain status after sync",
                "--context", "harnesses",
                "--json",
            ],
            self.home,
            brain,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"])
        text = (brain / ".context" / "LESSONS.md").read_text(encoding="utf-8")
        self.assertIn(f"## [{date.today().isoformat()}] Check links before claiming success", text)
        self.assertIn("**Mistake:** assumed sync worked", text)
        # parse back
        parsed = context.summarize_state(brain)
        self.assertTrue(any(l["title"] == "Check links before claiming success" for l in parsed["lessons"]))

    def test_context_errors_are_json_when_requested(self):
        self.make_home()
        brain = self.make_brain()
        p = _run(["handoff", "--agent", "claude", "--did", "x", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0)
        # missing required arg is argparse exit 2 (not JSON)
        p = _run(["lesson", "only title", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 2)
        # missing brain doc raises BrainError? append creates new file, so test a real error:
        p = _run(["lint", "does-not-exist", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        err = _json(p)
        self.assertFalse(err["ok"])
        self.assertIn("skill not found", err["error"])


class TestProjectScope(BrainTestCase):
    def make_project(self, name="demo-proj"):
        p = self.tmp / name
        p.mkdir()
        (p / "README.md").write_text("demo\n", encoding="utf-8")
        return p

    def init_project(self, brain, proj, *extra):
        p = _run(["init", str(proj), *extra, "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return _json(p)

    def test_init_creates_project_files_registers_and_is_idempotent(self):
        brain = self.make_brain()
        proj = self.make_project()
        data = self.init_project(brain, proj)
        self.assertTrue(data["ok"])
        self.assertEqual(data["name"], "demo-proj")
        self.assertEqual(
            sorted(data["created"]),
            sorted([
                ".context/PROJECT_STATE.md",
                ".context/PLAN.md",
                ".context/DECISIONS.md",
                ".context/LESSONS.md",
                ".context/README.md",
                "AGENTS.md",
                "CLAUDE.md",
            ]),
        )
        for rel in data["created"]:
            self.assertTrue((proj / rel).is_file(), rel)
        plan_text = (proj / ".context" / "PLAN.md").read_text(encoding="utf-8")
        self.assertIn("## 待实施", plan_text)
        self.assertIn("## 待确认", plan_text)
        self.assertIn("@AGENTS.md", (proj / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("~/.agents/brain/AGENTS.md", (proj / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn(".context/PROJECT_STATE.md", (proj / "AGENTS.md").read_text(encoding="utf-8"))

        reg = json.loads((self.home / ".config" / "agent-brain" / "projects.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["schema"], 1)
        self.assertEqual(reg["projects"][0]["path"], str(proj.resolve()))
        self.assertEqual(reg["projects"][0]["name"], "demo-proj")

        # existing project files are never overwritten; rerun is idempotent
        (proj / "AGENTS.md").write_text("custom project agents", encoding="utf-8")
        p2 = self.init_project(brain, proj)
        self.assertFalse(p2["registered"])
        self.assertEqual(p2["created"], [])
        self.assertIn("AGENTS.md", p2["existing"])
        self.assertIn("warning", p2)
        self.assertEqual((proj / "AGENTS.md").read_text(encoding="utf-8"), "custom project agents")

    def test_init_default_path_cwd_and_custom_name(self):
        brain = self.make_brain()
        proj = self.make_project("cwd-proj")
        p = _run(["init", "--name", "My Project", "--json"], self.home, brain, cwd=proj)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertEqual(data["name"], "My Project")
        self.assertEqual(data["project"], str(proj.resolve()))
        self.assertTrue((proj / ".context/PROJECT_STATE.md").is_file())

    def test_init_rejects_brain_repo_and_missing_dir(self):
        brain = self.make_brain()
        p = _run(["init", str(brain), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        self.assertIn("global brain", _json(p)["error"])
        p = _run(["init", str(self.tmp / "nope"), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 1)
        self.assertFalse(_json(p)["ok"])

    def test_project_handoff_and_state_from_subdir_without_touching_global(self):
        brain = self.make_brain()
        proj = self.make_project()
        self.init_project(brain, proj)
        sub = proj / "src" / "deep"
        sub.mkdir(parents=True)
        global_before = (brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")

        p = _run(
            [
                "handoff", "--project", str(sub), "--agent", "codex",
                "--did", "did project work", "--next", "project next",
                "--blocker", "project blocker", "--focus", "project focus", "--json",
            ],
            self.home, brain,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["scope"], "project")
        self.assertEqual(data["project"], str(proj.resolve()))
        self.assertEqual(data["path"], str((proj / ".context" / "PROJECT_STATE.md").resolve()))
        text = (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        self.assertIn("**Current focus:** project focus", text)
        self.assertIn("- Did: did project work", text)
        self.assertIn("- Next: project next", text)
        self.assertIn("- Blocker: project blocker", text)
        self.assertEqual((brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"), global_before)

        st = _json(_run(["state", "--project", str(proj), "--json"], self.home, brain))
        self.assertEqual(st["scope"], "project")
        self.assertEqual(st["focus"], "project focus")
        self.assertEqual(st["session_log_entries"], 1)
        self.assertEqual(st["last_updated"], date.today().isoformat())

        # --project without value uses cwd
        p2 = _run(["handoff", "--agent", "claude", "--did", "cwd handoff", "--project", "--json"], self.home, brain, cwd=proj)
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        self.assertEqual(_json(p2)["scope"], "project")
        self.assertIn("cwd handoff", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))

        # global state now indexes the active project
        g = _json(_run(["state", "--json"], self.home, brain))
        self.assertEqual(g["scope"], "global")
        self.assertEqual(g["projects"]["active"][0]["name"], "demo-proj")
        self.assertEqual(g["projects"]["active"][0]["focus"], "project focus")

    def test_project_decision_and_lesson_scopes(self):
        brain = self.make_brain()
        proj = self.make_project()
        self.init_project(brain, proj)
        global_dec_before = (brain / ".context" / "DECISIONS.md").read_text(encoding="utf-8")
        global_les_before = (brain / ".context" / "LESSONS.md").read_text(encoding="utf-8")
        global_dec_count = len(context.summarize_state(brain)["decisions"])

        p = _run(
            [
                "decision", "Use project-local storage", "--context", "c",
                "--decision", "d", "--tradeoffs", "t", "--scope", "project",
                "--project", str(proj), "--json",
            ],
            self.home, brain,
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        d = _json(p)
        self.assertEqual(d["id"], "DR-001")
        self.assertEqual(d["scope"], "project")
        self.assertEqual(d["project"], str(proj.resolve()))
        self.assertEqual((brain / ".context" / "DECISIONS.md").read_text(encoding="utf-8"), global_dec_before)

        # --project implies project scope; --scope project without --project uses cwd
        p2 = _json(_run(
            [
                "decide", "Second project decision", "--context", "c", "--decision", "d",
                "--tradeoffs", "t", "--project", str(proj), "--json",
            ],
            self.home, brain,
        ))
        self.assertEqual(p2["id"], "DR-002")
        p3 = _run(
            [
                "decision", "Cwd project decision", "--context", "c", "--decision", "d",
                "--tradeoffs", "t", "--scope", "project", "--json",
            ],
            self.home, brain, cwd=proj,
        )
        self.assertEqual(p3.returncode, 0, p3.stdout + p3.stderr)
        self.assertEqual(_json(p3)["id"], "DR-003")

        # global decision still appends to global log with next global id
        g = _json(_run(
            [
                "decision", "Global decision", "--context", "c", "--decision", "d",
                "--tradeoffs", "t", "--json",
            ],
            self.home, brain,
        ))
        expected_global_id = f"DR-{global_dec_count + 1:03d}"
        self.assertEqual(g["id"], expected_global_id)
        self.assertEqual(g["scope"], "global")
        self.assertIn(f"## {expected_global_id} — Global decision", (brain / ".context" / "DECISIONS.md").read_text(encoding="utf-8"))
        self.assertNotIn("Global decision", (proj / ".context" / "DECISIONS.md").read_text(encoding="utf-8"))

        pl = _run(
            [
                "lesson", "Project rule", "--mistake", "m", "--rule", "r",
                "--context", "c", "--scope", "project", "--project", str(proj), "--json",
            ],
            self.home, brain,
        )
        self.assertEqual(pl.returncode, 0, pl.stdout + pl.stderr)
        ld = _json(pl)
        self.assertEqual(ld["scope"], "project")
        self.assertIn("Project rule", (proj / ".context" / "LESSONS.md").read_text(encoding="utf-8"))
        self.assertEqual((brain / ".context" / "LESSONS.md").read_text(encoding="utf-8"), global_les_before)

        # scope conflict is an error
        bad = _run(
            [
                "lesson", "Bad scope", "--mistake", "m", "--rule", "r", "--context", "c",
                "--scope", "global", "--project", str(proj), "--json",
            ],
            self.home, brain,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertIn("--scope global", _json(bad)["error"])

        # project scope outside an initialized project fails clearly
        self.init_project(brain, self.make_project("other-proj"))
        outside = self.tmp / "plain"
        outside.mkdir()
        p = _run(
            [
                "decision", "Nowhere", "--context", "c", "--decision", "d",
                "--tradeoffs", "t", "--scope", "project", "--json",
            ],
            self.home, brain, cwd=outside,
        )
        self.assertEqual(p.returncode, 1)
        self.assertIn("brain init", _json(p)["error"])

    def test_handoff_project_without_init_fails(self):
        brain = self.make_brain()
        proj = self.make_project()
        p = _run(
            ["handoff", "--project", str(proj), "--agent", "claude", "--did", "x", "--json"],
            self.home, brain,
        )
        self.assertEqual(p.returncode, 1)
        self.assertIn(".context/PROJECT_STATE.md", _json(p)["error"])
        self.assertIn("brain init", _json(p)["error"])

    def test_projects_list_forget_and_status_project_drift(self):
        brain = self.make_brain()
        self.assertFalse((self.home / ".codex").exists())
        p1 = self.make_project("proj-a")
        p2 = self.make_project("proj-b")
        self.init_project(brain, p1)
        self.init_project(brain, p2)
        lst = _json(_run(["projects", "--json"], self.home, brain))
        self.assertEqual(lst["count"], 2)
        self.assertEqual(sorted(x["name"] for x in lst["projects"]), ["proj-a", "proj-b"])
        st = _run(["status", "--json"], self.home, brain)
        self.assertEqual(st.returncode, 0, st.stdout)
        sdata = _json(st)
        self.assertTrue(sdata["ok"])
        self.assertEqual(len(sdata["projects"]["active"]), 2)
        self.assertEqual(sdata["projects"]["issues"], [])

        # break one project's state -> status and doctor fail
        (p2 / ".context" / "PROJECT_STATE.md").unlink()
        st = _run(["status", "--json"], self.home, brain)
        self.assertEqual(st.returncode, 1)
        sdata = _json(st)
        self.assertFalse(sdata["ok"])
        self.assertTrue(any("proj-b" in i for i in sdata["projects"]["issues"]))
        doc = _run(["doctor", "--json"], self.home, brain)
        self.assertEqual(doc.returncode, 1)
        self.assertFalse(_json(doc)["ok"])

        # forget removes it from the registry -> status healthy again
        f = _json(_run(["projects", "--forget", str(p2), "--json"], self.home, brain))
        self.assertTrue(f["ok"])
        self.assertEqual(f["forgotten"]["name"], "proj-b")
        st = _run(["status", "--json"], self.home, brain)
        self.assertEqual(st.returncode, 0, st.stdout)
        self.assertEqual(len(_json(st)["projects"]["active"]), 1)
        bad = _run(["projects", "--forget", str(p2), "--json"], self.home, brain)
        self.assertEqual(bad.returncode, 1)


class TestQuota(BrainTestCase):
    def init_project(self, brain, name="demo-proj"):
        proj = self.tmp / name
        proj.mkdir()
        p = _run(["init", str(proj), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return proj

    def write_fixture(self, data):
        fixture = self.tmp / "quota.json"
        fixture.write_text(json.dumps(data), encoding="utf-8")
        script = self.tmp / "fake_quota.py"
        script.write_text(
            "import pathlib, sys\nprint(pathlib.Path(sys.argv[1]).read_text())\n",
            encoding="utf-8",
        )
        return ["python3", str(script), str(fixture)]

    def make_failover_fake(self):
        record = self.tmp / "failover-record.jsonl"
        script = self.tmp / "fake_failover.py"
        script.write_text(
            "import json, os, pathlib, sys\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'cwd': os.getcwd(), 'prompt': sys.argv[2]}) + '\\n')\n",
            encoding="utf-8",
        )
        return ["python3", str(script), str(record), "{prompt}"], record

    def write_config(self, quota_cmd, failover_cmd=None, **overrides):
        q = {
            "command": quota_cmd,
            "warn_below": 15,
            "critical_below": 5,
            "exhausted_below": 1,
            "poll_seconds": 1,
            "failover": {
                "enabled": True,
                "target": "claude",
                "min_target_remaining": 5,
                "mode": "background",
                "command": failover_cmd or ["true"],
                "background_command": failover_cmd or ["true"],
            },
        }
        sw = None
        for key, value in overrides.items():
            if key == "failover" and isinstance(value, dict):
                q["failover"].update(value)
            elif key == "switch":
                sw = value
            else:
                q[key] = value
        cfg = {"schema": 1, "quota": q}
        if sw is not None:
            cfg["switch"] = sw
        p = self.home / ".config" / "agent-brain" / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    def guard(self, agent, cwd=None, session="sess-1", stdin=None, extra=None):
        payload = stdin if stdin is not None else json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(cwd or self.tmp),
            "session_id": session,
        })
        return _run(["quota-guard", "--agent", agent, *(extra or [])], self.home, None, stdin=payload)

    def test_extract_remaining(self):
        sample = {
            "claude": {
                "provider": "claude",
                "five_hour": {"remaining_percent": 95},
                "weekly": {"remaining_percent": 79},
                "monthly": {"remaining_percent": 77},
            },
            "codex": [
                {"active": True, "five_hour": {"remaining_percent": 40}, "weekly": {"remaining_percent": 60}, "limit_reached": False},
                {"active": False, "five_hour": {"remaining_percent": 100}, "weekly": {"remaining_percent": 100}, "limit_reached": False},
            ],
            "antigravity": {
                "five_hour": {"remaining_percent": 12},
                "groups": {
                    "gemini": {"five_hour": {"remaining_percent": 12}},
                    "claude": {"five_hour": {"remaining_percent": 100}},
                },
            },
            "gemini": {"provider": "gemini", "error": None, "note": "no usage API"},
            "qwen": {"provider": "qwen", "error": "not logged in"},
        }
        self.assertEqual(quota.extract_remaining(sample, "claude"), 77.0)
        self.assertEqual(quota.extract_remaining(sample, "codex"), 40.0)
        self.assertEqual(quota.extract_remaining(sample, "antigravity"), 12.0)
        self.assertIsNone(quota.extract_remaining(sample, "gemini"))
        self.assertIsNone(quota.extract_remaining(sample, "qwen"))
        self.assertIsNone(quota.extract_remaining(sample, "unknown"))
        limited = {"codex": [{"active": True, "five_hour": {"remaining_percent": 40}, "weekly": {"remaining_percent": 100}, "limit_reached": True}]}
        self.assertEqual(quota.extract_remaining(limited, "codex"), 0.0)
        inactive_only = {"codex": [{"active": False, "five_hour": {"remaining_percent": 0}}, {"active": False, "five_hour": {"remaining_percent": 50}}]}
        self.assertEqual(quota.extract_remaining(inactive_only, "codex"), 0.0)

    def test_guard_warn_critical_healthy_and_active_marker(self):
        brain = self.make_brain()
        proj = self.init_project(brain)
        sub = proj / "src"
        sub.mkdir()
        self.write_config(self.write_fixture({
            "claude": {"five_hour": {"remaining_percent": 10}, "weekly": {"remaining_percent": 80}},
        }))

        p = self.guard("claude", cwd=sub, session="sess-warn")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        hook = _json(p)
        ctx = hook["hookSpecificOutput"]["additionalContext"]
        self.assertIn("额度进度提示", ctx)
        self.assertIn("10%", ctx)
        self.assertIn("不是停止信号", ctx)
        self.assertNotIn("brain handoff", ctx)
        active = json.loads((self.home / ".local" / "state" / "agent-brain" / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(active["agent"], "claude")
        self.assertEqual(active["project"], str(proj.resolve()))
        self.assertEqual(active["session_id"], "sess-warn")

        diag = _json(self.guard("claude", cwd=proj, session="sess-warn2", extra=["--json"]))
        self.assertTrue(diag["ok"])
        self.assertEqual(diag["level"], "warn")
        self.assertEqual(diag["remaining"], 10.0)
        self.assertEqual(diag["project"], str(proj.resolve()))

        self.write_config(self.write_fixture({
            "claude": {"five_hour": {"remaining_percent": 3}},
        }))
        hook = _json(self.guard("claude", cwd=proj, session="sess-crit"))
        ctx = hook["hookSpecificOutput"]["additionalContext"]
        self.assertIn("额度即将耗尽", ctx)
        self.assertIn("3%", ctx)

        self.write_config(self.write_fixture({
            "claude": {"five_hour": {"remaining_percent": 80}},
        }))
        p = self.guard("claude", cwd=proj, session="sess-ok")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")
        diag = _json(self.guard("claude", cwd=proj, session="sess-ok", extra=["--json"]))
        self.assertEqual(diag["level"], "ok")
        self.assertIsNone(diag["hook_output"])

        # provider without quota data: still records active marker, no warning
        p = self.guard("gemini", cwd=proj, session="sess-gem")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), "")
        diag = _json(self.guard("gemini", cwd=proj, session="sess-gem", extra=["--json"]))
        self.assertIsNone(diag["remaining"])

        # empty stdin falls back without crashing; hook event name defaults to UserPromptSubmit
        p = self.guard("claude", cwd=proj, stdin="", extra=["--json"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(_json(p)["event"], "UserPromptSubmit")

    def test_hooks_install_preserves_existing_and_is_idempotent(self):
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        claude_cfg = self.home / ".claude" / "settings.json"
        codex_cfg = self.home / ".codex" / "hooks.json"
        claude_cfg.write_text(json.dumps({
            "model": "x",
            "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo existing-claude"}]}]},
        }, indent=2), encoding="utf-8")
        codex_cfg.write_text(json.dumps({
            "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo existing-codex"}]}]},
        }, indent=2), encoding="utf-8")

        before_claude = claude_cfg.read_text(encoding="utf-8")
        before_codex = codex_cfg.read_text(encoding="utf-8")

        st = _json(_run(["hooks", "status", "--json"], self.home))
        self.assertFalse(st["harness"]["claude"]["installed"])
        self.assertFalse(st["harness"]["codex"]["installed"])

        dry = _json(_run(["hooks", "install", "--dry-run", "--json"], self.home))
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["harness"]["claude"]["action"], "would-install")
        self.assertEqual(dry["harness"]["codex"]["action"], "would-install")
        self.assertEqual(claude_cfg.read_text(encoding="utf-8"), before_claude)
        self.assertEqual(codex_cfg.read_text(encoding="utf-8"), before_codex)

        res = _json(_run(["hooks", "install", "--json"], self.home))
        self.assertTrue(res["ok"])
        self.assertEqual(res["harness"]["claude"]["action"], "installed")
        self.assertEqual(res["harness"]["codex"]["action"], "installed")
        dc = json.loads(claude_cfg.read_text(encoding="utf-8"))
        dx = json.loads(codex_cfg.read_text(encoding="utf-8"))
        cmds_c = [h["command"] for e in dc["hooks"]["UserPromptSubmit"] for h in e["hooks"]]
        cmds_x = [h["command"] for e in dx["hooks"]["UserPromptSubmit"] for h in e["hooks"]]
        self.assertIn("echo existing-claude", cmds_c)
        self.assertTrue(any("quota-guard --agent claude" in c for c in cmds_c))
        self.assertIn("echo existing-codex", cmds_x)
        self.assertTrue(any("quota-guard --agent codex" in c for c in cmds_x))
        self.assertEqual(dc["model"], "x")
        self.assertTrue((self.home / ".claude" / res["harness"]["claude"]["backup"].split("/")[-1]).exists())
        backups_before = list((self.home / ".claude").glob("settings.json.bak-agent-brain-*"))
        self.assertEqual(len(backups_before), 1)

        again = _json(_run(["hooks", "install", "--json"], self.home))
        self.assertEqual(again["harness"]["claude"]["action"], "present")
        self.assertEqual(again["harness"]["codex"]["action"], "present")
        dc2 = json.loads(claude_cfg.read_text(encoding="utf-8"))
        cmds_c2 = [h["command"] for e in dc2["hooks"]["UserPromptSubmit"] for h in e["hooks"]]
        self.assertEqual(sum("quota-guard --agent claude" in c for c in cmds_c2), 1)
        self.assertEqual(len(list((self.home / ".claude").glob("settings.json.bak-agent-brain-*"))), 1)

        st = _json(_run(["hooks", "status", "--json"], self.home))
        self.assertTrue(st["harness"]["claude"]["installed"])
        self.assertTrue(st["harness"]["codex"]["installed"])

        un = _json(_run(["hooks", "uninstall", "--json"], self.home))
        self.assertTrue(un["ok"])
        self.assertEqual(un["harness"]["claude"]["action"], "removed")
        dc3 = json.loads(claude_cfg.read_text(encoding="utf-8"))
        cmds_c3 = [h["command"] for e in dc3["hooks"]["UserPromptSubmit"] for h in e["hooks"]]
        self.assertEqual(cmds_c3, ["echo existing-claude"])
        self.assertEqual(dc3["model"], "x")

    def test_watch_quota_fallback_handoff_and_claude_only_failover(self):
        brain = self.make_brain()
        proj = self.init_project(brain)
        fo_cmd, record = self.make_failover_fake()
        self.write_config(self.write_fixture({
            "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "weekly": {"remaining_percent": 0}, "limit_reached": True}],
            "claude": {"five_hour": {"remaining_percent": 80}},
        }), failover_cmd=fo_cmd)

        p = self.guard("codex", cwd=proj, session="watch-1")
        self.assertEqual(p.returncode, 0, p.stderr)
        hook = _json(p)
        self.assertIn("额度即将耗尽", hook["hookSpecificOutput"]["additionalContext"])

        w = _run(["watch-quota", "--json"], self.home, brain)
        self.assertEqual(w.returncode, 0, w.stdout + w.stderr)
        data = _json(w)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["status"], "triggered")
        self.assertEqual(data["agent"], "codex")
        self.assertEqual(data["project"], str(proj.resolve()))
        handoff = next(a for a in data["actions"] if a["type"] == "handoff")
        self.assertEqual(handoff["scope"], "project")
        self.assertTrue(handoff["ok"])
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["target"], "claude")
        self.assertEqual(fail["status"], "launched")
        self.assertGreater(fail["pid"], 0)
        self.assertTrue(Path(fail["log"]).exists())

        self.assertTrue(_wait_for(record.exists))
        records = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["cwd"], str(proj.resolve()))
        self.assertIn(str(proj.resolve()), records[0]["prompt"])
        self.assertIn("codex", records[0]["prompt"])
        self.assertIn("AGENTS.md", records[0]["prompt"])
        self.assertIn("PROJECT_STATE.md", records[0]["prompt"])

        st_text = (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        self.assertIn("(auto) 会话因额度耗尽中断：codex", st_text)
        self.assertIn("quota exhausted: codex remaining 0% (auto)", st_text)
        st = _json(_run(["state", "--project", str(proj), "--json"], self.home, brain))
        self.assertEqual(st["session_log_entries"], 1)

        # second poll is deduplicated
        w2 = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(w2["status"], "already-triggered")
        self.assertEqual(_json(_run(["state", "--project", str(proj), "--json"], self.home, brain))["session_log_entries"], 1)
        time.sleep(0.2)
        self.assertEqual(len([l for l in record.read_text(encoding="utf-8").splitlines() if l.strip()]), 1)

    def test_watch_quota_claude_source_and_restricted_target_do_not_failover(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "claude-proj")
        fo_cmd, record = self.make_failover_fake()
        self.write_config(self.write_fixture({
            "claude": {"five_hour": {"remaining_percent": 0}},
        }), failover_cmd=fo_cmd)
        self.assertEqual(self.guard("claude", cwd=proj, session="s1").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "triggered")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "skipped")
        self.assertIn("source agent is claude", fail["reason"])
        self.assertFalse(record.exists())
        self.assertIn("(auto) 会话因额度耗尽中断：claude", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))

        # non-claude target is refused even when source is another agent
        proj2 = self.init_project(brain, "restricted-proj")
        self.write_config(self.write_fixture({
            "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
            "claude": {"five_hour": {"remaining_percent": 80}},
        }), failover_cmd=fo_cmd, failover={"target": "codex"})
        self.assertEqual(self.guard("codex", cwd=proj2, session="s2").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "triggered")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "skipped")
        self.assertIn("restricted to claude", fail["reason"])
        self.assertFalse(record.exists())

        # claude target too low -> skip launch
        proj3 = self.init_project(brain, "low-target-proj")
        self.write_config(self.write_fixture({
            "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
            "claude": {"five_hour": {"remaining_percent": 2}},
        }), failover_cmd=fo_cmd)
        self.assertEqual(self.guard("codex", cwd=proj3, session="s3").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "triggered")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "skipped")
        self.assertIn("below min_target_remaining", fail["reason"])
        self.assertFalse(record.exists())
        self.assertEqual(_json(_run(["state", "--project", str(proj3), "--json"], self.home, brain))["session_log_entries"], 1)

    def test_watch_quota_dry_run_changes_nothing(self):
        brain = self.make_brain()
        proj = self.init_project(brain)
        fo_cmd, record = self.make_failover_fake()
        self.write_config(self.write_fixture({
            "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
            "claude": {"five_hour": {"remaining_percent": 80}},
        }), failover_cmd=fo_cmd)
        self.guard("codex", cwd=proj, session="dry-1")
        before = (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        data = _json(_run(["watch-quota", "--dry-run", "--json"], self.home, brain))
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "triggered")
        self.assertTrue(data["dry_run"])
        handoff = next(a for a in data["actions"] if a["type"] == "handoff")
        self.assertEqual(handoff["scope"], "project")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "dry-run")
        self.assertEqual((proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"), before)
        self.assertFalse(record.exists())
        self.assertFalse((self.home / ".local" / "state" / "agent-brain" / "watch.json").exists())

    def test_guard_antigravity_preinvocation_shape_and_dedup(self):
        brain = self.make_brain()
        proj = self.init_project(brain)
        self.write_config(self.write_fixture({
            "antigravity": {"five_hour": {"remaining_percent": 10}, "groups": {"gemini": {"five_hour": {"remaining_percent": 10}}, "claude": {"five_hour": {"remaining_percent": 100}}}},
        }))
        payload = json.dumps({
            "hookEventName": "PreInvocation",
            "cwd": str(proj),
            "workspacePaths": [str(proj)],
            "conversationId": "conv-1",
            "invocationNum": 0,
        })
        p = self.guard("antigravity", stdin=payload)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = _json(p)
        self.assertEqual(set(out.keys()), {"injectSteps", "terminationBehavior"})
        self.assertEqual(out["terminationBehavior"], "")
        self.assertEqual(len(out["injectSteps"]), 1)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("额度进度提示", msg)
        self.assertIn("10%", msg)
        self.assertIn("不是停止信号", msg)
        active = json.loads((self.home / ".local" / "state" / "agent-brain" / "active.json").read_text(encoding="utf-8"))
        self.assertIn(active.get("origin"), ("terminal", "vscode"))
        self.assertEqual(active["agent"], "antigravity")
        self.assertEqual(active["project"], str(proj.resolve()))
        self.assertEqual(active["session_id"], "conv-1")

        # repeated model calls in the same conversation at the same level do not repeat the injection
        p2 = self.guard("antigravity", stdin=payload)
        out2 = _json(p2)
        self.assertEqual(out2, {"injectSteps": [], "terminationBehavior": ""})
        diag = _json(self.guard("antigravity", stdin=payload, extra=["--json"]))
        self.assertFalse(diag["injected"])
        self.assertEqual(diag["event"], "PreInvocation")

        # crossing into critical injects once more
        self.write_config(self.write_fixture({"antigravity": {"five_hour": {"remaining_percent": 3}}}))
        out3 = _json(self.guard("antigravity", stdin=payload))
        self.assertEqual(len(out3["injectSteps"]), 1)
        self.assertIn("额度即将耗尽", out3["injectSteps"][0]["systemMessage"]["systemMessage"])

        # healthy clears the dedup record and emits a valid empty object
        self.write_config(self.write_fixture({"antigravity": {"five_hour": {"remaining_percent": 80}}}))
        out4 = _json(self.guard("antigravity", stdin=payload))
        self.assertEqual(out4, {"injectSteps": [], "terminationBehavior": ""})
        preinv = json.loads((self.home / ".local" / "state" / "agent-brain" / "preinv.json").read_text(encoding="utf-8"))
        self.assertNotIn("conv-1", preinv.get("conversations", {}))

    def test_hooks_antigravity_install_fresh_and_preserve(self):
        cfg_dir = self.home / ".gemini" / "config"
        cfg_dir.mkdir(parents=True)
        cfg = cfg_dir / "hooks.json"
        dry = _json(_run(["hooks", "install", "--agent", "antigravity", "--dry-run", "--json"], self.home))
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["harness"]["antigravity"]["action"], "would-install")
        self.assertFalse(cfg.exists())

        res = _json(_run(["hooks", "install", "--agent", "antigravity", "--json"], self.home))
        self.assertTrue(res["ok"])
        self.assertEqual(res["harness"]["antigravity"]["action"], "installed")
        data = json.loads(cfg.read_text(encoding="utf-8"))
        node = data["agent-brain-quota-guard"]
        entries = node["PreInvocation"]
        self.assertEqual(len(entries), 1)
        self.assertIn("quota-guard --agent antigravity", entries[0]["command"])
        self.assertEqual(entries[0]["type"], "command")
        st = _json(_run(["hooks", "status", "--agent", "antigravity", "--json"], self.home))
        self.assertTrue(st["harness"]["antigravity"]["installed"])
        again = _json(_run(["hooks", "install", "--agent", "antigravity", "--json"], self.home))
        self.assertEqual(again["harness"]["antigravity"]["action"], "present")

        # add another named hook, then uninstall only ours
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["other-hook"] = {"PreInvocation": [{"type": "command", "command": "echo other"}]}
        cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")
        un = _json(_run(["hooks", "uninstall", "--agent", "antigravity", "--json"], self.home))
        self.assertTrue(un["ok"])
        self.assertEqual(un["harness"]["antigravity"]["action"], "removed")
        after = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertNotIn("agent-brain-quota-guard", after)
        self.assertIn("other-hook", after)

    def test_terminal_mode_launches_visible_interactive_claude_window(self):
        self.assertEqual(quota.DEFAULT_QUOTA["failover"]["mode"], "auto")
        brain = self.make_brain()
        proj = self.init_project(brain, "visible-proj")
        record = self.tmp / "claude-terminal-record.jsonl"
        term_record = self.tmp / "terminal-record.jsonl"
        fake_claude = self.tmp / "fake_claude_interactive.py"
        fake_claude.write_text(
            "import json, os, pathlib, sys\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'cwd': os.getcwd(), 'prompt': sys.argv[2]}) + '\\n')\n",
            encoding="utf-8",
        )
        fake_terminal = self.tmp / "fake_terminal.py"
        fake_terminal.write_text(
            "import json, pathlib, subprocess, sys\n"
            "record = pathlib.Path(sys.argv[1]); script = sys.argv[2]\n"
            "with record.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'script': script}) + '\\n')\n"
            "result = subprocess.run(['/bin/sh', script], capture_output=True, text=True)\n"
            "pathlib.Path(str(record) + '.result').write_text(json.dumps({'rc': result.returncode, 'stderr': result.stderr}))\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({
                "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover_cmd=["python3", str(fake_claude), str(record), "{prompt}"],
            failover={
                "mode": "terminal",
                "command": ["python3", str(fake_claude), str(record), "{prompt}"],
                "terminal_command": ["python3", str(fake_terminal), str(term_record), "{script}"],
            },
        )
        self.assertEqual(self.guard("codex", cwd=proj, session="term-1").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "triggered")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "launched")
        self.assertEqual(fail["mode"], "terminal")
        self.assertIn("prompt_file", fail)
        self.assertIn("script", fail)
        prompt_file = Path(fail["prompt_file"])
        script = Path(fail["script"])
        self.assertTrue(prompt_file.is_file())
        self.assertTrue(script.is_file())
        prompt_text = prompt_file.read_text(encoding="utf-8")
        self.assertIn("codex", prompt_text)
        self.assertIn("visible-proj", prompt_text)
        script_text = script.read_text(encoding="utf-8")
        self.assertIn(str(proj.resolve()), script_text)
        self.assertIn(str(fake_claude), script_text)
        self.assertTrue(_wait_for(record.exists))
        self.assertTrue(_wait_for(term_record.exists))
        self.assertTrue(_wait_for(Path(str(term_record) + ".result").exists))
        term_rec = json.loads(term_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(term_rec["script"], str(script))
        claude_rec = json.loads(record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(claude_rec["cwd"], str(proj.resolve()))
        self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), claude_rec["prompt"])
        self.assertIn("Claude Code 会话", claude_rec["prompt"])
        self.assertNotIn(str(prompt_file), claude_rec["prompt"])
        result = json.loads(Path(str(term_record) + ".result").read_text(encoding="utf-8"))
        self.assertEqual(result["rc"], 0, result)

    def test_default_run_to_exhaustion_then_claude_failover(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "exhaust-proj")
        fo_cmd, record = self.make_failover_fake()
        self.write_config(
            self.write_fixture({
                "antigravity": {"five_hour": {"remaining_percent": 10}},
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover_cmd=fo_cmd,
            warn_below=0,
            critical_below=0,
            exhausted_below=0,
        )
        payload = json.dumps({
            "hookEventName": "PreInvocation",
            "cwd": str(proj),
            "conversationId": "conv-exhaust",
            "invocationNum": 0,
        })
        # At 10% there is no warning/nudge; the agent keeps working, watcher stays healthy.
        out = _json(self.guard("antigravity", stdin=payload))
        self.assertEqual(out, {"injectSteps": [], "terminationBehavior": ""})
        w = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(w["status"], "healthy")
        self.assertEqual(w["remaining"], 10.0)
        # At 0% the guard stays non-blocking and the watcher triggers fallback handoff + Claude launch.
        self.write_config(
            self.write_fixture({
                "antigravity": {"five_hour": {"remaining_percent": 0}},
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover_cmd=fo_cmd,
            warn_below=0,
            critical_below=0,
            exhausted_below=0,
        )
        out0 = _json(self.guard("antigravity", stdin=payload))
        self.assertEqual(out0, {"injectSteps": [], "terminationBehavior": ""})
        w0 = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(w0["status"], "triggered")
        self.assertEqual(w0["remaining"], 0.0)
        handoff = next(a for a in w0["actions"] if a["type"] == "handoff")
        self.assertEqual(handoff["scope"], "project")
        fail = next(a for a in w0["actions"] if a["type"] == "failover")
        self.assertEqual(fail["target"], "claude")
        self.assertEqual(fail["status"], "launched")
        self.assertTrue(_wait_for(record.exists))
        rec = json.loads(record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))
        self.assertIn("exhaust-proj", rec["prompt"])
        self.assertIn("antigravity", rec["prompt"])

    def test_watch_quota_routes_by_origin_to_vscode_claude(self):
        from urllib.parse import unquote
        brain = self.make_brain()
        proj = self.init_project(brain, "vscode-proj")
        record = self.tmp / "vscode-record.jsonl"
        focus_record = self.tmp / "vscode-focus.jsonl"
        uri_record = self.tmp / "vscode-uri.jsonl"
        submit_record = self.tmp / "vscode-submit.jsonl"
        term_record = self.tmp / "vscode-term.jsonl"
        fake_focus = self.tmp / "fake_focus.py"
        fake_focus.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'title': sys.argv[3]})+'\\n')\n",
            encoding="utf-8",
        )
        fake_uri = self.tmp / "fake_uri.py"
        fake_uri.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'uri': sys.argv[2]})+'\\n')\n"
            "if len(sys.argv) > 3 and sys.argv[3]:\n"
            "    p = pathlib.Path(sys.argv[3]); p.parent.mkdir(parents=True, exist_ok=True); p.write_text('{\"ready\":true}', encoding='utf-8')\n",
            encoding="utf-8",
        )
        fake_submit = self.tmp / "fake_submit.py"
        fake_submit.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'script': sys.argv[2], 'title': sys.argv[3]})+'\\n')\n",
            encoding="utf-8",
        )
        fake_term = self.tmp / "fake_term.py"
        fake_term.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'script': sys.argv[2]})+'\\n')\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({
                "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover={
                "mode": "auto",
                "vscode_focus_command": ["python3", str(fake_focus), str(focus_record), "{script}", "{title}"],
                "vscode_uri_command": ["python3", str(fake_uri), str(uri_record), "{uri}", "{ready_file}"],
                "vscode_submit_command": ["python3", str(fake_submit), str(submit_record), "{script}", "{title}"],
                "vscode_ready_timeout_seconds": 2,
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        self.assertEqual(self.guard("codex", cwd=proj, session="vs-1").returncode, 0)
        active_path = self.home / ".local" / "state" / "agent-brain" / "active.json"
        active = json.loads(active_path.read_text(encoding="utf-8"))
        active["origin"] = "vscode"
        active_path.write_text(json.dumps(active), encoding="utf-8")
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "triggered")
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "launched", fail)
        self.assertEqual(fail["mode"], "vscode")
        self.assertEqual(fail["origin"], "vscode")
        self.assertEqual(fail["focus_rc"], 0)
        self.assertTrue(Path(fail["prompt_file"]).is_file())
        self.assertIn("vscode-proj", Path(fail["prompt_file"]).read_text(encoding="utf-8"))
        self.assertTrue(_wait_for(focus_record.exists))
        self.assertTrue(_wait_for(uri_record.exists))
        focus_cmd = json.loads(focus_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(focus_cmd["title"], "vscode-proj")
        self.assertTrue(Path(fail["focus_script"]).is_file())
        self.assertIn("SetForegroundWindow", Path(fail["focus_script"]).read_text(encoding="utf-8-sig"))
        self.assertNotIn("SendKeys", Path(fail["focus_script"]).read_text(encoding="utf-8-sig"))
        uri = json.loads(uri_record.read_text(encoding="utf-8").splitlines()[0])["uri"]
        self.assertTrue(uri.startswith("vscode://allen-local.agent-brain-failover/open?prompt="))
        self.assertIn("&nonce=", uri)
        decoded = unquote(uri.split("prompt=", 1)[1].split("&nonce=", 1)[0])
        self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), decoded)
        self.assertIn("Claude Code 会话", decoded)
        self.assertNotIn(fail["prompt_file"], decoded)
        self.assertTrue(fail["submitted"])
        self.assertTrue(_wait_for(submit_record.exists))
        submit_cmd = json.loads(submit_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(submit_cmd["title"], "vscode-proj")
        self.assertTrue(Path(submit_cmd["script"]).is_file())
        self.assertIn("SendKeys", Path(submit_cmd["script"]).read_text(encoding="utf-8-sig"))
        self.assertFalse(term_record.exists())

    def test_watch_quota_vscode_missing_window_does_not_open_new_one(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "vscode-nowindow-proj")
        uri_record = self.tmp / "nowindow-uri.jsonl"
        submit_record = self.tmp / "nowindow-submit.jsonl"
        fake_uri = self.tmp / "nowindow_uri.py"
        fake_uri.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'uri': sys.argv[2]})+'\\n')\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({
                "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover={
                "mode": "vscode",
                "vscode_focus_command": ["python3", "-c", "import sys; sys.exit(3)", "{title}"],
                "vscode_uri_command": ["python3", str(fake_uri), str(uri_record), "{uri}"],
                "vscode_submit_command": ["true"],
            },
        )
        self.assertEqual(self.guard("codex", cwd=proj, session="nowindow-1").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(fail["status"], "failed", fail)
        self.assertEqual(fail["focus_rc"], 3)
        self.assertIn("not opening a new window", fail["error"])
        self.assertFalse(uri_record.exists())
        self.assertFalse(submit_record.exists())
        self.assertTrue(Path(fail["prompt_file"]).is_file())

    def test_watch_quota_vscode_bridge_timeout_fails_without_submit(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "vscode-timeout-proj")
        uri_record = self.tmp / "timeout-uri.jsonl"
        submit_record = self.tmp / "timeout-submit.jsonl"
        fake_uri = self.tmp / "timeout_uri.py"
        fake_uri.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'uri': sys.argv[2]})+'\\n')\n",
            encoding="utf-8",
        )
        fake_submit = self.tmp / "timeout_submit.py"
        fake_submit.write_text(
            "import json, sys, pathlib\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f: f.write(json.dumps({'args': sys.argv[2:]})+'\\n')\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({
                "codex": [{"active": True, "five_hour": {"remaining_percent": 0}, "limit_reached": True}],
                "claude": {"five_hour": {"remaining_percent": 80}},
            }),
            failover={
                "mode": "vscode",
                "vscode_focus_command": ["true"],
                "vscode_uri_command": ["python3", str(fake_uri), str(uri_record), "{uri}"],
                "vscode_submit_command": ["python3", str(fake_submit), str(submit_record)],
                "vscode_ready_timeout_seconds": 0.2,
            },
        )
        self.assertEqual(self.guard("codex", cwd=proj, session="timeout-1").returncode, 0)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        fail = next(a for a in data["actions"] if a["type"] == "failover")
        self.assertEqual(data["status"], "triggered")
        self.assertEqual(fail["status"], "failed", fail)
        self.assertEqual(fail["mode"], "vscode")
        self.assertFalse(fail["ready"])
        self.assertIn("did not acknowledge", fail["error"])
        self.assertIn("allen-local.agent-brain-failover", fail["error"])
        self.assertTrue(uri_record.exists())
        self.assertFalse(submit_record.exists())

    def test_resume_prompt_and_service_dry_run(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "prompt-proj")
        state_path = proj / ".context" / "PROJECT_STATE.md"
        state_path.write_text(
            state_path.read_text(encoding="utf-8").replace(
                "<!-- fill: next concrete step for this project -->", "finish widget integration"
            ).replace(
                "project onboarded to allen-agent-brain", "widget integration"
            ),
            encoding="utf-8",
        )
        p = _run(["resume-prompt", "--project", str(proj), "--from", "codex", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"])
        self.assertEqual(data["project"], str(proj.resolve()))
        prompt = data["prompt"]
        self.assertIn(str(proj.resolve()), prompt)
        self.assertIn("codex", prompt)
        self.assertIn("AGENTS.md", prompt)
        self.assertIn("finish widget integration", prompt)
        self.assertIn("PROJECT_STATE.md", prompt)
        human = _run(["resume-prompt", "--project", str(proj), "--from", "codex"], self.home, brain)
        self.assertEqual(human.returncode, 0)
        self.assertIn("finish widget integration", human.stdout)

        svc = _json(_run(["quota-service", "--dry-run", "--json"], self.home, brain))
        self.assertTrue(svc["ok"])
        self.assertTrue(svc["dry_run"])
        self.assertTrue(svc["unit"].endswith(".config/systemd/user/agent-brain-quota-watch.service"))
        self.assertIn("watch-quota --loop", svc["content"])
        self.assertFalse(Path(svc["unit"]).exists())


    def make_switch_fakes(self, name="switch"):
        agent_record = self.tmp / f"{name}-agent.jsonl"
        fake_agent = self.tmp / f"{name}-agent.py"
        fake_agent.write_text(
            "import json, os, pathlib, sys\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'argv': sys.argv[2:], 'cwd': os.getcwd()}) + '\\n')\n",
            encoding="utf-8",
        )
        term_record = self.tmp / f"{name}-term.jsonl"
        fake_term = self.tmp / f"{name}-term.py"
        fake_term.write_text(
            "import json, pathlib, subprocess, sys\n"
            "record = pathlib.Path(sys.argv[1]); script = sys.argv[2]\n"
            "with record.open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'script': script}) + '\\n')\n"
            "result = subprocess.run(['/bin/sh', script], capture_output=True, text=True)\n"
            "pathlib.Path(str(record) + '.result').write_text(json.dumps({'rc': result.returncode, 'stderr': result.stderr}))\n",
            encoding="utf-8",
        )
        return fake_agent, agent_record, fake_term, term_record

    def test_switch_trigger_parser_and_context_threshold(self):
        self.assertEqual(switch_mod.parse_switch_trigger("切换会话"), {"target": None, "trigger": "切换会话"})
        self.assertEqual(switch_mod.parse_switch_trigger("切换会话继续任务"), {"target": None, "trigger": "切换会话继续任务"})
        self.assertEqual(switch_mod.parse_switch_trigger("切到 codex")["target"], "codex")
        self.assertEqual(switch_mod.parse_switch_trigger("切换到Gemini")["target"], "gemini")
        self.assertEqual(switch_mod.parse_switch_trigger("/switch to antigravity")["target"], "antigravity")
        self.assertEqual(switch_mod.parse_switch_trigger("switch 会话到 qwen code")["target"], "qwen")
        self.assertEqual(switch_mod.parse_switch_trigger("切换到克劳德")["target"], "claude")
        for text in ("帮我看看切换会话的逻辑", "switch the feature flag", "", None):
            self.assertIsNone(switch_mod.parse_switch_trigger(text))
        self.assertEqual(switch_mod.context_threshold({}), 600000.0)
        self.assertEqual(switch_mod.context_threshold({"context_switch_tokens": 1234}), 1234.0)
        self.assertEqual(switch_mod.context_threshold({"context_window_tokens": 200000, "context_switch_percent": 75}), 150000.0)
        transcript = self.tmp / "context-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":10,\"cache_creation_input_tokens\":5,\"cache_read_input_tokens\":85}}}\n",
            encoding="utf-8",
        )
        self.assertEqual(switch_mod.context_tokens_from_transcript(transcript), 100)

    def test_detect_origin_ignores_agent_binary_living_under_vscode_server(self):
        claude_in_terminal = (
            "/home/user/.vscode-server/extensions/anthropic.claude-code-2.1.358-linux-x64/"
            "resources/native-binary/claude --dangerously-skip-permissions"
        )
        self.assertFalse(quota._cmdline_is_vscode(claude_in_terminal))
        claude_in_vscode_sidebar = (
            "/home/user/.vscode-server/extensions/anthropic.claude-code-2.1.358-linux-x64/"
            "resources/native-binary/claude --output-format stream-json"
        )
        self.assertFalse(quota._cmdline_is_vscode(claude_in_vscode_sidebar))
        self.assertTrue(quota._cmdline_is_vscode(
            "/home/user/.vscode-server/bin/5333/node /home/user/.vscode-server/bin/5333/out/bootstrap-fork --type=extensionHost"
        ))
        self.assertTrue(quota._cmdline_is_vscode(
            "/home/user/.vscode-server/bin/5333/node /home/user/.vscode-server/bin/5333/out/bootstrap-fork --type=ptyHost"
        ))
        self.assertTrue(quota._cmdline_is_vscode(
            "/bin/bash --init-file /home/user/.vscode-server/bin/5333/out/vs/workbench/contrib/terminal/common/scripts/shellIntegration-bash.sh"
        ))
        self.assertTrue(quota._cmdline_is_vscode("/usr/bin/node /usr/lib/code-server/out/server-main.js"))
        self.assertTrue(quota._cmdline_is_vscode("/usr/lib/code-server/bin/code-server --host 127.0.0.1"))
        self.assertFalse(quota._cmdline_is_vscode("-bash"))

    def test_terminal_switch_relaunches_in_current_terminal_and_blocks_old_agent(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "in-terminal-proj")
        started = self.tmp / "in-terminal-start.jsonl"
        relaunched = self.tmp / "in-terminal-relaunch.jsonl"
        long_agent = self.tmp / "long_agent.py"
        long_agent.write_text(
            "import json, os, pathlib, sys, time\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'pid': os.getpid(), 'argv': sys.argv[2:], 'cwd': os.getcwd()}) + '\\n')\n"
            "while True:\n"
            "    time.sleep(0.2)\n",
            encoding="utf-8",
        )
        relaunch_agent = self.tmp / "relaunch_agent.py"
        relaunch_agent.write_text(
            "import json, os, pathlib, sys\n"
            "with pathlib.Path(sys.argv[1]).open('a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'pid': os.getpid(), 'argv': sys.argv[2:], 'cwd': os.getcwd()}) + '\\n')\n",
            encoding="utf-8",
        )
        (proj / ".context" / "PROJECT_STATE.md").write_text(
            "# PROJECT_STATE.md — in-terminal-proj\n\n"
            "**Last updated:** 2026-12-24\n"
            "**Owner:** project maintainers\n"
            "**Current phase:** Active\n"
            "**Current focus:** 验证会话切换首条提示\n\n"
            "## Next actions\n\n"
            "1. 验证新会话首条提示包含下一步任务\n"
            "2. 补全回归测试\n\n"
            "## Blockers & open questions\n\n"
            "- None.\n\n"
            "## Session log\n\n"
            "### 2026-12-24 · claude\n"
            "- Did: 准备会话切换\n"
            "- Next: 验证新会话收到简明任务摘要后再跑全量测试\n"
            "- Blocker: None\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": False,
                "enabled": True,
                "in_terminal_kill_delay_seconds": 0.05,
                "commands": {"claude": [sys.executable, str(relaunch_agent), str(relaunched), "{prompt}"]},
            },
        )
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["AGENT_BRAIN_HOME"] = str(brain)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        for key in ("AGENT_BRAIN_TERMINAL_TOKEN", "AGENT_BRAIN_IN_TERMINAL", "AGENT_BRAIN_TERMINAL_AGENT"):
            env.pop(key, None)
        wrapper = subprocess.Popen(
            [
                sys.executable, str(BRAIN_BIN), "agent-run", "--agent", "claude", "--",
                sys.executable, str(long_agent), str(started),
            ],
            env=env,
            cwd=str(proj),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: wrapper.poll() is None and wrapper.kill())

        reg_dir = self.home / ".local" / "state" / "agent-brain" / "terminal"
        self.assertTrue(_wait_for(lambda: bool(list(reg_dir.glob("*.json"))) if reg_dir.is_dir() else False))
        reg_file = next(reg_dir.glob("*.json"))
        reg = json.loads(reg_file.read_text(encoding="utf-8"))
        token = reg["token"]
        self.assertEqual(reg["agent"], "claude")
        self.assertTrue(_wait_for(started.exists))
        first = json.loads(started.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(first["pid"], reg["pid"])

        payload = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "in-terminal-1",
            "prompt": "切换会话",
        })
        p = _run(
            ["quota-guard", "--agent", "claude"],
            self.home,
            brain,
            stdin=payload,
            env_extra={"AGENT_BRAIN_TERMINAL_TOKEN": token},
        )
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = _json(p)
        self.assertIs(out.get("continue"), False, out)
        self.assertNotIn("decision", out)
        active = json.loads((self.home / ".local" / "state" / "agent-brain" / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(active.get("terminal_token"), token)
        self.assertEqual(active.get("agent_pid"), reg["pid"])

        self.assertTrue(_wait_for(relaunched.exists, timeout=8.0))
        rec = json.loads(relaunched.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))
        self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), rec["argv"][0])
        self.assertIn("Claude Code 会话", rec["argv"][0])
        self.assertIn("当前焦点：验证会话切换首条提示", rec["argv"][0])
        self.assertIn("下一步任务（Next actions）：", rec["argv"][0])
        self.assertIn("1. 验证新会话首条提示包含下一步任务", rec["argv"][0])
        self.assertIn("最近交接下一步：验证新会话收到简明任务摘要后再跑全量测试", rec["argv"][0])
        self.assertNotIn("读取 PROJECT_STATE.md 与最近交接，继续未完成的任务", rec["argv"][0])
        self.assertEqual(wrapper.wait(timeout=5), 0)
        self.assertFalse(reg_file.exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(first["pid"], 0)

    def test_cli_switch_same_agent_and_any_target(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "switch-proj")
        # same agent default (source codex) -> interactive codex terminal
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("same")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        self.write_config(
            self.write_fixture({"codex": [{"active": True, "five_hour": {"remaining_percent": 50}}]}),
            switch={
                "auto": False,
                "commands": {"codex": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        self.assertEqual(self.guard("codex", cwd=proj, session="sw-same").returncode, 0)
        p = _run(["switch", "--project", str(proj), "--did", "把当前工作交接给新会话", "--next", "继续完成 switch", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["from"], "codex")
        self.assertEqual(data["target"], "codex")
        self.assertEqual(data["status"], "switched")
        self.assertEqual(data["launch"]["mode"], "terminal")
        self.assertEqual(data["launch"]["target"], "codex")
        self.assertIn("把当前工作交接给新会话", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))
        self.assertIn("继续完成 switch", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))
        self.assertTrue(_wait_for(agent_record.exists))
        self.assertTrue(_wait_for(Path(str(term_record) + ".result").exists))
        rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))
        self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), rec["argv"][0])
        self.assertNotIn(str(data["launch"]["prompt_file"]), rec["argv"][0])
        prompt_text = Path(data["launch"]["prompt_file"]).read_text(encoding="utf-8")
        self.assertIn("Codex 会话", prompt_text)
        self.assertIn("继续完成 switch", prompt_text)
        self.assertIn("AGENTS.md", prompt_text)

        # any target via CLI: antigravity, gemini, qwen and claude
        fake_claude, claude_record = self.make_failover_fake()
        switch_cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        for target in ("antigravity", "gemini", "qwen", "claude"):
            term_rec2 = self.tmp / f"target-{target}-term.jsonl"
            self.write_config(
                self.write_fixture({
                    "codex": [{"active": True, "five_hour": {"remaining_percent": 50}}],
                    "claude": {"five_hour": {"remaining_percent": 80}},
                }),
                failover_cmd=fake_claude,
                failover={"mode": "background", "background_command": fake_claude},
                switch={
                    "auto": False,
                    "commands": {"codex": switch_cmd, "antigravity": switch_cmd, "gemini": switch_cmd, "qwen": switch_cmd},
                    "terminal_command": ["python3", str(fake_term), str(term_rec2), "{script}"],
                },
            )
            before = len(agent_record.read_text(encoding="utf-8").splitlines()) if agent_record.exists() else 0
            p = _run(["switch", target, "--from", "codex", "--project", str(proj), "--json"], self.home, brain)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            data = _json(p)
            self.assertEqual(data["target"], target)
            self.assertEqual(data["status"], "switched", data)
            if target == "claude":
                self.assertTrue(_wait_for(claude_record.exists))
                c_rec = json.loads(claude_record.read_text(encoding="utf-8").splitlines()[-1])
                self.assertIn("Claude Code 会话", c_rec["prompt"])
            else:
                self.assertTrue(_wait_for(lambda: len(agent_record.read_text(encoding="utf-8").splitlines()) > before))
                self.assertEqual(data["launch"]["mode"], "terminal")
                a_rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[-1])
                self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), a_rec["argv"][0])
                self.assertNotIn(str(data["launch"]["prompt_file"]), a_rec["argv"][0])
            state_text = (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
            self.assertIn(f"(switch) 会话切换：codex → {target}", state_text)

    def test_cli_switch_dry_run_changes_nothing(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "switch-dry")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("dry")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": False,
                "commands": {"codex": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        self.assertEqual(self.guard("claude", cwd=proj, session="dry-1").returncode, 0)
        state_before = (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        p = _run(["switch", "codex", "--project", str(proj), "--dry-run", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertEqual(data["status"], "dry-run")
        self.assertIn("Codex 会话", data["prompt"])
        self.assertIsNone(data["handoff"])
        self.assertEqual((proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"), state_before)
        self.assertFalse(agent_record.exists())
        self.assertFalse(term_record.exists())

    def test_guard_chat_text_switches_any_agent_and_blocks_prompt(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "chat-switch")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("chat")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": False,
                "commands": {"codex": cmd, "gemini": cmd, "antigravity": cmd, "qwen": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        payload = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "chat-1",
            "prompt": "切到 codex",
        })
        p = self.guard("claude", cwd=proj, session="chat-1", stdin=payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = _json(p)
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("codex", out.get("reason", ""))
        self.assertTrue(_wait_for(agent_record.exists))
        self.assertIn("(switch) 会话因聊天文字切换：claude → codex", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))
        rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[0])
        # launched instruction points directly at the project's handoff file
        self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), rec["argv"][0])
        self.assertIn("Codex 会话", rec["argv"][0])
        self.assertNotIn("/failover/", rec["argv"][0])
        self.assertNotIn("/switch/prompt-", rec["argv"][0])

        # a normal sentence mentioning switching does not trigger
        before = len(agent_record.read_text(encoding="utf-8").splitlines())
        normal = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "chat-1",
            "prompt": "帮我检查一下切换会话的逻辑有没有 bug",
        })
        p2 = self.guard("claude", cwd=proj, session="chat-1", stdin=normal)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        time.sleep(0.2)
        self.assertEqual(len(agent_record.read_text(encoding="utf-8").splitlines()), before)

        # same-agent text switch defaults to Claude and blocks
        fake_claude, claude_record = self.make_failover_fake()
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            failover_cmd=fake_claude,
            failover={"mode": "background", "background_command": fake_claude},
            switch={"auto": False},
        )
        same = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "chat-2",
            "prompt": "切换会话",
        })
        p3 = self.guard("claude", cwd=proj, session="chat-2", stdin=same)
        self.assertEqual(p3.returncode, 0, p3.stderr)
        out3 = _json(p3)
        self.assertEqual(out3.get("decision"), "block", out3)
        self.assertTrue(_wait_for(claude_record.exists))
        c_rec = json.loads(claude_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertIn("Claude Code 会话", c_rec["prompt"])
        self.assertIn("(switch) 会话因聊天文字切换：claude → claude", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))

        # Antigravity PreInvocation keeps the strict schema and injects a message.
        pre = json.dumps({
            "hookEventName": "PreInvocation",
            "cwd": str(proj),
            "conversationId": "chat-agy",
            "prompt": "切到 gemini",
        })
        p4 = self.guard("antigravity", cwd=proj, session="chat-agy", stdin=pre)
        self.assertEqual(p4.returncode, 0, p4.stderr)
        out4 = _json(p4)
        self.assertEqual(set(out4.keys()), {"injectSteps", "terminationBehavior"})
        self.assertEqual(out4["terminationBehavior"], "")
        self.assertTrue(out4["injectSteps"])
        self.assertIn("gemini", out4["injectSteps"][0]["systemMessage"]["systemMessage"].lower())

    def test_guard_auto_context_switch_blocks_carries_prompt_and_dedups(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "auto-context-proj")
        fo_cmd, record = self.make_failover_fake()
        transcript = self.tmp / "auto-context.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":50,\"cache_creation_input_tokens\":100,\"cache_read_input_tokens\":850}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            failover_cmd=fo_cmd,
            failover={"mode": "background", "background_command": fo_cmd},
            switch={"auto": True, "enabled": True, "context_switch_tokens": 800},
        )
        payload = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "auto-1",
            "prompt": "请继续重构模块 X",
            "transcript_path": str(transcript),
        })
        p = self.guard("claude", cwd=proj, session="auto-1", stdin=payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = _json(p)
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("上下文", out.get("reason", ""))
        self.assertTrue(_wait_for(record.exists))
        rec = json.loads(record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))
        self.assertIn("Claude Code 会话", rec["prompt"])
        self.assertIn("请继续重构模块 X", rec["prompt"])
        self.assertIn(str(transcript), rec["prompt"])
        self.assertIn("(auto) 会话因上下文过长切换：claude → claude", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))
        state = json.loads((self.home / ".local" / "state" / "agent-brain" / "switch.json").read_text(encoding="utf-8"))
        self.assertTrue(state.get("auto_switched"))
        before_entries = _json(_run(["state", "--project", str(proj), "--json"], self.home, brain))["session_log_entries"]

        # Same session prompts are blocked from continuing in the old context and do not launch again.
        payload2 = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "auto-1",
            "prompt": "第二条消息",
            "transcript_path": str(transcript),
        })
        p2 = self.guard("claude", cwd=proj, session="auto-1", stdin=payload2)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        out2 = _json(p2)
        self.assertEqual(out2.get("decision"), "block", out2)
        self.assertIn("已超过阈值并自动切换", out2.get("reason", ""))
        time.sleep(0.2)
        self.assertEqual(len([l for l in record.read_text(encoding="utf-8").splitlines() if l.strip()]), 1)
        after_entries = _json(_run(["state", "--project", str(proj), "--json"], self.home, brain))["session_log_entries"]
        self.assertEqual(after_entries, before_entries)

    def test_watcher_auto_context_switches_same_agent_any_target(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "watch-context-proj")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("watchctx")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        transcript = self.tmp / "watch-context-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":100,\"cache_read_input_tokens\":900}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"codex": [{"active": True, "five_hour": {"remaining_percent": 50}}]}),
            switch={
                "auto": True,
                "enabled": True,
                "context_switch_tokens": 800,
                "auto_context_idle_seconds": 0,
                "commands": {"codex": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        marker = {
            "agent": "codex",
            "event": "UserPromptSubmit",
            "cwd": str(proj),
            "project": str(proj),
            "session_id": "watch-ctx-1",
            "transcript_path": str(transcript),
            "origin": "terminal",
            "updated_at": time.time(),
            "updated_at_iso": quota._iso(),
        }
        quota.write_active(self.home, marker)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["status"], "triggered")
        self.assertEqual(data["trigger_reason"], "context")
        self.assertEqual(data["context_tokens"], 1000)
        self.assertEqual(data["context_threshold"], 800.0)
        action = data["actions"][0]
        self.assertEqual(action["type"], "switch")
        self.assertEqual(action["from"], "codex")
        self.assertEqual(action["target"], "codex")
        self.assertEqual(action["status"], "switched")
        self.assertEqual(action["mode"], "terminal")
        self.assertTrue(_wait_for(agent_record.exists))
        self.assertTrue(_wait_for(Path(str(term_record) + ".result").exists))
        rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))
        prompt_file = Path(action["prompt_file"])
        self.assertTrue(prompt_file.is_file())
        prompt_text = prompt_file.read_text(encoding="utf-8")
        self.assertIn("Codex 会话", prompt_text)
        self.assertIn("上下文约 1000 tokens", prompt_text)
        self.assertIn("(auto) 会话因上下文过长切换：codex → codex", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))
        before = len(agent_record.read_text(encoding="utf-8").splitlines())

        again = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(again["status"], "already-switched")
        time.sleep(0.2)
        self.assertEqual(len(agent_record.read_text(encoding="utf-8").splitlines()), before)

    def test_watcher_auto_context_waits_for_idle_transcript(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "watch-context-idle")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("watchidle")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        transcript = self.tmp / "watch-idle-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":1000}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"codex": [{"active": True, "five_hour": {"remaining_percent": 50}}]}),
            switch={
                "auto": True,
                "enabled": True,
                "context_switch_tokens": 800,
                "auto_context_idle_seconds": 60,
                "commands": {"codex": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        marker = {
            "agent": "codex",
            "event": "UserPromptSubmit",
            "cwd": str(proj),
            "project": str(proj),
            "session_id": "watch-idle-1",
            "transcript_path": str(transcript),
            "origin": "terminal",
            "updated_at": time.time(),
            "updated_at_iso": quota._iso(),
        }
        quota.write_active(self.home, marker)
        data = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(data["status"], "healthy", data)
        self.assertEqual(data["context_tokens"], 1000)
        self.assertIn("context_idle_wait_seconds", data)
        self.assertFalse(agent_record.exists())
        self.assertFalse(term_record.exists())

    def test_prompts_include_global_rules_and_empty_template_fallback(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "prompt-global-proj")
        uninit = self.tmp / "uninitialized-proj"
        uninit.mkdir()
        old_brain = os.environ.get("AGENT_BRAIN_HOME")
        os.environ["AGENT_BRAIN_HOME"] = str(brain)
        try:
            # initialized project: global contract/decisions/lessons + project handoff; never global PROJECT_STATE
            inst = quota.build_direct_instruction(proj, source="codex", target_label="Claude Code", user_prompt="继续任务")
            self.assertIn(str(brain / "AGENTS.md"), inst)
            self.assertIn(str(brain / ".context" / "DECISIONS.md"), inst)
            self.assertIn(str(brain / ".context" / "LESSONS.md"), inst)
            self.assertIn(str(proj.resolve() / ".context" / "PROJECT_STATE.md"), inst)
            self.assertNotIn(str(brain / ".context" / "PROJECT_STATE.md"), inst)
            self.assertIn("继续任务", inst)
            self.assertLess(inst.index("全局契约"), inst.index("本项目交接"))
            # project missing state -> empty fallback template, no global brain state masquerading as handoff
            fb = quota.build_direct_instruction(uninit, source="claude", target_label="Codex")
            self.assertIn("空模板兜底", fb)
            self.assertIn(str(brain / "AGENTS.md"), fb)
            self.assertIn(str(brain / ".context" / "DECISIONS.md"), fb)
            self.assertNotIn(str(brain / ".context" / "PROJECT_STATE.md"), fb)
            rp = quota.build_resume_prompt(None, "codex")
            self.assertIn("空模板兜底", rp)
            self.assertIn(str(brain / "AGENTS.md"), rp)
            self.assertIn(str(brain / ".context" / "DECISIONS.md"), rp)
            self.assertNotIn(str(brain / ".context" / "PROJECT_STATE.md"), rp)
        finally:
            if old_brain is None:
                os.environ.pop("AGENT_BRAIN_HOME", None)
            else:
                os.environ["AGENT_BRAIN_HOME"] = old_brain
        tpl = context.empty_state_text("2026-12-24")
        self.assertIn("空模板兜底", tpl)
        self.assertIn("**Last updated:** 2026-12-24", tpl)
        self.assertIn("## Next actions", tpl)

    def test_direct_instruction_includes_brief_actions_and_filters_placeholders(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "brief-actions-proj")
        long_action = "长动作" * 100
        (proj / ".context" / "PROJECT_STATE.md").write_text(
            "# PROJECT_STATE.md — brief-actions-proj\n\n"
            "**Last updated:** 2026-12-24\n"
            "**Owner:** project maintainers\n"
            "**Current phase:** Active\n"
            "**Current focus:** 完成 parser 重构\n\n"
            "## Next actions\n\n"
            "1. 先跑 parser 回归测试\n"
            "2. <!-- fill: next concrete step for this project -->\n"
            "3. 补全文档并通过 check\n"
            "4. " + long_action + "\n"
            "5. 通知团队结果\n\n"
            "## Blockers & open questions\n\n"
            "- 缺少真实样本\n"
            "- None.\n\n"
            "## Session log\n\n"
            "### 2026-12-24 · claude\n"
            "- Did: 实现 parser 重构主体\n"
            "- Next: 补完 CLI 参数校验后再跑全量测试\n"
            "- Blocker: 无\n\n"
            "### 2026-12-24 · claude\n"
            "- Did: (switch) 会话切换：claude → claude（手动/CLI）\n"
            "- Next: 读取 PROJECT_STATE.md 与最近交接，继续未完成的任务（新会话）。\n"
            "- Blocker: None\n",
            encoding="utf-8",
        )
        old_brain = os.environ.get("AGENT_BRAIN_HOME")
        os.environ["AGENT_BRAIN_HOME"] = str(brain)
        try:
            inst = quota.build_direct_instruction(proj, source="codex", target_label="Codex")
        finally:
            if old_brain is None:
                os.environ.pop("AGENT_BRAIN_HOME", None)
            else:
                os.environ["AGENT_BRAIN_HOME"] = old_brain
        self.assertIn("当前焦点：完成 parser 重构", inst)
        self.assertIn("下一步任务（Next actions）：", inst)
        self.assertIn("1. 先跑 parser 回归测试", inst)
        self.assertIn("2. 补全文档并通过 check", inst)
        self.assertIn("其余 1 项见 PROJECT_STATE.md", inst)
        self.assertNotIn("通知团队结果", inst)
        self.assertNotIn("<!-- fill", inst)
        self.assertIn("最近交接下一步：补完 CLI 参数校验后再跑全量测试", inst)
        self.assertNotIn("读取 PROJECT_STATE.md 与最近交接", inst)
        self.assertIn("已知阻塞：缺少真实样本", inst)
        self.assertNotIn(long_action, inst)
        self.assertIn("…", inst)

    def test_switch_in_uninitialized_dir_uses_empty_fallback_without_polluting_global_state(self):
        brain = self.make_brain()
        uninit = self.tmp / "loose-dir"
        uninit.mkdir()
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("loose")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": False,
                "commands": {"codex": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        self.assertEqual(self.guard("claude", cwd=uninit, session="loose-1").returncode, 0)
        global_before = (brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8")
        p = _run(["switch", "codex", "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["scope"], "fallback")
        self.assertTrue(data["handoff"]["skipped"])
        self.assertEqual((brain / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"), global_before)
        self.assertIn("空模板兜底", data["prompt"])
        self.assertTrue(_wait_for(agent_record.exists))
        rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertIn("空模板兜底", rec["argv"][0])
        self.assertIn(str(brain / "AGENTS.md"), rec["argv"][0])
        self.assertNotIn(str(brain / ".context" / "PROJECT_STATE.md"), rec["argv"][0])
    def test_hooks_install_adds_stop_hook_for_all_agents(self):
        (self.home / ".claude").mkdir()
        (self.home / ".codex").mkdir()
        (self.home / ".gemini" / "config").mkdir(parents=True)
        claude_cfg = self.home / ".claude" / "settings.json"
        codex_cfg = self.home / ".codex" / "hooks.json"
        agy_cfg = self.home / ".gemini" / "config" / "hooks.json"
        claude_cfg.write_text(json.dumps({
            "hooks": {
                "Stop": [{"hooks": [{"type": "command", "command": "echo other-stop"}]}],
                "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo other-prompt"}]}],
            }
        }, indent=2), encoding="utf-8")

        res = _json(_run(["hooks", "install", "--json"], self.home))
        self.assertTrue(res["ok"], res)
        for agent in ("claude", "codex", "antigravity"):
            self.assertEqual(res["harness"][agent]["action"], "installed", agent)

        dc = json.loads(claude_cfg.read_text(encoding="utf-8"))
        for event in ("UserPromptSubmit", "Stop"):
            cmds = [h["command"] for e in dc["hooks"][event] for h in e["hooks"]]
            self.assertTrue(any("quota-guard --agent claude" in c for c in cmds), (event, cmds))
        self.assertIn("echo other-stop", [h["command"] for e in dc["hooks"]["Stop"] for h in e["hooks"]])
        self.assertIn("echo other-prompt", [h["command"] for e in dc["hooks"]["UserPromptSubmit"] for h in e["hooks"]])

        dx = json.loads(codex_cfg.read_text(encoding="utf-8"))
        for event in ("UserPromptSubmit", "Stop"):
            cmds = [h["command"] for e in dx["hooks"][event] for h in e["hooks"]]
            self.assertTrue(any("quota-guard --agent codex" in c for c in cmds), (event, cmds))

        da = json.loads(agy_cfg.read_text(encoding="utf-8"))
        node = da["agent-brain-quota-guard"]
        for event in ("PreInvocation", "Stop"):
            cmds = [h["command"] for h in node[event]]
            self.assertTrue(any("quota-guard --agent antigravity" in c for c in cmds), (event, cmds))

        again = _json(_run(["hooks", "install", "--json"], self.home))
        for agent in ("claude", "codex", "antigravity"):
            self.assertEqual(again["harness"][agent]["action"], "present", agent)

        un = _json(_run(["hooks", "uninstall", "--json"], self.home))
        self.assertTrue(un["ok"], un)
        dc3 = json.loads(claude_cfg.read_text(encoding="utf-8"))
        self.assertEqual([h["command"] for e in dc3["hooks"]["UserPromptSubmit"] for h in e["hooks"]], ["echo other-prompt"])
        self.assertEqual([h["command"] for e in dc3["hooks"]["Stop"] for h in e["hooks"]], ["echo other-stop"])
        dx3 = json.loads(codex_cfg.read_text(encoding="utf-8"))
        self.assertNotIn("UserPromptSubmit", dx3.get("hooks", {}))
        self.assertNotIn("Stop", dx3.get("hooks", {}))
        da3 = json.loads(agy_cfg.read_text(encoding="utf-8"))
        self.assertNotIn("agent-brain-quota-guard", da3)

    def test_transcript_task_state_claude_codex_and_session_finished(self):
        claude_done = self.tmp / "claude-done.jsonl"
        claude_done.write_text(
            "{\"type\":\"user\",\"message\":{\"content\":\"hi\"}}\n"
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"end_turn\",\"content\":[{\"type\":\"text\",\"text\":\"done\"}],\"usage\":{\"input_tokens\":900}}}\n"
            "{\"type\":\"attachment\",\"attachment\":{}}\n"
            "{\"type\":\"system\",\"subtype\":\"stop_hook_summary\"}\n",
            encoding="utf-8",
        )
        self.assertEqual(switch_mod.transcript_task_state(claude_done, "claude"), "finished")
        self.assertTrue(switch_mod.session_task_finished({"agent": "claude", "transcript_path": str(claude_done)}))

        claude_running = self.tmp / "claude-running.jsonl"
        claude_running.write_text(
            "{\"type\":\"user\",\"message\":{\"content\":\"hi\"}}\n"
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"tool_use\",\"content\":[{\"type\":\"tool_use\",\"name\":\"Bash\"}],\"usage\":{\"input_tokens\":1000}}}\n"
            "{\"type\":\"user\",\"message\":{\"content\":[{\"type\":\"tool_result\"}]}}\n"
            "{\"type\":\"call-started\"}\n",
            encoding="utf-8",
        )
        self.assertEqual(switch_mod.transcript_task_state(claude_running, "claude"), "running")
        self.assertFalse(switch_mod.session_task_finished({"agent": "claude", "transcript_path": str(claude_running)}))

        claude_unknown = self.tmp / "claude-unknown.jsonl"
        claude_unknown.write_text(
            "{\"type\":\"assistant\",\"message\":{\"usage\":{\"input_tokens\":10}}}\n",
            encoding="utf-8",
        )
        self.assertIsNone(switch_mod.transcript_task_state(claude_unknown, "claude"))
        self.assertFalse(switch_mod.session_task_finished({"agent": "claude", "task_state": "running", "transcript_path": str(claude_unknown)}))
        self.assertTrue(switch_mod.session_task_finished({"agent": "claude", "task_state": "finished"}))
        self.assertIsNone(switch_mod.session_task_finished({"agent": "claude"}))

        codex = self.tmp / "codex-rollout.jsonl"
        codex.write_text(
            "{\"type\":\"session_meta\",\"payload\":{\"id\":\"t1\"}}\n"
            "{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_started\"}}\n"
            "{\"type\":\"event_msg\",\"payload\":{\"type\":\"agent_message\",\"message\":\"working\"}}\n",
            encoding="utf-8",
        )
        self.assertEqual(switch_mod.transcript_task_state(codex, "codex"), "running")
        with codex.open("a", encoding="utf-8") as fh:
            fh.write("{\"type\":\"event_msg\",\"payload\":{\"type\":\"task_complete\"}}\n")
        self.assertEqual(switch_mod.transcript_task_state(codex, "codex"), "finished")
        self.assertEqual(switch_mod.transcript_task_state(codex, None), "finished")

    def test_watcher_auto_context_waits_for_running_task_then_switches(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "watch-task-proj")
        fo_cmd, record = self.make_failover_fake()
        transcript = self.tmp / "watch-task-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"tool_use\",\"content\":[{\"type\":\"tool_use\",\"name\":\"Bash\"}],\"usage\":{\"input_tokens\":1000}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            failover_cmd=fo_cmd,
            failover={"mode": "background", "background_command": fo_cmd},
            switch={"auto": True, "enabled": True, "context_switch_tokens": 800, "auto_context_idle_seconds": 0},
        )
        marker = {
            "agent": "claude",
            "event": "UserPromptSubmit",
            "cwd": str(proj),
            "project": str(proj),
            "session_id": "watch-running-1",
            "transcript_path": str(transcript),
            "origin": "terminal",
            "task_state": "running",
            "updated_at": time.time(),
            "updated_at_iso": quota._iso(),
        }
        quota.write_active(self.home, marker)
        first = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertNotEqual(first.get("status"), "triggered", first)
        self.assertTrue(first["context_waiting_for_task"])
        self.assertIn("still running", first["reason"])
        self.assertFalse(record.exists())

        with transcript.open("a", encoding="utf-8") as fh:
            fh.write("{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"end_turn\",\"content\":[{\"type\":\"text\",\"text\":\"done\"}],\"usage\":{\"input_tokens\":1000}}}\n")
        marker["updated_at"] = time.time()
        quota.write_active(self.home, marker)
        second = _json(_run(["watch-quota", "--json"], self.home, brain))
        self.assertEqual(second["status"], "triggered", second)
        self.assertEqual(second["trigger_reason"], "context")
        self.assertTrue(_wait_for(record.exists))

    def test_guard_threshold_switch_waits_for_task_stop(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "guard-task-proj")
        fo_cmd, record = self.make_failover_fake()
        transcript = self.tmp / "guard-task-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"tool_use\",\"content\":[{\"type\":\"tool_use\",\"name\":\"Bash\"}],\"usage\":{\"input_tokens\":50,\"cache_read_input_tokens\":950}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}, "antigravity": {"five_hour": {"remaining_percent": 80}}}),
            failover_cmd=fo_cmd,
            failover={"mode": "background", "background_command": fo_cmd},
            switch={"auto": True, "enabled": True, "context_switch_tokens": 800},
        )

        # PreInvocation with threshold exceeded records running state but never switches mid-task.
        pre_payload = json.dumps({
            "hookEventName": "PreInvocation",
            "cwd": str(proj),
            "conversationId": "task-sess-1",
            "transcript_path": str(transcript),
        })
        p = self.guard("antigravity", cwd=proj, session="task-sess-1", stdin=pre_payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        helper_out = _json(p)
        self.assertEqual(set(helper_out.keys()), {"injectSteps", "terminationBehavior"}, helper_out)
        self.assertEqual(helper_out["injectSteps"], [])
        self.assertFalse(record.exists())
        active = json.loads((self.home / ".local" / "state" / "agent-brain" / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(active.get("task_state"), "running")

        # UserPromptSubmit arriving while the previous task in the same session is still running defers too.
        mid_payload = json.dumps({
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "session_id": "task-sess-1",
            "prompt": "继续",
            "transcript_path": str(transcript),
        })
        # Active marker from the previous event belongs to antigravity; match the same session id.
        p_mid = self.guard("claude", cwd=proj, session="task-sess-1", stdin=mid_payload)
        self.assertEqual(p_mid.returncode, 0, p_mid.stderr)
        # Deferred: no block JSON and no new session launched; the prompt proceeds in the running session.
        self.assertEqual(p_mid.stdout.strip(), "", p_mid.stdout)
        self.assertFalse(record.exists())
        active_mid = json.loads((self.home / ".local" / "state" / "agent-brain" / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(active_mid.get("task_state"), "running")

        # Stop hook: task finished with context above threshold -> switch now, no block output.
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"end_turn\",\"content\":[{\"type\":\"text\",\"text\":\"done\"}],\"usage\":{\"input_tokens\":50,\"cache_read_input_tokens\":950}}}\n",
            encoding="utf-8",
        )
        stop_payload = json.dumps({
            "hook_event_name": "Stop",
            "cwd": str(proj),
            "session_id": "task-sess-1",
            "transcript_path": str(transcript),
        })
        p_stop = self.guard("claude", cwd=proj, session="task-sess-1", stdin=stop_payload)
        self.assertEqual(p_stop.returncode, 0, p_stop.stderr)
        self.assertEqual(p_stop.stdout.strip(), "", p_stop.stdout)
        self.assertTrue(_wait_for(record.exists))
        self.assertIn("(auto) 会话因上下文过长切换：claude → claude", (proj / ".context" / "PROJECT_STATE.md").read_text(encoding="utf-8"))

    def test_antigravity_stop_hook_allows_stop_and_switches(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "agy-stop-proj")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("agystop")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        transcript = self.tmp / "agy-transcript.jsonl"
        transcript.write_text(
            "{\"type\":\"assistant\",\"message\":{\"stop_reason\":\"end_turn\",\"content\":[{\"type\":\"text\",\"text\":\"done\"}],\"usage\":{\"input_tokens\":1000}}}\n",
            encoding="utf-8",
        )
        self.write_config(
            self.write_fixture({"antigravity": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": True,
                "enabled": True,
                "context_switch_tokens": 800,
                "commands": {"antigravity": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        payload = json.dumps({
            "hookEventName": "Stop",
            "cwd": str(proj),
            "conversationId": "agy-stop-1",
            "transcript_path": str(transcript),
        })
        p = self.guard("antigravity", cwd=proj, session="agy-stop-1", stdin=payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = _json(p)
        self.assertEqual(out.get("decision"), "allow", out)
        self.assertEqual(out.get("reason"), "")
        self.assertTrue(_wait_for(agent_record.exists))
        rec = json.loads(agent_record.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["cwd"], str(proj.resolve()))

    def test_switch_prepares_codex_and_antigravity_trust_settings(self):
        brain = self.make_brain()
        proj = self.init_project(brain, "trust-proj")
        fake_agent, agent_record, fake_term, term_record = self.make_switch_fakes("trust")
        cmd = ["python3", str(fake_agent), str(agent_record), "{prompt}"]
        codex_dir = self.home / ".codex"
        codex_dir.mkdir(exist_ok=True)
        codex_cfg = codex_dir / "config.toml"
        codex_cfg.write_text(
            'model = "gpt"\n\n[projects."/already/trusted"]\ntrust_level = "trusted"\n\n[tui]\nitem = 1\n',
            encoding="utf-8",
        )
        agy_settings = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        agy_settings.parent.mkdir(parents=True)
        agy_settings.write_text(json.dumps({"trustedWorkspaces": ["/already/trusted"], "keep": True}, indent=2), encoding="utf-8")

        self.write_config(
            self.write_fixture({"claude": {"five_hour": {"remaining_percent": 80}}}),
            switch={
                "auto": False,
                "commands": {"codex": cmd, "antigravity": cmd},
                "terminal_command": ["python3", str(fake_term), str(term_record), "{script}"],
            },
        )
        self.assertEqual(quota.DEFAULT_SWITCH["commands"]["codex"][0], "codex")
        self.assertIn("--dangerously-bypass-hook-trust", quota.DEFAULT_SWITCH["commands"]["codex"])
        self.assertIn("check_for_update_on_startup=false", quota.DEFAULT_SWITCH["commands"]["codex"])
        self.assertIn("--skip-trust", quota.DEFAULT_SWITCH["commands"]["gemini"])

        p = _run(["switch", "codex", "--from", "claude", "--project", str(proj), "--json"], self.home, brain)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = _json(p)
        self.assertEqual(data["status"], "switched", data)
        self.assertEqual(data["prepared"]["agent"], "codex")
        self.assertTrue(data["prepared"]["changed"])
        text = codex_cfg.read_text(encoding="utf-8")
        self.assertIn(f'[projects."{proj.resolve()}"]', text)
        self.assertIn("trust_level = \"trusted\"", text)
        self.assertIn('[projects."/already/trusted"]', text)
        self.assertIn('model = "gpt"', text)
        self.assertEqual(text.count(f'[projects."{proj.resolve()}"]'), 1)
        # second run does not duplicate the section
        p2 = _run(["switch", "codex", "--from", "claude", "--project", str(proj), "--json"], self.home, brain)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        data2 = _json(p2)
        self.assertTrue(data2["prepared"].get("existing"))
        self.assertEqual(codex_cfg.read_text(encoding="utf-8").count(f'[projects."{proj.resolve()}"]'), 1)

        p3 = _run(["switch", "antigravity", "--from", "claude", "--project", str(proj), "--json"], self.home, brain)
        self.assertEqual(p3.returncode, 0, p3.stdout + p3.stderr)
        data3 = _json(p3)
        self.assertEqual(data3["status"], "switched", data3)
        self.assertEqual(data3["prepared"]["agent"], "antigravity")
        self.assertTrue(data3["prepared"]["changed"])
        settings = json.loads(agy_settings.read_text(encoding="utf-8"))
        self.assertEqual(settings["trustedWorkspaces"], ["/already/trusted", str(proj.resolve())])
        self.assertTrue(settings["keep"])
        self.assertTrue(_wait_for(agent_record.exists))


class TestHarnessHelpers(unittest.TestCase):
    def test_link_state_variants(self):
        tmp = Path(tempfile.mkdtemp(prefix="agent-brain-links-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        canonical = tmp / "canon"
        canonical.mkdir()
        link = tmp / "link"
        self.assertEqual(harnesses.link_state(link, canonical)[0], "missing")
        link.symlink_to(canonical)
        self.assertEqual(harnesses.link_state(link, canonical)[0], "ok")
        link.unlink()
        other = tmp / "other"
        other.mkdir()
        link.symlink_to(other)
        self.assertEqual(harnesses.link_state(link, canonical)[0], "mispointed")
        link.unlink()
        link.symlink_to(tmp / "gone")
        self.assertEqual(harnesses.link_state(link, canonical)[0], "dead")
        link.unlink()
        link.mkdir()
        self.assertEqual(harnesses.link_state(link, canonical)[0], "native")
        self.assertEqual(harnesses.link_state(canonical, canonical)[0], "ok")

    def test_harness_table_has_unique_ids_and_known_paths(self):
        ids = [h.id for h in harnesses.all_harnesses()]
        self.assertEqual(len(ids), len(set(ids)))
        for hid in ("claude", "codex", "antigravity", "gemini", "qwen", "agents"):
            self.assertIn(hid, ids)
        with self.assertRaises(ValueError):
            harnesses.get_harness("nope")


if __name__ == "__main__":
    unittest.main()
