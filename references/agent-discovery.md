# Cross-Agent Discovery Reference

Use this reference when `scripts/discover_env.py` cannot execute or when a terminal sandbox blocks reading outside the workspace.

## 1. Security Boundary (Never Read)

Skip credential, token, secret, and host state files at all times—including when a symlink resolves to one:
- `auth.json`, `auth.json.lock`, `.secret.key`, `config.json`
- `.env` and any `.env.*` file (e.g. `.env.local`, `.env.production`)
- `credentials.json`, `tokens.json`, `secrets.json`, `oauth.json`
- Private key / certificate extensions: `*.key`, `*.pem`, `*.p12`, `*.pfx`
- Protected host state blobs: `antigravity_state.pbtxt`, `jetski_state.pbtxt`
- Oversized files above `4 MiB` are skipped with a warning.

## 2. Agent Detection & `--agent all`

`discover_env.py` detects the active host in priority order and discloses the exact matched environment variable names in `agent_detection.signals`:

| Priority | Agent | Concrete Environment Signals |
| :--- | :--- | :--- |
| 1 | `antigravity-cli` | `ANTIGRAVITY_CLI`, `AGY_SESSION_ID`, `AGY_HOME` |
| 2 | `antigravity` | `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_PROJECT_ID`, `ANTIGRAVITY_AGENT` |
| 3 | `codex` | `CODEX_HOME`, `CODEX_THREAD_ID`, `CODEX_CI`, `CODEX_SANDBOX` |
| 4 | `claude_code` | `CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT`, `CLAUDE_CODE_SESSION_ID`, `CLAUDE_PROJECT_DIR`, `CLAUDE_SESSION_ID` |
| 5 | `cursor` | `CURSOR_TRACE_ID`, `CURSOR_AGENT`, `CURSOR_CLI` |
| 6 | `gemini_cli` | `GEMINI_CLI`, `GEMINI_CLI_SESSION_ID` (API key vars like `GEMINI_API_KEY` are intentionally excluded) |

When no signal matches (`agent: "unknown"`), `agent_detection.hint_agents` lists agents whose home config directory exists (`.claude`, `.codex`, `.gemini`, `.cursor`) as a hint only.

**Scoping trade-off**: Auto-detection narrows skill discovery to the active host's callable roots (which may show fewer skills than a cross-agent scan). Pass `--agent <name>` to override detection, or `--agent all` (alias for `unknown`) to audit every known agent's skill directories.

## 3. Skill Locations by Active Agent

Walk from `cwd` up to the repository root (`.git`) first, then global roots. Higher-precedence entries override lower-precedence entries with the same skill `name` (shadowed duplicates are reported in `skills.shadowed`).

| Agent | Workspace Roots (CWD -> Repo Root) | Global & Plugin Roots | Built-in Root |
| :--- | :--- | :--- | :--- |
| **Antigravity App / IDE** | `.agents/skills`, `.agent/skills`, `_agents/skills`, `_agent/skills`, `.gemini/skills`, `.agents/skills.json`, `.agents/plugins/*/skills` | `~/.gemini/config/skills.json`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.agents/skills`, `~/.gemini/config/plugins/*/skills` | `~/.gemini/antigravity/builtin/skills` |
| **Antigravity CLI (`agy`)** | `.agents/skills`, `.agent/skills`, `.gemini/skills`, `.agents/skills.json` | `~/.gemini/config/skills.json`, `~/.gemini/config/skills`, `~/.gemini/skills`, `~/.agents/skills`, `~/.gemini/config/plugins/*/skills` | `~/.gemini/antigravity-cli/builtin/skills` |
| **Codex** | `.agents/skills`, `.codex/skills` | `~/.codex/skills`, `~/.agents/skills`, `~/.codex/plugins/*/skills` | `~/.codex/skills/.system` |
| **Claude Code** | `.claude/skills`, `.agents/skills` | `~/.claude/skills`, `~/.agents/skills`, `~/.claude/plugins/installed_plugins.json` (`installPath/skills`) | — |
| **Cursor** | `.cursor/skills`, `.agents/skills` | `~/.cursor/skills`, `~/.agents/skills` | `~/.cursor/skills-cursor` |
| **Gemini CLI** | `.gemini/skills`, `.agents/skills` | `~/.gemini/skills`, `~/.agents/skills`, `~/.gemini/extensions/*/skills` | — |

### Parsing `skills.json`

`skills.json` supports `entries[]`, recursive `inherits[]`, and `exclude[]`. When both a parent `inherits` rule and a child entry declare `include_only`, the effective filter is their **intersection** (a skill directory must match every `include_only` group).

### Frontmatter Classification

Read up to the **first 200 lines** of each `SKILL.md` (falling back to a full-file read with a warning if frontmatter is unclosed within 200 lines, subject to the 4 MiB cap):
- `disable-model-invocation: true` -> **`[manual-only]`** (invoke with `/<name>` or `$<name>` in Codex)
- `user-invocable: false` -> **`[agent-only]`** (agent-triggered only; no slash command)
- Neither flag set -> **`[auto]`** (quoted `"false"` is parsed as boolean `false`)

Always exclude `guide` itself (matched by case-insensitive name or install path).

## 4. Model & Reasoning Level Sources by Agent

| Agent | Readable Local Catalogs | Reasoning Effort Tiers | Expected Coverage |
| :--- | :--- | :--- | :--- |
| **Codex** | `~/.codex/config.toml`, `~/.codex/models_cache.json`, `model_catalog_json` | Per-model `supported_reasoning_levels[].effort` | `complete` |
| **Antigravity CLI (`agy`)** | `~/.gemini/antigravity-cli/settings.json` (`model`, `customModelsConfig.customModels`) | Inferred `low`..`max` (`reasoning_levels_inferred: true`) | `partial` unless confirmed profile exists |
| **Antigravity App / IDE** | Active session model only; UI dropdown is protected | User-confirmed per model | `profile_required` unless confirmed profile exists |
| **Claude Code** | `~/.claude/settings.json` (`model`, `alwaysThinkingEnabled` hints only) | User-confirmed per model | `profile_required` unless confirmed profile exists |
| **Cursor / Others** | `~/.agents/guide/models.json` | User-confirmed per model | `profile_required` unless confirmed profile exists |
