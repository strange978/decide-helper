# Benchmark Scoring & Selection Rubric (Artificial Analysis Primary + LMArena Secondary)

Use this rubric in Steps 4 and 5 to turn task-matched benchmark evidence and task complexity into an optimal `(model, reasoning_effort)` decision. **Artificial Analysis (AA)** is the primary ranking source; **LMArena** serves as secondary cross-verification and tie-breaking evidence. Always match the most specific leaderboard category for the task rather than relying solely on overall rankings.

## 1. Task-Domain to Category Mapping (With Closest Fallbacks)

Select the domain that best matches the user's task, then pull **exact** category metrics first and fall back along the `->` chain only when a platform or model lacks that exact sub-leaderboard:

| Task Domain (`--task-domain`) | Artificial Analysis Primary Category & Metrics | LMArena Secondary Category & Fallback Chain |
| :--- | :--- | :--- |
| **`coding`** (Software Dev / Debugging) | **Coding / Coding Agent** (`coding`, LiveCodeBench, SciCode, or a discovered Intelligence-Index coding component such as Terminal-Bench / FrontierCode) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + Output Speed (`tok/s`) | `code` (mirror) / `webdev` (HF) `->` `text` (Coding / Hard Prompts) |
| **`agentic`** (Multi-File Agent / Tool Use) | **Agentic Work / Tool Use / Coding Agent** (`terminal_bench`, `agentic`, or a discovered agentic component) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + TTFT / time per task | `agent` (HF `agent`, `agent_bash_reliability`, `agent_steerability`) `->` `code` `->` `text` |
| **`reasoning`** (Architecture / Deep Planning) | **Reasoning & Intelligence Index** (`artificial_analysis_intelligence_index`, GPQA, Humanity's Last Exam; compare effort variants when published) `->` `artificial_analysis_engineering_index` | `text` (Hard Prompts) `->` `code` |
| **`frontend`** (UI / WebDev / Visual Code) | **Coding + Multimodal / Vision** (`coding`, UI/frontend coding capability, or a discovered coding component) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` + Speed (`tok/s`) | `webdev` / `vision` `->` `code` `->` `text` |
| **`research`** (Deep Research / Long Context) | **Long Context + Search / Knowledge** (`artificial_analysis_intelligence_index`, long-context retrieval, HLE) | `search` / `document` `->` `text` |
| **`math`** (Math & Formal Logic) | **Math & Science** (`math`, AIME, GPQA, Reasoning variants) `->` `artificial_analysis_engineering_index` `->` `artificial_analysis_intelligence_index` | `text` (Math / Hard Prompts) `->` `code` |
| **`domain_pro`** (Finance / Legal / Medical / Ops) | **Sector Capability Indexes** (`finance_and_accounting`, `legal`, `healthcare_and_medical`, `strategy_and_ops`, `economics`) `->` `artificial_analysis_intelligence_index` | `text` (Hard Prompts / Overall) |
| **`writing`** (Docs / Slides / Copywriting) | **Instruction Following + Intelligence Index** (`ifbench`, faithfulness, `artificial_analysis_intelligence_index`) + Speed (`tok/s`) + Cost | `text` (Style-Controlled / Creative Writing) |
| **`quick_edit`** (Simple Edits / Summaries) | **Throughput & Latency** (`performance_v3` output speed, TTFT latency) above baseline `artificial_analysis_intelligence_index` floor | `text` / `code` (baseline sanity check) |
| **`media`** (Image / Video Generation or Editing) | **AA Image / Video & Media Leaderboards** (or `artificial_analysis_intelligence_index` if only crafting prompts) | `text-to-image` / `image-edit` / `text-to-video` / `image-to-video` / `video-edit` `->` `vision` `->` `text` |

### Retired Artificial Analysis Metrics (Never Use)

`artificial_analysis_coding_index` and `artificial_analysis_agentic_index` are **permanently retired** — Artificial Analysis no longer publishes a Coding Index or an Agentic Index, and both fields return `null` for every model. They are excluded from every probe chain and never reported as a metric. `fetch_benchmarks.py` echoes the retired keys in `results.aa_retired_metrics` so the report can disclose them.

For `coding` / `agentic` / `frontend`, the script instead **discovers real component evaluations** from the payload (e.g. Intelligence Index v5 coding components) before falling back to a broad composite index. Check these additive fields in `--json` output:

- `results.aa_metric_origin`: `declared` | `discovered_component` | `generic_fallback` | `none`
- `results.aa_intelligence_index_version`: the index version the scores belong to
- `results.aa_available_evaluation_keys`: evaluation keys that actually carry a numeric score
- `results.aa_available_performance_keys`: the real `performance_v3` / `performance` keys present

`results.aa_metric_match` and `results.lmarena_category_match` keep their published contract values (`exact` | `closest_fallback` | `unranked`). A discovered component is reported as `closest_fallback` with `aa_metric_origin = discovered_component`.

### Performance Metrics (`performance_v3`)

Legacy `performance` returns `null` for every field from **2026-12-10**. Always read `performance_v3` first; the script falls back to legacy `performance` only while it still carries data. Artificial Analysis does not publish a field-level schema for `performance_v3`, so the script probes several plausible key spellings and echoes the keys actually present in `results.aa_available_performance_keys` rather than hardcoding a guess.

## 2. Complexity & Reasoning Effort Matrix

Default preference is **`balanced`** (best quality-per-time without wasteful over-thinking). Override when the user asks for **`quality`** or **`fast`**.

| Task Complexity | Characteristics | Default (`balanced`) Effort | `quality` Override | `fast` Override |
| :--- | :--- | :--- | :--- | :--- |
| **Low** | Single-file edit, formatting, boilerplate, quick lookup, summary | `low` (or `medium` if only medium+ exists) | `medium` | `low` |
| **Medium** | Multi-file feature with clear spec, unit tests, standard bugfix, UI component | `medium` (upgrade to `high` for tricky state) | `high` | `low` / `medium` |
| **High** | Concurrency/race bug, cross-module refactor, architecture design, migration | `high` | `xhigh` / `max` | `medium` |
| **Frontier** | Ambiguous multi-system design, deep security audit, hard algorithmic debugging | `xhigh` (or `max` if supported) | `max` (or highest available) | `high` |

Clamp any selected reasoning effort to the tiers actually supported by the chosen model in Step 2.

## 3. AA-Primary, LMArena-Secondary Selection Algorithm

1. **Category Lock & Alias Normalization**:
   - Determine the target `task_domain` and verify which exact category (or closest fallback) is available on Artificial Analysis and LMArena.
   - Normalize available model IDs from Step 2 (`match_type`: `exact` | `normalized` | `family_hint` | `unranked`) and category match status (`exact` vs `closest_fallback`). Never invent scores.
2. **Primary Qualification & Ranking (Artificial Analysis)**:
   - Rank candidate models primarily on the task-matched Artificial Analysis score (preferring the matching reasoning-effort variant when AA publishes multiple variants such as High vs Medium).
   - For **Low / Medium** tasks: among models clearing the AA domain quality threshold, prioritize faster Output Speed (`tok/s`) and lower TTFT from AA paired with `low` or `medium` effort.
   - For **High / Frontier** tasks: prioritize top AA task-matched score and Intelligence/Reasoning capability first, paired with `high`/`xhigh`/`max`; use AA speed as secondary tie-breaker.
3. **Secondary Cross-Verification & Arbitration (LMArena)**:
   - Check the matching (or closest fallback) LMArena category rank/Elo for the top AA candidates:
     - **Near-tie on AA**: Use LMArena's matching category Elo/rank to break the tie.
     - **Missing on AA**: When a candidate model is unranked on AA (or missing the relevant sub-evaluation), use LMArena's matching category as provisional evidence and disclose the AA gap.
     - **Disagreement between AA and LMArena**: Keep **Artificial Analysis** as the primary winner by default (especially for technical, coding, agentic, and reasoning tasks), and briefly note LMArena's contrasting human-preference rank in the report.
4. **Always Provide a Runner-Up**: Name one backup `(model, reasoning_effort)` (e.g., faster fallback when primary latency/quota is tight, or deeper reasoning fallback if the task turns out harder).

## 4. Data Source & Freshness Rules

- **Artificial Analysis (Primary)**: Official API v2. `GET /api/v2/language/models` is **Pro/Commercial only** (Free keys receive HTTP 403); `GET /api/v2/language/models/free` accepts **any** valid key and returns the public subset of fields. `fetch_benchmarks.py` probes the full route first and falls back to `/free` automatically — check `sources.artificial_analysis.endpoint` and `endpoint_attempts` to disclose which route produced the data. AA MCP (`mcp.artificialanalysis.ai`) or `search_web` targeting `artificialanalysis.ai/leaderboards` remain valid supplements. Note that AA's Coding Agent leaderboard page states **"No publicly available API"**, so sub-leaderboard detail must come from web search rather than an API call.
- **LMArena (Secondary)**: Public JSON mirror (`api.wulong.dev/arena-ai-leaderboards/v1/leaderboard`), GitHub snapshot, official Hugging Face `lmarena-ai/leaderboard-dataset` (`text`, `webdev`, `agent`, `vision`, `search`, `document`, media configs), or `search_web` targeting `lmarena.ai` / `arena.ai`. Never scrape past Cloudflare challenges. Row-level `category` may differ from the requested board (e.g. `overall`); verify before citing ranks.
- **Per-source cache TTL**: Each source block stores its own `fetched_at`, so an expired Artificial Analysis block is refreshed without re-downloading LMArena (and vice versa). Tune with `--aa-ttl-hours` / `--lmarena-ttl-hours` (both default to `--ttl-hours`). Inspect `source_freshness` in the JSON output.
- **Disclosure**: Always print the benchmark retrieval timestamp (`fetched_at`, or `source_freshness.*.fetched_at` per source), exact AA metric/category used, `aa_metric_origin`, exact LMArena category used, any closest-category fallback, and any `unranked` model caveats. Use `--explain` to emit the full reasoning chain.
