"""Chunk 1: check existing tools first; gate installs behind explicit rules."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from .util import append_jsonl, now, read_json, update_json

MODES = ("ask", "dry-run", "auto")
INSTALL_CMDS = {
    "apt": "sudo apt-get install -y {pkg}",
    "brew": "brew install {pkg}",
    "winget": "winget install {pkg}",
}
MANAGER_BIN = {"apt": "apt-get", "brew": "brew", "winget": "winget"}
DEFAULT_PACKAGE_MAP = {
    "apt": {
        "convert": "imagemagick",
        "rg": "ripgrep",
        "fd": "fd-find",
        "gs": "ghostscript",
        "pip": "python3-pip",
    }
}
UNKNOWN = "unknown"


def load_config(path="config.toml") -> dict:
    p = Path(path)
    data = tomllib.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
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
        "package_map": dict(rs.get("package_map", {})),
    }


def package_name(tool: str, src: str, cfg: dict | None = None) -> str:
    """Resolve binary name -> package manager package name."""
    if cfg:
        mapped = cfg.get("package_map", {}).get(tool)
        if mapped:
            return mapped
    return DEFAULT_PACKAGE_MAP.get(src, {}).get(tool, tool)


# ---- cache ---------------------------------------------------------------
def _is_exec(p) -> bool:
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def _cache_put(cfg, tool, path, found_in):
    def _mut(cache):
        cache[tool] = {"path": path, "found_in": found_in, "cached_at": now()}
    update_json(cfg["cache_path"], dict, _mut)


def _cache_del(cfg, tool):
    def _mut(cache):
        cache.pop(tool, None)
    update_json(cfg["cache_path"], dict, _mut)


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
    cache = read_json(cfg["cache_path"], dict)
    entry = cache.get(tool)
    if entry:
        if _is_exec(entry.get("path")):
            return entry["path"], "cache"
        _cache_del(cfg, tool)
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


def _is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def install_plan(tool: str, src: str, runner=subprocess.run, cfg: dict | None = None) -> dict:
    pkg = package_name(tool, src, cfg)
    if src == "apt" and _is_root():
        cmd = f"apt-get install -y {pkg}"
    else:
        cmd = INSTALL_CMDS[src].format(pkg=pkg)
    plan = {
        "source": src,
        "package": pkg,
        "command": cmd,
        "target_path": UNKNOWN,
        "version": UNKNOWN,
        "checksum": UNKNOWN,
    }
    if src == "apt":
        plan["target_path"] = f"/usr/bin/{tool}"
        for line in _run(runner, ["apt-cache", "policy", pkg]).splitlines():
            if line.strip().startswith("Candidate:"):
                plan["version"] = line.split(":", 1)[1].strip()
                break
        for line in _run(runner, ["apt-cache", "show", pkg]).splitlines():
            if line.startswith("SHA256:"):
                plan["checksum"] = line.split(":", 1)[1].strip()
                break
    elif src == "brew":
        prefix = _run(runner, ["brew", "--prefix"]).strip()
        if prefix:
            plan["target_path"] = f"{prefix}/bin/{tool}"
        try:
            info = json.loads(_run(runner, ["brew", "info", "--json=v2", pkg]) or "{}")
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


def _has_passwordless_sudo(runner) -> bool:
    try:
        p = runner(["sudo", "-n", "true"], capture_output=True, text=True)
        return p.returncode == 0
    except Exception:
        return False


def _do_install(tool, plan, cfg, runner, res, log, non_interactive=False):
    cmd = plan["command"]
    if plan["source"] == "apt" and non_interactive and not _is_root():
        cmd = f"sudo -n apt-get install -y {plan['package']}"
        res["command"] = cmd
    proc = runner(shlex.split(cmd), capture_output=True, text=True)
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
    plan = install_plan(tool, src, runner, cfg=cfg)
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
                _do_install(tool, plan, cfg, runner, res, log, non_interactive=False)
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
        elif src == "apt" and not _is_root() and not _has_passwordless_sudo(runner):
            res["action"] = "blocked_needs_sudo"
            append_jsonl(log, {"ts": now(), "event": "blocked", **res})
        else:
            _do_install(tool, plan, cfg, runner, res, log, non_interactive=True)
    return res


def resolve_task(items, cfg, **kw) -> list:
    seen, out = set(), []
    for it in items:
        if it in seen:
            continue
        seen.add(it)
        out.append(resolve(it, cfg, **kw))
    return out
