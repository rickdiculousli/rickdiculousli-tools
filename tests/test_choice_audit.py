import importlib.util
import io
import json
import os
import plistlib
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "automations" / "choice_audit.py"

SPEC = importlib.util.spec_from_file_location("choice_audit", SCRIPT_PATH)
assert SPEC and SPEC.loader
ca = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ca)


def create_fixture_db(db_path: Path, now: datetime) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE projection_projects (
            project_id TEXT PRIMARY KEY,
            title TEXT,
            workspace_root TEXT
        );
        CREATE TABLE orchestration_v2_projection_threads (
            thread_id TEXT PRIMARY KEY,
            project_id TEXT,
            title TEXT,
            created_at TEXT,
            updated_at TEXT,
            deleted_at TEXT,
            payload_json TEXT
        );
        CREATE TABLE orchestration_v2_projection_messages (
            message_id TEXT PRIMARY KEY,
            thread_id TEXT,
            role TEXT,
            created_at TEXT,
            payload_json TEXT
        );
        CREATE TABLE orchestration_v2_projection_runtime_requests (
            runtime_request_id TEXT PRIMARY KEY,
            thread_id TEXT,
            kind TEXT,
            status TEXT,
            created_at TEXT,
            resolved_at TEXT,
            payload_json TEXT
        );
        """
    )

    def ts(days_ago: float) -> str:
        return (now - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

    projects = [
        ("proj-alpha", "alpha-app", "/work/alpha-app"),
        ("proj-beta", "beta-service", "/work/beta-service"),
        ("proj-private", "private-notes", "/work/private-notes"),
    ]
    conn.executemany(
        "INSERT INTO projection_projects(project_id, title, workspace_root) VALUES (?, ?, ?)",
        projects,
    )

    threads = [
        # Valid human thread in alpha
        (
            "t-alpha-1",
            "proj-alpha",
            "Alpha release workflow",
            ts(3),
            ts(1),
            None,
            json.dumps({"createdBy": "user", "creationSource": "web", "parentThreadId": None}),
        ),
        # Valid human thread in beta
        (
            "t-beta-1",
            "proj-beta",
            "Beta test strategy",
            ts(2),
            ts(0.5),
            None,
            json.dumps({"createdBy": "user", "creationSource": "mobile", "parentThreadId": None}),
        ),
        # Excluded project thread (must never appear in output)
        (
            "t-priv-1",
            "proj-private",
            "Sensitive journal entry",
            ts(1),
            ts(0.2),
            None,
            json.dumps({"createdBy": "user", "creationSource": "web", "parentThreadId": None}),
        ),
        # Agent subagent thread (must be skipped)
        (
            "t-sub-1",
            "proj-alpha",
            "Subagent helper",
            ts(1),
            ts(0.3),
            None,
            json.dumps({"createdBy": "agent", "creationSource": "provider", "parentThreadId": "t-alpha-1"}),
        ),
        # Deleted thread (must be skipped)
        (
            "t-del-1",
            "proj-alpha",
            "Deleted thread",
            ts(1),
            ts(0.4),
            ts(0.1),
            json.dumps({"createdBy": "user", "creationSource": "web", "parentThreadId": None}),
        ),
        # Stale thread outside 7-day window (must be skipped)
        (
            "t-old-1",
            "proj-alpha",
            "Old thread",
            ts(20),
            ts(12),
            None,
            json.dumps({"createdBy": "user", "creationSource": "web", "parentThreadId": None}),
        ),
    ]
    conn.executemany(
        """
        INSERT INTO orchestration_v2_projection_threads
        (thread_id, project_id, title, created_at, updated_at, deleted_at, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        threads,
    )

    messages = [
        # Old turn in active thread (outside window, should be skipped, but assistant context carries)
        (
            "m-a-0",
            "t-alpha-1",
            "user",
            ts(10),
            json.dumps({"createdBy": "user", "text": "Old message outside 7 days"}),
        ),
        (
            "m-a-1",
            "t-alpha-1",
            "assistant",
            ts(1.2),
            json.dumps({"createdBy": "agent", "text": "Should I run the full suite or only changed tests?"}),
        ),
        (
            "m-a-2",
            "t-alpha-1",
            "user",
            ts(1.1),
            json.dumps({"createdBy": "user", "text": "Changed tests while iterating, full suite before push."}),
        ),
        # Noise: agent-authored user-role message (e.g. MCP/nudge)
        (
            "m-a-3",
            "t-alpha-1",
            "user",
            ts(1.05),
            json.dumps({"createdBy": "agent", "text": "Automated subagent wakeup payload"}),
        ),
        # Noise: context-nudge and choice-audit self prompt
        (
            "m-a-4",
            "t-alpha-1",
            "user",
            ts(1.02),
            json.dumps({"createdBy": "user", "text": "context-nudge: 260k tokens, consider compacting"}),
        ),
        (
            "m-a-5",
            "t-alpha-1",
            "user",
            ts(1.01),
            json.dumps({"createdBy": "user", "text": "[choice-audit] Weekly choice & rule audit"}),
        ),
        # Beta human turn
        (
            "m-b-1",
            "t-beta-1",
            "assistant",
            ts(0.6),
            json.dumps({"createdBy": "agent", "text": "Push directly to main or open a PR?"}),
        ),
        (
            "m-b-2",
            "t-beta-1",
            "user",
            ts(0.5),
            json.dumps({"createdBy": "user", "text": "Push directly to main once full tests pass."}),
        ),
        # Excluded project message (must NEVER appear anywhere in digest)
        (
            "m-p-1",
            "t-priv-1",
            "user",
            ts(0.2),
            json.dumps({"createdBy": "user", "text": "TOP_SECRET_EXCLUDED_TOKEN_999"}),
        ),
    ]
    conn.executemany(
        """
        INSERT INTO orchestration_v2_projection_messages
        (message_id, thread_id, role, created_at, payload_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        messages,
    )

    requests = [
        (
            "r-a-1",
            "t-alpha-1",
            "user_input",
            "resolved",
            ts(1.0),
            ts(0.99),
            json.dumps({"answers": {"Switch judge model?": "Yes, use high effort."}}),
        ),
        (
            "r-a-2",
            "t-alpha-1",
            "user_input",
            "cancelled",
            ts(0.9),
            ts(0.89),
            json.dumps({"answers": {"Cancelled question": "Should not appear"}}),
        ),
        (
            "r-b-1",
            "t-beta-1",
            "command",
            "resolved",
            ts(0.4),
            ts(0.39),
            json.dumps({"decision": "decline"}),
        ),
    ]
    conn.executemany(
        """
        INSERT INTO orchestration_v2_projection_runtime_requests
        (runtime_request_id, thread_id, kind, status, created_at, resolved_at, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        requests,
    )
    conn.commit()
    conn.close()


class ChoiceAuditTests(unittest.TestCase):
    def test_xdg_paths_honor_absolute_overrides_and_ignore_relative(self):
        home = Path("/home/tester")
        self.assertEqual(
            ca.state_root(env={}, home=home, os_name="posix"),
            home / ".local" / "state" / "rickdiculousli-tools" / "choice-audit",
        )
        self.assertEqual(
            ca.cache_root(env={"XDG_CACHE_HOME": "relative/cache"}, home=home, os_name="posix"),
            home / ".cache" / "rickdiculousli-tools" / "choice-audit",
        )
        self.assertEqual(
            ca.state_root(env={"XDG_STATE_HOME": "/var/state"}, home=home, os_name="posix"),
            Path("/var/state/rickdiculousli-tools/choice-audit"),
        )
        self.assertEqual(
            ca.state_root(env={}, home=Path("C:/Users/tester"), os_name="nt"),
            Path("C:/Users/tester/AppData/Local/rickdiculousli-tools/choice-audit/state"),
        )
        self.assertEqual(
            ca.cache_root(env={"LOCALAPPDATA": "C:\\Local"}, home=Path("C:/Users/tester"), os_name="nt"),
            Path("C:\\Local") / "rickdiculousli-tools" / "choice-audit" / "cache",
        )

    def test_extract_filters_noise_excluded_projects_and_pairs_context(self):
        now = datetime(2026, 12, 18, 2, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "statev2.sqlite"
            create_fixture_db(db_path, now)

            data = ca.extract_choices(
                db_path,
                days=7,
                exclude_projects=["private-notes"],
                now=now,
            )
            self.assertEqual(data["summary"]["project_count"], 2)
            self.assertEqual(data["summary"]["thread_count"], 2)
            self.assertEqual(data["summary"]["user_turn_count"], 2)
            self.assertEqual(data["summary"]["runtime_request_count"], 2)
            self.assertEqual(data["excluded_projects_matched"], ["private-notes"])
            self.assertEqual(data["excluded_thread_count"], 1)

            md = ca.render_digest_markdown(data)
            self.assertNotIn("TOP_SECRET_EXCLUDED_TOKEN_999", md)
            self.assertNotIn("Automated subagent wakeup payload", md)
            self.assertNotIn("context-nudge:", md)
            self.assertNotIn("[choice-audit]", md)
            self.assertNotIn("Old message outside 7 days", md)
            self.assertNotIn("Cancelled question", md)
            self.assertIn("Should I run the full suite or only changed tests?", md)
            self.assertIn("Changed tests while iterating, full suite before push.", md)
            self.assertIn("Switch judge model?", md)
            self.assertIn("`command` decision: `decline`", md)

    def test_prune_old_digests_removes_only_expired_files(self):
        now = datetime(2026, 12, 18, 2, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            digest_dir = Path(tmp) / "digests"
            digest_dir.mkdir()
            old_file = digest_dir / "2026-10-01-aaaaaaaa.md"
            fresh_file = digest_dir / "2026-12-15-bbbbbbbb.md"
            old_file.write_text("old", encoding="utf-8")
            fresh_file.write_text("fresh", encoding="utf-8")
            old_ts = (now - timedelta(days=31)).timestamp()
            fresh_ts = (now - timedelta(days=3)).timestamp()
            os.utime(old_file, (old_ts, old_ts))
            os.utime(fresh_file, (fresh_ts, fresh_ts))

            removed = ca.prune_old_digests(digest_dir, now=now)
            self.assertEqual(removed, 1)
            self.assertFalse(old_file.exists())
            self.assertTrue(fresh_file.exists())

    def test_build_launch_command_requires_explicit_model_and_valid_options(self):
        cmd = ca.build_launch_command(
            t3_bin="/usr/local/bin/t3",
            project="/home/user/.t3/scratch",
            title="Weekly Choice Audit (2026-12-18)",
            provider="antigravity",
            model="gemini-4-neon",
            options=["thought_level=high"],
        )
        self.assertEqual(
            cmd,
            [
                "/usr/local/bin/t3",
                "thread",
                "start",
                "--title",
                "Weekly Choice Audit (2026-12-18)",
                "--provider",
                "antigravity",
                "--model",
                "gemini-4-neon",
                "--option",
                "thought_level=high",
                "--json",
                "/home/user/.t3/scratch",
                "-",
            ],
        )
        with self.assertRaises(ca.Fail):
            ca.build_launch_command(
                t3_bin="t3",
                project=".",
                title="Test",
                provider="",
                model="gemini-4-neon",
                options=[],
            )
        with self.assertRaises(ca.Fail):
            ca.validate_options(["bad-option-without-equals"])

    def test_schedule_install_run_dry_and_mock_launch_end_to_end(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            cache_dir = root / "cache"
            unit_dir = root / "units"
            db_path = root / "statev2.sqlite"
            create_fixture_db(db_path, now)

            env_patch = {
                "XDG_STATE_HOME": str(state_dir),
                "XDG_CACHE_HOME": str(cache_dir),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Install systemd units without calling systemctl
                with redirect_stdout(io.StringIO()):
                    rc = ca.main(
                        [
                            "schedule",
                            "install",
                            "--provider",
                            "antigravity",
                            "--model",
                            "gemini-4-neon",
                            "--option",
                            "thought_level=high",
                            "--project",
                            "/work/scratch",
                            "--calendar",
                            "Sun *-*-* 19:00:00",
                            "--exclude-project",
                            "private-notes",
                            "--db",
                            str(db_path),
                            "--t3-bin",
                            "/usr/local/bin/t3",
                            "--unit-dir",
                            str(unit_dir),
                            "--platform",
                            "linux",
                            "--no-enable",
                        ]
                    )
                self.assertEqual(rc, 0)
                service_text = (unit_dir / "choice-audit.service").read_text(encoding="utf-8")
                timer_text = (unit_dir / "choice-audit.timer").read_text(encoding="utf-8")
                self.assertIn("Type=oneshot", service_text)
                self.assertIn("choice_audit.py run", service_text)
                self.assertIn("OnCalendar=Sun *-*-* 19:00:00", timer_text)
                self.assertIn("Persistent=true", timer_text)

                # Dry-run reads saved config & excludes private-notes
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = ca.main(["run", "--dry-run", "--json"])
                self.assertEqual(rc, 0)
                dry_out = json.loads(buf.getvalue())
                self.assertTrue(dry_out["dry_run"])
                self.assertIn("--provider", dry_out["command"])
                self.assertIn("antigravity", dry_out["command"])
                self.assertIn("gemini-4-neon", dry_out["command"])
                self.assertIn("thought_level=high", dry_out["command"])
                self.assertEqual(dry_out["summary"]["thread_count"], 2)
                digest_text = Path(dry_out["digest_path"]).read_text(encoding="utf-8")
                self.assertNotIn("TOP_SECRET_EXCLUDED_TOKEN_999", digest_text)

                # Real run with mocked subprocess records thread_id into runs.jsonl
                fake_proc = mock.Mock(
                    returncode=0,
                    stdout=json.dumps({"threadId": "thread-12345"}),
                    stderr="",
                )
                buf2 = io.StringIO()
                with mock.patch.object(ca.subprocess, "run", return_value=fake_proc) as mocked_run:
                    with redirect_stdout(buf2):
                        rc = ca.main(["run", "--json"])
                self.assertEqual(rc, 0)
                run_out = json.loads(buf2.getvalue())
                self.assertEqual(run_out["status"], "launched")
                self.assertEqual(run_out["thread_id"], "thread-12345")
                self.assertEqual(mocked_run.call_count, 1)

                # Schedule status reports recent runs
                buf3 = io.StringIO()
                with redirect_stdout(buf3):
                    rc = ca.main(["schedule", "status", "--unit-dir", str(unit_dir), "--platform", "linux", "--json"])
                self.assertEqual(rc, 0)
                stat_out = json.loads(buf3.getvalue())
                self.assertEqual(len(stat_out["recent_runs"]), 1)
                self.assertEqual(stat_out["recent_runs"][0]["thread_id"], "thread-12345")

                # Uninstall with --purge removes unit files, config/runs, and cache, but keeps state.lock
                with redirect_stdout(io.StringIO()):
                    rc = ca.main(["schedule", "uninstall", "--unit-dir", str(unit_dir), "--platform", "linux", "--no-enable", "--purge"])
                self.assertEqual(rc, 0)
                self.assertFalse((unit_dir / "choice-audit.service").exists())
                self.assertFalse((unit_dir / "choice-audit.timer").exists())
                self.assertFalse((state_dir / "rickdiculousli-tools" / "choice-audit" / "config.json").exists())
                self.assertTrue((state_dir / "rickdiculousli-tools" / "choice-audit" / "state.lock").exists())

    def test_exclude_normalization_union_and_context_reset(self):
        now = datetime(2026, 12, 18, 2, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "statev2.sqlite"
            create_fixture_db(db_path, now)
            # Add a consecutive user turn to t-beta-1 without an assistant message in between
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "INSERT INTO orchestration_v2_projection_messages(message_id, thread_id, role, created_at, payload_json) VALUES (?, ?, ?, ?, ?)",
                (
                    "m-b-3",
                    "t-beta-1",
                    "user",
                    (now - timedelta(days=0.45)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    json.dumps({"createdBy": "user", "text": "Second consecutive user turn."}),
                ),
            )
            conn.commit()
            conn.close()

            # Trailing slash on workspace path still excludes private-notes; unmatched exclusion stays reported
            data = ca.extract_choices(
                db_path,
                days=7,
                exclude_projects=["/work/private-notes/", "unmatched-vault"],
                now=now,
            )
            self.assertEqual(data["excluded_thread_count"], 1)
            md = ca.render_digest_markdown(data)
            self.assertNotIn("TOP_SECRET_EXCLUDED_TOKEN_999", md)
            self.assertIn("`unmatched-vault`", md)
            prompt = ca.build_thread_prompt(data, Path("/cache/digest.md"))
            self.assertIn("unmatched-vault", prompt)
            self.assertIn("private-notes", prompt)
            self.assertIn("Deduplicate first", prompt)
            self.assertNotIn("SKILL.md", prompt)

            # Consecutive user turn should not repeat the earlier assistant excerpt
            beta_proj = next(p for p in data["projects"] if p["title"] == "beta-service")
            beta_turns = beta_proj["threads"][0]["turns"]
            self.assertEqual(len(beta_turns), 2)
            self.assertIn("preceding_assistant", beta_turns[0])
            self.assertNotIn("preceding_assistant", beta_turns[1])

    def test_extract_is_readonly_and_merges_config_excludes(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_state = root / "nonexistent-state"
            db_path = root / "statev2.sqlite"
            create_fixture_db(db_path, now)
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(missing_state)}, clear=False):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = ca.main(["extract", "--db", str(db_path), "--format", "json"])
                self.assertEqual(rc, 0)
                self.assertFalse(missing_state.exists())

            # Save config with private-notes excluded; CLI --exclude-project merges by default
            store = ca.Store(missing_state / "rickdiculousli-tools" / "choice-audit")
            store.save_config({"exclude_projects": ["private-notes"], "db_path": str(db_path)})
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(missing_state)}, clear=False):
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc = ca.main(["extract", "--exclude-project", "beta-service", "--format", "json"])
                self.assertEqual(rc, 0)
                merged = json.loads(buf2.getvalue())
                self.assertEqual([p["title"] for p in merged["projects"]], ["alpha-app"])

                buf3 = io.StringIO()
                with redirect_stdout(buf3):
                    rc = ca.main(["extract", "--exclude-project", "beta-service", "--replace-excludes", "--format", "json"])
                self.assertEqual(rc, 0)
                replaced = json.loads(buf3.getvalue())
                self.assertEqual(sorted(p["title"] for p in replaced["projects"]), ["alpha-app", "private-notes"])

    def test_systemd_env_quoting_and_oserror_wrapping(self):
        service = ca.render_systemd_service(
            python_bin="/usr/bin/python3",
            script_path=Path("/path with spaces/choice_audit.py"),
            service_path_env="/opt/my bin:/usr/bin",
            extra_env={"XDG_STATE_HOME": "/var/state 100%"},
        )
        self.assertIn('Environment="PATH=/opt/my bin:/usr/bin"', service)
        self.assertIn('Environment="XDG_STATE_HOME=/var/state 100%%"', service)

        def failing_runner(*_args, **_kwargs):
            raise FileNotFoundError("no such binary")

        with self.assertRaises(ca.Fail):
            ca.launch_t3_thread(["/missing/t3", "thread", "start"], "hi", runner=failing_runner)

    def test_launchd_plist_generation_and_calendar_validation(self):
        plist_bytes = ca.render_launchd_plist(
            python_bin="/usr/bin/python3",
            script_path=Path("/path with spaces/choice_audit.py"),
            calendar="Sun *-*-* 19:00:00",
            service_path_env="/usr/local/bin:/usr/bin",
        )
        parsed = plistlib.loads(plist_bytes)
        self.assertEqual(parsed["Label"], ca.LAUNCHD_LABEL)
        self.assertEqual(parsed["StartCalendarInterval"], {"Weekday": 0, "Hour": 19, "Minute": 0})
        self.assertEqual(parsed["ProgramArguments"], ["/usr/bin/python3", "/path with spaces/choice_audit.py", "run"])

        service = ca.render_systemd_service(
            python_bin="/usr/bin/python3",
            script_path=Path("/path with spaces/choice_audit.py"),
            service_path_env="/usr/bin",
        )
        self.assertIn('ExecStart=/usr/bin/python3 "/path with spaces/choice_audit.py" run', service)

        with self.assertRaises(ca.Fail):
            ca.parse_weekly_calendar_for_launchd("every Tuesday at noon")

    def test_skip_empty_window_without_launching(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "empty.sqlite"
            create_fixture_db(db_path, now - timedelta(days=30))
            env_patch = {
                "XDG_STATE_HOME": str(root / "state"),
                "XDG_CACHE_HOME": str(root / "cache"),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = ca.main(
                        [
                            "run",
                            "--provider",
                            "antigravity",
                            "--model",
                            "gemini-4-neon",
                            "--project",
                            "/work/scratch",
                            "--db",
                            str(db_path),
                            "--json",
                        ]
                    )
                self.assertEqual(rc, 0)
                out = json.loads(buf.getvalue())
                self.assertEqual(out["status"], "skipped_empty")


if __name__ == "__main__":
    unittest.main()
