# Walkthrough JSON Schema (`version: 1`)

Top-level object fields:

| Field | Required | Meaning |
| --- | --- | --- |
| `version` | yes | Integer `1` |
| `title` | yes | Document title |
| `theme` | no | `{ "default": "dark" \| "light", "dark": {...}, "light": {...} }`. Partial overrides fall back to built-in monochrome defaults. Allowed keys: `bg`, `surface`, `surface_2`, `surface_3`, `border`, `border_strong`, `label`, `label_2`, `label_3`, `green`, `green_text`, `amber`, `amber_text`, `red`, `red_text`. `green`/`amber`/`red` drive bars, borders, tints, and spotlight rings (derived via `color-mix`); `*_text` sets legible label/badge ink. Values must be safe CSS color literals (`#hex`, named, `rgb/rgba/hsl/hsla/oklch/color-mix(...)`; no `url()` or `var()`). |
| `stage` | no | `{ "width": 688, "height": 424, "divider_x": 424, "left_label": "...", "right_label": "..." }`. Default `width` is `688` (renders at `stage.width + 40 = 728px` total frame width; valid `360..1200`), default `height` is `424` (`220..900`). Omit `divider_x` (or set `null`) for a single-column canvas with no vertical divider or right label. Safe area: header labels and the top-right mode badge (`~170px` wide at `right: 16, top: 8`) occupy `y = 0..34`; place boxes at `y >= 38` and keep `right_label` short when `divider_x` is set. |
| `boxes` | yes | Persistent morphing UI box registry: `[{ "id", "layer", "surface" }]`. `layer` controls stacking and title size (`container` = z `2` / 12px, `card` = z `8` / 11px, `detail` = z `10` / 11px; default `card`). `surface` (`surface`, `surface-2`, `dashed-green`, `dashed-amber`; fixed per box) sets base fill/border style. |
| `states` | yes | `2..6` state definitions (even beats `0, 2, 4, ...`) |
| `intents` | yes | Exactly `len(states) - 1` intermediary `→ WHY` beats (odd beats `1, 3, 5, ...`). `intents[i]` overlays `states[i]`'s layout (before morphing to `states[i+1]`). |
| `micro_components` | no | Optional real-token component preview strip below the stage: `[{ "title" (req), "badge", "badge_tone", "caption", "bar", "rows", "actions" }]` using the same sub-schemas as `states[i].boxes`. |

## Inline text formatting

`states[].caption`, `intents[].caption`, and `intents[].notes[].body` render `**bold**`, `*italic*`, and `` `code` `` safely as DOM nodes. All box fields (`title`, `body`, `rows`, `actions`) render as plain text.

## `states[i]`

- `label` (req): short rail button label (1–3 words)
- `caption` (req): bottom narrative line
- `badge`, `right_label`, `dwell_ms` (`>= 600`): optional overrides
- `boxes` (req): object keyed by box `id`. Omitting a registered box ID treats it as `hidden: true`.
  - Geometry: `x, y, w, h` (required unless `hidden: true`; setting them on a `hidden: true` box controls where it morphs from/to on adjacent states), optional `scale` (`(0, 2]`).
  - Content (stacks top-to-bottom in this order): `title` + `badge` (`badge_tone`: `neutral|green|amber|red`), `body` (`mono_body: true` for monospace), `cut_text` + `cut_badge` (renders as a bordered inset block; turns red with strikethrough and pill only when listed in `intents[i].mark_cut`), `placeholder` (dashed empty well), `bar` (`{ "segments": [{ "pct": 0..100, "tone": "neutral|green|amber|red", "label" }], "caption" }`), `rows` (vertical key/meta list `[{ "text" (req), "meta", "muted": bool }]`), `actions` (bottom horizontal button bar `[{ "label" (req), "id", "primary": bool }]`; `id` needed only when targeted by `spot_action`).
  - Overlays: `crossed_label` (draws a diagonal red X + centered pill over the box), `spot` (`neutral|green|amber|red`, steady-state focus ring; suppressed during Intent beats so `intents[i].spotlights` owns focus).
- `loop_arrows`: optional steady-state animated dashed arrows `[{ "path": "M ...", "tone": "neutral|green|amber|red" }]` (auto-adds arrowhead marker).

## `intents[i]` (overlays `states[i]` before morphing to `states[i+1]`)

All coordinates target `states[i]`'s layout.

- `caption` (req), `badge`, `dwell_ms` (`>= 600`): caption and mode pill
- `dim`: box IDs dimmed to background (`opacity: 0.14`)
- `dim_upper`: box IDs whose upper content dims while keeping bottom `actions` bright
- `dim_right_label`: boolean; dims `right_label` when notes float over the right column
- `mark_cut`: box IDs whose `cut_text` turns red with strikethrough + `cut_badge`
- `hide_placeholder` / `hide_body`: box IDs whose `placeholder` or `body` hides so `ghosts` sit cleanly in that space
- `spotlights`: `{ "<box_id>": "green" | "amber" | "red" }` — focus halo without changing `z-index`
- `spot_action`: `id` of an action button in `states[i]` to highlight with an amber ring
- `ghosts`: dashed landing slots `[{ "x", "y", "w", "h", "label" (supports `\n`), "tone": "green"|"amber" }]`
- `move_arrows`: flat blueprint paths `[{ "path": "M ...", "tone": "neutral|green|amber|red", "style": "dashed"|"solid"|"bracket" }]`. `dashed`/`solid` auto-append a geometric arrowhead; `bracket` draws an open grouping bracket with no arrowhead (e.g. `"M 401 226 L 411 226 L 411 380 L 401 380"`).
- `notes` (req, nonempty): lifted tilted dog-eared paper scraps `[{ "kicker" (req), "body" (req), "x", "y", "w" (req, `> 0`; height auto-fits text), "num" (int/str, defaults to `1..N`), "tone": "green"|"amber"|"red", "tilt": -8..8 (defaults to alternating `-1.3` / `1.3`) }]`.
- `paint_arrows` (req, nonempty): thick textured brush strokes tying each note to its target UI element: `[{ "path": "M ...", "head": "M x1 y1 L tipX tipY L x2 y2", "tone": "green"|"amber"|"red" }]`. `path` is the curved shaft from the note edge to the target; `head` is an open V stroke drawn at the tip (not an auto-marker) so it renders with the same painterly brush filter.
