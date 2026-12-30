---
name: ui-walkthrough
description: Builds an interactive, animated HTML walkthrough explaining UI or layout changes through State -> Intent -> Morph beats. Use when showing structural UI changes, flows, or component tweaks visually in chat. Not for session audits (use audit-report).
---

Without this, an agent draws static diagrams or flat same-shape callouts over UI boxes, invents generic colors instead of the project's tokens, jumps between states without explaining why first, and leaves throwaway HTML scripts behind.

`<skill-dir>` below means the directory containing this `SKILL.md`.

## Visual grammar

Keep the **UI blueprint plane** and the **annotation plane** unmistakable:

- **UI blueprint plane (flat, rectilinear):** abstract bounding boxes (`container < card < detail`), dashed landing `ghosts`, and thin dotted `move_arrows` showing *what moves where*.
- **Annotation plane (lifted, tactile):** compact, tilted note scraps (`notes`) + painterly brush pointers (`paint_arrows`) tying each note to the exact UI piece it explains. Never size or align a note scrap to match the footprint of the box underneath it.
- **Intent beats (`→ WHY`):** dim non-involved boxes (`dim` / `dim_upper`), spotlight active targets (`spotlights` / `spot_action`), and overlay `notes` + `paint_arrows` on `states[i]` coordinates. The bundled engine handles the right-in / left-out choreography before morphing.

## Procedure

1. **Pull the project's real tokens.** Read the app's CSS/theme file and map its `dark` and `light` palette tokens into `theme` (token list in [reference/schema.md](reference/schema.md)). Never substitute generic colors when the app has its own palette.
2. **Design 2–6 States and one `→ WHY` Intent beat between every adjacent pair.** Keep box labels abstract and concise; include `micro_components` only when also showing a concrete component tweak.
3. **Write one JSON spec** in a temp directory (`mktemp -d`, honoring `$TMPDIR`) or a gitignored scratch directory (never `/tmp`, never tracked in git). Reference: [reference/schema.md](reference/schema.md) and worked example [reference/example-walkthrough.json](reference/example-walkthrough.json).
4. **Render the looping walkthrough and frozen preview beats** (Python 3.10+ stdlib only):

   ```sh
   out_dir=$(mktemp -d)
   python3 "<skill-dir>/scripts/render_walkthrough.py" "$out_dir/spec.json" -o "$out_dir/walkthrough.html"
   python3 "<skill-dir>/scripts/render_walkthrough.py" "$out_dir/spec.json" --preview-dir "$out_dir/beats"
   ```

   `--preview-dir` emits `beat-0.html..beat-N.html` frozen in the spec's default theme. Pass `--beat N --theme light -o "$out_dir/beat-N-light.html"` to inspect the opposite theme. Fix any JSON-path validation errors reported and re-run.
5. **Visually check every Intent beat and key State beats before showing the user.** When inline HTML tools are available, run `html_preview` on the frozen `beat-*.html` files (at `width: stage.width + 40`, default `728`, checking dark and at least one light beat) and inspect the PNGs for:
   - note scraps or shadows touching spotlighted titles or mirroring an underlying box's footprint;
   - painterly arrows missing their target or crossing unrelated text;
   - clipped labels, wrapped top-bar controls, or right-column headers colliding with the top-right mode badge (`y = 0..34`).
   Adjust coordinates in `spec.json` and re-render until every beat is clean.
6. **Show and clean up.** Render the looping `walkthrough.html` via `html_render` using `contentHeight` from `html_preview` (then delete `$out_dir`, since `html_render` embeds the page), or share the path to `walkthrough.html` and delete only `$out_dir/beats` and `spec.json` when no inline HTML renderer exists. Do not restate the rendered page in prose.
