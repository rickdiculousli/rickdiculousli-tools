# Explicit State Machines

Without this, stateful workflows grow as scattered booleans, out-of-band sets, and repeated guards across handlers—every review or edge case surfaces another illegal interleaving, and each patch adds another flag that drifts out of sync.

## When to make the machine explicit

Model states and transitions explicitly before writing handlers whenever a feature has any of:

- **Coupled flags:** two or more booleans, optional fields, or tracking sets that must stay in sync (`closed`, `dropped`, `done`, `in_flight`, `superseded`).
- **Concurrent actors on one lifecycle:** HTTP handlers, background workers, timers, subprocesses, or shutdown paths racing on the same entity.
- **Durable or reversible transitions:** approval/dismiss/undo flows, append-only logs, or external commits that can conflict, rebase, or fail halfway.
- **Dual-path client sync:** an initial snapshot fetch racing a live stream or poll cursor over the same state.

## Prove reachable transitions before touching code

Before writing or refactoring handlers, list the `(state, event)` pairs the code can actually reach and cite the evidence for each—do not design for the full state-by-event matrix or speculative races.

- **Cite the producing path for every edge:** name the caller, message, timer, or persisted state that triggers each transition. If no code path can produce an edge, do not add states, branches, or recovery logic to handle it—assert or reject it as unreachable instead of contorting the design around hypotheticals.
- **Prove retry and concurrency reachability explicitly:** trace actual retry loops (client retries, crash/restart replay, duplicate delivery) and real concurrent actors (threads, workers, timers, shutdown paths) against existing locks, single-writer boundaries, and fencing tokens. Model only the interleavings that can actually occur; document which ones existing serialization already rules out.

## One module, one transition table

- Represent mutually exclusive phases with an explicit enum (including in-flight and terminal phases such as `queued`, `running`, `aborting`, `reaped`, or `closed`) instead of parallel booleans.
- Put the legal `(state, action) -> next_state` table and transition guards in one module; callers invoke its transitions under one lock instead of re-checking status fields across files.
- Make terminal states absorbing so late signals, timers, or stray writes after close, delete, or reap are structural no-ops.
- When state is derived from an append-only log, fold it through one pure reducer (`fold(events) -> State`) that drives both transition validation and public read views.

## Include failure and sync edges in the machine

- Treat external persistence outcomes (remote conflict, quarantine, rebase, torn tail, queue overflow) as explicit transition edges—never silent fall-throughs that mark an action succeeded when its durable state diverged.
- For client sync, bind both snapshot reads and incremental streams to one monotonic cursor `(epoch, seq)` captured inside a single atomic read transaction; discard snapshots older than the live cursor instead of merging stale fields over newer events.

## Stop-signal during review or debugging

When a second fix or review round catches another race or illegal interleaving in the same subsystem, stop adding guard flags or `if` branches. Extract the implicit state machine from the reachable transitions proven in code, delete the scattered conditionals, and re-derive the handlers from the transition table.
