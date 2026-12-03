---
name: runbook-doc
description: Writes or revises a runbook covering exact commands, preconditions, expected output, verification checks and rollback steps. Use when asked for a runbook or an operating procedure for a task someone runs by hand.
---

Without this, a runbook written after a coding session explains the system and leaves the operator to work out the commands, what success looks like, and how to back out.

## In scope

- Preconditions: the access, tools, state and timing that must hold before step 1, each with a command that checks it.
- Steps: numbered, one action each, the exact command in a code block with real paths and names. A placeholder is written `<like-this>` and defined once.
- Expected output: what the operator sees when a step worked, quoted or described closely enough to tell it from a failure.
- Verification: the checks that prove the whole procedure worked.
- Rollback: the steps that undo it, the points they apply from, and the step after which it can't be undone.

## Out of scope

- Design philosophy: why the system is built this way.
- Background essays: how the subsystem works, beyond the one line an operator needs to pick this runbook.
- Optional theory: alternatives, tuning ideas, "you could also".

## Altitude test

An operator under pressure who has never seen the system runs the runbook top to bottom without opening another file or making a judgment call it didn't name. Where a decision is needed, state the condition and the branch: "If `status` prints `degraded`, go to Rollback."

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

Doc type: `runbook`
