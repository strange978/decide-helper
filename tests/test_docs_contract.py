"""Documentation, contract, and offline CLI smoke tests (T3)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestDocsContract(unittest.TestCase):
    def test_skill_references_exist(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\(((?:references|scripts)/[^)]+)\)", text)
        self.assertTrue(links, "Expected at least one reference/script link in SKILL.md")
        for rel in links:
            self.assertTrue((ROOT / rel).is_file(), f"Broken link in SKILL.md: {rel}")

    def test_skill_invariants_present(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        required_phrases = [
            "artificial_analysis_coding_index",
            "artificial_analysis_agentic_index",
            "Cloudflare",
            "In-place execution rule",
            "Decision & Handoff Report",
            "Native Execution",
            "profile_is_template",
            "--all --context --compact --task",
            "--agent all",
            "[auto]",
            "[manual-only]",
            "[agent-only]",
            "aa_metric_origin",
            "no publicly available API",
            "workspace_context",
            "Stage 1",
        ]
        for phrase in required_phrases:
            self.assertIn(phrase, text, f"Missing required invariant in SKILL.md: {phrase}")

    def test_skill_size_cap(self) -> None:
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(text), 7000, f"SKILL.md is {len(text)} chars (cap: 7000)")

    def test_cli_smoke_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            commands = [
                [
                    sys.executable, "-B", str(ROOT / "scripts" / "discover_env.py"),
                    "--agent", "all", "--skills", "--compact", "--json",
                    "--home", tmp, "--cwd", str(ROOT),
                ],
                [
                    sys.executable, "-B", str(ROOT / "scripts" / "fetch_benchmarks.py"),
                    "--cache-only", "--compact", "--explain", "--json",
                    "--cache-file", str(Path(tmp) / "cache.json"),
                ],
                [
                    sys.executable, "-B", str(ROOT / "scripts" / "fetch_benchmarks.py"),
                    "--cache-only", "--complexity", "high", "--preference", "balanced",
                    "--query", "m", "--json",
                    "--cache-file", str(Path(tmp) / "cache.json"),
                ],
            ]
            for cmd in commands:
                proc = subprocess.run(cmd, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
                parsed = json.loads(proc.stdout.decode("utf-8"))
                self.assertIsInstance(parsed, dict)

    def test_help_lists_new_flags(self) -> None:
        d_proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "discover_env.py"), "--help"],
            capture_output=True, text=True,
        )
        self.assertEqual(d_proc.returncode, 0)
        for flag in ("--context", "--compact", "--task"):
            self.assertIn(flag, d_proc.stdout)

        f_proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "fetch_benchmarks.py"), "--help"],
            capture_output=True, text=True,
        )
        self.assertEqual(f_proc.returncode, 0)
        for flag in ("--compact", "--candidates-json", "--preference", "--complexity", "--timeout"):
            self.assertIn(flag, f_proc.stdout)


if __name__ == "__main__":
    unittest.main()
