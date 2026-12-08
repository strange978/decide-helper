#!/usr/bin/env python3
"""Fetch and cache Artificial Analysis and LMArena leaderboard data.

Ranks Artificial Analysis as the primary evidence source and LMArena as the
secondary cross-check, aligning categories to the user's task domain.
Zero third-party dependencies (Python 3.10+ stdlib only).
Never attempts to bypass Cloudflare or anti-bot gates.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


AA_BASE_URL = "https://artificialanalysis.ai/api/v2/language/models"
# The bare `/models` route is Pro+/Commercial only; Free keys receive HTTP 403.
# `/models/free` accepts any valid key and returns the public subset of fields.
AA_MODELS_URL = AA_BASE_URL
AA_MODELS_FREE_URL = f"{AA_BASE_URL}/free"
LMARENA_MIRROR_URL = "https://api.wulong.dev/arena-ai-leaderboards/v1/leaderboard"
LMARENA_GITHUB_RAW_URL = "https://raw.githubusercontent.com/oolong-tea-2026/arena-ai-leaderboards/main/data/latest.json"
LMARENA_HF_ROWS_URL = "https://datasets-server.huggingface.co/rows?dataset=lmarena-ai%2Fleaderboard-dataset&split=latest&offset=0&length=100"

# Categories published by api.wulong.dev (note "code", not "coding")
MIRROR_CATEGORIES = frozenset({
    "text",
    "code",
    "vision",
    "document",
    "search",
    "text-to-image",
    "image-edit",
    "text-to-video",
    "image-to-video",
    "video-edit",
})
DEFAULT_CATEGORIES = ["text", "code", "vision", "document", "search"]
DEFAULT_TTL_HOURS = 48.0

# Mapping from canonical LMArena category slug to Hugging Face dataset config
HF_CATEGORY_CONFIG_MAP: dict[str, str] = {
    "code": "webdev",
    "coding": "webdev",
    "webdev": "webdev",
    "agent": "agent",
    "text": "text",
    "vision": "vision",
    "search": "search",
    "document": "document",
    "text-to-image": "text_to_image",
    "image-edit": "image_edit",
    "text-to-video": "text_to_video",
    "image-to-video": "image_to_video",
    "video-edit": "video_edit",
}

# Ordered preference chains per task domain: Artificial Analysis first, LMArena second.
#
# `aa_metrics` is the full ordered probe chain. Metrics listed in
# `aa_generic_metrics` are broad composite indices; when the walk reaches one of
# them it first tries dynamic component discovery (real evaluation keys present
# in the payload, e.g. Intelligence Index v5 coding components) before accepting
# the generic index. Retired metrics are never listed here.
# `aa_component_keywords` drives that dynamic discovery.
TASK_DOMAIN_PROFILES: dict[str, dict[str, Any]] = {
    "coding": {
        "aa_metrics": [
            "coding",
            "livecodebench",
            "scicode",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"coding", "livecodebench", "scicode"},
        "aa_generic_metrics": frozenset({
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        }),
        "aa_component_keywords": ("code", "coding", "terminal", "frontiercode", "swe", "livecodebench"),
        "lmarena_categories": ["code", "webdev", "text"],
        "lmarena_exact_categories": {"code", "webdev"},
    },
    "agentic": {
        "aa_metrics": [
            "terminal_bench",
            "agentic",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"terminal_bench", "agentic"},
        "aa_generic_metrics": frozenset({
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        }),
        "aa_component_keywords": ("agent", "terminal", "automation", "briefcase", "tool"),
        "lmarena_categories": ["agent", "code", "webdev", "text"],
        "lmarena_exact_categories": {"agent"},
    },
    "reasoning": {
        "aa_metrics": [
            "artificial_analysis_intelligence_index",
            "gpqa",
            "hle",
            "artificial_analysis_engineering_index",
        ],
        "aa_exact_metrics": {"artificial_analysis_intelligence_index", "gpqa", "hle"},
        "aa_generic_metrics": frozenset({"artificial_analysis_engineering_index"}),
        "aa_component_keywords": ("reason", "hle", "gpqa", "omniscience", "critpt"),
        "lmarena_categories": ["text", "code"],
        "lmarena_exact_categories": {"text"},
    },
    "frontend": {
        "aa_metrics": [
            "coding",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"coding"},
        "aa_generic_metrics": frozenset({
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        }),
        "aa_component_keywords": ("code", "coding", "frontend", "ui", "vision", "terminal", "frontiercode"),
        "lmarena_categories": ["webdev", "vision", "code", "text"],
        "lmarena_exact_categories": {"webdev", "vision"},
    },
    "research": {
        "aa_metrics": [
            "artificial_analysis_intelligence_index",
            "long_context",
            "hle",
        ],
        "aa_exact_metrics": {"artificial_analysis_intelligence_index", "long_context", "hle"},
        "aa_generic_metrics": frozenset(),
        "aa_component_keywords": ("context", "search", "knowledge", "omniscience", "hle"),
        "lmarena_categories": ["search", "document", "text"],
        "lmarena_exact_categories": {"search", "document"},
    },
    "math": {
        "aa_metrics": [
            "artificial_analysis_math_index",
            "math",
            "aime",
            "gpqa",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"artificial_analysis_math_index", "math", "aime", "gpqa"},
        "aa_generic_metrics": frozenset({
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        }),
        "aa_component_keywords": ("math", "aime", "gpqa", "science", "critpt"),
        "lmarena_categories": ["text", "code"],
        "lmarena_exact_categories": {"text"},
    },
    "domain_pro": {
        "aa_metrics": [
            "artificial_analysis_finance_and_accounting_index",
            "artificial_analysis_legal_index",
            "artificial_analysis_healthcare_and_medical_index",
            "artificial_analysis_strategy_and_ops_index",
            "artificial_analysis_economics_index",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {
            "artificial_analysis_finance_and_accounting_index",
            "artificial_analysis_legal_index",
            "artificial_analysis_healthcare_and_medical_index",
            "artificial_analysis_strategy_and_ops_index",
            "artificial_analysis_economics_index",
        },
        "aa_generic_metrics": frozenset({
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        }),
        "aa_component_keywords": (),
        "lmarena_categories": ["text"],
        "lmarena_exact_categories": {"text"},
    },
    "writing": {
        "aa_metrics": [
            "ifbench",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"ifbench", "artificial_analysis_intelligence_index"},
        "aa_generic_metrics": frozenset(),
        "aa_component_keywords": ("instruct", "ifbench", "writing", "faithful"),
        "lmarena_categories": ["text"],
        "lmarena_exact_categories": {"text"},
    },
    "quick_edit": {
        "aa_metrics": [
            "performance.median_output_tokens_per_second",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"performance.median_output_tokens_per_second"},
        "aa_generic_metrics": frozenset({"artificial_analysis_intelligence_index"}),
        "aa_component_keywords": (),
        "lmarena_categories": ["text", "code"],
        "lmarena_exact_categories": {"text", "code"},
    },
    "media": {
        "aa_metrics": ["artificial_analysis_intelligence_index"],
        "aa_exact_metrics": set(),
        "aa_generic_metrics": frozenset({"artificial_analysis_intelligence_index"}),
        "aa_component_keywords": (),
        "lmarena_categories": ["text-to-image", "image-edit", "text-to-video", "image-to-video", "video-edit", "vision", "text"],
        "lmarena_exact_categories": {"text-to-image", "image-edit", "text-to-video", "image-to-video", "video-edit", "vision"},
    },
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_name(name: str) -> str:
    cleaned = name.lower().strip()
    cleaned = re.sub(r"^(apikeyfan/|apikey-fan\s*[·:]\s*|gemini-api://)", "", cleaned)
    cleaned = re.sub(r"[-_.\s:/]+", "", cleaned)
    return cleaned


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> Any:
    req_headers = {"User-Agent": "guide/1.0", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read().decode(charset, errors="replace")
        return json.loads(raw)


def _aa_model_record(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one AA model row, preserving raw blocks for forward compatibility."""
    perf_v3 = row.get("performance_v3")
    perf_legacy = row.get("performance")
    creator = row.get("model_creator")
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "slug": row.get("slug"),
        "release_date": row.get("release_date"),
        "creator": creator.get("name") if isinstance(creator, dict) else creator,
        "evaluations": row.get("evaluations") or {},
        "pricing": row.get("pricing") or {},
        # Legacy `performance` returns null for every field from 2026-12-10;
        # `performance_v3` is the live source. Both are kept and merged on read.
        "performance": perf_legacy if isinstance(perf_legacy, dict) else {},
        "performance_v3": perf_v3 if isinstance(perf_v3, dict) else {},
    }


