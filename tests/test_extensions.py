"""Tests for the Ante-style features: AGENTS.md, project memory, skills, sub-agents, ask_user, permission rules,
background jobs, paging, steering, goals and MCP."""
import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import extensions as ext  # noqa: E402
from test_harness import AutoPerms, FakeClient, Workspace  # noqa: E402
import mini_claude as mc  # noqa: E402


class ExtWorkspace(Workspace):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp()
        self.claude = tempfile.mkdtemp()
        self.old = (ext.HOME, ext.CLAUDE_HOME)
        ext.HOME, ext.CLAUDE_HOME = self.home, self.claude

    def tearDown(self):
        ext.HOME, ext.CLAUDE_HOME = self.old
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.claude, ignore_errors=True)
        super().tearDown()

    def put(self, base, name, text):
        p = os.path.join(base, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(textwrap.dedent(text))
        return p


class TestFrontmatter(unittest.TestCase):
    def test_lenient(self):
        meta, body = ext.parse_frontmatter("---\nname: review\ndescription: Check: bugs and style  # note\n"
                                           "tools:\n  - Read\n  - Grep\nuser-invocable: false\n---\nBody here")
        self.assertEqual(meta["name"], "review")
        self.assertEqual(meta["description"], "Check: bugs and style")
        self.assertEqual(meta["tools"], ["Read", "Grep"])
        self.assertIs(meta["user-invocable"], False)
        self.assertEqual(body, "Body here")

    def test_inline_list_and_no_frontmatter(self):
        self.assertEqual(ext.parse_frontmatter("---\ntools: [Read, Glob]\n---\nx")[0]["tools"], ["Read", "Glob"])
        self.assertEqual(ext.parse_frontmatter("plain"), ({}, "plain"))


class TestInstructions(ExtWorkspace):
    def test_global_then_nearest_project_file(self):
        self.put(self.home, "AGENTS.md", "Be brief.")
        self.write("AGENTS.md", "Run make test.")
        self.write("CLAUDE.md", "ignored when AGENTS.md exists")
        os.makedirs(os.path.join(self.dir, "src", "deep"))
        p = ext.instructions_prompt(os.path.join(self.dir, "src", "deep"))
        self.assertLess(p.index("Be brief."), p.index("Run make test."))
        self.assertNotIn("ignored", p)

    def test_claude_md_fallbacks(self):
        self.put(self.claude, "CLAUDE.md", "global claude rules")
        self.write("CLAUDE.md", "project claude rules")
        p = ext.instructions_prompt(self.dir)
        self.assertIn("global claude rules", p)
        self.assertIn("project claude rules", p)

    def test_in_system_prompt(self):
        self.write("AGENTS.md", "Always use tabs.")
        self.assertIn("Always use tabs.", mc.system_prompt())


class TestProjectMemory(ExtWorkspace):
    def test_typed_memory_and_index(self):
        r = mc.remember("Run tests with make check. Why: CI uses it.", type="feedback", name="Test command")
        self.assertIn("test-command", r)
        idx = ext.memory_index(self.dir)
        self.assertIn("[test-command](test-command.md)", idx)
        with open(os.path.join(ext.memory_dir(self.dir), "test-command.md")) as f:
            self.assertIn("type: feedback", f.read())
        mc.remember("Run tests with make verify.", type="feedback", name="test command")   # replaces, no duplicate
        self.assertEqual(ext.memory_index(self.dir).count("test-command.md"), 1)
        self.assertIn("MEMORY.md", mc.system_prompt())
        self.assertIn("Removed", mc.forget("test-command"))
        self.assertNotIn("test-command", ext.memory_index(self.dir))

    def test_user_type_goes_to_global_memory(self):
        self.assertIn("Saved to memory", mc.remember("Sam likes short answers"))
        self.assertEqual(ext.memory_index(self.dir), "")

    def test_index_cap(self):
        d = ext.memory_dir(self.dir)
        self.put(d, "MEMORY.md", "\n".join(f"- line {i}" for i in range(300)))
        idx = ext.memory_index(self.dir)
        self.assertIn("truncated", idx)
        self.assertNotIn("line 250", idx)

    def test_import_claude_memory_never_overwrites(self):
        src = ext.claude_memory_dir(self.dir)
        self.put(src, "MEMORY.md", "- [a](a.md)")
        self.put(src, "a.md", "from claude")
        self.put(ext.memory_dir(self.dir), "a.md", "mine")
        imported, skipped = ext.import_claude_memory(self.dir)
        self.assertEqual(imported, ["MEMORY.md"])
        self.assertEqual(skipped, ["a.md"])
        with open(os.path.join(ext.memory_dir(self.dir), "a.md")) as f:
            self.assertEqual(f.read(), "mine")


class TestSkills(ExtWorkspace):
    def setUp(self):
        super().setUp()
        self.put(self.home, "skills/commit/SKILL.md", "---\nname: commit\ndescription: Make a git commit\n---\n"
                                                      "Commit the staged files for $ARGUMENTS.")
        self.write(".claude/skills/review/SKILL.md", "---\ndescription: Review code\nargument-hint: <path>\n---\n"
                                                     "Review it carefully.")

    def test_discovery_and_prompt(self):
        sk = ext.find_skills(self.dir)
        self.assertEqual(sk["commit"]["scope"], "u")
        self.assertEqual(sk["review"]["scope"], "p")
        self.assertIn("- review: Review code", mc.system_prompt())

    def test_skill_tool_and_arguments(self):
        self.assertIn("for the login fix", mc.skill("commit", "the login fix"))
        self.assertIn("ARGUMENTS: src/a.py", mc.skill("review", "src/a.py"))
        self.assertIn("no skill called", mc.skill("nope"))

    def test_slash_command_runs_skill(self):
        client = FakeClient([("done", [])])
        agent = mc.Agent(client, AutoPerms())
        list(agent.events("/review src/app.py", {"display": "/review src/app.py"}))
        sent = client.seen[0][-1]["content"]
        self.assertIn("Review it carefully.", sent)
        self.assertIn("src/app.py", sent)


class TestSubagents(ExtWorkspace):
    def test_explorer_runs_read_only_and_returns_answer(self):
        self.write("a.py", "x = 1\n")
        script = [("", [("agent", json.dumps({"task": "find x", "agent_type": "explorer"}))]),
                  ("", [("bash", '{"command": "touch hacked"}')]),      # child: not allowed for explorer
                  ("x is in a.py:1", []),                                # child final answer
                  ("Found it.", [])]                                     # parent
        client = FakeClient(script)
        agent = mc.Agent(client, AutoPerms())
        events = list(agent.events("where is x?"))
        res = [e["result"] for e in events if e["type"] == "tool_end"][0]
        self.assertIn("x is in a.py:1", res)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "hacked")))
        child_tools = {t["function"]["name"] for t in []}
        self.assertTrue(any(e["type"] == "subagent" for e in events))
        del child_tools

    def test_subagent_asked_for_report_when_it_ends_silently(self):
        self.write("a.py", "x = 1\n")
        script = [("", [("agent", json.dumps({"task": "find x", "agent_type": "explorer"}))]),
                  ("", [("read_file", '{"path": "a.py"}')]),
                  ("", []), ("", []), ("", []),                       # child goes quiet
                  ("x is set in a.py", []),                           # answer to the follow-up
                  ("Done.", [])]
        events = list(mc.Agent(FakeClient(script), AutoPerms()).events("where is x?"))
        res = [e["result"] for e in events if e["type"] == "tool_end"][:1]
        self.assertTrue(res and "x is set in a.py" in res[0], res)

    def test_read_only_agent_report_is_not_nudged(self):
        self.write("a.py", "x = 1\n")
        script = [("", [("agent", json.dumps({"task": "Find x and write a short summary", "agent_type": "explorer"}))]),
                  ("", [("read_file", '{"path": "a.py"}')]),
                  ("x is created in a.py on line 1.", []),          # looks like a change claim
                  ("SHOULD NOT BE USED", []), ("Done.", [])]
        events = list(mc.Agent(FakeClient(script), AutoPerms()).events("where is x?"))
        res = [e["result"] for e in events if e["type"] == "tool_end"][:1]
        self.assertIn("x is created in a.py", res[0])

    def test_custom_agent_file_and_unattended_permissions(self):
        self.write(".localpilot/agents/sec.md", "---\nname: sec\ndescription: security review\ntools: Read, Bash\n"
                                                "---\nFind security bugs.")
        self.assertIn("sec", ext.find_agents(self.dir))
        perms = AutoPerms(answer=True)
        script = [("", [("agent", json.dumps({"task": "check", "agent_type": "sec"}))]),
                  ("", [("bash", '{"command": "sudo ls"}')]),     # would need approval → refused, never asked
                  ("blocked by approval", []), ("ok", [])]
        agent = mc.Agent(FakeClient(script), perms)
        list(agent.events("go"))
        self.assertEqual(perms.asked, [])

    def test_subagent_has_no_agent_or_ask_tool(self):
        a = mc.Agent(FakeClient([]), mc.Permissions(), subagent=ext.BUILTIN_AGENTS["general"])
        self.assertNotIn("agent", a.tool_names)
        self.assertNotIn("ask_user", a.tool_names)


