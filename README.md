# guide

[English](README.md) | [简体中文](README.zh-CN.md)

Installed dozens of skills, staring at a dozen models and multiple reasoning levels, unsure which combination fits your task or how to write the prompt? Just run `/guide` before you start—it picks the best skill, model, and reasoning effort from what you actually have, and hands you a ready-to-paste prompt.

## What `guide` Does

- **Finds the right skill (including hidden manual-only skills)**: Agents omit `disable-model-invocation: true` skills from their system prompt. `guide` scans your workspace and agent skill directories directly so manual skills (like `/implement` or `/grill-me`) are never overlooked.
- **Picks the right model & reasoning effort (zero hallucination)**: Probes your active agent's real available models and reasoning tiers instead of guessing unavailable ones, then ranks them using **Artificial Analysis** task-specific benchmarks (primary) corroborated by **LMArena** sub-leaderboards (secondary) for the best **Quality × Efficiency** fit.
- **Crafts a ready-to-paste precision prompt**: Scans lightweight project context (`AGENTS.md`, manifests, directory layout) and tailors the prompt to both the matched skill and the target reasoning level (`low` / `medium` / `high` / `xhigh` / `max`).
- **Zero third-party dependencies**: Pure Python 3.10+ standard library scripts, with built-in agent tool fallbacks for sandboxed environments.

## See It in Action

**You ask:**

```text
/guide Refactor our OAuth token refresh flow to fix a concurrency race condition without breaking existing sessions.
```

**`guide` replies:**

> **1. Recommended Skill**
> `/diagnosing-bugs` (confirm the race root cause) → `/tdd` *(manual-only)* for a test-first fix.
>
> **2. Recommended Model & Reasoning Level**
> `Claude Opus 4.6` · `high` reasoning *(matched from your available models, `balanced` mode)*
>
> **3. Benchmark Rationale**
> Leads your available models on Artificial Analysis coding and reasoning benchmarks with strong output speed, corroborated by the LMArena `code` leaderboard. `high` reasoning fits a multi-file concurrency fix without paying `max` latency overhead.
>
> **4. Ready-to-Paste Prompt**
> ```text
> /tdd Refactor the OAuth token refresh flow in `src/auth/` to eliminate the concurrent refresh race condition:
> 1. First write a failing concurrency test reproducing two simultaneous expired-token requests triggering duplicate refreshes.
> 2. Implement single-flight / mutex coordination around token refresh while preserving existing session cookies and refresh-token compatibility.
> 3. Run the auth test suite and verify no existing session behavior regresses.
> ```

## Quick Installation

### Option 1: One-Line Install

```bash
npx skills add strange978/guide
```

### Option 2: Git Clone or Manual Copy (Any Agent)

Clone or copy this repository into your agent's skills directory:

```bash
git clone https://github.com/strange978/guide.git ~/.agents/skills/guide
```

Common skill directory paths by agent:

| Agent | Global Path | Project Path |
| :--- | :--- | :--- |
| **Universal / Shared** | `~/.agents/skills/guide` | `.agents/skills/guide` |
| **Claude Code** | `~/.claude/skills/guide` | `.claude/skills/guide` |
| **Codex** | `~/.codex/skills/guide` | `.codex/skills/guide` |
| **Cursor** | `~/.cursor/skills/guide` | `.cursor/skills/guide` |
| **Antigravity** | `~/.agents/skills/guide` or `~/.gemini/skills/guide` | `.agents/skills/guide` |
| **Gemini CLI** | `~/.gemini/skills/guide` | `.gemini/skills/guide` |

## Daily Usage

Invoke via slash command or plain language in any supported agent:

```text
/guide Add rate limiting to our webhook endpoint and make sure retries stay idempotent.
```

Or simply ask:
> *"Which skill, model, and reasoning level should I use for this task, and write the prompt for me?"*

### Preference Modes

- **`balanced` (default)**: Best **Quality × Efficiency** trade-off.
- **`quality`**: Maximum accuracy for hard, high-stakes, or architectural tasks.
- **`fast`**: Minimum latency for quick edits, simple lookups, and rapid iteration.

Just mention `quality` or `fast` in your request whenever you want to override the default.

## Optional Configuration

**`guide` works out of the box—no configuration is required.** The two optional settings below simply make model matching and live benchmark lookups even smoother.

### 1. Personal Model Profile (For UI-Only Agents)

Agents such as Antigravity Desktop/IDE, Claude Code, and Cursor keep their model selector in the UI rather than in a readable local catalog. To let `guide` recommend strictly from the models enabled in your account:

- **Interactive (easiest)**: Just run `/guide` once and answer its quick prompt—it will save `~/.agents/guide/models.json` for you.
- **Manual**: Generate a starter file outside the skill directory, then edit it to list your enabled models and reasoning levels and set `"is_template": false`:

```bash
python scripts/discover_env.py --init-profile
```

Because `~/.agents/guide/models.json` lives outside the skill folder, updating `guide` later will never overwrite your profile.

### 2. Artificial Analysis API Key

Set `ARTIFICIAL_ANALYSIS_API_KEY` in your environment for direct Artificial Analysis API v2 fetches (free-tier keys are supported automatically). Without a key, `guide` still works seamlessly using its local cache (`~/.agents/guide/leaderboard-cache.json`) and live web fallback.

<details>
<summary><strong>Advanced CLI Usage</strong> (direct script commands for power users)</summary>

You can invoke the bundled scripts directly for local discovery, cross-agent skill audits, or domain-aligned benchmark checks (`coding`, `agentic`, `reasoning`, `frontend`, `research`, `math`, `domain_pro`, `writing`, `quick_edit`, `media`):

```bash
# Combined local skill, model, and workspace context discovery (compact + task-ranked)
python scripts/discover_env.py --all --context --compact --task "fix OAuth race condition" --json

# Audit skills across every known agent directory
python scripts/discover_env.py --agent all --skills --compact --json

# Fetch benchmarks for an explicit task domain
python scripts/fetch_benchmarks.py --task-domain coding --json

# Infer the task domain from a description and print the reasoning chain
python scripts/fetch_benchmarks.py --task "fix the race condition in the auth refresh flow" --explain

# Read the local cache only (compact + explanation, no network)
python scripts/fetch_benchmarks.py --cache-only --compact --explain --json

# Deterministic model & effort recommendation for queried models
python scripts/fetch_benchmarks.py --task "fix the auth race" --complexity high --preference balanced --query "Claude Opus 4.6" --compact --json

# Deterministic recommendation against a local candidate catalog JSON
python scripts/fetch_benchmarks.py --candidates-json models.json --task-domain coding --complexity medium --preference balanced --compact --json
```

Cache freshness and network timeouts can be tuned with `--aa-ttl-hours`, `--lmarena-ttl-hours`, and `--timeout`.

</details>

## Tests

```bash
python -m unittest discover -s tests -v
```

All tests run completely offline with isolated temporary directories and mocked HTTP responses—no network access or modifications to your home directory.

## License

MIT
