"""Tests for the context-nudge watcher, driving fake transcripts of each harness."""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/context-nudge/skills/track-context/scripts/context_nudge.py"
spec = importlib.util.spec_from_file_location("context_nudge", SCRIPT)
cn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cn)


def claude_line(tokens, sidechain=False, msg="m1"):
    return json.dumps({"type": "assistant", "isSidechain": sidechain, "message": {
        "id": msg, "content": [{"type": "text", "text": "x"}],
        "usage": {"input_tokens": 2, "cache_read_input_tokens": tokens - 1002, "cache_creation_input_tokens": 1000}}})


CLAUDE_COMPACT = json.dumps({"type": "system", "subtype": "compact_boundary"})


def codex_line(tokens, window=258400):
    return json.dumps({"type": "event_msg", "payload": {"type": "token_count", "info": {
        "last_token_usage": {"input_tokens": tokens, "cached_input_tokens": tokens - 10}, "model_context_window": window}}})


def agy_line(tokens):
    return json.dumps({"type": "PLANNER_RESPONSE", "input_tokens": 2000, "cache_read_tokens": tokens - 2000})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.env = {"HOME": str(self.home), "XDG_STATE_HOME": str(self.root / "state"), "PATH": os.environ.get("PATH", "")}
        self.store = cn.Store(cn.state_root(self.env))

    def tearDown(self):
        self.tmp.cleanup()

    def claude(self, session, *lines):
        path = self.home / ".claude/projects/-repo" / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(line + "\n" for line in lines))
        self.env["CLAUDE_CODE_SESSION_ID"] = session
        return path

    def append(self, path, *lines):
        with open(path, "a") as handle:
            handle.write("".join(line + "\n" for line in lines))

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cn.main(list(argv), env=self.env)
        return code, out.getvalue(), err.getvalue()


class StateRoot(unittest.TestCase):
    def test_platform_roots(self):
        home = Path("/h")
        self.assertEqual(cn.state_root({"XDG_STATE_HOME": "/x"}, home, "posix"), Path("/x/rickdiculousli-tools/context-nudge"))
        self.assertEqual(cn.state_root({"XDG_STATE_HOME": "rel"}, home, "posix"), home / ".local/state/rickdiculousli-tools/context-nudge")
        self.assertEqual(cn.state_root({"LOCALAPPDATA": ""}, home, "nt"), home / "AppData/Local/rickdiculousli-tools/context-nudge/state")


class Reading(Base):
    def test_claude_newest_main_thread_message(self):
        path = self.claude("s1", claude_line(100_000), claude_line(320_000, msg="m2"), claude_line(5_000, sidechain=True, msg="m3"))
        self.assertEqual(cn.measure("claude", path), (320_000, None))

    def test_claude_compaction_newer_than_usage(self):
        path = self.claude("s2", claude_line(400_000), CLAUDE_COMPACT)
        self.assertEqual(cn.measure("claude", path), cn.COMPACTED)

    def test_codex_skips_zero_counts_and_reads_window(self):
        path = self.root / "rollout.jsonl"
        path.write_text("\n".join([codex_line(240_000), json.dumps({"type": "compacted", "payload": {}}), codex_line(0), codex_line(19_000)]) + "\n")
        self.assertEqual(cn.measure("codex", path), (19_000, 258400))
        path.write_text("\n".join([codex_line(240_000), json.dumps({"type": "compacted", "payload": {}}), codex_line(0)]) + "\n")
        self.assertEqual(cn.measure("codex", path), cn.COMPACTED)

    def test_antigravity(self):
        path = self.root / "transcript.jsonl"
        path.write_text(agy_line(380_000) + "\n")
        self.assertEqual(cn.measure("antigravity", path), (380_000, None))
        self.append(path, json.dumps({"type": "CHECKPOINT"}))
        self.assertEqual(cn.measure("antigravity", path), cn.COMPACTED)

    def test_unreadable_says_nothing(self):
        path = self.claude("s3", "not json", json.dumps({"type": "assistant", "message": {"usage": {"input_tokens": 0}}}))
        self.assertIsNone(cn.measure("claude", path))
        self.assertIsNone(cn.measure("claude", self.root / "missing.jsonl"))

    def test_large_transcript_tail_still_finds_usage(self):
        filler = json.dumps({"type": "user", "message": {"content": "y" * 4000}})
        path = self.claude("s4", claude_line(333_000), *[filler] * 100)
        self.assertGreater(path.stat().st_size, cn.TAIL_FIRST * 4)
        self.assertEqual(cn.measure("claude", path), (333_000, None))

    def test_find_session_by_harness_env(self):
        self.claude("abc", claude_line(1000))
        harness, session, path = cn.find_session(self.env)
        self.assertEqual((harness, session), ("claude", "abc"))
        self.env["CLAUDE_CODE_SESSION_ID"] = "../x"
        self.assertIsNone(cn.find_session(self.env))
        rollout = self.home / ".codex/sessions/2026/11/28/rollout-2026-11-28T00-00-00-th1.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text(codex_line(5000) + "\n")
        self.env["CODEX_THREAD_ID"] = "th1"
        self.assertEqual(cn.find_session(self.env)[:2], ("codex", "th1"))


