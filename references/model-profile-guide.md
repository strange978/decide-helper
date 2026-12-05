# User Model Profile Guide (`~/.agents/decide-helper/models.json`)

Many coding agents (such as Antigravity Desktop/IDE, Claude Code, and Cursor) do not expose their full UI model selector or per-model reasoning levels to an agent turn via readable local files.

To prevent recommending models the user does not have enabled, store user-confirmed model lists **outside** the skill directory at:

```text
~/.agents/decide-helper/models.json
```

Keeping this file outside the skill folder ensures `skills update` or manual skill replacements never erase user configuration.

## JSON Schema

Key models under `agents.<agent_id>` (`antigravity`, `antigravity-cli`, `claude_code`, `codex`, `cursor`, `gemini_cli`):

```json
{
  "schema_version": 1,
  "agents": {
    "antigravity": [
      {
        "id": "gemini-4-hydrogen",
        "display_name": "Gemini 4 Hydrogen",
        "aliases": ["Gemini 4 Hydrogen"],
        "reasoning_levels": ["low", "medium", "high", "xhigh"],
        "notes": "Fast frontier execution/reasoning"
      },
      {
        "id": "gemini-4-carbon",
        "display_name": "Gemini 4 Carbon",
        "aliases": ["Gemini 4 Carbon"],
        "reasoning_levels": ["medium", "high", "xhigh"]
      }
    ],
    "claude_code": [
      {
        "id": "claude-opus-4-6",
        "display_name": "Claude Opus 4.6",
        "aliases": ["opus"],
        "reasoning_levels": ["medium", "high", "max"]
      },
      {
        "id": "claude-sonnet-4-6",
        "display_name": "Claude Sonnet 4.6",
        "aliases": ["sonnet"],
        "reasoning_levels": ["low", "medium", "high", "max"]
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
| `aliases` | No | Alternative names or public benchmark names for matching AA/LMArena |
| `reasoning_levels` | Yes | Supported thinking/effort tiers (e.g. `["low", "medium", "high", "xhigh", "max"]`, or `["default"]` if fixed) |
| `default_reasoning_level` | No | Agent default tier if known |
| `notes` | No | Quota, tier, or custom routing notes |

## First-Run Onboarding Protocol

When `discover_env.py --models --json` returns `coverage: "profile_required"` (or `partial` with no user profile yet):

1. **Disclose clearly**: Tell the user that the current agent does not expose its full UI model list to agents on disk, and show any active model already visible in the session.
2. **Collect confirmed options**: Ask the user to paste or check off the models and reasoning levels enabled in their dropdown (for example via `ask_question` or a short editable template). Never treat unconfirmed starter examples as active account models.
3. **Offer persistence**: Once the user supplies their list, offer to save it to `~/.agents/decide-helper/models.json` (or run `python scripts/discover_env.py --init-profile` and update it) so future invocations run automatically without re-asking.
