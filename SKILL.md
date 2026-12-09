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

## Core Invariants

- **Zero fabrication**: Never invent skills, models, reasoning levels, or benchmark scores.
- **Security boundary**: Never read credentials, tokens, or host state (`auth.json`, `.env*`, `credentials.json`, `tokens.json`, `secrets.json`, `oauth.json`, `*.key`, `*.pem`, `*.p12`, `*.pfx`, protected `config.json`, `*.pbtxt`).
- **Retired AA metrics**: Never cite `artificial_analysis_coding_index` or `artificial_analysis_agentic_index` (retired / always `null`).
- **Anti-bot boundary**: Never bypass Cloudflare or CAPTCHA on `lmarena.ai`.
- **Minimal round-trips**: Run discovery once in Phase 1 and benchmarks once in Phase 2; open reference docs only when a gate or fallback triggers.

## Phase 1 — Local Discovery & Context

Run one combined discovery call first:

```bash
python scripts/discover_env.py --all --context --compact --task "<user task>" --json
```

- **Agent scoping**: Auto-detection narrows skills to those actually callable in the detected host (which may return fewer skills than a cross-agent scan). Pass `--agent <name>` to override detection, or `--agent all` to audit every known agent's skill roots.
- **Sandbox fallback**: If shell access outside the workspace is blocked or `python` is unavailable, read [references/agent-discovery.md](references/agent-discovery.md) and inspect the active agent's non-credential paths directly.
- **Skill modes** (exclude `guide` itself):
  - `[auto]`: `disable-model-invocation` absent/`false`; invoke naturally or via `/<name>` (`$<name>` in Codex).
  - `[manual-only]`: `disable-model-invocation: true`; omitted from agent system prompts, requires explicit `/<name>` (or `$<name>`).
  - `[agent-only]`: `user-invocable: false`; agent-triggered only, never write a slash command.
  - **`Native Execution (no dedicated skill)`**: Choose this when no installed skill fits cleanly.
- **Skill selection**: Pick **1 primary skill** by workflow fit (`relevance_rank` is a hint only — never ignore unranked skills). Read its full `SKILL.md` via `path`.
- **Model coverage gate**: Check `models.coverage` and `models.profile_is_template`:
  - `complete` (`profile_is_template: false`): Use the verified catalog plus any session-visible active model.
  - `partial`, `profile_required`, or `profile_is_template: true`: Unconfirmed starter examples are never valid candidates. Follow [references/model-profile-guide.md](references/model-profile-guide.md) to confirm real models/effort tiers (and offer to save `~/.agents/guide/models.json`) before recommending a model.

## Phase 2 — Benchmark Evidence & Deterministic Selection

Run one domain-aligned benchmark and recommendation call:

```bash
python scripts/fetch_benchmarks.py --task "<user task>" --complexity <low|medium|high|frontier> --preference <balanced|quality|fast> --query "<model1>" --query "<model2>" --compact --explain --json
# Or pipe/pass the verified model catalog directly:
python scripts/fetch_benchmarks.py --candidates-json <models.json|-> --task "<user task>" --complexity <tier> --preference <pref> --compact --explain --json
```

- **Source hierarchy**: **Artificial Analysis** is primary; **LMArena** is secondary (breaks near-ties within 2% on capability-primary ordering and cross-checks human preference; AA wins on disagreement). Read [references/benchmark-rubric.md](references/benchmark-rubric.md) when you need detailed domain mappings or fallback rules.
- **Required disclosures**: Surface `aa_primary_metric`, `aa_metric_match` (`exact` | `closest_fallback` | `unranked`), `aa_metric_origin` (`declared` | `discovered_component` | `generic_fallback` | `none`), `lmarena_matched_category` / `lmarena_category_match`, `source_freshness`, and any `divergence_note` or `unranked_candidates`.
- **Network / API fallbacks**: Use `search_web` or an Artificial Analysis MCP server when `ARTIFICIAL_ANALYSIS_API_KEY` is unset (`skipped_no_api_key`), when the sandbox blocks network access or returns stale/empty results, or when AA's Coding Agent leaderboard detail is needed (that page has **no publicly available API**).
- **Complexity × Preference -> Target Effort** (clamped to the chosen model's verified `reasoning_levels`):

| Complexity | `balanced` (default) | `quality` | `fast` |
| :--- | :--- | :--- | :--- |
| `low` | `low` | `medium` | `low` |
| `medium` | `medium` | `high` | `low` |
| `high` | `high` | `xhigh` | `medium` |
| `frontier` | `xhigh` | `max` | `high` |

## Phase 3 — Prompt Assembly & Handoff

Assemble the prompt directly (read [references/prompt-patterns.md](references/prompt-patterns.md) if you need templates or agent switch commands):
- `[manual-only]`: Start the prompt with the exact trigger command (`/<skill>` or `$<skill>`).
- `[agent-only]`: Never include a slash command; describe the task so the agent triggers it naturally.
- `[auto]` / `Native Execution`: Name the `[auto]` skill explicitly, or write a crisp self-contained brief for native execution.
- **Multi-stage tasks**: Output only the **Stage 1** prompt; list follow-up stage skills separately.
- **Verification gate**: Bind `Verification / Done When` to real commands discovered in Phase 1 `workspace_context.manifests` (never invent test/build commands).
- **Effort calibration**: Outcome, invariants, and verification gates for `high`/`xhigh`/`max`; explicit step checklist and output schema for `low`/`medium`.

Deliver the **Decision & Handoff Report** in the user's language with four sections:
1. **Recommended Skill**: Name, `[auto]` / `[manual-only]` / `[agent-only]` / `Native` badge, invocation syntax, fit rationale, and optional next-stage skills.
2. **Recommended Model & Reasoning Level**: Exact model, clamped effort tier, runner-up, and how to switch in the active agent.
3. **Benchmark Evidence (Artificial Analysis Primary + LMArena Secondary)**: Exact AA metric/origin/match status, score + speed/TTFT, corroborating LMArena category/rank, any divergence note, per-source timestamps, and unranked/retired-metric disclosures.
4. **Ready-to-Use Prompt**: One single fenced copyable prompt block.

**In-place execution rule**: Ask *"Should I run this now?"* only when the current session's active model and reasoning effort already match the recommendation **and** the chosen skill is not `[manual-only]`. Otherwise stop after delivering the handoff report.