class Owed(Base):
    record = {"harness": "claude", "level": 0, "tokens": 0, "state_file": "cache/plan.md"}

    def walk(self, record, readings):
        lines = []
        for reading in readings:
            line, new = cn.owed(record, reading)
            if new:
                record.update(new)
            lines.append(line)
        return lines

    def test_each_level_once_in_order(self):
        record = dict(self.record)
        lines = self.walk(record, [(200_000, None), (251_000, None), (304_000, None), (352_000, None),
                                   (360_000, None), (401_000, None), (452_000, None), (900_000, None)])
        self.assertEqual(lines[0], "")
        self.assertIn("is 251k. Compact now only if the earlier context is completely detached", lines[1])
        self.assertIn("You'll hear again at 350k.", lines[1])
        self.assertIn("ask the operator to send `/compact", lines[1])
        self.assertEqual(lines[2], "")
        self.assertIn("is 352k. Compact at your next milestone", lines[3])
        self.assertIn("cache/plan.md", lines[3])
        self.assertEqual(lines[4], "")
        self.assertIn("is 401k. Compact at the next safe point", lines[5])
        self.assertEqual(lines[6:], ["", ""])

    def test_compaction_said_once_then_levels_again(self):
        record = dict(self.record, level=400_000, tokens=412_000)
        lines = self.walk(record, [(38_000, None), (40_000, None), (255_000, None)])
        self.assertIn("compacted (412k -> 38k); read cache/plan.md", lines[0])
        self.assertEqual(lines[1], "")
        self.assertIn("is 255k", lines[2])

    def test_raised_setting_is_silent(self):
        record = dict(self.record, level=300_000, tokens=305_000, overrides={"nudge_from": 350_000, "compact_from": 360_000})
        line, new = cn.owed(record, (306_000, None))
        self.assertEqual(line, "")
        self.assertEqual(new["level"], 0)

    def test_known_window_scales_defaults(self):
        c = cn.thresholds({"overrides": {"every": 50_000}}, 500_000)
        self.assertEqual(c, {"nudge_from": 125_000, "compact_from": 175_000, "compact_soon": 200_000})
        line, _ = cn.owed(dict(self.record, harness="codex"), (176_000, 500_000))
        self.assertIn("176k of a 500k window. Compact at your next milestone", line)
        self.assertIn("`/compact`, then `Resume: read cache/plan.md", line)

    def test_t3_thread_and_antigravity_compact_wording(self):
        record = dict(self.record, harness="antigravity", t3_thread="th-9", level=0)
        line, _ = cn.owed(record, (420_000, None))
        self.assertIn("t3_thread_send (threadId th-9, mode queue)", line)
        self.assertIn("compacts and continues", line)

    def test_off(self):
        record = dict(self.record, overrides={"nudge_from": 0})
        self.assertEqual(cn.owed(record, (900_000, None)), ("", None))