def _fetch_aa_endpoint(url: str, key: str, max_pages: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch every page of one AA models endpoint."""
    models: list[dict[str, Any]] = []
    meta: dict[str, Any] = {"tier": "unknown", "intelligence_index_version": None, "index_evaluations": None}

    for page in range(1, max_pages + 1):
        payload = _http_get_json(f"{url}?page={page}", headers={"x-api-key": key})
        if not isinstance(payload, dict):
            break
        meta["tier"] = str(payload.get("tier") or meta["tier"])
        if payload.get("intelligence_index_version") is not None:
            meta["intelligence_index_version"] = payload.get("intelligence_index_version")
        if payload.get("intelligence_index_evaluations") is not None:
            meta["index_evaluations"] = payload.get("intelligence_index_evaluations")
        for row in payload.get("data") or []:
            if isinstance(row, dict):
                models.append(_aa_model_record(row))
        pagination = payload.get("pagination") or {}
        if not pagination.get("has_more"):
            break
    return models, meta


def fetch_artificial_analysis(
    api_key: str | None = None,
    max_pages: int = 5,
    endpoint: str = "auto",
) -> dict[str, Any]:
    """Fetch Artificial Analysis language models using a tier-aware endpoint chain.

    `endpoint="auto"` probes the full `/language/models` route first and falls back
    to `/language/models/free` when the key lacks the Pro+ tier (HTTP 401/403),
    so Free-tier keys still get live AA data instead of a hard failure.
    """
    key = api_key if api_key is not None else os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY", "").strip()
    if not key:
        return {
            "status": "skipped_no_api_key",
            "endpoint": None,
            "models": [],
            "error": "ARTIFICIAL_ANALYSIS_API_KEY not set; use search_web or AA MCP as fallback.",
        }

    if endpoint == "free":
        chain = [AA_MODELS_FREE_URL]
    elif endpoint == "full":
        chain = [AA_MODELS_URL]
    else:
        chain = [AA_MODELS_URL, AA_MODELS_FREE_URL]

    attempts: list[dict[str, Any]] = []
    for url in chain:
        try:
            models, meta = _fetch_aa_endpoint(url, key, max_pages)
            if not models:
                attempts.append({"endpoint": url, "error": "no models returned"})
                continue
            return {
                "status": "ok",
                "endpoint": url,
                "endpoint_attempts": attempts,
                "tier": meta["tier"],
                "intelligence_index_version": meta["intelligence_index_version"],
                "intelligence_index_evaluations": meta["index_evaluations"],
                "models": models,
                "error": None,
            }
        except urllib.error.HTTPError as exc:
            attempts.append({"endpoint": url, "http_status": exc.code, "error": str(exc)})
            # Only an auth/tier rejection means "try the next endpoint".
            if exc.code not in (401, 403):
                break
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            attempts.append({"endpoint": url, "error": str(exc)})
            break

    return {
        "status": "error",
        "endpoint": None,
        "endpoint_attempts": attempts,
        "models": [],
        "error": "; ".join(f"{a['endpoint']}: {a.get('error')}" for a in attempts) or "AA fetch failed",
    }



def _fetch_hf_category(cat: str) -> list[dict[str, Any]]:
    """Fetch a single LMArena category from Hugging Face datasets-server."""
    hf_cfg = HF_CATEGORY_CONFIG_MAP.get(cat, cat)
    hf_url = f"{LMARENA_HF_ROWS_URL}&config={urllib.parse.quote(hf_cfg)}"
    hf_payload = _http_get_json(hf_url)
    rows_wrap = hf_payload.get("rows") if isinstance(hf_payload, dict) else None
    if not isinstance(rows_wrap, list):
        return []
    hf_rows: list[dict[str, Any]] = []
    for item in rows_wrap:
        row = item.get("row") if isinstance(item, dict) else None
        if isinstance(row, dict) and row.get("model_name"):
            hf_rows.append({
                "rank": row.get("rank"),
                "model": row.get("model_name"),
                "vendor": row.get("organization"),
                "score": row.get("rating") if row.get("rating") is not None else row.get("score"),
                "votes": row.get("vote_count") if row.get("vote_count") is not None else row.get("session_count"),
                "category": row.get("category") or cat,
            })
    return hf_rows


def fetch_lmarena(categories: list[str] | None = None) -> dict[str, Any]:
    """Fetch LMArena rankings from mirror, GitHub raw snapshot, and HF datasets-server."""
    cats = list(dict.fromkeys(categories or DEFAULT_CATEGORIES))
    leaderboards: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}

    for cat in cats:
        if cat not in MIRROR_CATEGORIES:
            continue
        url = f"{LMARENA_MIRROR_URL}?name={urllib.parse.quote(cat)}"
        try:
            payload = _http_get_json(url)
            if isinstance(payload, dict) and isinstance(payload.get("models"), list):
                leaderboards[cat] = [
                    {
                        "rank": m.get("rank"),
                        "model": m.get("model"),
                        "vendor": m.get("vendor"),
                        "score": m.get("score"),
                        "ci": m.get("ci"),
                        "votes": m.get("votes"),
                    }
                    for m in payload["models"]
                    if isinstance(m, dict) and m.get("model")
                ]
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            errors[cat] = str(exc)

    # Fallback to GitHub raw aggregate JSON if primary mirror returned nothing
    if not leaderboards:
        try:
            raw_payload = _http_get_json(LMARENA_GITHUB_RAW_URL)
            if isinstance(raw_payload, dict):
                container = raw_payload.get("leaderboards", raw_payload)
                if isinstance(container, dict):
                    for cat, val in container.items():
                        rows = val.get("models") if isinstance(val, dict) else val
                        if isinstance(rows, list):
                            leaderboards[cat] = rows
                            errors.pop(cat, None)
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            errors["github_fallback"] = str(exc)

    # Third fallback (or HF-only configs like agent/webdev): Hugging Face datasets-server
    missing_cats = [c for c in cats if c not in leaderboards]
    for cat in missing_cats:
        try:
            hf_rows = _fetch_hf_category(cat)
            if hf_rows:
                leaderboards[cat] = hf_rows
                errors.pop(cat, None)
                errors.pop("github_fallback", None)
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            errors[f"hf:{cat}"] = str(exc)

    status = "ok" if leaderboards else "error"
    if leaderboards and errors:
        status = "partial"
    return {
        "status": status,
        "leaderboards": leaderboards,
        "errors": errors,
    }


def _cache_path(home: Path, override: Path | None) -> Path:
    if override is not None:
        return override
    return home / ".agents" / "guide" / "leaderboard-cache.json"


def load_cache(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def save_cache(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _cache_age_hours(cache: dict[str, Any], now: datetime | None = None) -> float | None:
    ts = cache.get("fetched_at")
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        ref = now or _utcnow()
        return round(max(0.0, (ref - dt).total_seconds() / 3600.0), 2)
    except ValueError:
        return None


def _source_block(cache: dict[str, Any] | None, source: str) -> dict[str, Any]:
    """Return one source's cache block, tolerating legacy single-timestamp caches."""
    if not isinstance(cache, dict):
        return {}
    block = cache.get(source)
    return block if isinstance(block, dict) else {}


def _source_fetched_at(cache: dict[str, Any] | None, source: str) -> str | None:
    """Per-source timestamp, falling back to the legacy top-level `fetched_at`."""
    block = _source_block(cache, source)
    ts = block.get("fetched_at")
    if isinstance(ts, str):
        return ts
    top = cache.get("fetched_at") if isinstance(cache, dict) else None
    return top if isinstance(top, str) else None


def _source_age_hours(cache: dict[str, Any] | None, source: str, now: datetime | None = None) -> float | None:
    ts = _source_fetched_at(cache, source)
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        ref = now or _utcnow()
        return round(max(0.0, (ref - dt).total_seconds() / 3600.0), 2)
    except ValueError:
        return None


def _source_is_fresh(
    cache: dict[str, Any] | None,
    source: str,
    ttl_hours: float,
    now: datetime | None = None,
) -> bool:
    age = _source_age_hours(cache, source, now)
    return age is not None and age <= ttl_hours


def _match_model_record(query_norm: str, candidate_name: str) -> str | None:
    cand_norm = _normalize_name(candidate_name)
    if not query_norm or not cand_norm:
        return None
    if query_norm == cand_norm:
        return "exact"
    if query_norm in cand_norm or cand_norm in query_norm:
        return "normalized"
    q_stem = re.sub(r"\d+.*$", "", query_norm)
    if len(q_stem) >= 6 and cand_norm.startswith(q_stem):
        return "family_hint"
    return None


# Artificial Analysis retired the Coding Index and the Agentic Index; both
# `artificial_analysis_coding_index` and `artificial_analysis_agentic_index`
# are documented as always null. Never treat them as a usable metric.
RETIRED_AA_METRICS = frozenset({
    "artificial_analysis_coding_index",
    "artificial_analysis_agentic_index",
})

# Performance metric aliases. `performance` returns null from 2026-12-10, so
# `performance_v3` is read first. AA does not publish a field-level schema for
# performance_v3, so several plausible key spellings are probed and the resolved
# key is echoed back in the payload instead of being hardcoded.
PERFORMANCE_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "median_output_tokens_per_second": (
        "median_output_tokens_per_second",
        "output_tokens_per_second",
        "end_to_end_output_tokens_per_second",
        "output_speed",
    ),
    "median_time_to_first_token_seconds": (
        "median_time_to_first_token_seconds",
        "time_to_first_token_seconds",
        "ttft_seconds",
    ),
    "median_time_to_first_answer_token_seconds": (
        "median_time_to_first_answer_token_seconds",
        "time_to_first_answer_token_seconds",
    ),
}


