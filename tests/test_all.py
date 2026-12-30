import json, os, tempfile, threading, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_helper.living_plan import LivingPlan
from agent_helper.step_guard import StepGuard
from agent_helper import mcp_server
from agent_helper import tool_resolver as tr
from agent_helper.util import append_jsonl

TOOL = "nonexistent-xyz"


def cfg(t, **kw):
    c = {"enabled": False, "mode": "ask", "allowlist": ["ffmpeg", TOOL, "convert"],
         "trusted_sources": ["apt", "brew", "winget"], "log_path": f"{t}/log.jsonl",
         "linked_dirs": [], "skill_dirs": [], "cache_path": f"{t}/cache.json",
         "package_map": {}}
    c.update(kw); return c


class FakeRunner:
    def __init__(self, install_rc=0, state=None, sudo_ok=True):
        self.calls, self.install_rc, self.state, self.sudo_ok = [], install_rc, state, sudo_ok

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd == ["sudo", "-n", "true"]:
            return SimpleNamespace(returncode=0 if self.sudo_ok else 1, stdout="", stderr="password required")
        if "install" in cmd:
            if self.install_rc == 0 and self.state is not None:
                self.state["installed"] = True
            return SimpleNamespace(returncode=self.install_rc, stdout="", stderr="boom")
        if cmd[:2] == ["apt-cache", "policy"]:
            return SimpleNamespace(returncode=0, stdout="x:\n  Candidate: 1.2.3\n", stderr="")
        if cmd[:2] == ["apt-cache", "show"]:
            return SimpleNamespace(returncode=0, stdout="Package: x\nSHA256: abc123\n", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    def installs(self):
        return [c for c in self.calls if "install" in c]


def fake_which(state, manager="apt-get", tool_name=TOOL):
    def which(name):
        if name == manager:
            return f"/usr/bin/{manager}"
        if name == tool_name and state.get("installed"):
            return f"/usr/bin/{tool_name}"
        return None
    return which


def events(t):
    return [json.loads(l)["event"] for l in Path(f"{t}/log.jsonl").read_text().splitlines()]


def make_exe(path):
    Path(path).write_text("#!/bin/sh\n"); os.chmod(path, 0o755)


class Resolver(unittest.TestCase):
    def test_path_hit_and_cached(self):
        with tempfile.TemporaryDirectory() as t:
            r = tr.resolve("sh", cfg(t))
            self.assertEqual((r["status"], r["found_in"]), ("found", "PATH"))
            self.assertIn("sh", json.loads(Path(f"{t}/cache.json").read_text()))

    def test_linked_dir_hit(self):
        with tempfile.TemporaryDirectory() as t:
            make_exe(f"{t}/mytool")
            r = tr.resolve("mytool", cfg(t, linked_dirs=[t]))
            self.assertEqual(r["found_in"], "linked_dir")

    def test_cache_hit_and_stale_removed(self):
        with tempfile.TemporaryDirectory() as t:
            make_exe(f"{t}/cachedtool")
            Path(f"{t}/cache.json").write_text(json.dumps(
                {"cachedtool": {"path": f"{t}/cachedtool"}, "gone": {"path": f"{t}/nope"}}))
            self.assertEqual(tr.resolve("cachedtool", cfg(t))["found_in"], "cache")
            with mock.patch.object(tr.shutil, "which", lambda n: None):
                tr.resolve("gone", cfg(t, trusted_sources=[]), runner=FakeRunner())
            self.assertNotIn("gone", json.loads(Path(f"{t}/cache.json").read_text()))

    def test_skill(self):
        with tempfile.TemporaryDirectory() as t:
            Path(f"{t}/foo").mkdir(); Path(f"{t}/foo/SKILL.md").write_text("x")
            c = cfg(t, skill_dirs=[t])
            self.assertEqual(tr.resolve("skill:foo", c)["status"], "found")
            r = tr.resolve("skill:bar", c)
            self.assertEqual((r["status"], r["action"]), ("missing", "report_only"))

    def test_resolve_task_dedupe(self):
        with tempfile.TemporaryDirectory() as t:
            out = tr.resolve_task(["sh", "sh", "skill:x", "sh"], cfg(t))
            self.assertEqual([o["tool"] for o in out], ["sh", "skill:x"])

    def test_no_trusted_source_blocks_every_mode(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(tr.shutil, "which", lambda n: None):
                for m in ("ask", "dry-run", "auto"):
                    r = tr.resolve(TOOL, cfg(t, mode=m, enabled=True), runner=FakeRunner(), interactive=True)
                    self.assertEqual(r["action"], "blocked_no_trusted_source")

    def test_package_map_default_and_override(self):
        with tempfile.TemporaryDirectory() as t:
            runner = FakeRunner()
            with mock.patch.object(tr.shutil, "which", fake_which({}, tool_name="convert")):
                r = tr.resolve("convert", cfg(t, mode="dry-run"), runner=runner)
                self.assertEqual(r["package"], "imagemagick")
                self.assertIn("imagemagick", r["command"])
                self.assertEqual(r["target_path"], "/usr/bin/convert")
                r2 = tr.resolve("convert", cfg(t, mode="dry-run", package_map={"convert": "graphicsmagick"}), runner=runner)
                self.assertEqual(r2["package"], "graphicsmagick")
                self.assertIn("graphicsmagick", r2["command"])


class Modes(unittest.TestCase):
    def run_mode(self, t, runner=None, **kw):
        state = {}
        runner = runner or FakeRunner(state=state)
        runner.state = state
        with mock.patch.object(tr.shutil, "which", fake_which(state)):
            return tr.resolve(TOOL, cfg(t, **{k: v for k, v in kw.items() if k in cfg(t)}),
                              runner=runner, prompt_fn=kw.get("prompt_fn", lambda p: "n"),
                              interactive=kw.get("interactive", False)), runner

    def test_ask_non_interactive(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t)
            self.assertEqual(r["action"], "needs_approval"); self.assertFalse(run.installs())

    def test_ask_decline(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, interactive=True, prompt_fn=lambda p: "n")
            self.assertEqual(r["action"], "declined"); self.assertFalse(run.installs())
            self.assertIn("declined", events(t))

    def test_ask_yes_installs(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, interactive=True, prompt_fn=lambda p: "y")
            self.assertEqual(r["action"], "installed"); self.assertEqual(len(run.installs()), 1)
            self.assertTrue({"check", "prompt", "approved", "install"} <= set(events(t)))

    def test_dry_run(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, mode="dry-run")
            self.assertEqual(r["action"], "dry_run_preview")
            self.assertEqual((r["version"], r["checksum"], r["target_path"]),
                             ("1.2.3", "abc123", f"/usr/bin/{TOOL}"))
            self.assertFalse(run.installs())

    def test_auto_blocked(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, mode="auto")
            self.assertEqual(r["action"], "blocked_auto_disabled")
            r, run = self.run_mode(t, mode="auto", enabled=True, allowlist=[])
            self.assertEqual(r["action"], "blocked_not_allowlisted")
            self.assertFalse(run.installs())

    def test_auto_non_interactive_sudo_guard(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(tr, "_is_root", return_value=False):
                r, run = self.run_mode(t, runner=FakeRunner(sudo_ok=False), mode="auto", enabled=True)
                self.assertEqual(r["action"], "blocked_needs_sudo")
                self.assertFalse(run.installs())
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(tr, "_is_root", return_value=False):
                r, run = self.run_mode(t, runner=FakeRunner(sudo_ok=True), mode="auto", enabled=True)
                self.assertEqual(r["action"], "installed")
                self.assertEqual(run.installs()[0][:3], ["sudo", "-n", "apt-get"])

    def test_auto_success_and_failure(self):
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, mode="auto", enabled=True)
            self.assertEqual(r["action"], "installed")
        with tempfile.TemporaryDirectory() as t:
            r, run = self.run_mode(t, runner=FakeRunner(install_rc=1), mode="auto", enabled=True)
            self.assertEqual((r["action"], r["returncode"]), ("install_failed", 1))


class Guard(unittest.TestCase):
    def mk(self, t, **kw):
        return StepGuard(f"{t}/s.json", f"{t}/s.log", **kw)

    def test_non_zero_exit(self):
        with tempfile.TemporaryDirectory() as t:
            r = self.mk(t).check("s1", "cmd", 3, "boom")
            self.assertEqual((r["status"], r["trigger"]), ("blocked", "non_zero_exit_code"))
            self.assertEqual((r["evidence"]["exit_code"], r["evidence"]["error_output"]), (3, "boom"))

    def test_missing_and_empty_output(self):
        with tempfile.TemporaryDirectory() as t:
            g = self.mk(t)
            r = g.check("a", "c", 0, outputs=[f"{t}/nope"])
            self.assertEqual(r["trigger"], "missing_output_file"); self.assertIn("was not created", r["detail"])
            Path(f"{t}/e").write_text("")
            r = g.check("b", "c", 0, outputs=[f"{t}/e"])
            self.assertIn("is empty", r["detail"])
            self.assertNotEqual(g.status("a"), "completed")

    def test_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            g = self.mk(t)
            g.register("s1"); g.register("s2", ["s1"]); g.register("s3", ["s2"])
            g.check("s1", "c", 1, "e")
            self.assertEqual(g.status("s2"), "blocked_by_dependency")
            self.assertEqual(g.status("s3"), "blocked_by_dependency")
            self.assertFalse(g.can_run("s2"))
            g.check("s1", "c", 0)
            self.assertEqual(g.status("s1"), "completed"); self.assertEqual(g.status("s2"), "pending")
            self.assertTrue(g.can_run("s2")); self.assertFalse(g.can_run("s3"))

    def test_run_enforces_dependencies(self):
        with tempfile.TemporaryDirectory() as t:
            g = self.mk(t)
            g.register("s1"); g.register("s2", ["s1"])
            calls = []
            def runner(cmd, **kw):
                calls.append(cmd)
                return SimpleNamespace(returncode=0 if cmd[0] == "ok" else 2, stdout="", stderr="err")
            r = g.run("s2", "ok", runner=runner)
            self.assertEqual(r["status"], "blocked_by_dependency")
            self.assertEqual(r["unmet_dependencies"], ["s1"])
            self.assertFalse(calls)
            self.assertEqual(g.run("s1", "ok", runner=runner)["status"], "completed")
            self.assertEqual(g.run("s2", "fail", runner=runner)["status"], "blocked")
            self.assertEqual(len(calls), 2)

    def test_repeat_and_persistence(self):
        with tempfile.TemporaryDirectory() as t:
            self.mk(t).check("s", "c", 1, "e")
            self.mk(t).check("s", "c", 1, "e")  # new instance, same state file
            r = self.mk(t).check("s", "c", 1, "e")
            self.assertEqual((r["status"], r["trigger"]), ("cleared", "repeated_identical_failure"))

    def test_clear_record_keys(self):
        with tempfile.TemporaryDirectory() as t:
            g = self.mk(t)
            g.check("s", "c", 1, "e")
            r = g.clear("s")
            self.assertEqual(set(r), {"step_id", "status", "trigger", "detail", "cleared_at", "evidence"})
            self.assertEqual(g.last_cleared("s")["step_id"], "s")
            with self.assertRaises(ValueError): g.clear("s")  # no longer blocked
            g.register("ok")
            with self.assertRaises(ValueError): g.clear("ok")

    def test_concurrent_writes_valid(self):
        with tempfile.TemporaryDirectory() as t:
            g = self.mk(t)
            log = f"{t}/conc.jsonl"
            errors = []
            def worker(i):
                try:
                    g.check(f"s-{i}", "cmd", 0)
                    append_jsonl(log, {"i": i})
                except Exception as exc:
                    errors.append(exc)
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
            for th in threads: th.start()
            for th in threads: th.join()
            self.assertFalse(errors)
            state = json.loads(Path(f"{t}/s.json").read_text())
            self.assertEqual(len(state), 20)
            lines = Path(log).read_text().splitlines()
            self.assertEqual(len(lines), 20)
            self.assertEqual({json.loads(l)["i"] for l in lines}, set(range(20)))


class Plan(unittest.TestCase):
    def test_versions_and_required(self):
        with tempfile.TemporaryDirectory() as t:
            p = LivingPlan(f"{t}/p.json"); p.create(["a", "b"])
            p.revise(["a", "c"], "trig", "b->c", "b failed")
            e = p.revise(["a", "c", "d"], "trig", "add d", "needed")
            self.assertEqual((e["plan_version"], e["previous_version"]), (3, 2))
            self.assertEqual(p.version(1)["steps"], ["a", "b"])
            self.assertEqual(p.version(2)["steps"], ["a", "c"])
            self.assertEqual(len(p.log()), 2)
            for bad in (("", "w", "y"), ("t", "", "y"), ("t", "w", " ")):
                with self.assertRaises(ValueError): p.revise([], *bad)

    def test_from_guard_and_resolver(self):
        with tempfile.TemporaryDirectory() as t:
            g = StepGuard(f"{t}/s.json", f"{t}/s.log"); g.check("step-04", "c", 0, outputs=["/nope"])
            rec = g.clear("step-04")
            p = LivingPlan(f"{t}/p.json"); p.create(["x"])
            e = p.revise_from_guard(rec, ["y"], "changed")
            self.assertEqual(e["trigger"], "step_guard_failure"); self.assertIn("step-04", e["why"])
            e = p.revise_from_resolver({"tool": "ffmpeg", "status": "missing", "action": "needs_approval"}, ["z"], "c")
            self.assertEqual(e["trigger"], "missing_tool")

    def test_questions(self):
        with tempfile.TemporaryDirectory() as t:
            p = LivingPlan(f"{t}/p.json"); p.create(["a"], ["q1?", "q2?"])
            self.assertEqual(len(p.unanswered()), 2)
            p.answer(0, "yes")
            self.assertEqual([q["question"] for q in p.unanswered()], ["q2?"])


class McpServer(unittest.TestCase):
    def test_protocol_and_tools(self):
        with tempfile.TemporaryDirectory() as t:
            g = StepGuard(f"{t}/s.json", f"{t}/s.log")
            p = LivingPlan(f"{t}/p.json")
            init = mcp_server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, g, p)
            self.assertEqual(init["result"]["serverInfo"]["name"], "agent-helper")
            self.assertIsNone(mcp_server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}, g, p))
            self.assertEqual(mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"}, g, p)["result"], {})
            tlist = mcp_server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, g, p)
            self.assertEqual(len(tlist["result"]["tools"]), 7)
            bad_method = mcp_server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "nope"}, g, p)
            self.assertEqual(bad_method["error"]["code"], -32601)

            def call(name, args):
                resp = mcp_server.handle_message(
                    {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": name, "arguments": args}},
                    g, p,
                )
                return json.loads(resp["result"]["content"][0]["text"]), resp["result"]["isError"]

            cfg_path = f"{t}/cfg.toml"
            Path(cfg_path).write_text(f'[auto_install]\nlog_path = "{t}/log.jsonl"\n[resolver]\ncache_path = "{t}/c.json"\n')
            res, err = call("resolve_tools", {"items": ["sh"], "mode": "dry-run", "config_path": cfg_path})
            self.assertFalse(err); self.assertEqual(res[0]["status"], "found")

            _, err = call("guard_register", {"step_id": "s1"})
            self.assertFalse(err)
            res, err = call("guard_check", {"step_id": "s1", "exit_code": 1, "error": "bad"})
            self.assertFalse(err); self.assertEqual(res["status"], "blocked")
            res, err = call("guard_clear", {"step_id": "s1"})
            self.assertFalse(err); self.assertEqual(res["status"], "cleared")

            _, err = call("plan_create", {"steps": ["a", "b"], "questions": ["q?"]})
            self.assertFalse(err)
            res, err = call("plan_revise", {"steps": ["a", "c"], "what_changed": "b->c", "from_guard_step": "s1"})
            self.assertFalse(err); self.assertEqual(res["trigger"], "step_guard_failure")
            res, err = call("plan_show", {"include_log": True})
            self.assertFalse(err); self.assertEqual(len(res["revisions"]), 1)

            _, err = call("unknown_tool", {})
            self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
