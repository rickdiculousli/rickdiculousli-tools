# Contributor guidance

- Author shared plugin identity in `plugins/<name>/plugin.json` and marketplace
  identity/order in `catalog.json`. Keep plugin and directory names identical.
- Keep skills and their resources self-contained inside each plugin. Both hosts
  should consume the same content. Add host-specific behavior only with explicit
  compatibility handling and verification.
- Generate host manifests and marketplaces with
  `python3 scripts/sync_marketplaces.py`. Do not edit generated metadata by hand.
  Commit generated output alongside its sources.
- Anonymize other client and consuming repositories in all text: code, comments,
  docs, tests, fixtures, commit messages and verification notes. Do not name them,
  their paths or worktrees, or describe what they are for; say "a consuming
  repository" or use a generic, invented example instead.
- Keep development scripts on Python 3.10+ standard library; consumer installation
  must not require a build or extra dependencies.
- Plugin scripts may be PEP 723 scripts run with `uv run --script`; `uv` is
  expected on hosts using those scripts. Callers accept a configurable script path
  to an installed skill or any checkout's
  `plugins/<plugin>/skills/<skill>/scripts/<script>`; never hardcode a clone location
  or versioned plugin cache. Quote paths containing spaces.
- Use a consistent XDG layout for all plugin-owned runtime files:
  persistent operational state and locks under
  `${XDG_STATE_HOME:-~/.local/state}/rickdiculousli-tools/<plugin>/`,
  regenerable caches and temporary hashing/build files under
  `${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/<plugin>/`.
  On Windows, honor explicit absolute XDG overrides; otherwise use `%LOCALAPPDATA%/rickdiculousli-tools/<plugin>/state/`
  and `%LOCALAPPDATA%/rickdiculousli-tools/<plugin>/cache/`. If LOCALAPPDATA is
  missing, empty or relative, resolve `Path.home() / "AppData" / "Local"`.
  Treat empty or relative XDG values as unset and use the platform defaults.
  Resolve home paths in Python, not through shell expansion.
  Do not put runtime state or locks in consuming worktrees, installed plugin
  directories, Git directories or hardcoded `/tmp` paths. Keep durable project
  knowledge and acceptance in the consuming repository's tracked documents.
- Scope repository state by the SHA-256 of the canonical Git common-directory
  path and worktree state by the SHA-256 of the canonical worktree path; normalize
  path case where the platform requires it. Use `<repo-key>/worktrees/<worktree-key>/`
  for worktree payloads and `<repo-key>/locks/` for repository-wide resource locks.
  Store identity metadata so recreated paths cannot silently inherit old state.
  Each plugin is self-contained; matching conventions do not imply a runtime
  dependency on another plugin. All processes coordinating locks must use the
  same XDG state root; fail with an actionable diagnostic if it is not writable,
  rather than silently creating another lock domain elsewhere.
- Use standard-library locks on POSIX (`fcntl.flock`) and Windows
  (`msvcrt.locking`). Each plugin has one fixed root `state.lock` for short
  bookkeeping/cleanup transactions; never unlink or replace that lock file.
  Long-running resource locks are separate and shared across a repository's
  worktrees; protect their lifecycle so cleanup cannot race holders or waiters.
- Worktree-scoped state must support explicit cleanup and opportunistic weekly
  cleanup during normal use, without a background process. Confirm deleted
  worktrees and allow a seven-day recovery window before deleting their payloads;
  retain existing worktrees' unfinished work and unknown/inaccessible identities.
  Unreferenced snapshots/drafts expire after 30 days. Cleanup never removes
  durable Git evidence, live locks or active resource holders/waiters. Plugin-wide
  histories/caches need their own documented retention rules, not worktree expiry.
  Plugins support only the current layout: a plugin that keeps an overlay in a
  consuming repository ships a `migrate` skill that lints the repository against it
  and tags the overlay's `## Version`; see
  [the migrate skills design](docs/superpowers/specs/2026-10-12-migrate-skills-design.md).
- After packaging changes run:

  ```sh
  python3 scripts/sync_marketplaces.py --check
  python3 scripts/run_tests.py   # parallel; python3 -m unittest discover -s tests -v runs it serially
  python3 scripts/verify_lifecycle.py --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"
  ```

- Use the verifier's disposable profiles for lifecycle tests. Do not modify a
  user's normal plugin configuration for automated verification. Record actual
  versions and results in `docs/verification.md`; do not claim GUI, remote, or
  model execution checks unless they were performed.
- Update README commands and documentation when supported packaging or CLI
  behavior changes. Bump versions for released plugin content changes.
- A modification is complete only after it is verified, merged to `main` and
  pushed to `origin`. This is standing authorization: run the checks above that
  apply, commit, merge any work branch or worktree into `main`, and push `main`
  without asking again. If a check fails, the merge conflicts or the push is
  rejected, stop and report; never force-push, skip checks or rewrite `main`.

