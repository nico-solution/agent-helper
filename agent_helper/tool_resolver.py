"""Chunk 1: check existing tools first; gate installs behind explicit rules."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from .util import append_jsonl, now

MODES = ("ask", "dry-run", "auto")
INSTALL_CMDS = {
    "apt": "sudo apt-get install -y {pkg}",
    "brew": "brew install {pkg}",
    "winget": "winget install {pkg}",
}
MANAGER_BIN = {"apt": "apt-get", "brew": "brew", "winget": "winget"}
UNKNOWN = "unknown"


def load_config(path="config.toml") -> dict:
    p = Path(path)
    data = tomllib.loads(p.read_text()) if p.exists() else {}
    ai = data.get("auto_install", {})
    rs = data.get("resolver", {})
    return {
        "enabled": ai.get("enabled", False),
        "mode": ai.get("mode", "ask"),
        "allowlist": ai.get("allowlist", []),
        "trusted_sources": ai.get("trusted_sources", []),
        "log_path": ai.get("log_path", ".cache/agent-helper/install.log.jsonl"),
        "linked_dirs": rs.get("linked_dirs", []),
        "skill_dirs": rs.get("skill_dirs", []),
        "cache_path": rs.get("cache_path", ".cache/agent-helper/tools.json"),
    }


# ---- cache ---------------------------------------------------------------
def _is_exec(p) -> bool:
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def _load_cache(cfg) -> dict:
    p = Path(cfg["cache_path"])
    if p.exists():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def _save_cache(cfg, cache: dict) -> None:
    p = Path(cfg["cache_path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cache, indent=2))


def _cache_put(cfg, tool, path, found_in):
    cache = _load_cache(cfg)
    cache[tool] = {"path": path, "found_in": found_in, "cached_at": now()}
    _save_cache(cfg, cache)


def find_existing(tool: str, cfg: dict):
    """PATH, then linked folders, then cache. Returns (path, found_in)."""
    hit = shutil.which(tool)
    if hit:
        _cache_put(cfg, tool, hit, "PATH")
        return hit, "PATH"
    for d in cfg.get("linked_dirs", []):
        cand = Path(d) / tool
        if _is_exec(str(cand)):
            _cache_put(cfg, tool, str(cand), "linked_dir")
            return str(cand), "linked_dir"
    cache = _load_cache(cfg)
    entry = cache.get(tool)
    if entry:
        if _is_exec(entry.get("path")):
            return entry["path"], "cache"
        del cache[tool]  # stale
        _save_cache(cfg, cache)
    return None, None


def find_skill(name: str, cfg: dict):
    for d in cfg.get("skill_dirs", []):
        f = Path(d) / name / "SKILL.md"
        if f.is_file():
            return str(f)
    return None


# ---- install planning ----------------------------------------------------
def pick_source(cfg: dict):
    for src in cfg["trusted_sources"]:
        if src in INSTALL_CMDS and shutil.which(MANAGER_BIN[src]):
            return src
    return None


def _run(runner, cmd):
    try:
        p = runner(cmd, capture_output=True, text=True)
        return p.stdout if p.returncode == 0 else ""
    except Exception:
        return ""


def install_plan(tool: str, src: str, runner=subprocess.run) -> dict:
    plan = {"source": src, "command": INSTALL_CMDS[src].format(pkg=tool),
            "target_path": UNKNOWN, "version": UNKNOWN, "checksum": UNKNOWN}
    if src == "apt":
        plan["target_path"] = f"/usr/bin/{tool}"
        for line in _run(runner, ["apt-cache", "policy", tool]).splitlines():
            if line.strip().startswith("Candidate:"):
                plan["version"] = line.split(":", 1)[1].strip()
                break
        for line in _run(runner, ["apt-cache", "show", tool]).splitlines():
            if line.startswith("SHA256:"):
                plan["checksum"] = line.split(":", 1)[1].strip()
                break
    elif src == "brew":
        prefix = _run(runner, ["brew", "--prefix"]).strip()
        if prefix:
            plan["target_path"] = f"{prefix}/bin/{tool}"
        try:
            info = json.loads(_run(runner, ["brew", "info", "--json=v2", tool]) or "{}")
            f0 = info["formulae"][0]
            plan["version"] = f0["versions"]["stable"]
            files = f0.get("bottle", {}).get("stable", {}).get("files", {})
            for v in files.values():
                if v.get("sha256"):
                    plan["checksum"] = v["sha256"]
                    break
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            pass
    return plan


def _do_install(tool, plan, cfg, runner, res, log):
    proc = runner(shlex.split(plan["command"]), capture_output=True, text=True)
    res["returncode"] = proc.returncode
    path = shutil.which(tool)
    if proc.returncode == 0 and path:
        res.update(action="installed", path=path)
        _cache_put(cfg, tool, path, "PATH")
    else:
        res["action"] = "install_failed"
        res["stderr"] = (proc.stderr or "")[-500:]
    append_jsonl(log, {"ts": now(), "event": "install", **res})


# ---- resolution ----------------------------------------------------------
def resolve(tool, cfg, runner=subprocess.run, prompt_fn=input, interactive=None) -> dict:
    log = cfg["log_path"]
    if interactive is None:
        interactive = sys.stdin.isatty()

    if tool.startswith("skill:"):
        name = tool[len("skill:"):]
        path = find_skill(name, cfg)
        if path:
            res = {"tool": tool, "status": "found", "path": path, "found_in": "skill_dir"}
        else:
            res = {"tool": tool, "status": "missing", "action": "report_only"}
        append_jsonl(log, {"ts": now(), "event": "check", **res})
        return res

    path, where = find_existing(tool, cfg)
    if path:
        res = {"tool": tool, "status": "found", "path": path, "found_in": where}
        append_jsonl(log, {"ts": now(), "event": "check", **res})
        return res

    append_jsonl(log, {"ts": now(), "event": "check", "tool": tool, "status": "missing"})
    mode = cfg["mode"] if cfg["mode"] in MODES else "ask"
    res = {"tool": tool, "status": "missing", "mode": mode}
    src = pick_source(cfg)
    if not src:
        res["action"] = "blocked_no_trusted_source"
        append_jsonl(log, {"ts": now(), "event": "blocked", **res})
        return res
    plan = install_plan(tool, src, runner)
    res.update(plan)

    if mode == "dry-run":
        res["action"] = "dry_run_preview"
        append_jsonl(log, {"ts": now(), "event": "dry_run", **res})
    elif mode == "ask":
        if not interactive:
            res["action"] = "needs_approval"
            append_jsonl(log, {"ts": now(), "event": "prompt", **res})
        else:
            append_jsonl(log, {"ts": now(), "event": "prompt", **res})
            ans = prompt_fn(f"Install {tool} via {src}? {plan['command']} [y/N] ")
            if ans.strip().lower() in ("y", "yes"):
                append_jsonl(log, {"ts": now(), "event": "approved", "tool": tool})
                _do_install(tool, plan, cfg, runner, res, log)
            else:
                res["action"] = "declined"
                append_jsonl(log, {"ts": now(), "event": "declined", "tool": tool})
    else:  # auto
        if not cfg["enabled"]:
            res["action"] = "blocked_auto_disabled"
            append_jsonl(log, {"ts": now(), "event": "blocked", **res})
        elif tool not in cfg["allowlist"]:
            res["action"] = "blocked_not_allowlisted"
            append_jsonl(log, {"ts": now(), "event": "blocked", **res})
        else:
            _do_install(tool, plan, cfg, runner, res, log)
    return res


def resolve_task(items, cfg, **kw) -> list:
    seen, out = set(), []
    for it in items:
        if it in seen:
            continue
        seen.add(it)
        out.append(resolve(it, cfg, **kw))
    return out
