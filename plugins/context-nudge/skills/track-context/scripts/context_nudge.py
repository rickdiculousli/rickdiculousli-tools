#!/usr/bin/env python3
"""Tell a long agent session its context, and when and how to compact.

`start` registers the session this command runs in (Claude Code, Codex or
Antigravity, named by the harness's session environment variable) and, in a
T3 Code thread, starts a detached watcher that sends each nudge into the
thread with `t3 thread send`. `watch --once` is the same watcher for a harness
that reports a background command's exit (Claude Code): it prints the first
nudge owed and exits. `check` prints the context now and changes nothing.
`stop` ends tracking. The reader is silent, never wrong: a transcript it can't
read measures nothing.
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
# 350k; at the next safe point from 400k. A known window of another size scales them.
DEFAULTS = {"nudge_from": 250_000, "compact_from": 350_000, "compact_soon": 400_000}
REFERENCE_WINDOW = 1_000_000
POLL = 15 * 60.0  # seconds between checks; a failed send is retried at the next one
IDLE_EXIT = 6 * 3600  # a watcher exits after its transcript is unchanged this long
MAX_FAILED_SENDS = 3  # a watcher exits after this many failed sends in a row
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
    """Session records `sessions/<key>.json`, each watcher's `<key>.lock`, and
    the root `state.lock` that every short read-modify-write holds."""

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
        path = self.path(key)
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

    def claim(self, key: str):
        """The watcher lock for key, held open, or None when a watcher holds it.
        Taken under state.lock so pruning can't remove it between open and lock."""
        with self.locked():
            handle = open(self.path(key, ".lock"), "a+")
            if _lock(handle, False):
                return handle
            handle.close()
            return None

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
    first = (f"To compact: first update {sf} (the plan, the order, what's in flight, what's next, "
             "open questions, lessons), kept where it outlives the session: the repo's gitignored "
             "scratch dir, never a temp dir or a commit.")
    harness, thread = record["harness"], record.get("t3_thread")
    resume = f"Resume: read {sf} and carry on from its Next."
    if harness == "antigravity":
        msgs = f"`/compact <what to keep, naming {sf}>. Read {sf} and carry on from its Next.` (one message: it compacts and continues)"
    elif harness == "codex":
        msgs = f"`/compact`, then `{resume}`"
    else:
        msgs = f"`/compact <what to keep, naming {sf}>`, then `{resume}`"
    if thread:
        how = f"Then queue into your own thread with T3 Code's t3_thread_send (threadId {thread}, mode queue), in one step: {msgs}."
    else:
        how = f"Then ask the operator to send {msgs}."
    return (f"{first} {how} Only when the operator asked you to pause, queue the compaction alone and say you "
            "wait for their word. Leave your effort as it is until the compaction has run.")


def advice(c: dict, level: int, record: dict) -> str:
    if level <= 0:
        return f"Nothing to do before {k(c['nudge_from'])}." if c["nudge_from"] > 0 else ""
    if c["compact_soon"] > 0 and level >= c["compact_soon"]:
        return "Compact at the next safe point. " + how_to_compact(record)
    if c["compact_from"] > 0 and level >= c["compact_from"]:
        return ("Compact at your next milestone, never while exploring or investigating; if the work in hand "
                "is about to finish, finish it first. " + how_to_compact(record))
    ahead = [t for t in (c["compact_from"], c["compact_soon"]) if t > level]
    again = f" You'll hear again at {k(min(ahead))}." if ahead else ""
    return ("Compact now only if the earlier context is completely detached from the work at hand and the work "
            f"after it; otherwise carry on.{again} " + how_to_compact(record))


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
        size = f"{k(tokens)} of a {k(known)} window" if known else k(tokens)
        return f"context-nudge: this session's context is {size}. {advice(c, level, record)}".strip(), new
    if level < last_level and tokens < last_tokens and say_compaction:
        sf = record.get("state_file") or "your state file"
        return (f"context-nudge: this session compacted ({k(last_tokens)} -> {k(tokens)}); read {sf} before going on, "
                "and set your effort for the work ahead where your harness lets a session set its own "
                "(T3 Code's t3_thread_configure): high to design, medium to run settled work."), new
    return "", new


def framed(line: str, record: dict) -> str:
    """A nudge as sent into a thread, where it arrives as a turn of its own."""
    return (f"{line}\n\n(An automated message from the context watcher this thread started, not from the operator. "
            f"Stop it with `python3 \"{SCRIPT}\" stop`.)")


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


