"""Chunk 2: conservative, objective failure detection and step clearing."""
import json
import os
from pathlib import Path

from .util import append_jsonl, now

REPEAT_LIMIT = 2  # halt when identical failure count exceeds this


class StepGuard:
    def __init__(self, log_path=".cache/agent-helper/steps.log.jsonl", repeat_limit=REPEAT_LIMIT):
        self.log_path = log_path
        self.repeat_limit = repeat_limit
        self._last_sig = {}
        self._count = {}

    def _signature(self, command, exit_code, error):
        return f"{command}|{exit_code}|{(error or '').strip()[:200]}"

    def check(self, step_id, command=None, exit_code=0, error="", outputs=()):
        """Return a cleared-step record if a trigger fires, else None."""
        trigger = detail = None
        if exit_code != 0:
            trigger = "non_zero_exit_code"
            detail = f"Exit code {exit_code}: {(error or '').strip()}"
        else:
            for out in outputs:
                if not os.path.exists(out) or os.path.getsize(out) == 0:
                    trigger = "missing_output_file"
                    detail = f"Expected output '{out}' was not created."
                    break

        if trigger is None:
            self._last_sig.pop(step_id, None)
            self._count.pop(step_id, None)
            return None

        sig = self._signature(command, exit_code, detail)
        if self._last_sig.get(step_id) == sig:
            self._count[step_id] += 1
        else:
            self._last_sig[step_id], self._count[step_id] = sig, 1
        if self._count[step_id] > self.repeat_limit:
            trigger = "repeated_identical_failure"
            detail = f"Same failure repeated {self._count[step_id]} times: {detail}"

        record = {"step_id": step_id, "status": "cleared", "trigger": trigger,
                  "detail": detail, "cleared_at": now()}
        append_jsonl(self.log_path, record)
        return record
