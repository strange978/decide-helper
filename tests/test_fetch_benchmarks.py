import json
import sys
import tempfile
import unittest
import urllib.error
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
                        categories=["text"],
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

    def test_query_match_priority_no_hijack(self) -> None:
        cache = {
            "artificial_analysis": {
                "models": [
                    {"name": "GPT-4o", "slug": "gpt-4o", "evaluations": {"coding": 90.0}},
                    {"name": "GPT-4o mini", "slug": "gpt-4o-mini", "evaluations": {"coding": 70.0}},
                    {"name": "Claude Opus 4.5", "slug": "claude-opus-4-5", "evaluations": {"coding": 85.0}},
                ]
            },
            "lmarena": {
                "leaderboards": {
                    "code": [
                        {"rank": 1, "model": "gpt-4o", "score": 1490},
                        {"rank": 5, "model": "gpt-4o-mini", "score": 1410},
                    ]
                }
            },
        }
        res = fetch_benchmarks.query_cache(cache, queries=["gpt-4o-mini", "claude-opus-4-6"], task_domain="coding")
        m_mini = res["matches"]["gpt-4o-mini"]
        self.assertEqual(m_mini["aa_primary"][0]["model"]["slug"], "gpt-4o-mini")
        self.assertEqual(m_mini["aa_primary"][0]["match_type"], "exact")
        self.assertEqual(m_mini["lmarena_secondary"]["code"][0]["model"], "gpt-4o-mini")
        self.assertEqual(res["matches"]["claude-opus-4-6"]["aa_primary"][0]["match_type"], "family_hint")

    def test_lmarena_best_category_by_hit_quality(self) -> None:
        cache = {
            "artificial_analysis": {"models": []},
            "lmarena": {
                "leaderboards": {
                    "code": [{"rank": 1, "model": "claude-opus-4-6-high", "score": 1500}],
                    "text": [
                        {"rank": 1, "model": "claude-opus-4-6-a", "score": 1510},
                        {"rank": 2, "model": "claude-opus-4-6-b", "score": 1505},
                        {"rank": 3, "model": "claude-opus-4-6-c", "score": 1500},
                        {"rank": 4, "model": "claude-opus-4-6", "score": 1495},
                    ],
                }
            },
        }
        res = fetch_benchmarks.query_cache(cache, queries=["claude-opus-4-6"], task_domain="coding")
        m = res["matches"]["claude-opus-4-6"]
        self.assertEqual(m["lmarena_best_category"], "text")
        self.assertEqual(m["lmarena_secondary"]["text"][0]["model"], "claude-opus-4-6")
        self.assertEqual(m["lmarena_secondary"]["text"][0]["match_type"], "exact")

    def test_mirror_breaker_and_concurrency(self) -> None:
        mirror_calls: list[str] = []

        def fake_get(url: str, headers=None, timeout=15):
            if "wulong.dev" in url:
                mirror_calls.append(url)
                raise urllib.error.URLError("connection refused")
            if "raw.githubusercontent.com" in url:
                raise urllib.error.URLError("down")
            if "huggingface.co" in url:
                return {"rows": [{"row": {"rank": 1, "model_name": "m1", "rating": 1500}}]}
            raise AssertionError(url)

        with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_get):
            res = fetch_benchmarks.fetch_lmarena(["text", "code", "vision", "search"], timeout=2.0)
        self.assertTrue(res["circuit_open"])
        self.assertEqual(len(mirror_calls), len(set(mirror_calls)))
        self.assertEqual(res["status"], "ok")
        self.assertIn("code", res["leaderboards"])

    def test_per_category_freshness_incremental(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cache_file = home / ".agents" / "guide" / "leaderboard-cache.json"
            cache_file.parent.mkdir(parents=True)
            now_iso = datetime.now(timezone.utc).isoformat()
            cache_file.write_text(
                json.dumps({
                    "fetched_at": now_iso,
                    "artificial_analysis": {"fetched_at": now_iso, "models": [{"name": "A", "evaluations": {"coding": 80}}]},
                    "lmarena": {
                        "fetched_at": now_iso,
                        "category_fetched_at": {"code": now_iso},
                        "leaderboards": {"code": [{"rank": 1, "model": "A", "score": 1500}]},
                    },
                }),
                encoding="utf-8",
            )
            fetched_urls: list[str] = []

            def fake_get(url: str, headers=None, timeout=15):
                fetched_urls.append(url)
                if "huggingface.co" in url and "config=agent" in url:
                    return {"rows": [{"row": {"rank": 1, "model_name": "AgentM", "rating": 1510}}]}
                raise urllib.error.HTTPError(url, 404, "not found", {}, None)

            with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_get):
                res = fetch_benchmarks.run_fetch(home=home, categories=["code", "agent"], task_domain="agentic")
            self.assertIn("code", res["sources"]["lmarena"]["skipped_categories"])
            self.assertIn("agent", res["sources"]["lmarena"]["refreshed_categories"])
            self.assertFalse(any("name=code" in u for u in fetched_urls))

    def test_per_category_negative_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            calls: list[str] = []

            def fail_get(url: str, headers=None, timeout=15):
                calls.append(url)
                raise urllib.error.URLError("offline")

            with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fail_get):
                fetch_benchmarks.run_fetch(home=home, categories=["agent"], task_domain="agentic")
                first_count = len(calls)
                self.assertGreater(first_count, 0)
                # Second call within 1h should suppress retrying 'agent'
                res2 = fetch_benchmarks.run_fetch(home=home, categories=["agent"], task_domain="agentic")
                self.assertEqual(len(calls), first_count)
                self.assertIn("agent", res2["sources"]["lmarena"]["skipped_categories"])

    def test_timeout_plumbed(self) -> None:
        seen_timeouts: list[float] = []

        def fake_get(url: str, headers=None, timeout=15):
            seen_timeouts.append(timeout)
            return {"models": [{"rank": 1, "model": "M", "score": 1500}]}

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(fetch_benchmarks, "_http_get_json", side_effect=fake_get):
                fetch_benchmarks.run_fetch(home=Path(tmp), categories=["code"], task_domain="coding", timeout=3.5)
        self.assertTrue(seen_timeouts)
        self.assertTrue(all(t == 3.5 for t in seen_timeouts))

    def test_recommend_models_effort_matrix(self) -> None:
        cache = {
            "artificial_analysis": {"models": [{"name": "M1", "slug": "m1", "evaluations": {"coding": 85.0}}]},
            "lmarena": {"leaderboards": {}},
        }
        expected = {
            ("low", "balanced"): "low", ("low", "quality"): "medium", ("low", "fast"): "low",
            ("medium", "balanced"): "medium", ("medium", "quality"): "high", ("medium", "fast"): "low",
            ("high", "balanced"): "high", ("high", "quality"): "xhigh", ("high", "fast"): "medium",
            ("frontier", "balanced"): "xhigh", ("frontier", "quality"): "max", ("frontier", "fast"): "high",
        }
        full_levels = ["low", "medium", "high", "xhigh", "max"]
        for (comp, pref), target in expected.items():
            rec = fetch_benchmarks.recommend_models(
                cache,
                candidates=[{"id": "m1", "display_name": "M1", "reasoning_levels": full_levels}],
                task_domain="coding",
                preference=pref,
                complexity=comp,
            )
            self.assertEqual(rec["primary"]["reasoning_effort"], target, (comp, pref))
            self.assertEqual(rec["primary"]["effort_source"], "clamped")

        # Clamp edge cases: default-only, missing tier, unknown tier
        self.assertEqual(fetch_benchmarks._clamp_effort("high", ["default"], True), (None, "single_default"))
        self.assertEqual(fetch_benchmarks._clamp_effort("xhigh", ["low", "medium", "high"], True), ("high", "clamped"))
        self.assertEqual(fetch_benchmarks._clamp_effort("low", ["high", "max"], True), ("high", "clamped"))
        self.assertEqual(fetch_benchmarks._clamp_effort("high", ["turbo"], True), (None, "unknown_levels"))

    def test_recommend_models_ordering(self) -> None:
        cache = {
            "artificial_analysis": {
                "models": [
                    {"name": "SlowSmart", "slug": "slow-smart", "evaluations": {"coding": 90.0}, "performance_v3": {"median_output_tokens_per_second": 40.0, "median_time_to_first_token_seconds": 1.2}},
                    {"name": "FastGood", "slug": "fast-good", "evaluations": {"coding": 82.0}, "performance_v3": {"median_output_tokens_per_second": 180.0, "median_time_to_first_token_seconds": 0.3}},
                    {"name": "FastWeak", "slug": "fast-weak", "evaluations": {"coding": 50.0}, "performance_v3": {"median_output_tokens_per_second": 400.0, "median_time_to_first_token_seconds": 0.1}},
                ]
            },
            "lmarena": {"leaderboards": {}},
        }
        cands = [
            {"id": "slow-smart", "display_name": "SlowSmart", "reasoning_levels": ["low", "medium", "high"]},
            {"id": "fast-good", "display_name": "FastGood", "reasoning_levels": ["low", "medium", "high"]},
            {"id": "fast-weak", "display_name": "FastWeak", "reasoning_levels": ["low", "medium", "high"]},
        ]
        # high/balanced -> capability primary -> SlowSmart
        r_high = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="balanced", complexity="high")
        self.assertEqual(r_high["primary"]["id"], "slow-smart")
        # medium/balanced -> speed primary above floor (90*0.88=79.2) -> FastGood beats SlowSmart, FastWeak disqualified
        r_med = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="balanced", complexity="medium")
        self.assertEqual(r_med["primary"]["id"], "fast-good")
        # medium/quality -> capability primary -> SlowSmart
        r_qual = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="quality", complexity="medium")
        self.assertEqual(r_qual["primary"]["id"], "slow-smart")

    def test_recommend_models_near_tie(self) -> None:
        cache = {
            "artificial_analysis": {
                "models": [
                    {"name": "ModelA", "slug": "model-a", "evaluations": {"coding": 90.0}, "performance_v3": {"median_output_tokens_per_second": 80.0}},
                    {"name": "ModelB", "slug": "model-b", "evaluations": {"coding": 89.5}, "performance_v3": {"median_output_tokens_per_second": 70.0}},
                ]
            },
            "lmarena": {
                "leaderboards": {
                    "code": [
                        {"rank": 1, "model": "ModelB", "score": 1520.0},
                        {"rank": 4, "model": "ModelA", "score": 1490.0},
                    ]
                }
            },
        }
        cands = [
            {"id": "model-a", "display_name": "ModelA", "reasoning_levels": ["medium", "high"]},
            {"id": "model-b", "display_name": "ModelB", "reasoning_levels": ["medium", "high"]},
        ]
        r_cap = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="balanced", complexity="high")
        self.assertEqual(r_cap["primary"]["id"], "model-b")
        self.assertEqual(r_cap["arbitrated_by"], "lmarena_near_tie")

        r_spd = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="balanced", complexity="medium")
        self.assertIsNone(r_spd["arbitrated_by"])
        self.assertTrue(any("skipped (speed-primary ordering)" in line for line in r_spd["audit_trail"]))

    def test_recommend_models_divergence_and_runner_up(self) -> None:
        cache = {
            "artificial_analysis": {
                "models": [
                    {"name": "Alpha", "slug": "alpha", "evaluations": {"coding": 95.0}},
                    {"name": "Beta", "slug": "beta", "evaluations": {"coding": 82.0}},
                ]
            },
            "lmarena": {
                "leaderboards": {
                    "code": [
                        {"rank": 1, "model": "Beta", "score": 1530.0},
                        {"rank": 6, "model": "Alpha", "score": 1490.0},
                    ]
                }
            },
        }
        cands = [
            {"id": "alpha", "display_name": "Alpha", "reasoning_levels": ["high", "xhigh"]},
            {"id": "beta", "display_name": "Beta", "reasoning_levels": ["low", "medium"]},
        ]
        rec = fetch_benchmarks.recommend_models(cache, candidates=cands, task_domain="coding", preference="balanced", complexity="high")
        self.assertEqual(rec["primary"]["id"], "alpha")
        self.assertEqual(rec["runner_up"]["id"], "beta")
        self.assertEqual(rec["runner_up"]["reasoning_effort"], "medium")
        self.assertIsNotNone(rec["divergence_note"])
        self.assertIn("AA remains primary", rec["divergence_note"])

    def test_recommend_models_basis_fallbacks(self) -> None:
        lm_only_cache = {
            "artificial_analysis": {"models": []},
            "lmarena": {"leaderboards": {"code": [{"rank": 2, "model": "OnlyLM", "score": 1480.0}]}},
        }
        rec_lm = fetch_benchmarks.recommend_models(
            lm_only_cache,
            candidates=[{"id": "only-lm", "display_name": "OnlyLM", "reasoning_levels": ["medium"]}],
            task_domain="coding",
        )
        self.assertEqual(rec_lm["basis"], "lmarena_only")
        self.assertEqual(rec_lm["primary"]["id"], "only-lm")

        rec_none = fetch_benchmarks.recommend_models(
            {"artificial_analysis": {"models": []}, "lmarena": {"leaderboards": {}}},
            candidates=[{"id": "ghost", "display_name": "Ghost", "reasoning_levels": ["medium"]}],
            task_domain="coding",
        )
        self.assertEqual(rec_none["basis"], "none")
        self.assertIsNone(rec_none["primary"])
        self.assertEqual(rec_none["unranked_candidates"][0]["id"], "ghost")

    def test_candidates_json_shapes_and_invalid(self) -> None:
        shape1 = json.dumps([{"id": "m1"}])
        shape2 = json.dumps({"models": [{"id": "m1"}]})
        shape3 = json.dumps({"agent_detection": {"agent": "codex"}, "models": {"models": [{"id": "m1"}]}})
        for raw in (shape1, shape2, shape3):
            self.assertEqual(fetch_benchmarks._parse_candidates_json(raw)[0]["id"], "m1")

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not valid json", encoding="utf-8")
            rc = fetch_benchmarks.main(["--cache-only", "--candidates-json", str(bad), "--cache-file", str(Path(tmp) / "c.json")])
            self.assertEqual(rc, 2)

    def test_compact_projection_and_default_contract(self) -> None:
        # 150 models x 25 evaluations x 5 queries -> compact <= 5,000 bytes
        models = [
            {
                "id": f"m-{i}",
                "name": f"Model {i}",
                "slug": f"model-{i}",
                "creator": "Lab",
                "evaluations": {f"eval_{j}": float(50 + (i + j) % 45) for j in range(24)} | {"coding": float(50 + i % 45), "artificial_analysis_intelligence_index": float(55 + i % 40)},
                "pricing": {"price_1m_blended_3_to_1": 5.0},
                "performance_v3": {"median_output_tokens_per_second": 100.0, "median_time_to_first_token_seconds": 0.4},
            }
            for i in range(150)
        ]
        cache = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "artificial_analysis": {"fetched_at": datetime.now(timezone.utc).isoformat(), "models": models},
            "lmarena": {"fetched_at": datetime.now(timezone.utc).isoformat(), "leaderboards": {"code": [{"rank": i + 1, "model": f"Model {i}", "score": 1500 - i} for i in range(20)]}},
        }
        queries = [f"model-{i}" for i in range(5)]
        full_res = fetch_benchmarks.query_cache(cache, queries=queries, task_domain="coding")
        # Default contract key set
        self.assertTrue({
            "primary_source", "secondary_source", "task_domain", "aa_primary_metric",
            "aa_metric_match", "lmarena_matched_category", "lmarena_category_match", "matches",
        }.issubset(full_res.keys()))

        compact_res = fetch_benchmarks.compact_benchmark_results(full_res)
        compact_bytes = len(json.dumps(compact_res, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(compact_bytes, 5000)
        self.assertEqual(compact_res["aa_available_evaluation_key_count"], 26)

        # --compact --explain preserves aa_available_evaluation_keys warning when empty
        with tempfile.TemporaryDirectory() as tmp:
            cpath = Path(tmp) / "empty.json"
            cpath.write_text(json.dumps({"artificial_analysis": {"models": []}, "lmarena": {"leaderboards": {}}}), encoding="utf-8")
            import io
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = fetch_benchmarks.main(["--cache-only", "--cache-file", str(cpath), "--compact", "--explain", "--json"])
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertTrue(any("no Artificial Analysis evaluation keys" in line for line in out["explanation"]))
            self.assertEqual(out["results"]["aa_available_evaluation_key_count"], 0)


if __name__ == "__main__":
    unittest.main()
