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

    def track(self, *extra):
        code, out, err = self.run_main("start", "--deliver", "stdout", "--state-file", "cache/plan.md", *extra)
        self.assertEqual(code, 0, err)
        return out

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
                                   (401_000, None), (452_000, None), (460_000, None), (900_000, None)])
        self.assertEqual(lines[0], "")
        self.assertIn("context 251k. Worth compacting only if earlier context is detached", lines[1])
        self.assertIn("Next: 350k.", lines[1])
        self.assertIn("To compact: update cache/plan.md, then run", lines[1])
        self.assertTrue(lines[1].endswith(" compact`."))
        self.assertEqual(lines[2], "")
        self.assertIn("context 352k. Best to compact at next milestone", lines[3])
        self.assertIn("cache/plan.md", lines[3])
        self.assertEqual(lines[4], "")
        self.assertIn("context 452k. Best to compact at next safe point", lines[5])
        self.assertEqual(lines[6:], ["", ""])

    def test_compaction_said_once_then_levels_again(self):
        record = dict(self.record, level=400_000, tokens=412_000)
        lines = self.walk(record, [(38_000, None), (40_000, None), (255_000, None)])
        self.assertIn("compacted (412k -> 38k). To resume: read cache/plan.md", lines[0])
        self.assertEqual(lines[1], "")
        self.assertIn("context 255k", lines[2])

    def test_raised_setting_is_silent(self):
        record = dict(self.record, level=300_000, tokens=305_000, overrides={"nudge_from": 350_000, "compact_from": 360_000})
        line, new = cn.owed(record, (306_000, None))
        self.assertEqual(line, "")
        self.assertEqual(new["level"], 0)

    def test_known_window_scales_defaults(self):
        c = cn.thresholds({"overrides": {"every": 50_000}}, 500_000)
        self.assertEqual(c, {"nudge_from": 125_000, "compact_from": 175_000, "compact_soon": 225_000})
        line, _ = cn.owed(dict(self.record, harness="codex"), (176_000, 500_000))
        self.assertIn("context 176k/500k. Best to compact at next milestone", line)

    def test_compact_messages_per_harness(self):
        sf = dict(self.record, state_file="cache/plan.md")
        self.assertEqual(cn.compact_messages(dict(sf, harness="claude"), "Keep the failing test output."),
                         ["/compact Keep the failing test output.",
                          "Read cache/plan.md and continue from its Next."])
        self.assertEqual(cn.compact_messages(dict(sf, harness="codex")),
                         ["/compact", "Read cache/plan.md and continue from its Next."])
        self.assertEqual(cn.compact_messages(dict(sf, harness="antigravity")),
                         ["/compact Then: Read cache/plan.md and continue from its Next."])

    def test_off(self):
        record = dict(self.record, overrides={"nudge_from": 0})
        self.assertEqual(cn.owed(record, (900_000, None)), ("", None))


class WatchOnce(Base):
    def test_start_without_t3_points_claude_at_watch_once(self):
        self.claude("w1", claude_line(100_000))
        out = self.track()
        self.assertIn("Tracking claude session w1 (context 100k)", out)
        self.assertIn("watch --once", out)

    def test_start_says_the_current_level_so_no_watcher_repeats_it(self):
        path = self.claude("w0", claude_line(360_000))
        out = self.track()
        self.assertIn("Now: Best to compact at next milestone", out)
        key = cn.session_key("claude", "w0")
        self.assertEqual(self.store.load(key)["level"], 350_000)
        self.assertEqual(cn.owed(self.store.load(key), cn.measure("claude", path)), ("", None))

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
            self.assertEqual(cn.watch_once(self.store, key, poll=0, sleep=sleep), 0)
        self.assertIn("context 355k. Best to compact at next milestone", out.getvalue())
        self.assertEqual(self.store.load(key)["level"], 350_000)


