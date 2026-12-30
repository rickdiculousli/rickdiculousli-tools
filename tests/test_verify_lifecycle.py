import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from scripts.sync_marketplaces import load_catalog
from scripts.verify_lifecycle import (
    compare_tree,
    main as verify_main,
    missing_inventory,
    plugin_agents,
    scratch_root,
    select_changed_plugins,
    verify_host,
)


ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE = "rickdiculousli-tools"
PLUGIN_ID = "hello-world@rickdiculousli-tools"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name)
        self.registered = False
        self.installed = []

    def fake_command(self, args, env, cwd):
        """Boundary fixture modeled on Codex 0.160.1's actual JSON output."""
        flags = args[1:]
        output = {}
        if flags == ["--version"]:
            output = "codex-cli 0.160.1"
        elif flags[:3] == ["plugin", "marketplace", "add"]:
            self.registered = True
            (self.profile / "config.toml").write_text('[marketplaces.rickdiculousli-tools]\nsource_type = "local"\n')
            output = {"marketplaceName": MARKETPLACE, "installedRoot": str(ROOT), "alreadyAdded": False}
        elif flags[:3] == ["plugin", "marketplace", "list"]:
            output = {"marketplaces": [{"name": MARKETPLACE, "root": str(ROOT)}] if self.registered else []}
        elif flags[:2] == ["plugin", "list"]:
            output = {"installed": self.installed, "available": [
                {"pluginId": f"{manifest['name']}@{MARKETPLACE}", "name": manifest["name"],
                 "installed": False, "enabled": False}
                for _, manifest in load_catalog(ROOT)[1]]}
        elif flags[:2] == ["plugin", "add"]:
            output = {"pluginId": flags[2], "installedPath": str(self.profile / "plugins/cache" / flags[2])}
        elif flags[:3] == ["plugin", "marketplace", "remove"]:
            self.registered = False
        return subprocess.CompletedProcess(args, 0, output if isinstance(output, str) else json.dumps(output), "")

    def test_successful_add_without_installed_state_fails(self):
        with patch("scripts.verify_lifecycle.shutil.which", return_value="/test/codex"), patch(
            "scripts.verify_lifecycle.run_command", side_effect=self.fake_command
        ):
            result = verify_host("codex", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn(PLUGIN_ID, result["error"])
        self.assertFalse(self.registered)

    def test_successful_registration_without_marketplace_state_fails(self):
        def omit_marketplace(args, env, cwd):
            response = self.fake_command(args, env, cwd)
            if args[1:4] == ["plugin", "marketplace", "list"]:
                response.stdout = '{"marketplaces": []}'
            return response

        with patch("scripts.verify_lifecycle.shutil.which", return_value="/test/codex"), patch(
            "scripts.verify_lifecycle.run_command", side_effect=omit_marketplace
        ):
            result = verify_host("codex", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn(MARKETPLACE, result["error"])

    def test_original_failure_survives_cleanup_failure(self):
        def fail_install_and_cleanup(args, env, cwd):
            if args[1:3] == ["plugin", "add"]:
                raise RuntimeError("install failed")
            if args[1:4] == ["plugin", "marketplace", "remove"]:
                raise RuntimeError("cleanup failed")
            return self.fake_command(args, env, cwd)

        with patch("scripts.verify_lifecycle.shutil.which", return_value="/test/codex"), patch(
            "scripts.verify_lifecycle.run_command", side_effect=fail_install_and_cleanup
        ):
            result = verify_host("codex", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertEqual(result["error"], "install failed")
        self.assertTrue(any("cleanup failed" in error for error in result["cleanup_errors"]))

    def test_missing_executable_fails_instead_of_skipping(self):
        with patch("scripts.verify_lifecycle.shutil.which", return_value=None):
            result = verify_host("codex", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn("codex", result["error"])

    def test_unknown_host_fails_instead_of_skipping(self):
        result = verify_host("unknown", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn("unknown", result["error"])

    def test_existing_profile_refused_without_invoking_cli(self):
        (self.profile / "settings.json").write_text("{}")
        with patch("scripts.verify_lifecycle.shutil.which", return_value="/usr/bin/claude"), \
                patch("scripts.verify_lifecycle.run_command") as command:
            result = verify_host("claude", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn("empty", result["error"])
        command.assert_not_called()

    def test_antigravity_missing_executable_fails(self):
        with patch("scripts.verify_lifecycle.shutil.which", return_value=None):
            result = verify_host("antigravity", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn("agy", result["error"])

    def test_antigravity_existing_profile_refused(self):
        (self.profile / "marker").write_text("x")
        with patch("scripts.verify_lifecycle.shutil.which", return_value="/usr/bin/agy"), \
                patch("scripts.verify_lifecycle.run_command") as command:
            result = verify_host("antigravity", ROOT, self.profile)
        self.assertFalse(result["passed"])
        self.assertIn("empty", result["error"])
        command.assert_not_called()


class InventoryTests(unittest.TestCase):
    DETAILS = """delegation 0.1.0

Component inventory
  Skills (1)  delegation
  Agents (4)  execute, routine
  Hooks (0)
"""

    def test_missing_inventory_reports_absent_agent(self):
        self.assertEqual(missing_inventory(self.DETAILS, ["delegation"], ["execute", "routine"]), [])
        self.assertEqual(missing_inventory(self.DETAILS.replace("execute, ", ""), ["delegation"],
                                           ["execute", "routine"]), ["missing agent: execute"])
        self.assertEqual(missing_inventory("  Skills (1)  other", ["delegation"], []), ["missing skill: delegation"])

    def test_missing_inventory_requires_agents_line_only_when_agents_exist(self):
        self.assertEqual(missing_inventory("Skills (1)  a", ["a"], []), [])
        self.assertEqual(missing_inventory("Skills (1)  a", ["a"], ["execute"]), ["missing agent: execute"])

    def test_plugin_agents_lists_generated_definitions(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin = Path(temp) / "plugin"
            (plugin / "agents").mkdir(parents=True)
            for name in ("routine", "execute"):
                (plugin / "agents" / f"{name}.md").write_text(f"# {name}\n")
            self.assertEqual(plugin_agents(plugin), ["execute", "routine"])
        self.assertEqual(plugin_agents(ROOT / "plugins/hello-world"), [])


class CompareTreeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source"
        self.installed = Path(temp.name) / "installed"
        for root in (self.source, self.installed):
            for relative, content in (("plugin.json", "{}"), ("skills/a/SKILL.md", "skill"),
                                      ("skills/a/scripts/run.py", "print()"), ("skills/a/templates/t.css", "a{}")):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        self.expected = ["plugin.json", "skills/a/SKILL.md", "skills/a/scripts/run.py", "skills/a/templates/t.css"]

    def test_identical_trees(self):
        self.assertEqual(compare_tree(self.expected, self.source, self.installed), [])

    def test_compare_tree_reports_missing_changed_and_extra(self):
        (self.installed / "skills/a/scripts/run.py").unlink()
        (self.installed / "skills/a/templates/t.css").write_text("changed")
        (self.installed / "skills/a/stray.txt").write_text("x")
        self.assertEqual(compare_tree(self.expected, self.source, self.installed), [
            "changed: skills/a/templates/t.css", "extra: skills/a/stray.txt", "missing: skills/a/scripts/run.py"])

    def test_compare_tree_ignores_host_dirs_pycache_and_ds_store(self):
        for relative in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json",
                         "skills/a/scripts/__pycache__/run.cpython-314.pyc", ".DS_Store"):
            path = self.installed / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        self.assertEqual(compare_tree(self.expected, self.source, self.installed), [])


class ScratchRootTests(unittest.TestCase):
    """Disposable profiles live under the XDG cache, never the system temp directory."""
    home = Path("/home/someone")

    def test_defaults_to_home_cache(self):
        self.assertEqual(scratch_root({}, self.home, "posix"),
                         self.home / ".cache" / "rickdiculousli-tools" / "verification")

    def test_absolute_xdg_cache_home_is_honored(self):
        self.assertEqual(scratch_root({"XDG_CACHE_HOME": "/srv/cache"}, self.home, "posix"),
                         Path("/srv/cache/rickdiculousli-tools/verification"))

    def test_empty_or_relative_xdg_cache_home_is_unset(self):
        for value in ("", "relative/cache"):
            self.assertEqual(scratch_root({"XDG_CACHE_HOME": value}, self.home, "posix"),
                             self.home / ".cache" / "rickdiculousli-tools" / "verification")

    def test_windows_uses_localappdata(self):
        root = scratch_root({"LOCALAPPDATA": "C:/Users/someone/AppData/Local"}, self.home, "nt")
        self.assertEqual(root, Path("C:/Users/someone/AppData/Local/rickdiculousli-tools/verification/cache"))

    def test_never_the_system_temp_directory(self):
        self.assertFalse(str(scratch_root({"TMPDIR": "/tmp"}, self.home, "posix")).startswith("/tmp"))


class ChangedSelectionTests(unittest.TestCase):
    CATALOG = ["alpha", "beta", "gamma"]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.write("catalog.json", "{}\n")
        self.write("docs/notes.md", "notes\n")
        for name in self.CATALOG:
            self.write(f"plugins/{name}/plugin.json", f'{{"name": "{name}"}}\n')
        self.git("add", ".")
        self.git("commit", "-m", "init")

    def git(self, *args: str) -> str:
        result = subprocess.run(["git", "-C", str(self.repo), *args], text=True, capture_output=True, check=True)
        return result.stdout.strip()

    def write(self, relative: str, content: str) -> None:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_clean_main_falls_back_to_all_plugins(self):
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), self.CATALOG)

    def test_missing_base_ref_falls_back_to_all_plugins(self):
        self.git("branch", "-m", "main", "trunk")
        self.write("docs/notes.md", "edited\n")
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), self.CATALOG)

    def test_single_plugin_change_selects_only_that_plugin(self):
        self.git("checkout", "-b", "feature")
        self.write("plugins/beta/skills/demo/SKILL.md", "updated\n")
        self.write("tests/test_beta.py", "pass\n")
        self.git("add", ".")
        self.git("commit", "-m", "update beta")
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), ["beta"])

    def test_staged_unstaged_and_untracked_plugin_changes_preserve_catalog_order(self):
        self.write("plugins/gamma/plugin.json", '{"name": "gamma", "v": 2}\n')
        self.git("add", "plugins/gamma/plugin.json")
        self.write("plugins/alpha/new.md", "untracked\n")
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), ["alpha", "gamma"])

    def test_global_and_packaging_files_fall_back_to_all_plugins(self):
        global_cases = (
            "catalog.json",
            "scripts/verify_lifecycle.py",
            "scripts/sync_marketplaces.py",
            ".claude-plugin/marketplace.json",
            ".agents/plugins/marketplace.json",
        )
        for relative in global_cases:
            with self.subTest(relative=relative):
                self.git("checkout", "--", ".")
                self.git("clean", "-fd")
                self.write(relative, "changed\n")
                self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), self.CATALOG)

    def test_docs_tests_and_retired_only_skip(self):
        self.write("docs/notes.md", "updated\n")
        self.write("tests/test_example.py", "pass\n")
        self.write("retired/old/README.md", "old\n")
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), [])

    def test_origin_main_tracks_local_commits_on_main(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write("plugins/beta/skills/demo/SKILL.md", "local commit\n")
        self.git("add", ".")
        self.git("commit", "-m", "local main commit")
        self.assertEqual(select_changed_plugins(self.repo, self.CATALOG), ["beta"])


class ParallelAndSubsetTests(unittest.TestCase):
    def test_parallel_hosts_run_concurrently_and_preserve_order(self):
        hosts = ["codex", "claude", "antigravity"]
        barrier = threading.Barrier(len(hosts), timeout=5)
        finish_order = []

        def fake_verify(host, root, profile, selected_plugins=None):
            self.assertTrue(profile.is_dir())
            barrier.wait()
            if host == "codex":
                threading.Event().wait(0.05)
            elif host == "claude":
                threading.Event().wait(0.02)
            finish_order.append(host)
            return {"host": host, "passed": True, "version": f"{host}-1.0", "stages": [], "commands": [], "cleanup_errors": []}

        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "report.json"
            scratch = Path(temp) / "scratch"
            with patch("scripts.verify_lifecycle.verify_host", side_effect=fake_verify), \
                    patch("sys.stdout", new_callable=io.StringIO):
                code = verify_main(["--hosts", *hosts, "--scratch", str(scratch), "--report", str(report_path)])
            self.assertEqual(code, 0)
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(report["passed"])
        self.assertEqual([item["host"] for item in report["hosts"]], hosts)
        self.assertEqual(len(finish_order), len(hosts))

    def test_changed_skip_writes_valid_report_without_running_hosts(self):
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "report.json"
            stdout = io.StringIO()
            with patch("scripts.verify_lifecycle.select_changed_plugins", return_value=[]), \
                    patch("scripts.verify_lifecycle.verify_host") as verify_mock, \
                    patch("sys.stdout", stdout):
                code = verify_main(["--changed", "--report", str(report_path)])
            self.assertEqual(code, 0)
            verify_mock.assert_not_called()
            self.assertIn("Skipping", stdout.getvalue())
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(report["passed"])
        self.assertTrue(report["skipped"])
        self.assertEqual(report["hosts"], [])

    def test_subset_plugin_verification_still_discovers_all_and_installs_subset(self):
        with tempfile.TemporaryDirectory() as temp:
            profile = Path(temp)
            registered = False
            installed: list[dict] = []
            installed_ids: list[str] = []
            removed_ids: list[str] = []
            _, entries = load_catalog(ROOT)

            def fake_codex(args, env, cwd):
                nonlocal registered
                flags = args[1:]
                output: object = {}
                if flags == ["--version"]:
                    output = "codex-cli 0.160.1"
                elif flags[:3] == ["plugin", "marketplace", "add"]:
                    registered = True
                    (profile / "config.toml").write_text('[marketplaces.rickdiculousli-tools]\nsource_type = "local"\n')
                    output = {"marketplaceName": MARKETPLACE, "installedRoot": str(ROOT)}
                elif flags[:3] == ["plugin", "marketplace", "list"]:
                    output = {"marketplaces": [{"name": MARKETPLACE, "root": str(ROOT)}] if registered else []}
                elif flags[:2] == ["plugin", "list"]:
                    output = {
                        "installed": list(installed),
                        "available": [
                            {"pluginId": f"{m['name']}@{MARKETPLACE}", "name": m["name"], "installed": False, "enabled": False}
                            for _, m in entries
                        ],
                    }
                elif flags[:2] == ["plugin", "add"]:
                    identity = flags[2]
                    name = identity.split("@", 1)[0]
                    installed_ids.append(identity)
                    dest = profile / "plugins/cache" / name
                    shutil.copytree(ROOT / "plugins" / name, dest)
                    installed.append({"pluginId": identity, "enabled": True, "installedPath": str(dest)})
                    output = {"pluginId": identity, "installedPath": str(dest)}
                elif flags[:2] == ["plugin", "remove"]:
                    identity = flags[2]
                    removed_ids.append(identity)
                    installed[:] = [item for item in installed if item["pluginId"] != identity]
                elif flags[:3] == ["plugin", "marketplace", "remove"]:
                    registered = False
                return subprocess.CompletedProcess(args, 0, output if isinstance(output, str) else json.dumps(output), "")

            with patch("scripts.verify_lifecycle.shutil.which", return_value="/test/codex"), \
                    patch("scripts.verify_lifecycle.run_command", side_effect=fake_codex):
                result = verify_host("codex", ROOT, profile, selected_plugins=["hello-world"])
        self.assertTrue(result["passed"], result.get("error"))
        self.assertIn("all_plugins_discovered", result["stages"])
        self.assertEqual(installed_ids, [PLUGIN_ID])
        self.assertEqual(removed_ids, [PLUGIN_ID])
        self.assertEqual([p["pluginId"] for p in result["plugins"]], [PLUGIN_ID])


    def test_default_hosts_skip_missing_executables(self):
        called: list[str] = []

        def fake_which(name: str):
            return f"/usr/bin/{name}" if name in {"claude", "agy"} else None

        def fake_verify(host, root, profile, selected_plugins=None):
            called.append(host)
            return {"host": host, "passed": True, "version": f"{host}-1.0", "stages": [], "commands": [], "cleanup_errors": []}

        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "report.json"
            scratch = Path(temp) / "scratch"
            stdout = io.StringIO()
            with patch("scripts.verify_lifecycle.shutil.which", side_effect=fake_which), \
                    patch("scripts.verify_lifecycle.verify_host", side_effect=fake_verify), \
                    patch("sys.stdout", stdout):
                code = verify_main(["--scratch", str(scratch), "--report", str(report_path)])
            self.assertEqual(code, 0)
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(called, ["claude", "antigravity"])
        self.assertTrue(report["passed"])
        self.assertEqual(report["skippedHosts"], ["codex"])
        self.assertIn("Skipping missing host(s): codex", stdout.getvalue())

    def test_default_hosts_fail_when_no_host_cli_available(self):
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "report.json"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch("scripts.verify_lifecycle.shutil.which", return_value=None), \
                    patch("scripts.verify_lifecycle.verify_host") as verify_mock, \
                    patch("sys.stdout", stdout), \
                    patch("sys.stderr", stderr):
                code = verify_main(["--report", str(report_path)])
            self.assertEqual(code, 1)
            verify_mock.assert_not_called()
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertFalse(report["passed"])
        self.assertEqual(report["skippedHosts"], ["codex", "claude", "antigravity"])
        self.assertIn("No supported host CLIs found", report["error"])
        self.assertIn("No supported host CLIs found", stderr.getvalue())

    def test_explicit_hosts_do_not_skip_missing_executable(self):
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "report.json"
            scratch = Path(temp) / "scratch"
            with patch("scripts.verify_lifecycle.shutil.which", return_value=None), \
                    patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO):
                code = verify_main(["--hosts", "codex", "--scratch", str(scratch), "--report", str(report_path)])
            self.assertEqual(code, 1)
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertFalse(report["passed"])
        self.assertNotIn("skippedHosts", report)
        self.assertEqual([item["host"] for item in report["hosts"]], ["codex"])
        self.assertIn("codex", report["hosts"][0]["error"])


if __name__ == "__main__":
    unittest.main()
