"""Lightweight zero-dependency stdio MCP server for agent-helper."""
import json
import sys

from . import __version__
from .living_plan import LivingPlan
from .step_guard import StepGuard
from .tool_resolver import load_config, resolve_task

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "resolve_tools",
        "description": "Resolve task-scoped tools/skills (PATH, linked_dirs, cache). Non-interactive; defaults to ask/needs_approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string", "enum": ["ask", "dry-run", "auto"]},
                "config_path": {"type": "string"},
            },
            "required": ["items"],
        },
    },
    {
        "name": "guard_register",
        "description": "Register a step and its dependencies with the conservative step guard.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "step_id": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["step_id"],
        },
    },
    {
        "name": "guard_check",
        "description": "Record a step outcome (exit code + declared outputs). Marks failed steps blocked and auto-clears after repeated failures.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "step_id": {"type": "string"},
                "command": {"type": "string"},
                "exit_code": {"type": "integer"},
                "error": {"type": "string"},
                "outputs": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["step_id"],
        },
    },
    {
        "name": "guard_clear",
        "description": "Clear a blocked step while preserving failure evidence for planning retries.",
        "inputSchema": {
            "type": "object",
            "properties": {"step_id": {"type": "string"}},
            "required": ["step_id"],
        },
    },
    {
        "name": "plan_create",
        "description": "Create the upfront v1 plan baseline and optional batched clarifying questions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": {"type": "string"}},
                "questions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["steps"],
        },
    },
    {
        "name": "plan_revise",
        "description": "Append a versioned plan revision with trigger, what_changed, and why (or from_guard_step).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": {"type": "string"}},
                "what_changed": {"type": "string"},
                "trigger": {"type": "string"},
                "why": {"type": "string"},
                "from_guard_step": {"type": "string"},
            },
            "required": ["steps", "what_changed"],
        },
    },
    {
        "name": "plan_show",
        "description": "Show the current plan (or a specific version) and optionally its revision log.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "version": {"type": "integer"},
                "include_log": {"type": "boolean"},
            },
        },
    },
]


def dispatch_tool(name: str, args: dict | None, guard: StepGuard | None = None,
                  plan: LivingPlan | None = None) -> tuple[dict | list | None, bool]:
    args = args or {}
    sg = guard or StepGuard()
    lp = plan or LivingPlan()
    try:
        if name == "resolve_tools":
            cfg = load_config(args.get("config_path", "config.toml"))
            if args.get("mode"):
                cfg["mode"] = args["mode"]
            return resolve_task(args["items"], cfg, interactive=False), False
        if name == "guard_register":
            sg.register(args["step_id"], args.get("depends_on", ()))
            return {"step_id": args["step_id"], "status": "pending"}, False
        if name == "guard_check":
            return sg.check(
                args["step_id"],
                command=args.get("command"),
                exit_code=args.get("exit_code", 0),
                error=args.get("error", ""),
                outputs=args.get("outputs", ()),
            ), False
        if name == "guard_clear":
            return sg.clear(args["step_id"]), False
        if name == "plan_create":
            return lp.create(args["steps"], args.get("questions", ())), False
        if name == "plan_revise":
            if args.get("from_guard_step"):
                rec = sg.last_cleared(args["from_guard_step"])
                if not rec:
                    raise ValueError(f"no cleared record for step {args['from_guard_step']!r}")
                return lp.revise_from_guard(rec, args["steps"], args["what_changed"]), False
            return lp.revise(
                args["steps"],
                args.get("trigger", ""),
                args["what_changed"],
                args.get("why", ""),
            ), False
        if name == "plan_show":
            data = lp.version(args["version"]) if args.get("version") is not None else lp.current()
            if args.get("include_log"):
                return {"plan": data, "revisions": lp.log()}, False
            return data, False
        raise KeyError(f"unknown tool: {name}")
    except (ValueError, KeyError) as exc:
        return {"error": str(exc)}, True


def handle_message(msg: dict, guard: StepGuard | None = None,
                   plan: LivingPlan | None = None) -> dict | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if method == "notifications/initialized" or msg_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-helper", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        result, is_error = dispatch_tool(params.get("name", ""), params.get("arguments"), guard, plan)
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(result)}],
                "isError": is_error,
            },
        }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
