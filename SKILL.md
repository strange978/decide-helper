---
name: guide
description: >-
  Match a task to the best available skill (including manual-only skills),
  select the optimal model and reasoning effort using Artificial Analysis and
  LMArena benchmarks, and craft a precision prompt. Trigger when the user asks
  which skill, model, or reasoning level to use, or asks to route or optimize a
  task prompt before starting work.
---

# Guide

Route a task to the highest-impact `(skill, model, reasoning_effort, prompt)` tuple grounded in the user's real local environment and live benchmark evidence. Reply in the user's language.

## Workflow

Execute these six steps in order. Do not fabricate installed skills, available models, or benchmark scores.

### Step 1: Inventory All Available Skills (Auto + Manual-Only)

Run the local skill scanner first:

```bash
python scripts/discover_env.py --skills --json
```

If shell access outside the workspace is blocked by a sandbox or `python` is unavailable, inspect the active agent's skill locations directly using your built-in file-reading and directory tools per [references/agent-discovery.md](references/agent-discovery.md).

Classify every discovered `SKILL.md` (excluding `guide` itself):
- `[auto]`: `disable-model-invocation` absent or `false`.
- `[manual-only]`: `disable-model-invocation: true` (omitted from agent system prompts; requires explicit `/skill` or `$skill` invocation).
- `[agent-only]`: `user-invocable: false`.

Record each skill's exact invocation syntax, `scope` (`workspace` > `global` > `builtin`), and `description`.

**Done when**: Every accessible skill root for the active agent is inventoried (including manual-only skills), and any unreadable path is recorded explicitly.

### Step 2: Probe Available Models and Reasoning Levels

Run the model catalog probe:

```bash
python scripts/discover_env.py --models --json
```

If shell reads to home config directories fail in a sandbox, inspect the readable non-credential files listed in [references/agent-discovery.md](references/agent-discovery.md) directly with `read_file`. Never read credential or auth files (`auth.json`, `.secret.key`, protected `config.json`, state blobs).

Check `coverage` in the result:
- **`complete`**: Use the verified `(model, reasoning_levels)` catalog plus any currently active session model visible in context.
- **`partial` or `profile_required`** (common in UI-only agents such as Antigravity Desktop/IDE or Claude Code when `~/.agents/guide/models.json` is missing):
  1. Combine any session-visible active model with `~/.agents/guide/models.json` if present.
  2. If no verified model catalog exists for the active agent, follow [references/model-profile-guide.md](references/model-profile-guide.md) to ask the user to confirm or paste the models and reasoning levels enabled in their UI selector before selecting a model. Offer to save their confirmed list to `~/.agents/guide/models.json` (outside the skill directory) for future runs.

**Done when**: Every candidate `(model, reasoning_effort)` pair comes strictly from verified config files, active session context, or user confirmation.

### Step 3: Lightweight Context Scan and Skill Match

Inspect the workspace lightly before choosing a skill or writing a prompt:
- Read `AGENTS.md`, `CLAUDE.md`, or `README.md` if present.
- Inspect the primary project manifest (`package.json`, `pyproject.toml`, `Cargo.toml`, etc.), `git status --short`, and top-level layout.

Select **1 primary best-fit skill** from the Step 1 inventory based on actual workflow fit (not superficial keyword overlap):
- When a specialized skill clearly improves quality or safety, select it and read its full `SKILL.md` to capture its exact inputs, prerequisites, and workflow constraints.
- When no installed skill fits cleanly, explicitly select **`Native Execution (no dedicated skill)`**.
- When a task spans distinct sequential phases, recommend the Stage-1 primary skill now and list optional follow-up skills separately.

**Done when**: One primary execution path is chosen and, if a skill was selected, its `SKILL.md` has been read.

### Step 4: Gather Artificial Analysis (Primary) and LMArena (Secondary) Evidence

First classify the user's task domain (`coding`, `agentic`, `reasoning`, `frontend`, `research`, `math`, `domain_pro`, `writing`, `quick_edit`, or `media`) per [references/benchmark-rubric.md](references/benchmark-rubric.md). Pass `--task-domain <domain>` explicitly, or let the script infer it from a free-form description and then sanity-check the result:

```bash
python scripts/fetch_benchmarks.py --task-domain <domain> --json
# or infer the domain from the task text (explicit --task-domain always wins):
python scripts/fetch_benchmarks.py --task "<user task description>" --explain --json
```

Pass `--query "<model>"` for each candidate model name when filtering large payloads, or inspect top-N entries for that domain. Add `--explain` to get the selection reasoning chain, and `--cache-only` to read the local cache without network calls.

