# rickdiculousli-tools

Rick Li's shared tools, packaged as plugins for Claude Code and Codex. Each plugin contains one
portable manifest and one set of skills. A small generator produces the host
compatibility manifests and marketplaces; consumers install directly from the
committed repository without a build step.

Clone this repository wherever you like and install only the plugins you need.
Paths resolve from the checkout or installed skill, and runtime data belongs to
the current user. Author and marketplace names are shared package identity.

| Plugin | Runtime requirements |
| --- | --- |
| `hello-world`, `repository-info` | Claude Code or Codex with plugin support |
| `visual-audit` | Supported host and Python 3.10+ |
| `quota` | `uv`, Python 3.10+ (resolved by `uv`), network access, and your own Claude/Codex/Antigravity subscription login; Codex and Antigravity readings also need their CLIs (`codex`, `agy`) on PATH |
| `youtube-ingestion` | `uv`, Python 3.10+ (resolved by `uv`), `ffmpeg` and `ffprobe` on PATH (for video chunks and audio fallback), and internet access for videos, dependencies, and models |
| `method`, `pocock` | Supported host; `update.sh` needs `bash`, `git`, `diff` and access to GitHub |
| `pick-principles` | Supported host; it reads pstack's principle skills when pstack is installed |
| `skill-shaper` | Supported host |
| `hillclimb` | Supported host that can spawn subagents |
| `ui-onboarding` | Supported host, `git`, and internet access to read candidate skills |
| `context-nudge` | Python 3.10+; nudges reach a T3 Code thread through the `t3` CLI on PATH |
| `weed-audit` | Supported host (subagent support recommended for large diffs) |
| `anti-slop` | Supported host; the output style and the `doc-reviewer` agent need Claude Code, and other hosts need subagents for `review-doc` |
| `ablate-text` | Supported host; ablation trials use an installed headless agent CLI (`claude` or `codex`) on PATH |
| `ui-walkthrough` | Supported host and Python 3.10+ |

Recorded live quota/transcript checks cover Apple Silicon macOS and Ubuntu x86_64.
Intel Mac speech-backend dependency selection is covered by a metadata regression test;
actual Intel Mac execution has not been checked. Windows support remains unverified;
the first real Windows run will determine what needs adjustment. See
[verification scope](docs/verification.md). Shell examples below use POSIX syntax;
in PowerShell use `python` if `python3` is unavailable and pass `(Get-Location).Path`
instead of `"$PWD"` to the marketplace registration command. Quote paths with spaces.

The plugins have been installed, byte-compared, and uninstalled through the
real native marketplaces on Codex **0.162.1** and Claude Code **2.1.296**.
See [verification evidence and scope](docs/verification.md).

