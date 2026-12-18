---
name: choice-audit
description: Extracts recent T3 user choices to propose high-precision rules and manages the weekly audit schedule. Use when reviewing recurring user decisions or configuring the weekly audit. Not for auditing an agent run; use weed-audit.
---

# Choice audit

Without this, a choice audit scrapes raw threads slowly, pulls in agent-generated prompts or excluded projects, proposes prose rules that already exist or conflict with counterexamples, and turns one-off preferences into noisy defaults.

`<script>` is `python3 "<skill-dir>/scripts/choice_audit.py"`, where `<skill-dir>` is the directory containing this `SKILL.md`. It needs only Python 3.10+ (standard library) and the `t3` CLI on `PATH` when launching threads.

## Gather evidence

1. If a pre-extracted digest path was given in the prompt, read it directly. Otherwise run `<script> extract --days 7` (it reads T3's local SQLite state read-only, keeps only human-authored top-level threads, user turns with their preceding assistant prompt excerpt, and resolved runtime prompts, and respects configured project exclusions).
2. Respect the digest's excluded projects list: never read or inspect threads from excluded projects.
3. For any candidate pattern that looks ambiguous, high-impact, or close to a counterexample, call `t3_thread_read` on the cited `thread_id` to verify full context before proposing a rule.

## Deduplicate against existing rules

Before proposing a rule, inspect the destination instruction files that would hold it (the user's global rules and each cited repository's `AGENTS.md`, `CLAUDE.md`, or hooks/scripts):

- If an equivalent rule already exists and the user still had to repeat the choice, do **not** propose a duplicate sentence. Diagnose why it failed to prevent the prompt (ambiguous trigger, wrong file scope, or missing mechanical check) and propose a targeted tightening or deterministic check instead.
- Never extrapolate a preference seen in one repository into a global rule unless the user explicitly stated it as universal or it recurred across at least two distinct repositories.

## Precision bar (every skip must be high confidence)

Optimize for **precision over recall**: a missed rule costs one quick answer later; a false-positive skip silently does the wrong thing.

- **Counterexample check:** Search the full window for any thread where the user chose differently in a similar situation. Either narrow the rule's trigger condition so every observed choice fits with zero false positives, or demote the candidate to the watchlist.
- **Deterministic first (poka-yoke):** Prefer a mechanical rule (config default, CLI flag, script, hook, or check) over a prose instruction whenever a deterministic condition decides the outcome. Use prose standing directions only for judgment calls code cannot decide.
- **Zero-padding rule:** If no candidate clears the precision bar in this window, report that plainly and list only the watchlist.

## Output format

Stay strictly read-only until the user approves which items to adopt.

1. **Scope:** Window, threads/choices reviewed, and excluded projects (names only).
2. **High-confidence proposals** (numbered so the user can reply e.g. "apply 1 and 3"):
   - **Pattern & evidence:** Cite the concrete thread titles/IDs and decisions.
   - **Kind & destination:** Deterministic mechanism (script/hook/config) vs. standing direction, plus the exact target file or scope (global vs. specific repo).
   - **Proposed rule:** Exact minimal wording or mechanical change.
   - **Guardrail (still ask when):** Conditions where the agent must not auto-skip.
3. **Existing rules that didn't fire** (if any): Existing rule location, where it was bypassed, and the minimal fix.
4. **Watchlist (keep asking):** Under-evidenced or context-bound choices, with what evidence would promote each.

## Weekly automation commands

Confirm with the user before installing, modifying, or removing a live schedule or launching an unrequested T3 thread.

- Preview without launching: `<script> run --dry-run`
- Launch once on an explicit model and effort:
  `<script> run --provider <provider> --model <model> --option <key>=<value> --project <id-or-path>`
- Install or update the weekly schedule (systemd user timer on Linux, launchd LaunchAgent on macOS; persists config under XDG state):
  `<script> schedule install --provider <provider> --model <model> --option <key>=<value> --project <id-or-path> --calendar "Sun *-*-* 19:00:00" --exclude-project <name>`
- Inspect schedule and recent runs: `<script> schedule status`
- Remove schedule: `<script> schedule uninstall`