class AskPerms(AutoPerms):
    can_ask = True

    def __init__(self, answers):
        super().__init__()
        self.answers = answers

    def ask(self, rid, questions):
        self.questions = questions
        return self.answers


class TestAskUser(ExtWorkspace):
    def test_ask_flow(self):
        perms = AskPerms(["Postgres"])
        script = [("", [("ask_user", json.dumps({"questions": [{"question": "Which DB?",
                                                                 "options": ["Postgres", "SQLite"]}]}))]), ("ok", [])]
        agent, events, _ = self.run_agent(script, perms)
        self.assertEqual(next(e for e in events if e["type"] == "ask")["questions"][0]["options"], ["Postgres", "SQLite"])
        self.assertIn("Which DB? → Postgres", self.tool_results(events)[0])

    def test_skip_and_hidden_without_ui(self):
        script = [("", [("ask_user", json.dumps({"questions": [{"question": "A or B?", "options": ["A", "B"]}]}))]),
                  ("ok", [])]
        _, events, _ = self.run_agent(script, AskPerms(None))
        self.assertIn("skipped", self.tool_results(events)[0])
        self.assertNotIn("ask_user", mc.Agent(FakeClient([]), AutoPerms()).tool_names)


class TestPermissionRules(ExtWorkspace):
    def test_read_only_commands(self):
        for c in ["ls -la", "git status", "cat a.txt | grep x", "git log --oneline -5", "find . -name '*.py'"]:
            self.assertTrue(ext.is_read_only(c), c)
        for c in ["rm a", "ls > out.txt", "git push", "find . -delete", "echo $(whoami)", "git branch -D x",
                  "npm install"]:
            self.assertFalse(ext.is_read_only(c), c)

    def test_strict_mode(self):
        p = mc.Permissions()
        self.assertEqual(p.check("bash", {"command": "git status"})[0], "allow")
        self.assertEqual(p.check("bash", {"command": "npm test"})[0], "ask")
        self.assertEqual(p.check("write_file", {"path": "a.txt"})[0], "ask")

    def test_auto_and_yolo(self):
        p = mc.Permissions(mode="auto")
        self.assertEqual(p.check("bash", {"command": "npm test"})[0], "allow")
        self.assertEqual(p.check("bash", {"command": "sudo ls"})[0], "ask")       # safety still asks
        p.yolo = True
        self.assertEqual(p.mode, "yolo")
        p.yolo = False
        self.assertEqual(p.mode, "auto")                                           # back to the previous mode

    def test_rules(self):
        p = mc.Permissions(rules={"allow": ["Bash(npm run *)", "Write(docs/**)"], "deny": ["bash(git push*)"],
                                  "ask": ["bash(npm run deploy*)"]})
        self.assertEqual(p.check("bash", {"command": "npm run build"})[0], "allow")
        self.assertEqual(p.check("bash", {"command": "npm run deploy prod"})[0], "ask")
        self.assertEqual(p.check("bash", {"command": "git push origin main"})[0], "block")
        self.assertEqual(p.check("write_file", {"path": "docs/a/b.md"})[0], "allow")
        self.assertEqual(p.check("write_file", {"path": "src/a.py"})[0], "ask")
        self.assertTrue(ext.rule_matches("web_fetch(domain:github.com)", "web_fetch",
                                         {"url": "https://api.github.com/x"}))
        self.assertTrue(ext.rule_matches("Bash(npm run:*)", "bash", {"command": "npm run lint"}))

    def test_session_grant_generalizes_to_prefix(self):
        self.assertEqual(ext.grant_pattern("cargo test -p foo"), "cargo test *")
        self.assertEqual(ext.grant_pattern("make"), "make *")
        self.assertEqual(ext.grant_pattern("ls && rm -rf x"), "ls && rm -rf x")
        p = mc.Permissions()
        p.grant("bash", {"command": "cargo test -p foo"})
        self.assertEqual(p.check("bash", {"command": "cargo test --all"})[0], "allow")
        self.assertEqual(p.check("bash", {"command": "cargo publish"})[0], "ask")

    def test_save_rule_and_deny_with_reason(self):
        saved = []
        p = AutoPerms(answer="no:use the read-only endpoint")
        p.on_save = saved.append
        mc.Permissions.grant(p, "bash", {"command": "npm run build"}, save=True)
        self.assertEqual(saved, ["bash(npm run *)"])
        _, events, _ = self.run_agent([("", [("bash", '{"command": "curl -X POST x"}')]), ("ok", [])], p)
        self.assertIn("denied by user: use the read-only endpoint", self.tool_results(events)[0])