| Plugin | What it does |
| --- | --- |
| `visual-audit` | `audit-report` skill: renders what the agent did in a session as one self-contained HTML page for visual auditing |
| `hello-world` | Greeting stub for testing installation |
| `repository-info` | Informational stub describing this layout |
| `quota` | `quota` skill: reads Claude, Codex, and Antigravity (Gemini) subscription usage (windows, Claude's per-model weekly limits, resets, weekly pace, projected unused, AI credits); numbers only |
| `youtube-ingestion` | `youtube-ingestion` skill: ingests YouTube and other single-item video/audio URLs as compact video chunks (`<=480p @ 0.5 fps`, `<=20 min` / `<=16 MiB`) for multimodal readers, or timestamped transcripts from captions or Parakeet/Whisper |
| `method` | `writing-plans` skill: an implementation plan from a spec, copied verbatim from upstream |
| `pocock` | Matt Pocock's engineering and planning skills, copied verbatim from upstream: `grill-me` and `grilling` (a relentless interview to stress-test a plan), `grill-with-docs`, `domain-modeling`, `codebase-design`, `improve-codebase-architecture`, `retro` and `wayfinder` |
| `pick-principles` | `pick-principles` skill: at a phase change in nontrivial code work, picks and reads the principles (bundled and pstack) and skills that fit and writes them into builder briefs |
| `skill-shaper` | `skill-shaper` skill: creates a new agent skill or reshapes one that triggers on the wrong requests, adapted from upstream |
| `hillclimb` | `hillclimb` skill: improves a piece of work round by round until fresh LLM judges, one per aspect, score each chosen aspect at its target out of 10 |
| `ui-onboarding` | `ui-onboarding` skill: explores a project and the available design skills, evaluates each against it, and installs the best two or three as project skills |
| `context-nudge` | `track-context` skill: a box-wide watcher tells a long Claude Code, Codex or Antigravity session its context at thresholds, and how to compact and resume |
| `weed-audit` | `weed-audit` skill: read-only audit of a long autonomous or multi-agent run for weeds and proxy collapse; prompts the user to confirm when triggered automatically |
| `anti-slop` | `lean-chat` output style for Claude Code chat replies; `architecture-doc`, `readme-doc`, `spec-doc` and `runbook-doc` skills, each with its in-scope and out-of-scope lists; `review-doc` skill and `doc-reviewer` agent: a second pass on a Markdown doc by an editor that sees only the file and its doc type |
| `ablate-text` | `ablate-text` skill: audits agent-facing docs, skills, and `AGENTS.md`, codifies enforceable rules into types, lints, and tests, and runs isolated A/B ablations to prove what surviving text earns its context window |
| `ui-walkthrough` | `ui-walkthrough` skill: renders structured JSON specs into interactive State → Intent → Morph HTML walkthroughs with lifted note scraps, painterly pointers, dotted movement arrows, and real project theme tokens |

## Visual audit reports

Ask for an audit report at the end of a session (`/visual-audit:audit-report` in
Claude Code, or ask Codex to use the `audit-report` skill). The agent writes
`.audit/<timestamp>-<slug>.json` in the working directory and renders it with the
bundled Python 3 standard-library script into `.audit/<timestamp>-<slug>.html`. The
renderer creates `.audit/.gitignore`, so reports stay out of version control.

The page opens with a verdict band (outcome, contradictions, failure and provenance
counts, a run strip of every step), then a "Needs attention" list, then the timeline,
file changes, commands and tests, claims with linked proof, and any figures. Items
the agent could not back with observed evidence are outlined with dashes. See the
[schema reference](plugins/visual-audit/skills/audit-report/reference/schema.md) and
[example report](plugins/visual-audit/skills/audit-report/reference/example-report.json).
To render a report by hand:

```sh
python3 plugins/visual-audit/skills/audit-report/scripts/render_report.py report.json -o report.html
```

## UI walkthroughs

Ask for a visual walkthrough of UI or layout changes (`/ui-walkthrough:ui-walkthrough`
in Claude Code, or `$ui-walkthrough` in Codex). The agent writes a structured JSON
spec and renders it with the bundled Python 3 standard-library script into a
self-contained interactive HTML deck with clickable State and `→ WHY` intent beats,
lifted dog-eared note scraps, painterly callout arrows, dotted component-movement
arrows, and dark/light tokens matching the project. See the
[schema reference](plugins/ui-walkthrough/skills/ui-walkthrough/reference/schema.md)
and [worked example](plugins/ui-walkthrough/skills/ui-walkthrough/reference/example-walkthrough.json).
To render a walkthrough or frozen per-beat verification snapshots by hand:

```sh
python3 plugins/ui-walkthrough/skills/ui-walkthrough/scripts/render_walkthrough.py spec.json -o walkthrough.html
python3 plugins/ui-walkthrough/skills/ui-walkthrough/scripts/render_walkthrough.py spec.json --preview-dir preview-beats
```

## Quota and YouTube ingestion

Both are PEP 723 scripts run with `uv run --script`. `quota.py` has no dependencies;
`yt_ingest.py` depends only on `yt-dlp[default]` (using `ffmpeg`/`ffprobe` on PATH
for `--mode video`) and invokes `yt_asr.py` lazily only when captions are missing
and local speech recognition is needed. Parakeet takes English and other European
languages (through MLX on Apple Silicon, through onnx-asr on CPU on Linux and
Windows); Whisper takes the rest and every language on Intel Macs. Run these
commands from any checkout location:

```sh
uv run --script plugins/quota/skills/quota/scripts/quota.py --json
uv run --script plugins/youtube-ingestion/skills/youtube-ingestion/scripts/yt_ingest.py --mode video '<url>'
uv run --script plugins/youtube-ingestion/skills/youtube-ingestion/scripts/yt_ingest.py --mode transcript '<url>'
```

Quota readings are logged to `${XDG_STATE_HOME:-~/.local/state}/rickdiculousli-tools/quota/usage.jsonl`;
ingested media chunks and transcripts go to `${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/youtube-ingestion/<id>/`.

Installed skills run their bundled scripts directly. Other scripts should accept
a configurable path to the installed script or to a checkout's
`plugins/<plugin>/skills/<skill>/scripts/<script>`; no `~/repos` layout is required.
Both data locations are resolved with the current user's home directory and can
be overridden with the XDG environment variables. Transcript output also accepts
`--out <dir>`.

Quota reads the current user's login, never the author's. Claude supports
`CLAUDE_CONFIG_DIR`, an explicit `QUOTA_CLAUDE_CREDENTIALS_FILE`, or
`CLAUDE_CODE_OAUTH_TOKEN`. On macOS the default profile uses Keychain; a custom
Keychain entry can be selected with `QUOTA_CLAUDE_KEYCHAIN_SERVICE`. Custom profiles
do not fall back to the default account. Codex's app server inherits `CODEX_HOME`.
Antigravity runs `agy --print /usage --output-format json` and `/credits` using
`agy`'s signed-in profile.
These subscription interfaces are undocumented and may report a provider as
unknown; API-key-only accounts do not supply subscription quota.

## Method skills

`method` carries `writing-plans` unchanged from
[obra/superpowers](https://github.com/obra/superpowers). It still names other superpowers skills
for running a plan; they are not part of this plugin. In Claude Code it is `/method:writing-plans`.
Its `grill-me` and `grilling` moved to `pocock` in 0.2.0.

`plugins/method/UPSTREAM` pins the commit each upstream was copied at. `update.sh` fetches each
upstream shallow into a temp dir, at its pin or at the ref `--to` names, prints the diff per skill,
copies the skill directories over, records the new commits in `UPSTREAM` and reminds you to bump
the version when a skill changed. `--check` prints the diffs and changes nothing; it exits 1 when a
skill differs from upstream. For a repo fetched at its pin, both modes say when its default
branch has moved past the pin.

```sh
plugins/method/update.sh --check                                   # the copy against the pins
plugins/method/update.sh --check --to obra/superpowers=HEAD        # against upstream's latest
plugins/method/update.sh --to obra/superpowers=HEAD
```

## Pocock skills

`pocock` carries eight skills unchanged from [mattpocock/skills](https://github.com/mattpocock/skills):
`grill-me`, `grilling`, `grill-with-docs`, `domain-modeling`, `codebase-design`,
`improve-codebase-architecture`, `retro` and `wayfinder`. Some name upstream skills that are not
part of this plugin (`research`, `prototype`, `writing-for-agents`, `setup-matt-pocock-skills`).
In Claude Code they are `/pocock:<skill>`. `plugins/pocock/UPSTREAM` pins the commit they were
copied at, and its `update.sh` works as `method`'s does:

```sh
plugins/pocock/update.sh --check                                   # the copy against the pin
plugins/pocock/update.sh --to mattpocock/skills=HEAD               # move to upstream's latest
```

## Pick principles

`pick-principles` is authored here. At a phase change in nontrivial code work (before designing,
building, debugging, migrating or deleting code, starting an autonomous or polish loop, or briefing a builder) it picks the
few installed principles and skills that fit, reads them, applies them and writes them, with their
paths, into builder briefs. It ships bundled principles beside its `SKILL.md` (including `guard-against-proxy-collapse` and `explicit-state-machines`), reads pstack's principle skills by path from the newest installed
pstack version, and names `pocock` and `method` skills. It is `/pick-principles:pick-principles` in
Claude Code; bmesh's `core` rule set makes it fire without being named in repos that have it.

Full setup in Claude Code:

1. Install pstack, which supplies most of the principles the skill picks from. The skill reads
   them by path from the plugin cache, so pstack can stay disabled if you don't want its own
   skills listed. Without pstack, the skill asks you to install it.

   ```sh
   claude plugin marketplace add cursor/plugins
   claude plugin install pstack@cursor-plugins
   ```

2. Install the plugins whose skills it routes to:

   ```sh
   claude plugin install pick-principles@rickdiculousli-tools
   claude plugin install pocock@rickdiculousli-tools
   claude plugin install method@rickdiculousli-tools
   claude plugin install skill-shaper@rickdiculousli-tools
   claude plugin install weed-audit@rickdiculousli-tools
   ```

3. In a repo without bmesh's `core` rule set, add this line to its `AGENTS.md` or `CLAUDE.md`
   so the skill fires at each threshold rather than only when its description happens to match:

   ```md
   - When the `pick-principles` skill is installed, use it before designing, building, debugging, migrating or deleting, or briefing a builder.
   ```

## Skill shaper

`skill-shaper` carries the `skill-shaper` skill and its `references/placement.md`, adapted from
[overment/skills](https://github.com/overment/skills) (MIT) and maintained here. It is
`/skill-shaper:skill-shaper` in Claude Code. Its rules cover any text that steers an agent: a
skill, an agent file, `AGENTS.md` or `CLAUDE.md`, rules, role prompts.

## Hillclimb

`hillclimb` is authored here. It pins the task, suggests numbered aspects with targets out of 10
for the user to keep, retarget, drop or add to, then revises the work round by round. Each round,
one fresh subagent judges each aspect (or a pair of closely related ones) without seeing the
target or earlier scores, and the points the user has ruled on go to every judge as invariants so
settled choices stop costing points. It is `/hillclimb:hillclimb` in Claude Code.

## UI onboarding

`ui-onboarding` is authored here. It profiles a project's UI (stack, design system, kind of UI,
how UI is checked, skills already present), reads candidate design skills in full from a seed list
and a fresh search without running anything from them, and installs the best two or three as
vendored folders in `.agents/skills/`, linked into `.claude/skills/`, never as plugins. Picks,
rejections and flags are recorded in the project. It is `/ui-onboarding:ui-onboarding` in Claude Code.

## Context nudge

`context-nudge` is authored here, adapted from buildermesh's context line. Invoking `track-context`
(`/context-nudge:track-context` in Claude Code) registers the session that runs it. Claude Code,
Codex and Antigravity name their sessions in `CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID` and
`ANTIGRAVITY_CONVERSATION_ID`. The script then reads the tail of that session's transcript. It
installs no hooks and changes no host settings. `start` prints the context now and, past a threshold, its advice, so the watcher's first nudge is the next threshold's. In a T3 Code thread, `start` attaches the thread
to the box's one daemon, starting it when none runs. The daemon sends each nudge into its thread
with `t3 thread send`, so it arrives as the thread's next turn. In Claude Code outside T3, `watch --once` runs as a background command and exits with
the first nudge owed. Elsewhere the session runs `check` at milestones. By default there are three nudges:
at 250k tokens, compact only if the earlier context is detached from the work ahead; at 350k,
compact at a milestone; at 450k, compact at the next safe point. Those numbers assume a 1M-token window, and a known smaller window
scales them. Each nudge names the session's state file and the `compact` command, which queues `/compact` and a resume message into the session's T3 thread, or prints them for the operator elsewhere. Sessions that run buildermesh (`bmesh`) commands don't use it, since bmesh already reports their context.

```sh
python3 plugins/context-nudge/skills/track-context/scripts/context_nudge.py start --state-file cache/plan.md
python3 plugins/context-nudge/skills/track-context/scripts/context_nudge.py check   # context now; changes nothing
python3 plugins/context-nudge/skills/track-context/scripts/context_nudge.py compact # queue /compact and the resume message; --pause for /compact alone
python3 plugins/context-nudge/skills/track-context/scripts/context_nudge.py status  # the daemon and the threads it watches
python3 plugins/context-nudge/skills/track-context/scripts/context_nudge.py stop    # this session; --all for every session and the daemon
```

Session records live in `${XDG_STATE_HOME:-~/.local/state}/rickdiculousli-tools/context-nudge/sessions/`.
A record unchanged for seven days, with no watcher holding its lock, is removed at the next `start`.
The daemon runs as a systemd user unit on Linux and a launchd job on macOS (`daemon.plist` beside the
records), so a session that ends doesn't take it down; elsewhere it is a detached child.
The daemon (`daemon.lock`, `daemon.json` and `daemon.log` beside them) checks every attached thread
every 15 minutes, and a newly attached one within 30 seconds. It drops a thread on `stop`, when the
thread is archived, settled or deleted, or after three failed sends to it in a row. It exits once no
attached thread has taken a turn for six hours, or when its last thread is stopped. It serves a
session only while it holds that session's lock, so a watcher started by an earlier version keeps
its session until it exits, and the daemon takes the session over within 30 seconds.

## Weed audit

`weed-audit` is authored here. It runs a read-only audit of a long autonomous or multi-agent run to surface **weeds** (unilateral ironclad rules, hard refusals, silent filters, baked-in value judgments, self-locking tests, and unowned live-state side effects) and **proxy collapse** (polishing an easily measured proxy while starving core dimensions of the user's goal). It can be invoked directly (`/weed-audit:weed-audit` in Claude Code, `$weed-audit` in Codex) or auto-trigger before closing an autonomous orchestrator session, in which case it asks the user to confirm before reading the diff or spawning subagents.

## Anti-slop

`anti-slop` is authored here. It has two layers.

**Chat.** `output-styles/lean-chat.md` is a Claude Code output style for replies in chat: answer in
line 1, present tense and current state, the abstraction level of the question, callouts only for
data loss, security risks and breaking behaviour, concrete nouns and plain verbs, fragments or
tables for lists of facts. It keeps Claude Code's coding instructions (`keep-coding-instructions:
true`) and leaves document structure alone. Installing the plugin doesn't turn it on; select it in
`~/.claude/settings.json` and restart Claude Code:

```json
{ "outputStyle": "anti-slop:lean-chat" }
```

Its rules are selected and reworded from [pliablepixels/slop-mop](https://github.com/pliablepixels/slop-mop),
[hardikpandya/stop-slop](https://github.com/hardikpandya/stop-slop) and
[blader/humanizer](https://github.com/blader/humanizer) (all MIT); `plugins/anti-slop/UPSTREAM`
records the commit each was read at. A custom output style doesn't reach subagents other than forks.

**Docs.** Four skills write one doc type each, and each lists what the doc holds and what it leaves
to another doc: `architecture-doc`, `readme-doc`, `spec-doc` and `runbook-doc`
(`/anti-slop:<skill>` in Claude Code). All four carry the same "Rules for every doc" section;
`tests/test_anti_slop.py` fails when the copies differ.

`review-doc` sends a finished Markdown doc to a reviewer that starts with no conversation history
and receives only the file's path and its doc type (`architecture`, `readme`, `spec`, `runbook` or
`other`). In Claude Code the reviewer is the plugin's `anti-slop:doc-reviewer` agent, which has the
four doc skills preloaded and only the `Read` and `Edit` tools. On other hosts `review-doc` starts
a new subagent with the same instructions. The reviewer edits the file in place, never changes a
fact, command or code block, and reports each cut.

## Standalone automations

Automations that run on a schedule and never need to trigger during interactive sessions live under `automations/` instead of `plugins/`, so they add zero skill context to regular threads.

### Choice audit (`automations/choice_audit.py`)

Extracts the past 7 days of T3 user choices and resolved prompts read-only, launches a weekly T3 thread on an explicit provider, model, and effort with the full precision-first review rubric inline in its prompt, and manages a weekly systemd user timer (Linux) or launchd LaunchAgent (macOS). Needs only Python 3.10+ (standard library) and `t3` on `PATH`.

```sh
# Read-only extraction of the past 7 days of user turns and answered prompts
python3 automations/choice_audit.py extract --days 7

# Preview the digest, prompt, and `t3 thread start` command without launching
python3 automations/choice_audit.py run \
  --provider antigravity --model gemini-4-neon --option thought_level=high \
  --project "$HOME/.t3/scratch" --dry-run

# Save config and install/enable the weekly timer
python3 automations/choice_audit.py schedule install \
  --provider antigravity --model gemini-4-neon --option thought_level=high \
  --project "$HOME/.t3/scratch" --calendar "Sun *-*-* 19:00:00" \
  --exclude-project private-notes

python3 automations/choice_audit.py schedule status
python3 automations/choice_audit.py schedule uninstall
```

Host configuration and run history live in `${XDG_STATE_HOME:-~/.local/state}/rickdiculousli-tools/choice-audit/` (`config.json`, `runs.jsonl`, `state.lock`, retaining the latest 104 runs). Pre-extracted digests live in `${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/choice-audit/digests/` and expire after 30 days.

## Install from this checkout

Run these commands from the repository root. They register this local checkout
and install the plugins in your normal user profile.

### Claude Code

```sh
claude plugin marketplace add "$PWD"
claude plugin install visual-audit@rickdiculousli-tools
claude plugin install hello-world@rickdiculousli-tools
claude plugin install repository-info@rickdiculousli-tools
claude plugin install quota@rickdiculousli-tools
claude plugin install youtube-ingestion@rickdiculousli-tools
claude plugin install method@rickdiculousli-tools
claude plugin install skill-shaper@rickdiculousli-tools
claude plugin install pocock@rickdiculousli-tools
claude plugin install pick-principles@rickdiculousli-tools
claude plugin install hillclimb@rickdiculousli-tools
claude plugin install ui-onboarding@rickdiculousli-tools
claude plugin install context-nudge@rickdiculousli-tools
claude plugin install weed-audit@rickdiculousli-tools
claude plugin install anti-slop@rickdiculousli-tools
claude plugin install ui-walkthrough@rickdiculousli-tools
claude plugin list --available --json
claude plugin details visual-audit
```

In a new Claude Code session, invoke `/visual-audit:audit-report`,
`/hello-world:hello`, `/repository-info:about`, or `/pocock:grill-me`. Restart an existing session after changing plugins.

### Codex

```sh
codex plugin marketplace add "$PWD"
codex plugin add visual-audit@rickdiculousli-tools
codex plugin add hello-world@rickdiculousli-tools
codex plugin add repository-info@rickdiculousli-tools
codex plugin add quota@rickdiculousli-tools
codex plugin add youtube-ingestion@rickdiculousli-tools
codex plugin add method@rickdiculousli-tools
codex plugin add skill-shaper@rickdiculousli-tools
codex plugin add pocock@rickdiculousli-tools
codex plugin add pick-principles@rickdiculousli-tools
codex plugin add hillclimb@rickdiculousli-tools
codex plugin add ui-onboarding@rickdiculousli-tools
codex plugin add context-nudge@rickdiculousli-tools
codex plugin add weed-audit@rickdiculousli-tools
codex plugin add anti-slop@rickdiculousli-tools
codex plugin add ui-walkthrough@rickdiculousli-tools
codex plugin list --marketplace rickdiculousli-tools --available --json
```

In a new Codex session, ask it to use the `audit-report` skill from
`visual-audit`, the `hello` skill from `hello-world`, or the `about` skill from
`repository-info`.

### Antigravity

Point `~/.gemini/config/plugins.json` directly at `plugins/` so every `git pull` / `bmesh sync` levels your skills live:

```json
{
  "entries": [
    {
      "path": "~/repos/rickdiculousli-tools/plugins",
      "include_only": ["quota", "youtube-ingestion", "method", "skill-shaper", "pocock", "pick-principles", "context-nudge", "weed-audit"]
    }
  ]
}
```

Or install individual snapshot copies via the CLI:

```sh
agy plugin install "$PWD/plugins/quota"
agy plugin list --json
```

### Uninstall

```sh
claude plugin uninstall visual-audit@rickdiculousli-tools
claude plugin uninstall hello-world@rickdiculousli-tools
claude plugin uninstall repository-info@rickdiculousli-tools
claude plugin uninstall quota@rickdiculousli-tools
claude plugin uninstall youtube-ingestion@rickdiculousli-tools
claude plugin uninstall method@rickdiculousli-tools
claude plugin uninstall skill-shaper@rickdiculousli-tools
claude plugin uninstall pocock@rickdiculousli-tools
claude plugin uninstall pick-principles@rickdiculousli-tools
claude plugin uninstall hillclimb@rickdiculousli-tools
claude plugin uninstall ui-onboarding@rickdiculousli-tools
claude plugin uninstall weed-audit@rickdiculousli-tools
claude plugin uninstall anti-slop@rickdiculousli-tools
claude plugin uninstall ui-walkthrough@rickdiculousli-tools
claude plugin marketplace remove rickdiculousli-tools

codex plugin remove visual-audit@rickdiculousli-tools
codex plugin remove hello-world@rickdiculousli-tools
codex plugin remove repository-info@rickdiculousli-tools
codex plugin remove quota@rickdiculousli-tools
codex plugin remove youtube-ingestion@rickdiculousli-tools
codex plugin remove method@rickdiculousli-tools
codex plugin remove skill-shaper@rickdiculousli-tools
codex plugin remove pocock@rickdiculousli-tools
codex plugin remove pick-principles@rickdiculousli-tools
codex plugin remove hillclimb@rickdiculousli-tools
codex plugin remove ui-onboarding@rickdiculousli-tools
codex plugin remove weed-audit@rickdiculousli-tools
codex plugin remove anti-slop@rickdiculousli-tools
codex plugin remove ui-walkthrough@rickdiculousli-tools
codex plugin marketplace remove rickdiculousli-tools
```

Once this repository is hosted in Git, both marketplace `add` commands also
accept its Git repository URL. The marketplace uses relative plugin paths, so
the same committed layout can be consumed from a clone. Remote hosting and Git
URL installation have not been verified yet.

## Layout

```text
catalog.json                         # marketplace owner and ordered plugin paths
plugins/<name>/
  plugin.json                        # authored portable metadata
  skills/<skill>/SKILL.md             # authored once; shared by both hosts
  .claude-plugin/plugin.json          # generated compatibility metadata
  .codex-plugin/plugin.json           # generated compatibility metadata
  tiers.json                          # optional: subagent tiers
  agents/<tier>.md                    # generated from tiers.json (Claude Code)
  agents/<name>.md                    # optional, without tiers.json: authored agent (Claude Code)
  output-styles/<name>.md             # optional: output style (Claude Code)
.claude-plugin/marketplace.json       # generated Claude marketplace
.agents/plugins/marketplace.json      # generated Codex marketplace
scripts/sync_marketplaces.py          # deterministic metadata generation
scripts/verify_lifecycle.py           # real CLI integration checks
tests/                               # generator, verifier, and renderer tests
```

`visual-audit` ships its renderer, templates, and references inside its skill
folder; `quota` and `youtube-ingestion` ship their PEP 723 scripts the same way, and `method`
and `pocock` their `UPSTREAM` pins and `update.sh` at the plugin root. `hello-world` and `repository-info` are stubs. The stubs and audit renderer work
without credentials or external services. Quota uses provider logins/services;
transcripts download from YouTube and model/package hosts. The adapters share identity and content, while translating the hosts'
different marketplace source formats.

## Update installed plugins from a local checkout

When asked to pull and update this repository's plugins, use the existing
local-checkout marketplace in each host's normal user profile. Check for local
changes first, then fast-forward the checkout; do not overwrite uncommitted work.
Run these commands from the checkout, wherever it is located:

```sh
git status --short --branch
git pull --ff-only
python3 scripts/sync_marketplaces.py --check
claude plugin list --json
codex plugin list --marketplace rickdiculousli-tools --json
```

Compare the installed versions with `plugins/<name>/plugin.json` and refresh
outdated installed plugins. Keep the user's existing plugin selection and enabled
state. For example, to update quota:

```sh
claude plugin marketplace update rickdiculousli-tools
claude plugin update quota@rickdiculousli-tools --scope user
codex plugin add quota@rickdiculousli-tools --json
```

Claude's `update` refreshes an existing installation; Codex's `add` also refreshes
an existing installation from the local source. Uninstall/reinstall is a fallback
if the installed copy still differs. Codex's `marketplace upgrade` is for Git
marketplaces and reports that a local marketplace is not configured as Git;
pull the checkout instead. Marketplace registration alone does not refresh an
installed cache. If a marketplace is missing, register this checkout with
`claude plugin marketplace add "$PWD"` or `codex plugin marketplace add "$PWD"`.

Verify the native installed lists again: each refreshed plugin must have the
source version and retain its enabled state. Check actual installed files too,
because matching version numbers alone do not prove the cache is current.
Claude's list reports `installPath`; Codex's `add --json` reports `installedPath`.
Use the repository's existing comparison helpers with the reported path:

```sh
# Replace these values with the plugin name and the native reported cache path.
PLUGIN_NAME=quota
INSTALLED_PATH='/absolute/path/reported/by/the/host'
PYTHONDONTWRITEBYTECODE=1 python3 - "$PLUGIN_NAME" "$INSTALLED_PATH" <<'PY'
import sys
from pathlib import Path

root = Path.cwd()
sys.path.insert(0, str(root / "scripts"))
from verify_lifecycle import compare_tree, tracked_files

plugin = Path("plugins") / sys.argv[1]
problems = compare_tree(tracked_files(root, plugin), root / plugin, Path(sys.argv[2]))
if problems:
    raise SystemExit("\n".join(problems))
print("Installed portable files match the checkout byte for byte.")
PY
```

Repeat the comparison for each installed plugin in both hosts. It checks missing,
changed and extra files, excluding generated host manifests and incidental
`__pycache__`/`.DS_Store` files. Record the checkout commit, host versions and
actual results when documenting an update. Restart Claude Code and start a new
Codex session to load the updated skills. These commands were verified on
Claude Code 2.1.296 and Codex 0.162.1 when updating delegation to 0.8.0.

## Add or change a plugin

1. Create `plugins/<name>/plugin.json` using the portable format shown in an
   existing stub. Use a unique lowercase kebab-case name matching the directory,
   a version, and a description.
2. Add at least one `skills/<skill>/SKILL.md` inside that plugin, with `name` and
   `description` YAML frontmatter. Put any resources the skill needs inside the
   same plugin so installation remains self-contained.
3. Add `"plugins/<name>"` to `catalog.json` in the desired listing order.
4. Regenerate host metadata and verify the changes:

```sh
python3 scripts/sync_marketplaces.py
python3 scripts/sync_marketplaces.py --check
python3 scripts/run_tests.py   # parallel; python3 -m unittest discover -s tests -v runs it serially
python3 scripts/verify_lifecycle.py --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"
# For a Codex-only run, add --hosts codex.
```

Commit the sources and generated files together. Edit root `plugin.json` and
`catalog.json`; regeneration replaces host manifests. Bump the plugin version
when releasing changed content. To refresh an installed plugin after edits,
regenerate and follow [the local update procedure](#update-installed-plugins-from-a-local-checkout).

New plugins are included automatically in lifecycle verification. Future MCP
servers, hooks, or host-specific components need explicit adapter support and
host verification.

A plugin with a `tiers.json` (none of the shipped plugins today; the retired `delegation` was one) also gets generated
subagent tiers: one Claude Code agent `agents/<tier>.md` per tier marked
`"subagent": true`, carrying its `model` and `effort`, and a host table at the
path named by `reference`, which tells each host how to start a tier. Codex
plugins can't ship agent definitions, so `routes.codex` (`spawn`, `same-model`
or `definitions`) selects the Codex instructions in that table. Model ids live
only in `tiers.json` and the generated files. In such a plugin, any
`agents/*.md` the generator doesn't produce is drift: `--check` fails and a
sync deletes it.

## Verify without changing your installed plugins

Development scripts require Python **3.10+**, with no third-party packages.
Lifecycle verification requires at least one supported host CLI (`codex`, `claude`,
or `agy`) on PATH; by default it verifies every available host and skips missing
ones, while an explicit `--hosts` still fails if any requested CLI is missing.
The tested versions are recorded in
[docs/verification.md](docs/verification.md); older releases may differ.

```sh
python3 scripts/verify_lifecycle.py --report "${XDG_CACHE_HOME:-$HOME/.cache}/rickdiculousli-tools/verification/plugin-verification.json"
# To target specific host(s), pass --hosts claude antigravity.
```

This registers the marketplace, discovers and installs every catalog plugin,
confirms enabled state, compares every committed plugin file with its installed
copy byte for byte (reporting missing, changed, and extra files), uninstalls the
plugins, and
removes the marketplace in disposable profiles. It fails if no supported host CLI
is available, if an explicitly requested CLI is missing, or on unsupported output
or incomplete stages. A JSON report retains command output
and any cleanup failures. Temporary profiles are deleted afterward.

Contributor instructions live in [AGENTS.md](AGENTS.md); Claude Code imports
that same file through [CLAUDE.md](CLAUDE.md).

## Retired

`delegation` and `long-horizon` were retired on 2026-10-15 and live under `retired/` with their
tests, fixtures and pilot notes; they are not in the marketplace and cannot be installed from it.
[buildermesh](https://github.com/rickdiculousli/buildermesh) replaces both: a lead thread owns one
spec, delegates to executors and routines over a NATS mesh, and results are recorded by git tree
hash (the idea `delegation` kept in its ledger). A goal that spanned sessions is now a long spec in
the same place as any other.

## License

[MIT](LICENSE).