class DaemonLoop(Base):
    """The box daemon driven in-process, with sends and the thread check faked."""

    def track_t3(self, session, tokens, thread):
        """Start below every level, then grow the transcript to tokens."""
        path = self.claude(session, claude_line(100_000))
        code, _, err = self.run_main("start", "--deliver", "stdout", "--state-file", "cache/plan.md")
        self.assertEqual(code, 0, err)
        self.append(path, claude_line(tokens, msg="m2"))
        key = cn.session_key("claude", session)
        self.store.update(key, t3_thread=thread)
        return key

    def run_daemon(self, sleep, send=None, gone=lambda thread: False, clock=time.time):
        sends = []
        send = send or (lambda thread, message: sends.append((thread, message)) or True)
        with patch.object(cn, "send_t3", send), patch.object(cn, "thread_gone", gone), \
                redirect_stdout(io.StringIO()) as out:
            code = cn.Daemon(self.store, clock=clock).run(poll=0, slice_=0, sleep=sleep)
        return code, sends, out.getvalue()

    def stop_after(self, n):
        ticks = iter(range(10_000))

        def sleep(_):
            if next(ticks) >= n:
                for key, record in self.store.records().items():
                    self.store.update(key, enabled=False)
        return sleep

    def test_serves_every_attached_thread_and_exits_with_none_left(self):
        a = self.track_t3("a1", 260_000, "th-a")
        b = self.track_t3("b1", 360_000, "th-b")
        code, sends, out = self.run_daemon(self.stop_after(1))
        self.assertEqual(code, 0)
        self.assertEqual(sorted(t for t, _ in sends), ["th-a", "th-b"])
        self.assertTrue(all("(Automated, from this box's context-nudge daemon.)" in m for _, m in sends))
        self.assertEqual((self.store.load(a)["level"], self.store.load(b)["level"]), (250_000, 350_000))
        self.assertIn("no tracked thread; exiting", out)
        released = self.store.claim_daemon(1, 0)
        self.assertIsNotNone(released)
        released.close()

    def test_failed_send_is_retried_not_recorded(self):
        key = self.track_t3("w3", 260_000, "th-1")
        sends = []

        def send(thread, message):
            sends.append(message)
            return len(sends) > 1

        self.run_daemon(self.stop_after(2), send=send)
        self.assertEqual(len(sends), 2)
        self.assertEqual(self.store.load(key)["level"], 250_000)

    def test_drops_a_session_after_repeated_failed_sends(self):
        key = self.track_t3("w5", 260_000, "th-1")
        sends = []
        self.run_daemon(self.stop_after(10), send=lambda thread, message: sends.append(message) and False)
        self.assertEqual(len(sends), cn.MAX_FAILED_SENDS)
        record = self.store.load(key)
        self.assertEqual((record["level"], record["enabled"]), (0, False))
        self.assertIn("sends failed in a row", record["ended"])

    def test_drops_a_gone_thread(self):
        key = self.track_t3("w6", 260_000, "th-1")
        code, sends, out = self.run_daemon(self.stop_after(10), gone=lambda thread: True)
        self.assertEqual(sends, [])
        self.assertIn("archived, settled or deleted", out)
        self.assertFalse(self.store.load(key)["enabled"])

    def test_resets_silently_after_compaction(self):
        key = self.track_t3("w7", 38_000, "th-1")
        self.store.update(key, level=400_000, tokens=412_000)
        _, sends, _ = self.run_daemon(self.stop_after(1))
        self.assertEqual(sends, [])
        record = self.store.load(key)
        self.assertEqual((record["level"], record["tokens"]), (0, 38_000))

    def test_leaves_a_session_to_an_earlier_watcher_then_takes_it_over(self):
        key = self.track_t3("w8", 260_000, "th-1")
        old = self.store.claim(key)  # an earlier version's watcher, still running
        ticks = iter(range(10_000))

        def sleep(_):
            n = next(ticks)
            if n == 2:
                self.assertEqual(sends, [])
                old.close()
            if n == 4:
                self.store.update(key, enabled=False)

        sends = []
        self.run_daemon(sleep, send=lambda thread, message: sends.append(message) or True)
        self.assertEqual(len(sends), 1)
        self.assertEqual(self.store.load(key)["watcher_mode"], "daemon")

    def test_exits_when_no_thread_took_a_turn_in_the_idle_limit(self):
        self.track_t3("w9", 100_000, "th-1")
        later = time.time() + cn.IDLE_EXIT + 60
        code, _, out = self.run_daemon(lambda _: self.fail("slept past the idle limit"), clock=lambda: later)
        self.assertEqual(code, 0)
        self.assertIn("idle limit; exiting", out)

    def test_activity_in_any_thread_keeps_it_up(self):
        stale = self.track_t3("x1", 100_000, "th-1")
        self.track_t3("x2", 100_000, "th-2")
        past = time.time() - cn.IDLE_EXIT - 60
        os.utime(self.store.load(stale)["transcript"], (past, past))
        self.store.update(stale, started=past)
        self.assertGreater(cn.last_active(self.store.live()), time.time() - 60)

    def test_start_attaches_to_a_running_daemon(self):
        held = self.store.claim_daemon(4242, time.time())
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "t3").write_text("#!/bin/sh\n")
        (bin_dir / "t3").chmod(0o755)
        self.env["PATH"] = str(bin_dir)
        self.env["T3CODE_THREAD_ID"] = "th-5"
        self.claude("y1", claude_line(100_000))
        try:
            with patch.object(cn, "spawn_daemon", lambda store: self.fail("spawned a second daemon")):
                code, out, err = self.run_main("start", "--state-file", "cache/plan.md")
        finally:
            held.close()
        self.assertEqual(code, 0, err)
        self.assertIn("Attached to this box's context-nudge daemon (4242)", out)
        self.assertEqual(self.store.load(cn.session_key("claude", "y1"))["t3_thread"], "th-5")

    def test_daemon_env_keeps_what_t3_needs(self):
        env = cn.daemon_env({"PATH": "/bin", "HOME": "/h", "T3CODE_HOME": "/h/.t3", "T3CODE_THREAD_ID": "th",
                             "XDG_STATE_HOME": "/s", "CLAUDE_CODE_SESSION_ID": "x", "SECRET_TOKEN": "y"})
        self.assertEqual(env, {"PATH": "/bin", "HOME": "/h", "T3CODE_HOME": "/h/.t3", "XDG_STATE_HOME": "/s"})

    def test_linux_launches_a_systemd_user_unit(self):
        runs = []
        with patch.object(cn.sys, "platform", "linux"), patch.object(cn.shutil, "which", lambda name: "/usr/bin/" + name), \
                patch.object(cn, "_run", lambda cmd: runs.append(cmd) or True), patch.object(cn, "_daemon_up", lambda store: 77), \
                patch.object(cn, "daemon_env", lambda: {"PATH": "/bin"}):
            self.assertEqual(cn.spawn_daemon(self.store), 77)
        cmd = runs[0]
        self.assertEqual(cmd[:3], ["systemd-run", "--user", "--quiet"])
        self.assertIn("--setenv=PATH=/bin", cmd)
        self.assertIn(f"StandardOutput=append:{self.store.root / 'daemon.log'}", cmd)
        self.assertEqual(cmd[-2:], [str(cn.SCRIPT), "daemon"])

    @unittest.skipIf(os.name == "nt", "launchd domains use the POSIX uid")
    def test_macos_bootstraps_a_launchd_job_that_may_exit(self):
        import plistlib
        runs = []
        with patch.object(cn.sys, "platform", "darwin"), patch.object(cn.shutil, "which", lambda name: "/bin/" + name), \
                patch.object(cn, "_run", lambda cmd: runs.append(cmd) or cmd[1] != "bootstrap" or True), \
                patch.object(cn, "_daemon_up", lambda store: 78), patch.object(cn, "daemon_env", lambda: {"PATH": "/bin"}):
            self.assertEqual(cn.spawn_daemon(self.store), 78)
        self.assertEqual([c[1] for c in runs], ["bootout", "bootstrap"])
        self.assertEqual(runs[1][2], f"gui/{os.getuid()}")
        job = plistlib.loads((self.store.root / "daemon.plist").read_bytes())
        self.assertEqual((job["KeepAlive"], job["RunAtLoad"], job["EnvironmentVariables"]), (False, True, {"PATH": "/bin"}))
        self.assertEqual(job["ProgramArguments"][1:], [str(cn.SCRIPT), "daemon"])

    def test_falls_back_to_a_detached_child(self):
        spawned = []

        class Child:
            pid = 79

        with patch.object(cn.sys, "platform", "linux"), patch.object(cn.shutil, "which", lambda name: "/usr/bin/" + name), \
                patch.object(cn, "_run", lambda cmd: False), \
                patch.object(cn.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd) or Child()):
            self.assertEqual(cn.spawn_daemon(self.store), 79)
        self.assertEqual(spawned[0][1:], [str(cn.SCRIPT), "daemon"])

    def test_an_earlier_versions_watcher_spawn_runs_the_daemon(self):
        with patch.object(cn.Daemon, "run", lambda daemon: 7):
            self.assertEqual(self.run_main("watch", "--key", "0" * 32)[0], 7)

    def test_stop_all_disables_every_session(self):
        a = self.track_t3("z1", 100_000, "th-1")
        b = self.track_t3("z2", 100_000, "th-2")
        code, out, _ = self.run_main("stop", "--all")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "Stopped tracking 2 sessions.")
        self.assertFalse(self.store.load(a)["enabled"] or self.store.load(b)["enabled"])


