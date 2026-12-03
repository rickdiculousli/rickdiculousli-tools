---
name: architecture-doc
description: Writes or revises an architecture document covering system boundaries, component responsibilities, data flow, invariants and trade-offs. Use when asked for an architecture doc or a design overview of a system. Not for ADRs or glossaries; use domain-modeling.
---

Without this, an architecture doc written after a coding session inherits the session: helper names, flags, and the order the code was refactored in.

## In scope

- System boundary: what is inside, what is outside, and what crosses it.
- Components: each one's responsibility and what it owns (data, state, a contract).
- Data flow: the path a request, event or record takes through the components, in order.
- Invariants: what always holds, and which component enforces it.
- Trade-offs: each decision that constrains the design, what it costs, and the alternative it rules out.

## Out of scope

- Private helper, function and variable names. Name a component by its role and its public entry point.
- Line-level implementation details: the inner steps of an algorithm, loops, error-handling branches.
- CLI flags, config keys and commands. The README or a runbook owns them.
- Refactor history: what the code used to be, what was renamed, what was tried.

## Altitude test

The doc sits at the C4 model's context, container and component levels, never its code level. A sentence belongs if it stays true after a refactor that keeps the same components and contracts. If renaming a function or moving a file would make it false, it is below this doc's altitude.

## Rules for every doc

The repo's own template or instructions for this doc win over the layout here.

- **Current state, present tense.** Describe what exists. No "now", "previously", "no longer", "migrated from", "updated to", "instead of the old". History belongs in git, a changelog or a decision log.
- **Stay at this doc's altitude.** Content under "Out of scope" goes in the doc that owns it, or is left out. Point to that doc in one line; don't summarise it.
- **Callouts are for danger only.** A `> **Warning:**` block marks data loss that can't be undone, a security risk or behaviour that breaks existing use. No `Note:` or `Tip:` block holding context that fit nowhere else.
- **Plain engineering English.** Concrete nouns and plain verbs that say what the system does. No rare abstract word standing in for a mechanism, no subject that can't act ("the decision emerged", "this approach unlocks"), no sentence announcing that something matters without saying what.
- **Fragments where the content is a list.** Options, fields, limits and facts go in tables, `key: value` lines or short bullets. Sentences are for reasoning.
- **No framing.** Each section opens with its content. No "This document describes", "In this section", "As mentioned above", "In summary", and no closing recap.

## Second pass

When the session that wrote the doc also wrote or debugged code, hand the finished file to the `review-doc` skill with this skill's doc type.

Doc type: `architecture`
