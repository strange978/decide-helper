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
                ("decide-helper", "---\nname: decide-helper\ndescription: Self skill\n---\n"),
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

            self.assertTrue(by_name["decide-helper"]["is_self"])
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
            self.assertEqual(agy_with_profile["coverage"], "complete")
            self.assertEqual(agy_with_profile["models"][0]["id"], "gemini-4-hydrogen")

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


if __name__ == "__main__":
    unittest.main()
