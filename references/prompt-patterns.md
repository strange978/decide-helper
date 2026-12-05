# Precision Prompt Assembly Patterns

Craft the final prompt in Step 6 so the target model and matched skill achieve maximum accuracy in minimal turns.

## 1. Adaptation by Skill Mode

### A. `[manual-only]` Skill (`disable-model-invocation: true`)
Start the copyable prompt block with the exact slash or `$` command required by the active agent so the user can paste and fire it immediately:

```text
/<skill-name> <concise task objective>

Context:
- <verified file path / stack / command>

Constraints & Scope:
- <hard boundaries and non-goals>

Done When:
- <verifiable acceptance criteria / tests to run>
```

*(For Codex, start with `$<skill-name>` or `/<skill-name>` as appropriate.)*

### B. `[auto]` Skill
Name the skill explicitly inside the prompt to eliminate trigger variance, and align inputs with what that skill's `SKILL.md` expects:

```text
Use the `<skill-name>` skill to <task objective>.

Context:
- <verified file path / architecture rule / test command>

Requirements & Boundaries:
- <exact deliverables and constraints>

Verification:
- <exact checks or outputs required before finishing>
```

### C. `Native Execution (no dedicated skill)`
Omit artificial skill wrappers and deliver a crisp, self-contained task brief.

## 2. Adaptation by Reasoning Effort Tier

| Target Effort | Prompt Style |
| :--- | :--- |
| **`high` / `xhigh` / `max`** | Keep instructions concise and outcome-focused. State the goal, invariants, verified file paths, edge cases to watch, and exact verification commands. Avoid over-prescribing micro-steps that constrain deep reasoning. |
| **`low` / `medium`** | Provide explicit ordered steps, target file paths, exact symbols to inspect or edit, and a concrete output schema so a fast model executes cleanly on the first pass without wandering. |

## 3. Pre-Output Quality Checklist

Before outputting the prompt block, verify every item:
- Every cited file path, script, or rule actually exists in the workspace scanned in Step 3.
- Any missing user requirement is either flagged up front or listed in `[Assumptions to Confirm]` inside the prompt.
- The prompt states **how the agent will verify completion** (tests, build command, diff check, or concrete deliverable criteria).
- The prompt language matches the user's language (unless the user asked for English/another target language).
