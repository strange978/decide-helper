import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fetch_benchmarks  # noqa: E402


class TestFetchBenchmarks(unittest.TestCase):
    def test_fetch_live_cache_and_query_matching(self) -> None:
        def fake_http_get(url: str, headers=None, timeout=15):  # type: ignore[no-untyped-def]
            if "artificialanalysis.ai" in url:
                self.assertEqual(headers.get("x-api-key"), "test-key")
                return {
                    "tier": "free",
                    "intelligence_index_version": 5,
                    "pagination": {"has_more": False},
                    "data": [
                        {
                            "id": "g4h",
                            "name": "Gemini 4 Hydrogen",
                            "slug": "gemini-4-hydrogen",
                            "release_date": "2026-10-01",
                            "model_creator": {"name": "Google"},
                            "evaluations": {"artificial_analysis_intelligence_index": 82.4, "coding": 79.1},
                            "pricing": {"price_1m_input_tokens": 0.5},
                            "performance_v3": {"median_output_tokens_per_second": 145.0},
                        }
                    ],
                }
            if "api.wulong.dev" in url:
                return {
                    "meta": {"leaderboard": "code"},
                    "models": [
                        {
                            "rank": 1,
                            "model": "gemini-4-hydrogen",
                            "vendor": "Google",
                            "score": 1485.2,
                            "ci": 8.1,
                            "votes": 4200,
                        }
                    ],
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with mock.patch.dict("os.environ", {"ARTIFICIAL_ANALYSIS_API_KEY": "test-key"}):
                with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_http_get):
                    res = fetch_benchmarks.run_fetch(
                        home=home,
                        refresh=True,
                        task_domain="coding",
                        categories=["code"],
                        queries=["apikeyfan/gemini-4-hydrogen", "unknown-model-xyz"],
                    )

            self.assertEqual(res["cache_state"], "fresh")
            self.assertEqual(res["sources"]["artificial_analysis"]["status"], "ok")
            self.assertEqual(res["sources"]["lmarena"]["status"], "ok")
            self.assertEqual(res["results"]["primary_source"], "artificial_analysis")
            self.assertEqual(res["results"]["secondary_source"], "lmarena")
            self.assertEqual(res["results"]["aa_primary_metric"], "coding")
            self.assertEqual(res["results"]["aa_metric_match"], "exact")
            self.assertEqual(res["results"]["lmarena_matched_category"], "code")
            self.assertEqual(res["results"]["lmarena_category_match"], "exact")

            hits = res["results"]["matches"]
            h = hits["apikeyfan/gemini-4-hydrogen"]
            self.assertFalse(h["unranked_in_aa"])
            self.assertFalse(h["unranked_in_lmarena"])
            self.assertEqual(h["aa_primary"][0]["match_type"], "exact")
            self.assertEqual(h["aa_primary"][0]["primary_score"], 79.1)
            self.assertEqual(h["lmarena_secondary"]["code"][0]["rank"], 1)
            self.assertEqual(h["lmarena_best_category"], "code")
            self.assertEqual(h["lmarena_category_match"], "exact")

            unk = hits["unknown-model-xyz"]
            self.assertTrue(unk["unranked_in_aa"])
            self.assertTrue(unk["unranked_in_lmarena"])

    def test_aa_deprecated_coding_closest_fallback_and_ordering(self) -> None:
        cache = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {
                "status": "ok",
                "models": [
                    {
                        "name": "Model Generalist",
                        "slug": "model-generalist",
                        "evaluations": {
                            "artificial_analysis_coding_index": None,
                            "artificial_analysis_engineering_index": 40.0,
                            "artificial_analysis_intelligence_index": 70.0,
                        },
                        "performance": {"median_output_tokens_per_second": 50.0},
                    },
                    {
                        "name": "Model Engineer",
                        "slug": "model-engineer",
                        "evaluations": {
                            "artificial_analysis_coding_index": None,
                            "artificial_analysis_engineering_index": 65.0,
                            "artificial_analysis_intelligence_index": 62.0,
                        },
                        "performance": {"median_output_tokens_per_second": 80.0},
                    },
                ],
            },
            "lmarena": {
                "status": "ok",
                "leaderboards": {
                    "code": [{"rank": 1, "model": "model-engineer", "score": 1480.0}],
                    "text": [{"rank": 1, "model": "model-generalist", "score": 1490.0}],
                },
            },
        }
        res = fetch_benchmarks.query_cache(cache, task_domain="coding")
        self.assertEqual(res["aa_primary_metric"], "artificial_analysis_engineering_index")
        self.assertEqual(res["aa_metric_match"], "closest_fallback")
        self.assertEqual(res["aa_top"][0]["slug"], "model-engineer")
        self.assertEqual(res["lmarena_matched_category"], "code")
        self.assertEqual(res["lmarena_category_match"], "exact")

    def test_lmarena_domain_fallback_chain(self) -> None:
        cache_no_agent = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {"models": []},
            "lmarena": {
                "leaderboards": {
                    "code": [{"rank": 1, "model": "coder-x", "score": 1450.0}],
                    "text": [{"rank": 1, "model": "chat-y", "score": 1470.0}],
                }
            },
        }
        res_fallback = fetch_benchmarks.query_cache(cache_no_agent, task_domain="agentic")
        self.assertEqual(res_fallback["lmarena_matched_category"], "code")
        self.assertEqual(res_fallback["lmarena_category_match"], "closest_fallback")

        cache_with_agent = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {"models": []},
            "lmarena": {
                "leaderboards": {
                    "agent": [{"rank": 1, "model": "agent-z", "score": 0.78}],
                    "code": [{"rank": 1, "model": "coder-x", "score": 1450.0}],
                }
            },
        }
        res_exact = fetch_benchmarks.query_cache(cache_with_agent, task_domain="agentic")
        self.assertEqual(res_exact["lmarena_matched_category"], "agent")
        self.assertEqual(res_exact["lmarena_category_match"], "exact")
        self.assertEqual(res_exact["lmarena_secondary_top"][0]["model"], "agent-z")

    def test_stale_cache_fallback_when_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cache_file = home / ".agents" / "decide-helper" / "leaderboard-cache.json"
            old_ts = (datetime.now(timezone.utc) - timedelta(hours=100)).isoformat()
            fetch_benchmarks.save_cache(
                cache_file,
                {
                    "fetched_at": old_ts,
                    "artificial_analysis": {
                        "status": "ok",
                        "models": [{"name": "Claude Opus 4.6", "slug": "claude-opus-4-6", "evaluations": {"artificial_analysis_intelligence_index": 85.0}}],
                    },
                    "lmarena": {
                        "status": "ok",
                        "leaderboards": {"text": [{"rank": 1, "model": "claude-opus-4-6", "score": 1490.0}]},
                    },
                },
            )

            with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=OSError("offline")):
                res = fetch_benchmarks.run_fetch(home=home, ttl_hours=24, task_domain="reasoning", queries=["Claude Opus 4.6"])
                self.assertEqual(res["cache_state"], "stale_fallback")
                self.assertGreater(res["age_hours"], 99)
                self.assertFalse(res["results"]["matches"]["Claude Opus 4.6"]["unranked_in_lmarena"])

                cache_only_res = fetch_benchmarks.run_fetch(home=home, cache_only=True, ttl_hours=24, task_domain="reasoning")
                self.assertEqual(cache_only_res["cache_state"], "stale")
                self.assertEqual(len(cache_only_res["results"]["aa_top"]), 1)

    def test_lmarena_hf_fallback_by_requested_category(self) -> None:
        def fake_hf_only(url: str, headers=None, timeout=15):  # type: ignore[no-untyped-def]
            if "datasets-server.huggingface.co" in url and "config=agent" in url:
                return {
                    "rows": [
                        {
                            "row": {
                                "rank": 1,
                                "model_name": "agent-pro",
                                "organization": "TestOrg",
                                "score": 0.81,
                                "session_count": 1200,
                            }
                        }
                    ]
                }
            if "datasets-server.huggingface.co" in url and "config=webdev" in url:
                return {
                    "rows": [
                        {
                            "row": {
                                "rank": 1,
                                "model_name": "gpt-6.1-terra",
                                "organization": "OpenAI",
                                "rating": 1502.5,
                                "vote_count": 3000,
                                "category": "webdev",
                            }
                        }
                    ]
                }
            raise fetch_benchmarks.urllib.error.URLError("mirror down")

        with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_hf_only):
            lm = fetch_benchmarks.fetch_lmarena(["agent", "code"])
            self.assertEqual(lm["status"], "ok")
            self.assertEqual(lm["leaderboards"]["agent"][0]["model"], "agent-pro")
            self.assertEqual(lm["leaderboards"]["code"][0]["model"], "gpt-6.1-terra")


if __name__ == "__main__":
    unittest.main()
