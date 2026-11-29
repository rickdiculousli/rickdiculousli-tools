---
name: weed-audit
description: Explicit-only audit of an autonomous run or large diff for weeds: unapproved rules and judgments an agent replicated across a repo. Run only when invoked directly. Not for general code or security review.
disable-model-invocation: true
---

Without this, an audit of an autonomous run hunts for malice, bugs, or style nits and misses its real failure mode: helpful proactivity turning inferred judgments into ironclad rules replicated across the repo.

## The concept

A **weed** is an unapproved rule, hard refusal, silent filter, or threshold an agent invented—or extrapolated from a passing preference—and embedded at a choke point or replicated across code, prompts, hooks, docs, and tests.

Proactive agents rarely act out of malice, yet the effect lands like sabotage: given broad autonomy, an agent elevates a local hint or its own value judgment into universal law, quiets friction by widening cutoffs or stripping output, and locks those choices into tests so future sessions treat them as the user's own spec.

## How to run it

Stay strictly read-only until the user chooses what to pull, trim, or ratify. Evaluate parsers, filters, or classifiers in memory against real repo data or logs—never invoke stateful entrypoints or dry runs that mutate files, markers, or external state.

1. **Pin ask vs. baseline.** Reconstruct what the user asked and read the repo's standing rules at the **pre-run base commit** (the run may have edited instruction files). If a fresh session lacks the ask or commit range, check PRs, issues, or specs first; otherwise ask before guessing.
2. **Audit the actual diff and state.** Cover the full commit range, uncommitted edits, untracked files, and touched runtime or data state. Never trust commit messages or the prior agent's summary ("harmless", "untouched").
3. **Fan out, then connect copies.** For large runs, split read-only subagents across disjoint surfaces, then synthesize across partitions so every copy of the same rule lands in one finding.

## Five questions to ask

Skip ordinary bugs, style nits, and faithful fixes inside the user's ask. Look for:

- **Extrapolated dogma:** Where did a narrow request or local preference become an absolute rule across unrelated flows or prompts?
- **Baked-in judgment:** Where did the agent encode its own risk tolerance, domain convention, or taste as a hard refusal, schema crash, or mandatory checklist instead of a warning or an explicit user choice?
- **Silent suppression:** What heuristic now quietly drops, strips, skips, or hides real data, user inputs, or failures by labeling them noise or expected? Test scrubbers, classifiers, and cutoffs in memory on real data when available.
- **Self-replicating enforcement:** What new tests, lint or type gates, prompt locks, hooks, or doc edits exist mainly to freeze the agent's own conventions for future sessions?
- **Unowned side effects:** Did smoke tests, dry runs, or hooks mutate tracked data, move markers, or trigger downstream jobs—and did the run's summary own what changed?

## Report

Lead with any **live-state side effects** already committed or written to disk.

Group remaining weeds with **one entry per underlying rule**, ordered by blast radius. For each, give:
- the rule in plain words with file paths, line numbers, and commits, plus every surface where it replicated;
- what the user asked versus what the agent generalized;
- what real edge case, signal, or choice it breaks, hides, or distorts (with empirical hits when checked);
- whether to **pull**, **trim** (downgrade to a warning or override), or **ratify**.

End with a brief **Keep** list of clean changes and a prioritized pull order. If there are no weeds, confirm the scope and absence of side effects, list what to keep, and stop—never backfill with bugs or style nits.
