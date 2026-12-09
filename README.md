# guide

[English](README.md) | [简体中文](README.zh-CN.md)

A portable, cross-agent skill that inspects all skills available to your current coding agent (both auto-triggerable and `disable-model-invocation: true` manual-only skills), probes your active agent's available models and reasoning levels, evaluates candidates using **Artificial Analysis** and **LMArena** benchmarks, and outputs a precision prompt tailored to both the matched skill and chosen model.

## Why `guide`?

- **Sees manual-only skills**: Agents omit `disable-model-invocation: true` skills from their system prompt. `guide` reads your workspace and agent skill roots directly so manual skills (like `/implement` or `/grill-me`) are never overlooked.
- **Zero-hallucination model discovery**: Reads native catalogs when exposed (e.g., Codex `models_cache.json` / `config.toml`, Antigravity CLI `settings.json`) and guides UI-only agents (Antigravity Desktop/IDE, Claude Code, Cursor) through an external profile (`~/.agents/guide/models.json`) instead of guessing unavailable models.
- **Artificial Analysis first, LMArena second (domain-matched)**: Uses **Artificial Analysis** task-specific benchmarks (Coding, Agentic, Reasoning, Math/Science, Long Context, Sector Indexes, plus output speed `tok/s` and TTFT latency) as the primary ranking source, corroborated by the matching (or closest fallback) **LMArena** sub-leaderboard (`code`, `webdev`, `agent`, `vision`, `search`, `document`, `text`, media tracks) to match **Quality × Efficiency**.
- **Calibrated prompts**: Scans lightweight workspace context (`AGENTS.md`, manifest, layout) and adapts prompt structure to both the target skill and reasoning effort tier (`low` / `medium` / `high` / `xhigh` / `max`).
- **Zero third-party Python dependencies**: Pure Python 3.10+ standard library scripts with built-in agent tool fallbacks for sandboxed environments.

## Quick Installation

### Option 1: Skills Manager / `npx skills`

```bash
# Using Skills Manager CLI
skills-manager-cli skills install https://github.com/strange978/guide.git
skills-manager-cli skills deploy guide --agent antigravity --agent claude_code --agent codex

# Or using skills.sh
npx skills add strange978/guide
```

### Option 2: Manual Install (Any Agent)

Clone or copy this repository folder into your agent's skill directory:

- **Shared / Antigravity / Codex / Cursor**: `.agents/skills/guide` (project) or `~/.agents/skills/guide` (global)
- **Claude Code**: `~/.claude/skills/guide`
- **Codex**: `~/.codex/skills/guide`
- **Cursor**: `~/.cursor/skills/guide`

## Optional Configuration

### 1. User Model Profile (For UI-Only Agents)

Agents such as Antigravity Desktop/IDE and Claude Code do not expose their full UI model selector on disk. Generate a starter profile outside the skill folder (so updates never overwrite it):

```bash
python scripts/discover_env.py --init-profile
```

The generated file starts with `"is_template": true` so unconfirmed example models are never treated as real candidates. Edit `~/.agents/guide/models.json` to list the models and reasoning levels enabled in your account (or set `"is_template": false` to confirm), or answer `guide` on first run and let it save the file for you.

Auto-detection narrows skill discovery to the active host's callable roots. To audit skills across every known agent directory, pass `--agent all`:

```bash
python scripts/discover_env.py --agent all --skills --compact --json
```

### 2. Artificial Analysis API Key (Optional)

Set `ARTIFICIAL_ANALYSIS_API_KEY` in your environment for direct API v2 fetches. Free-tier keys work: the fetcher probes `https://artificialanalysis.ai/api/v2/language/models` (Pro+) first and falls back to `.../models/free` (any key) automatically. Without a key, `guide` falls back cleanly to live web search / AA MCP and its timestamped cache at `~/.agents/guide/leaderboard-cache.json`.

## Usage

Invoke manually or via natural language inside any supported agent:

```text
/guide I need to refactor our OAuth token refresh flow to fix a race condition without breaking existing sessions.
```

Or simply ask:
> *"Which skill, model, and reasoning level should I use for this task, and write the prompt for me?"*

You can also pass a preference override: `quality` (maximum accuracy) or `fast` (minimum latency). Default is `balanced` (Quality × Efficiency).

