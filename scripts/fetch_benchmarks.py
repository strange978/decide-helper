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
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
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


def _configure_std_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


QUALIFIERS = frozenset({
    "mini", "nano", "micro", "lite", "flash", "pro", "ultra", "max", "haiku", "sonnet", "opus",
    "distill", "codex", "coder", "preview", "exp", "instant", "turbo", "spark", "air",
})
ROUTE_SEGMENTS = frozenset({
    "magpie", "apikeyfan", "apikey-fan", "openrouter", "openai", "anthropic", "google", "x-ai",
    "deepseek", "vertex", "models", "gemini-api",
})
VARIANT_LABELS = {label: label for label in (
    "low", "medium", "high", "xhigh", "max", "adaptive", "non-reasoning", "thinking", "reasoning", "none",
)}
VARIANT_LABELS.update({"adaptive-reasoning": "adaptive", "adaptive reasoning": "adaptive", "non reasoning": "non-reasoning"})
DATE_TOKEN_RE = re.compile(r"^(?:\d{6,8}|\d{4}-\d{2}-\d{2}|\d{2}-\d{2}|\d{4})$")
MATCH_PRIORITY = {"exact": 4, "normalized": 3, "family_hint": 1}
FAMILY_ALIASES = frozenset({"sonnet", "opus", "haiku", "flash", "pro", "mini", "nano"})


@lru_cache(maxsize=4096)
def _parse_model_identity(raw: str) -> dict[str, Any]:
    variants: list[str] = []

    def take_variant(match: re.Match) -> str:
        label = VARIANT_LABELS.get(re.sub(r"\s+", "-", match[0][1:-1].strip()))
        if label is None:
            return match[0]
        if label not in variants:
            variants.append(label)
        return " "

    value = re.sub(r"\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}", take_variant, raw.lower().strip())
    value = value.split("://", 1)[-1]
    value = re.sub(r"^apikey-fan\s*·\s*", "", value)  # Legacy display-name route separator.
    segments = [part.strip() for part in re.split(r"[/:\\]", value) if part.strip()]
    while len(segments) > 1 and segments[0] in ROUTE_SEGMENTS:
        segments.pop(0)
    tokens = []
    for token in re.findall(r"\d{4}-\d{2}-\d{2}(?![a-z0-9])|\d{2}-\d{2}(?![a-z0-9])|[a-z0-9.]+", " ".join(segments)):
        token = token.strip(".")
        if not token or token == "latest" or DATE_TOKEN_RE.fullmatch(token):
            continue
        tokens.extend(token.split(".") if re.fullmatch(r"\d+(?:\.\d+)+", token) else [token])
    return {
        "tokens": tokens, "canon": "".join(tokens), "qualifiers": frozenset(tokens) & QUALIFIERS,
        "version": tuple(int(t) for t in tokens if t.isdigit()), "variants": variants, "raw": raw,
    }


def _normalize_name(name: str) -> str:
    return _parse_model_identity(name)["canon"]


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


