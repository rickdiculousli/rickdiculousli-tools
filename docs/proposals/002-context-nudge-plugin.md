---
id: 002
title: A context-nudge plugin lets any session hear its own context and when to compact
kind: feature
size: S
judge: opus
status: done
lens: eng
proposed_by: operator
proposed_on: 2026-11-28
---

## Opportunity
buildermesh tells a session its context, but only on a line printed by a `bmesh` command. A thread that runs no `bmesh` (most threads outside a build) never hears it. The operator wants any thread to opt in to the same nudges, without hooks or global host settings ("a hook is too invasive; an agent send-message kind of thing").

## Proposal
In:
- **A plugin `context-nudge` with one skill, `track-context`, and one stdlib script.** `start` registers the session this command runs in. Claude Code names it in `CLAUDE_CODE_SESSION_ID`, Codex in `CODEX_THREAD_ID`, Antigravity in `ANTIGRAVITY_CONVERSATION_ID`, or `--transcript` names it directly. The script reads the tail of that session's transcript, using buildermesh's readers for Claude and Antigravity and a Codex reader of `token_count`'s last input.
- **Delivery is a message into the thread.** In a T3 Code thread, `start` launches a detached watcher that sends each nudge with `t3 thread send`, and it arrives as the next turn. In Claude Code outside T3, `watch --once` runs as a background command and exits with the nudge. Elsewhere the session runs `check` at milestones.
- **The nudges and their wording come from buildermesh's line:** 250k, then every 50k; compact at a milestone from 300k; at the next safe point from 400k. Each crossing is said once. A compaction resets the levels without a message, since a watcher would deliver one late and the session's own resume message already names the state file. A known window of another size scales the defaults. Each nudge names the session's state file and how its harness compacts and resumes. In T3, that's queueing `/compact` and the resume message with `t3_thread_send`; elsewhere, asking the operator.
- **State** lives in the plugin's XDG state dir, one record per session. A watcher holds its session's lock, and records idle for seven days are pruned.
- **A watcher is cheap and ends with its thread.** It checks every 15 minutes. It exits on `stop`, which signals it; when `t3 thread show` reports its thread archived, settled or deleted (an unreachable T3 server doesn't count); after three failed sends in a row; and after six hours with no transcript change.

Out: hooks of any host, editing host settings, a lead's hand-off advice (buildermesh's), compacting on the session's behalf.

Judge: opus, because the wording steers sessions' judgment.

## What you'll see
A T3 thread that invoked `track-context` gets `context-nudge: this session's context is 304k. Compact at your next milestone, ...` as its next turn, naming its state file and the `t3_thread_send` step.

## Verification
The repo's verify. `tests/test_context_nudge.py` drives fake transcripts of all three harnesses. It covers each level said once, a compaction resetting the levels without a message, a failed send retried and not recorded, pruning that spares a held lock, a watcher exiting after repeated failed sends or on a gone thread, and a detached watcher sending through a fake `t3` until `stop`.

## Shown
- Claude Code, watch --once: `watch --once` run as a background command in a live T3 Claude session -> `context-nudge: this session's context is 201k. You'll hear again every 50k.`, delivered mid-turn as the task's output.
- T3 thread send: `start` in the same live thread launched watcher 490407, which queued the compact nudge into the thread through `t3 thread send`.
- Easy to miss: Codex logs a token count of 0 right after a compaction: the Codex reader skips zero counts (`test_codex_skips_zero_counts_and_reads_window`).
- Not shown: Codex and Antigravity live sessions: their session variables and transcript paths come from the Codex binary and buildermesh's reader. No live Codex or Antigravity thread has run `start`.