class TestJobs(ExtWorkspace):
    def test_inline_result_and_cleanup(self):
        r = mc.bash("echo hi; echo oops >&2; exit 3")
        self.assertIn("hi", r)
        self.assertIn("[stderr]\noops", r)
        self.assertIn("[exit code 3]", r)
        self.assertEqual(os.listdir(ext.jobs_dir()), [])        # small inline output: handle files removed

    def test_background_job_notifies_next_step(self):
        mc.SESSION_ID = "s1"
        r = mc.bash("sleep 0.6; echo finished", max_wait_ms=250)
        self.assertIn("status: running", r)
        self.assertTrue(ext.JOBS.wait_any("s1", 5))
        notes = ext.JOBS.notifications("s1")
        self.assertIn("finished", notes[0])
        self.assertIn("[exit code 0]", notes[0])
        self.assertEqual(ext.JOBS.notifications("s1"), [])     # reported once
        mc.SESSION_ID = ""

    def test_notification_reaches_model(self):
        mc.SESSION_ID = "s2"
        mc.bash("sleep 0.3; echo built", max_wait_ms=250)
        ext.JOBS.wait_any("s2", 5)
        client = FakeClient([("ok", [])])
        list(mc.Agent(client, AutoPerms()).events("status?"))
        self.assertTrue(any("Background job finished" in (m.get("content") or "") for m in client.seen[0]))
        mc.SESSION_ID = ""

    def test_trailing_ampersand_is_stripped(self):
        self.assertIn("[exit code 0]", mc.bash("echo x &"))


