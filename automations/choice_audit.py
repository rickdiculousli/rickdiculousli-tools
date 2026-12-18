#!/usr/bin/env python3
"""Extract recent user choices from T3 Code and launch a scheduled audit thread.

Subcommands:
  extract   Read-only extraction of user turns and answered runtime prompts from
            T3 Code's local SQLite state over a rolling window (default 7 days).
  run       Extract the digest to XDG cache, then start a T3 Code thread with an
            explicit provider, model, and effort/model options via `t3 thread start`.
  schedule  Install, inspect, or uninstall a weekly schedule (systemd user timer
            on Linux, launchd LaunchAgent on macOS) and persist host config in XDG state.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

PLUGIN = "choice-audit"
SCRIPT = Path(__file__).resolve()
PROMPT_MARKER = "[choice-audit]"
NOISE_PREFIXES = (PROMPT_MARKER, "context-nudge:")
DEFAULT_DAYS = 7
DEFAULT_CALENDAR = "Sun *-*-* 19:00:00"
DEFAULT_TITLE_PREFIX = "Weekly Choice Review"
DEFAULT_MAX_USER_CHARS = 1200
DEFAULT_MAX_CONTEXT_CHARS = 700
DIGEST_RETENTION_DAYS = 30
RUN_LOG_MAX_ENTRIES = 104
SYSTEMD_UNIT_NAME = "choice-audit"
LAUNCHD_LABEL = "com.rickdiculousli.choice-audit"

WEEKDAY_MAP = {
    "sun": 0, "sunday": 0,
    "mon": 1, "monday": 1,
    "tue": 2, "tuesday": 2,
    "wed": 3, "wednesday": 3,
    "thu": 4, "thursday": 4,
    "fri": 5, "friday": 5,
    "sat": 6, "saturday": 6,
}


class Fail(Exception):
    """Actionable error surfaced cleanly on stderr."""


# --- XDG paths and state locking ---------------------------------------------


def _xdg_dir(
    env_var: str,
    posix_parts: tuple[str, ...],
    win_leaf: str,
    env=None,
    home: Path | None = None,
    os_name: str = os.name,
) -> Path:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    pure = PureWindowsPath if os_name == "nt" else PurePosixPath
    override = env.get(env_var, "")
    if override and pure(override).is_absolute():
        return Path(override) / "rickdiculousli-tools" / PLUGIN
    if os_name == "nt":
        local = env.get("LOCALAPPDATA", "")
        base = Path(local) if local and pure(local).is_absolute() else home / "AppData" / "Local"
        return base / "rickdiculousli-tools" / PLUGIN / win_leaf
    return home.joinpath(*posix_parts, "rickdiculousli-tools", PLUGIN)


def state_root(env=None, home: Path | None = None, os_name: str = os.name) -> Path:
    """Persistent operational state and locks for choice-audit."""
    return _xdg_dir("XDG_STATE_HOME", (".local", "state"), "state", env=env, home=home, os_name=os_name)


def cache_root(env=None, home: Path | None = None, os_name: str = os.name) -> Path:
    """Regenerable extracted digests for choice-audit."""
    return _xdg_dir("XDG_CACHE_HOME", (".cache",), "cache", env=env, home=home, os_name=os_name)


def _flock(handle, blocking: bool = True) -> bool:
    if os.name == "nt":
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return True
    except OSError:
        return False


class Store:
    """Manages config.json, runs.jsonl, and the root state.lock."""

    def __init__(self, root: Path):
        self.root = root

    def _ensure_writable(self) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "state.lock").touch(exist_ok=True)
        except OSError as error:
            raise Fail(
                f"{PLUGIN}: cannot write state directory {self.root} ({error}); "
                "set a writable XDG_STATE_HOME"
            ) from error

    @contextlib.contextmanager
    def locked(self):
        self._ensure_writable()
        try:
            handle = open(self.root / "state.lock", "a+", encoding="utf-8")
        except OSError as error:
            raise Fail(
                f"{PLUGIN}: cannot open state lock {self.root / 'state.lock'} ({error})"
            ) from error
        with handle:
            if not _flock(handle, True):
                raise Fail(f"{PLUGIN}: cannot acquire state lock {self.root / 'state.lock'}")
            yield

    @property
    def config_path(self) -> Path:
        return self.root / "config.json"

    @property
    def runs_path(self) -> Path:
        return self.root / "runs.jsonl"

    @staticmethod
    def _atomic_write_text(path: Path, text: str) -> None:
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)

    def load_config(self) -> dict:
        if not self.config_path.is_file():
            return {}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Fail(f"{PLUGIN}: cannot read config {self.config_path}: {error}") from error
        if not isinstance(data, dict):
            raise Fail(f"{PLUGIN}: expected JSON object in {self.config_path}")
        return data

    def save_config(self, config: dict) -> None:
        with self.locked():
            self._atomic_write_text(self.config_path, json.dumps(config, indent=2) + "\n")

    def append_run(self, entry: dict) -> None:
        with self.locked():
            lines: list[str] = []
            if self.runs_path.is_file():
                try:
                    lines = [
                        ln for ln in self.runs_path.read_text(encoding="utf-8").splitlines()
                        if ln.strip()
                    ]
                except OSError:
                    lines = []
            lines.append(json.dumps(entry, sort_keys=True))
            if len(lines) > RUN_LOG_MAX_ENTRIES:
                lines = lines[-RUN_LOG_MAX_ENTRIES:]
            self._atomic_write_text(self.runs_path, "\n".join(lines) + "\n")

    def clear_files(self) -> list[str]:
        """Remove state data files while keeping the fixed root state.lock."""
        removed: list[str] = []
        if not self.root.is_dir():
            return removed
        with self.locked():
            for path in (self.config_path, self.runs_path):
                if path.is_file():
                    path.unlink()
                    removed.append(str(path))
        return removed

    def recent_runs(self, limit: int = 5) -> list[dict]:
        if not self.runs_path.is_file():
            return []
        try:
            lines = [
                ln for ln in self.runs_path.read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
        except OSError:
            return []
        result: list[dict] = []
        for raw in lines[-limit:]:
            try:
                item = json.loads(raw)
                if isinstance(item, dict):
                    result.append(item)
            except ValueError:
                continue
        return result


# --- Utilities ---------------------------------------------------------------


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_t3_db(env=None, home: Path | None = None) -> Path:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    t3_home = env.get("T3CODE_HOME", "").strip()
    base = Path(t3_home).expanduser() if t3_home else home / ".t3"
    return base / "userdata" / "statev2.sqlite"


def validate_options(options: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in options:
        item = raw.strip()
        if "=" not in item:
            raise Fail(f"{PLUGIN}: --option must be key=value, got {raw!r}")
        key, val = item.split("=", 1)
        if not key.strip() or not val.strip():
            raise Fail(f"{PLUGIN}: --option must have nonempty key and value, got {raw!r}")
        cleaned.append(f"{key.strip()}={val.strip()}")
    return cleaned


def truncate_head(text: str, limit: int) -> str:
    normalized = text.strip()
    if limit <= 0 or len(normalized) <= limit:
        return normalized
    return normalized[: max(1, limit - 1)].rstrip() + "…"


def truncate_tail(text: str, limit: int) -> str:
    """Keep the end of an assistant message, where options and questions live."""
    normalized = text.strip()
    if limit <= 0 or len(normalized) <= limit:
        return normalized
    return "…" + normalized[-(max(1, limit - 1)):].lstrip()


def is_noise_message(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return True
    return any(stripped.startswith(prefix) for prefix in NOISE_PREFIXES)


def normalize_excludes(excludes: list[str] | tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in excludes:
        for part in str(raw).split(","):
            item = part.strip()
            if item and item.lower() not in seen:
                seen.add(item.lower())
                ordered.append(item)
    return ordered


def _normalize_exclude_target(raw: str) -> set[str]:
    text = raw.strip()
    if not text:
        return set()
    stripped = text.rstrip("/\\")
    variants = {text.lower(), stripped.lower()}
    if text.startswith("~"):
        expanded = str(Path(text).expanduser()).rstrip("/\\")
        variants.add(expanded.lower())
    return {v for v in variants if v}


def is_project_excluded(
    project_id: str,
    title: str | None,
    workspace_root: str | None,
    excludes: list[str],
) -> bool:
    if not excludes:
        return False
    targets = {project_id.lower()}
    if title:
        targets.add(title.strip().lower())
    if workspace_root:
        ws = workspace_root.strip().rstrip("/\\")
        targets.add(ws.lower())
        name = Path(ws).name.lower()
        if name:
            targets.add(name)
    for ex in excludes:
        if targets & _normalize_exclude_target(ex):
            return True
    return False


# --- T3 SQLite read-only extraction -----------------------------------------


def open_readonly_db(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise Fail(f"{PLUGIN}: T3 SQLite database not found at {db_path}")
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as error:
        raise Fail(f"{PLUGIN}: cannot open T3 database {db_path} read-only: {error}") from error
    conn.row_factory = sqlite3.Row
    return conn


def _parse_json_obj(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def extract_choices(
    db_path: Path,
    *,
    days: int = DEFAULT_DAYS,
    exclude_projects: list[str] | tuple[str, ...] = (),
    now: datetime | None = None,
    max_user_chars: int = DEFAULT_MAX_USER_CHARS,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
) -> dict:
    """Read-only extraction of human choices from T3's orchestration v2 tables."""
    if days < 1:
        raise Fail(f"{PLUGIN}: --days must be at least 1, got {days}")
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff_dt = now_dt - timedelta(days=days)
    cutoff_iso = format_iso_utc(cutoff_dt)
    excludes = normalize_excludes(list(exclude_projects))

    conn = open_readonly_db(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        required = {
            "orchestration_v2_projection_threads",
            "orchestration_v2_projection_messages",
            "orchestration_v2_projection_runtime_requests",
        }
        missing = sorted(required - tables)
        if missing:
            raise Fail(
                f"{PLUGIN}: T3 database {db_path} is missing expected table(s): {', '.join(missing)}"
            )

        projects_by_id: dict[str, dict] = {}
        if "projection_projects" in tables:
            for row in conn.execute(
                "SELECT project_id, title, workspace_root FROM projection_projects"
            ):
                projects_by_id[row["project_id"]] = {
                    "project_id": row["project_id"],
                    "title": row["title"] or row["project_id"],
                    "workspace_root": row["workspace_root"] or "",
                }

        thread_rows = conn.execute(
            """
            SELECT thread_id, project_id, title, created_at, updated_at, payload_json
            FROM orchestration_v2_projection_threads
            WHERE deleted_at IS NULL AND updated_at >= ?
            ORDER BY updated_at DESC
            """,
            (cutoff_iso,),
        ).fetchall()

        excluded_thread_count = 0
        excluded_project_names: set[str] = set()
        grouped_projects: dict[str, dict] = {}
        total_threads = 0
        total_turns = 0
        total_requests = 0

        for trow in thread_rows:
            tpayload = _parse_json_obj(trow["payload_json"])
            if tpayload.get("createdBy") != "user":
                continue
            if tpayload.get("parentThreadId"):
                continue

            project_id = trow["project_id"] or "unknown"
            proj_meta = projects_by_id.get(
                project_id,
                {"project_id": project_id, "title": project_id, "workspace_root": ""},
            )
            if is_project_excluded(
                project_id, proj_meta["title"], proj_meta["workspace_root"], excludes
            ):
                excluded_thread_count += 1
                excluded_project_names.add(proj_meta["title"])
                continue

            thread_id = trow["thread_id"]
            thread_title = trow["title"] or "(untitled thread)"

            # Chronological messages so each human choice can carry its preceding assistant prompt.
            msg_rows = conn.execute(
                """
                SELECT role, created_at, payload_json
                FROM orchestration_v2_projection_messages
                WHERE thread_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (thread_id,),
            ).fetchall()

            turns: list[dict] = []
            prev_assistant = ""
            for mrow in msg_rows:
                mpayload = _parse_json_obj(mrow["payload_json"])
                text = mpayload.get("text")
                if not isinstance(text, str):
                    text = ""
                role = mrow["role"]
                if role == "assistant":
                    if text.strip():
                        prev_assistant = text
                    continue
                if role != "user":
                    continue
                if mpayload.get("createdBy") != "user":
                    continue
                if is_noise_message(text):
                    continue
                msg_dt = parse_iso_utc(mrow["created_at"])
                assistant_ctx = prev_assistant
                prev_assistant = ""
                if msg_dt is None or msg_dt < cutoff_dt:
                    continue
                turn_entry: dict = {
                    "created_at": format_iso_utc(msg_dt),
                    "text": truncate_head(text, max_user_chars),
                }
                if assistant_ctx.strip():
                    turn_entry["preceding_assistant"] = truncate_tail(
                        assistant_ctx, max_context_chars
                    )
                turns.append(turn_entry)

            # Resolved interactive prompts / approval decisions.
            req_rows = conn.execute(
                """
                SELECT kind, status, created_at, resolved_at, payload_json
                FROM orchestration_v2_projection_runtime_requests
                WHERE thread_id = ? AND status = 'resolved'
                ORDER BY coalesce(resolved_at, created_at) ASC, rowid ASC
                """,
                (thread_id,),
            ).fetchall()

            runtime_requests: list[dict] = []
            for rrow in req_rows:
                req_dt = parse_iso_utc(rrow["resolved_at"] or rrow["created_at"])
                if req_dt is None or req_dt < cutoff_dt:
                    continue
                rpayload = _parse_json_obj(rrow["payload_json"])
                kind = rrow["kind"] or rpayload.get("kind") or "unknown"
                if kind == "user_input":
                    answers = rpayload.get("answers")
                    if isinstance(answers, dict) and answers:
                        runtime_requests.append(
                            {
                                "kind": "user_input",
                                "resolved_at": format_iso_utc(req_dt),
                                "answers": {
                                    str(k): truncate_head(str(v), max_user_chars)
                                    for k, v in answers.items()
                                },
                            }
                        )
                else:
                    decision = rpayload.get("decision")
                    if decision is not None:
                        runtime_requests.append(
                            {
                                "kind": str(kind),
                                "resolved_at": format_iso_utc(req_dt),
                                "decision": str(decision),
                            }
                        )

            if not turns and not runtime_requests:
                continue

            group = grouped_projects.setdefault(
                project_id,
                {
                    "project_id": project_id,
                    "title": proj_meta["title"],
                    "workspace_root": proj_meta["workspace_root"],
                    "threads": [],
                },
            )
            group["threads"].append(
                {
                    "thread_id": thread_id,
                    "title": thread_title,
                    "updated_at": trow["updated_at"],
                    "runtime_requests": runtime_requests,
                    "turns": turns,
                }
            )
            total_threads += 1
            total_turns += len(turns)
            total_requests += len(runtime_requests)
    finally:
        conn.close()

    ordered_projects = sorted(
        grouped_projects.values(),
        key=lambda p: (-len(p["threads"]), p["title"].lower()),
    )

    return {
        "generated_at": format_iso_utc(now_dt),
        "window_start": cutoff_iso,
        "window_end": format_iso_utc(now_dt),
        "days": days,
        "db_path": str(db_path),
        "excluded_projects_configured": excludes,
        "excluded_projects_matched": sorted(excluded_project_names),
        "excluded_thread_count": excluded_thread_count,
        "summary": {
            "project_count": len(ordered_projects),
            "thread_count": total_threads,
            "user_turn_count": total_turns,
            "runtime_request_count": total_requests,
        },
        "projects": ordered_projects,
    }


def _all_excluded_names(data: dict) -> list[str]:
    configured = list(data.get("excluded_projects_configured") or [])
    matched = list(data.get("excluded_projects_matched") or [])
    return normalize_excludes(configured + matched)


def render_digest_markdown(data: dict) -> str:
    summary = data["summary"]
    lines = [
        f"# Choice Audit Digest ({data['window_start'][:10]} to {data['window_end'][:10]})",
        "",
        f"- Window (UTC): `{data['window_start']}` to `{data['window_end']}` ({data['days']} days)",
        f"- Projects included: {summary['project_count']}",
        f"- User threads with choices: {summary['thread_count']}",
        f"- User turns: {summary['user_turn_count']}",
        f"- Resolved prompts / approvals: {summary['runtime_request_count']}",
    ]
    all_ex = _all_excluded_names(data)
    if all_ex:
        shown = ", ".join(f"`{name}`" for name in all_ex)
        lines.append(
            f"- Excluded projects (omitted): {shown} ({data.get('excluded_thread_count', 0)} thread(s) skipped)"
        )
    lines.append("")

    if not data["projects"]:
        lines.append("_No user choices found in this window._")
        lines.append("")
        return "\n".join(lines)

    for proj in data["projects"]:
        lines.append(f"## Project: {proj['title']} ({len(proj['threads'])} thread(s))")
        lines.append("")
        for thread in proj["threads"]:
            lines.append(f"### {thread['title']}")
            lines.append(f"- Thread ID: `{thread['thread_id']}` | Updated: `{thread['updated_at']}`")
            lines.append("")
            if thread["runtime_requests"]:
                lines.append("#### Answered Prompts & Approvals")
                for req in thread["runtime_requests"]:
                    if req["kind"] == "user_input":
                        lines.append(f"- [{req['resolved_at']}] Interactive prompt:")
                        for q, a in req["answers"].items():
                            lines.append(f"  - Q: {q}")
                            lines.append(f"  - A: {a}")
                    else:
                        lines.append(
                            f"- [{req['resolved_at']}] `{req['kind']}` decision: `{req['decision']}`"
                        )
                lines.append("")
            if thread["turns"]:
                lines.append("#### User Turns")
                for idx, turn in enumerate(thread["turns"], start=1):
                    lines.append(f"**Turn {idx}** (`{turn['created_at']}`)")
                    prev = turn.get("preceding_assistant")
                    if prev:
                        quoted = "\n".join(f"> {ln}" for ln in prev.splitlines())
                        lines.append("Preceding assistant excerpt:")
                        lines.append(quoted)
                    lines.append("User:")
                    lines.append(turn["text"])
                    lines.append("")
    return "\n".join(lines)


def prune_old_digests(digest_dir: Path, now: datetime | None = None) -> int:
    if not digest_dir.is_dir():
        return 0
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    cutoff_ts = now_ts - DIGEST_RETENTION_DAYS * 86400
    removed = 0
    for child in digest_dir.iterdir():
        if not child.is_file() or child.suffix not in (".md", ".json"):
            continue
        try:
            if child.stat().st_mtime < cutoff_ts:
                child.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def write_digest_file(data: dict, cache_dir: Path, now: datetime | None = None) -> Path:
    digest_dir = cache_dir / "digests"
    digest_dir.mkdir(parents=True, exist_ok=True)
    prune_old_digests(digest_dir, now=now)
    markdown = render_digest_markdown(data)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    digest_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:8]
    path = digest_dir / f"{stamp}-{digest_hash}.md"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(markdown, encoding="utf-8")
    os.replace(tmp, path)
    return path


# --- Prompt & T3 thread launch ----------------------------------------------


def build_thread_prompt(data: dict, digest_path: Path) -> str:
    summary = data["summary"]
    days = data["days"]
    window = f"{data['window_start'][:10]} to {data['window_end'][:10]}"
    excluded = _all_excluded_names(data)
    excluded_note = (
        f"Excluded projects (do not inspect): {', '.join(excluded)}."
        if excluded
        else "No projects excluded."
    )
    return (
        f"{PROMPT_MARKER} Weekly Choice Review ({window})\n\n"
        f"Analyze choices I've made in the past {days} days, identify consistent patterns/principles "
        f"that emerge, and propose deterministic rules or standing directions so I don't need to "
        f"repeat the same choices moving forward. Optimize for precision so every skip would be of "
        f"high confidence.\n\n"
        f"## Input\n"
        f"- Pre-extracted choice digest: `{digest_path}`\n"
        f"- Scope: {summary['thread_count']} user thread(s) across {summary['project_count']} project(s), "
        f"{summary['user_turn_count']} user turn(s), {summary['runtime_request_count']} resolved prompt(s).\n"
        f"- {excluded_note}\n"
        f"- Use `t3_thread_read` on any cited `thread_id` in the digest when fuller context is needed to verify "
        f"a candidate pattern or check for counterexamples.\n\n"
        f"## Bar for proposals (precision over recall)\n"
        f"- **Deduplicate first:** Read the target instruction files (global rules and each cited repo's `AGENTS.md`, "
        f"`CLAUDE.md`, or hooks/scripts) before proposing. If a rule already exists and didn't fire, diagnose why "
        f"and propose a tightening or mechanical check instead of a duplicate sentence.\n"
        f"- **Counterexample check:** Search the full window for similar situations where I chose differently. "
        f"Narrow the trigger condition until every observed choice fits with zero false positives, or demote to the watchlist.\n"
        f"- **Scope discipline:** Do not generalize a single-repo preference into a global rule unless observed across "
        f"at least two distinct repos or explicitly stated as universal.\n"
        f"- **Deterministic first:** Prefer a mechanical rule (config default, CLI flag, script, hook, or check) over "
        f"prose whenever a deterministic condition decides the outcome.\n"
        f"- **No padding:** If nothing clears the precision bar this week, say so plainly and list only the watchlist.\n\n"
        f"## Output (read-only until I approve)\n"
        f"Do not edit instruction files, hooks, or scripts yet. Present:\n"
        f"1. **Scope:** window, threads/choices reviewed, and excluded projects (names only).\n"
        f"2. **High-confidence proposals** (numbered so I can reply e.g. \"apply 1 and 3\"): pattern & cited threads, "
        f"deterministic mechanism vs. standing direction + exact target file/scope, exact minimal wording or change, "
        f"and guardrail (when to still ask).\n"
        f"3. **Existing rules that didn't fire** (if any): location, where bypassed, minimal fix.\n"
        f"4. **Watchlist (keep asking):** under-evidenced or context-bound choices and what would promote each.\n"
    )


def resolve_t3_bin(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    found = shutil.which("t3")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "t3"
    if candidate.is_file():
        return str(candidate)
    raise Fail(f"{PLUGIN}: `t3` CLI not found on PATH (pass --t3-bin or install t3)")


def build_launch_command(
    *,
    t3_bin: str,
    project: str,
    title: str,
    provider: str,
    model: str,
    options: list[str],
    wait: bool = False,
) -> list[str]:
    if not provider.strip() or not model.strip():
        raise Fail(f"{PLUGIN}: explicit --provider and --model are required")
    if not project.strip():
        raise Fail(f"{PLUGIN}: --project is required")
    valid_options = validate_options(options)
    cmd = [
        t3_bin,
        "thread",
        "start",
        "--title",
        title,
        "--provider",
        provider.strip(),
        "--model",
        model.strip(),
    ]
    for opt in valid_options:
        cmd.extend(["--option", opt])
    if wait:
        cmd.append("--wait")
    cmd.extend(["--json", project.strip(), "-"])
    return cmd


def launch_t3_thread(
    cmd: list[str],
    prompt: str,
    *,
    runner=None,
) -> dict:
    run_fn = runner or subprocess.run
    try:
        result = run_fn(cmd, input=prompt, text=True, capture_output=True)
    except OSError as error:
        raise Fail(f"{PLUGIN}: cannot execute `{cmd[0]}`: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise Fail(f"{PLUGIN}: `t3 thread start` failed (exit {result.returncode}): {detail}")
    raw = (result.stdout or "").strip()
    parsed: dict = {}
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                parsed = obj
        except ValueError:
            parsed = {"raw": raw}
    thread_id = parsed.get("threadId") or parsed.get("thread_id") or parsed.get("id") or raw
    return {"thread_id": str(thread_id).strip(), "response": parsed}


# --- Schedule management (systemd user timer / launchd) ----------------------


def _systemd_quote(value: str) -> str:
    escaped = value.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    if any(ch.isspace() or ch in "\"'$%" for ch in value):
        return f'"{escaped}"'
    return escaped


def _propagated_env_vars(env=None, os_name: str = os.name) -> dict[str, str]:
    """Capture explicit XDG and T3CODE_* settings so scheduled runs use the same store."""
    env = os.environ if env is None else env
    pure = PureWindowsPath if os_name == "nt" else PurePosixPath
    out: dict[str, str] = {}
    for var in ("XDG_STATE_HOME", "XDG_CACHE_HOME"):
        val = env.get(var, "").strip()
        if val and pure(val).is_absolute():
            out[var] = val
    for var in ("T3CODE_HOME", "T3CODE_HOST", "T3CODE_PORT"):
        val = env.get(var, "").strip()
        if val:
            out[var] = val
    return out


def _default_service_path(t3_bin: str | None = None, env=None, home: Path | None = None) -> str:
    home = Path.home() if home is None else home
    parts: list[str] = []
    if t3_bin:
        parent = str(Path(t3_bin).resolve().parent)
        parts.append(parent)
    for candidate in (
        str(home / ".local" / "bin"),
        str(home / ".local" / "share" / "mise" / "shims"),
        "/usr/local/sbin",
        "/usr/local/bin",
        "/usr/sbin",
        "/usr/bin",
        "/sbin",
        "/bin",
    ):
        if candidate not in parts:
            parts.append(candidate)
    return os.pathsep.join(parts)


def render_systemd_service(
    *,
    python_bin: str,
    script_path: Path,
    service_path_env: str,
    t3code_home: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> str:
    env_map: dict[str, str] = {"PATH": service_path_env}
    if t3code_home:
        env_map["T3CODE_HOME"] = t3code_home
    if extra_env:
        env_map.update(extra_env)
    lines = [
        "[Unit]",
        "Description=Choice Audit: launch weekly T3 thread to propose high-precision rules",
        "After=t3code.service",
        "",
        "[Service]",
        "Type=oneshot",
    ]
    for key, val in env_map.items():
        lines.append(f"Environment={_systemd_quote(f'{key}={val}')}")
    exec_start = f"{_systemd_quote(python_bin)} {_systemd_quote(str(script_path))} run"
    lines.append(f"ExecStart={exec_start}")
    lines.append("")
    return "\n".join(lines)


def render_systemd_timer(calendar: str) -> str:
    return "\n".join(
        [
            "[Unit]",
            "Description=Choice Audit: weekly schedule",
            "",
            "[Timer]",
            f"OnCalendar={calendar}",
            "Persistent=true",
            "",
            "[Install]",
            "WantedBy=timers.target",
            "",
        ]
    )


def parse_weekly_calendar_for_launchd(calendar: str) -> dict[str, int]:
    """Parse 'Sun *-*-* 19:00:00' or 'Sun 19:00' into launchd StartCalendarInterval."""
    match = re.fullmatch(
        r"\s*([A-Za-z]+)\s+(?:\*-\*-\*\s+)?(\d{1,2}):(\d{2})(?::\d{2})?\s*",
        calendar,
    )
    if not match:
        raise Fail(
            f"{PLUGIN}: launchd calendar requires '<Weekday> [*-*-*] HH:MM[:SS]', got {calendar!r}"
        )
    day_token, hour_s, minute_s = match.groups()
    weekday = WEEKDAY_MAP.get(day_token.lower())
    if weekday is None:
        raise Fail(f"{PLUGIN}: unknown weekday {day_token!r} in calendar {calendar!r}")
    hour, minute = int(hour_s), int(minute_s)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise Fail(f"{PLUGIN}: invalid time {hour:02d}:{minute:02d} in calendar {calendar!r}")
    return {"Weekday": weekday, "Hour": hour, "Minute": minute}


def render_launchd_plist(
    *,
    python_bin: str,
    script_path: Path,
    calendar: str,
    service_path_env: str,
    t3code_home: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> bytes:
    env_vars = {"PATH": service_path_env}
    if t3code_home:
        env_vars["T3CODE_HOME"] = t3code_home
    if extra_env:
        env_vars.update(extra_env)
    payload = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": [python_bin, str(script_path), "run"],
        "StartCalendarInterval": parse_weekly_calendar_for_launchd(calendar),
        "EnvironmentVariables": env_vars,
    }
    return plistlib.dumps(payload)


def default_unit_dir(platform_name: str = sys.platform, home: Path | None = None) -> Path:
    home = Path.home() if home is None else home
    if platform_name == "darwin":
        return home / "Library" / "LaunchAgents"
    return home / ".config" / "systemd" / "user"


def _run_checked(cmd: list[str], label: str) -> str:
    try:
        result = subprocess.run(cmd, text=True, capture_output=True)
    except OSError as error:
        raise Fail(f"{PLUGIN}: {label} failed to run `{cmd[0]}`: {error}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise Fail(f"{PLUGIN}: {label} failed: {detail}")
    return result.stdout.strip()


# --- CLI commands ------------------------------------------------------------


def _resolve_excludes(cli_excludes: list[str] | None, config: dict, replace: bool) -> list[str]:
    saved = list(config.get("exclude_projects", []))
    if replace:
        return normalize_excludes(cli_excludes or [])
    return normalize_excludes(saved + (cli_excludes or []))


def _resolve_runtime_settings(args: argparse.Namespace, config: dict) -> dict:
    provider = getattr(args, "provider", None) or config.get("provider") or ""
    model = getattr(args, "model", None) or config.get("model") or ""
    project = getattr(args, "project", None) or config.get("project") or ""
    days = args.days if getattr(args, "days", None) is not None else int(config.get("days", DEFAULT_DAYS))
    options = (
        validate_options(args.option)
        if getattr(args, "option", None)
        else validate_options(list(config.get("options", [])))
    )
    excludes = _resolve_excludes(
        getattr(args, "exclude_project", None),
        config,
        replace=bool(getattr(args, "replace_excludes", False)),
    )
    db_arg = getattr(args, "db", None) or config.get("db_path")
    db_path = Path(db_arg).expanduser() if db_arg else default_t3_db()
    t3_bin_cfg = getattr(args, "t3_bin", None) or config.get("t3_bin")
    title_prefix = getattr(args, "title_prefix", None) or config.get("title_prefix") or DEFAULT_TITLE_PREFIX
    return {
        "provider": provider,
        "model": model,
        "options": options,
        "project": project,
        "days": days,
        "exclude_projects": excludes,
        "db_path": db_path,
        "t3_bin": t3_bin_cfg,
        "title_prefix": title_prefix,
    }


def cmd_extract(args: argparse.Namespace) -> int:
    store = Store(state_root())
    config = store.load_config()
    excludes = _resolve_excludes(
        args.exclude_project,
        config,
        replace=bool(args.replace_excludes),
    )
    db_path = Path(args.db).expanduser() if args.db else (
        Path(config["db_path"]).expanduser() if config.get("db_path") else default_t3_db()
    )
    data = extract_choices(
        db_path,
        days=args.days,
        exclude_projects=excludes,
        max_user_chars=args.max_user_chars,
        max_context_chars=args.max_context_chars,
    )
    output = (
        json.dumps(data, indent=2) + "\n"
        if args.format == "json"
        else render_digest_markdown(data)
    )
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8")
        print(str(out_path))
    else:
        sys.stdout.write(output)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    store = Store(state_root())
    config = store.load_config()
    settings = _resolve_runtime_settings(args, config)

    now_dt = datetime.now(timezone.utc)
    data = extract_choices(
        settings["db_path"],
        days=settings["days"],
        exclude_projects=settings["exclude_projects"],
        now=now_dt,
        max_user_chars=args.max_user_chars,
        max_context_chars=args.max_context_chars,
    )
    summary = data["summary"]
    total_choices = summary["user_turn_count"] + summary["runtime_request_count"]

    if total_choices == 0 and not args.allow_empty:
        record = {
            "timestamp": format_iso_utc(now_dt),
            "status": "skipped_empty",
            "days": settings["days"],
            "summary": summary,
        }
        if not args.dry_run:
            store.append_run(record)
        if args.json:
            print(json.dumps(record, indent=2))
        else:
            print(f"{PLUGIN}: no user choices found in the past {settings['days']} days; skipped launch.")
        return 0

    digest_path = write_digest_file(data, cache_root(), now=now_dt)
    prompt = build_thread_prompt(data, digest_path)
    title = args.title or f"{settings['title_prefix']} ({now_dt.strftime('%Y-%m-%d')})"
    try:
        t3_bin = resolve_t3_bin(settings["t3_bin"])
    except Fail:
        if not args.dry_run:
            raise
        t3_bin = "t3"
    cmd = build_launch_command(
        t3_bin=t3_bin,
        project=settings["project"],
        title=title,
        provider=settings["provider"],
        model=settings["model"],
        options=settings["options"],
        wait=args.wait,
    )

    if args.dry_run:
        payload = {
            "dry_run": True,
            "digest_path": str(digest_path),
            "command": cmd,
            "summary": summary,
            "prompt": prompt,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"Digest: {digest_path}")
            print(f"Summary: {summary}")
            print(f"Command: {' '.join(shlex.quote(c) for c in cmd)}")
            print("--- Prompt ---")
            print(prompt)
        return 0

    launched = launch_t3_thread(cmd, prompt)
    record = {
        "timestamp": format_iso_utc(now_dt),
        "status": "launched",
        "thread_id": launched["thread_id"],
        "title": title,
        "provider": settings["provider"],
        "model": settings["model"],
        "options": settings["options"],
        "project": settings["project"],
        "days": settings["days"],
        "digest_path": str(digest_path),
        "summary": summary,
    }
    store.append_run(record)
    if args.json:
        print(json.dumps(record, indent=2))
    else:
        print(f"Launched T3 thread {launched['thread_id']} ({title}) using {settings['provider']}/{settings['model']} {settings['options']}")
        print(f"Digest: {digest_path}")
    return 0


def cmd_schedule_install(args: argparse.Namespace) -> int:
    store = Store(state_root())
    options = validate_options(args.option or [])
    if not args.provider.strip() or not args.model.strip():
        raise Fail(f"{PLUGIN}: --provider and --model are required")
    if not args.project.strip():
        raise Fail(f"{PLUGIN}: --project is required")
    if args.days < 1:
        raise Fail(f"{PLUGIN}: --days must be at least 1")

    platform_name = args.platform or sys.platform
    if platform_name not in ("linux", "darwin"):
        raise Fail(
            f"{PLUGIN}: automatic schedule installation supports linux (systemd) and darwin (launchd), "
            f"not {platform_name!r}; schedule `{shlex.quote(sys.executable)} {shlex.quote(str(SCRIPT))} run` "
            "with your OS scheduler."
        )

    t3_bin = args.t3_bin or shutil.which("t3") or str(Path.home() / ".local" / "bin" / "t3")
    excludes = normalize_excludes(args.exclude_project or [])
    script_path = Path(args.script_path).resolve() if args.script_path else SCRIPT
    python_bin = args.python_bin or sys.executable

    if platform_name == "linux" and not args.no_enable and shutil.which("systemd-analyze"):
        _run_checked(["systemd-analyze", "calendar", args.calendar], f"validate calendar {args.calendar!r}")
    if platform_name == "darwin":
        parse_weekly_calendar_for_launchd(args.calendar)

    config = {
        "provider": args.provider.strip(),
        "model": args.model.strip(),
        "options": options,
        "project": args.project.strip(),
        "days": args.days,
        "exclude_projects": excludes,
        "calendar": args.calendar,
        "title_prefix": args.title_prefix,
        "db_path": str(Path(args.db).expanduser()) if args.db else None,
        "t3_bin": t3_bin if args.t3_bin else None,
        "script_path": str(script_path),
    }
    store.save_config(config)

    unit_dir = Path(args.unit_dir).expanduser() if args.unit_dir else default_unit_dir(platform_name)
    unit_dir.mkdir(parents=True, exist_ok=True)
    path_env = _default_service_path(t3_bin=t3_bin)
    extra_env = _propagated_env_vars()

    written: list[Path] = []
    if platform_name == "linux":
        service_path = unit_dir / f"{SYSTEMD_UNIT_NAME}.service"
        timer_path = unit_dir / f"{SYSTEMD_UNIT_NAME}.timer"
        service_path.write_text(
            render_systemd_service(
                python_bin=python_bin,
                script_path=script_path,
                service_path_env=path_env,
                extra_env=extra_env,
            ),
            encoding="utf-8",
        )
        timer_path.write_text(render_systemd_timer(args.calendar), encoding="utf-8")
        written.extend([service_path, timer_path])
        if not args.no_enable:
            _run_checked(["systemctl", "--user", "daemon-reload"], "systemctl daemon-reload")
            _run_checked(
                ["systemctl", "--user", "enable", "--now", f"{SYSTEMD_UNIT_NAME}.timer"],
                "enable timer",
            )
    else:
        plist_path = unit_dir / f"{LAUNCHD_LABEL}.plist"
        plist_path.write_bytes(
            render_launchd_plist(
                python_bin=python_bin,
                script_path=script_path,
                calendar=args.calendar,
                service_path_env=path_env,
                extra_env=extra_env,
            )
        )
        written.append(plist_path)
        if not args.no_enable:
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            _run_checked(["launchctl", "load", "-w", str(plist_path)], "launchctl load")

    result = {
        "config_path": str(store.config_path),
        "unit_files": [str(p) for p in written],
        "enabled": not args.no_enable,
        "config": config,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Saved config: {store.config_path}")
        for path in written:
            print(f"Wrote unit:   {path}")
        print(f"Enabled:      {'yes' if not args.no_enable else 'no (--no-enable)'}")
    return 0


def cmd_schedule_status(args: argparse.Namespace) -> int:
    store = Store(state_root())
    config = store.load_config()
    platform_name = args.platform or sys.platform
    unit_dir = Path(args.unit_dir).expanduser() if args.unit_dir else default_unit_dir(platform_name)

    timer_status: dict = {"platform": platform_name}
    if platform_name == "linux":
        service_path = unit_dir / f"{SYSTEMD_UNIT_NAME}.service"
        timer_path = unit_dir / f"{SYSTEMD_UNIT_NAME}.timer"
        timer_status["service_exists"] = service_path.is_file()
        timer_status["timer_exists"] = timer_path.is_file()
        if shutil.which("systemctl") and timer_path.is_file():
            en = subprocess.run(
                ["systemctl", "--user", "is-enabled", f"{SYSTEMD_UNIT_NAME}.timer"],
                text=True,
                capture_output=True,
            )
            ac = subprocess.run(
                ["systemctl", "--user", "is-active", f"{SYSTEMD_UNIT_NAME}.timer"],
                text=True,
                capture_output=True,
            )
            timer_status["enabled"] = (en.stdout or en.stderr).strip()
            timer_status["active"] = (ac.stdout or ac.stderr).strip()
    elif platform_name == "darwin":
        plist_path = unit_dir / f"{LAUNCHD_LABEL}.plist"
        timer_status["plist_exists"] = plist_path.is_file()

    payload = {
        "config_path": str(store.config_path),
        "config": config,
        "schedule": timer_status,
        "recent_runs": store.recent_runs(limit=5),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Config ({store.config_path}):")
        if config:
            print(f"  Model:    {config.get('provider')}/{config.get('model')} {config.get('options')}")
            print(f"  Project:  {config.get('project')}")
            print(f"  Calendar: {config.get('calendar')} (window: {config.get('days')} days)")
            print(f"  Excluded: {', '.join(config.get('exclude_projects') or []) or '(none)'}")
        else:
            print("  (not configured)")
        print(f"Schedule:   {timer_status}")
        runs = payload["recent_runs"]
        print(f"Recent runs ({len(runs)}):")
        for run in runs:
            print(
                f"  - {run.get('timestamp')} | {run.get('status')} | "
                f"thread={run.get('thread_id', '-')} | summary={run.get('summary')}"
            )
    return 0


def cmd_schedule_uninstall(args: argparse.Namespace) -> int:
    platform_name = args.platform or sys.platform
    unit_dir = Path(args.unit_dir).expanduser() if args.unit_dir else default_unit_dir(platform_name)
    removed: list[str] = []

    if platform_name == "linux":
        if not args.no_enable and shutil.which("systemctl"):
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", f"{SYSTEMD_UNIT_NAME}.timer"],
                capture_output=True,
            )
        for name in (f"{SYSTEMD_UNIT_NAME}.timer", f"{SYSTEMD_UNIT_NAME}.service"):
            path = unit_dir / name
            if path.is_file():
                path.unlink()
                removed.append(str(path))
        if not args.no_enable and shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    elif platform_name == "darwin":
        plist_path = unit_dir / f"{LAUNCHD_LABEL}.plist"
        if not args.no_enable and plist_path.is_file() and shutil.which("launchctl"):
            subprocess.run(["launchctl", "unload", "-w", str(plist_path)], capture_output=True)
        if plist_path.is_file():
            plist_path.unlink()
            removed.append(str(plist_path))

    if args.purge:
        removed.extend(Store(state_root()).clear_files())
        cache_dir = cache_root()
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
            removed.append(str(cache_dir))

    print(json.dumps({"removed": removed, "purged": args.purge}, indent=2) if args.json else f"Removed: {removed or '(none)'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="choice_audit.py",
        description="Extract recent T3 user choices and automate a weekly high-effort audit thread.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # extract
    p_ext = sub.add_parser("extract", help="Extract recent user choices from T3 SQLite read-only.")
    p_ext.add_argument("--days", type=int, default=DEFAULT_DAYS, help="Rolling lookback window in days (default: 7).")
    p_ext.add_argument("--db", help="Path to T3 statev2.sqlite (defaults to ${T3CODE_HOME:-~/.t3}/userdata/statev2.sqlite).")
    p_ext.add_argument("--exclude-project", action="append", default=None, help="Exclude project by title, id, or path; merges with saved config unless --replace-excludes is set (repeatable).")
    p_ext.add_argument("--replace-excludes", action="store_true", help="Replace saved config exclusions instead of merging.")
    p_ext.add_argument("--format", choices=("markdown", "json"), default="markdown")
    p_ext.add_argument("--out", help="Write output to this file instead of stdout.")
    p_ext.add_argument("--max-user-chars", type=int, default=DEFAULT_MAX_USER_CHARS)
    p_ext.add_argument("--max-context-chars", type=int, default=DEFAULT_MAX_CONTEXT_CHARS)
    p_ext.set_defaults(func=cmd_extract)

    # run
    p_run = sub.add_parser("run", help="Extract digest and start a T3 thread on an explicit model + effort.")
    p_run.add_argument("--provider", help="T3 provider instance id (overrides saved config).")
    p_run.add_argument("--model", help="T3 model slug (overrides saved config).")
    p_run.add_argument("--option", action="append", default=None, help="Model option key=value, e.g. thought_level=high or effort=high (repeatable).")
    p_run.add_argument("--project", help="T3 project id or workspace path (overrides saved config).")
    p_run.add_argument("--days", type=int, default=None, help="Lookback window in days (default: config or 7).")
    p_run.add_argument("--exclude-project", action="append", default=None, help="Exclude project by title, id, or path; merges with saved config unless --replace-excludes is set (repeatable).")
    p_run.add_argument("--replace-excludes", action="store_true", help="Replace saved config exclusions instead of merging.")
    p_run.add_argument("--title", help="Explicit thread title.")
    p_run.add_argument("--title-prefix", help="Thread title prefix when --title is omitted.")
    p_run.add_argument("--db", help="Path to T3 statev2.sqlite.")
    p_run.add_argument("--t3-bin", help="Explicit path to the `t3` CLI.")
    p_run.add_argument("--max-user-chars", type=int, default=DEFAULT_MAX_USER_CHARS)
    p_run.add_argument("--max-context-chars", type=int, default=DEFAULT_MAX_CONTEXT_CHARS)
    p_run.add_argument("--allow-empty", action="store_true", help="Launch a thread even when zero user choices exist in the window.")
    p_run.add_argument("--wait", action="store_true", help="Pass --wait to `t3 thread start`.")
    p_run.add_argument("--dry-run", action="store_true", help="Write digest and print command/prompt without starting a thread.")
    p_run.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_run.set_defaults(func=cmd_run)

    # schedule
    p_sched = sub.add_parser("schedule", help="Install, inspect, or uninstall the weekly schedule.")
    sched_sub = p_sched.add_subparsers(dest="schedule_command", required=True)

    p_ins = sched_sub.add_parser("install", help="Save config and install/enable the weekly timer.")
    p_ins.add_argument("--provider", required=True, help="Explicit T3 provider instance id.")
    p_ins.add_argument("--model", required=True, help="Explicit T3 model slug.")
    p_ins.add_argument("--option", action="append", default=[], help="Model option key=value, e.g. thought_level=high (repeatable).")
    p_ins.add_argument("--project", required=True, help="T3 project id or workspace path.")
    p_ins.add_argument("--calendar", default=DEFAULT_CALENDAR, help=f"Schedule expression (default: {DEFAULT_CALENDAR!r}).")
    p_ins.add_argument("--days", type=int, default=DEFAULT_DAYS, help="Lookback window in days (default: 7).")
    p_ins.add_argument("--exclude-project", action="append", default=[], help="Project to exclude by title, id, or path (repeatable).")
    p_ins.add_argument("--title-prefix", default=DEFAULT_TITLE_PREFIX)
    p_ins.add_argument("--db", help="Optional custom path to T3 statev2.sqlite.")
    p_ins.add_argument("--t3-bin", help="Optional explicit path to the `t3` CLI.")
    p_ins.add_argument("--python-bin", help="Optional explicit Python executable for ExecStart.")
    p_ins.add_argument("--script-path", help="Optional explicit script path for ExecStart.")
    p_ins.add_argument("--unit-dir", help="Directory for systemd units or launchd plist.")
    p_ins.add_argument("--platform", choices=("linux", "darwin"), help="Override detected platform.")
    p_ins.add_argument("--no-enable", action="store_true", help="Write config and units without calling systemctl/launchctl.")
    p_ins.add_argument("--json", action="store_true")
    p_ins.set_defaults(func=cmd_schedule_install)

    p_stat = sched_sub.add_parser("status", help="Show saved config, timer status, and recent runs.")
    p_stat.add_argument("--unit-dir", help="Directory for systemd units or launchd plist.")
    p_stat.add_argument("--platform", choices=("linux", "darwin"))
    p_stat.add_argument("--json", action="store_true")
    p_stat.set_defaults(func=cmd_schedule_status)

    p_un = sched_sub.add_parser("uninstall", help="Disable and remove the weekly timer.")
    p_un.add_argument("--unit-dir", help="Directory for systemd units or launchd plist.")
    p_un.add_argument("--platform", choices=("linux", "darwin"))
    p_un.add_argument("--no-enable", action="store_true", help="Skip calling systemctl/launchctl.")
    p_un.add_argument("--purge", action="store_true", help="Also delete XDG state and cache directories.")
    p_un.add_argument("--json", action="store_true")
    p_un.set_defaults(func=cmd_schedule_uninstall)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Fail as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
