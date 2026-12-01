---
name: track-context
description: Tracks this session's context size and tells it, at set thresholds, when to compact and how to resume. Use before long work, or when asked to watch the context or say when to compact. Not for buildermesh (bmesh) sessions, whose commands already report it.
---

# Track context

A session can't see its own context, so it runs long past where it should have compacted, or compacts mid-investigation and loses the thread. This skill has a watcher read the session's own transcript and tell it when to compact.

Don't start it in a session that runs buildermesh (`bmesh`) commands, such as a lead, executor, coordinator or round engineer. bmesh already tells that session its context and gives the advice for its role, and a second watcher would repeat or contradict it.

`<script>` is `python3 "<skill-dir>/scripts/context_nudge.py"`, where `<skill-dir>` is the directory containing this SKILL.md. It needs only Python 3.10+.

## Start

1. Pick a **state file**: a Markdown file in the repo's gitignored scratch dir (`cache/` or similar), or somewhere else that outlives the session. Never a temp dir, and never committed. Write the plan into it now: the order, what's in flight, what's next, open questions, lessons. Update it at each milestone.
2. Run `<script> start --state-file <path>`. Add `--window <tokens>` when your context window isn't 1M and your harness doesn't report it (Codex reports it; Claude Code and Antigravity don't). Leave it out when you don't know it. The defaults are one nudge at each of three points: at 250k, compact only if the earlier context is completely detached from the work at hand and after it; at 350k, compact at a milestone; at 450k, compact at the next safe point. A known window of another size scales them. `--nudge-from`, `--compact-from` and `--compact-soon` set them in tokens; `--nudge-from 0` silences the nudges.
3. `start` prints the context now and, past a threshold, that threshold's advice; act on it as on a nudge. The watcher speaks next at the next threshold. Then do what `start` prints, the one of these that applies:
   - **In a T3 Code thread** (any provider), it attaches the thread to the box's one daemon, starting the daemon when none runs. The daemon checks every attached thread every 15 minutes, and each nudge arrives as the thread's next turn. It drops a thread that is archived, settled or deleted or that three sends in a row failed to reach, and exits once no attached thread has taken a turn for six hours. A thread that resumes after that runs `start` again.
   - **In Claude Code outside T3**, run `<script> watch --once` as a background command (Bash `run_in_background`). It exits with the first nudge owed, which reaches you as the task's output. Act on it, then start it again, until `stop`.
   - **Anywhere else**, run `<script> check` at each milestone.

`<script> check` prints the context now and is read-only. `<script> compact` queues or prints the compaction (see On a nudge). `<script> status` shows the daemon, when it will exit, and the threads it watches. `<script> stop` ends tracking for this session; `stop --all` ends it for every session on the box and stops the daemon.

## On a nudge

A message headed `context-nudge:` comes from the watcher, not the operator. Its advice is a default you judge:

- Compact at a milestone, never while exploring or investigating. A nudge that arrives as its own turn lands between turns, which counts as a milestone.
- If the work in hand is about to finish, finish it first instead of compacting.
- If a step needs what this session holds, finish that step, update the state file, then compact.
- Right before executing a finished design, run `check`. That moment is a milestone.

To compact, update the state file, then run `<script> compact`. In a T3 thread it queues `/compact` and a resume message into the thread, to run after this turn; elsewhere it prints them for the operator to send. The summarizer can't read the state file, so `/compact` goes bare unless you pass `--keep "<text>"`: use it only for what the state file doesn't hold and must survive, such as an operator's correction, an exact error, or an approach ruled out and why. When the operator asked you to pause, pass `--pause` to queue the compaction alone, and say you wait for their word. Leave your effort as it is until the compaction has run; after it, read the state file and, where your harness lets you (T3 Code's `t3_thread_configure`), set effort high to design and medium to run settled work.

When the work ends, run `stop` and delete the state file. A lesson worth keeping becomes a rule in `AGENTS.md` or a check.