def watch(store: Store, key: str, once: bool, poll: float = POLL, clock=time.time, sleep=time.sleep) -> int:
    handle = store.claim(key)
    if handle is None:
        print("context-nudge: a watcher already runs for this session")
        return 0
    with handle:
        record = store.load(key)
        if record is None:
            raise Fail("context-nudge: this session isn't tracked; run start first")
        store.update(key, watcher_pid=os.getpid(), watcher_mode="once" if once else "t3")
        path = Path(record["transcript"])
        seen, changed, failed = None, clock(), 0
        while True:
            record = store.load(key)
            if record is None or not record.get("enabled"):
                return 0
            if not once and thread_gone(record["t3_thread"]):
                print(f"context-nudge: T3 thread {record['t3_thread']} is archived, settled or deleted; exiting")
                return 0
            now = clock()
            try:
                st = path.stat()
                sig = (st.st_size, st.st_mtime_ns)
            except OSError:
                sig = None
            if sig is not None and (sig != seen or failed):
                if sig != seen:
                    changed = now
                seen = sig
                line, new = owed(record, measure(record["harness"], path), say_compaction=False)
                if new is not None:
                    if line:
                        if once:
                            print(line, flush=True)
                            delivered = True
                        else:
                            delivered = send_t3(record["t3_thread"], framed(line, record))
                        if not delivered:
                            failed += 1
                            if failed >= MAX_FAILED_SENDS:
                                print(f"context-nudge: {failed} sends failed in a row; exiting")
                                return 1
                            sleep(poll)
                            continue
                        failed = 0
                    store.update(key, **new)
                    if line and once:
                        return 0
            elif now - changed > IDLE_EXIT:
                return 0
            sleep(poll)


def spawn_watcher(store: Store, key: str) -> int:
    log = open(store.path(key, ".log"), "w", encoding="utf-8")
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT, "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with log:
        child = subprocess.Popen([sys.executable, str(SCRIPT), "watch", "--key", key], **kwargs)
    return child.pid


# --- commands ----------------------------------------------------------------

def resolve(args, env) -> tuple[str, str, Path]:
    found = find_session(env, args.harness, args.transcript)
    if found is None:
        raise Fail("context-nudge: no session to measure. Claude Code names its session in CLAUDE_CODE_SESSION_ID, "
                   "Codex in CODEX_THREAD_ID, Antigravity in ANTIGRAVITY_CONVERSATION_ID; pass --transcript <path> "
                   "when yours sets none of them.")
    return found


def cmd_start(args, store: Store, env) -> int:
    harness, session, path = resolve(args, env)
    key = session_key(harness, session)
    thread = env.get("T3CODE_THREAD_ID", "") if args.deliver in ("auto", "t3") else ""
    if args.deliver == "t3" and not (thread and shutil.which("t3")):
        raise Fail("context-nudge: --deliver t3 needs T3CODE_THREAD_ID and the t3 CLI on PATH")
    t3 = bool(thread and shutil.which("t3"))
    overrides = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    with store.locked():
        record = store.load(key) or {"level": 0, "tokens": 0}
        record.update({"harness": harness, "session": session, "transcript": str(path), "enabled": True,
                       "state_file": args.state_file or record.get("state_file"),
                       "window": args.window or record.get("window"),
                       "overrides": {**(record.get("overrides") or {}), **overrides},
                       "t3_thread": thread if t3 else None, "started": time.time()})
        store.save(key, record)
    store.prune(time.time(), keep_key=key)
    reading = measure(harness, path)
    c = thresholds(record, reading[1] if isinstance(reading, tuple) else None)
    now = f"context {k(reading[0])}" if isinstance(reading, tuple) else "no context read yet"
    print(f"Tracking {harness} session {session[:8]} ({now}): a nudge at {k(c['nudge_from'])}; "
          f"compact at a milestone from {k(c['compact_from'])}, at the next safe point from {k(c['compact_soon'])}.")
    if not record.get("state_file"):
        print("No state file named: pass --state-file <path> so the nudges name it.")
    if t3:
        if store.watching(key):
            print(f"A watcher already sends nudges into T3 thread {thread}.")
        else:
            pid = spawn_watcher(store, key)
            print(f"Watcher {pid} sends each nudge into T3 thread {thread} as its next turn.")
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
    key = args.key or tracked(args, store, env)[0]
    record = store.load(key) or {}
    if not args.once and not record.get("t3_thread"):
        raise Fail("context-nudge: this session has no T3 thread to send into; run watch --once instead")
    return watch(store, key, once=args.once)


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


def cmd_stop(args, store: Store, env) -> int:
    key, _ = tracked(args, store, env)
    record = store.update(key, enabled=False) or {}
    if store.watching(key) and record.get("watcher_pid"):
        # The lock is held, so the recorded pid is the live watcher's.
        with contextlib.suppress(OSError):
            os.kill(record["watcher_pid"], signal.SIGTERM)
    deadline = time.time() + 5
    while store.watching(key) and time.time() < deadline:
        time.sleep(0.2)
    print("Stopped tracking this session." + (" The watcher hasn't exited yet." if store.watching(key) else ""))
    return 0


def main(argv=None, env=None) -> int:
    env = dict(os.environ) if env is None else env
    parser = argparse.ArgumentParser(prog="context_nudge.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "watch", "check", "stop"):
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
    args = parser.parse_args(argv)
    try:
        store = Store(state_root(env))
        return {"start": cmd_start, "watch": cmd_watch, "check": cmd_check, "stop": cmd_stop}[args.command](args, store, env)
    except Fail as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
