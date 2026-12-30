"""Chunk 1: check existing tools first; gate installs behind explicit rules."""
import os
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

from .util import append_jsonl, now

MODES = ("ask", "dry-run", "auto")
INSTALL_CMDS = {
    "apt": "sudo apt-get install -y {pkg}",
    "brew": "brew install {pkg}",
    "winget": "winget install {pkg}",
}


def load_config(path="config.toml") -> dict:
    p = Path(path)
    cfg = {}
    if p.exists():
        cfg = tomllib.loads(p.read_text()).get("auto_install", {})
    return {
        "enabled": cfg.get("enabled", False),
        "mode": cfg.get("mode", "ask"),
        "allowlist": cfg.get("allowlist", []),
        "trusted_sources": cfg.get("trusted_sources", []),
        "log_path": cfg.get("log_path", ".cache/agent-helper/install.log.jsonl"),
    }


def find_existing(tool: str, linked_dirs=()):
    """Search PATH, then user-linked folders."""
    hit = shutil.which(tool)
    if hit:
        return hit, "PATH"
    for d in linked_dirs:
        cand = Path(d) / tool
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand), "linked_dir"
    return None, None


def pick_source(cfg: dict):
    for src in cfg["trusted_sources"]:
        if src in INSTALL_CMDS and shutil.which({"apt": "apt-get"}.get(src, src)):
            return src
    return None


def resolve(tool: str, cfg: dict, linked_dirs=(), runner=subprocess.run) -> dict:
    log = cfg["log_path"]
    path, where = find_existing(tool, linked_dirs)
    if path:
        res = {"tool": tool, "status": "found", "path": path, "found_in": where}
        append_jsonl(log, {"ts": now(), "event": "check", **res})
        return res

    append_jsonl(log, {"ts": now(), "event": "check", "tool": tool, "status": "missing"})
    mode = cfg["mode"] if cfg["mode"] in MODES else "ask"
    src = pick_source(cfg)
    cmd = INSTALL_CMDS[src].format(pkg=tool) if src else None
    res = {"tool": tool, "status": "missing", "mode": mode, "source": src, "command": cmd}

    if mode == "ask":
        res["action"] = "needs_approval"
        append_jsonl(log, {"ts": now(), "event": "prompt", **res})
    elif mode == "dry-run":
        res["action"] = "dry_run_preview"
        append_jsonl(log, {"ts": now(), "event": "dry_run", **res})
    else:  # auto: opt-in, allowlist + trusted source only
        if not cfg["enabled"]:
            res["action"] = "blocked_auto_disabled"
        elif tool not in cfg["allowlist"]:
            res["action"] = "blocked_not_allowlisted"
        elif not cmd:
            res["action"] = "blocked_no_trusted_source"
        else:
            proc = runner(shlex.split(cmd), capture_output=True, text=True)
            res["action"] = "installed" if proc.returncode == 0 else "install_failed"
            res["returncode"] = proc.returncode
        append_jsonl(log, {"ts": now(), "event": "install", **res})
    return res