class TestPagingAndFiles(ExtWorkspace):
    def test_grep_modes_and_paging(self):
        for i in range(5):
            self.write(f"f{i}.txt", "needle\nhay\nneedle\n")
        self.assertEqual(len(mc.grep("needle", output_mode="files").splitlines()), 5)
        self.assertIn(":2", mc.grep("needle", output_mode="count"))
        page1 = mc.grep("needle", head_limit=3)
        self.assertIn("next_offset: 3", page1)
        page2 = mc.grep("needle", head_limit=3, offset=3)
        self.assertNotEqual(page1.splitlines()[0], page2.splitlines()[0])
        self.assertEqual(mc.grep("zzz"), "No matches.")

    def test_glob_paging(self):
        for i in range(5):
            self.write(f"g{i}.py", "")
        self.assertIn("next_offset: 2", mc.glob_files("*.py", head_limit=2))

    def test_glob_absolute_pattern(self):
        self.write("src/a.rs", "")
        self.write("src/sub/b.rs", "")
        r = mc.glob_files(os.path.join(self.dir, "src", "**", "*.rs"))
        self.assertIn("a.rs", r)
        self.assertIn("sub/b.rs", r)
        self.assertNotIn("No exact match", r)

    def test_image_metadata(self):
        import struct
        png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 640, 480) + b"\x08\x02\x00\x00\x00"
        with open(os.path.join(self.dir, "shot.bin"), "wb") as f:
            f.write(png)
        r = mc.read_file("shot.bin")
        self.assertIn("PNG image", r)
        self.assertIn("640x480", r)


