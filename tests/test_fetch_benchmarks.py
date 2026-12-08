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
            cache_file = home / ".agents" / "guide" / "leaderboard-cache.json"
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

    def test_aa_free_endpoint_fallback_on_403(self) -> None:
        """A Free-tier key must fall back to /models/free instead of failing."""
        seen: list[str] = []

        def fake_http_get(url: str, headers=None, timeout=15):  # type: ignore[no-untyped-def]
            seen.append(url)
            if url.startswith(fetch_benchmarks.AA_MODELS_URL + "?"):
                raise fetch_benchmarks.urllib.error.HTTPError(
                    url, 403, "Forbidden", {}, None  # type: ignore[arg-type]
                )
            if url.startswith(fetch_benchmarks.AA_MODELS_FREE_URL):
                return {
                    "tier": "free",
                    "intelligence_index_version": 5,
                    "intelligence_index_evaluations": ["terminal_bench_4", "frontiercode_aa_2"],
                    "pagination": {"has_more": False},
                    "data": [
                        {
                            "id": "m1",
                            "name": "Free Model",
                            "slug": "free-model",
                            "model_creator": {"name": "Vendor"},
                            "evaluations": {
                                "artificial_analysis_intelligence_index": 71.0,
                                "artificial_analysis_engineering_index": 55.0,
                                "artificial_analysis_coding_index": None,
                                "artificial_analysis_agentic_index": None,
                            },
                            "performance": {"median_output_tokens_per_second": None},
                            "performance_v3": {"median_output_tokens_per_second": 120.0},
                        }
                    ],
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_http_get):
            res = fetch_benchmarks.fetch_artificial_analysis(api_key="free-key")

        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["endpoint"], fetch_benchmarks.AA_MODELS_FREE_URL)
        self.assertEqual(res["tier"], "free")
        self.assertEqual(res["intelligence_index_version"], 5)
        self.assertEqual(res["intelligence_index_evaluations"], ["terminal_bench_4", "frontiercode_aa_2"])
        self.assertEqual(len(res["models"]), 1)
        # The 403 attempt must be recorded so the agent can disclose the tier fallback.
        self.assertTrue(any(a.get("http_status") == 403 for a in res["endpoint_attempts"]))
        # Both performance blocks are preserved for forward compatibility.
        model = res["models"][0]
        self.assertEqual(model["performance_v3"]["median_output_tokens_per_second"], 120.0)
        self.assertEqual(model["performance"]["median_output_tokens_per_second"], None)

    def test_aa_retired_metrics_are_never_selected(self) -> None:
        """coding_index / agentic_index are permanently null and must be ignored."""
        cache = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {
                "models": [
                    {
                        "name": "Retired Only",
                        "slug": "retired-only",
                        "evaluations": {
                            "artificial_analysis_coding_index": None,
                            "artificial_analysis_agentic_index": None,
                            "artificial_analysis_intelligence_index": 60.0,
                        },
                    }
                ]
            },
            "lmarena": {"leaderboards": {}},
        }
        # Even if a stale cache carries a numeric value under a retired key,
        # it must not be treated as a usable metric.
        cache["artificial_analysis"]["models"][0]["evaluations"]["artificial_analysis_coding_index"] = 99.0
        res = fetch_benchmarks.query_cache(cache, task_domain="coding")
        self.assertNotEqual(res["aa_primary_metric"], "artificial_analysis_coding_index")
        self.assertNotIn(res["aa_primary_metric"], fetch_benchmarks.RETIRED_AA_METRICS)
        self.assertIn("artificial_analysis_coding_index", res["aa_retired_metrics"])
        self.assertIn("artificial_analysis_agentic_index", res["aa_retired_metrics"])
        # Retired keys must never appear as available evaluation keys.
        self.assertNotIn("artificial_analysis_coding_index", res["aa_available_evaluation_keys"])

    def test_aa_discovered_component_metric_for_coding(self) -> None:
        """A real v5 coding component beats the generic composite index."""
        cache = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {
                "models": [
                    {
                        "name": "Coder A",
                        "slug": "coder-a",
                        "evaluations": {
                            "artificial_analysis_engineering_index": 40.0,
                            "artificial_analysis_intelligence_index": 70.0,
                            "frontiercode_aa_2": 88.0,
                        },
                    },
                    {
                        "name": "Coder B",
                        "slug": "coder-b",
                        "evaluations": {
                            "artificial_analysis_engineering_index": 65.0,
                            "artificial_analysis_intelligence_index": 62.0,
                            "frontiercode_aa_2": 51.0,
                        },
                    },
                ]
            },
            "lmarena": {"leaderboards": {"code": [{"rank": 1, "model": "coder-a", "score": 1480.0}]}},
        }
        res = fetch_benchmarks.query_cache(cache, task_domain="coding")
        self.assertEqual(res["aa_primary_metric"], "frontiercode_aa_2")
        # Contract value stays within the published enum.
        self.assertEqual(res["aa_metric_match"], "closest_fallback")
        self.assertEqual(res["aa_metric_origin"], "discovered_component")
        # Ranking must follow the discovered component, not the engineering index.
        self.assertEqual(res["aa_top"][0]["slug"], "coder-a")

    def test_performance_v3_preferred_over_legacy(self) -> None:
        """performance_v3 wins; legacy performance is the fallback while it lasts."""
        model_both = {
            "evaluations": {"artificial_analysis_intelligence_index": 50.0},
            "performance": {"median_output_tokens_per_second": 100.0},
            "performance_v3": {"median_output_tokens_per_second": 250.0},
        }
        model_legacy_only = {
            "evaluations": {"artificial_analysis_intelligence_index": 50.0},
            "performance": {"median_output_tokens_per_second": 90.0},
            "performance_v3": {},
        }
        self.assertEqual(
            fetch_benchmarks._get_aa_metric_value(model_both, "performance.median_output_tokens_per_second"),
            250.0,
        )
        self.assertEqual(
            fetch_benchmarks._get_aa_metric_value(model_legacy_only, "performance.median_output_tokens_per_second"),
            90.0,
        )
        # A null legacy field must not shadow a live v3 value.
        model_null_legacy = {
            "evaluations": {},
            "performance": {"median_output_tokens_per_second": None},
            "performance_v3": {"median_output_tokens_per_second": 180.0},
        }
        self.assertEqual(
            fetch_benchmarks._get_aa_metric_value(model_null_legacy, "performance.median_output_tokens_per_second"),
            180.0,
        )
        # Alias probing: an unknown v3 spelling must still resolve, not be dropped.
        model_alias = {
            "evaluations": {},
            "performance": {},
            "performance_v3": {"output_tokens_per_second": 77.0},
        }
        self.assertEqual(
            fetch_benchmarks._get_aa_metric_value(model_alias, "performance.median_output_tokens_per_second"),
            77.0,
        )
        # The real keys present are echoed back rather than hardcoded.
        keys = fetch_benchmarks._discovered_performance_keys([model_both, model_alias])
        self.assertIn("median_output_tokens_per_second", keys["performance_v3"])
        self.assertIn("output_tokens_per_second", keys["performance_v3"])

    def test_per_source_ttl_refreshes_only_expired_source(self) -> None:
        """An expired AA block refreshes without re-fetching a fresh LMArena block."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cache_file = home / ".agents" / "guide" / "leaderboard-cache.json"
            now = datetime.now(timezone.utc)
            fetch_benchmarks.save_cache(
                cache_file,
                {
                    "fetched_at": (now - timedelta(hours=100)).isoformat(),
                    "artificial_analysis": {
                        "status": "ok",
                        "fetched_at": (now - timedelta(hours=100)).isoformat(),
                        "models": [{"name": "Old AA", "slug": "old-aa", "evaluations": {"artificial_analysis_intelligence_index": 40.0}}],
                    },
                    "lmarena": {
                        "status": "ok",
                        "fetched_at": (now - timedelta(hours=1)).isoformat(),
                        "leaderboards": {"text": [{"rank": 1, "model": "Fresh LM", "score": 1490.0}]},
                    },
                },
            )

            calls: list[str] = []

            def fake_http_get(url: str, headers=None, timeout=15):  # type: ignore[no-untyped-def]
                calls.append(url)
                if "artificialanalysis.ai" in url:
                    return {
                        "tier": "free",
                        "intelligence_index_version": 5,
                        "pagination": {"has_more": False},
                        "data": [
                            {
                                "id": "new",
                                "name": "New AA",
                                "slug": "new-aa",
                                "evaluations": {"artificial_analysis_intelligence_index": 90.0},
                                "performance_v3": {"median_output_tokens_per_second": 200.0},
                            }
                        ],
                    }
                raise AssertionError(f"LMArena must not be re-fetched, got: {url}")

            with mock.patch.dict("os.environ", {"ARTIFICIAL_ANALYSIS_API_KEY": "k"}):
                with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_http_get):
                    res = fetch_benchmarks.run_fetch(
                        home=home,
                        ttl_hours=24,
                        task_domain="reasoning",
                    )

            self.assertTrue(any("artificialanalysis.ai" in u for u in calls))
            self.assertFalse(any("wulong.dev" in u or "huggingface" in u for u in calls))
            self.assertEqual(res["sources"]["artificial_analysis"]["status"], "ok")
            self.assertTrue(res["sources"]["artificial_analysis"]["refreshed"])
            # Fresh LMArena block is served from cache.
            self.assertEqual(res["sources"]["lmarena"]["status"], "cache_hit")
            self.assertIn("lmarena", res["source_freshness"])
            self.assertIsNotNone(res["source_freshness"]["lmarena"]["age_hours"])

            # Refreshed AA data replaced the stale block; LMArena data survived.
            saved = json.loads(cache_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["artificial_analysis"]["models"][0]["name"], "New AA")
            self.assertEqual(saved["lmarena"]["leaderboards"]["text"][0]["model"], "Fresh LM")
            self.assertIn("fetched_at", saved["artificial_analysis"])
            self.assertIn("fetched_at", saved["lmarena"])

    def test_infer_task_domain_from_description(self) -> None:
        coding = fetch_benchmarks.infer_task_domain("refactor the auth module and fix the bug in the API endpoint")
        self.assertEqual(coding["task_domain"], "coding")
        self.assertIn(coding["confidence"], ("high", "medium", "low"))
        self.assertTrue(coding["matched_keywords"]["coding"])

        frontend = fetch_benchmarks.infer_task_domain("调整前端页面组件的 CSS 布局")
        self.assertEqual(frontend["task_domain"], "frontend")

        media = fetch_benchmarks.infer_task_domain("generate a video with text-to-video model")
        self.assertEqual(media["task_domain"], "media")

        # No signal must not invent a domain.
        unknown = fetch_benchmarks.infer_task_domain("zzz qqq")
        self.assertEqual(unknown["task_domain"], "reasoning")
        self.assertEqual(unknown["confidence"], "low")

    def test_explain_chain_documents_fallbacks(self) -> None:
        cache = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {
                "models": [
                    {
                        "name": "Only Generic",
                        "slug": "only-generic",
                        "evaluations": {
                            "artificial_analysis_coding_index": None,
                            "artificial_analysis_engineering_index": 40.0,
                            "artificial_analysis_intelligence_index": 70.0,
                        },
                    }
                ]
            },
            "lmarena": {"leaderboards": {"text": [{"rank": 1, "model": "only-generic", "score": 1490.0}]}},
        }
        result = {
            "cache_state": "stale",
            "results": fetch_benchmarks.query_cache(cache, task_domain="coding"),
            "sources": {"artificial_analysis": {"status": "ok"}, "lmarena": {"status": "ok"}},
            "source_freshness": {
                "artificial_analysis": {"age_hours": 100.0, "ttl_hours": 24.0},
                "lmarena": {"age_hours": 2.0, "ttl_hours": 48.0},
            },
        }
        inference = fetch_benchmarks.infer_task_domain("fix the bug in this code")
        lines = fetch_benchmarks.build_explanation(result, inference)
        joined = "\n".join(lines)

        self.assertIn("artificial_analysis_engineering_index", joined)
        self.assertIn("closest_fallback", joined)
        # Retired metrics and the stale-cache warning must both be disclosed.
        self.assertIn("artificial_analysis_coding_index", joined)
        self.assertIn("retired", joined)
        self.assertIn("stale", joined)
        # AA-primary / LMArena-secondary ordering must be stated.
        self.assertIn("LMArena (secondary)", joined)

    def test_explain_discloses_row_category_mismatch(self) -> None:
        """Rows labelled with another board name must be surfaced, not assumed."""
        result = {
            "cache_state": "fresh",
            "results": {
                "task_domain": "coding",
                "aa_primary_metric": "artificial_analysis_engineering_index",
                "aa_metric_match": "closest_fallback",
                "aa_metric_origin": "generic_fallback",
                "lmarena_matched_category": "text",
                "lmarena_category_match": "closest_fallback",
                "lmarena_secondary_top": [{"rank": 1, "model": "m", "score": 1500.0, "category": "overall"}],
                "aa_available_evaluation_keys": ["artificial_analysis_engineering_index"],
                "aa_retired_metrics": [],
            },
            "sources": {"artificial_analysis": {"status": "ok"}, "lmarena": {"status": "ok"}},
            "source_freshness": {},
        }
        joined = "\n".join(fetch_benchmarks.build_explanation(result, None))
        self.assertIn("overall", joined)
        self.assertIn("verify the board", joined)


if __name__ == "__main__":
    unittest.main()