To run combined discovery or inspect domain-aligned benchmarks directly from the CLI (`coding`, `agentic`, `reasoning`, `frontend`, `research`, `math`, `domain_pro`, `writing`, `quick_edit`, `media`):

```bash
# Combined local skill, model, and workspace context discovery (compact + task-ranked)
python scripts/discover_env.py --all --context --compact --task "fix OAuth race condition" --json

# Explicit task domain
python scripts/fetch_benchmarks.py --task-domain coding --json

# Infer the domain from a task description and print the reasoning chain
python scripts/fetch_benchmarks.py --task "fix the race condition in the auth refresh flow" --explain

# Read the local cache only (compact + explanation, no network)
python scripts/fetch_benchmarks.py --cache-only --compact --explain --json

# Deterministic model & effort recommendation for queried models
python scripts/fetch_benchmarks.py --task "fix the auth race" --complexity high --preference balanced --query "Claude Opus 4.6" --compact --json

# Deterministic recommendation against a local model catalog JSON
python scripts/fetch_benchmarks.py --candidates-json models.json --task-domain coding --complexity medium --preference balanced --compact --json
```

### Benchmark Notes

- **Retired metrics**: Artificial Analysis retired `artificial_analysis_coding_index` and `artificial_analysis_agentic_index`; both return `null` for every model and are never cited. For `coding` / `agentic` / `frontend`, the fetcher discovers real component evaluations from the payload before falling back to the Engineering / Intelligence Index.
- **`performance_v3`**: legacy `performance` returns `null` from 2026-12-10, so output speed and TTFT are read from `performance_v3` first (with legacy fallback and key-alias probing).
- **Per-source & per-category cache TTL**: Artificial Analysis and LMArena each track `fetched_at`, and LMArena tracks per-category `category_fetched_at` / `category_failed_at` so switching task domains incrementally fetches only missing or expired categories. Tune with `--aa-ttl-hours`, `--lmarena-ttl-hours`, and `--timeout`.

## Repository Layout

```text
guide/
├── SKILL.md                        # Core router workflow & instructions
├── scripts/
│   ├── discover_env.py             # Cross-agent skill, model & workspace context probe
│   └── fetch_benchmarks.py         # Artificial Analysis + LMArena fetcher, cache & recommender
├── references/
│   ├── agent-discovery.md          # Per-agent discovery paths & sandbox fallbacks
│   ├── model-profile-guide.md      # ~/.agents/guide/models.json schema & template lifecycle
│   ├── benchmark-rubric.md         # Domain mapping & Quality x Efficiency rubric
│   └── prompt-patterns.md          # Skill & reasoning-tier prompt templates
├── tests/
│   ├── test_discover_env.py
│   ├── test_fetch_benchmarks.py
│   └── test_docs_contract.py
├── .github/workflows/
│   ├── tests.yml                   # Unit tests on Ubuntu Python 3.10–3.13 + Windows Python 3.12
│   └── release.yml                 # GitHub Release on v* tags
├── README.md
├── README.zh-CN.md
└── LICENSE
```

## Development & Tests

```bash
python -m unittest discover -s tests -v
```

All tests use isolated temporary directories and mocked HTTP responses—no network access or real home directory modifications required. GitHub Actions runs the same suite on Ubuntu Python 3.10–3.13 + Windows Python 3.12; pushing a `v*` tag publishes a GitHub Release.

### Versioning

Release versions come from the **git tag**; the repository carries no version file. The release workflow accepts only strict SemVer tags:

- Format: `vMAJOR.MINOR.PATCH` — e.g. `v0.2.0`. No leading zeros, no extra segments, no suffix (`v1.2`, `v01.2.3`, `v1.2.3-beta`, `vtest` are all rejected and publish nothing).
- **While the project is pre-formal, only `v0.x.y` tags are accepted.** A `v1.0.0`+ tag fails with an explicit error.
- Major versions are gated by the `ALLOW_MAJOR` switch at the top of `.github/workflows/release.yml` (`"0"` = pre-formal only). Flip it to `"1"` **only** when a formal release is intended; after that, `v1.0.0`+ tags are accepted and the gate can stay open.

Bump rules: **patch** for fixes with no new flags or fields, **minor** for backward-compatible features (new CLI flags, additive JSON fields), **major** for breaking contract changes (renamed or removed JSON fields, removed flags).

## License

MIT
