import argparse
import json
import sys

from .living_plan import LivingPlan
from .step_guard import StepGuard
from .tool_resolver import load_config, resolve


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent-helper")
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("resolve"); r.add_argument("tool")
    r.add_argument("--mode", choices=["ask", "dry-run", "auto"])
    r.add_argument("--linked-dir", action="append", default=[])

    g = sub.add_parser("guard"); g.add_argument("step_id")
    g.add_argument("--command"); g.add_argument("--exit-code", type=int, default=0)
    g.add_argument("--error", default=""); g.add_argument("--output", action="append", default=[])

    p = sub.add_parser("plan")
    ps = p.add_subparsers(dest="pcmd", required=True)
    c = ps.add_parser("create"); c.add_argument("steps", nargs="+"); c.add_argument("--question", action="append", default=[])
    v = ps.add_parser("revise"); v.add_argument("steps", nargs="+")
    for a in ("trigger", "what-changed", "why"): v.add_argument(f"--{a}", required=True)
    ps.add_parser("show"); ps.add_parser("log")

    a = ap.parse_args(argv)
    if a.cmd == "resolve":
        cfg = load_config(a.config)
        if a.mode: cfg["mode"] = a.mode
        out = resolve(a.tool, cfg, a.linked_dir)
    elif a.cmd == "guard":
        out = StepGuard().check(a.step_id, a.command, a.exit_code, a.error, a.output) or {"step_id": a.step_id, "status": "ok"}
    else:
        lp = LivingPlan()
        if a.pcmd == "create": out = lp.create(a.steps, a.question)
        elif a.pcmd == "revise": out = lp.revise(a.steps, a.trigger, a.what_changed, a.why)
        elif a.pcmd == "show": out = lp.current()
        else: out = lp.log()
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
