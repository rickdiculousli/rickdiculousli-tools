---
name: spec-doc
description: Writes or revises a technical spec covering contracts, interfaces, schemas, state transitions, edge cases and failure modes. Use when asked to spec or specify a component, API, protocol or format. Not for implementation plans (use writing-plans) or buildermesh proposals.
---

Without this, a spec written after a coding session argues for the feature and walks through using it, and leaves the edge cases to the implementer.

## In scope

- Contracts: what each party must provide and may rely on, as preconditions, postconditions and guarantees.
- Interfaces: each operation's inputs, outputs and errors, with types and units.
- Schemas: each field's type, whether it is required, its default, its constraints, and an example value.
- State transitions: the states, the event that moves each to the next, and the transitions that are refused.
- Edge cases: empty, maximum, duplicate, concurrent, out-of-order and partial input, with the behaviour for each.
- Failure modes: what can fail, how the caller sees it, and the state it leaves behind.

## Out of scope

- Motivational prose: why the feature matters, the vision, background beyond one sentence of purpose.
- Tutorial walkthroughs: a narrated tour of using it. The README or a guide owns that.
- Prior-version comparisons: how this differs from an earlier design or from the behaviour it replaces.

## Altitude test

Two engineers who read only the spec build implementations that work together, and a tester derives the test cases from it. A sentence none of them would use is out. Every requirement is checkable: "returns 409 when the id exists", not "handles conflicts gracefully". Requirement words carry their RFC 2119 senses: must and must not for requirements, may for permitted behaviour, one requirement per line.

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

Doc type: `spec`
