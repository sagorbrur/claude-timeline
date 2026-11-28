"""Tests for cc_timeline. Run:  python3 -m unittest discover -s tests"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin/skills/timeline/scripts"))
import cc_timeline as ct  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
AGENT = "a0123456789abcdef"


def entry(**kw):
    base = {"sessionId": SID, "cwd": "/work/demo", "version": "2.1.300", "isSidechain": False}
    base.update(kw)
    return json.dumps(base)


def assistant(t, blocks, mid="msg_1", out_tokens=10):
    return entry(type="assistant", timestamp=t,
                 message={"id": mid, "model": "claude-test", "role": "assistant", "content": blocks,
                          "usage": {"output_tokens": out_tokens}})


def tool_result(t, tid, text, is_error=False, tur=None):
    return entry(type="user", timestamp=t, toolUseResult=tur or {},
                 message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                       "content": text, "is_error": is_error}]})


def make_session(root):
    proj = root / "projects" / ct.encode_project("/work/demo")
    (proj / SID / "subagents").mkdir(parents=True)
    lines = [
        '{"type":"custom-title","customTitle":"Demo session","sessionId":"%s"}' % SID,
        "this is not json",
        '{"type":"some-future-entry","foo":1}',
        entry(type="user", timestamp="2026-11-01T10:00:00.5Z", origin={"kind": "human"},
              message={"role": "user", "content": "list my files please"}),
        assistant("2026-11-01T10:00:01.123Z", [{"type": "text", "text": "Looking now."}]),
        assistant("2026-11-01T10:00:01.200Z", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                                "input": {"command": "ls -la", "description": "List files"}}]),
        tool_result("2026-11-01T10:00:03Z", "t1", "a.txt\nAPI_KEY=supersecretvalue123 owner me@example.com"),
        assistant("2026-11-01T10:00:04Z", [{"type": "tool_use", "id": "t2", "name": "Read",
                                            "input": {"file_path": "/work/demo/src/app.py"}}], mid="msg_2"),
        tool_result("2026-11-01T10:00:04.5Z", "t2", "No such file", is_error=True),
        assistant("2026-11-01T10:00:05Z", [{"type": "tool_use", "id": "t3", "name": "Agent",
                                            "input": {"description": "Research", "subagent_type": "Explore",
                                                      "prompt": "find things"}}], mid="msg_3"),
        tool_result("2026-11-01T10:00:30Z", "t3", "done", tur={"agentId": AGENT}),
        # old-style inline subagent message: must not show up as a turn
        entry(type="user", timestamp="2026-11-01T10:00:06Z", isSidechain=True,
              message={"role": "user", "content": "sidechain prompt"}),
        entry(type="user", timestamp="2026-11-01T10:01:00Z", origin={"kind": "human"},
              message={"role": "user", "content": "This session is being continued from a previous conversation"}),
        entry(type="user", timestamp="2026-11-01T10:02:00Z", isMeta=True,
              message={"role": "user", "content": "meta stuff"}),
        assistant("2026-11-01T10:02:01Z", [{"type": "tool_use", "id": "t4",
                                            "name": "mcp__claude-in-chrome__navigate",
                                            "input": {"url": "https://example.org"}}], mid="msg_4"),
    ]
    (proj / (SID + ".jsonl")).write_text("\n".join(lines) + "\n")
    sub = [
        assistant("2026-11-01T10:00:10Z", [{"type": "tool_use", "id": "s1", "name": "Grep",
                                            "input": {"pattern": "TODO"}}], mid="sub_1"),
        tool_result("2026-11-01T10:00:11Z", "s1", "3 matches"),
    ]
    (proj / SID / "subagents" / ("agent-%s.jsonl" % AGENT)).write_text("\n".join(sub) + "\n")
    return proj


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj = make_session(self.root)
        self.old_env = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.root)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self.old_env
        self.tmp.cleanup()

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ct.main(list(args))
        return code, buf.getvalue()

    def page_data(self, path):
        text = Path(path).read_text()
        raw = text.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
        return json.loads(raw.replace("<\\/", "</"))


class TestParsing(Base):
    def test_encode_project(self):
        self.assertEqual(ct.encode_project("/home/me/my_project"), "-home-me-my-project")
        self.assertEqual(ct.encode_project("/a/b.c d"), "-a-b-c-d")

    def test_timestamps_any_fraction(self):
        self.assertIsNotNone(ct.ts("2026-11-01T10:00:00.5Z"))
        self.assertIsNotNone(ct.ts("2026-11-01T10:00:01.123Z"))
        self.assertIsNotNone(ct.ts("2026-11-01T10:00:03Z"))
        self.assertIsNone(ct.ts("garbage"))

    def test_turns_calls_and_skips(self):
        d = ct.parse_log(self.proj / (SID + ".jsonl"))
        kinds = [t["kind"] for t in d["turns"]]
        self.assertEqual(kinds, ["human", "compact"])
        self.assertEqual(d["title"], "Demo session")
        self.assertEqual(d["skipped"], 1)
        first = d["turns"][0]
        calls = [i for i in first["items"] if i["kind"] == "call"]
        self.assertEqual([c["name"] for c in calls], ["Bash", "Read", "Agent"])
        self.assertEqual(calls[0]["sum"], "List files")
        self.assertEqual(calls[0]["input"], "ls -la")
        self.assertAlmostEqual(calls[0]["end"] - calls[0]["t"], 1.8, places=2)
        self.assertEqual(calls[1]["sum"], "src/app.py")
        self.assertTrue(calls[1]["error"])
        self.assertEqual(calls[2]["agent_id"], AGENT)
        self.assertEqual(first["out_tokens"], 30)       # msg_1 counted once, plus msg_2 and msg_3
        nav = d["turns"][1]["items"][0]
        self.assertEqual(nav["cat"], "browser")
        self.assertEqual(nav["label"], "Chrome navigate")
        self.assertIsNone(nav["output"])

    def test_subagents_attached(self):
        d = ct.parse_log(self.proj / (SID + ".jsonl"))
        ct.attach_subagents(d, self.proj / SID)
        ct.finish(d)
        agent = [i for i in d["turns"][0]["items"] if i.get("name") == "Agent"][0]
        self.assertEqual([c["name"] for c in agent["children"]], ["Grep"])
        self.assertEqual(d["turns"][0]["n_calls"], 4)

    def test_categories(self):
        self.assertEqual(ct.category("Bash"), "shell")
        self.assertEqual(ct.category("Edit"), "edit")
        self.assertEqual(ct.category("mcp__Blender__execute_blender_code"), "connector")
        self.assertEqual(ct.category("mcp__ccd_turn__update_plan"), "app")
        self.assertEqual(ct.category("mcp__someserver__do"), "connector")
        self.assertEqual(ct.category("Mystery"), "other")


class TestRedaction(Base):
    def test_git_identity_used(self):
        orig = ct.git_identity
        ct.git_identity = lambda: ["octo-handle", "octo@mail.test", "octo"]
        try:
            r = ct.make_redactor()
            out = r("see octo-handle.github.io, mail octo@mail.test, user octo")
        finally:
            ct.git_identity = orig
        for leaked in ("octo-handle", "octo@mail.test", "octo"):
            self.assertNotIn(leaked, out)

    def test_patterns(self):
        r = ct.make_redactor(["Acme Corp"], use_git_identity=False)
        samples = {
            "key sk-ant-api03-abcdefghijklmnopqrstuv": "sk-ant-api03",
            "ghp_abcdefghijklmnopqrstuvwxyz0123": "ghp_",
            "AKIAABCDEFGHIJKLMNOP": "AKIA",
            "Authorization: Bearer abcdefghijklmnopqrstu.vwxyz": "abcdefghijklmnop",
            "password=hunter2hunter2": "hunter2",
            '"api_key": "zzzzzzzzzzzz"': "zzzzzzzzzzzz",
            "mail bob@example.com now": "bob@example.com",
            "https://user:pa55word@host.com/x": "pa55word",
            "Work for ACME corp today": "ACME corp",
            str(Path.home()) + "/secret/file": str(Path.home()),
        }
        for text, leaked in samples.items():
            self.assertNotIn(leaked, r(text), text)
        self.assertEqual(r("ls -la /tmp"), "ls -la /tmp")

    def test_cli_redact(self):
        out = self.root / "out"
        code, log = self.run_cli("-p", "/work/demo", "--latest", "--redact", "-o", str(out))
        self.assertEqual(code, 0)
        page = (out / (SID + ".html")).read_text()
        self.assertNotIn("supersecretvalue123", page)
        self.assertNotIn("me@example.com", page)
        data = self.page_data(out / (SID + ".html"))
        self.assertTrue(data["redacted"])
        self.assertIn("best effort", log)


class TestCli(Base):
    def test_list(self):
        code, out = self.run_cli("-p", "/work/demo")
        self.assertEqual(code, 0)
        self.assertIn("11111111", out)
        self.assertIn("Demo session", out)

    def test_list_projects(self):
        code, out = self.run_cli("--list-projects")
        self.assertIn("/work/demo", out)

    def test_build_by_prefix_and_index(self):
        out = self.root / "out"
        code, _ = self.run_cli("-p", "/work/demo", "1111", "-o", str(out))
        self.assertEqual(code, 0)
        data = self.page_data(out / (SID + ".html"))
        self.assertEqual(data["title"], "Demo session")
        self.assertEqual(data["versions"], ["2.1.300"])
        self.assertIn("supersecretvalue123", json.dumps(data))   # not redacted unless asked
        index = (out / "index.html").read_text()
        self.assertIn(SID + ".html", index)
        self.assertIn("Demo session", index)

    def test_does_not_overwrite_foreign_index(self):
        out = self.root / "site"
        out.mkdir()
        (out / "index.html").write_text("<html>my own website</html>")
        self.run_cli("-p", "/work/demo", "--latest", "-o", str(out))
        self.assertEqual((out / "index.html").read_text(), "<html>my own website</html>")
        self.assertTrue((out / "cc-timeline-index.html").exists())
        # its own index is reused on the next run
        out2 = self.root / "out4"
        self.run_cli("-p", "/work/demo", "--latest", "-o", str(out2))
        self.run_cli("-p", "/work/demo", "--latest", "-o", str(out2))
        self.assertFalse((out2 / "cc-timeline-index.html").exists())

    def test_logs_are_never_changed(self):
        log = self.proj / (SID + ".jsonl")
        before = {p: p.read_bytes() for p in self.root.joinpath("projects").rglob("*") if p.is_file()}
        self.run_cli("-p", "/work/demo", "--all", "--redact", "-o", str(self.root / "out5"))
        after = {p: p.read_bytes() for p in self.root.joinpath("projects").rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertTrue(log.exists())

    def test_build_from_path(self):
        out = self.root / "out2"
        code, _ = self.run_cli(str(self.proj / (SID + ".jsonl")), "-o", str(out))
        self.assertEqual(code, 0)
        self.assertTrue((out / (SID + ".html")).exists())

    def test_project_from_log_folder_and_unknown_prefix(self):
        with self.assertRaises(SystemExit):
            self.run_cli("-p", str(self.proj), "zzzz")

    def test_no_project(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("-p", "/nowhere/at/all")
        self.assertIn("--list-projects", str(cm.exception.code))

    def test_html_is_safe(self):
        # a prompt containing </script> must not break out of the data block
        log = self.proj / (SID + ".jsonl")
        with open(log, "a") as f:
            f.write(entry(type="user", timestamp="2026-11-01T10:05:00Z", origin={"kind": "human"},
                          message={"role": "user", "content": "</script><script>alert(1)</script>"}) + "\n")
        out = self.root / "out3"
        self.run_cli("-p", "/work/demo", "--latest", "-o", str(out))
        page = (out / (SID + ".html")).read_text()
        self.assertNotIn("</script><script>alert(1)", page)
        self.assertEqual(self.page_data(out / (SID + ".html"))["turns"][-1]["prompt"],
                         "</script><script>alert(1)</script>")


if __name__ == "__main__":
    unittest.main()
