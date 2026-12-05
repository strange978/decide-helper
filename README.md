# decide-helper

[English](README.md) | [简体中文](README.zh-CN.md)

A portable, cross-agent skill that inspects all skills available to your current coding agent (both auto-triggerable and `disable-model-invocation: true` manual-only skills), probes your active agent's available models and reasoning levels, evaluates candidates using **Artificial Analysis** and **LMArena** benchmarks, and outputs a precision prompt tailored to both the matched skill and chosen model.

## Why `decide-helper`?

- **Sees manual-only skills**: Agents omit `disable-model-invocation: true` skills from their system prompt. `decide-helper` reads your workspace and agent skill roots directly so manual skills (like `/implement` or `/grill-me`) are never overlooked.
- **Zero-hallucination model discovery**: Reads native catalogs when exposed (e.g., Codex `models_cache.json` / `config.toml`, Antigravity CLI `settings.json`) and guides UI-only agents (Antigravity Desktop/IDE, Claude Code, Cursor) through an external profile (`~/.agents/decide-helper/models.json`) instead of guessing unavailable models.
- **Artificial Analysis first, LMArena second (domain-matched)**: Uses **Artificial Analysis** task-specific benchmarks (Coding, Agentic, Reasoning, Math/Science, Long Context, Sector Indexes, plus output speed `tok/s` and TTFT latency) as the primary ranking source, corroborated by the matching (or closest fallback) **LMArena** sub-leaderboard (`code`, `webdev`, `agent`, `vision`, `search`, `document`, `text`, media tracks) to match **Quality × Efficiency**.
- **Calibrated prompts**: Scans lightweight workspace context (`AGENTS.md`, manifest, layout) and adapts prompt structure to both the target skill and reasoning effort tier (`low` / `medium` / `high` / `xhigh` / `max`).
- **Zero third-party Python dependencies**: Pure Python 3.10+ standard library scripts with built-in agent tool fallbacks for sandboxed environments.

## Quick Installation

### Option 1: Skills Manager / `npx skills`

```bash
# Using Skills Manager CLI
skills-manager-cli skills install https://github.com/<your-username>/decide-helper.git
skills-manager-cli skills deploy decide-helper --agent antigravity --agent claude_code --agent codex

# Or using skills.sh
npx skills add <your-username>/decide-helper
```

### Option 2: Manual Install (Any Agent)

Clone or copy this repository folder into your agent's skill directory:

- **Shared / Antigravity / Codex / Cursor**: `.agents/skills/decide-helper` (project) or `~/.agents/skills/decide-helper` (global)
- **Claude Code**: `~/.claude/skills/decide-helper`
- **Codex**: `~/.codex/skills/decide-helper`
- **Cursor**: `~/.cursor/skills/decide-helper`

## Optional Configuration

### 1. User Model Profile (For UI-Only Agents)

Agents such as Antigravity Desktop/IDE and Claude Code do not expose their full UI model selector on disk. Generate a starter profile outside the skill folder (so updates never overwrite it):

```bash
python scripts/discover_env.py --init-profile
```

Then edit `~/.agents/decide-helper/models.json` to list the models and reasoning levels enabled in your account, or simply answer `decide-helper` on first run and let it save the file for you.

### 2. Artificial Analysis API Key (Optional)

Set `ARTIFICIAL_ANALYSIS_API_KEY` in your environment for direct API v2 fetches (`https://artificialanalysis.ai/api/v2/language/models`). Without a key, `decide-helper` falls back cleanly to live web search / AA MCP and its timestamped cache at `~/.agents/decide-helper/leaderboard-cache.json`.

## Usage

Invoke manually or via natural language inside any supported agent:

```text
/decide-helper I need to refactor our OAuth token refresh flow to fix a race condition without breaking existing sessions.
```

Or simply ask:
> *"Which skill, model, and reasoning level should I use for this task, and write the prompt for me?"*

You can also pass a preference override: `quality` (maximum accuracy) or `fast` (minimum latency). Default is `balanced` (Quality × Efficiency).

To inspect domain-aligned benchmarks directly from the CLI (`coding`, `agentic`, `reasoning`, `frontend`, `research`, `math`, `domain_pro`, `writing`, `quick_edit`, `media`):

```bash
python scripts/fetch_benchmarks.py --task-domain coding --json
```

## Repository Layout

```text
decide-helper/
├── SKILL.md                        # Core router workflow & instructions
├── scripts/
│   ├── discover_env.py             # Cross-agent skill & model/reasoning probe
│   └── fetch_benchmarks.py         # Artificial Analysis + LMArena fetcher & cache
├── references/
│   ├── agent-discovery.md          # Per-agent discovery paths & sandbox fallbacks
│   ├── model-profile-guide.md      # ~/.agents/decide-helper/models.json schema
│   ├── benchmark-rubric.md         # Domain mapping & Quality x Efficiency rubric
│   └── prompt-patterns.md          # Skill & reasoning-tier prompt templates
├── tests/
│   ├── test_discover_env.py
│   └── test_fetch_benchmarks.py
├── README.md
├── README.zh-CN.md
└── LICENSE
```

## Development & Tests

```bash
python -m unittest discover -s tests -v
```

All tests use isolated temporary directories and mocked HTTP responses—no network access or real home directory modifications required.

## License

MIT
