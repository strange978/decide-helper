# Precision Prompt Assembly Patterns

Use these templates in Phase 3 so the target model and matched skill achieve maximum accuracy in minimal turns.

## 1. Adaptation by Skill Mode

### A. `[manual-only]` Skill (`disable-model-invocation: true`)
Start the copyable prompt block with the exact slash or `$` command required by the active agent:

```text
/<skill-name> <concise task objective>

Context:
- <verified file path / stack / rule from Phase 1>

Constraints & Scope:
- <hard boundaries and non-goals>

Verification / Done When:
- <exact test/lint/build command from Phase 1 workspace_context>
```

*(For Codex, start with `$<skill-name>` or `/<skill-name>` as appropriate.)*

### B. `[agent-only]` Skill (`user-invocable: false`)
**Never write a slash command.** State the intent and domain signals clearly so the agent triggers the skill naturally:

```text
<concise task objective that naturally matches the agent-only skill>

Context:
- <verified file path / architecture rule>

Requirements & Boundaries:
- <exact deliverables and constraints>

Verification / Done When:
- <exact command from Phase 1 workspace_context>
```

### C. `[auto]` Skill
Name the skill explicitly inside the prompt to eliminate trigger variance and match its `SKILL.md` inputs:

```text
Use the `<skill-name>` skill to <task objective>.

Context:
- <verified file path / architecture rule>

Requirements & Boundaries:
- <exact deliverables and constraints>

Verification / Done When:
- <exact command from Phase 1 workspace_context>
```

### D. `Native Execution (no dedicated skill)`
Omit skill wrappers and deliver a crisp, self-contained task brief with verified paths and verification commands.

### Multi-Stage Tasks
When a task spans sequential phases (e.g. spec -> implement -> review), output **only the Stage 1 prompt** in the copyable block and list follow-up stage skills separately in Section 1 of the report.

## 2. Adaptation by Reasoning Effort Tier

| Target Effort | Prompt Style |
| :--- | :--- |
| **`high` / `xhigh` / `max`** | Concise and outcome-focused: goal, invariants, verified paths, edge cases, and exact verification commands. Avoid micro-stepping. |
| **`low` / `medium`** | Explicit ordered steps, target file paths, exact symbols to inspect or edit, and a concrete output schema. |

## 3. Agent Model & Effort Switch Quick Reference

*(Exact commands and menu names are subject to your host version.)*

| Agent | How to Switch Model / Effort |
| :--- | :--- |
| **Antigravity Desktop / IDE** | Select the model and effort tier in the conversation model selector dropdown |
| **Antigravity CLI (`agy`)** | Switch model in settings or session selector; set effort with `/effort <tier>` |
| **Codex** | Run `/model` in session or set `model` and `model_reasoning_effort` in `~/.codex/config.toml` |
| **Claude Code** | Run `/model` to switch model and adjust reasoning/thinking effort |
| **Cursor** | Pick the model and thinking tier from the chat model picker |

## 4. Pre-Output Quality Checklist

- Every cited file path, symbol, or command comes from Phase 1 `workspace_context` (never invent test/build commands).
- Ambiguous requirements are surfaced in `[Assumptions to Confirm]` inside the prompt.
- Prompt language matches the user's language (unless another target language was requested).