Read these fields from the result:
- `results.aa_primary_metric` / `results.aa_metric_match` — which AA metric was used and whether it is `exact`, `closest_fallback`, or `unranked`.
- `results.aa_metric_origin` — `declared`, `discovered_component`, `generic_fallback`, or `none`.
- `results.aa_retired_metrics` — retired AA metrics that must never be cited (see below).
- `results.aa_available_evaluation_keys` / `results.aa_available_performance_keys` — the real keys present in the payload.
- `source_freshness` — per-source `age_hours`, `fetched_at`, and `ttl_hours`.
- `sources.artificial_analysis.endpoint` / `endpoint_attempts` — which AA route produced the data.

**Never cite `artificial_analysis_coding_index` or `artificial_analysis_agentic_index`**: Artificial Analysis retired both indexes and they return `null` for every model. For `coding` / `agentic` / `frontend`, rely on a discovered component evaluation or the Engineering / Intelligence Index, and disclose the fallback.

Supplement or fall back to live web search (`search_web`) or an installed Artificial Analysis MCP server when:
- `ARTIFICIAL_ANALYSIS_API_KEY` is unset (`skipped_no_api_key`),
- `fetch_benchmarks.py` hits a network-restricted sandbox or returns stale/empty results,
- AA's Coding Agent leaderboard detail is needed (that page states **no publicly available API**), or
- A candidate model or exact task sub-leaderboard is missing from the local cache.

When searching live, query **Artificial Analysis** task-specific leaderboards first (Coding / Coding Agent / Reasoning / Math & Science / Long Context / Industry Indexes + effort variants + speed/latency), then query the matching (or closest) **LMArena** category (`code`, `webdev`, `agent`, `vision`, `search`, `document`, `text`, or media tracks). Respect anti-bot boundaries—never attempt to bypass Cloudflare or CAPTCHA checks on `lmarena.ai`.

**Done when**: Task-matched Artificial Analysis (primary) and LMArena (secondary) data for the candidate models are gathered, or exact category fallbacks, staleness, and data gaps are documented.

### Step 5: Select Optimal Model and Reasoning Level

Apply the AA-primary, LMArena-secondary **Quality × Efficiency** rubric in [references/benchmark-rubric.md](references/benchmark-rubric.md):
1. Lock the task domain, exact or closest benchmark category on both platforms, complexity (`low` / `medium` / `high` / `frontier`), and blast radius.
2. Qualify and rank candidate models from Step 2 **primarily on Artificial Analysis** task-matched capability scores (and effort-variant evaluations when published) alongside speed/latency (`tok/s`, TTFT). Label every lookup `exact`, `closest_fallback`, `alias-mapped`, or `unranked`, and state `aa_metric_origin` when the metric was a discovered component or a generic fallback.
3. Use the matching **LMArena** category as secondary cross-verification: break near-ties on AA, supplement models unranked in AA, and surface any preference divergence (defaulting to AA when the two disagree).
4. Respect the user's explicit preference if given (`balanced` by default; `quality` or `fast` overrides allowed), reserving `high`/`xhigh`/`max` for deep architecture, subtle debugging, or high-risk work and `medium`/`low` for bounded routine execution.

**Done when**: One primary `(model, reasoning_effort)` recommendation and a ranked runner-up are justified primarily by task-matched Artificial Analysis metrics and corroborated by LMArena (with explicit category/gap notes).

### Step 6: Craft Precision Prompt and Deliver Handoff Report

Shape the prompt using [references/prompt-patterns.md](references/prompt-patterns.md):
- Prepend the exact invocation trigger if the matched skill is `[manual-only]` (e.g., `/implement ...` or `$grill-me ...`).
- Embed verified workspace paths, commands, constraints, and checkable acceptance criteria discovered in Step 3.
- Calibrate prompt density to the chosen reasoning tier (concise goal, invariants, and verification gates for `high`/`xhigh`/`max`; explicit step checklist and output schema for `low`/`medium`).
- If critical user requirements remain ambiguous, list a short `[Assumptions to Confirm]` block inside the prompt or clarify before execution.

Present the final **Decision & Handoff Report** in the user's language with these four sections:
1. **Recommended Skill**: Name, `[auto]` / `[manual-only]` / `Native` badge, exact invocation syntax, fit rationale, and optional next-stage skills.
2. **Recommended Model & Reasoning Level**: Exact model name, reasoning effort tier, runner-up alternative, and how to switch in the active agent.
3. **Benchmark Evidence (Artificial Analysis Primary + LMArena Secondary)**: Exact AA category/metric used (including any closest-category fallback and `aa_metric_origin`), AA rank/score & speed/latency, corroborating LMArena category & rank/Elo, divergence notes if any, per-source data timestamp, and any unranked/alias/retired-metric disclosures.
4. **Ready-to-Use Prompt**: A single fenced copyable prompt block.

**In-place execution rule**: Ask *"Should I run this now?"* only when the current session's active model and reasoning effort already match your recommendation **and** the chosen path does not require `[manual-only]` invocation. Otherwise, stop after delivering the handoff report so the user can switch model/effort or invoke the manual skill cleanly.