def _fetch_aa_endpoint(url: str, key: str, max_pages: int, timeout: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Fetch every page of one AA models endpoint."""
    models: list[dict[str, Any]] = []
    meta: dict[str, Any] = {"tier": "unknown", "intelligence_index_version": None, "index_evaluations": None}

    for page in range(1, max_pages + 1):
        payload = _http_get_json(f"{url}?page={page}", headers={"x-api-key": key}, timeout=timeout)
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
    timeout: float = 8.0,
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
            models, meta = _fetch_aa_endpoint(url, key, max_pages, timeout)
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



def _fetch_hf_category(cat: str, timeout: float) -> list[dict[str, Any]]:
    """Fetch a single LMArena category from Hugging Face datasets-server."""
    hf_cfg = HF_CATEGORY_CONFIG_MAP.get(cat, cat)
    hf_url = f"{LMARENA_HF_ROWS_URL}&config={urllib.parse.quote(hf_cfg)}"
    hf_payload = _http_get_json(hf_url, timeout=timeout)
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


class _MirrorBreaker:
    def __init__(self) -> None:
        self._event = threading.Event()

    def trip(self) -> None:
        self._event.set()

    def tripped(self) -> bool:
        return self._event.is_set()


def fetch_lmarena(categories: list[str] | None = None, timeout: float = 8.0) -> dict[str, Any]:
    """Fetch once per category in bounded mirror and Hugging Face waves."""
    cats = list(dict.fromkeys(DEFAULT_CATEGORIES if categories is None else categories))
    leaderboards: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}
    breaker = _MirrorBreaker()
    if not cats:
        return {"status": "ok", "leaderboards": leaderboards, "errors": errors, "circuit_open": False}

    def mirror(cat):
        if breaker.tripped():
            return cat, None, "skipped_mirror_circuit_open"
        try:
            payload = _http_get_json(f"{LMARENA_MIRROR_URL}?name={urllib.parse.quote(cat)}", timeout=timeout)
            models = payload.get("models") if isinstance(payload, dict) else None
            rows = [
                {key: m.get(key) for key in ("rank", "model", "vendor", "score", "ci", "votes")}
                for m in models if isinstance(m, dict) and m.get("model")
            ] if isinstance(models, list) else []
            return cat, rows, None if rows else "no mirror rows returned"
        except (urllib.error.HTTPError, json.JSONDecodeError) as exc:
            return cat, None, str(exc)
        except OSError as exc:
            breaker.trip()
            return cat, None, str(exc)

    eligible = [cat for cat in cats if cat in MIRROR_CATEGORIES]
    if eligible:
        with ThreadPoolExecutor(max_workers=min(8, len(eligible))) as executor:
            for cat, rows, error in executor.map(mirror, eligible):
                if rows:
                    leaderboards[cat] = rows
                elif error:
                    errors[cat] = error

    if not leaderboards:
        try:
            payload = _http_get_json(LMARENA_GITHUB_RAW_URL, timeout=timeout)
            container = payload.get("leaderboards", payload) if isinstance(payload, dict) else None
            if isinstance(container, dict):
                for cat in cats:
                    value = container.get(cat)
                    rows = value.get("models") if isinstance(value, dict) else value
                    if isinstance(rows, list) and rows:
                        leaderboards[cat] = rows
                        errors.pop(cat, None)
            if not leaderboards:
                errors["github_fallback"] = "no requested rows returned"
        except (OSError, json.JSONDecodeError) as exc:
            errors["github_fallback"] = str(exc)

    def hf(cat):
        try:
            rows = _fetch_hf_category(cat, timeout)
            return cat, rows, None if rows else "no HF rows returned"
        except (OSError, json.JSONDecodeError) as exc:
            return cat, None, str(exc)

    missing = [cat for cat in cats if cat not in leaderboards]
    if missing:
        with ThreadPoolExecutor(max_workers=min(6, len(missing))) as executor:
            for cat, rows, error in executor.map(hf, missing):
                if rows:
                    leaderboards[cat] = rows
                    errors.pop(cat, None)
                    errors.pop("github_fallback", None)
                elif error:
                    errors[f"hf:{cat}"] = error

    return {
        "status": ("partial" if errors else "ok") if leaderboards else "error",
        "leaderboards": leaderboards, "errors": errors, "circuit_open": breaker.tripped(),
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


def _ts_age_hours(ts: Any, now: datetime | None = None) -> float | None:
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        ref = now or _utcnow()
        return round(max(0.0, (ref - dt).total_seconds() / 3600.0), 2)
    except ValueError:
        return None


def _lm_category_fresh(
    block: dict[str, Any],
    cat: str,
    ttl: float,
    now: datetime | None = None,
    fallback_ts: str | None = None,
) -> bool:
    if not block:
        return False
    boards = block.get("leaderboards") or {}
    cat_ts = (block.get("category_fetched_at") or {}).get(cat)
    fail_ts = (block.get("category_failed_at") or {}).get(cat)
    if boards.get(cat):
        if cat_ts:
            age = _ts_age_hours(cat_ts, now)
            return age is not None and age <= ttl
        ts = block.get("fetched_at") or fallback_ts
        age = _ts_age_hours(ts, now)
        return age is not None and age <= ttl
    if fail_ts:
        age = _ts_age_hours(fail_ts, now)
        return age is not None and age <= min(1.0, ttl)
    return False


def _source_is_fresh(
    cache: dict[str, Any] | None,
    source: str,
    ttl_hours: float,
    now: datetime | None = None,
) -> bool:
    age = _source_age_hours(cache, source, now)
    return age is not None and age <= ttl_hours


def _match_model_record(query_raw: str, candidate_name: str) -> str | None:
    qi, ci = _parse_model_identity(query_raw), _parse_model_identity(candidate_name)
    q, c = qi["tokens"], ci["tokens"]
    if not q or not c or qi["qualifiers"] != ci["qualifiers"]:
        return None
    if qi["canon"] == ci["canon"]:
        return "exact" if set(qi["variants"]) == set(ci["variants"]) else "normalized"
    if len(q) == 1 and q[0] in FAMILY_ALIASES:
        return "family_hint"
    qv, cv = qi["version"], ci["version"]
    if qv and cv and qv != cv:
        return "family_hint" if qv[0] == cv[0] and q[0] == c[0] else None
    short, long = (q, c) if len(q) <= len(c) else (c, q)
    if any(long[i:i + len(short)] == short for i in range(len(long) - len(short) + 1)):
        return "normalized"
    if q == c[:-1] or (q[0] == c[0] and qv and cv and qv[0] == cv[0]):
        return "family_hint"
    return None


def _best_aa_match(query: str, model: dict[str, Any]) -> tuple[str | None, str | None]:
    best = (None, None)
    for field in ("name", "slug"):
        kind = _match_model_record(query, str(model.get(field) or ""))
        if kind and MATCH_PRIORITY[kind] > MATCH_PRIORITY.get(best[0], 0):
            best = (kind, field)
    return best


def _model_variants(model: dict[str, Any]) -> list[str]:
    return _parse_model_identity(str(model.get("name") or ""))["variants"] or _parse_model_identity(str(model.get("slug") or ""))["variants"]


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



def _discover_aa_component_metric(aa_models, keywords, declared_evals=None) -> str | None:
    """Find a domain component with enough numeric observations."""
    available = _discovered_evaluation_keys(aa_models)
    pool = [key for key in declared_evals if key in available] if isinstance(declared_evals, list) else []
    minimum = max(1, min(3, len(aa_models)))
    for keyword in keywords:
        for key in pool or available:
            tokens = re.split(r"[_-]+", key.lower())
            if any(keyword == t or (len(keyword) >= 4 and t.startswith(keyword)) for t in tokens):
                if sum(_get_aa_metric_value(m, key) is not None for m in aa_models) >= minimum:
                    return key
    return None


def _select_aa_metric(
    aa_models: list[dict[str, Any]],
    profile: dict[str, Any],
    declared_evals: list[str] | None = None,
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
                component = _discover_aa_component_metric(aa_models, profile.get("aa_component_keywords") or (), declared_evals)
                if component and component != metric:
                    return component, "closest_fallback", "discovered_component"
                return metric, ("exact" if metric in exact_set else "closest_fallback"), "generic_fallback"
            return metric, ("exact" if metric in exact_set else "closest_fallback"), "declared"
    if generic_set:
        component = _discover_aa_component_metric(aa_models, profile.get("aa_component_keywords") or (), declared_evals)
        if component:
            return component, "closest_fallback", "discovered_component"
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


INTELLIGENCE_METRIC = "artificial_analysis_intelligence_index"
SPEED_METRIC = "performance.median_output_tokens_per_second"
TTFT_METRIC = "performance.median_time_to_first_token_seconds"


def _compute_quality_floor(aa_models, task_domain, primary_metric) -> float | None:
    if task_domain != "quick_edit" or not primary_metric or not primary_metric.startswith("performance."):
        return None
    intel = [v for m in aa_models if (v := _get_aa_metric_value(m, INTELLIGENCE_METRIC)) is not None]
    return max(40.0, max(intel) * 0.72) if intel else None


def _aa_sort_key(model, primary_metric, quality_floor=None) -> tuple[bool, float, float, float]:
    primary = _get_aa_metric_value(model, primary_metric) if primary_metric else None
    intel = _get_aa_metric_value(model, INTELLIGENCE_METRIC)
    return (
        intel is not None and (quality_floor is None or intel >= quality_floor),
        primary if primary is not None else -1.0,
        intel if intel is not None else 0.0,
        _get_aa_metric_value(model, SPEED_METRIC) or 0.0,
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
    aa_block = cache.get("artificial_analysis") or {}
    aa_models = aa_block.get("models") or []
    lm_boards = (cache.get("lmarena") or {}).get("leaderboards") or {}

    aa_metric, aa_match, aa_origin = _select_aa_metric(aa_models, profile, aa_block.get("intelligence_index_evaluations"))
    quality_floor = _compute_quality_floor(aa_models, task_domain, aa_metric)
    lm_cat, lm_match = _select_lmarena_category(lm_boards, profile, explicit_category=category)

    # Additive-only disclosure fields (published contract keys are unchanged).
    disclosures = {
        "aa_metric_origin": aa_origin,
        "aa_quality_floor": quality_floor,
        "aa_retired_metrics": sorted(RETIRED_AA_METRICS),
        "aa_intelligence_index_version": (cache.get("artificial_analysis") or {}).get("intelligence_index_version"),
        "aa_available_evaluation_keys": _discovered_evaluation_keys(aa_models),
        "aa_available_performance_keys": _discovered_performance_keys(aa_models),
    }

    if not queries:
        aa_top = sorted(aa_models, key=lambda m: _aa_sort_key(m, aa_metric, quality_floor), reverse=True)[:top_n]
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
    if category and category not in ordered_cats:
        ordered_cats.insert(0, category)
    for extra in lm_boards.keys():
        if extra not in ordered_cats:
            ordered_cats.append(extra)

    matched: dict[str, dict[str, Any]] = {}
    for q in queries:
        wanted_variants = set(_parse_model_identity(q)["variants"])
        aa_hits = []
        for model in aa_models:
            kind, field = _best_aa_match(q, model)
            if kind:
                variants = _model_variants(model)
                aa_hits.append({
                    "match_type": kind, "matched_field": field, "model": model,
                    "primary_metric": aa_metric,
                    "primary_score": _get_aa_metric_value(model, aa_metric) if aa_metric else None,
                    "detected_effort_variant": variants[0] if variants else None,
                    "variant_aligned": int(wanted_variants.issubset(variants)),
                })
        aa_hits.sort(key=lambda h: (
            MATCH_PRIORITY[h["match_type"]], h["variant_aligned"],
            _aa_sort_key(h["model"], aa_metric, quality_floor),
        ), reverse=True)

        lm_hits: dict[str, list[dict[str, Any]]] = {}
        for cat in ordered_cats:
            hits_in_cat = []
            for row in lm_boards.get(cat, []):
                kind = _match_model_record(q, str(row.get("model") or ""))
                if kind:
                    hits_in_cat.append({**row, "match_type": kind})
            if hits_in_cat:
                hits_in_cat.sort(key=lambda h: (MATCH_PRIORITY[h["match_type"]], -(h.get("rank") or 999999)), reverse=True)
                lm_hits[cat] = hits_in_cat[:3]
        best_lm_cat = max(lm_hits, key=lambda cat: MATCH_PRIORITY[lm_hits[cat][0]["match_type"]], default=None)

        lm_hit_match = (
            ("exact" if best_lm_cat in profile["lmarena_exact_categories"] else "closest_fallback")
            if best_lm_cat
            else "unranked"
        )
        matched[q] = {
            "aa_primary": [{k: v for k, v in hit.items() if k != "variant_aligned"} for hit in aa_hits[:3]],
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
        "test", "flaky", "pytest", "unittest", "sql", "database", "ci", "concurrency", "race condition", "deadlock",
        "测试", "用例", "并发", "竞态", "死锁", "数据库",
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
        "optimization", "数学", "公式", "证明", "统计", "形式逻辑", "数理逻辑", "数学逻辑", "求解",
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
    "race condition": 3, "形式逻辑": 3, "数理逻辑": 3, "数学逻辑": 3,
    "readme": 2, "documentation": 2, "文档": 2,
    "compare sources": 3, "summarize docs": 3, "press release": 3, "bump version": 3,
}


_DOMAIN_STEMS = {"autonom", "orchestrat", "architect", "implement", "refactor", "debug", "test"}


def _domain_pattern(keyword: str) -> re.Pattern | None:
    if not keyword.isascii():
        return None
    body = r"\s+".join(re.escape(part) for part in keyword.split())
    if keyword in _DOMAIN_STEMS:
        body += "[a-z]*"
    elif " " in keyword:
        body += "(?:s|es)?"
    return re.compile(r"(?<![a-z0-9_])" + body + r"(?![a-z0-9_])")


_DOMAIN_MATCHERS = {
    domain: [(kw, _domain_pattern(kw), DOMAIN_KEYWORD_WEIGHTS.get(kw, 1)) for kw in keywords]
    for domain, keywords in DOMAIN_KEYWORDS.items()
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
    for domain, matchers in _DOMAIN_MATCHERS.items():
        spans = []
        for keyword, pattern, weight in matchers:
            if pattern is not None:
                spans.extend((m.start(), m.end(), weight, keyword) for m in pattern.finditer(text))
            else:
                start = text.find(keyword)
                while start != -1:
                    spans.append((start, start + len(keyword), weight, keyword))
                    start = text.find(keyword, start + 1)
        kept = [
            (start, end, weight, keyword) for start, end, weight, keyword in spans
            if not any(a <= start and end <= b and b - a > end - start and w >= weight for a, b, w, _ in spans)
        ]
        if kept:
            scores[domain] = sum(span[2] for span in kept)
            hits[domain] = list(dict.fromkeys(span[3] for span in sorted(kept, key=lambda span: span[0])))

    if not scores:
        return {
            "task_domain": "reasoning",
            "confidence": "low",
            "reason": "no domain keyword matched; defaulting to reasoning",
            "scores": {},
            "matched_keywords": {},
            "is_composite": False,
        }

    order = list(DOMAIN_KEYWORDS)
    best = max(scores, key=lambda d: (scores[d], -order.index(d)))
    best_score = scores[best]
    others = sorted((d for d in scores if d != best), key=lambda d: (-scores[d], order.index(d)))
    second_score = scores[others[0]] if others else 0

    is_composite = second_score >= 2 and second_score * 10 >= best_score * 6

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
        "is_composite": is_composite,
        **({"secondary_domain": others[0]} if is_composite else {}),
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

    if (floor := res.get("aa_quality_floor")) is not None:
        lines.append(f"   quick_edit quality floor = {floor:g}; models below it rank after qualifying models.")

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

EFFORT_LADDER = ("low", "medium", "high", "xhigh", "max")
EFFORT_TARGETS: dict[tuple[str, str], str] = {
    ("low", "balanced"): "low", ("low", "quality"): "medium", ("low", "fast"): "low",
    ("medium", "balanced"): "medium", ("medium", "quality"): "high", ("medium", "fast"): "low",
    ("high", "balanced"): "high", ("high", "quality"): "xhigh", ("high", "fast"): "medium",
    ("frontier", "balanced"): "xhigh", ("frontier", "quality"): "max", ("frontier", "fast"): "high",
}
QUALITY_BANDS: dict[str, float] = {"fast": 0.80, "balanced": 0.88, "quality": 0.95}


def _parse_candidates_json(raw: str) -> list[dict[str, Any]]:
    data = json.loads(raw)
    items: Any = None
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        models_val = data.get("models")
        if isinstance(models_val, list):
            items = models_val
        elif isinstance(models_val, dict) and isinstance(models_val.get("models"), list):
            items = models_val["models"]
    if not isinstance(items, list):
        raise ValueError("expected a JSON list, {'models': [...]}, or discover_env --models --json payload")
    parsed: list[dict[str, Any]] = []
    for entry in items:
        if not isinstance(entry, dict) or not str(entry.get("id") or "").strip():
            raise ValueError("each candidate must be an object with a non-empty 'id'")
        parsed.append({
            "id": str(entry["id"]).strip(),
            "display_name": str(entry.get("display_name") or entry["id"]).strip(),
            "aliases": [str(a).strip() for a in (entry.get("aliases") or []) if str(a).strip()],
            "reasoning_levels": list(entry["reasoning_levels"]) if isinstance(entry.get("reasoning_levels"), list) else None,
            "default_reasoning_level": entry.get("default_reasoning_level"),
        })
    return parsed


def _clamp_effort(target: str, reasoning_levels: list[str] | None, has_metadata: bool) -> tuple[str | None, str]:
    if not has_metadata:
        return target, "target_unverified"
    levels = [str(lvl).strip().lower() for lvl in (reasoning_levels or []) if str(lvl).strip()]
    if not levels or levels == ["default"]:
        return None, "single_default"
    if target in levels:
        return target, "clamped"
    known = [tier for tier in EFFORT_LADDER if tier in levels]
    if not known:
        return None, "unknown_levels"
    t_idx = EFFORT_LADDER.index(target)
    lower_or_eq = [tier for tier in known if EFFORT_LADDER.index(tier) <= t_idx]
    return (lower_or_eq[-1] if lower_or_eq else known[0]), "clamped"


def _select_variant_row(group: list[dict[str, Any]], effort: str | None) -> dict[str, Any]:
    if effort is not None:
        for row in group:
            if effort in _model_variants(row):
                return row
    for row in group:
        if not _model_variants(row):
            return row
    if effort in EFFORT_LADDER:
        t_idx = EFFORT_LADDER.index(effort)
        ladder_rows = [
            (abs(EFFORT_LADDER.index(v[0]) - t_idx), idx, row)
            for idx, row in enumerate(group)
            if (v := _model_variants(row)) and v[0] in EFFORT_LADDER
        ]
        if ladder_rows:
            ladder_rows.sort(key=lambda item: (item[0], item[1]))
            return ladder_rows[0][2]
    return group[0]


def _best_lm_hit_for_queries(
    query_strings: list[str],
    lm_boards: dict[str, list[dict[str, Any]]],
    categories: list[str],
) -> dict[str, Any] | None:
    for cat in categories:
        rows = lm_boards.get(cat) or []
        best_hit: tuple[int, int, dict[str, Any]] | None = None
        for row in rows:
            mname = str(row.get("model") or "")
            for q in query_strings:
                kind = _match_model_record(q, mname)
                if kind:
                    rank = row.get("rank")
                    score_tuple = (MATCH_PRIORITY[kind], -(rank if isinstance(rank, (int, float)) else 999999))
                    if best_hit is None or score_tuple > (best_hit[0], best_hit[1]):
                        best_hit = (score_tuple[0], score_tuple[1], row)
        if best_hit is not None:
            row = best_hit[2]
            return {
                "category": cat,
                "rank": row.get("rank"),
                "score": row.get("score"),
            }
    return None


def recommend_models(
    cache: dict[str, Any],
    candidates: list[dict[str, Any]] | None = None,
    queries: list[str] | None = None,
    task_domain: str = "reasoning",
    preference: str = "balanced",
    complexity: str = "medium",
    explicit_category: str | None = None,
) -> dict[str, Any]:
    """Deterministically select primary and runner-up models with full audit trail."""
    pref = preference if preference in QUALITY_BANDS else "balanced"
    comp = complexity if (complexity, pref) in EFFORT_TARGETS else "medium"
    target_effort = EFFORT_TARGETS[(comp, pref)]

    profile = TASK_DOMAIN_PROFILES.get(task_domain, TASK_DOMAIN_PROFILES["reasoning"])
    aa_block = cache.get("artificial_analysis") or {}
    aa_models = aa_block.get("models") or []
    lm_boards = (cache.get("lmarena") or {}).get("leaderboards") or {}

    aa_metric, aa_match, aa_origin = _select_aa_metric(aa_models, profile, aa_block.get("intelligence_index_evaluations"))
    lm_cat, lm_match = _select_lmarena_category(lm_boards, profile, explicit_category=explicit_category)

    ordered_cats = list(profile["lmarena_categories"])
    if explicit_category and explicit_category not in ordered_cats:
        ordered_cats.insert(0, explicit_category)
    for extra in lm_boards.keys():
        if extra not in ordered_cats:
            ordered_cats.append(extra)

    audit: list[str] = [
        f"metric={aa_metric} [{aa_match}] origin={aa_origin}",
        f"lmarena_category={lm_cat} [{lm_match}]",
        f"target_effort={target_effort} (complexity={comp}, preference={pref})",
    ]

    if candidates is not None:
        cand_list = candidates
        has_metadata = True
    elif queries:
        cand_list = [{"id": q, "display_name": q, "aliases": [], "reasoning_levels": None} for q in queries]
        has_metadata = False
    else:
        seen_canons: set[str] = set()
        cand_list = []
        for m in aa_models:
            name = str(m.get("name") or m.get("slug") or "")
            canon = _parse_model_identity(name)["canon"]
            if canon and canon not in seen_canons:
                seen_canons.add(canon)
                cand_list.append({"id": str(m.get("slug") or name), "display_name": name, "aliases": [], "reasoning_levels": None})
        has_metadata = False

    # Group AA models by base canon for variant selection
    aa_by_canon: dict[str, list[dict[str, Any]]] = {}
    for m in aa_models:
        canon = _parse_model_identity(str(m.get("name") or m.get("slug") or ""))["canon"]
        if canon:
            aa_by_canon.setdefault(canon, []).append(m)

    lm_cats_for_primary = [lm_cat] if lm_cat else ordered_cats
    ranked_aa: list[dict[str, Any]] = []
    lm_only_candidates: list[dict[str, Any]] = []
    unranked: list[dict[str, Any]] = []
    all_lm_entries: list[dict[str, Any]] = []

    for cand in cand_list:
        cid = str(cand.get("id") or "").strip()
        dname = str(cand.get("display_name") or cid).strip()
        q_strings = list(dict.fromkeys([
            s for s in [cid, dname, *(cand.get("aliases") or [])]
            if isinstance(s, str) and s.strip()
        ]))
        effort, effort_source = _clamp_effort(target_effort, cand.get("reasoning_levels"), has_metadata)

        best_aa: tuple[int, int, str, str, dict[str, Any]] | None = None
        for q_idx, q in enumerate(q_strings):
            for model in aa_models:
                kind, field = _best_aa_match(q, model)
                if kind:
                    prio = MATCH_PRIORITY[kind]
                    if best_aa is None or (prio, -q_idx) > (best_aa[0], best_aa[1]):
                        best_aa = (prio, -q_idx, kind, field or "name", model)

        lm_hit = _best_lm_hit_for_queries(q_strings, lm_boards, lm_cats_for_primary)
        lm_any = lm_hit or _best_lm_hit_for_queries(q_strings, lm_boards, ordered_cats)
        if lm_hit:
            all_lm_entries.append({"id": cid, "display_name": dname, "lmarena": lm_hit})

        if best_aa is not None:
            _, _, match_kind, _, matched_model = best_aa
            base_canon = _parse_model_identity(str(matched_model.get("name") or matched_model.get("slug") or ""))["canon"]
            group = aa_by_canon.get(base_canon) or [matched_model]
            chosen = _select_variant_row(group, effort)
            cap = _get_aa_metric_value(chosen, aa_metric) if aa_metric else None
            if cap is not None:
                entry = {
                    "id": cid,
                    "display_name": dname,
                    "matched_aa_name": chosen.get("name"),
                    "match_type": match_kind,
                    "primary_metric": aa_metric,
                    "capability_score": cap,
                    "intelligence_index": _get_aa_metric_value(chosen, INTELLIGENCE_METRIC),
                    "output_tok_s": _get_aa_metric_value(chosen, SPEED_METRIC),
                    "ttft_s": _get_aa_metric_value(chosen, TTFT_METRIC),
                    "reasoning_effort": effort,
                    "effort_source": effort_source,
                    "lmarena": lm_hit,
                    "_base_canon": base_canon,
                }
                ranked_aa.append(entry)
                audit.append(
                    f"candidate={cid} matched_aa='{chosen.get('name')}' [{match_kind}] "
                    f"cap={cap} tok_s={entry['output_tok_s']} effort={effort}({effort_source})"
                )
                continue

        if lm_any is not None:
            lm_only_candidates.append({
                "id": cid,
                "display_name": dname,
                "matched_aa_name": None,
                "match_type": None,
                "primary_metric": None,
                "capability_score": None,
                "intelligence_index": None,
                "output_tok_s": None,
                "ttft_s": None,
                "reasoning_effort": effort,
                "effort_source": effort_source,
                "lmarena": lm_any,
                "_base_canon": _parse_model_identity(dname)["canon"],
            })
        unranked.append({
            "id": cid,
            "reason": "no AA match" if best_aa is None else f"no score for {aa_metric}",
            "lmarena_rank": lm_any.get("rank") if lm_any else None,
        })

    def _strip_internal(item: dict[str, Any] | None) -> dict[str, Any] | None:
        if item is None:
            return None
        return {k: v for k, v in item.items() if not k.startswith("_")}

    if not ranked_aa:
        if lm_only_candidates:
            lm_only_candidates.sort(key=lambda e: (
                e["lmarena"]["rank"] if isinstance(e["lmarena"].get("rank"), (int, float)) else 999999,
                e["display_name"].lower(),
            ))
            primary = lm_only_candidates[0]
            runner_up = next((e for e in lm_only_candidates[1:] if e["_base_canon"] != primary["_base_canon"]), None)
            audit.append("basis=lmarena_only (no AA capability scores matched)")
            return {
                "basis": "lmarena_only",
                "preference": pref,
                "complexity": comp,
                "quality_floor": None,
                "primary": _strip_internal(primary),
                "runner_up": _strip_internal(runner_up),
                "unranked_candidates": unranked,
                "arbitrated_by": None,
                "divergence_note": None,
                "audit_trail": audit,
            }
        audit.append("basis=none (no AA or LMArena evidence matched)")
        return {
            "basis": "none",
            "preference": pref,
            "complexity": comp,
            "quality_floor": None,
            "primary": None,
            "runner_up": None,
            "unranked_candidates": unranked,
            "arbitrated_by": None,
            "divergence_note": None,
            "error": "No Artificial Analysis or LMArena benchmark evidence matched the candidates.",
            "audit_trail": audit,
        }

    top_cap = max(e["capability_score"] for e in ranked_aa)
    floor = round(max(40.0, top_cap * QUALITY_BANDS[pref]), 4)
    audit.append(f"floor={floor:.2f} ({pref}, top={top_cap:.2f})")

    cap_primary = (comp in ("high", "frontier") or pref == "quality")
    # Deterministic tie-break by name ascending before descending sort on primary key
    ranked_aa.sort(key=lambda e: (e["display_name"] or e["id"]).lower())
    if cap_primary:
        ranked_aa.sort(
            key=lambda e: (
                e["capability_score"] >= floor,
                e["capability_score"],
                e["output_tok_s"] if e["output_tok_s"] is not None else 0.0,
                -(e["ttft_s"] if e["ttft_s"] is not None else 1e9),
            ),
            reverse=True,
        )
        audit.append("ordering=capability-primary")
    else:
        ranked_aa.sort(
            key=lambda e: (
                e["capability_score"] >= floor,
                e["output_tok_s"] if e["output_tok_s"] is not None else 0.0,
                e["capability_score"],
            ),
            reverse=True,
        )
        audit.append("ordering=speed-primary")

    arbitrated_by: str | None = None
    if cap_primary:
        if len(ranked_aa) >= 2 and ranked_aa[0]["capability_score"] >= floor and ranked_aa[1]["capability_score"] >= floor:
            a, b = ranked_aa[0]["capability_score"], ranked_aa[1]["capability_score"]
            if a >= b > 0 and (a - b) / a <= 0.02:
                lm0, lm1 = ranked_aa[0].get("lmarena"), ranked_aa[1].get("lmarena")
                r0 = lm0.get("rank") if isinstance(lm0, dict) else None
                r1 = lm1.get("rank") if isinstance(lm1, dict) else None
                if isinstance(r0, (int, float)) and isinstance(r1, (int, float)) and r1 < r0:
                    ranked_aa[0], ranked_aa[1] = ranked_aa[1], ranked_aa[0]
                    arbitrated_by = "lmarena_near_tie"
                    audit.append(
                        f"near_tie_arbitration: swapped via LMArena ({ranked_aa[0]['id']} rank {r1} < {ranked_aa[1]['id']} rank {r0})"
                    )
    else:
        audit.append("near_tie_arbitration: skipped (speed-primary ordering)")

    primary = ranked_aa[0]
    runner_up = next((e for e in ranked_aa[1:] if e["_base_canon"] != primary["_base_canon"]), None)

    divergence_note: str | None = None
    p_lm = primary.get("lmarena")
    if isinstance(p_lm, dict) and isinstance(p_lm.get("rank"), (int, float)):
        p_rank = p_lm["rank"]
        p_score = p_lm.get("score")
        other_lm = [
            item for item in all_lm_entries
            if item["id"] != primary["id"] and isinstance(item["lmarena"].get("rank"), (int, float))
        ]
        if other_lm:
            best_other = min(other_lm, key=lambda item: item["lmarena"]["rank"])
            o_rank = best_other["lmarena"]["rank"]
            o_score = best_other["lmarena"].get("score")
            rank_gap = o_rank <= p_rank - 3
            elo_gap = (
                isinstance(o_score, (int, float))
                and isinstance(p_score, (int, float))
                and (o_score - p_score) >= 25
            )
            if rank_gap or elo_gap:
                divergence_note = (
                    f"LMArena favors {best_other['display_name']} (rank #{o_rank}"
                    + (f", score {o_score}" if o_score is not None else "")
                    + f") over {primary['display_name']} (rank #{p_rank}"
                    + (f", score {p_score}" if p_score is not None else "")
                    + "); AA remains primary."
                )
                audit.append(f"divergence: {divergence_note}")

    return {
        "basis": "aa_primary",
        "preference": pref,
        "complexity": comp,
        "quality_floor": floor,
        "primary": _strip_internal(primary),
        "runner_up": _strip_internal(runner_up),
        "unranked_candidates": unranked,
        "arbitrated_by": arbitrated_by,
        "divergence_note": divergence_note,
        "audit_trail": audit,
    }


def _project_aa_model_compact(model: dict[str, Any], primary_metric: str | None) -> dict[str, Any]:
    variants = _model_variants(model)
    pricing = model.get("pricing") or {}
    price_blended = pricing.get("price_1m_blended_3_to_1") if isinstance(pricing, dict) else None
    return {
        "name": model.get("name"),
        "slug": model.get("slug"),
        "creator": model.get("creator"),
        "primary_score": _get_aa_metric_value(model, primary_metric) if primary_metric else None,
        "intelligence_index": _get_aa_metric_value(model, INTELLIGENCE_METRIC),
        "output_tok_s": _get_aa_metric_value(model, SPEED_METRIC),
        "ttft_s": _get_aa_metric_value(model, TTFT_METRIC),
        "price_1m_blended": price_blended,
        "detected_effort_variant": variants[0] if variants else None,
    }


def _project_lm_row_compact(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "rank": row.get("rank"),
        "model": row.get("model"),
        "score": row.get("score"),
        "category": row.get("category"),
    }


def compact_benchmark_results(results: dict[str, Any]) -> dict[str, Any]:
    """Project benchmark results to a compact high-signal shape (call AFTER build_explanation)."""
    out: dict[str, Any] = {
        "primary_source": results.get("primary_source"),
        "secondary_source": results.get("secondary_source"),
        "task_domain": results.get("task_domain"),
        "aa_primary_metric": results.get("aa_primary_metric"),
        "aa_metric_match": results.get("aa_metric_match"),
        "lmarena_matched_category": results.get("lmarena_matched_category"),
        "lmarena_category_match": results.get("lmarena_category_match"),
        "aa_metric_origin": results.get("aa_metric_origin"),
        "aa_intelligence_index_version": results.get("aa_intelligence_index_version"),
        "aa_retired_metrics": results.get("aa_retired_metrics"),
        "aa_quality_floor": results.get("aa_quality_floor"),
        "aa_available_performance_keys": results.get("aa_available_performance_keys"),
        "aa_available_evaluation_key_count": len(results.get("aa_available_evaluation_keys") or []),
    }
    if "aa_top" in results:
        metric = results.get("aa_primary_metric")
        out["aa_top"] = [_project_aa_model_compact(m, metric) for m in (results.get("aa_top") or [])]
        out["lmarena_secondary_top"] = [_project_lm_row_compact(r) for r in (results.get("lmarena_secondary_top") or [])]
    if "matches" in results:
        proj_matches: dict[str, Any] = {}
        for q, m in (results.get("matches") or {}).items():
            aa_hits = [
                {
                    "match_type": h.get("match_type"),
                    "matched_field": h.get("matched_field"),
                    "primary_metric": h.get("primary_metric"),
                    "primary_score": h.get("primary_score"),
                    "detected_effort_variant": h.get("detected_effort_variant"),
                    "model": _project_aa_model_compact(h["model"], h.get("primary_metric")),
                }
                for h in (m.get("aa_primary") or [])
            ]
            best_cat = m.get("lmarena_best_category")
            lm_sec = m.get("lmarena_secondary") or {}
            compact_lm = (
                {best_cat: [_project_lm_row_compact(r) for r in (lm_sec.get(best_cat) or [])[:3]]}
                if best_cat and lm_sec.get(best_cat)
                else {}
            )
            proj_matches[q] = {
                "aa_primary": aa_hits,
                "aa_primary_metric": m.get("aa_primary_metric"),
                "aa_metric_match": m.get("aa_metric_match"),
                "lmarena_secondary": compact_lm,
                "lmarena_best_category": best_cat,
                "lmarena_category_match": m.get("lmarena_category_match"),
                "unranked_in_aa": m.get("unranked_in_aa"),
                "unranked_in_lmarena": m.get("unranked_in_lmarena"),
            }
        out["matches"] = proj_matches
    return out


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
    preference: str = "balanced",
    complexity: str = "medium",
    candidates: list[dict[str, Any]] | None = None,
    recommend: bool = False,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Fetch/refresh AA + LMArena evidence with per-source and per-category TTLs."""
    cpath = _cache_path(home, cache_file)
    existing = load_cache(cpath)

    aa_ttl = aa_ttl_hours if aa_ttl_hours is not None else ttl_hours
    lm_ttl = lmarena_ttl_hours if lmarena_ttl_hours is not None else ttl_hours

    aa_age = _source_age_hours(existing, "artificial_analysis")
    lm_age = _source_age_hours(existing, "lmarena")
    aa_fresh = _source_is_fresh(existing, "artificial_analysis", aa_ttl)

    fetch_cats = list(dict.fromkeys(categories if categories is not None else _resolve_fetch_categories(task_domain, explicit_category)))
    lm_block = _source_block(existing, "lmarena")
    top_ts = existing.get("fetched_at") if isinstance(existing, dict) else None

    if cache_only:
        stale_cats: list[str] = []
    elif refresh:
        stale_cats = list(fetch_cats)
    else:
        stale_cats = [c for c in fetch_cats if not _lm_category_fresh(lm_block, c, lm_ttl, fallback_ts=top_ts)]

    lm_all_fresh = (
        all(_lm_category_fresh(lm_block, c, lm_ttl, fallback_ts=top_ts) for c in fetch_cats)
        if fetch_cats
        else _source_is_fresh(existing, "lmarena", lm_ttl)
    )

    sources_status: dict[str, Any] = {}
    active_cache = existing
    wrote_cache = False
    got_any_new_data = False

    need_aa = not cache_only and (refresh or not aa_fresh)
    need_lm = not cache_only and bool(stale_cats)

    merged: dict[str, Any] = {
        "fetched_at": (existing.get("fetched_at") if isinstance(existing, dict) else None),
        "artificial_analysis": _source_block(existing, "artificial_analysis"),
        "lmarena": dict(lm_block),
    }

    if need_aa:
        aa_res = fetch_artificial_analysis(endpoint=aa_endpoint, timeout=timeout)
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
            got_any_new_data = True
    else:
        sources_status["artificial_analysis"] = {
            "status": "cache_hit" if aa_fresh else "skipped",
            "ttl_hours": aa_ttl,
            "age_hours": aa_age,
            "mode": "cache_only" if cache_only else ("cache_hit" if aa_fresh else "no_cache"),
        }

    if need_lm:
        lm_res = fetch_lmarena(stale_cats, timeout=timeout)
        now_iso = _utcnow().isoformat()
        prev_boards = dict(lm_block.get("leaderboards") or {})
        cat_fetched_at = dict(lm_block.get("category_fetched_at") or {})
        cat_failed_at = dict(lm_block.get("category_failed_at") or {})
        new_boards = lm_res.get("leaderboards") or {}
        got_new_lm = bool(new_boards)
        got_new_fail = False
        refreshed_cats: list[str] = []
        for cat in stale_cats:
            if new_boards.get(cat):
                prev_boards[cat] = new_boards[cat]
                cat_fetched_at[cat] = now_iso
                cat_failed_at.pop(cat, None)
                refreshed_cats.append(cat)
            else:
                cat_failed_at[cat] = now_iso
                got_new_fail = True
        sources_status["lmarena"] = {
            "status": lm_res["status"],
            "errors": lm_res.get("errors"),
            "ttl_hours": lm_ttl,
            "age_hours_before": lm_age,
            "refreshed": got_new_lm,
            "requested_categories": list(fetch_cats),
            "refreshed_categories": refreshed_cats,
            "skipped_categories": [c for c in fetch_cats if c not in stale_cats],
            "circuit_open": bool(lm_res.get("circuit_open")),
        }
        if got_new_lm or got_new_fail:
            merged["lmarena"] = {
                **lm_block,
                **lm_res,
                "leaderboards": prev_boards,
                "category_fetched_at": cat_fetched_at,
                "category_failed_at": cat_failed_at,
                "fetched_at": now_iso if got_new_lm else (lm_block.get("fetched_at") or now_iso),
            }
            wrote_cache = True
            if got_new_lm:
                got_any_new_data = True
    else:
        sources_status["lmarena"] = {
            "status": "cache_hit" if lm_all_fresh else "skipped",
            "ttl_hours": lm_ttl,
            "age_hours": lm_age,
            "mode": "cache_only" if cache_only else ("cache_hit" if lm_all_fresh else "no_cache"),
            "requested_categories": list(fetch_cats),
            "refreshed_categories": [],
            "skipped_categories": list(fetch_cats),
            "circuit_open": False,
        }

    if wrote_cache:
        if got_any_new_data:
            merged["fetched_at"] = _utcnow().isoformat()
        save_cache(cpath, merged)
        active_cache = merged

    if cache_only:
        if existing is None:
            cache_state = "empty"
        else:
            cache_state = "fresh" if (aa_fresh and lm_all_fresh) else "stale"
    else:
        if got_any_new_data:
            cache_state = "fresh"
        elif existing is None:
            cache_state = "empty"
        elif need_aa or need_lm:
            cache_state = "stale_fallback"
        else:
            cache_state = "fresh" if (aa_fresh and lm_all_fresh) else "stale"

    filtered = query_cache(
        active_cache or {},
        queries=queries,
        task_domain=task_domain,
        category=explicit_category,
        top_n=top_n,
    )

    age = _cache_age_hours(active_cache) if active_cache else None
    active_lm = _source_block(active_cache, "lmarena")
    active_top_ts = active_cache.get("fetched_at") if isinstance(active_cache, dict) else None
    lm_cat_freshness: dict[str, dict[str, Any]] = {}
    for cat in fetch_cats:
        has_board = bool((active_lm.get("leaderboards") or {}).get(cat))
        ts_c = (active_lm.get("category_fetched_at") or {}).get(cat)
        if not ts_c and has_board:
            ts_c = active_lm.get("fetched_at") or active_top_ts
        lm_cat_freshness[cat] = {
            "fetched_at": ts_c,
            "age_hours": _ts_age_hours(ts_c),
            "fresh": _lm_category_fresh(active_lm, cat, lm_ttl, fallback_ts=active_top_ts),
        }

    out: dict[str, Any] = {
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
                "categories": lm_cat_freshness,
                "missing_or_stale_categories": [c for c in fetch_cats if not lm_cat_freshness[c]["fresh"]],
            },
        },
        "sources": sources_status,
        "results": filtered,
    }
    if recommend:
        out["recommendation"] = recommend_models(
            active_cache or {},
            candidates=candidates,
            queries=queries,
            task_domain=task_domain,
            preference=preference,
            complexity=complexity,
            explicit_category=explicit_category,
        )
    return out


