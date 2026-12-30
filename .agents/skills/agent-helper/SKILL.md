---
name: agent-helper
description: >-
  Lightweight helper for task-scoped tool resolution, conservative step guarding
  (exit codes, missing/empty outputs, repeated failures, dependency blocking),
  and versioned living plans. Use when setting up tools, guarding multi-step runs,
  or maintaining an auditable execution plan.
---

# agent-helper

Standard-library-only toolkit with both a CLI (`agent-helper`) and a zero-dependency
stdio MCP server (`agent-helper-mcp`). Auto-install is **disabled by default**.

## MCP Tools (preferred when configured)
- `resolve_tools(items, mode?, config_path?)` — check PATH → linked_dirs → cache (non-interactive).
- `guard_register(step_id, depends_on?)` — register step dependencies.
- `guard_check(step_id, command?, exit_code?, error?, outputs?)` — mark `completed`, `blocked`, or auto-`cleared` after >2 identical failures.
- `guard_clear(step_id)` — clear a blocked step while preserving failure evidence.
- `plan_create(steps, questions?)` — create v1 baseline + batched questions.
- `plan_revise(steps, what_changed, trigger?, why?, from_guard_step?)` — append v2+ revision.
- `plan_show(version?, include_log?)` — inspect current/prior plan and revision history.

## CLI Workflow
```bash
agent-helper resolve ffmpeg convert --mode dry-run
agent-helper guard register s1
agent-helper guard register s2 --depends-on s1
agent-helper guard run s1 --command "echo ok" --output out.txt
agent-helper guard clear s1
agent-helper plan create "step a" "step b" --question "format?"
agent-helper plan revise "step a" "step c" --from-guard s1 --what-changed "replaced b"
```

## Notes
- `guard run` refuses to execute if any dependency is not `completed`.
- Unattended `auto` mode checks `sudo -n true` before running `apt-get` and returns `blocked_needs_sudo` instead of hanging on a password prompt.
- State files (`steps.json`, `plan.json`, `tools.json`, `*.jsonl`) use exclusive file locking and atomic JSON replacement.
