import os, tempfile, unittest
from pathlib import Path
from agent_helper.living_plan import LivingPlan
from agent_helper.step_guard import StepGuard
from agent_helper.tool_resolver import resolve


def cfg(tmp, **kw):
    c = {"enabled": False, "mode": "ask", "allowlist": ["ffmpeg"],
         "trusted_sources": ["apt", "brew", "winget"], "log_path": f"{tmp}/log.jsonl"}
    c.update(kw); return c


class Resolver(unittest.TestCase):
    def test_found_on_path(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(resolve("sh", cfg(t))["status"], "found")

    def test_ask_does_not_install(self):
        with tempfile.TemporaryDirectory() as t:
            calls = []
            r = resolve("nonexistent-xyz", cfg(t), runner=lambda *a, **k: calls.append(a))
            self.assertEqual(r["action"], "needs_approval"); self.assertFalse(calls)

    def test_auto_blocked_unless_enabled_and_allowlisted(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(resolve("nonexistent-xyz", cfg(t, mode="auto"))["action"], "blocked_auto_disabled")
            r = resolve("nonexistent-xyz", cfg(t, mode="auto", enabled=True))
            self.assertEqual(r["action"], "blocked_not_allowlisted")

    def test_dry_run(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(resolve("nonexistent-xyz", cfg(t, mode="dry-run"))["action"], "dry_run_preview")


class Guard(unittest.TestCase):
    def test_exit_code_and_missing_output_and_repeat(self):
        with tempfile.TemporaryDirectory() as t:
            g = StepGuard(f"{t}/s.jsonl")
            self.assertEqual(g.check("s1", "x", 1, "boom")["trigger"], "non_zero_exit_code")
            self.assertEqual(g.check("s2", "x", 0, outputs=[f"{t}/nope"])["trigger"], "missing_output_file")
            self.assertIsNone(g.check("s3", "x", 0))
            g.check("s4", "c", 1, "e"); g.check("s4", "c", 1, "e")
            self.assertEqual(g.check("s4", "c", 1, "e")["trigger"], "repeated_identical_failure")

    def test_empty_output(self):
        with tempfile.TemporaryDirectory() as t:
            Path(f"{t}/o").write_text("")
            self.assertEqual(StepGuard(f"{t}/s").check("s", "x", 0, outputs=[f"{t}/o"])["trigger"], "missing_output_file")


class Plan(unittest.TestCase):
    def test_versions(self):
        with tempfile.TemporaryDirectory() as t:
            p = LivingPlan(f"{t}/p.json"); p.create(["a", "b"])
            e = p.revise(["a", "c"], "step_guard_failure", "b->c", "b failed")
            self.assertEqual((e["plan_version"], e["previous_version"]), (2, 1))
            self.assertEqual(len(p.log()), 1); self.assertEqual(p.current()["steps"], ["a", "c"])
            with self.assertRaises(ValueError): p.revise([], "t", "", "w")


if __name__ == "__main__":
    unittest.main()
