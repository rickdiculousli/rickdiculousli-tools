#!/usr/bin/env python3
"""Tell a long agent session its context, and when and how to compact.

`start` registers the session this command runs in (Claude Code, Codex or
Antigravity, named by the harness's session environment variable). In a T3
Code thread it attaches the session to the box's daemon, starting the daemon
when none runs: one detached process that watches every registered thread and
sends each nudge into it with `t3 thread send`. The daemon exits once no
tracked thread has taken a turn for IDLE_EXIT. `watch --once` serves a harness
that reports a background command's exit (Claude Code outside T3): it prints
the first nudge owed and exits. `compact` queues the compaction and resume
messages into the session's T3 thread. `check` prints the context now and changes
nothing, `status` shows the daemon and its sessions, and `stop` ends tracking.
The reader is silent, never wrong: a transcript it can't read measures nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

PLUGIN = "context-nudge"
SCRIPT = Path(__file__).resolve()
# The operator's policy on a 1M-token window, one nudge at each: at 250k compact
# if the earlier context is detached from the work ahead; at a milestone from
# 350k; at the next safe point from 450k. A known window of another size scales them.
DEFAULTS = {"nudge_from": 250_000, "compact_from": 350_000, "compact_soon": 450_000}
REFERENCE_WINDOW = 1_000_000
POLL = 15 * 60.0  # seconds between checks; a failed send is retried at the next one
SLICE = 30.0  # the daemon looks this often for a newly attached session and checks it at once
IDLE_EXIT = 6 * 3600  # the daemon exits once no tracked thread's transcript has changed this long
MAX_FAILED_SENDS = 3  # a session is dropped after this many failed sends in a row
KEEP = 7 * 86400  # session records unchanged this long are pruned at the next start
TAIL_FIRST, TAIL_MAX = 64 << 10, 16 << 20
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
COMPACTED = "compacted"


class Fail(Exception):
    """An error the user acts on; its text is the whole message."""


# --- where state lives -------------------------------------------------------

def state_root(env=None, home: Path | None = None, os_name: str = os.name) -> Path:
    """The plugin's XDG state dir; empty or relative overrides count as unset."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    pure = PureWindowsPath if os_name == "nt" else PurePosixPath
    xdg = env.get("XDG_STATE_HOME", "")
    if xdg and pure(xdg).is_absolute():
        return Path(xdg) / "rickdiculousli-tools" / PLUGIN
    if os_name == "nt":
        local = env.get("LOCALAPPDATA", "")
        base = Path(local) if local and pure(local).is_absolute() else home / "AppData" / "Local"
        return base / "rickdiculousli-tools" / PLUGIN / "state"
    return home / ".local" / "state" / "rickdiculousli-tools" / PLUGIN