def _get_aa_metric_value(model: dict[str, Any], metric_key: str) -> float | None:
    if metric_key.startswith("performance."):
        subkey = metric_key.split(".", 1)[1]
        aliases = PERFORMANCE_METRIC_ALIASES.get(subkey, (subkey,))
        # Prefer performance_v3; fall back to legacy performance while it still has data.
        for block_key in ("performance_v3", "performance"):
            block = model.get(block_key) or {}
            if not isinstance(block, dict):
                continue
            for alias in aliases:
                val = block.get(alias)
                if not isinstance(val, bool) and isinstance(val, (int, float)):
                    return float(val)
        return None
    if metric_key in RETIRED_AA_METRICS:
        return None
    val = (model.get("evaluations") or {}).get(metric_key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return float(val)


def _discovered_performance_keys(aa_models: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Echo the real performance_v3 / performance keys present in the cache.

    Lets the agent (and the user) see the actual field names instead of relying on
    a hardcoded guess, and surfaces silent schema drift.
    """
    keys: dict[str, set[str]] = {"performance_v3": set(), "performance": set()}
    for model in aa_models:
        for block_key in keys:
            block = model.get(block_key)
            if isinstance(block, dict):
                keys[block_key].update(k for k, v in block.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
    return {k: sorted(v) for k, v in keys.items()}


def _discovered_evaluation_keys(aa_models: list[dict[str, Any]]) -> list[str]:
    """List evaluation keys that actually carry a numeric score for some model."""
    keys: set[str] = set()
    for model in aa_models:
        evals = model.get("evaluations")
        if isinstance(evals, dict):
            keys.update(k for k, v in evals.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
    return sorted(k for k in keys if k not in RETIRED_AA_METRICS)



def _discover_aa_component_metric(aa_models: list[dict[str, Any]], keywords: tuple[str, ...]) -> str | None:
    """Find a real evaluation key matching the domain's component keywords.

    Artificial Analysis Intelligence Index v5 folds coding/agentic capability into
    named component evaluations. Their exact keys are not fixed by the API, so
    discover them from the payload rather than hardcoding a guess.
    """
    if not keywords or not aa_models:
        return None
    available = _discovered_evaluation_keys(aa_models)
    for keyword in keywords:
        for key in available:
            if keyword in key.lower():
                return key
    return None


def _select_aa_metric(
    aa_models: list[dict[str, Any]],
    profile: dict[str, Any],
) -> tuple[str | None, str, str]:
    """Select the highest-priority usable AA metric for the task domain.

    Returns `(metric_key, match_kind, origin)` where:
    - `match_kind` stays inside the published contract: `exact` | `closest_fallback` | `unranked`
    - `origin` explains how the metric was chosen:
      `declared` | `discovered_component` | `generic_fallback` | `none`
    """
    candidates = profile["aa_metrics"]
    exact_set = profile["aa_exact_metrics"]
    generic_set = profile.get("aa_generic_metrics") or frozenset()
    for metric in candidates:
        if metric in RETIRED_AA_METRICS:
            continue
        if any(_get_aa_metric_value(m, metric) is not None for m in aa_models):
            # Before settling on a broad composite index, try a real domain-specific
            # component evaluation discovered from the payload.
            if metric in generic_set:
                component = _discover_aa_component_metric(aa_models, profile.get("aa_component_keywords") or ())
                if component and component != metric:
                    return component, "closest_fallback", "discovered_component"
                return metric, ("exact" if metric in exact_set else "closest_fallback"), "generic_fallback"
            return metric, ("exact" if metric in exact_set else "closest_fallback"), "declared"
    return None, "unranked", "none"


def _select_lmarena_category(
    lm_boards: dict[str, list[dict[str, Any]]],
    profile: dict[str, Any],
    explicit_category: str | None = None,
) -> tuple[str | None, str]:
    """Pick the best matching non-empty LMArena category for the task domain."""
    ordered = list(profile["lmarena_categories"])
    if explicit_category and explicit_category not in ordered:
        ordered = [explicit_category] + ordered
    exact_set = profile["lmarena_exact_categories"]
    for cat in ordered:
        if lm_boards.get(cat):
            match_kind = "exact" if cat in exact_set else "closest_fallback"
            return cat, match_kind
    # Ultimate fallback if any other category exists in cache
    for cat, rows in lm_boards.items():
        if rows:
            return cat, "closest_fallback"
    return None, "unranked"


def _aa_sort_key(model: dict[str, Any], primary_metric: str | None) -> tuple[float, float, float]:
    primary_val = _get_aa_metric_value(model, primary_metric) if primary_metric else None
    intel_val = _get_aa_metric_value(model, "artificial_analysis_intelligence_index") or 0.0
    speed_val = _get_aa_metric_value(model, "performance.median_output_tokens_per_second") or 0.0
    return (
        primary_val if primary_val is not None else -1.0,
        intel_val,
        speed_val,
    )


def query_cache(
    cache: dict[str, Any],
    queries: list[str] | None = None,
    task_domain: str = "reasoning",
    category: str | None = None,
    top_n: int = 10,
) -> dict[str, Any]:
    """Return AA-primary, LMArena-secondary rankings aligned to the task domain."""
    profile = TASK_DOMAIN_PROFILES.get(task_domain, TASK_DOMAIN_PROFILES["reasoning"])
    aa_models = (cache.get("artificial_analysis") or {}).get("models") or []
    lm_boards = (cache.get("lmarena") or {}).get("leaderboards") or {}

    aa_metric, aa_match, aa_origin = _select_aa_metric(aa_models, profile)
    lm_cat, lm_match = _select_lmarena_category(lm_boards, profile, explicit_category=category)

    # Additive-only disclosure fields (published contract keys are unchanged).
    disclosures = {
        "aa_metric_origin": aa_origin,
        "aa_retired_metrics": sorted(RETIRED_AA_METRICS),
        "aa_intelligence_index_version": (cache.get("artificial_analysis") or {}).get("intelligence_index_version"),
        "aa_available_evaluation_keys": _discovered_evaluation_keys(aa_models),
        "aa_available_performance_keys": _discovered_performance_keys(aa_models),
    }

    if not queries:
        aa_top = sorted(aa_models, key=lambda m: _aa_sort_key(m, aa_metric), reverse=True)[:top_n]
        lm_top = (lm_boards.get(lm_cat) or [])[:top_n] if lm_cat else []
        return {
            "primary_source": "artificial_analysis",
            "secondary_source": "lmarena",
            "task_domain": task_domain,
            "aa_primary_metric": aa_metric,
            "aa_metric_match": aa_match,
            "aa_top": aa_top,
            "lmarena_matched_category": lm_cat,
            "lmarena_category_match": lm_match,
            "lmarena_secondary_top": lm_top,
            **disclosures,
        }

    ordered_cats = list(profile["lmarena_categories"])
    for extra in lm_boards.keys():
        if extra not in ordered_cats:
            ordered_cats.append(extra)

    matched: dict[str, dict[str, Any]] = {}
    for q in queries:
        q_norm = _normalize_name(q)
        aa_hits = []
        for m in aa_models:
            for field in (m.get("name") or "", m.get("slug") or ""):
                mtype = _match_model_record(q_norm, str(field))
                if mtype:
                    score = _get_aa_metric_value(m, aa_metric) if aa_metric else None
                    aa_hits.append({
                        "match_type": mtype,
                        "primary_metric": aa_metric,
                        "primary_score": score,
                        "model": m,
                    })
                    break
        aa_hits.sort(key=lambda h: _aa_sort_key(h["model"], aa_metric), reverse=True)

        lm_hits: dict[str, list[dict[str, Any]]] = {}
        best_lm_cat: str | None = None
        for cat in ordered_cats:
            hits_in_cat = []
            for row in lm_boards.get(cat, []):
                mtype = _match_model_record(q_norm, str(row.get("model") or ""))
                if mtype:
                    hits_in_cat.append({"match_type": mtype, **row})
            if hits_in_cat:
                lm_hits[cat] = hits_in_cat[:3]
                if best_lm_cat is None:
                    best_lm_cat = cat

        lm_hit_match = (
            ("exact" if best_lm_cat in profile["lmarena_exact_categories"] else "closest_fallback")
            if best_lm_cat
            else "unranked"
        )
        matched[q] = {
            "aa_primary": aa_hits[:3],
            "aa_primary_metric": aa_metric,
            "aa_metric_match": aa_match if aa_hits else "unranked",
            "lmarena_secondary": lm_hits,
            "lmarena_best_category": best_lm_cat,
            "lmarena_category_match": lm_hit_match,
            "unranked_in_aa": len(aa_hits) == 0,
            "unranked_in_lmarena": len(lm_hits) == 0,
        }

    return {
        "primary_source": "artificial_analysis",
        "secondary_source": "lmarena",
        "task_domain": task_domain,
        "aa_primary_metric": aa_metric,
        "aa_metric_match": aa_match,
        "lmarena_matched_category": lm_cat,
        "lmarena_category_match": lm_match,
        "matches": matched,
        **disclosures,
    }


def _resolve_fetch_categories(task_domain: str, explicit_category: str | None) -> list[str]:
    profile = TASK_DOMAIN_PROFILES.get(task_domain, TASK_DOMAIN_PROFILES["reasoning"])
    cats = list(profile["lmarena_categories"]) + list(DEFAULT_CATEGORIES)
    if explicit_category:
        cats = [explicit_category] + cats
    return list(dict.fromkeys(cats))


# Keyword signals for inferring a task domain from free-form text.
# English and Chinese cues are both supported; ties break by declaration order.
DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "coding": (
        "refactor", "bug", "debug", "implement", "function", "compile", "lint",
        "unit test", "api", "backend", "endpoint", "script", "code", "repository",
        "代码", "重构", "报错", "调试", "实现", "接口", "后端", "脚本", "单元测试",
    ),
    "agentic": (
        "multi-file", "agent", "tool use", "autonom", "workflow", "orchestrat",
        "long-horizon", "terminal", "自动化", "智能体", "多文件", "工具调用", "编排",
    ),
    "frontend": (
        "frontend", "front-end", "ui", "ux", "css", "react", "vue", "component",
        "layout", "webpage", "web page", "design system", "前端", "页面", "组件", "样式", "布局",
    ),
    "reasoning": (
        "architect", "design", "trade-off", "tradeoff", "plan", "strategy", "prove",
        "reasoning", "root cause", "架构", "设计", "权衡", "规划", "推理", "方案",
    ),
    "research": (
        "research", "investigate", "literature", "long context", "summarize docs",
        "survey", "compare sources", "调研", "研究", "文献", "长上下文", "检索", "综述",
    ),
    "math": (
        "math", "equation", "proof", "calculus", "statistics", "formal logic",
        "optimization", "数学", "公式", "证明", "统计", "逻辑", "求解",
    ),
    "domain_pro": (
        "finance", "legal", "contract", "medical", "clinical", "accounting",
        "compliance", "operations", "财务", "金融", "法务", "合同", "医疗", "合规", "运营",
    ),
    "writing": (
        "write doc", "documentation", "readme", "slide", "copywriting", "blog",
        "press release", "tone", "文档", "写作", "说明", "文案", "幻灯片", "润色",
    ),
    "quick_edit": (
        "rename", "typo", "format", "small change", "quick edit", "one-liner",
        "bump version", "改个名", "错别字", "格式化", "小改动", "简单修改",
    ),
    "media": (
        "image generation", "video generation", "text-to-image", "text-to-video",
        "image edit", "video edit", "picture", "插画", "生图", "图片生成", "视频生成", "剪辑",
    ),
}

# Multi-word cues are more specific than single tokens, so they score higher.
DOMAIN_KEYWORD_WEIGHTS: dict[str, int] = {
    "multi-file": 3, "long-horizon": 3, "text-to-image": 3, "text-to-video": 3,
    "image edit": 3, "video edit": 3, "root cause": 3, "trade-off": 3, "tradeoff": 3,
    "long context": 3, "design system": 3, "unit test": 3, "quick edit": 3,
    "small change": 3, "one-liner": 3, "write doc": 3, "formal logic": 3,
    "web page": 2, "image generation": 3, "video generation": 3, "tool use": 3,
    "compare sources": 3, "summarize docs": 3, "press release": 3, "bump version": 3,
}


def infer_task_domain(description: str) -> dict[str, Any]:
    """Infer a task domain from a free-form task description.

    Returns the winning domain plus the evidence, so the agent can show (or
    override) the inference instead of trusting a black box. Never fabricates a
    domain: an unmatched description falls back to `reasoning` with low confidence.
    """
    text = (description or "").lower()
    scores: dict[str, int] = {}
    hits: dict[str, list[str]] = {}
    for domain, keywords in DOMAIN_KEYWORDS.items():
        total = 0
        matched: list[str] = []
        for keyword in keywords:
            if keyword in text:
                total += DOMAIN_KEYWORD_WEIGHTS.get(keyword, 1)
                matched.append(keyword)
        if total:
            scores[domain] = total
            hits[domain] = matched

    if not scores:
        return {
            "task_domain": "reasoning",
            "confidence": "low",
            "reason": "no domain keyword matched; defaulting to reasoning",
            "scores": {},
            "matched_keywords": {},
        }

    order = list(DOMAIN_KEYWORDS)
    best = max(scores, key=lambda d: (scores[d], -order.index(d)))
    best_score = scores[best]
    others = sorted((d for d in scores if d != best), key=lambda d: -scores[d])
    second_score = scores[others[0]] if others else 0

    if best_score >= 3 and best_score >= second_score * 2:
        confidence = "high"
    elif best_score > second_score:
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "task_domain": best,
        "confidence": confidence,
        "reason": f"matched {len(hits[best])} keyword(s) for '{best}'; runner-up score {second_score}",
        "scores": scores,
        "matched_keywords": hits,
    }


def build_explanation(result: dict[str, Any], inference: dict[str, Any] | None = None) -> list[str]:
    """Build a human-readable reasoning chain for the selection.

    Explains which metric/category was chosen, why any fallback happened, and
    what data gaps remain. Never invents scores.
    """
    lines: list[str] = []
    res = result.get("results") or {}
    sources = result.get("sources") or {}
    freshness = result.get("source_freshness") or {}

    if inference:
        lines.append(
            f"1. Task domain '{res.get('task_domain')}' inferred from --task "
            f"(confidence={inference.get('confidence')}; {inference.get('reason')}). "
            "An explicit --task-domain always overrides inference."
        )
    else:
        lines.append(f"1. Task domain '{res.get('task_domain')}' supplied explicitly via --task-domain.")

    metric = res.get("aa_primary_metric")
    origin = res.get("aa_metric_origin")
    if metric:
        origin_note = {
            "declared": "declared in the domain profile",
            "discovered_component": "discovered from real evaluation keys in the payload",
            "generic_fallback": "no domain-specific metric available; using a broad composite index",
        }.get(origin, origin or "unknown origin")
        lines.append(
            f"2. Artificial Analysis (primary) metric '{metric}' "
            f"[{res.get('aa_metric_match')}] — {origin_note}."
        )
    else:
        lines.append("2. Artificial Analysis (primary): no usable metric — treat AA as unranked for this domain.")

    retired = res.get("aa_retired_metrics") or []
    if retired:
        lines.append(
            "   Note: Artificial Analysis retired "
            + ", ".join(retired)
            + " (always null); they are never used as a metric."
        )

    lines.append(
        f"3. LMArena (secondary) category '{res.get('lmarena_matched_category')}' "
        f"[{res.get('lmarena_category_match')}] — corroborates AA and breaks near-ties; "
        "AA wins when the two disagree."
    )

    freshness_parts: list[str] = []
    for src in ("artificial_analysis", "lmarena"):
        info = freshness.get(src) or {}
        age = info.get("age_hours")
        ttl = info.get("ttl_hours")
        status = (sources.get(src) or {}).get("status")
        age_txt = f"age={age}h" if age is not None else "age=unknown"
        ttl_txt = f"ttl={ttl}h" if ttl is not None else "ttl=unknown"
        freshness_parts.append(f"{src}: {age_txt}, {ttl_txt}, status={status}")
    lines.append("4. Freshness — " + "; ".join(freshness_parts) + ".")

    # The mirror/HF rows may come from a differently-named board (e.g. "overall"),
    # so disclose the row-level category instead of letting the agent assume.
    row_categories = {
        str(row.get("category"))
        for row in (res.get("lmarena_secondary_top") or [])
        if isinstance(row, dict) and row.get("category")
    }
    if row_categories and res.get("lmarena_matched_category") not in row_categories:
        lines.append(
            f"   Note: LMArena rows carry category {sorted(row_categories)}, "
            f"not '{res.get('lmarena_matched_category')}' — verify the board before citing ranks."
        )

    if result.get("cache_state") in ("stale", "stale_fallback"):
        lines.append(
            "   Warning: cache is stale; re-run with --refresh or verify via live web search before relying on ranks."
        )
    if not (res.get("aa_available_evaluation_keys") or []):
        lines.append("   Warning: no Artificial Analysis evaluation keys in cache; AA ranking is unavailable.")

    return lines

def run_fetch(
    home: Path,
    cache_file: Path | None = None,
    refresh: bool = False,
    cache_only: bool = False,
    ttl_hours: float = DEFAULT_TTL_HOURS,
    aa_ttl_hours: float | None = None,
    lmarena_ttl_hours: float | None = None,
    task_domain: str = "reasoning",
    categories: list[str] | None = None,
    explicit_category: str | None = None,
    queries: list[str] | None = None,
    top_n: int = 10,
    aa_endpoint: str = "auto",
) -> dict[str, Any]:
    """Fetch/refresh AA + LMArena evidence with per-source TTLs.

    Each source carries its own `fetched_at`, so an expired Artificial Analysis
    block is refreshed without re-downloading LMArena (and vice versa). Caches
    written before per-source timestamps existed fall back to the legacy
    top-level `fetched_at`.
    """
    cpath = _cache_path(home, cache_file)
    existing = load_cache(cpath)

    aa_ttl = aa_ttl_hours if aa_ttl_hours is not None else ttl_hours
    lm_ttl = lmarena_ttl_hours if lmarena_ttl_hours is not None else ttl_hours

    aa_age = _source_age_hours(existing, "artificial_analysis")
    lm_age = _source_age_hours(existing, "lmarena")
    aa_fresh = _source_is_fresh(existing, "artificial_analysis", aa_ttl)
    lm_fresh = _source_is_fresh(existing, "lmarena", lm_ttl)

    fetch_cats = categories if categories is not None else _resolve_fetch_categories(task_domain, explicit_category)
    sources_status: dict[str, Any] = {}
    active_cache = existing
    wrote_cache = False

    need_aa = not cache_only and (refresh or not aa_fresh)
    need_lm = not cache_only and (refresh or not lm_fresh)

    merged: dict[str, Any] = {
        "fetched_at": _utcnow().isoformat(),
        "artificial_analysis": _source_block(existing, "artificial_analysis"),
        "lmarena": _source_block(existing, "lmarena"),
    }

    if need_aa:
        aa_res = fetch_artificial_analysis(endpoint=aa_endpoint)
        sources_status["artificial_analysis"] = {
            "status": aa_res["status"],
            "error": aa_res.get("error"),
            "endpoint": aa_res.get("endpoint"),
            "endpoint_attempts": aa_res.get("endpoint_attempts"),
            "ttl_hours": aa_ttl,
            "age_hours_before": aa_age,
            "refreshed": bool(aa_res.get("models")),
        }
        if aa_res["models"]:
            aa_res["fetched_at"] = _utcnow().isoformat()
            merged["artificial_analysis"] = aa_res
            wrote_cache = True
    else:
        sources_status["artificial_analysis"] = {
            "status": "cache_hit" if aa_fresh else "skipped",
            "ttl_hours": aa_ttl,
            "age_hours": aa_age,
            "mode": "cache_only" if cache_only else ("cache_hit" if aa_fresh else "no_cache"),
        }

    if need_lm:
        lm_res = fetch_lmarena(fetch_cats)
        sources_status["lmarena"] = {
            "status": lm_res["status"],
            "errors": lm_res.get("errors"),
            "ttl_hours": lm_ttl,
            "age_hours_before": lm_age,
            "refreshed": bool(lm_res.get("leaderboards")),
        }
        if lm_res["leaderboards"]:
            prev_boards = _source_block(existing, "lmarena").get("leaderboards", {})
            merged["lmarena"] = {
                **lm_res,
                "leaderboards": {**prev_boards, **lm_res["leaderboards"]},
                "fetched_at": _utcnow().isoformat(),
            }
            wrote_cache = True
    else:
        sources_status["lmarena"] = {
            "status": "cache_hit" if lm_fresh else "skipped",
            "ttl_hours": lm_ttl,
            "age_hours": lm_age,
            "mode": "cache_only" if cache_only else ("cache_hit" if lm_fresh else "no_cache"),
        }

    if wrote_cache:
        save_cache(cpath, merged)
        active_cache = merged
        cache_state = "fresh"
    elif existing is not None:
        if cache_only:
            cache_state = "fresh" if (aa_fresh and lm_fresh) else "stale"
        else:
            # A refresh was attempted but yielded nothing usable.
            cache_state = "stale_fallback" if (need_aa or need_lm) else ("fresh" if (aa_fresh and lm_fresh) else "stale")
    else:
        cache_state = "empty"

    filtered = query_cache(
        active_cache or {},
        queries=queries,
        task_domain=task_domain,
        category=explicit_category,
        top_n=top_n,
    )

    age = _cache_age_hours(active_cache) if active_cache else None

    return {
        "cache_path": str(cpath),
        "cache_state": cache_state,
        "fetched_at": active_cache.get("fetched_at") if active_cache else None,
        "age_hours": age,
        "source_freshness": {
            "artificial_analysis": {
                "age_hours": _source_age_hours(active_cache, "artificial_analysis"),
                "fetched_at": _source_fetched_at(active_cache, "artificial_analysis"),
                "ttl_hours": aa_ttl,
            },
            "lmarena": {
                "age_hours": _source_age_hours(active_cache, "lmarena"),
                "fetched_at": _source_fetched_at(active_cache, "lmarena"),
                "ttl_hours": lm_ttl,
            },
        },
        "sources": sources_status,
        "results": filtered,
    }


def main(argv: list[str] | None = None) -> int:
    domain_choices = sorted(TASK_DOMAIN_PROFILES.keys())
    parser = argparse.ArgumentParser(description="Fetch and query AA-primary & LMArena-secondary benchmarks.")
    parser.add_argument("--home", default=None, help="Override home directory (primarily for tests)")
    parser.add_argument("--cache-file", default=None, help="Explicit path to leaderboard cache JSON")
    parser.add_argument("--refresh", action="store_true", help="Force live fetch regardless of cache TTL")
    parser.add_argument("--cache-only", action="store_true", help="Read local cache only without network calls")
    parser.add_argument("--ttl-hours", type=float, default=DEFAULT_TTL_HOURS, help="Default cache freshness TTL in hours")
    parser.add_argument("--aa-ttl-hours", type=float, default=None, help="Override TTL for the Artificial Analysis block")
    parser.add_argument("--lmarena-ttl-hours", type=float, default=None, help="Override TTL for the LMArena block")
    parser.add_argument("--task-domain", default=None, choices=domain_choices, help="Task domain for AA & LMArena category alignment (overrides --task inference)")
    parser.add_argument("--task", default=None, help="Free-form task description used to infer the task domain")
    parser.add_argument("--aa-endpoint", default="auto", choices=["auto", "full", "free"], help="AA models endpoint: auto probes full then /free")
    parser.add_argument("--category", default=None, help="Optional explicit LMArena category override (e.g. code, webdev, agent, vision, search, document, text)")
    parser.add_argument("--query", action="append", default=None, help="Model name or alias to match (repeatable)")
    parser.add_argument("--top", type=int, default=10, help="Top N entries when --query is omitted")
    parser.add_argument("--explain", action="store_true", help="Print the selection reasoning chain")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser() if args.home else Path.home()
    cfile = Path(args.cache_file).expanduser() if args.cache_file else None

    inference: dict[str, Any] | None = None
    task_domain = args.task_domain
    if task_domain is None:
        if args.task:
            inference = infer_task_domain(args.task)
            task_domain = inference["task_domain"]
        else:
            task_domain = "reasoning"

    result = run_fetch(
        home=home,
        cache_file=cfile,
        refresh=args.refresh,
        cache_only=args.cache_only,
        ttl_hours=args.ttl_hours,
        aa_ttl_hours=args.aa_ttl_hours,
        lmarena_ttl_hours=args.lmarena_ttl_hours,
        task_domain=task_domain,
        explicit_category=args.category,
        queries=args.query,
        top_n=args.top,
        aa_endpoint=args.aa_endpoint,
    )

    if inference:
        result["task_domain_inference"] = inference
    if args.explain:
        result["explanation"] = build_explanation(result, inference)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Cache: {result['cache_state']} (fetched_at={result['fetched_at']}, age_hours={result['age_hours']})")
        if args.explain:
            print("\nSelection reasoning:")
            for line in result["explanation"]:
                print(f"  {line}")
            print()
        print(json.dumps(result["results"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
