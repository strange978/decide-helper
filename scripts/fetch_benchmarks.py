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


AA_MODELS_URL = "https://artificialanalysis.ai/api/v2/language/models"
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

# Ordered preference chains per task domain: Artificial Analysis first, LMArena second
TASK_DOMAIN_PROFILES: dict[str, dict[str, Any]] = {
    "coding": {
        "aa_metrics": [
            "artificial_analysis_coding_index",
            "coding",
            "livecodebench",
            "scicode",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"artificial_analysis_coding_index", "coding", "livecodebench", "scicode"},
        "lmarena_categories": ["code", "webdev", "text"],
        "lmarena_exact_categories": {"code", "webdev"},
    },
    "agentic": {
        "aa_metrics": [
            "artificial_analysis_agentic_index",
            "terminal_bench",
            "agentic",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"artificial_analysis_agentic_index", "terminal_bench", "agentic"},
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
        "lmarena_categories": ["text", "code"],
        "lmarena_exact_categories": {"text"},
    },
    "frontend": {
        "aa_metrics": [
            "artificial_analysis_coding_index",
            "coding",
            "artificial_analysis_engineering_index",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"artificial_analysis_coding_index", "coding"},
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
        "aa_exact_metrics": {"artificial_analysis_math_index", "math", "aime"},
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
        "lmarena_categories": ["text"],
        "lmarena_exact_categories": {"text"},
    },
    "writing": {
        "aa_metrics": [
            "ifbench",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"ifbench", "artificial_analysis_intelligence_index"},
        "lmarena_categories": ["text"],
        "lmarena_exact_categories": {"text"},
    },
    "quick_edit": {
        "aa_metrics": [
            "performance.median_output_tokens_per_second",
            "artificial_analysis_intelligence_index",
        ],
        "aa_exact_metrics": {"performance.median_output_tokens_per_second"},
        "lmarena_categories": ["text", "code"],
        "lmarena_exact_categories": {"text", "code"},
    },
    "media": {
        "aa_metrics": ["artificial_analysis_intelligence_index"],
        "aa_exact_metrics": set(),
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
    req_headers = {"User-Agent": "decide-helper/1.0", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read().decode(charset, errors="replace")
        return json.loads(raw)


def fetch_artificial_analysis(api_key: str | None = None, max_pages: int = 5) -> dict[str, Any]:
    """Fetch Artificial Analysis language models when an API key is configured."""
    key = api_key if api_key is not None else os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY", "").strip()
    if not key:
        return {
            "status": "skipped_no_api_key",
            "models": [],
            "error": "ARTIFICIAL_ANALYSIS_API_KEY not set; use search_web or AA MCP as fallback.",
        }

    models: list[dict[str, Any]] = []
    tier = "unknown"
    index_version: Any = None

    try:
        for page in range(1, max_pages + 1):
            url = f"{AA_MODELS_URL}?page={page}"
            payload = _http_get_json(url, headers={"x-api-key": key})
            if not isinstance(payload, dict):
                break
            tier = str(payload.get("tier") or tier)
            index_version = payload.get("intelligence_index_version", index_version)
            rows = payload.get("data") or []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                perf = row.get("performance_v3") or {}
                creator = row.get("model_creator") or {}
                models.append({
                    "id": row.get("id"),
                    "name": row.get("name"),
                    "slug": row.get("slug"),
                    "release_date": row.get("release_date"),
                    "creator": creator.get("name") if isinstance(creator, dict) else creator,
                    "evaluations": row.get("evaluations") or {},
                    "pricing": row.get("pricing") or {},
                    "performance": perf if isinstance(perf, dict) else {},
                })
            pagination = payload.get("pagination") or {}
            if not pagination.get("has_more"):
                break
        return {
            "status": "ok",
            "tier": tier,
            "intelligence_index_version": index_version,
            "models": models,
            "error": None,
        }
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        return {
            "status": "error",
            "models": models,
            "error": str(exc),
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
    return home / ".agents" / "decide-helper" / "leaderboard-cache.json"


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


def _get_aa_metric_value(model: dict[str, Any], metric_key: str) -> float | None:
    if metric_key.startswith("performance."):
        subkey = metric_key.split(".", 1)[1]
        val = (model.get("performance") or {}).get(subkey)
    else:
        val = (model.get("evaluations") or {}).get(metric_key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return float(val)


def _select_aa_metric(aa_models: list[dict[str, Any]], profile: dict[str, Any]) -> tuple[str | None, str]:
    """Select the highest-priority non-null AA metric for the task domain."""
    candidates = profile["aa_metrics"]
    exact_set = profile["aa_exact_metrics"]
    for metric in candidates:
        if any(_get_aa_metric_value(m, metric) is not None for m in aa_models):
            match_kind = "exact" if metric in exact_set else "closest_fallback"
            return metric, match_kind
    return None, "unranked"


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

    aa_metric, aa_match = _select_aa_metric(aa_models, profile)
    lm_cat, lm_match = _select_lmarena_category(lm_boards, profile, explicit_category=category)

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
    }


def _resolve_fetch_categories(task_domain: str, explicit_category: str | None) -> list[str]:
    profile = TASK_DOMAIN_PROFILES.get(task_domain, TASK_DOMAIN_PROFILES["reasoning"])
    cats = list(profile["lmarena_categories"]) + list(DEFAULT_CATEGORIES)
    if explicit_category:
        cats = [explicit_category] + cats
    return list(dict.fromkeys(cats))


def run_fetch(
    home: Path,
    cache_file: Path | None = None,
    refresh: bool = False,
    cache_only: bool = False,
    ttl_hours: float = DEFAULT_TTL_HOURS,
    task_domain: str = "reasoning",
    categories: list[str] | None = None,
    explicit_category: str | None = None,
    queries: list[str] | None = None,
    top_n: int = 10,
) -> dict[str, Any]:
    cpath = _cache_path(home, cache_file)
    existing = load_cache(cpath)
    age = _cache_age_hours(existing) if existing else None
    is_fresh = existing is not None and age is not None and age <= ttl_hours

    fetch_cats = categories if categories is not None else _resolve_fetch_categories(task_domain, explicit_category)
    sources_status: dict[str, Any] = {}
    active_cache = existing

    if not cache_only and (refresh or not is_fresh):
        aa_res = fetch_artificial_analysis()
        lm_res = fetch_lmarena(fetch_cats)
        sources_status["artificial_analysis"] = {"status": aa_res["status"], "error": aa_res.get("error")}
        sources_status["lmarena"] = {"status": lm_res["status"], "errors": lm_res.get("errors")}

        merged: dict[str, Any] = {
            "fetched_at": _utcnow().isoformat(),
            "artificial_analysis": existing.get("artificial_analysis", {}) if existing else {},
            "lmarena": existing.get("lmarena", {}) if existing else {},
        }
        if aa_res["models"]:
            merged["artificial_analysis"] = aa_res
        if lm_res["leaderboards"]:
            prev_boards = (existing or {}).get("lmarena", {}).get("leaderboards", {})
            combined_boards = {**prev_boards, **lm_res["leaderboards"]}
            merged["lmarena"] = {**lm_res, "leaderboards": combined_boards}

        if aa_res["models"] or lm_res["leaderboards"]:
            save_cache(cpath, merged)
            active_cache = merged
            age = 0.0
            cache_state = "fresh"
        elif existing is not None:
            cache_state = "stale_fallback"
        else:
            cache_state = "empty"
    elif existing is not None:
        cache_state = "fresh" if is_fresh else "stale"
        sources_status["mode"] = "cache_only" if cache_only else "cache_hit"
    else:
        cache_state = "empty"
        sources_status["mode"] = "cache_only" if cache_only else "no_cache"

    filtered = query_cache(
        active_cache or {},
        queries=queries,
        task_domain=task_domain,
        category=explicit_category,
        top_n=top_n,
    )

    return {
        "cache_path": str(cpath),
        "cache_state": cache_state,
        "fetched_at": active_cache.get("fetched_at") if active_cache else None,
        "age_hours": age,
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
    parser.add_argument("--ttl-hours", type=float, default=DEFAULT_TTL_HOURS, help="Cache freshness TTL in hours")
    parser.add_argument("--task-domain", default="reasoning", choices=domain_choices, help="Task domain for AA & LMArena category alignment")
    parser.add_argument("--category", default=None, help="Optional explicit LMArena category override (e.g. code, webdev, agent, vision, search, document, text)")
    parser.add_argument("--query", action="append", default=None, help="Model name or alias to match (repeatable)")
    parser.add_argument("--top", type=int, default=10, help="Top N entries when --query is omitted")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser() if args.home else Path.home()
    cfile = Path(args.cache_file).expanduser() if args.cache_file else None

    result = run_fetch(
        home=home,
        cache_file=cfile,
        refresh=args.refresh,
        cache_only=args.cache_only,
        ttl_hours=args.ttl_hours,
        task_domain=args.task_domain,
        explicit_category=args.category,
        queries=args.query,
        top_n=args.top,
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Cache: {result['cache_state']} (fetched_at={result['fetched_at']}, age_hours={result['age_hours']})")
        print(json.dumps(result["results"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
