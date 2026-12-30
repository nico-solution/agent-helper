# agent-helper (v0.1)

Small, standard-library-only Python toolkit (3.11+) for AI agents, with a CLI (`agent-helper`), a zero-dependency stdio MCP server (`agent-helper-mcp`), and an Antigravity skill (`.agents/skills/agent-helper/SKILL.md`).

## 1. tool_resolver — check first, install only with explicit rules
Lookup order: system `PATH` → `linked_dirs` → cache. Items named `skill:<name>` are looked up as `<skill_dir>/<name>/SKILL.md` and are never installed. Only the items you pass for the current task are resolved.

| Mode | Behavior |
|---|---|
| `ask` (default) | Interactive terminal: prompts `[y/N]`, installs only on yes. Non-interactive (including MCP): returns `needs_approval`. |
| `dry-run` | Prints source, package, command, target path, version, and checksum (`unknown` if unavailable). Never installs. |
| `auto` (opt-in) | Installs only if `enabled = true`, tool is in `allowlist`, and a trusted source exists. On `apt` as non-root, probes `sudo -n true` first and returns `blocked_needs_sudo` instead of hanging on a password prompt. |

Binary-to-package mapping resolves `[resolver.package_map]` first, then built-in `apt` defaults (`convert` → `imagemagick`, `rg` → `ripgrep`, `fd` → `fd-find`, `gs` → `ghostscript`, `pip` → `python3-pip`), then the binary name itself. If no trusted source is available the result is `blocked_no_trusted_source`. Every check, prompt, dry-run, block, and install result is appended to `install.log.jsonl`.

## 2. step_guard — conservative failure detection & enforcement
Triggers: `non_zero_exit_code`, `missing_output_file` (missing or empty), `repeated_identical_failure` (more than 2 identical failures in a row). A failing step becomes `blocked`; its transitive dependents become `blocked_by_dependency`. `clear` sets the step to `cleared`, keeping the failure evidence. `run` enforces dependencies before executing a command (refuses to run if any dependency is not `completed`). State persists in `.cache/agent-helper/steps.json`.

## 3. living_plan — versioned plan and revision log
v1 baseline plus batched clarifying questions; each `revise` adds a version and a log entry with `plan_version`, `previous_version`, `timestamp`, `trigger`, `what_changed`, `why`. Old versions are never modified.

## Concurrency & Safety
All JSON state files (`tools.json`, `steps.json`, `plan.json`) and append-only JSONL logs use exclusive `fcntl.flock` locking (`<path>.lock`) and atomic temp-file + `os.replace` writes so concurrent agents do not corrupt state.

## Config (`config.toml`)
`[auto_install]`: `enabled` (false), `mode`, `allowlist`, `trusted_sources`, `log_path`.
`[resolver]`: `linked_dirs`, `skill_dirs`, `cache_path`.
`[resolver.package_map]`: optional binary → package overrides (e.g. `convert = "imagemagick"`).
**Auto-install is disabled by default.**

## Antigravity Integration (MCP + Skill)
Install locally (editable, zero external dependencies):
```bash
uv tool install --editable .
```
This exposes `agent-helper` and `agent-helper-mcp` on PATH. See [mcp_config.example.json](mcp_config.example.json) for the 5-line stdio MCP snippet, exposing 7 tools: `resolve_tools`, `guard_register`, `guard_check`, `guard_clear`, `plan_create`, `plan_revise`, `plan_show`.

## CLI
```bash
agent-helper resolve ffmpeg convert skill:foo --mode dry-run
agent-helper guard register s1
agent-helper guard register s2 --depends-on s1
agent-helper guard run s1 --command "make" --output out/file.srt
agent-helper guard check s1 --command "make" --exit-code 0 --output out/file.srt
agent-helper guard clear s1
agent-helper plan create "step a" "step b" --question "which format?"
agent-helper plan answer 0 "srt"
agent-helper plan revise "step a" "step c" --from-guard s1 --what-changed "replaced b"
agent-helper plan revise "a" --trigger missing_tool --what-changed "..." --why "..."
agent-helper plan show --version 1
agent-helper plan log
python3 -m unittest discover -s tests -v
```
Integration flow: `guard clear` → `plan revise --from-guard <step>` records a `step_guard_failure` revision automatically.