def _lock(handle, blocking: bool) -> bool:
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
    """Session records `sessions/<key>.json`; `<key>.lock`, held by whichever
    process serves that session (the daemon, a `watch --once`, or a watcher
    from an earlier version still running); the daemon's `daemon.lock` and
    `daemon.json`; and the root `state.lock` that every short read-modify-write
    holds."""

    def __init__(self, root: Path):
        self.root = root
        self.dir = root / "sessions"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (root / "state.lock").touch(exist_ok=True)
        except OSError as error:
            raise Fail(f"context-nudge: can't write its state dir {root} ({error}); "
                       "every command must use the same writable XDG_STATE_HOME") from error

    @contextlib.contextmanager
    def locked(self):
        with open(self.root / "state.lock", "a+") as handle:
            _lock(handle, True)
            yield

    def path(self, key: str, suffix: str = ".json") -> Path:
        return self.dir / (key + suffix)

    def load(self, key: str) -> dict | None:
        try:
            data = json.loads(self.path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def save(self, key: str, record: dict) -> None:
        self._write(self.path(key), record)

    def save_file(self, name: str, data: dict) -> None:
        self._write(self.root / name, data)

    @staticmethod
    def _write(path: Path, record: dict) -> None:
        tmp = path.with_name(f".{path.name}.{os.getpid()}")
        tmp.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def update(self, key: str, **fields) -> dict | None:
        """Merge fields into a live record; None when it was removed."""
        with self.locked():
            record = self.load(key)
            if record is None:
                return None
            record.update(fields)
            self.save(key, record)
            return record

    @staticmethod
    def _try(path: Path):
        handle = open(path, "a+")
        if _lock(handle, False):
            return handle
        handle.close()
        return None

    def claim(self, key: str, **fields):
        """The watcher lock for key, held open, or None when a watcher holds it.
        Taken under state.lock so pruning can't remove it between open and lock,
        and fields (the holder's pid and mode) are written into a live record in
        the same transaction, so a held lock never pairs with a stale pid."""
        with self.locked():
            handle = self._try(self.path(key, ".lock"))
            if handle is not None and fields:
                record = self.load(key)
                if record is not None:
                    record.update(fields)
                    self.save(key, record)
            return handle

    def claim_daemon(self, pid: int, now: float):
        """The daemon lock, held open, or None when a daemon runs. Its pid is
        written in the same transaction, so a held lock always names its holder."""
        with self.locked():
            handle = self._try(self.root / "daemon.lock")
            if handle is not None:
                self.save_file("daemon.json", {"pid": pid, "started": now})
            return handle

    def daemon_pid(self) -> int | None:
        """The running daemon's pid, or None when none runs. Call under state.lock:
        the daemon releases its lock only while holding state.lock."""
        handle = self._try(self.root / "daemon.lock")
        if handle is not None:
            handle.close()
            return None
        try:
            return int(json.loads((self.root / "daemon.json").read_text(encoding="utf-8"))["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            return -1

    def records(self) -> dict:
        out = {}
        for path in sorted(self.dir.glob("*.json")):
            record = self.load(path.stem)
            if record is not None:
                out[path.stem] = record
        return out

    def live(self) -> dict:
        """The enabled sessions the daemon serves: those in a T3 thread."""
        return {key: r for key, r in self.records().items() if r.get("enabled") and r.get("t3_thread")}

    def watching(self, key: str) -> bool:
        handle = self.claim(key)
        if handle is None:
            return True
        handle.close()
        return False

    def prune(self, now: float, keep_key: str = "") -> None:
        """Remove records unchanged for KEEP whose watcher is gone."""
        with self.locked():
            for path in self.dir.glob("*.json"):
                key = path.stem
                try:
                    old = now - path.stat().st_mtime > KEEP
                except OSError:
                    continue
                if not old or key == keep_key:
                    continue
                with open(self.path(key, ".lock"), "a+") as handle:
                    if not _lock(handle, False):
                        continue
                    for suffix in (".json", ".log"):
                        with contextlib.suppress(OSError):
                            self.path(key, suffix).unlink()
                with contextlib.suppress(OSError):
                    self.path(key, ".lock").unlink()


def session_key(harness: str, session: str) -> str:
    return hashlib.sha256(f"{harness}:{session}".encode()).hexdigest()[:32]


# --- finding the session's transcript ----------------------------------------

def _newest(paths) -> Path | None:
    best, at = None, 0.0
    for path in paths:
        try:
            st = path.stat()
        except OSError:
            continue
        if path.is_file() and (best is None or st.st_mtime > at):
            best, at = path, st.st_mtime
    return best


def _home(env) -> Path:
    return Path(env["HOME"]) if env.get("HOME") else Path.home()


def claude_transcript(env, session: str) -> Path | None:
    base = Path(env["CLAUDE_CONFIG_DIR"]) if env.get("CLAUDE_CONFIG_DIR") else _home(env) / ".claude"
    return _newest((base / "projects").glob(f"*/{session}.jsonl"))


def codex_transcript(env, session: str) -> Path | None:
    base = Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else _home(env) / ".codex"
    return _newest((base / "sessions").glob(f"*/*/*/rollout-*-{session}.jsonl"))


def agy_transcript(env, session: str) -> Path | None:
    sub = Path("brain", session, ".system_generated", "logs", "transcript.jsonl")
    if env.get("ANTIGRAVITY_APP_DATA_DIR"):
        return _newest([Path(env["ANTIGRAVITY_APP_DATA_DIR"]) / sub])
    if env.get("GEMINI_HOME"):
        g = Path(env["GEMINI_HOME"])
        return _newest([g / "antigravity-acp" / sub, g / "antigravity-cli" / sub, g / sub])
    home = _home(env)
    paths = [home / ".gemini" / "antigravity-cli" / sub, home / ".gemini" / "antigravity" / sub]
    paths += (home / ".t3" / "userdata" / "providers" / "antigravity").glob(f"*/antigravity-acp/{sub.as_posix()}")
    return _newest(paths)


HARNESSES = {
    "claude": ("CLAUDE_CODE_SESSION_ID", claude_transcript),
    "codex": ("CODEX_THREAD_ID", codex_transcript),
    "antigravity": ("ANTIGRAVITY_CONVERSATION_ID", agy_transcript),
}


def find_session(env, harness: str | None = None, transcript: str | None = None):
    """(harness, session id, transcript) for the session this command runs in,
    the newest transcript when several harnesses name one; None for none."""
    if transcript:
        path = Path(transcript).expanduser().resolve()
        if not path.is_file():
            raise Fail(f"context-nudge: no transcript at {path}")
        if harness is None:
            text = path.as_posix()
            harness = ("codex" if path.name.startswith("rollout-") else
                       "antigravity" if path.name == "transcript.jsonl" else "claude")
            if "/.claude" in text:
                harness = "claude"
        return harness, path.stem if harness != "antigravity" else path.parents[2].name, path
    found = []
    for name, (var, locate) in HARNESSES.items():
        if harness not in (None, name):
            continue
        session = env.get(var, "")
        if SESSION_ID.match(session):
            path = locate(env, session)
            if path is not None:
                found.append((path.stat().st_mtime, name, session, path))
    if not found:
        return None
    _, name, session, path = max(found)
    return name, session, path


# --- reading the context -----------------------------------------------------

def tail_lines(path: Path, window: int):
    """The complete lines in the last `window` bytes, newest first, and whether
    the window reached the file's start."""
    with open(path, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - window)
        handle.seek(start)
        data = handle.read()
    if start:
        data = data.split(b"\n", 1)[1] if b"\n" in data else b""
    return reversed(data.splitlines()), start == 0


def _records(lines):
    for line in lines:
        if b'"type"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def scan_claude(lines):
    """The newest main-thread assistant message's input, or COMPACTED when a
    compaction is newer; None when the lines hold neither."""
    for r in _records(lines):
        if r.get("isSidechain"):
            continue
        if r.get("type") == "system" and r.get("subtype") == "compact_boundary":
            return COMPACTED
        message = r.get("message")
        if r.get("type") == "assistant" and isinstance(message, dict) and isinstance(message.get("usage"), dict):
            u = message["usage"]
            total = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            if total > 0:
                return total, None
    return None


def scan_codex(lines):
    """The newest token_count's last request input (cached included) and the
    model's window, or COMPACTED when a compaction is newer."""
    for r in _records(lines):
        if r.get("type") == COMPACTED:
            return COMPACTED
        payload = r.get("payload")
        if r.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") == "token_count":
            info = payload.get("info") or {}
            tokens = (info.get("last_token_usage") or {}).get("input_tokens") or 0
            if tokens > 0:
                return tokens, info.get("model_context_window") or None
    return None


def scan_agy(lines):
    """The newest PLANNER_RESPONSE's input (uncached plus cached), or COMPACTED
    when a checkpoint or compaction step is newer."""
    for r in _records(lines):
        kind = str(r.get("type", ""))
        if kind == "CHECKPOINT" or "COMPACT" in kind.upper():
            return COMPACTED
        if kind == "PLANNER_RESPONSE":
            tokens = (r.get("input_tokens") or 0) + (r.get("cache_read_tokens") or 0)
            if tokens > 0:
                return tokens, None
    return None


SCANS = {"claude": scan_claude, "codex": scan_codex, "antigravity": scan_agy}


def measure(harness: str, path: Path):
    """(tokens, window or None), COMPACTED, or None, from the transcript's tail
    in widening windows; never the whole of a long transcript."""
    window = TAIL_FIRST
    while True:
        try:
            lines, whole = tail_lines(path, window)
        except OSError:
            return None
        found = SCANS[harness](lines)
        if found is not None or whole or window >= TAIL_MAX:
            return found
        window *= 4


# --- what the session is told ------------------------------------------------

def thresholds(record: dict, window: int | None) -> dict:
    window = record.get("window") or window
    scale = window / REFERENCE_WINDOW if window else 1.0
    out = {k: int(v * scale) for k, v in DEFAULTS.items()}
    out.update({k: v for k, v in (record.get("overrides") or {}).items() if k in DEFAULTS and v is not None})
    return out


def level_of(c: dict, tokens: int) -> int:
    """The highest nudge at or below tokens; 0 below nudge_from or with it 0."""
    if c["nudge_from"] <= 0 or tokens < c["nudge_from"]:
        return 0
    level = c["nudge_from"]
    for t in (c["compact_from"], c["compact_soon"]):
        if c["nudge_from"] <= t <= tokens:
            level = max(level, t)
    return level


def k(tokens: int) -> str:
    return f"{tokens // 1000}k"


def how_to_compact(record: dict) -> str:
    sf = record.get("state_file") or "your state file"
    return f"To compact: update {sf}, then run `python3 \"{SCRIPT}\" compact`."


def compact_messages(record: dict, keep: str = "") -> list[str]:
    """What the session's harness needs to compact and then carry on."""
    sf = record.get("state_file")
    resume = f"Read {sf} and continue from its Next." if sf else "Continue the work in hand."
    harness = record.get("harness")
    if harness == "antigravity":
        return [" ".join(x for x in ("/compact", keep, f"Then: {resume}") if x)]
    if harness == "codex":
        return ["/compact", resume]
    return [f"/compact {keep}".rstrip(), resume]


def advice(c: dict, level: int, record: dict) -> str:
    if level <= 0:
        return f"Next: {k(c['nudge_from'])}." if c["nudge_from"] > 0 else ""
    if c["compact_soon"] > 0 and level >= c["compact_soon"]:
        return "Best to compact at next safe point. " + how_to_compact(record)
    if c["compact_from"] > 0 and level >= c["compact_from"]:
        return "Best to compact at next milestone, not mid-investigation. " + how_to_compact(record)
    ahead = [t for t in (c["compact_from"], c["compact_soon"]) if t > level]
    again = f" Next: {k(min(ahead))}." if ahead else ""
    return f"Worth compacting only if earlier context is detached from the work ahead.{again} " + how_to_compact(record)


def owed(record: dict, reading, say_compaction: bool = True) -> tuple[str, dict | None]:
    """The line the session is owed for a reading and the fields to record,
    (line, None) when nothing changes. A level above the last heard is a nudge.
    A level below it on fewer tokens is a compaction, after which the levels are
    said again; its line is only for `check`, since the watcher would deliver it
    late and the session's own resume message already names the state file.
    Below it on as many tokens or more is a changed setting, recorded silently."""
    if reading is None or reading == COMPACTED:
        return "", None
    tokens, window = reading
    c = thresholds(record, window)
    last_level, last_tokens = record.get("level", 0), record.get("tokens", 0)
    level = level_of(c, tokens)
    if (level == 0 and last_level == 0) or (level, tokens) == (last_level, last_tokens):
        return "", None
    new = {"level": level, "tokens": tokens}
    if level > last_level:
        known = record.get("window") or window
        size = f"{k(tokens)}/{k(known)}" if known else k(tokens)
        return f"context-nudge: context {size}. {advice(c, level, record)}".strip(), new
    if level < last_level and tokens < last_tokens and say_compaction:
        sf = record.get("state_file") or "your state file"
        return f"context-nudge: compacted ({k(last_tokens)} -> {k(tokens)}). To resume: read {sf}.", new
    return "", new


def framed(line: str, record: dict) -> str:
    """A nudge as sent into a thread, where it arrives as a turn of its own."""
    return f"{line}\n\n(Automated, from this box's context-nudge daemon.)"


# --- delivering --------------------------------------------------------------

def send_t3(thread: str, message: str) -> bool:
    t3 = shutil.which("t3")
    if not t3:
        print("context-nudge: t3 is not on PATH", file=sys.stderr)
        return False
    try:
        result = subprocess.run([t3, "thread", "send", thread, "-"], input=message, text=True,
                                capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"context-nudge: t3 thread send failed: {error}", file=sys.stderr)
        return False
    if result.returncode:
        print(f"context-nudge: t3 thread send exited {result.returncode}: {result.stderr.strip()}", file=sys.stderr)
    return result.returncode == 0


def thread_gone(thread: str) -> bool:
    """The T3 thread is archived, settled or deleted. A t3 that can't answer
    (its server down) is not evidence the thread is gone."""
    t3 = shutil.which("t3")
    if not t3:
        return False
    try:
        result = subprocess.run([t3, "thread", "show", "--json", "--messages", "0", thread],
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode:
        return "no longer available" in result.stdout + result.stderr
    try:
        info = json.loads(result.stdout).get("thread") or {}
    except (ValueError, AttributeError):
        return False
    return bool(info.get("archived") or info.get("settled"))


def watch_once(store: Store, key: str, poll: float = POLL, clock=time.time, sleep=time.sleep) -> int:
    """Print the first nudge owed to a session outside T3 and exit."""
    handle = store.claim(key, watcher_pid=os.getpid(), watcher_mode="once")
    if handle is None:
        print("context-nudge: a watcher already runs for this session")
        return 0
    with handle:
        if store.load(key) is None:
            raise Fail("context-nudge: this session isn't tracked; run start first")
        seen, changed = None, clock()
        while True:
            record = store.load(key)
            if record is None or not record.get("enabled"):
                return 0
            path, now = Path(record["transcript"]), clock()
            sig = _signature(path)
            if sig is not None and sig != seen:
                seen, changed = sig, now
                line, new = owed(record, measure(record["harness"], path), say_compaction=False)
                if new is not None:
                    if line:
                        print(line, flush=True)
                    store.update(key, **new)
                    if line:
                        return 0
            elif now - changed > IDLE_EXIT:
                return 0
            sleep(poll)


def _signature(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def last_active(records: dict) -> float | None:
    """When a tracked thread last took a turn: its transcript's newest write, or
    its registration when later. None with no tracked thread."""
    times = []
    for record in records.values():
        try:
            mtime = Path(record["transcript"]).stat().st_mtime
        except (OSError, KeyError, TypeError):
            mtime = 0.0
        times.append(max(mtime, record.get("started") or 0.0))
    return max(times) if times else None


class Daemon:
    """The box's one watcher of T3 threads. It serves each live session whose
    `<key>.lock` it can take, so a watcher of an earlier version keeps its
    session until it exits, and then the daemon picks the session up."""

    def __init__(self, store: Store, clock=time.time):
        self.store, self.clock = store, clock
        self.held: dict = {}  # key -> the session's lock handle
        self.seen: dict = {}  # key -> transcript signature last measured
        self.failed: dict = {}  # key -> sends failed in a row

    def drop(self, key: str, why: str = "") -> None:
        if why:
            self.store.update(key, enabled=False, ended=why)
            print(f"context-nudge: dropped session {key[:8]}: {why}", flush=True)
        handle = self.held.pop(key, None)
        if handle is not None:
            handle.close()
        self.seen.pop(key, None)
        self.failed.pop(key, None)

    def take(self, key: str) -> bool:
        if key in self.held:
            return True
        handle = self.store.claim(key, watcher_pid=None, watcher_mode="daemon")
        if handle is None:
            return False
        self.held[key] = handle
        return True

    def tick(self, key: str, record: dict) -> None:
        thread = record["t3_thread"]
        if thread_gone(thread):
            self.drop(key, f"T3 thread {thread} is archived, settled or deleted")
            return
        path = Path(record["transcript"])
        sig = _signature(path)
        if sig is None or (sig == self.seen.get(key) and not self.failed.get(key)):
            self.seen.setdefault(key, sig)
            return
        self.seen[key] = sig
        line, new = owed(record, measure(record["harness"], path), say_compaction=False)
        if new is None:
            return
        if line:
            if not send_t3(thread, framed(line, record)):
                self.failed[key] = self.failed.get(key, 0) + 1
                if self.failed[key] >= MAX_FAILED_SENDS:
                    self.drop(key, f"{self.failed[key]} sends failed in a row")
                return
            self.failed.pop(key, None)
        self.store.update(key, **new)

    def run(self, poll: float = POLL, slice_: float = SLICE, sleep=time.sleep) -> int:
        lock = self.store.claim_daemon(os.getpid(), self.clock())
        if lock is None:
            print("context-nudge: a daemon already runs on this box")
            return 0
        with contextlib.suppress(OSError, ValueError):
            os.ftruncate(sys.stdout.fileno(), 0)
        print(f"context-nudge: daemon {os.getpid()} started", flush=True)
        next_full = 0.0
        try:
            while True:
                now = self.clock()
                live = self.store.live()
                for key in [k for k in self.held if k not in live]:
                    self.drop(key)
                full = now >= next_full
                for key, record in live.items():
                    if (full or key not in self.seen) and self.take(key):
                        self.tick(key, record)
                if full:
                    next_full = now + poll
                with self.store.locked():
                    last = last_active(self.store.live())
                    if last is None or self.clock() - last > IDLE_EXIT:
                        why = "no tracked thread" if last is None else "no tracked thread took a turn in the idle limit"
                        print(f"context-nudge: {why}; exiting", flush=True)
                        for key in list(self.held):
                            self.drop(key)
                        lock.close()
                        return 0
                sleep(slice_)
        finally:
            for key in list(self.held):
                self.drop(key)
            lock.close()


LAUNCHD_LABEL = "com.rickdiculousli-tools.context-nudge.daemon"


def daemon_env(env=None) -> dict:
    """What the daemon and the t3 CLI it runs need from this session's
    environment; a systemd or launchd job inherits none of it."""
    env = os.environ if env is None else env
    return {k: v for k, v in env.items() if k != "T3CODE_THREAD_ID" and
            (k in ("PATH", "HOME", "LANG", "LC_ALL") or k.startswith(("XDG_", "T3CODE_")))}


def _run(cmd: list) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def launch_systemd(store: Store, env: dict) -> bool:
    """A transient user unit, outside the cgroup of the session that starts it:
    T3 Code runs each session in a scope and stopping that scope kills every
    process in it, detached or not."""
    log = store.root / "daemon.log"
    return _run(["systemd-run", "--user", "--quiet", "--collect", f"--unit=context-nudge-daemon-{os.getpid()}",
                 "--description=context-nudge daemon",
                 "-p", f"StandardOutput=append:{log}", "-p", f"StandardError=append:{log}",
                 *(f"--setenv={k}={v}" for k, v in env.items()), sys.executable, str(SCRIPT), "daemon"])


def launch_launchd(store: Store, env: dict) -> bool:
    """A launchd job, outside the process tree of the app that starts it.
    KeepAlive is off so the daemon's own idle exit stands; the job is reloaded
    on each launch so it always runs the script that launched it."""
    import plistlib
    log = str(store.root / "daemon.log")
    plist = store.root / "daemon.plist"
    plist.write_bytes(plistlib.dumps({
        "Label": LAUNCHD_LABEL, "ProgramArguments": [sys.executable, str(SCRIPT), "daemon"],
        "EnvironmentVariables": env, "RunAtLoad": True, "KeepAlive": False, "ProcessType": "Background",
        "StandardOutPath": log, "StandardErrorPath": log}))
    uid = os.getuid()
    for domain in (f"gui/{uid}", f"user/{uid}"):
        _run(["launchctl", "bootout", f"{domain}/{LAUNCHD_LABEL}"])
        for _ in range(3):
            if _run(["launchctl", "bootstrap", domain, str(plist)]):
                return True
            time.sleep(0.5)
    return False


def _daemon_up(store: Store, seconds: float = 5.0) -> int | None:
    found = []

    def up():
        with store.locked():
            pid = store.daemon_pid()
        if pid:
            found.append(pid)
        return bool(pid)
    return found[-1] if _until(up, seconds) else None


def spawn_daemon(store: Store) -> int:
    """Start the daemon where the session that starts it can't take it down:
    a systemd user unit on Linux, a launchd job on macOS; a detached child
    where neither is available."""
    env = daemon_env()
    launchers = []
    if sys.platform.startswith("linux") and shutil.which("systemd-run"):
        launchers.append(launch_systemd)
    if sys.platform == "darwin" and shutil.which("launchctl"):
        launchers.append(launch_launchd)
    for launch in launchers:
        if launch(store, env):
            pid = _daemon_up(store)
            if pid:
                return pid
    log = open(store.root / "daemon.log", "a", encoding="utf-8")
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT, "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with log:
        child = subprocess.Popen([sys.executable, str(SCRIPT), "daemon"], **kwargs)
    return child.pid


# --- commands ----------------------------------------------------------------

def resolve(args, env) -> tuple[str, str, Path]:
    found = find_session(env, args.harness, args.transcript)
    if found is None:
        raise Fail("context-nudge: no session to measure. Claude Code names its session in CLAUDE_CODE_SESSION_ID, "
                   "Codex in CODEX_THREAD_ID, Antigravity in ANTIGRAVITY_CONVERSATION_ID; pass --transcript <path> "
                   "when yours sets none of them.")
    return found


def _pid(pid: int) -> str:
    return str(pid) if pid > 0 else "pid unknown"


def cmd_start(args, store: Store, env) -> int:
    harness, session, path = resolve(args, env)
    key = session_key(harness, session)
    thread = env.get("T3CODE_THREAD_ID", "") if args.deliver in ("auto", "t3") else ""
    if args.deliver == "t3" and not (thread and shutil.which("t3")):
        raise Fail("context-nudge: --deliver t3 needs T3CODE_THREAD_ID and the t3 CLI on PATH")
    t3 = bool(thread and shutil.which("t3"))
    overrides = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    reading = measure(harness, path)
    with store.locked():
        record = store.load(key) or {"level": 0, "tokens": 0}
        record.pop("ended", None)
        record.update({"harness": harness, "session": session, "transcript": str(path), "enabled": True,
                       "state_file": args.state_file or record.get("state_file"),
                       "window": args.window or record.get("window"),
                       "overrides": {**(record.get("overrides") or {}), **overrides},
                       "t3_thread": thread if t3 else None, "started": time.time()})
        c = thresholds(record, reading[1] if isinstance(reading, tuple) else None)
        if isinstance(reading, tuple):
            # start tells the session its context now, so the watcher's first
            # check owes it nothing until the next level.
            record.update(level=level_of(c, reading[0]), tokens=reading[0])
        store.save(key, record)
        # Read under the same lock the daemon holds to decide to exit, so a
        # daemon either sees this session or has already let go of its lock.
        daemon = store.daemon_pid()
    store.prune(time.time(), keep_key=key)
    now = f"context {k(reading[0])}" if isinstance(reading, tuple) else "no context read yet"
    print(f"Tracking {harness} session {session[:8]} ({now}): a nudge at {k(c['nudge_from'])}; "
          f"compact at a milestone from {k(c['compact_from'])}, at the next safe point from {k(c['compact_soon'])}.")
    if record.get("level"):
        print(f"Now: {advice(c, record['level'], record)}")
    if not record.get("state_file"):
        print("No state file named: pass --state-file <path> so the nudges name it.")
    if t3:
        if daemon is None:
            daemon = spawn_daemon(store)
            print(f"Started this box's context-nudge daemon ({daemon}).", end=" ")
        else:
            print(f"Attached to this box's context-nudge daemon ({_pid(daemon)}).", end=" ")
        print(f"It sends each nudge into T3 thread {thread} as its next turn, and exits once no tracked "
              f"thread has taken a turn for {IDLE_EXIT // 3600} hours; run start again after that.")
    elif harness == "claude":
        print(f"Start the watcher as a background command (Bash run_in_background): python3 \"{SCRIPT}\" watch --once. "
              "It exits with the first nudge owed; act on it, then start it again.")
    else:
        print(f"No channel into this thread: run python3 \"{SCRIPT}\" check at each milestone.")
    print(f"Stop with: python3 \"{SCRIPT}\" stop")
    return 0


def tracked(args, store: Store, env) -> tuple[str, dict]:
    harness, session, _ = resolve(args, env)
    key = session_key(harness, session)
    record = store.load(key)
    if record is None or not record.get("enabled"):
        raise Fail("context-nudge: this session isn't tracked; run start first")
    return key, record


def cmd_watch(args, store: Store, env) -> int:
    if not args.once:
        # An earlier version's start spawns `watch --key <key>` for a T3 thread;
        # the daemon now serves those.
        return Daemon(store).run()
    return watch_once(store, args.key or tracked(args, store, env)[0])


def cmd_daemon(args, store: Store, env) -> int:
    return Daemon(store).run()


def cmd_check(args, store: Store, env) -> int:
    harness, session, path = resolve(args, env)
    key = session_key(harness, session)
    record = store.load(key) or {"harness": harness, "session": session, "level": 0, "tokens": 0,
                                 "t3_thread": env.get("T3CODE_THREAD_ID") or None}
    reading = measure(harness, path)
    if not isinstance(reading, tuple):
        what = "compacted, no model call since" if reading == COMPACTED else "no context recorded yet"
        result = {"harness": harness, "session": session, "tokens": None, "advice": "", "note": what}
    else:
        tokens, window = reading
        c = thresholds(record, window)
        line, _ = owed(record, reading)
        compaction = line if " compacted (" in line else ""
        result = {"harness": harness, "session": session, "tokens": tokens,
                  "window": record.get("window") or window, "advice": advice(c, level_of(c, tokens), record),
                  "compacted": compaction or None}
    result["tracked"] = bool(record.get("enabled"))
    result["watcher"] = store.watching(key) if result["tracked"] else False
    if args.json:
        print(json.dumps(result))
        return 0
    if result["tokens"] is None:
        print(f"context: {result['note']} ({harness} session {session[:8]})")
        return 0
    size = k(result["tokens"]) + (f" of {k(result['window'])}" if result["window"] else "")
    state = ("watcher running" if result["watcher"] else "tracked, no watcher running") if result["tracked"] else "not tracked"
    if result["compacted"]:
        print(result["compacted"])
    print(f"context {size} ({harness} session {session[:8]}, {state}): {result['advice']}".rstrip(": "))
    return 0


def cmd_compact(args, store: Store, env) -> int:
    harness, session, _ = resolve(args, env)
    record = store.load(session_key(harness, session)) or {
        "harness": harness, "t3_thread": env.get("T3CODE_THREAD_ID") if shutil.which("t3") else None}
    messages = compact_messages(record, args.keep or "")
    if args.pause:
        messages = messages[:1]
    thread = record.get("t3_thread")
    if not thread:
        print("No thread to send into; ask the operator to send, in order:")
        for message in messages:
            print(f"  {message}")
        return 0
    for message in messages:
        if not send_t3(thread, message):
            raise Fail(f"context-nudge: couldn't queue {message!r} into T3 thread {thread}")
    what = "the compaction" if args.pause else "the compaction and the resume message"
    print(f"Queued {what} into T3 thread {thread}; they run after this turn.")
    return 0


def _until(done, seconds: float = 5.0) -> bool:
    deadline = time.time() + seconds
    while not done() and time.time() < deadline:
        time.sleep(0.2)
    return done()


def cmd_stop(args, store: Store, env) -> int:
    keys = None if args.all else [tracked(args, store, env)[0]]
    with store.locked():
        records = store.records()
        keys = [key for key, r in records.items() if r.get("enabled")] if keys is None else keys
        for key in keys:
            records[key]["enabled"] = False
            store.save(key, records[key])
        remaining = any(r.get("enabled") and r.get("t3_thread") for r in records.values())
        daemon = store.daemon_pid()
        if not remaining and daemon and daemon > 0:
            # Under state.lock, so no start can attach to the daemon between
            # this check and the signal.
            with contextlib.suppress(OSError):
                os.kill(daemon, signal.SIGTERM)
    for key in keys:
        record = records.get(key) or {}
        # A `watch --once` or an earlier version's watcher records its pid and
        # holds the session's lock; the daemon records none.
        if record.get("watcher_pid") and record.get("watcher_mode") != "daemon" and store.watching(key):
            with contextlib.suppress(OSError):
                os.kill(record["watcher_pid"], signal.SIGTERM)
    def daemon_gone():
        with store.locked():
            return store.daemon_pid() is None
    what = "Stopped tracking this session." if not args.all else f"Stopped tracking {len(keys)} sessions."
    if not remaining and daemon:
        what += " The daemon had no other session and stopped." if _until(daemon_gone) else " The daemon hasn't exited yet."
    print(what)
    return 0


def cmd_status(args, store: Store, env) -> int:
    with store.locked():
        daemon = store.daemon_pid()
        live = store.live()
    last = last_active(live)
    if daemon:
        left = max(0, int(IDLE_EXIT - (time.time() - last))) if last else 0
        print(f"Daemon ({_pid(daemon)}) runs; it exits in {left // 3600}h{left % 3600 // 60:02d}m "
              "unless a tracked thread takes a turn.")
    else:
        print("No daemon runs on this box.")
    for key, r in live.items():
        served = (r.get("watcher_mode") if store.watching(key) else
                  "waiting for the daemon's next check" if daemon else "no daemon; run start in that thread")
        print(f"  {r.get('harness')} {str(r.get('session'))[:8]}  thread {r['t3_thread']}  "
              f"last heard {k(r.get('tokens') or 0)}  state file {r.get('state_file') or '-'}  ({served})")
    if not live:
        print("No T3 thread is tracked.")
    return 0


def main(argv=None, env=None) -> int:
    env = dict(os.environ) if env is None else env
    parser = argparse.ArgumentParser(prog="context_nudge.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "watch", "check", "compact", "stop", "status", "daemon"):
        p = sub.add_parser(name)
        p.add_argument("--harness", choices=tuple(HARNESSES))
        p.add_argument("--transcript", help="the session's transcript, when its harness names no session")
        if name == "start":
            p.add_argument("--state-file", help="the file the session keeps its plan in; named in every nudge")
            p.add_argument("--window", type=int, help="the context window in tokens, when the transcript doesn't say")
            p.add_argument("--deliver", choices=("auto", "t3", "stdout"), default="auto")
            for t in DEFAULTS:
                p.add_argument(f"--{t.replace('_', '-')}", dest=t, type=int)
        if name == "watch":
            p.add_argument("--once", action="store_true", help="print the first nudge owed and exit")
            p.add_argument("--key", help=argparse.SUPPRESS)
        if name == "check":
            p.add_argument("--json", action="store_true")
        if name == "compact":
            p.add_argument("--keep", help="what the compaction should keep, beyond the state file")
            p.add_argument("--pause", action="store_true", help="queue the compaction alone, without the resume message")
        if name == "stop":
            p.add_argument("--all", action="store_true", help="stop tracking every session on this box, and the daemon")
    args = parser.parse_args(argv)
    try:
        store = Store(state_root(env))
        return {"start": cmd_start, "watch": cmd_watch, "check": cmd_check, "compact": cmd_compact, "stop": cmd_stop,
                "status": cmd_status, "daemon": cmd_daemon}[args.command](args, store, env)
    except Fail as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
