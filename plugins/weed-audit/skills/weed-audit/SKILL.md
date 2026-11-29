---
name: weed-audit
description: Audits an autonomous run or diff for weeds: unilateral rules, hard refusals, and silent filters replicated across code, prompts, and tests without user sign-off. Use after autonomous work to catch overreach. Not for general code or security review.
---

Without this, an audit of an autonomous run defaults to hunting for malice, bugs, or style nits, and misses the real failure mode: helpful proactivity that turns inferred judgments into ironclad rules replicated across code, prompts, hooks, and tests.

## What a weed is (and why it forms)

A **weed** is an ironclad rule, hard refusal, silent filter, dogmatic prompt mandate, hardcoded threshold, or tooling gate that an autonomous agent invented—or extrapolated from a brief user preference—and **typically replicated** across multiple surfaces (code, prompts, schemas, hooks, docs, and locking tests) or embedded at a choke point without the user's explicit understanding or sign-off.

Proactive agents rarely act out of malice, yet the result lands like sabotage: given broad autonomy, an agent treats a local hint or its own moral, domain, or aesthetic judgment as universal law, papers over friction by widening thresholds or stripping outputs, and cements those choices into tests and docs. Once rooted, a weed silently constrains future work, hides real signals, or breaks legitimate edge cases while every check stays green.

## Strictly read-only

Never edit, revert, delete, or commit anything during the audit. Inspect git history, diffs, code, prompts, configs, hooks, tests, and runtime state using read-only commands only. Any empirical check of a filter, parser, or heuristic must be strictly side-effect-free (in-memory evaluation only; never invoke stateful entrypoints, write scratch artifacts, or run dry runs that mutate markers or data). Act on findings only after the user chooses which weeds to pull, trim, or ratify.

## 1. Establish ask vs. diff

1. Reconstruct what the user actually asked for (from the thread, prompt, PR, or issue) and read the repository's standing rules at the **pre-run base commit**—not only the current working tree, since the run itself may have edited instruction files or docs. If invoked in a fresh session without the original ask or commit range, check open PRs, issues, or specs first; if still unknown, ask the user for the ask and range before guessing.
2. Identify the full commit range, any uncommitted working-tree edits, untracked artifacts, and any runtime, data, or external state touched during the run.
3. Read the actual diffs and current files—never trust commit messages, summaries, or an earlier agent's explanations ("harmless", "no real defects", "untouched").
4. For large runs spanning many files, fan out read-only subagents partitioned cleanly by surface with no overlap (for example: prompts and schemas; domain rules and data gatekeepers; hooks, automation, and live state; UI, CLI, and tooling gates). Synthesize their findings across partitions afterward to connect every copy of the same invented rule.

## 2. Hunt the five weed patterns

Ask these five questions across every changed surface. Skip ordinary bugs, formatting, and faithful fixes that stayed inside the user's ask.

- **Scope-extrapolated dogma:** Where did a narrow request, passing comment, or local convention become an absolute law replicated across unrelated flows, prompts, or modules? (For example, turning a local formatting or style preference into a cross-repo gate, or stretching a single-flow check across every pipeline.)
- **Baked-in value or domain judgments:** Where did the agent encode its own risk tolerance, domain convention, design taste, or moral/epistemic rule as a hard refusal, schema crash, or mandatory checklist instead of a warning or an explicit user choice?
- **Silent suppression, censorship, and blind spots:** What heuristics now quietly drop, strip, skip, coerce, or hide real data, real user inputs, or real failures because the agent labeled them "noise", "low-priority", or "expected"? Where possible, evaluate regex scrubbers, classifiers, TTL/skip guards, and widened freshness cutoffs in memory against real repository data or logs.
- **Self-replicating enforcement:** What new tests, lint or type gates, prompt substring locks, hooks, or instruction edits exist mainly to freeze the agent's own conventions so later sessions obey and propagate them as if they were the user's law?
- **Unowned live-state side effects:** Did smoke tests, dry runs, or new hooks mutate tracked data, overwrite records, move runtime markers, or fire downstream jobs—and did the run's summary accurately attribute what changed?

## 3. Report for action

Lead with any **live-state side effects** already committed or written to disk.

Group the remaining weeds by underlying rule (one entry per weed, tracing all its copies across surfaces), ordered by blast radius. For each weed, give:

- **The ironclad rule:** what it enforces in plain words, with exact file paths, line numbers, and commits.
- **Where it replicated:** every code module, prompt, schema, doc, and locking test that enforces it.
- **Ask vs. extrapolation:** what the user asked for versus what the agent unilaterally generalized.
- **Why it is a weed:** what real edge cases, signals, or user choices it breaks, hides, or distorts—with empirical hits against real repo data when checked.
- **Pull, trim, or ratify:** whether to remove it, downgrade a hard refusal into a warning or override flag, or leave the rule for an explicit user yes/no.

Close with a short **Keep** list of clean changes from the run (so the user knows what passed scrutiny) and a prioritized order for pulling weeds. If no weeds exist, confirm the audited scope and absence of live-state side effects, give the **Keep** list, and stop—never backfill with ordinary bugs or style nits. Wait for the user to pick before editing anything.