class Watching(Base):
    def track(self, *extra):
        code, out, err = self.run_main("start", "--deliver", "stdout", "--state-file", "cache/plan.md", *extra)
        self.assertEqual(code, 0, err)
        return out

    def test_start_without_t3_points_claude_at_watch_once(self):
        self.claude("w1", claude_line(100_000))
        out = self.track()
        self.assertIn("Tracking claude session w1 (context 100k)", out)
        self.assertIn("watch --once", out)

    def test_watch_once_prints_first_nudge_and_records_it(self):
        path = self.claude("w2", claude_line(100_000))
        self.track()
        key = cn.session_key("claude", "w2")
        ticks = iter(range(10_000))

        def sleep(_):
            n = next(ticks)
            if n == 2:
                self.append(path, claude_line(355_000, msg="m9"))
            if n > 50:
                raise AssertionError("watcher never printed")

        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cn.watch(self.store, key, once=True, poll=0, sleep=sleep), 0)
        self.assertIn("context is 355k. Compact at your next milestone", out.getvalue())
        self.assertEqual(self.store.load(key)["level"], 350_000)

    def test_failed_send_is_retried_not_recorded(self):
        path = self.claude("w3", claude_line(260_000))
        self.track()
        key = cn.session_key("claude", "w3")
        self.store.update(key, t3_thread="th-1")
        sends = []

        def send(thread, message):
            sends.append(message)
            return len(sends) > 1

        def sleep(_):
            if len(sends) == 2:
                self.store.update(key, enabled=False)

        with patch.object(cn, "send_t3", send), patch.object(cn, "thread_gone", lambda thread: False):
            self.assertEqual(cn.watch(self.store, key, once=False, poll=0, sleep=sleep), 0)
        self.assertEqual(len(sends), 2)
        self.assertIn("An automated message from the context watcher", sends[1])
        self.assertEqual(self.store.load(key)["level"], 250_000)

    def test_watcher_resets_silently_after_compaction(self):
        path = self.claude("w7", claude_line(38_000))
        self.track()
        key = cn.session_key("claude", "w7")
        self.store.update(key, t3_thread="th-1", level=400_000, tokens=412_000)
        sends = []

        def sleep(_):
            self.store.update(key, enabled=False)

        with patch.object(cn, "send_t3", lambda thread, message: sends.append(message) or True), \
                patch.object(cn, "thread_gone", lambda thread: False):
            cn.watch(self.store, key, once=False, poll=0, sleep=sleep)
        self.assertEqual(sends, [])
        record = self.store.load(key)
        self.assertEqual((record["level"], record["tokens"]), (0, 38_000))
        code, out, _ = self.run_main("check")
        self.assertNotIn("compacted", out)

    def test_exits_after_repeated_failed_sends(self):
        self.claude("w5", claude_line(260_000))
        self.track()
        key = cn.session_key("claude", "w5")
        self.store.update(key, t3_thread="th-1")
        sends = []
        with patch.object(cn, "send_t3", lambda thread, message: sends.append(message) and False), \
                patch.object(cn, "thread_gone", lambda thread: False), redirect_stdout(io.StringIO()):
            self.assertEqual(cn.watch(self.store, key, once=False, poll=0, sleep=lambda _: None), 1)
        self.assertEqual(len(sends), cn.MAX_FAILED_SENDS)
        self.assertEqual(self.store.load(key)["level"], 0)

    def test_exits_when_thread_is_gone(self):
        self.claude("w6", claude_line(260_000))
        self.track()
        key = cn.session_key("claude", "w6")
        self.store.update(key, t3_thread="th-1")
        with patch.object(cn, "send_t3", lambda thread, message: self.fail("sent into a gone thread")), \
                patch.object(cn, "thread_gone", lambda thread: True), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cn.watch(self.store, key, once=False, poll=0, sleep=lambda _: None), 0)
        self.assertIn("archived, settled or deleted", out.getvalue())

    def test_thread_gone_reads_t3(self):
        def fake(rc, out):
            return lambda *a, **k: subprocess.CompletedProcess(a, rc, out, "")
        with patch.object(cn.shutil, "which", lambda name: "/bin/t3"):
            for rc, out, gone in [(0, '{"thread":{"archived":false,"settled":false}}', False),
                                  (0, '{"thread":{"archived":true}}', True),
                                  (0, '{"thread":{"settled":true}}', True),
                                  (1, "Thread x is no longer available.", True),
                                  (1, "connect ECONNREFUSED", False)]:
                with patch.object(cn.subprocess, "run", fake(rc, out)):
                    self.assertEqual(cn.thread_gone("x"), gone, out)

    def test_check_changes_nothing(self):
        self.claude("w4", claude_line(360_000))
        self.track()
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 0)
        self.assertIn("context 360k (claude session w4, tracked, no watcher running): Compact at your next milestone", out)
        self.assertEqual(self.store.load(cn.session_key("claude", "w4"))["level"], 0)
        code, out, _ = self.run_main("check", "--json")
        self.assertEqual(json.loads(out)["tokens"], 360_000)

    def test_no_session_is_an_actionable_error(self):
        code, _, err = self.run_main("start")
        self.assertEqual(code, 2)
        self.assertIn("CLAUDE_CODE_SESSION_ID", err)

    def test_prune_keeps_live_watchers_and_fresh_records(self):
        self.store.save("old", {"enabled": True})
        self.store.save("fresh", {"enabled": True})
        self.store.save("held", {"enabled": True})
        past = time.time() - cn.KEEP - 60
        for key in ("old", "held"):
            os.utime(self.store.path(key), (past, past))
        held = self.store.claim("held")
        try:
            self.store.prune(time.time())
        finally:
            held.close()
        self.assertIsNone(self.store.load("old"))
        self.assertIsNotNone(self.store.load("fresh"))
        self.assertIsNotNone(self.store.load("held"))


