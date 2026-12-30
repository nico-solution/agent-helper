"""Chunk 2: conservative, objective failure detection with persistent state."""
import json
import os
from pathlib import Path

from .util import append_jsonl, now

REPEAT_LIMIT = 2


class StepGuard:
    def __init__(self, state_path=".cache/agent-helper/steps.json",
                 log_path=".cache/agent-helper/steps.log.jsonl", repeat_limit=REPEAT_LIMIT):
        self.state_path = Path(state_path)
        self.log_path = log_path
        self.repeat_limit = repeat_limit
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}

    def _save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2))

    def _step(self, step_id):
        if step_id not in self.state:
            self.register(step_id)
        return self.state[step_id]

    def register(self, step_id, depends_on=()):
        self.state[step_id] = {"status": "pending", "depends_on": list(depends_on),
                               "sig": None, "count": 0, "failure": None, "cleared": []}
        self._save()

    def status(self, step_id):
        return self.state[step_id]["status"] if step_id in self.state else None

    def can_run(self, step_id):
        return all(self.status(d) == "completed" for d in self._step(step_id)["depends_on"])

    def last_cleared(self, step_id):
        c = self.state.get(step_id, {}).get("cleared", [])
        return c[-1] if c else None

    def _dependents(self, step_id):
        found, frontier = [], [step_id]
        while frontier:
            cur = frontier.pop()
            for sid, s in self.state.items():
                if cur in s["depends_on"] and sid not in found:
                    found.append(sid)
                    frontier.append(sid)
        return found

    def check(self, step_id, command=None, exit_code=0, error="", outputs=()):
        step = self._step(step_id)
        trigger = detail = None
        failure = {"command": command, "exit_code": exit_code, "error_output": error}
        if exit_code != 0:
            trigger = "non_zero_exit_code"
            detail = f"Exit code {exit_code}: {(error or '').strip()}"
        else:
            for out in outputs:
                if not os.path.exists(out):
                    trigger, detail = "missing_output_file", f"Expected output '{out}' was not created."
                elif os.path.getsize(out) == 0:
                    trigger, detail = "missing_output_file", f"Expected output '{out}' is empty."
                if trigger:
                    failure["missing_artifact"] = out
                    break

        if trigger is None:
            step.update(status="completed", sig=None, count=0, failure=None)
            for d in self._dependents(step_id):
                if self.state[d]["status"] == "blocked_by_dependency":
                    self.state[d]["status"] = "pending"
                    self.state[d].pop("blocked_by", None)
            self._save()
            return {"step_id": step_id, "status": "completed"}

        sig = f"{command}|{exit_code}|{detail[:200]}"
        step["count"] = step["count"] + 1 if step["sig"] == sig else 1
        step["sig"] = sig
        repeated = step["count"] > self.repeat_limit
        if repeated:
            trigger = "repeated_identical_failure"
            detail = f"Same failure repeated {step['count']} times: {detail}"
        step.update(status="blocked", failure={"trigger": trigger, "detail": detail, **failure})
        for d in self._dependents(step_id):
            self.state[d]["status"] = "blocked_by_dependency"
            self.state[d]["blocked_by"] = step_id
        self._save()
        append_jsonl(self.log_path, {"step_id": step_id, "status": "blocked", "trigger": trigger,
                                     "detail": detail, "ts": now(), "evidence": failure})
        if repeated:
            step["count"] = 0
            return self.clear(step_id)
        return {"step_id": step_id, "status": "blocked", "trigger": trigger, "detail": detail,
                "evidence": failure}

    def clear(self, step_id):
        step = self.state.get(step_id)
        if not step or step["status"] != "blocked":
            raise ValueError(f"step {step_id!r} is not blocked; cannot clear")
        f = step["failure"]
        record = {"step_id": step_id, "status": "cleared", "trigger": f["trigger"],
                  "detail": f["detail"], "cleared_at": now()}
        evidence = {k: v for k, v in f.items() if k not in ("trigger", "detail") and v not in (None, "")}
        record["evidence"] = evidence
        step["status"] = "cleared"
        step["cleared"].append(record)
        self._save()
        append_jsonl(self.log_path, record)
        return record
