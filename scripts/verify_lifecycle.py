#!/usr/bin/env python3
"""Verify native plugin lifecycles across available hosts in disposable configuration profiles."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

try:
    from .sync_marketplaces import ROOT, load_catalog, sync
except ImportError:  # Direct script execution.
    from sync_marketplaces import ROOT, load_catalog, sync


def scratch_root(env: dict[str, str], home: Path, os_name: str = os.name) -> Path:
    """Where disposable profiles go: the XDG cache, never the system temp directory.

    Some hosts mount /tmp as a small per-user tmpfs, and Codex refuses helper binaries
    there. Empty or relative XDG values count as unset, as for the plugins themselves.
    """
    from pathlib import PurePosixPath, PureWindowsPath
    pure = PureWindowsPath if os_name == "nt" else PurePosixPath
    xdg = env.get("XDG_CACHE_HOME", "")
    if xdg and pure(xdg).is_absolute():
        return Path(xdg) / "rickdiculousli-tools" / "verification"
    if os_name == "nt":
        local = env.get("LOCALAPPDATA", "")
        base = Path(local) if local and pure(local).is_absolute() else home / "AppData" / "Local"
        return base / "rickdiculousli-tools" / "verification" / "cache"
    return home / ".cache" / "rickdiculousli-tools" / "verification"


def run_command(args: list[str], env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, env=env, cwd=cwd, text=True, capture_output=True, timeout=45)
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, args, result.stdout, result.stderr)
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


HOST_DIRECTORIES = (".claude-plugin", ".codex-plugin")
HOST_EXECUTABLES = {
    "codex": "codex",
    "claude": "claude",
    "antigravity": "agy",
}
IGNORED_NAMES = ("__pycache__", ".DS_Store")
GLOBAL_FILES = frozenset({
    "catalog.json",
    "scripts/sync_marketplaces.py",
    "scripts/verify_lifecycle.py",
})
GLOBAL_PREFIXES = (".claude-plugin/", ".agents/")


def is_global_path(path: str) -> bool:
    return path in GLOBAL_FILES or path.startswith(GLOBAL_PREFIXES)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], text=True, capture_output=True)


def changed_paths(root: Path) -> set[str] | None:
    """Changed repo-relative POSIX paths vs origin/main (fallback main), or None if indeterminable."""
    base_ref = None
    for candidate in ("origin/main", "main"):
        if _git(root, "rev-parse", "--verify", "--quiet", candidate).returncode == 0:
            base_ref = candidate
            break
    if base_ref is None:
        return None
    merge_base = _git(root, "merge-base", base_ref, "HEAD")
    if merge_base.returncode != 0 or not merge_base.stdout.strip():
        return None
    base = merge_base.stdout.strip()
    paths: set[str] = set()
    commands = (
        ("diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD"),
        ("diff", "--name-only", "--no-renames", "-z", "--cached"),
        ("diff", "--name-only", "--no-renames", "-z"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    )
    for args in commands:
        result = _git(root, *args)
        if result.returncode != 0:
            return None
        paths.update(item.replace("\\", "/") for item in result.stdout.split("\0") if item)
    return paths


def select_changed_plugins(root: Path, catalog_names: list[str]) -> list[str]:
    """Return catalog plugin names to verify for --changed; an empty list means skip."""
    paths = changed_paths(root)
    if not paths or any(is_global_path(path) for path in paths):
        return list(catalog_names)
    known = set(catalog_names)
    touched = {
        parts[1]
        for path in paths
        if len(parts := path.split("/")) >= 2 and parts[0] == "plugins" and parts[1] in known
    }
    return [name for name in catalog_names if name in touched]


def select_entries(entries: list[tuple[Path, dict]], selected_plugins: list[str] | None) -> list[tuple[Path, dict]]:
    if selected_plugins is None:
        return entries
    known = {manifest["name"] for _, manifest in entries}
    unknown = sorted(set(selected_plugins) - known)
    require(not unknown, f"Unknown plugin(s): {', '.join(unknown)}")
    wanted = set(selected_plugins)
    return [(path, manifest) for path, manifest in entries if manifest["name"] in wanted]


def tracked_files(root: Path, plugin: Path) -> list[str]:
    """Committed plugin files relative to the plugin directory, excluding generated host manifests."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", plugin.as_posix()],
                            text=True, capture_output=True, check=True).stdout
    files = [Path(name).relative_to(plugin).as_posix() for name in listed.split("\0") if name]
    return sorted(name for name in files if name.split("/")[0] not in HOST_DIRECTORIES)


