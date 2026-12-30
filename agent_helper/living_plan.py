"""Chunk 3: versioned plan with explicit revision log."""
import json
from pathlib import Path

from .util import now


class LivingPlan:
    def __init__(self, path=".cache/agent-helper/plan.json"):
        self.path = Path(path)

    def _load(self):
        if not self.path.exists():
            return {"versions": [], "revisions": [], "questions": []}
        return json.loads(self.path.read_text())

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2))

    def create(self, steps, questions=()):
        data = self._load()
        if data["versions"]:
            raise ValueError("plan already exists; use revise()")
        data["versions"].append({"plan_version": 1, "steps": list(steps)})
        data["questions"] = [{"question": q, "answer": None} for q in questions]
        self._save(data)
        return {**data["versions"][-1], "questions": data["questions"]}

    def answer(self, index, text):
        data = self._load()
        data["questions"][index]["answer"] = text
        self._save(data)
        return data["questions"][index]

    def unanswered(self):
        return [q for q in self._load()["questions"] if q["answer"] is None]

    def current(self):
        v = self._load()["versions"]
        return v[-1] if v else None

    def version(self, n):
        for v in self._load()["versions"]:
            if v["plan_version"] == n:
                return v
        raise KeyError(f"no plan version {n}")

    def revise(self, steps, trigger, what_changed, why):
        for k, val in (("trigger", trigger), ("what_changed", what_changed), ("why", why)):
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"missing required field: {k}")
        data = self._load()
        if not data["versions"]:
            raise ValueError("no baseline plan; call create() first")
        prev = data["versions"][-1]["plan_version"]
        new = prev + 1
        data["versions"].append({"plan_version": new, "steps": list(steps)})
        entry = {"plan_version": new, "previous_version": prev, "timestamp": now(),
                 "trigger": trigger, "what_changed": what_changed, "why": why}
        data["revisions"].append(entry)
        self._save(data)
        return entry

    def revise_from_guard(self, cleared_record, steps, what_changed):
        why = (f"{cleared_record['step_id']} failed ({cleared_record['trigger']}): "
               f"{cleared_record['detail']}")
        return self.revise(steps, "step_guard_failure", what_changed, why)

    def revise_from_resolver(self, result, steps, what_changed):
        why = f"Tool '{result['tool']}' was {result['status']} (action: {result.get('action', 'n/a')})"
        return self.revise(steps, "missing_tool", what_changed, why)

    def log(self):
        return self._load()["revisions"]
