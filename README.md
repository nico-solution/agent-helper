# agent-helper (v0.1)

Small, dependency-free Python toolkit for AI agents:

1. **tool_resolver** – checks PATH / linked folders first; installs gated by `ask` (default), `dry-run`, or opt-in `auto` (allowlist + trusted sources). Every step logged to `install.log.jsonl`.
2. **step_guard** – conservative triggers: non-zero exit, missing/empty output file, repeated identical failure (>2). Failed steps are marked `cleared` with context preserved.
3. **living_plan** – v1 baseline plus versioned revisions (`plan_version`, `previous_version`, `timestamp`, `trigger`, `what_changed`, `why`).

```
python -m agent_helper.cli resolve ffmpeg --mode dry-run
python -m agent_helper.cli guard step-04 --exit-code 0 --output out/subtitles.srt
python -m agent_helper.cli plan create "step one" "step two"
python -m agent_helper.cli plan revise "step one" "step 2b" --trigger step_guard_failure --what-changed "..." --why "..."
python -m unittest discover -s tests
```
Config: [config.toml](config.toml). Auto-install is disabled by default.
