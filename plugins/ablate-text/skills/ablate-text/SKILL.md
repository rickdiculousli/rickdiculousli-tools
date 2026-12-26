---
name: ablate-text
description: Audits agent-facing docs, skills, and AGENTS.md, replaces enforceable rules with types, lints, and tests, and runs isolated A/B ablations to prove what text earns its context window. Not for shaping one skill (use skill-shaper) or polishing one doc's prose (use review-doc).
---

# Ablate Unstructured Text

Left to prose editing, a doc audit shortens sentences while leaving rules in Markdown that belong in the compiler or tests—and keeps pages of advice that actively dilute recall of the few lines that matter. Codify every mechanical rule first, delete dead context, then prove empirically which remaining text changes agent behavior on real tasks.

## 1. Inventory and protect live consumers

Measure every Markdown and prompt file in the repo (lines, bytes, ownership). Before touching or deleting any file, grep code and tests for `.md` paths and check for:

- **Runtime or test consumers:** prompt templates loaded by code, license/credits tables parsed by tests, or executable doc examples run by the test suite.
- **Active records:** ADRs, user backlogs, open specs/proposals, and human checklists. Never delete what the user actively maintains on size or usage evidence alone.
- **Scaffold-managed blocks:** marked sections in `AGENTS.md` owned by external tooling. Leave operational markers intact; flag verbose rule blocks with their measured cost for the user to approve before deleting.

## 2. Codify enforceable rules before pruning prose

Audit every prose rule in `AGENTS.md`, skills, architecture specs, and style/design guides, and move each mechanical invariant into code:

- **Compiler & types:** strict/erasable-syntax flags, module-resolution rules, exhaustive switches, branded IDs where confusion causes real bugs.
- **Fast static/AST boundary lints:** wire one self-contained check into the repo's default test runner and changed-file verify script covering layer import direction, forbidden globals/APIs, local-only asset rules, copy/naming bans, private-extension or secret-name leak guards, and scope-aware checks (track local variable bindings so a local named `window` does not false-positive as a browser global).
- **Doc-integrity checks:** fail tests on broken relative Markdown links, missing backticked repo paths, unknown package scripts, broken skill frontmatter/symlinks, or unindexed ADRs.

Once an invariant fails a fast check automatically, cut its prose restatement. Zero-doc agents still learn and obey rules enforced by the compiler, types, and tests.

## 3. Subtract dead context

Delete or compact obvious dead weight before running ablations:

- Superseded historical plans, specs, and brainstorms preserved in git history.
- One-time migration skills whose ratchet or baseline is already empty.
- Line-by-line code narration in architecture docs (keep headings/anchors, component ownership, diagrams, and non-obvious cross-cutting invariants; point to authoritative tests instead of duplicating tables).
- Copy-pasted sections across skills and stale tool/CLI version numbers.

## 4. Prove what earns its context window

Never judge surviving prose by intuition or by synthetic trivia questions about the docs. Build a small, disposable ablation script and run fresh agents on **real tasks drawn from the repo's own backlogs, issues, or recent features**.

### Isolation (non-negotiable)

A subagent inside the current workspace or harness inherits `AGENTS.md`, `CLAUDE.md`, and user-level rules, which invalidates the no-docs baseline.

- Copy each trial into an isolated temp directory under `$TMPDIR` (never hardcoded `/tmp`), symlink dependency trees (`node_modules`, venvs), and `git init` a clean base commit.
- Run a standalone headless CLI that loads project instructions only from that working directory (e.g., `claude -p --setting-sources project --no-session-persistence --output-format json` or `codex exec -C <dir> --json`). Check provider quota first and pick the model/CLI accordingly.
- Check for user-level global instruction files or auto-triggered global skills (such as planning skills) that fire on one arm and confound timing or output; inspect actual diffs and replies to catch confounders.
- Delete temp workspaces in `finally` blocks.

### Arms and tasks

Run **3–4 arms**, interleaved across **2–3 replicates** per task, with timeouts generous enough to avoid truncation:

- `none`: zero Markdown docs/skills; only code, types, lints, and tests.
- `pointers-only`: ultra-thin `AGENTS.md` (~2–3 KB) containing only product scope/non-goals, a task-scoped reading map, out-of-repo git/worktree hazards, human workflow/QA gates, and exact verify commands.
- `candidate` (full trimmed `AGENTS.md`, including any kept rule blocks) and/or `original` (`git archive HEAD` pre-audit baseline).

Choose **3–5 real tasks** spanning:
1. **Scope, deferral, and workflow planning** (read-only) — tests non-code policy, deferred areas, QA gates, and external-repo caveats.
2. **Core logic/schema change** — tests whether types, sibling code, and automated checks already replace prose rules.
3. **UI, style, or domain-convention change** — tests un-lintable taste and shared-kit reuse (where context dilution shows up most clearly).

Grade every run with the repo's real checks plus explicit binary rubric criteria, then **manually spot-check diffs and replies** to catch regex false negatives/positives.

## 5. Decide and prune by evidence

- **Cut** any rule where `none` matches the doc arms (code and tests already carry it).
- **Keep** only text with a repeatable gap between `none` and `pointers-only` (typically: product scope/non-goals, deferred-mode rules, out-of-repo git hazards, human-in-the-loop QA gates, unburied shared-kit pointers, and non-obvious dev/proxy traps).
- **Watch for context dilution:** if `pointers-only` outperforms a longer `candidate` or `original` arm that contains the *same* rules buried in extra prose, trim the surrounding prose—extra lines actively degrade recall.
- Cross-check the winning arm against `none` on a second model family when quota permits, re-run the full verification suite, and report before/after line and byte counts, run counts, spreads, timeouts, confounders, and any operator-managed blocks left for user approval.