def main(argv: list[str] | None = None) -> int:
    _configure_std_streams()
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
    parser.add_argument("--compact", action="store_true", help="Emit a compact high-signal projection")
    parser.add_argument("--candidates-json", default=None, help="Path to candidate models JSON (or '-' for stdin)")
    parser.add_argument("--preference", default=None, choices=["balanced", "quality", "fast"], help="Selection preference for deterministic recommendation")
    parser.add_argument("--complexity", default=None, choices=["low", "medium", "high", "frontier"], help="Task complexity for deterministic recommendation")
    parser.add_argument("--timeout", type=float, default=8.0, help="Per-request HTTP timeout in seconds")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser() if args.home else Path.home()
    cfile = Path(args.cache_file).expanduser() if args.cache_file else None

    candidates: list[dict[str, Any]] | None = None
    if args.candidates_json is not None:
        try:
            if args.candidates_json == "-":
                raw_cand = sys.stdin.buffer.read().decode("utf-8", errors="replace")
            else:
                raw_cand = Path(args.candidates_json).read_text(encoding="utf-8", errors="replace")
            candidates = _parse_candidates_json(raw_cand)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(f"Invalid --candidates-json: {exc}", file=sys.stderr)
            return 2

    recommend_flag = any(x is not None for x in (args.candidates_json, args.preference, args.complexity))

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
        preference=args.preference or "balanced",
        complexity=args.complexity or "medium",
        candidates=candidates,
        recommend=recommend_flag,
        timeout=args.timeout,
    )

    if inference:
        result["task_domain_inference"] = inference
    # Build explanation BEFORE compact projection so all disclosure keys remain intact.
    if args.explain:
        result["explanation"] = build_explanation(result, inference)
    if args.compact:
        result["results"] = compact_benchmark_results(result["results"])

    if args.json:
        if args.compact:
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        else:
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