class TestQuietRetry(ExtWorkspace):
    def test_strip_apology(self):
        import guards
        t = ("You're right — I included external links that weren't from any tool results. Here's the corrected "
             "summary:\n\n---\n\n## Summary (corrected)\n\nIt is an egui app.")
        self.assertEqual(guards.strip_retry_apology(t), "## Summary\n\nIt is an egui app.")
        keep = "Sorry is a word.\n\nBut this answer starts with a long first paragraph that is real content."
        self.assertEqual(guards.strip_retry_apology("Here is the plan.\n\nStep 1."), "Here is the plan.\n\nStep 1.")
        del keep

    def test_retry_hides_apology_and_tells_model(self):
        self.write("a.txt", "x")
        client = FakeClient([("Changed a.txt for you.", []),
                             ("You're right, sorry about that.\n\nI could not change a.txt yet.", [])])
        events = list(mc.Agent(client, AutoPerms()).events("change a.txt to say hi"))
        self.assertIn("never saw this check", client.seen[1][-1]["content"])
        rep = [e for e in events if e["type"] == "replace_text"]
        self.assertEqual(rep[0]["text"], "I could not change a.txt yet.")


class TestSteeringAndGoal(ExtWorkspace):
    def test_steer_message_enters_running_turn(self):
        queue = []
        self.write("a.txt", "x")

        class Client(FakeClient):
            def stream(s, messages, tools):
                if len(s.seen) == 0:
                    queue.append("also check b.txt")          # user types while the model works
                return FakeClient.stream(s, messages, tools)
        client = Client([("", [("read_file", '{"path": "a.txt"}')]), ("ok", [])])
        events = list(mc.Agent(client, AutoPerms(), steer=queue).events("read a"))
        self.assertTrue(any(e["type"] == "steered" for e in events))
        self.assertIn("also check b.txt", client.seen[1][-1]["content"])
        self.assertEqual(queue, [])

    def test_judge_goal_parsing(self):
        self.assertEqual(ext.judge_goal(lambda m: '{"status": "met", "feedback": "tests pass"}', "c", "t")[0], "met")
        st, fb = ext.judge_goal(lambda m: 'Sure: {"status":"continue","feedback":"run tests"}', "c", "t")
        self.assertEqual((st, fb), ("continue", "run tests"))
        self.assertEqual(ext.judge_goal(lambda m: "not met yet", "c", "t")[0], "continue")

    def test_thinking_params(self):
        self.assertEqual(ext.thinking_params("auto"), {})
        self.assertFalse(ext.thinking_params("off")["chat_template_kwargs"]["enable_thinking"])