@unittest.skipIf(os.name == "nt", "the fake t3 is a POSIX shell script")
class DetachedWatcher(Base):
    def test_start_in_t3_sends_into_the_thread_and_stop_ends_it(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        sent = self.root / "sent.txt"
        fake = bin_dir / "t3"
        fake.write_text("#!/bin/sh\n"
                        "if [ \"$2\" = show ]; then echo '{\"thread\":{\"archived\":false}}'; exit 0; fi\n"
                        f"echo \"$@\" >> '{sent}'\ncat >> '{sent}'\n")
        fake.chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"
        self.env["T3CODE_THREAD_ID"] = "thread-7"
        self.claude("d1", claude_line(320_000))
        env = {**os.environ, **self.env}
        env.pop("CODEX_THREAD_ID", None)
        env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        start = subprocess.run([sys.executable, str(SCRIPT), "start", "--state-file", "cache/plan.md"],
                               env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertIn("sends each nudge into T3 thread thread-7", start.stdout)
        deadline = time.time() + 20
        while time.time() < deadline and not (sent.exists() and "Compact at your next milestone" in sent.read_text()):
            time.sleep(0.2)
        text = sent.read_text()
        self.assertIn("thread send thread-7 -", text)
        self.assertIn("context is 320k", text)
        stop = subprocess.run([sys.executable, str(SCRIPT), "stop"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(stop.returncode, 0, stop.stderr)
        self.assertEqual(stop.stdout.strip(), "Stopped tracking this session.")


if __name__ == "__main__":
    unittest.main()