def compare_tree(expected: list[str], source: Path, installed: Path) -> list[str]:
    """Report expected files missing or changed in the installed copy, and unexpected extra files."""
    problems = []
    for name in expected:
        copied = installed / name
        if not copied.is_file():
            problems.append(f"missing: {name}")
        elif copied.read_bytes() != (source / name).read_bytes():
            problems.append(f"changed: {name}")
    wanted = set(expected)
    for path in installed.rglob("*"):
        relative = path.relative_to(installed)
        if not path.is_file() or relative.parts[0] in HOST_DIRECTORIES:
            continue
        if any(part in IGNORED_NAMES for part in relative.parts):
            continue
        if relative.as_posix() not in wanted:
            problems.append(f"extra: {relative.as_posix()}")
    return sorted(problems)


def plugin_agents(plugin_dir: Path) -> list[str]:
    """Sorted stems of the plugin's agent definitions."""
    return sorted(path.stem for path in (plugin_dir / "agents").glob("*.md"))


def missing_inventory(details: str, skills: list[str], agents: list[str]) -> list[str]:
    """Skills and agents absent from `claude plugin details` output."""
    lines = [line.strip() for line in details.splitlines()]
    skill_lines = [line for line in lines if line.startswith("Skills (")]
    agent_lines = [line for line in lines if line.startswith("Agents (")]
    problems = []
    for name in skills:
        if not any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", line) for line in skill_lines):
            problems.append(f"missing skill: {name}")
    for name in agents:
        if not any(re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", line) for line in agent_lines):
            problems.append(f"missing agent: {name}")
    return problems


def plugin_id(item: dict) -> str:
    return item.get("pluginId", item.get("id", ""))


def verify_installed_state(root, installed, name, profile, env):
    """No shipped plugin has installed-state scripts: delegation and long-horizon, which did, are retired under retired/."""
    return None


def verify_antigravity(root: Path, profile: Path, selected_plugins: list[str] | None = None) -> dict:
    """Verify Antigravity native validation, install, file parity, and uninstall in an isolated HOME."""
    result = {"host": "antigravity", "passed": False, "stages": [], "commands": [], "cleanup_errors": []}
    installed_names: list[str] = []

    def command(stage: str, *args: str) -> str:
        argv = [executable, *args]
        event = {"stage": stage, "command": ["agy", *args]}
        result["commands"].append(event)
        try:
            completed = run_command(argv, env, work)
        except subprocess.CalledProcessError as error:
            event.update(returncode=error.returncode, stdout=error.stdout, stderr=error.stderr)
            raise RuntimeError(f"agy {' '.join(args)} failed ({error.returncode}): {error.stderr or error.stdout}") from error
        except Exception as error:
            event["error"] = str(error)
            raise
        event.update(returncode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)
        return completed.stdout

    def list_plugins(stage: str) -> list[dict]:
        data = json.loads(command(stage, "plugin", "list", "--json"))
        require(isinstance(data, list), "agy returned unsupported plugin list output")
        return data

    try:
        executable = shutil.which("agy")
        require(bool(executable), "Required executable is missing: agy")
        root, profile = root.resolve(), profile.resolve()
        require(profile.is_dir() and not any(profile.iterdir()), "Verification profile must exist and be empty")
        require(profile not in {Path.home(), Path.home() / ".gemini", Path.home() / ".gemini" / "config"},
                "Refusing a normal user configuration directory")
        _, entries = load_catalog(root)
        target_entries = select_entries(entries, selected_plugins)
        env = os.environ.copy()
        env["HOME"] = str(profile)
        work = profile / "work"
        work.mkdir()
        result["version"] = command("version", "--version").strip()

        require(sync(root, check=True), "Generated marketplace metadata has drifted")
        for path, _ in target_entries:
            command("validation", "plugin", "validate", str(root / path))
        result["stages"].append("validation")

        require(not list_plugins("isolation"), "antigravity isolation failed: profile already has installed plugins")
        result["stages"].append("empty_profile")

        inspections = []
        for path, manifest in target_entries:
            name = manifest["name"]
            command("install", "plugin", "install", str(root / path))
            installed_names.append(name)
            state = list_plugins("installed_state")
            matches = [item for item in state if item.get("name") == name]
            require(len(matches) == 1 and matches[0].get("enabled") is True,
                    f"Plugin {name} is not installed and enabled in antigravity")
            install_path = matches[0].get("path")
            require(bool(install_path), f"No installed path for {name}")
            cached = Path(install_path).resolve()
            require(cached.is_relative_to(profile), f"Installed {name} outside isolated profile: {cached}")
            problems = compare_tree(tracked_files(root, path), root / path, cached)
            require(not problems, f"Installed files differ from source for {name}: {', '.join(problems)}")
            skills = [{"name": source.parent.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
                      for source in sorted((root / path / "skills").glob("*/SKILL.md"))]
            listed_skills = set(matches[0].get("skills") or [])
            missing_skills = [s["name"] for s in skills if s["name"] not in listed_skills]
            require(not missing_skills, f"Antigravity inventory missing skills for {name}: {', '.join(missing_skills)}")
            inspections.append({"pluginId": name, "skills": skills, "installedPath": str(cached)})
        result["plugins"] = inspections
        result["stages"].extend(["all_plugins_installed_and_enabled", "installed_files_verified"])

        for name in list(installed_names):
            command("uninstall", "plugin", "uninstall", name)
            installed_names.remove(name)
            state = list_plugins("uninstalled_state")
            require(name not in {item.get("name") for item in state},
                    f"Plugin {name} remains installed in antigravity")
        result["stages"].append("all_plugins_uninstalled")
        result["passed"] = True
    except Exception as error:
        result["error"] = str(error)
    finally:
        for name in list(installed_names):
            try:
                command("cleanup_plugin", "plugin", "uninstall", name)
            except Exception as error:
                result["cleanup_errors"].append(str(error))
        if result["cleanup_errors"]:
            result["passed"] = False
    return result


def verify_host(host: str, root: Path, profile: Path, selected_plugins: list[str] | None = None) -> dict:
    if host == "antigravity":
        return verify_antigravity(root, profile, selected_plugins)
    result = {"host": host, "passed": False, "stages": [], "commands": [], "cleanup_errors": []}
    registered = False
    expected_ids = set()

    def command(stage: str, *args: str) -> str:
        argv = [executable, *args]
        event = {"stage": stage, "command": [host, *args]}
        result["commands"].append(event)
        try:
            completed = run_command(argv, env, work)
        except subprocess.CalledProcessError as error:
            event.update(returncode=error.returncode, stdout=error.stdout, stderr=error.stderr)
            raise RuntimeError(f"{host} {' '.join(args)} failed ({error.returncode}): {error.stderr or error.stdout}") from error
        except Exception as error:
            event["error"] = str(error)
            raise
        event.update(returncode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)
        return completed.stdout

    def json_command(stage: str, *args: str):
        return json.loads(command(stage, *args))

    def marketplaces(stage: str) -> list[dict]:
        data = json_command(stage, "plugin", "marketplace", "list", "--json")
        return data["marketplaces"] if host == "codex" else data

    def plugins(stage: str) -> dict:
        flags = ["--marketplace", marketplace] if host == "codex" else []
        data = json_command(stage, "plugin", "list", *flags, "--available", "--json")
        require(isinstance(data.get("installed"), list) and isinstance(data.get("available"), list),
                f"{host} returned unsupported plugin list output")
        return data

    def remove_plugin(stage: str, identity: str):
        command(stage, "plugin", "remove" if host == "codex" else "uninstall", identity, "--json")

    try:
        require(host in {"claude", "codex"}, f"Unsupported host: {host}")
        executable = shutil.which(host)
        require(bool(executable), f"Required executable is missing: {host}")
        root, profile = root.resolve(), profile.resolve()
        require(profile.is_dir() and not any(profile.iterdir()), "Verification profile must exist and be empty")
        require(profile not in {Path.home() / ".claude", Path.home() / ".codex"}, "Refusing a normal user configuration directory")
        catalog, entries = load_catalog(root)
        marketplace = catalog["name"]
        expected_ids = {f"{manifest['name']}@{marketplace}" for _, manifest in entries}
        target_entries = select_entries(entries, selected_plugins)
        target_ids = {f"{manifest['name']}@{marketplace}" for _, manifest in target_entries}
        env = os.environ.copy()
        env["CODEX_HOME" if host == "codex" else "CLAUDE_CONFIG_DIR"] = str(profile)
        if host == "codex":
            env["CODEX_SQLITE_HOME"] = str(profile)
        else:
            env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        work = profile / "work"
        work.mkdir()
        result["version"] = command("version", "--version").strip()

        require(sync(root, check=True), "Generated marketplace metadata has drifted")
        if host == "claude":
            command("validation", "plugin", "validate", str(root))
            for path, _ in target_entries:
                command("validation", "plugin", "validate", str(root / path))
                command("validation", "plugin", "validate", str(root / path / "skills"))
        result["stages"].append("validation")

        require(not marketplaces("isolation"), f"{host} isolation failed: profile already has marketplaces")
        # Use an unfiltered list before any marketplace exists.
        before = json_command("isolation", "plugin", "list", "--available", "--json")
        # Claude Code lists the plugins it ships (`<name>@builtin`) as installed in every profile.
        leftover = [item for item in before["installed"] if not plugin_id(item).endswith("@builtin")]
        require(not leftover, f"{host} isolation failed: profile already has installed plugins")
        result["stages"].append("empty_profile")

        registered = True  # Also clean up a partially successful registration.
        add_flags = ["--json"] if host == "codex" else []
        command("registration", "plugin", "marketplace", "add", str(root), *add_flags)
        marker = profile / ("config.toml" if host == "codex" else "plugins/known_marketplaces.json")
        require(marker.is_file(), f"{host} did not store marketplace state in its isolated profile")
        listed = marketplaces("registration")
        matching = [item for item in listed if item["name"] == marketplace]
        require(len(matching) == 1, f"Marketplace {marketplace} is missing or duplicated in {host}")
        location = matching[0].get("root", matching[0].get("path", ""))
        require(Path(location).resolve() == root, f"{host} marketplace root differs from the tested repository")
        result["stages"].append("marketplace_registered")

        available = plugins("discovery")
        discovered = {plugin_id(item) for item in available["available"]}
        require(expected_ids <= discovered, f"Missing discoverable plugins: {sorted(expected_ids - discovered)}")
        result["stages"].append("all_plugins_discovered")

        inspections = []
        for path, manifest in target_entries:
            identity = f"{manifest['name']}@{marketplace}"
            installed = json_command("install", "plugin", "add" if host == "codex" else "install", identity, "--json")
            state = plugins("installed_state")
            matches = [item for item in state["installed"] if plugin_id(item) == identity]
            require(len(matches) == 1 and matches[0].get("enabled") is True,
                    f"Plugin {identity} is not installed and enabled in {host}")
            install_path = installed.get("installedPath") if host == "codex" else matches[0].get("installPath")
            require(bool(install_path), f"No installed path for {identity}")
            cached = Path(install_path).resolve()
            require(cached.is_relative_to(profile), f"Installed {identity} outside isolated profile: {cached}")
            cached_manifest = json.loads((cached / "plugin.json").read_text(encoding="utf-8"))
            require(cached_manifest == manifest, f"Installed portable manifest differs for {identity}")
            problems = compare_tree(tracked_files(root, path), root / path, cached)
            require(not problems, f"Installed files differ from source for {identity}: {', '.join(problems)}")
            skills = [{"name": source.parent.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
                      for source in sorted((root / path / "skills").glob("*/SKILL.md"))]
            agents = plugin_agents(root / path)
            if host == "claude":
                inventory = command("skill_inventory", "plugin", "details", manifest["name"])
                problems = missing_inventory(inventory, [skill["name"] for skill in skills], agents)
                require(not problems, f"Native inventory incomplete for {identity}: {', '.join(problems)}")
            runtime = verify_installed_state(root, cached, manifest['name'], profile, env)
            inspections.append({"state_runtime": runtime, "pluginId": identity, "skills": skills, "agents": agents, "installedPath": str(cached)})
        result["plugins"] = inspections
        result["stages"].extend(["all_plugins_installed_and_enabled", "installed_files_verified"])

        for identity in sorted(target_ids):
            remove_plugin("uninstall", identity)
            state = plugins("uninstalled_state")
            require(identity not in {plugin_id(item) for item in state["installed"]},
                    f"Plugin {identity} remains installed in {host}")
        result["stages"].append("all_plugins_uninstalled")

        command("marketplace_removal", "plugin", "marketplace", "remove", marketplace)
        require(marketplace not in {item["name"] for item in marketplaces("removed_state")},
                f"Marketplace {marketplace} remains registered in {host}")
        registered = False
        result["stages"].append("marketplace_removed")
        result["passed"] = True
    except Exception as error:
        result["error"] = str(error)
    finally:
        if registered:
            try:
                leftovers = plugins("cleanup_state")["installed"]
                for item in leftovers:
                    identity = plugin_id(item)
                    if identity in expected_ids:
                        try:
                            remove_plugin("cleanup_plugin", identity)
                        except Exception as error:
                            result["cleanup_errors"].append(str(error))
            except Exception as error:
                result["cleanup_errors"].append(str(error))
            try:
                command("cleanup_marketplace", "plugin", "marketplace", "remove", marketplace)
                require(marketplace not in {item["name"] for item in marketplaces("cleanup_removed_state")},
                        f"Cleanup left marketplace {marketplace} registered")
            except Exception as error:
                result["cleanup_errors"].append(str(error))
        if result["cleanup_errors"]:
            result["passed"] = False
    return result


def resolve_hosts(requested: list[str] | None) -> tuple[list[str], list[str]]:
    """Return (hosts_to_run, skipped_missing_hosts). Explicit --hosts are never skipped."""
    if requested is not None:
        return list(dict.fromkeys(requested)), []
    present: list[str] = []
    missing: list[str] = []
    for host, executable in HOST_EXECUTABLES.items():
        if shutil.which(executable):
            present.append(host)
        else:
            missing.append(host)
    return present, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Write JSON evidence, including any failures")
    parser.add_argument("--scratch", type=Path,
                        help="Directory for the disposable profiles (default: the XDG cache, never /tmp)")
    parser.add_argument("--hosts", nargs="+", choices=tuple(HOST_EXECUTABLES), default=None,
                        help="Hosts to verify (default: all available hosts on PATH from codex, claude, antigravity)")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--plugins", nargs="+", metavar="NAME",
                       help="Verify only the named catalog plugin(s) (marketplace discovery still checks all)")
    scope.add_argument("--changed", action="store_true",
                       help="Scope plugin lifecycle checks to plugins changed since origin/main (or main)")
    args = parser.parse_args(argv)

    _, entries = load_catalog(ROOT)
    catalog_names = [manifest["name"] for _, manifest in entries]
    selected_plugins: list[str] | None = None
    if args.plugins is not None:
        unknown = [name for name in args.plugins if name not in set(catalog_names)]
        if unknown:
            parser.error(f"Unknown plugin(s): {', '.join(unknown)}")
        wanted = set(args.plugins)
        selected_plugins = [name for name in catalog_names if name in wanted]
    elif args.changed:
        selected_plugins = select_changed_plugins(ROOT, catalog_names)

    report = {"verifiedAt": datetime.now(timezone.utc).isoformat(), "repository": str(ROOT), "hosts": []}
    if selected_plugins is not None and not selected_plugins:
        print("Skipping lifecycle verification: no catalog plugins or packaging files changed.", flush=True)
        report["passed"] = True
        report["skipped"] = True
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(f"Evidence: {args.report}")
        return 0

    if selected_plugins is not None and len(selected_plugins) < len(catalog_names):
        report["plugins"] = selected_plugins
        scope_note = f" ({len(selected_plugins)} plugin(s): {', '.join(selected_plugins)})"
    else:
        scope_note = ""

    hosts, skipped_hosts = resolve_hosts(args.hosts)
    if skipped_hosts:
        report["skippedHosts"] = skipped_hosts
        print(f"Skipping missing host(s): {', '.join(skipped_hosts)}", flush=True)
    if not hosts:
        message = f"No supported host CLIs found on PATH (checked: {', '.join(HOST_EXECUTABLES.values())})."
        print(message, file=sys.stderr)
        report["passed"] = False
        report["error"] = message
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            print(f"Evidence: {args.report}")
        return 1

    root = args.scratch or scratch_root(dict(os.environ), Path.home())
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="profiles-", dir=root) as directory:
        profiles: dict[str, Path] = {}
        for host in hosts:
            profile = Path(directory) / host
            profile.mkdir()
            profiles[host] = profile
        print(f"Verifying {', '.join(hosts)} marketplace and plugin lifecycle{scope_note}…", flush=True)
        with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
            futures = {
                host: pool.submit(verify_host, host, ROOT, profiles[host], selected_plugins)
                for host in hosts
            }
            for host in hosts:
                result = futures[host].result()
                report["hosts"].append(result)
                print(f"{host}: {'PASS' if result['passed'] else 'FAIL'} ({result.get('version', 'version unavailable')})", flush=True)
                if not result["passed"]:
                    print(result.get("error", "Cleanup failed"), file=sys.stderr)
                    for error in result["cleanup_errors"]:
                        print(f"Cleanup: {error}", file=sys.stderr)
    passed = all(host["passed"] for host in report["hosts"])
    report["passed"] = passed
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Evidence: {args.report}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
