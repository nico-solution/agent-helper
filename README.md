# agent-helper (v0.1)

Small, standard-library-only Python toolkit (3.11+) for AI agents, built from three spec chunks.

## 1. tool_resolver — check first, install only with explicit rules
Lookup order: system `PATH` → `linked_dirs` → cache. Items named `skill:<name>` are looked up as `<skill_dir>/<name>/SKILL.md` and are never installed. Only the items you pass for the current task are resolved.

| Mode | Behavior |
|---|---|
| `ask` (default) | Interactive terminal: prompts `[y/N]`, installs only on yes. Non-interactive: returns `needs_approval`. |
| `dry-run` | Prints source, command, target path, version and checksum (`unknown` if unavailable). Never installs. |
| `auto` (opt-in) | Installs only if `enabled = true`, tool is in `allowlist`, and a trusted source exists. |

If no trusted source is available the result is `blocked_no_trusted_source`. Every check, prompt, dry-run and install result is appended to `install.log.jsonl`.

## 2. step_guard — conservative failure detection
Triggers: `non_zero_exit_code`, `missing_output_file` (missing or empty), `repeated_identical_failure` (more than 2 identical failures in a row). A failing step becomes `blocked`; its dependents become `blocked_by_dependency`. `clear` sets the step to `cleared`, keeping the failure evidence. State persists in `.cache/agent-helper/steps.json`.

## 3. living_plan — versioned plan and revision log
v1 baseline plus batched clarifying questions; each `revise` adds a version and a log entry with `plan_version`, `previous_version`, `timestamp`, `trigger`, `what_changed`, `why`. Old versions are never modified.

## Config (`config.toml`)
`[auto_install]`: `enabled` (false), `mode`, `allowlist`, `trusted_sources`, `log_path`.
`[resolver]`: `linked_dirs`, `skill_dirs`, `cache_path`.
**Auto-install is disabled by default.**

## CLI
```
python -m agent_helper.cli resolve ffmpeg skill:foo --mode dry-run
python -m agent_helper.cli guard register s1
python -m agent_helper.cli guard register s2 --depends-on s1
python -m agent_helper.cli guard check s1 --command "make" --exit-code 0 --output out/file.srt
python -m agent_helper.cli guard clear s1
python -m agent_helper.cli plan create "step a" "step b" --question "which format?"
python -m agent_helper.cli plan answer 0 "srt"
python -m agent_helper.cli plan revise "step a" "step c" --from-guard s1 --what-changed "replaced b"
python -m agent_helper.cli plan revise "a" --trigger missing_tool --what-changed "..." --why "..."
python -m agent_helper.cli plan show --version 1
python -m agent_helper.cli plan log
python -m unittest discover -s tests
```
Integration flow: `guard clear` → `plan revise --from-guard <step>` records a `step_guard_failure` revision automatically.
