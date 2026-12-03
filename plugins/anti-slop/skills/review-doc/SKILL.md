---
name: review-doc
description: Sends a finished Markdown doc to a clean-context reviewer that strips what a coding session leaves in it, such as off-altitude detail, stray callouts, change history, compressed jargon and framing filler. Use after writing a doc in a session that also did coding work, or when asked to de-slop a doc.
---

Without this, the author reviews their own doc with the whole coding session still in context, where the session's helper names, history and asides read as normal.

## What the reviewer gets

Exactly two things: the absolute path of the Markdown file, and its doc type.

Doc type: `architecture`, `readme`, `spec`, `runbook`, or `other` for a doc that is none of those. `other` gets the rules for every doc and no scope boundaries.

Don't add a summary of the session, what the doc is for, or what you suspect is wrong with it. The reviewer reads the doc as its reader will, and that context is the residue it removes.

## Start it

The reviewer starts with no conversation history. Never review in this session, and never in a fork of it. It runs on this session's model or a more capable one, never a smaller one.

- **Claude Code:** the Agent tool with `subagent_type: anti-slop:doc-reviewer` and the prompt `<absolute path> <doc type>`.
- **Any other host:** a new subagent that doesn't inherit this thread. Its prompt is the text of `../../agents/doc-reviewer.md` below its frontmatter, then the text of the doc type's skill (`../<doc type>-doc/SKILL.md`, none for `other`), then the path and doc type. Both paths are relative to this file.
- **No subagents:** tell the user the review needs a fresh session, and give them that prompt to paste.

## After it returns

The reviewer has edited the file in place and reports what it cut, what it rewrote and what it couldn't settle.

- A cut that removed a fact the reader needs goes into the doc that owns it. Don't put it back.
- "Unclear" and "Missing" items are yours: you know the system and the reviewer doesn't. Fix them in the doc, then stop; one reviewer pass per doc.
- Tell the user the cuts and any open item in a line or two.