FAKE_MCP = r'''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    if m["method"] == "initialize":
        r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}
    elif m["method"] == "tools/list":
        r = {"tools": [{"name": "add", "description": "Add two numbers",
                        "inputSchema": {"type": "object", "properties": {"a": {"type": "number"},
                                                                         "b": {"type": "number"}}}}]}
    elif m["method"] == "tools/call":
        a = m["params"]["arguments"]
        r = {"content": [{"type": "text", "text": str(a["a"] + a["b"])}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


class TestMCP(ExtWorkspace):
    def test_stdio_server_tools_register_and_run(self):
        script = self.put(self.home, "fake_mcp.py", FAKE_MCP)
        self.put(self.home, "mcp.json", json.dumps({"mcpServers": {"calc": {"command": sys.executable,
                                                                             "args": [script]}}}))
        registered = {}
        ext.start_mcp(lambda n, d, s, fn: registered.__setitem__(n, fn), log=lambda m: None)
        try:
            self.assertIn("mcp__calc__add", registered)
            self.assertEqual(registered["mcp__calc__add"](a=2, b=3), "5")
            self.assertIn("1 tool(s): add", ext.mcp_status())
        finally:
            ext.stop_mcp()
            ext.MCP_SERVERS.clear()


class TestMCPManage(ExtWorkspace):
    def setUp(self):
        super().setUp()
        self.script = self.put(self.home, "fake_mcp.py", FAKE_MCP)
        self.tools = {}

    def tearDown(self):
        ext.stop_mcp()
        ext.MCP_SERVERS.clear()
        super().tearDown()

    def reg(self, n, d, s, fn):
        self.tools[n] = fn

    def test_save_list_toggle_remove(self):
        cmd, args = ext.parse_command_line(f"{sys.executable} '{self.script}'")
        ext.save_mcp_server("calc", {"command": cmd, "args": args, "env": {"TOKEN": "x"}})
        rows = ext.mcp_list()
        self.assertEqual((rows[0]["name"], rows[0]["state"], rows[0]["env"]), ("calc", "stopped", ["TOKEN"]))
        states = []
        ext.start_server("calc", ext.mcp_config()["calc"], self.reg, log=lambda m: None,
                         notify=lambda: states.append(ext.mcp_list()[0]["state"]))
        self.assertEqual(states, ["starting", "connected"])
        self.assertEqual(ext.mcp_list()[0]["tools"][0]["name"], "add")
        self.assertEqual(self.tools["mcp__calc__add"](a=1, b=2), "3")
        ext.set_mcp_enabled("calc", False)
        self.assertEqual(ext.mcp_list()[0]["state"], "off")
        self.assertEqual(ext.mcp_config(), {})
        removed = []
        ext.stop_server("calc", removed.append)
        self.assertEqual(removed, ["mcp__calc__add"])
        ext.save_mcp_server("calc", {"command": cmd, "args": args})       # editing keeps it off
        self.assertEqual(ext.mcp_list()[0]["state"], "off")
        ext.remove_mcp_server("calc")
        self.assertEqual(ext.mcp_list(), [])

    def test_bad_input_and_broken_server(self):
        with self.assertRaises(ValueError):
            ext.save_mcp_server("bad/name", {"command": "x"})
        with self.assertRaises(ValueError):
            ext.save_mcp_server("ok", {})
        ext.save_mcp_server("broken", {"command": "/nonexistent/mcp-server"})
        srv = ext.start_server("broken", ext.mcp_config()["broken"], self.reg, log=lambda m: None)
        self.assertEqual(srv.state, "error")
        row = ext.mcp_list()[0]
        self.assertEqual(row["state"], "error")
        self.assertTrue(row["error"])

    def test_import_from_claude_configs(self):
        desk = self.put(self.claude, "desktop.json", json.dumps({"mcpServers": {
            "github": {"command": "npx", "args": ["-y", "server-github"], "env": {"GITHUB_TOKEN": "t"}},
            "junk": {"note": "no command"}}}))
        ext.save_mcp_server("github", {"command": "mine"})
        code = self.put(self.claude, "code.json", json.dumps({"mcpServers": {"docs": {"url": "https://x/mcp"}}}))
        added, skipped = ext.import_mcp_servers([desk, code, "/nope.json"])
        self.assertEqual((added, skipped), (["docs"], ["github"]))
        self.assertEqual(ext.mcp_config()["github"]["command"], "mine")
        self.assertEqual(ext.mcp_config()["docs"]["url"], "https://x/mcp")


if __name__ == "__main__":
    unittest.main()


class TestGGUFModels(unittest.TestCase):
    def test_split_hf_gguf(self):
        import models
        self.assertEqual(models.split_hf_gguf("unsloth/Qwen3-8B-GGUF/Qwen3-8B-Q4_K_M.gguf"),
                         ("unsloth/Qwen3-8B-GGUF", "Qwen3-8B-Q4_K_M.gguf"))
        self.assertEqual(models.split_hf_gguf("owner/repo/sub/x.gguf"), ("owner/repo", "sub/x.gguf"))
        for local in ("/models/x.gguf", "~/x.gguf", "C:/models/x.gguf", "x.gguf", "owner/x.gguf",
                      "mlx-community/Qwen3-4B-4bit"):
            self.assertIsNone(models.split_hf_gguf(local), local)

    def test_recommended_fits_platform(self):
        import models
        kind, recs = models.recommended()
        self.assertEqual(kind, "mlx" if models.mlx_ok() else "gguf")
        for r in models.RECOMMENDED_GGUF:
            self.assertIsNotNone(models.split_hf_gguf(r["name"]), r["name"])

    def test_find_hf_ggufs(self):
        import models
        with tempfile.TemporaryDirectory() as hub:
            snap = os.path.join(hub, "models--o--r-GGUF", "snapshots", "abc")
            os.makedirs(snap)
            for f in ("m-Q4_K_M.gguf", "mmproj-F16.gguf", "README.md"):
                open(os.path.join(snap, f), "w").close()
            old, models.HF_HUB = models.HF_HUB, hub
            try:
                found = models.find_hf_ggufs()
            finally:
                models.HF_HUB = old
            self.assertEqual([g["name"] for g in found], ["o/r-GGUF/m-Q4_K_M.gguf"])


class TestSSHHint(unittest.TestCase):
    def test_hints(self):
        import engine
        self.assertIn("ssh-keygen -R 10.0.0.5", engine.ssh_hint("Host key verification failed.\n", "me@10.0.0.5"))
        hint = engine.ssh_hint("me@10.0.0.5: Permission denied (publickey).\n", "me@10.0.0.5")
        self.assertIn("authorized_keys" if os.name == "nt" else "ssh-copy-id me@10.0.0.5", hint)
        self.assertIn("same network", engine.ssh_hint("ssh: connect to host x port 22: Operation timed out", "x"))


class TestPyGrep(unittest.TestCase):
    def test_fallback_without_grep(self):
        import mini_claude as mc
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "a.py"), "w") as f:
            f.write("x = 1\nvalue = 42\n")
        with open(os.path.join(d, "b.bin"), "wb") as f:
            f.write(b"\0\0value = 42")
        old_cwd, old_which = mc.CWD, mc.shutil.which
        mc.CWD = d
        mc.shutil.which = lambda name: None
        try:
            self.assertIn("a.py:2:value = 42", mc.grep(r"value = \d+"))
            self.assertNotIn("b.bin", mc.grep(r"value"))
            self.assertIn("a.py", mc.grep("VALUE", output_mode="files", ignore_case=True))
            self.assertIn("a.py:1", mc.grep("value", output_mode="count"))
            self.assertEqual(mc.grep("nothing-here"), "No matches.")
            self.assertIn("bad pattern", mc.grep("(unclosed"))
        finally:
            mc.CWD, mc.shutil.which = old_cwd, old_which
            shutil.rmtree(d, ignore_errors=True)
