import argparse
import json
import sys

from .living_plan import LivingPlan
from .step_guard import StepGuard
from .tool_resolver import load_config, resolve_task


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent-helper")
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("resolve")
    r.add_argument("items", nargs="+")
    r.add_argument("--mode", choices=["ask", "dry-run", "auto"])
    r.add_argument("--linked-dir", action="append", default=[])

    g = sub.add_parser("guard")
    gs = g.add_subparsers(dest="gcmd", required=True)
    x = gs.add_parser("register")
    x.add_argument("step_id")
    x.add_argument("--depends-on", action="append", default=[])
    x = gs.add_parser("run")
    x.add_argument("step_id")
    x.add_argument("--command", required=True)
    x.add_argument("--output", action="append", default=[])
    x = gs.add_parser("check")
    x.add_argument("step_id")
    x.add_argument("--command")
    x.add_argument("--exit-code", type=int, default=0)
    x.add_argument("--error", default="")
    x.add_argument("--output", action="append", default=[])
    x = gs.add_parser("clear")
    x.add_argument("step_id")
    x = gs.add_parser("status")
    x.add_argument("step_id")

    p = sub.add_parser("plan")
    ps = p.add_subparsers(dest="pcmd", required=True)
    c = ps.add_parser("create")
    c.add_argument("steps", nargs="+")
    c.add_argument("--question", action="append", default=[])
    a_ = ps.add_parser("answer")
    a_.add_argument("index", type=int)
    a_.add_argument("text")
    v = ps.add_parser("revise")
    v.add_argument("steps", nargs="+")
    v.add_argument("--trigger")
    v.add_argument("--why")
    v.add_argument("--from-guard")
    v.add_argument("--what-changed", required=True)
    s = ps.add_parser("show")
    s.add_argument("--version", type=int)
    ps.add_parser("log")

    a = ap.parse_args(argv)
    if a.cmd == "resolve":
        cfg = load_config(a.config)
        if a.mode:
            cfg["mode"] = a.mode
        cfg["linked_dirs"] = cfg["linked_dirs"] + a.linked_dir
        out = resolve_task(a.items, cfg)
    elif a.cmd == "guard":
        sg = StepGuard()
        if a.gcmd == "register":
            sg.register(a.step_id, a.depends_on)
            out = {"step_id": a.step_id, "status": "pending"}
        elif a.gcmd == "run":
            out = sg.run(a.step_id, a.command, a.output)
        elif a.gcmd == "check":
            out = sg.check(a.step_id, a.command, a.exit_code, a.error, a.output)
        elif a.gcmd == "clear":
            out = sg.clear(a.step_id)
        else:
            out = {"step_id": a.step_id, "status": sg.status(a.step_id)}
    else:
        lp = LivingPlan()
        if a.pcmd == "create":
            out = lp.create(a.steps, a.question)
        elif a.pcmd == "answer":
            out = lp.answer(a.index, a.text)
        elif a.pcmd == "revise":
            if a.from_guard:
                rec = StepGuard().last_cleared(a.from_guard)
                if not rec:
                    ap.error(f"no cleared record for step {a.from_guard!r}")
                out = lp.revise_from_guard(rec, a.steps, a.what_changed)
            else:
                out = lp.revise(a.steps, a.trigger, a.what_changed, a.why)
        elif a.pcmd == "show":
            out = lp.version(a.version) if a.version else lp.current()
        else:
            out = lp.log()
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
