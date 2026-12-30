# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-30

### Added
- **Tool Resolver (`agent_helper.tool_resolver`)**
  - Lookup order: system `PATH` → `linked_dirs` → persistent cache (`tools.json`), removing stale cache entries automatically.
  - Skill lookup (`skill:<name>`) via `<skill_dir>/<name>/SKILL.md` (report-only, never installed).
  - Task-scoped resolution (`resolve_task`) with deduplication.
  - Modes: `ask` (default; interactive `[y/N]` prompt or `needs_approval`), `dry-run` (source, package, command, target path, version, checksum), and opt-in `auto` (disabled by default; requires `enabled = true`, allowlist, and trusted source).
  - Binary-to-package mapping via `[resolver.package_map]` with built-in `apt` defaults (`convert`, `rg`, `fd`, `gs`, `pip`).
  - Non-interactive `sudo -n true` guard returning `blocked_needs_sudo` instead of hanging on a password prompt.
  - Append-only JSONL audit log (`install.log.jsonl`).
- **Conservative Step Guard (`agent_helper.step_guard`)**
  - Objective failure triggers: `non_zero_exit_code`, `missing_output_file` (missing or empty), and `repeated_identical_failure` (>2 identical failures in a row).
  - Persistent state machine (`steps.json`) with transitive `blocked_by_dependency` propagation and `clear()` preserving failure evidence.
  - Dependency enforcement via `StepGuard.run()` and `agent-helper guard run`.
- **Living Plan (`agent_helper.living_plan`)**
  - Upfront `v1` baseline with batched clarifying questions (`create`, `answer`, `unanswered`).
  - Immutable version history with required revision fields (`plan_version`, `previous_version`, `timestamp`, `trigger`, `what_changed`, `why`).
  - Direct integrations: `revise_from_guard()` and `revise_from_resolver()`.
- **Concurrency & Safety (`agent_helper.util`)**
  - Exclusive `fcntl.flock` locking and atomic temp-file + `os.replace` writes across all JSON state files and JSONL logs.
- **CLI & MCP Server**
  - Entry points: `agent-helper` (`agent_helper.cli`) and zero-dependency stdio MCP server `agent-helper-mcp` (`agent_helper.mcp_server`) exposing 7 tools.
  - Antigravity skill (`.agents/skills/agent-helper/SKILL.md`) and `mcp_config.example.json`.
  - GitHub Actions CI (`ci.yml`) and release workflow (`release.yml`), MIT License.
