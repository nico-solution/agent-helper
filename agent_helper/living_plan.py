"""Chunk 3: versioned plan with explicit revision log."""
import json
from pathlib import Path

from .util import now

REQUIRED = ("trigger", "what_changed", "why")


class LivingPlan:
    def __init__(self, path=".cache/agent-helper/plan.json"):
        self.path = Path(path)

    def _load(self):
        if not self.path.exists():
            return {"versions": [], "revisions": []}
        return json.loads(self.path.read_text())

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2))

    def create(self, steps, questions=()):
        """Upfront baseline (v1) + batched clarifying questions."""
        data = self._load()
        if data["versions"]:
            raise ValueError("plan already exists; use revise()")
        data["versions"].append({"plan_version": 1, "steps": list(steps)})
        data["questions"] = list(questions)
        self._save(data)
        return data["versions"][-1]

    def current(self):
        v = self._load()["versions"]
        return v[-1] if v else None

    def revise(self, steps, trigger, what_changed, why):
        for k, val in zip(REQUIRED, (trigger, what_changed, why)):
            if not val:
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

    def log(self):
        return self._load()["revisions"]