class Commands(Base):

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
        path = self.claude("w4", claude_line(100_000))
        self.track()
        self.append(path, claude_line(360_000, msg="m2"))
        code, out, _ = self.run_main("check")
        self.assertEqual(code, 0)
        self.assertIn("context 360k (claude session w4, tracked, no watcher running): Best to compact at next milestone", out)
        self.assertEqual(self.store.load(cn.session_key("claude", "w4"))["level"], 0)
        code, out, _ = self.run_main("check", "--json")
        self.assertEqual(json.loads(out)["tokens"], 360_000)

    def test_compact_queues_into_the_thread_in_order(self):
        self.claude("c1", claude_line(100_000))
        self.track()
        key = cn.session_key("claude", "c1")
        self.store.update(key, t3_thread="th-3")
        sends = []
        with patch.object(cn, "send_t3", lambda thread, message: sends.append((thread, message)) or True):
            code, out, _ = self.run_main("compact")
            self.assertEqual(code, 0)
            self.assertEqual([m for _, m in sends], ["/compact",
                                                     "Read cache/plan.md and continue from its Next."])
            self.assertEqual({t for t, _ in sends}, {"th-3"})
            sends.clear()
            self.run_main("compact", "--pause")
            self.assertEqual([m for _, m in sends], ["/compact"])

    def test_compact_without_a_thread_prints_the_messages(self):
        self.claude("c2", claude_line(100_000))
        self.track()
        code, out, _ = self.run_main("compact")
        self.assertEqual(code, 0)
        self.assertIn("ask the operator to send", out)
        self.assertIn("  /compact\n  Read cache/plan.md and continue from its Next.", out)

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
        transcript = self.claude("d1", claude_line(100_000))
        grown = self.root / "grown.jsonl"
        grown.write_text(claude_line(320_000, msg="m2") + "\n")
        # The daemon asks whether the thread is gone right before it measures;
        # the first ask grows the transcript, as a turn taken after start would.
        fake = bin_dir / "t3"
        fake.write_text("#!/bin/sh\n"
                        f"if [ \"$2\" = show ]; then [ -e '{grown}' ] && cat '{grown}' >> '{transcript}' && rm '{grown}'; "
                        "echo '{\"thread\":{\"archived\":false}}'; exit 0; fi\n"
                        f"echo \"$@\" >> '{sent}'\ncat >> '{sent}'\n")
        fake.chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"
        self.env["T3CODE_THREAD_ID"] = "thread-7"
        env = {**os.environ, **self.env}
        env.pop("CODEX_THREAD_ID", None)
        env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        start = subprocess.run([sys.executable, str(SCRIPT), "start", "--state-file", "cache/plan.md"],
                               env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(start.returncode, 0, start.stderr)
        self.assertIn("Started this box's context-nudge daemon", start.stdout)
        self.assertIn("sends each nudge into T3 thread thread-7", start.stdout)
        deadline = time.time() + 20
        while time.time() < deadline and not (sent.exists() and "context 320k" in sent.read_text()):
            time.sleep(0.2)
        text = sent.read_text()
        self.assertIn("thread send thread-7 -", text)
        self.assertIn("context 320k", text)
        stop = subprocess.run([sys.executable, str(SCRIPT), "stop"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(stop.returncode, 0, stop.stderr)
        self.assertEqual(stop.stdout.strip(), "Stopped tracking this session. The daemon had no other session and stopped.")


if __name__ == "__main__":
    unittest.main()
