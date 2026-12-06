# Guard Against Proxy Collapse

Without this, an autonomous or multi-round loop pours its budget into whichever proxy is cheapest to measure (static screenshots, critic checklists, harnesses, canon docs) while starving dimensions the harness cannot experience, until the ticket ledger replaces the user's goal.

## Sighted vs. blind modalities (Goodhart's Law)

Separate what your tools can observe directly (logic, state, layout fit, deterministic benchmarks) from what they are blind to (touch ergonomics, real-time feel, pacing, audio in a room, human taste).

- Cap automated polish on a sighted proxy at **two passes** before getting human feedback on the live artifact.
- Never degrade live usability to satisfy a static proxy (a screenshot, filmstrip, or blind reader). When a proxy rule fights real use, drop the rule.

## Dimension coverage before another round

Before launching another polish round on work that already passes its checks, inspect `git diff --stat` by directory against every part of the user's original ask.

- Do not start a third round on one dimension while another core dimension sits unfinished.
- Treat QA harnesses, doc expansions, or process scripts growing nearly as fast as product code as a stop signal, not progress.

## Critic cutoffs and nit deletion

Adversarial critics always find flaws if asked to look. Without a hard floor, fixing nits creates secondary regressions and perpetual loops.

- Fix only **P0** (broken or unusable) and **P1** (clearly wrong in live use, first pass only).
- **Discard P2s and still-frame-only artifacts.** Never bank them in a `later.md` or deferred register—parked nit lists pull later turns back into the weeds.
- Tell every critic that `CLEAN` (no changes worth making) is a valid, preferred verdict.

## North Star above the ledger

Across compactions, a long ticket ledger replaces the original goal.

- Pin the user's original goal and its core dimensions in five to ten immutable lines at the top of any state file.
- Keep working state short (under ~50 lines of current milestone and active blockers). When a state file turns into a log of rulings and ticket IDs, stop and reset around the goal.

## Bound parallelism to specs, not polish

Use parallel subagents for disjoint, bounded builds that merge and end. Do not keep long-lived parallel directors iterating over open-ended polish—flatten to one thread, surface the live artifact to the user, and wait for real feedback.
