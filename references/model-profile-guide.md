# User Model Profile Guide (`~/.agents/guide/models.json`)

UI-only coding agents (Antigravity Desktop/IDE, Claude Code, Cursor) do not expose their full model selector or per-model reasoning levels on disk. Store user-confirmed model lists **outside** the skill directory at:

```text
~/.agents/guide/models.json
```

Keeping this file outside the skill folder ensures skill updates never overwrite user configuration.

## Starter Template Lifecycle (`is_template`)

Running `python scripts/discover_env.py --init-profile` creates a starter file if absent and reports `{"profile_path": "...", "created": true|false}` (`false` if the file already existed).

The starter file is written with `"is_template": true` so `guide` never mistakes example entries for real account models:

| State of `~/.agents/guide/models.json` | `profile_is_template` | `models` merged? | `coverage` |
| :--- | :--- | :--- | :--- |
| Absent | `false` | No | `profile_required` (or `partial`/`complete` from native probe) |
| Unedited starter (`"is_template": true` or legacy starter matching built-in examples) | `true` | **No** (only `profile_template_model_count` reported) | `partial` (if native probe found models) else `profile_required` |
| User edited any model in `agents` **or** set `"is_template": false` | `false` | **Yes** | `complete` (when active agent has entries) |

Legacy starter files created before `is_template` existed are automatically detected as templates when their `agents` payload is identical to the built-in starter examples. Editing any model entry or setting `"is_template": false` confirms the profile.

## JSON Schema

Key models under `agents.<agent_id>` (`antigravity`, `antigravity-cli`, `claude_code`, `codex`, `cursor`, `gemini_cli`):

```json
{
  "schema_version": 1,
  "is_template": false,
  "agents": {
    "antigravity": [
      {
        "id": "gemini-4-hydrogen",
        "display_name": "Gemini 4 Hydrogen",
        "aliases": ["Gemini 4 Hydrogen"],
        "reasoning_levels": ["low", "medium", "high", "xhigh"],
        "notes": "Fast frontier execution/reasoning"
      }
    ],
    "claude_code": [
      {
        "id": "claude-opus-4-6",
        "display_name": "Claude Opus 4.6",
        "aliases": ["opus"],
        "reasoning_levels": ["medium", "high", "max"]
      }
    ]
  }
}
```

### Field Reference

| Field | Required | Description |
| :--- | :--- | :--- |
| `id` | Yes | Model identifier or slug used by the agent or CLI |
| `display_name` | No | Exact label shown in the agent's model dropdown |
| `aliases` | No | Alternative or public benchmark names for matching AA/LMArena |
| `reasoning_levels` | Yes | Supported effort tiers (e.g. `["low", "medium", "high", "xhigh", "max"]`, or `["default"]` if fixed) |
| `default_reasoning_level` | No | Agent default tier if known |
| `notes` | No | Quota, tier, or custom routing notes |

## First-Run Onboarding Protocol

When `discover_env.py --models --json` returns `coverage: "profile_required"`, `coverage: "partial"`, or `profile_is_template: true`:

1. **Disclose clearly**: Explain that the active agent does not expose its full UI model list (or that `models.json` is still the unconfirmed starter template), and show any active model visible in the session.
2. **Collect confirmed options**: Ask the user to paste or confirm the models and reasoning levels actually enabled in their UI dropdown. Never treat unconfirmed template examples as available models.
3. **Persist**: Save the confirmed entries to `~/.agents/guide/models.json` with `"is_template": false` so future runs return `coverage: "complete"` automatically.
