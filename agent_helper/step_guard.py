"""Chunk 2: conservative, objective failure detection with locked persistent state."""
import os
import shlex
import subprocess
from pathlib import Path

from .util import append_jsonl, now, read_json, update_json

REPEAT_LIMIT = 2


class StepGuard:
    def __init__(self, state_path=".cache/agent-helper/steps.json",
                 log_path=".cache/agent-helper/steps.log.jsonl", repeat_limit=REPEAT_LIMIT):
        self.state_path = Path(state_path)
        self.log_path = log_path
        self.repeat_limit = repeat_limit

    def _load(self) -> dict:
        return read_json(self.state_path, dict)

    @staticmethod
    def _ensure_step(state: dict, step_id: str) -> dict:
        if step_id not in state:
            state[step_id] = {
                "status": "pending",
                "depends_on": [],
                "sig": None,
                "count": 0,
                "failure": None,
                "cleared": [],
            }
        return state[step_id]

    @staticmethod
    def _dependents(state: dict, step_id: str) -> list:
        found, frontier = [], [step_id]
        while frontier:
            cur = frontier.pop()
            for sid, s in state.items():
                if cur in s["depends_on"] and sid not in found:
                    found.append(sid)
                    frontier.append(sid)
        return found

    def register(self, step_id, depends_on=()):
        def _mut(state):
            state[step_id] = {
                "status": "pending",
                "depends_on": list(depends_on),
                "sig": None,
                "count": 0,
                "failure": None,
                "cleared": [],
            }
        update_json(self.state_path, dict, _mut)

    def status(self, step_id):
        state = self._load()
        return state[step_id]["status"] if step_id in state else None

    def can_run(self, step_id):
        state = self._load()
        step = state.get(step_id)
        if not step:
            return True
        return all(state.get(d, {}).get("status") == "completed" for d in step["depends_on"])

    def last_cleared(self, step_id):
        state = self._load()
        c = state.get(step_id, {}).get("cleared", [])
        return c[-1] if c else None

    def run(self, step_id, command, outputs=(), runner=subprocess.run):
        """Enforce dependencies before executing command, then check its result."""
        state = self._load()
        step = state.get(step_id)
        if step:
            unmet = [d for d in step["depends_on"] if state.get(d, {}).get("status") != "completed"]
            if unmet:
                return {
                    "step_id": step_id,
                    "status": "blocked_by_dependency",
                    "unmet_dependencies": unmet,
                }
        try:
            proc = runner(shlex.split(command), capture_output=True, text=True)
            exit_code = proc.returncode
            error = (proc.stderr or "").strip()
        except FileNotFoundError as exc:
            exit_code = 127
            error = str(exc)
        return self.check(step_id, command=command, exit_code=exit_code, error=error, outputs=outputs)

    def check(self, step_id, command=None, exit_code=0, error="", outputs=()):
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

        logs_to_append = []

        def _mut(state):
            nonlocal trigger, detail
            step = self._ensure_step(state, step_id)
            if trigger is None:
                step.update(status="completed", sig=None, count=0, failure=None)
                for d in self._dependents(state, step_id):
                    if state[d]["status"] == "blocked_by_dependency":
                        state[d]["status"] = "pending"
                        state[d].pop("blocked_by", None)
                return {"step_id": step_id, "status": "completed"}

            sig = f"{command}|{exit_code}|{detail[:200]}"
            step["count"] = step["count"] + 1 if step["sig"] == sig else 1
            step["sig"] = sig
            repeated = step["count"] > self.repeat_limit
            if repeated:
                trigger = "repeated_identical_failure"
                detail = f"Same failure repeated {step['count']} times: {detail}"
            step.update(status="blocked", failure={"trigger": trigger, "detail": detail, **failure})
            for d in self._dependents(state, step_id):
                state[d]["status"] = "blocked_by_dependency"
                state[d]["blocked_by"] = step_id
            logs_to_append.append({
                "step_id": step_id,
                "status": "blocked",
                "trigger": trigger,
                "detail": detail,
                "ts": now(),
                "evidence": failure,
            })
            if repeated:
                step["count"] = 0
                f = step["failure"]
                evidence = {k: v for k, v in f.items() if k not in ("trigger", "detail") and v not in (None, "")}
                cleared = {
                    "step_id": step_id,
                    "status": "cleared",
                    "trigger": f["trigger"],
                    "detail": f["detail"],
                    "cleared_at": now(),
                    "evidence": evidence,
                }
                step["status"] = "cleared"
                step["cleared"].append(cleared)
                logs_to_append.append(cleared)
                return cleared
            return {
                "step_id": step_id,
                "status": "blocked",
                "trigger": trigger,
                "detail": detail,
                "evidence": failure,
            }

        result = update_json(self.state_path, dict, _mut)
        for rec in logs_to_append:
            append_jsonl(self.log_path, rec)
        return result

    def clear(self, step_id):
        def _mut(state):
            step = state.get(step_id)
            if not step or step["status"] != "blocked":
                raise ValueError(f"step {step_id!r} is not blocked; cannot clear")
            f = step["failure"]
            evidence = {k: v for k, v in f.items() if k not in ("trigger", "detail") and v not in (None, "")}
            record = {
                "step_id": step_id,
                "status": "cleared",
                "trigger": f["trigger"],
                "detail": f["detail"],
                "cleared_at": now(),
                "evidence": evidence,
            }
            step["status"] = "cleared"
            step["cleared"].append(record)
            return record

        record = update_json(self.state_path, dict, _mut)
        append_jsonl(self.log_path, record)
        return record
