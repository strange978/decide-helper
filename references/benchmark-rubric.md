# Benchmark Scoring & Selection Rubric (Artificial Analysis Primary + LMArena Secondary)

Reference for Phase 2 domain mapping, deterministic recommendation (`recommend_models`), and cache/freshness rules. **Artificial Analysis (AA)** is the primary ranking source; **LMArena** is secondary cross-verification and near-tie arbitration.

## 1. Task-Domain to Category Mapping

Match the exact category first and fall back along `->` only when a platform or model lacks that sub-leaderboard:

| Task Domain (`--task-domain`) | Artificial Analysis Primary Metrics | LMArena Secondary Category Chain |
| :--- | :--- | :--- |
| **`coding`** | `coding`, `livecodebench`, `scicode`, or discovered coding component (e.g. `terminal_bench` / `frontiercode`) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + Output Speed (`tok/s`) | `code` / `webdev` `->` `text` |
| **`agentic`** | `terminal_bench`, `agentic`, or discovered agentic component `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + TTFT | `agent` `->` `code` `->` `webdev` `->` `text` |
| **`reasoning`** | `artificial_analysis_intelligence_index`, `gpqa`, `hle` `->` `artificial_analysis_engineering_index` | `text` `->` `code` |
| **`frontend`** | `coding` or discovered coding/UI component `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + Speed (`tok/s`) | `webdev` / `vision` `->` `code` `->` `text` |
| **`research`** | `artificial_analysis_intelligence_index`, `long_context`, `hle` | `search` / `document` `->` `text` |
| **`math`** | `artificial_analysis_math_index`, `math`, `aime`, `gpqa` `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` | `text` `->` `code` |
| **`domain_pro`** | Sector indexes (`finance_and_accounting`, `legal`, `healthcare_and_medical`, `strategy_and_ops`, `economics`) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` | `text` |
| **`writing`** | `ifbench`, `artificial_analysis_intelligence_index` + Speed (`tok/s`) | `text` |
| **`quick_edit`** | `performance.median_output_tokens_per_second` subject to `aa_quality_floor = max(40.0, top_intelligence * 0.72)` `->` `artificial_analysis_intelligence_index` | `text` / `code` |
| **`media`** | AA Media leaderboards (via live search) or `artificial_analysis_intelligence_index` for prompt crafting | `text-to-image` / `image-edit` / `text-to-video` / `image-to-video` / `video-edit` `->` `vision` `->` `text` |

### Retired Metrics & `performance_v3`

- **Retired (never cite)**: `artificial_analysis_coding_index` and `artificial_analysis_agentic_index` are permanently null and excluded from every probe chain (`results.aa_retired_metrics` discloses them).
- **Dynamic component discovery**: Before falling back to a generic composite index, `fetch_benchmarks.py` checks `intelligence_index_evaluations` (and available numeric evaluation keys) using token-boundary matching with minimum coverage (`>= max(1, min(3, n_models))`). A discovered component reports `aa_metric_match: "closest_fallback"` and `aa_metric_origin: "discovered_component"`.
- **`performance_v3`**: Legacy `performance` returns `null` from 2026-12-10; `performance_v3` is read first with alias probing, and real keys are echoed in `results.aa_available_performance_keys`.

## 2. Complexity × Preference -> Target Effort Matrix

Exact table used by `recommend_models` (`EFFORT_TARGETS`), then clamped to each candidate's verified `reasoning_levels`:

| Complexity | `balanced` (default) | `quality` | `fast` |
| :--- | :--- | :--- | :--- |
| **`low`** | `low` | `medium` | `low` |
| **`medium`** | `medium` | `high` | `low` |
| **`high`** | `high` | `xhigh` | `medium` |
| **`frontier`** | `xhigh` | `max` | `high` |

## 3. Deterministic Selection Engine (`recommendation`)

Passing `--candidates-json <path|->`, `--preference`, or `--complexity` emits a top-level `recommendation` object:

- **Quality bands**: `fast: 0.80`, `balanced: 0.88`, `quality: 0.95`. Floor = `max(40.0, top_capability * band)`.
- **Ordering**:
  - `high` / `frontier` or `preference == "quality"`: capability-primary `(qualifies, capability, output_tok_s, -ttft_s)`.
  - `low` / `medium` with `balanced` / `fast`: speed-primary `(qualifies, output_tok_s, capability)`.
- **Near-tie arbitration**: On capability-primary ordering only, if top two qualified models are within 2% (`(a - b) / a <= 0.02`) and both have LMArena ranks in the matched category, the better LMArena rank wins (`arbitrated_by: "lmarena_near_tie"`).
- **Divergence**: If another candidate beats `primary` on LMArena by >= 3 ranks or >= 25 Elo, `divergence_note` discloses it while keeping AA primary.
- **Fields**: `basis` (`aa_primary` | `lmarena_only` | `none`), `quality_floor`, `primary`, `runner_up` (next distinct base model, independently clamped), `unranked_candidates`, `arbitrated_by`, `divergence_note`, `audit_trail`.

## 4. `--compact`, Caching & Freshness

- **`--compact`**: Projects `results` to high-signal fields (`primary_score`, `intelligence_index`, `output_tok_s`, `ttft_s`, `price_1m_blended`, `detected_effort_variant`, best LMArena category only, and `aa_available_evaluation_key_count`). `--explain` always runs **before** compact projection so no warnings are lost.
- **Per-category LMArena freshness**: Each category records `category_fetched_at` and `category_failed_at` (1-hour negative cache suppressing retry storms). Switching task domains incrementally fetches only missing or expired categories while preserving existing ones. Inspect `source_freshness.lmarena.categories` and `missing_or_stale_categories`.
- **Bounded concurrency & circuit breaker**: LMArena mirror requests run concurrently (max 8) with a circuit breaker on network/timeout errors (HTTP 4xx/5xx do not trip it), followed by GitHub raw and bounded Hugging Face fallback (max 6). Tune per-request timeout with `--timeout` (default `8.0`s).
- **AA endpoint fallback**: Probes `/api/v2/language/models` (Pro+) then `/api/v2/language/models/free` (Free keys) automatically. AA's Coding Agent page has **no publicly available API**—use `search_web` when its detail is needed.
