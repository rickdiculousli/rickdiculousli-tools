---
name: readme-doc
description: Writes or revises a README covering what the project does, prerequisites, quickstart and common usage. Use when asked to write, update or trim a README.
---

Without this, a README written after a coding session explains how the code works inside and how it got that way, and the install steps sink below it.

## In scope

- What it does: one or two sentences a newcomer can repeat, and who it is for.
- Prerequisites: the runtimes, tools, accounts and versions needed before the first command.
- Quickstart: the shortest run of copy-pasteable commands from clone to a visible result.
- Common usage: the few tasks most users do, each as a command or snippet with its result.
- Pointers: one line each to the docs that own everything else.

## Out of scope

- Deep internal architecture: modules, data flow, how it works inside. The architecture doc owns it.
- Design rationale: why it is built this way, and the alternatives considered.
- Historical context: how the project got here, what it replaced, version-by-version notes. A changelog owns them.

## Altitude test

In Diátaxis terms a README is a short how-to with a one-paragraph orientation, never explanation. A newcomer who reads only the README can decide whether to try the project, install it and get a first result. A sentence that helps with none of those belongs in another doc.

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

Doc type: `readme`
