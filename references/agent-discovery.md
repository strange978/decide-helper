# Cross-Agent Discovery Reference

Use this reference when `scripts/discover_env.py` cannot execute or when a terminal sandbox blocks reading outside the workspace (for example on Windows Antigravity, where `read_file` can still inspect non-protected files even when `run_command` denies home-directory access).

## 1. Security Boundary (Never Read)

Skip credential, token, and protected host state files at all times:
- `auth.json`, `auth.json.lock`, `.secret.key`
- `~/.gemini/config/config.json`
- `~/.gemini/antigravity/antigravity_state.pbtxt`, `~/.gemini/antigravity-cli/jetski_state.pbtxt`

## 2. Skill Locations by Active Agent

Always walk from `cwd` up to the repository root (`.git`) first, then check global roots. Higher-precedence entries override lower-precedence entries with the same skill `name`.

| Agent | Workspace Roots (CWD -> Repo Root) | Global & Plugin Roots | Built-in Root |
| :--- | :--- | :--- | :--- |
| **Antigravity App / IDE** | `.agents/skills`, `.agent/skills`, `_agents/skills`, `_agent/skills`, `.gemini/skills`, `.agents/skills.json`, `.agents/plugins/*/skills` | `~/.gemini/config/skills.json`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.agents/skills`, `~/.gemini/config/plugins/*/skills` | `~/.gemini/antigravity/builtin/skills` |
| **Antigravity CLI (`agy`)** | `.agents/skills`, `.agent/skills`, `.gemini/skills`, `.agents/skills.json` | `~/.gemini/config/skills.json`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.agents/skills` | `~/.gemini/antigravity-cli/builtin/skills` |
| **Codex** | `.agents/skills`, `.codex/skills` | `~/.codex/skills`, `~/.agents/skills`, `~/.codex/plugins/*/skills` | `~/.codex/skills/.system` (if present) |
| **Claude Code** | `.claude/skills`, `.agents/skills` | `~/.claude/skills`, `~/.agents/skills`, `~/.claude/plugins/installed_plugins.json` (`installPath/skills`) | — |
| **Cursor** | `.cursor/skills`, `.agents/skills` | `~/.cursor/skills`, `~/.agents/skills` | `~/.cursor/skills-cursor` |
| **Gemini CLI** | `.gemini/skills`, `.agents/skills` | `~/.gemini/skills`, `~/.agents/skills`, `~/.gemini/extensions/*/skills` | — |

### Parsing `skills.json`

A `skills.json` file declares:
- `entries[]`: `{ "path": "...", "include_only": [...], "exclude": [...] }`
- `inherits[]`: references to other `skills.json` files
- `exclude[]`: top-level directory-name filters (regex or exact match, e.g. `[".skills-manager"]`)

Resolve `~/` against the user's home directory and relative paths against the parent of the `.agents` / `.agent` directory (falling back to repo root). Scan each `entries[].path` one level deep for `<skill_dir>/SKILL.md`.

### Frontmatter Classification

Read lines 1–40 of each `SKILL.md` to extract YAML frontmatter:
- `disable-model-invocation: true` -> **`[manual-only]`** (hidden from agent auto-discovery; invoke with `/<name>` or `$<name>` in Codex)
- `user-invocable: false` -> **`[agent-only]`** (agent-triggered; cannot be typed as slash command)
- Neither flag set -> **`[auto]`** (supports both autonomous trigger and `/<name>` or `$<name>`)

Always exclude `decide-helper` itself when choosing a task skill.

## 3. Model & Reasoning Level Sources by Agent

| Agent | Readable Local Catalogs | Reasoning Effort Tiers | Expected Coverage |
| :--- | :--- | :--- | :--- |
| **Codex** | `~/.codex/config.toml` (`model`, `model_reasoning_effort`, `model_catalog_json`), `~/.codex/models_cache.json`, `~/.codex/<model_catalog_json>` | Per-model `supported_reasoning_levels[].effort` (`low`, `medium`, `high`, `xhigh`, `max`) | `complete` |
| **Antigravity CLI (`agy`)** | `~/.gemini/antigravity-cli/settings.json` (`model`, `customModelsConfig.customModels`) | `/effort` supports `low`, `medium`, `high`, `xhigh`, `max` (model-dependent) | `partial` (built-in account models require profile or session info) |
| **Antigravity App / IDE** | Active model visible in conversation settings metadata; built-in UI dropdown is protected | UI effort suffix per model (e.g. `Low`, `Medium`, `High`, `XHigh`) | `profile_required` unless `~/.agents/decide-helper/models.json` exists |
| **Claude Code** | `~/.claude/settings.json` (`model`, `alwaysThinkingEnabled` hints only) | Model-dependent (`low`, `medium`, `high`, `max`) | `profile_required` unless `~/.agents/decide-helper/models.json` exists |
| **Cursor / Others** | `~/.agents/decide-helper/models.json` | User-specified per model | `profile_required` unless profile exists |
