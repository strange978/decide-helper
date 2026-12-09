import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import discover_env  # noqa: E402


class TestDiscoverEnv(unittest.TestCase):
    def test_parse_frontmatter_variants(self) -> None:
        md = """\ufeff---
name: sample-skill
description: >-
  First line of description
  second line folded cleanly.
disable-model-invocation: true
user-invocable: false
tags: [one, two]
---
Body text here.
"""
        fm = discover_env.parse_frontmatter(md)
        self.assertEqual(fm["name"], "sample-skill")
        self.assertEqual(fm["description"], "First line of description second line folded cleanly.")
        self.assertTrue(fm["disable-model-invocation"])
        self.assertFalse(fm["user-invocable"])
        self.assertEqual(fm["tags"], ["one", "two"])

    def test_detect_agent(self) -> None:
        self.assertEqual(discover_env.detect_agent(env={"ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:9999"})["agent"], "antigravity")
        self.assertEqual(discover_env.detect_agent(env={"CODEX_THREAD_ID": "abc"})["agent"], "codex")
        self.assertEqual(discover_env.detect_agent(env={"CLAUDECODE": "1"})["agent"], "claude_code")
        self.assertEqual(discover_env.detect_agent("agy")["agent"], "antigravity-cli")
        self.assertEqual(discover_env.detect_agent(env={})["agent"], "unknown")

    def test_discover_skills_auto_manual_and_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "repo"
            sub = repo / "packages" / "app"
            (repo / ".git").mkdir(parents=True)
            sub.mkdir(parents=True)

            # Shared library referenced by ~/.gemini/config/skills.json
            lib = root / "shared-skills"
            for name, body in [
                ("auto-skill", "---\nname: auto-skill\ndescription: Auto triggered skill\n---\n"),
                ("grill-me", "---\nname: grill-me\ndescription: Manual grill skill\ndisable-model-invocation: true\n---\n"),
                ("ignored-skill", "---\nname: ignored-skill\ndescription: Should be excluded\n---\n"),
                ("guide", "---\nname: guide\ndescription: Self skill\n---\n"),
                ("hidden-agent-only", "---\nname: hidden-agent-only\ndescription: Agent only\nuser-invocable: false\n---\n"),
            ]:
                sdir = lib / name
                sdir.mkdir(parents=True)
                (sdir / "SKILL.md").write_text(body, encoding="utf-8")

            gemini_cfg = home / ".gemini" / "config"
            gemini_cfg.mkdir(parents=True)
            (gemini_cfg / "skills.json").write_text(
                json.dumps({
                    "entries": [{"path": str(lib)}],
                    "exclude": ["ignored-skill"],
                }),
                encoding="utf-8",
            )

            # Workspace override for auto-skill near cwd
            ws_override = sub / ".agents" / "skills" / "auto-skill"
            ws_override.mkdir(parents=True)
            (ws_override / "SKILL.md").write_text(
                "---\nname: auto-skill\ndescription: Workspace override\n---\n",
                encoding="utf-8",
            )

            # Disabled plugin should not be loaded
            disabled_plugin = gemini_cfg / "plugins" / "off-plugin"
            (disabled_plugin / "skills" / "off-skill").mkdir(parents=True)
            (disabled_plugin / "plugin.json").write_text(json.dumps({"disabled": True}), encoding="utf-8")
            (disabled_plugin / "skills" / "off-skill" / "SKILL.md").write_text(
                "---\nname: off-skill\ndescription: Disabled\n---\n",
                encoding="utf-8",
            )

            res = discover_env.discover_skills("antigravity", sub, home)
            by_name = {s["name"]: s for s in res["skills"]}

            self.assertIn("auto-skill", by_name)
            self.assertEqual(by_name["auto-skill"]["scope"], "workspace")
            self.assertEqual(by_name["auto-skill"]["description"], "Workspace override")
            self.assertEqual(by_name["auto-skill"]["invocation_mode"], "auto")

            self.assertIn("grill-me", by_name)
            self.assertEqual(by_name["grill-me"]["invocation_mode"], "manual-only")
            self.assertEqual(by_name["grill-me"]["invocation_syntax"], "/grill-me")

            self.assertIn("hidden-agent-only", by_name)
            self.assertEqual(by_name["hidden-agent-only"]["invocation_mode"], "agent-only")

            self.assertTrue(by_name["guide"]["is_self"])
            self.assertNotIn("ignored-skill", by_name)
            self.assertNotIn("off-skill", by_name)
            self.assertEqual(res["counts"]["total"], 3)
            self.assertEqual(res["counts"]["manual_only"], 1)

    def test_discover_models_codex_and_profile_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            codex_dir = home / ".codex"
            codex_dir.mkdir(parents=True)
            (codex_dir / "auth.json").write_text('{"token": "secret"}', encoding="utf-8")
            (codex_dir / "config.toml").write_text(
                'model = "gpt-6.1-terra"\nmodel_reasoning_effort = "high"\n',
                encoding="utf-8",
            )
            (codex_dir / "models_cache.json").write_text(
                json.dumps({
                    "models": [
                        {
                            "slug": "gpt-6.1-terra",
                            "display_name": "GPT-6.1-Terra",
                            "default_reasoning_level": "medium",
                            "visibility": "list",
                            "supported_reasoning_levels": [
                                {"effort": "low"},
                                {"effort": "medium"},
                                {"effort": "high"},
                                {"effort": "xhigh"},
                            ],
                        },
                        {
                            "slug": "hidden-test",
                            "display_name": "Hidden",
                            "visibility": "hide",
                            "supported_reasoning_levels": [{"effort": "low"}],
                        },
                    ]
                }),
                encoding="utf-8",
            )

            codex_res = discover_env.discover_models("codex", home)
            self.assertEqual(codex_res["coverage"], "complete")
            self.assertEqual(codex_res["active"]["model"], "gpt-6.1-terra")
            self.assertEqual(len(codex_res["models"]), 1)
            self.assertEqual(codex_res["models"][0]["reasoning_levels"], ["low", "medium", "high", "xhigh"])

            # Antigravity without profile must not invent models
            agy_empty = discover_env.discover_models("antigravity", home)
            self.assertEqual(agy_empty["coverage"], "profile_required")
            self.assertEqual(agy_empty["models"], [])

            # Creating profile unlocks complete coverage
            profile_path = discover_env.write_starter_profile(home)
            self.assertTrue(profile_path.is_file())
            agy_with_profile = discover_env.discover_models("antigravity", home)
            self.assertEqual(agy_with_profile["coverage"], "profile_required")
            self.assertTrue(agy_with_profile["profile_is_template"])
            data = json.loads(profile_path.read_text(encoding="utf-8"))
            data["is_template"] = False
            profile_path.write_text(json.dumps(data), encoding="utf-8")
            confirmed = discover_env.discover_models("antigravity", home)
            self.assertEqual(confirmed["coverage"], "complete")
            self.assertEqual(confirmed["models"][0]["id"], "gemini-4-hydrogen")

    def test_discover_models_antigravity_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cli_dir = home / ".gemini" / "antigravity-cli"
            cli_dir.mkdir(parents=True)
            (cli_dir / "settings.json").write_text(
                json.dumps({
                    "model": "custom-1",
                    "customModelsConfig": {
                        "customModels": {
                            "custom-1": {
                                "modelName": "gemini-api://gemini-4-neon",
                                "label": "Custom · gemini-4-neon",
                            }
                        }
                    },
                }),
                encoding="utf-8",
            )
            res = discover_env.discover_models("antigravity-cli", home)
            self.assertEqual(res["coverage"], "partial")
            self.assertEqual(res["active"]["model"], "custom-1")
            self.assertEqual(res["models"][0]["display_name"], "Custom · gemini-4-neon")

    def test_protected_files_never_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            p.write_text('{"secret": "nope"}', encoding="utf-8")
            warnings: list[str] = []
            self.assertIsNone(discover_env._safe_read_text(p, warnings))
            self.assertTrue(any("Skipped protected file" in w for w in warnings))

    def test_frontmatter_multiline_unquoted_and_bom_line_cap(self) -> None:
        raw = "\ufeff---\r\nname: multi\r\ndescription: first line\r\n  second line\r\n  nested_key: nope\r\n---\r\nbody"
        fm = discover_env.parse_frontmatter(raw)
        self.assertEqual(fm["name"], "multi")
        self.assertEqual(fm["description"], "first line second line")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "SKILL.md"
            long_fm = "---\nname: deep\n" + "".join(f"# comment {i}\n" for i in range(210)) + "description: found\n---\nbody\n"
            p.write_text(long_fm, encoding="utf-8")
            warnings: list[str] = []
            text = discover_env._safe_read_text(p, warnings, max_lines=200, warn_frontmatter=True)
            self.assertIsNotNone(text)
            self.assertTrue(any("exceeds 200 lines" in w for w in warnings))
            self.assertEqual(discover_env.parse_frontmatter(text or "")["description"], "found")

    def test_codex_system_and_gemini_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cwd = Path(tmp) / "repo"
            (cwd / ".git").mkdir(parents=True)
            codex_sys = home / ".codex" / "skills" / ".system" / "sys-tool"
            codex_sys.mkdir(parents=True)
            (codex_sys / "SKILL.md").write_text("---\nname: sys-tool\ndescription: Codex builtin\n---\n", encoding="utf-8")

            gem_ext = home / ".gemini" / "extensions" / "my-ext" / "skills" / "ext-skill"
            gem_ext.mkdir(parents=True)
            (gem_ext / "SKILL.md").write_text("---\nname: ext-skill\ndescription: Gemini ext\n---\n", encoding="utf-8")

            c_res = discover_env.discover_skills("codex", cwd, home)
            c_map = {s["name"]: s for s in c_res["skills"]}
            self.assertIn("sys-tool", c_map)
            self.assertEqual(c_map["sys-tool"]["scope"], "builtin")

            g_res = discover_env.discover_skills("gemini_cli", cwd, home)
            g_map = {s["name"]: s for s in g_res["skills"]}
            self.assertIn("ext-skill", g_map)
            self.assertEqual(g_map["ext-skill"]["scope"], "global_plugin")

    def test_skills_json_include_only_intersection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "repo"
            (repo / ".git").mkdir(parents=True)
            pool = root / "pool"
            for name in ("a", "b", "c"):
                d = pool / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: skill {name}\n---\n", encoding="utf-8")
            child_cfg = root / "child.json"
            child_cfg.write_text(json.dumps({"entries": [{"path": str(pool), "include_only": ["a", "b"]}]}), encoding="utf-8")
            parent_dir = repo / ".agents"
            parent_dir.mkdir(parents=True)
            (parent_dir / "skills.json").write_text(
                json.dumps({"inherits": [{"path": str(child_cfg), "include_only": ["b", "c"]}]}),
                encoding="utf-8",
            )
            res = discover_env.discover_skills("antigravity", repo, home)
            names = [s["name"] for s in res["skills"]]
            self.assertEqual(names, ["b"])

    def test_stdout_utf8_under_cp1252(self) -> None:
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            sdir = repo / ".agents" / "skills" / "cjk-skill"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text("---\nname: cjk-skill\ndescription: 中文描述 🚀\n---\n", encoding="utf-8")
            env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
            proc = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve().parent.parent / "scripts" / "discover_env.py"),
                 "--home", str(home), "--cwd", str(repo), "--agent", "all", "--skills", "--json"],
                capture_output=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
            data = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(data["skills"]["skills"][0]["description"], "中文描述 🚀")

    def test_discover_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# Repo Guide\nAlways run tests before merging.\n", encoding="utf-8")
            (root / "package.json").write_text(
                json.dumps({"name": "demo-app", "scripts": {"test": "jest", "lint": "eslint ."}}),
                encoding="utf-8",
            )
            (root / "Makefile").write_text("build:\n\techo building\n", encoding="utf-8")
            (root / ".env").write_text("SECRET_TOKEN=should_not_appear\n", encoding="utf-8")
            ctx = discover_env.discover_context(root)
            self.assertEqual(ctx["root"], str(root.resolve()))
            self.assertEqual(ctx["guide_docs"][0]["headings"], ["Repo Guide"])
            self.assertIn("Always run tests", ctx["guide_docs"][0]["summary"])
            all_cmds = [c["command"] for m in ctx["manifests"] for c in m["commands"]]
            self.assertIn("npm run test", all_cmds)
            self.assertIn("npm run lint", all_cmds)
            self.assertIn("make build", all_cmds)
            self.assertNotIn(".env", ctx["top_level"]["files"])
            self.assertNotIn("should_not_appear", json.dumps(ctx))
            self.assertFalse(ctx["git"]["available"])

    def test_compact_and_task_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            for i in range(10):
                d = repo / ".agents" / "skills" / f"skill-{i}"
                d.mkdir(parents=True)
                extra = " oauth race condition token refresh" if i < 9 else " unrelated gardening"
                (d / "SKILL.md").write_text(
                    f"---\nname: skill-{i}\ndescription: {'x' * 150}{extra}\n---\n",
                    encoding="utf-8",
                )
            self_dir = repo / ".agents" / "skills" / "guide"
            self_dir.mkdir(parents=True)
            (self_dir / "SKILL.md").write_text("---\nname: guide\ndescription: self\n---\n", encoding="utf-8")

            skills_data = discover_env.discover_skills("antigravity", repo, home)
            discover_env.rank_skills_for_task(skills_data, "fix oauth race condition")
            ranked = [s for s in skills_data["skills"] if "relevance_rank" in s]
            self.assertEqual(len(ranked), 8)
            self.assertEqual([s["relevance_rank"] for s in sorted(ranked, key=lambda x: x["relevance_rank"])], list(range(1, 9)))

            full_payload = {"agent_detection": {"agent": "antigravity", "detected_by": "explicit"}, "skills": skills_data}
            comp = discover_env.compact_payload(full_payload, has_task=True)
            comp_skills = comp["skills"]["skills"]
            self.assertEqual(len(comp_skills), 10)  # self filtered, none of the 10 dropped
            self.assertTrue(all(s.get("path") for s in comp_skills))
            self.assertLess(
                len(json.dumps(comp, ensure_ascii=False, separators=(",", ":"))),
                len(json.dumps(full_payload, indent=2, ensure_ascii=False)),
            )

    def test_default_contract_key_sets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            skills_res = discover_env.discover_skills("unknown", repo, home)
            self.assertTrue({"agent", "counts", "skills", "warnings"}.issubset(skills_res.keys()))
            models_res = discover_env.discover_models("unknown", home)
            self.assertTrue({"agent", "coverage", "active", "profile_path", "profile_exists", "models", "warnings"}.issubset(models_res.keys()))

    def test_shadowed_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            ws = repo / ".agents" / "skills" / "dup"
            gl = home / ".agents" / "skills" / "dup"
            ws.mkdir(parents=True)
            gl.mkdir(parents=True)
            (ws / "SKILL.md").write_text("---\nname: dup\ndescription: workspace\n---\n", encoding="utf-8")
            (gl / "SKILL.md").write_text("---\nname: dup\ndescription: global\n---\n", encoding="utf-8")
            res = discover_env.discover_skills("antigravity", repo, home)
            self.assertEqual(len(res["shadowed"]), 1)
            self.assertEqual(res["shadowed"][0]["name"], "dup")
            self.assertEqual(res["shadowed"][0]["shadowed_by"], str(ws / "SKILL.md"))


if __name__ == "__main__":
    unittest.main()