## Testing

- **XS / S / M changes (`verify`):** run `python3 scripts/sync_marketplaces.py --check`, `python3 scripts/run_tests.py`, and `python3 scripts/verify_lifecycle.py --changed --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"`. `--changed` scopes lifecycle checks to changed catalog plugins, skips host runs when only non-plugin files changed, and falls back to all plugins on clean `main` or global packaging changes (`catalog.json`, `.claude-plugin/`, `.agents/`, `scripts/sync_marketplaces.py`, `scripts/verify_lifecycle.py`).
- **L changes (`verify-full`):** run the same three commands without `--changed` to verify every catalog plugin across all available hosts.
- Pass `--plugins <name...>` to `scripts/verify_lifecycle.py` to target specific plugins directly.

<!-- bmesh:done -->
## Definition of done
A change is done when verify passes (`python3 scripts/sync_marketplaces.py --check`, `python3 scripts/run_tests.py`, `python3 scripts/verify_lifecycle.py --changed --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"`); M+ changes (size by risk as built, with or without a spec: XS trivial, S contained, M new behavior or cross-module refactor at medium effort, L+ architecture/migration/contract at high effort) pass one fresh Gemini 4 Neon review against the spec with findings fixed (XS/S land on verify alone); and the branch is rebased onto `main`, re-verified, and merged fast-forward to `main` and pushed to `rickdiculousli/rickdiculousli-tools`. On rebase conflict, reconcile with specs landed since branching (widen yours if needed), re-verify, and merge; if specs don't settle it, stop with `bmesh node event blocked` and why. End with one line: commit on `main`, fresh-fetch push state (`origin/main` SHA confirming yours, or why not pushed), what wasn't checked, and what waits on the operator. Say what each thing is on first mention in plain words before any bracketed ID (spec, issue, PR, commit, job). Make the final line self-contained, stating in plain words what waits on the operator and what to do.
<!-- /bmesh:done -->

<!-- bmesh:proposals -->
## Proposals
Specs live in `docs/proposals/NNN-slug.md` (the template is `bmesh spec template`; the lifecycle is in `docs/proposals/README.md`). The build thread owns its spec's status: it sets `done` on its own branch, so the spec lands with its code; a build in flight, or blocked, is its lead's node on the mesh, never a status in git. Rejected specs stay so they aren't re-proposed. A spec the operator picks is built by a buildermesh lead (see Buildermesh below).
<!-- /bmesh:proposals -->

<!-- bmesh:mesh -->
## Buildermesh
Builds here run as nodes on a buildermesh mesh through the `bmesh` CLI: a lead owns one spec in its own worktree, executors build pieces on branches under the lead's and hand them back through the mesh, and routines run this repo's checks. The repo's routine kinds live in `.bmesh/routines/<kind>.toml` (`verify` runs `python3 scripts/sync_marketplaces.py --check`, `python3 scripts/run_tests.py`, `python3 scripts/verify_lifecycle.py --changed --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"`; `review` asks Gemini 4 Neon, in a session that never saw the change, for findings; add a kind rather than a script when a check should be recorded). Commit before queueing a job: a job names a commit, and every result is recorded under that commit's tree hash, so a deterministic kind answers a repeat run from its record. A spec lands with its code, reading `done` in the tree that lands, and `bmesh land` rewords the landed commit to carry its proof as two trailers, `Spec: NNN` and `Verified: <entries>` (`verify ok t:<tree8>; review ok t:<tree8> m:<model>`), composed from the results a box or the operator recorded for the landed tree; a lead's `bmesh node event done` is the last word: it refuses until that commit is on `origin/main` with such a result for every entry. Every read of the approval key first shows a `bmesh:` dialog naming what it signs; a Keychain prompt about bmesh with no such dialog before it is not bmesh's, and the operator denies it.
<!-- /bmesh:mesh -->

<!-- bmesh:rules core b7590d75 -->
## Engineering rules
From bmesh's rule set `core`. Where the rest of this file says otherwise, the rest wins. Edit them freely: `bmesh repo scaffold` keeps an edited block and marks it customized.

### core
- Make the smallest change that solves the problem. Delete what's dead before adding.
- Read the code before you change it, and say what you learned before deciding.
- When the `pick-principles` skill is installed, use it before designing, building, debugging, migrating or deleting, or briefing a builder.
- Fix the first place it went wrong, not where it showed. A guard is a fix only when the state it handles is legitimate.
- Prove it works on the real thing: run it the way a user would. Passing tests prove only what they reach.
- When two fixes have failed on the same assumption, stop and test the assumption.
- A rule you've had to state twice becomes a check or a script, not a third sentence.
- Do reversible work, then report it. Ask only what no experiment or reading can settle.
- Before trusting a number (a timing, a speedup, a count), find what limits it and rule out that it measured something else.
<!-- /bmesh:rules -->
