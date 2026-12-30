"""Schema validation for UI walkthrough JSON specifications."""

from __future__ import annotations

import math
import re
from typing import Any

VALID_LAYERS = ("container", "card", "detail")
VALID_TONES = ("neutral", "green", "amber", "red")
VALID_ACCENT_TONES = ("green", "amber", "red")
VALID_SURFACES = ("surface", "surface-2", "dashed-green", "dashed-amber")
VALID_THEMES = ("dark", "light")

# Strictly allow safe CSS color literals/functions (hex, named, rgb/hsl/hwb/lab/lch/oklab/oklch/color/color-mix)
_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_NAMED_COLOR = re.compile(r"^[a-zA-Z]{3,24}$")
_FUNC_COLOR = re.compile(
    r"^(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color|color-mix)\([#a-zA-Z0-9(),.%\s/+-]{1,96}\)$",
    re.IGNORECASE,
)
_DISALLOWED_CSS = re.compile(r"(?:url|image-set|expression|var|calc)\s*\(|[:;{}<>]|//", re.IGNORECASE)

# SVG path must begin with an explicit moveto command
SVG_PATH_SAFE = re.compile(r"^[Mm]\s*[0-9.+-][MmLlHhVvCcSsQqTtAaZz0-9.,\s+-]*$")

THEME_KEYS = (
    "bg",
    "surface",
    "surface_2",
    "surface_3",
    "border",
    "border_strong",
    "label",
    "label_2",
    "label_3",
    "green",
    "green_text",
    "amber",
    "amber_text",
    "red",
    "red_text",
)


class WalkthroughError(ValueError):
    """Raised when a walkthrough spec fails validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__(f"{len(errors)} validation error(s)")


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_safe_css_color(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    s = value.strip()
    if not s or len(s) > 112 or _DISALLOWED_CSS.search(s):
        return False
    return bool(_HEX_COLOR.fullmatch(s) or _NAMED_COLOR.fullmatch(s) or _FUNC_COLOR.fullmatch(s))


def _check_str(errors: list[str], value: Any, path: str, *, required: bool = True) -> None:
    if value is None and not required:
        return
    if not isinstance(value, str) or (required and not value.strip()):
        errors.append(f"{path}: expected nonempty string")


def _check_enum(
    errors: list[str],
    value: Any,
    allowed: tuple[str, ...],
    path: str,
    *,
    required: bool = False,
) -> None:
    if value is None:
        if required:
            errors.append(f"{path}: expected one of {', '.join(allowed)}")
        return
    if not isinstance(value, str) or value not in allowed:
        errors.append(f"{path}: expected one of {', '.join(allowed)}")


def _check_rect(errors: list[str], obj: dict[str, Any], path: str, *, required: bool = True) -> None:
    for key in ("x", "y", "w", "h"):
        if key not in obj:
            if required:
                errors.append(f"{path}.{key}: required number")
            continue
        val = obj[key]
        if not _is_num(val) or (key in ("w", "h") and val < 0):
            errors.append(f"{path}.{key}: expected valid finite number")


def _check_svg_path(errors: list[str], value: Any, path: str) -> None:
    if not isinstance(value, str) or not SVG_PATH_SAFE.fullmatch(value.strip()):
        errors.append(f"{path}: expected valid SVG path starting with M/m")


def _check_box_id_list(errors: list[str], value: Any, box_ids: set[str], path: str) -> None:
    if not isinstance(value, list):
        errors.append(f"{path}: expected list of box ids")
        return
    for i, bid in enumerate(value):
        if not isinstance(bid, str) or bid not in box_ids:
            errors.append(f"{path}[{i}]: unknown box id {bid!r}")


def _validate_theme(errors: list[str], theme: Any) -> None:
    if theme is None:
        return
    if not isinstance(theme, dict):
        errors.append("theme: expected object")
        return
    if "default" in theme:
        _check_enum(errors, theme["default"], VALID_THEMES, "theme.default", required=True)
    for mode in VALID_THEMES:
        palette = theme.get(mode)
        if palette is None:
            continue
        if not isinstance(palette, dict):
            errors.append(f"theme.{mode}: expected object")
            continue
        for key, val in palette.items():
            if key not in THEME_KEYS:
                errors.append(f"theme.{mode}.{key}: unknown token (allowed: {', '.join(THEME_KEYS)})")
            elif not _is_safe_css_color(val):
                errors.append(f"theme.{mode}.{key}: invalid CSS color literal")


def _validate_bar(errors: list[str], bar: Any, path: str) -> None:
    if bar is None:
        return
    if not isinstance(bar, dict):
        errors.append(f"{path}: expected object")
        return
    segs = bar.get("segments")
    if not isinstance(segs, list) or not segs:
        errors.append(f"{path}.segments: expected nonempty list")
    else:
        for i, seg in enumerate(segs):
            sp = f"{path}.segments[{i}]"
            if not isinstance(seg, dict):
                errors.append(f"{sp}: expected object")
                continue
            if not _is_num(seg.get("pct")) or seg["pct"] < 0 or seg["pct"] > 100:
                errors.append(f"{sp}.pct: expected finite number 0..100")
            _check_enum(errors, seg.get("tone"), VALID_TONES, f"{sp}.tone")
            _check_str(errors, seg.get("label"), f"{sp}.label", required=False)
    _check_str(errors, bar.get("caption"), f"{path}.caption", required=False)


def _validate_rows(errors: list[str], rows: Any, path: str) -> None:
    if rows is None:
        return
    if not isinstance(rows, list):
        errors.append(f"{path}: expected list")
        return
    for i, row in enumerate(rows):
        rp = f"{path}[{i}]"
        if not isinstance(row, dict):
            errors.append(f"{rp}: expected object")
            continue
        _check_str(errors, row.get("text"), f"{rp}.text")
        _check_str(errors, row.get("meta"), f"{rp}.meta", required=False)
        if "muted" in row and not isinstance(row["muted"], bool):
            errors.append(f"{rp}.muted: expected boolean")


def _validate_actions(errors: list[str], actions: Any, path: str) -> set[str]:
    action_ids: set[str] = set()
    if actions is None:
        return action_ids
    if not isinstance(actions, list):
        errors.append(f"{path}: expected list")
        return action_ids
    for i, act in enumerate(actions):
        ap = f"{path}[{i}]"
        if not isinstance(act, dict):
            errors.append(f"{ap}: expected object")
            continue
        _check_str(errors, act.get("label"), f"{ap}.label")
        aid = act.get("id")
        if aid is not None:
            _check_str(errors, aid, f"{ap}.id")
            if isinstance(aid, str) and aid.strip():
                action_ids.add(aid)
        if "primary" in act and not isinstance(act["primary"], bool):
            errors.append(f"{ap}.primary: expected boolean")
    return action_ids


def validate(data: Any) -> list[str]:
    """Return a list of JSON-path validation errors; empty list means valid."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["$: expected top-level JSON object"]

    version = data.get("version")
    if isinstance(version, bool) or version != 1:
        errors.append("version: expected integer 1")
    _check_str(errors, data.get("title"), "title")
    _validate_theme(errors, data.get("theme"))

    # Stage geometry
    stage_width = 688
    stage = data.get("stage")
    if stage is not None:
        if not isinstance(stage, dict):
            errors.append("stage: expected object")
        else:
            for dim, lo, hi in (("width", 360, 1200), ("height", 220, 900)):
                if dim in stage:
                    if not _is_num(stage[dim]) or not (lo <= stage[dim] <= hi):
                        errors.append(f"stage.{dim}: expected finite number {lo}..{hi}")
                    elif dim == "width":
                        stage_width = stage[dim]
            if "divider_x" in stage and stage["divider_x"] is not None:
                dx = stage["divider_x"]
                if not _is_num(dx) or dx <= 0 or dx >= stage_width:
                    errors.append(f"stage.divider_x: expected finite number in (0, {stage_width})")
            _check_str(errors, stage.get("left_label"), "stage.left_label", required=False)
            _check_str(errors, stage.get("right_label"), "stage.right_label", required=False)

    # Box registry
    raw_boxes = data.get("boxes")
    box_ids: set[str] = set()
    if not isinstance(raw_boxes, list) or not raw_boxes:
        errors.append("boxes: expected nonempty list")
    else:
        for i, box in enumerate(raw_boxes):
            bp = f"boxes[{i}]"
            if not isinstance(box, dict):
                errors.append(f"{bp}: expected object")
                continue
            bid = box.get("id")
            if not isinstance(bid, str) or not bid.strip():
                errors.append(f"{bp}.id: expected nonempty string")
            elif bid in box_ids:
                errors.append(f"{bp}.id: duplicate box id {bid!r}")
            else:
                box_ids.add(bid)
            _check_enum(errors, box.get("layer", "card"), VALID_LAYERS, f"{bp}.layer", required=True)
            _check_enum(errors, box.get("surface", "surface"), VALID_SURFACES, f"{bp}.surface", required=True)

    # States
    raw_states = data.get("states")
    state_count = 0
    state_action_ids: list[set[str]] = []
    if not isinstance(raw_states, list) or len(raw_states) < 2:
        errors.append("states: expected list of at least 2 states")
    else:
        state_count = len(raw_states)
        if state_count > 6:
            errors.append("states: at most 6 states supported so the rail stays readable")
        for si, st in enumerate(raw_states):
            sp = f"states[{si}]"
            actions_in_state: set[str] = set()
            state_action_ids.append(actions_in_state)
            if not isinstance(st, dict):
                errors.append(f"{sp}: expected object")
                continue
            _check_str(errors, st.get("label"), f"{sp}.label")
            _check_str(errors, st.get("caption"), f"{sp}.caption")
            _check_str(errors, st.get("badge"), f"{sp}.badge", required=False)
            _check_str(errors, st.get("right_label"), f"{sp}.right_label", required=False)
            if "dwell_ms" in st and (not _is_num(st["dwell_ms"]) or st["dwell_ms"] < 600):
                errors.append(f"{sp}.dwell_ms: expected finite number >= 600")
            layout = st.get("boxes")
            if not isinstance(layout, dict) or not layout:
                errors.append(f"{sp}.boxes: expected nonempty object keyed by box id")
            else:
                for bid, cfg in layout.items():
                    lp = f"{sp}.boxes.{bid}"
                    if bid not in box_ids:
                        errors.append(f"{lp}: unknown box id {bid!r}")
                        continue
                    if not isinstance(cfg, dict):
                        errors.append(f"{lp}: expected object")
                        continue
                    hidden = bool(cfg.get("hidden", False))
                    if "hidden" in cfg and not isinstance(cfg["hidden"], bool):
                        errors.append(f"{lp}.hidden: expected boolean")
                    _check_rect(errors, cfg, lp, required=not hidden)
                    _check_str(errors, cfg.get("title"), f"{lp}.title", required=False)
                    _check_str(errors, cfg.get("badge"), f"{lp}.badge", required=False)
                    _check_enum(errors, cfg.get("badge_tone"), VALID_TONES, f"{lp}.badge_tone")
                    _check_enum(errors, cfg.get("spot"), VALID_TONES, f"{lp}.spot")
                    _check_str(errors, cfg.get("body"), f"{lp}.body", required=False)
                    _check_str(errors, cfg.get("cut_text"), f"{lp}.cut_text", required=False)
                    _check_str(errors, cfg.get("cut_badge"), f"{lp}.cut_badge", required=False)
                    _check_str(errors, cfg.get("placeholder"), f"{lp}.placeholder", required=False)
                    _check_str(errors, cfg.get("crossed_label"), f"{lp}.crossed_label", required=False)
                    if "scale" in cfg and (not _is_num(cfg["scale"]) or cfg["scale"] <= 0 or cfg["scale"] > 2):
                        errors.append(f"{lp}.scale: expected finite number in (0, 2]")
                    if "mono_body" in cfg and not isinstance(cfg["mono_body"], bool):
                        errors.append(f"{lp}.mono_body: expected boolean")
                    _validate_bar(errors, cfg.get("bar"), f"{lp}.bar")
                    _validate_rows(errors, cfg.get("rows"), f"{lp}.rows")
                    aids = _validate_actions(errors, cfg.get("actions"), f"{lp}.actions")
                    if not hidden:
                        actions_in_state.update(aids)
            loops = st.get("loop_arrows")
            if loops is not None:
                if not isinstance(loops, list):
                    errors.append(f"{sp}.loop_arrows: expected list")
                else:
                    for li, arr in enumerate(loops):
                        ap = f"{sp}.loop_arrows[{li}]"
                        if not isinstance(arr, dict):
                            errors.append(f"{ap}: expected object")
                            continue
                        _check_svg_path(errors, arr.get("path"), f"{ap}.path")
                        _check_enum(errors, arr.get("tone", "green"), VALID_TONES, f"{ap}.tone", required=True)

    # Intermediary Intent beats (one between each adjacent pair of states)
    raw_intents = data.get("intents")
    expected_intents = max(0, state_count - 1)
    if not isinstance(raw_intents, list) or (state_count >= 2 and len(raw_intents) != expected_intents):
        errors.append(f"intents: expected list of {expected_intents} intent beat(s) (one between each pair of states)")
    else:
        for ii, intent in enumerate(raw_intents):
            ip = f"intents[{ii}]"
            if not isinstance(intent, dict):
                errors.append(f"{ip}: expected object")
                continue
            _check_str(errors, intent.get("caption"), f"{ip}.caption")
            _check_str(errors, intent.get("badge"), f"{ip}.badge", required=False)
            if "dwell_ms" in intent and (not _is_num(intent["dwell_ms"]) or intent["dwell_ms"] < 600):
                errors.append(f"{ip}.dwell_ms: expected finite number >= 600")

            _check_box_id_list(errors, intent.get("dim", []), box_ids, f"{ip}.dim")
            _check_box_id_list(errors, intent.get("dim_upper", []), box_ids, f"{ip}.dim_upper")
            _check_box_id_list(errors, intent.get("mark_cut", []), box_ids, f"{ip}.mark_cut")
            _check_box_id_list(errors, intent.get("hide_placeholder", []), box_ids, f"{ip}.hide_placeholder")
            _check_box_id_list(errors, intent.get("hide_body", []), box_ids, f"{ip}.hide_body")

            spot_action = intent.get("spot_action")
            if spot_action is not None:
                _check_str(errors, spot_action, f"{ip}.spot_action")
                if isinstance(spot_action, str) and ii < len(state_action_ids):
                    if spot_action not in state_action_ids[ii]:
                        errors.append(f"{ip}.spot_action: unknown action id {spot_action!r} in states[{ii}]")

            if "dim_right_label" in intent and not isinstance(intent["dim_right_label"], bool):
                errors.append(f"{ip}.dim_right_label: expected boolean")

            spots = intent.get("spotlights", {})
            if not isinstance(spots, dict):
                errors.append(f"{ip}.spotlights: expected object mapping box id to tone")
            else:
                for bid, tone in spots.items():
                    if bid not in box_ids:
                        errors.append(f"{ip}.spotlights.{bid}: unknown box id {bid!r}")
                    _check_enum(errors, tone, VALID_ACCENT_TONES, f"{ip}.spotlights.{bid}", required=True)

            ghosts = intent.get("ghosts", [])
            if not isinstance(ghosts, list):
                errors.append(f"{ip}.ghosts: expected list")
            else:
                for gi, gh in enumerate(ghosts):
                    gp = f"{ip}.ghosts[{gi}]"
                    if not isinstance(gh, dict):
                        errors.append(f"{gp}: expected object")
                        continue
                    _check_rect(errors, gh, gp)
                    _check_str(errors, gh.get("label"), f"{gp}.label")
                    _check_enum(errors, gh.get("tone", "green"), ("green", "amber"), f"{gp}.tone", required=True)

            move_arrows = intent.get("move_arrows", [])
            if not isinstance(move_arrows, list):
                errors.append(f"{ip}.move_arrows: expected list")
            else:
                for mi, ma in enumerate(move_arrows):
                    mp = f"{ip}.move_arrows[{mi}]"
                    if not isinstance(ma, dict):
                        errors.append(f"{mp}: expected object")
                        continue
                    _check_svg_path(errors, ma.get("path"), f"{mp}.path")
                    _check_enum(errors, ma.get("tone", "green"), VALID_TONES, f"{mp}.tone", required=True)
                    _check_enum(errors, ma.get("style", "dashed"), ("dashed", "solid", "bracket"), f"{mp}.style", required=True)

            notes = intent.get("notes")
            if not isinstance(notes, list) or not notes:
                errors.append(f"{ip}.notes: expected nonempty list of lifted note scraps")
            else:
                for ni, note in enumerate(notes):
                    np = f"{ip}.notes[{ni}]"
                    if not isinstance(note, dict):
                        errors.append(f"{np}: expected object")
                        continue
                    _check_str(errors, note.get("kicker"), f"{np}.kicker")
                    _check_str(errors, note.get("body"), f"{np}.body")
                    if "num" in note and not (isinstance(note["num"], (int, str)) and not isinstance(note["num"], bool)):
                        errors.append(f"{np}.num: expected integer or short string")
                    _check_enum(errors, note.get("tone", "amber"), VALID_ACCENT_TONES, f"{np}.tone", required=True)
                    for key in ("x", "y"):
                        if key not in note or not _is_num(note[key]):
                            errors.append(f"{np}.{key}: required finite number")
                    if "w" not in note or not _is_num(note["w"]) or note["w"] <= 0:
                        errors.append(f"{np}.w: required positive finite number")
                    if "tilt" in note and (not _is_num(note["tilt"]) or abs(note["tilt"]) > 8):
                        errors.append(f"{np}.tilt: expected finite number between -8 and 8 degrees")

            paints = intent.get("paint_arrows")
            if not isinstance(paints, list) or not paints:
                errors.append(f"{ip}.paint_arrows: expected nonempty list of painterly pointers connecting notes to targets")
            else:
                for pi, pa in enumerate(paints):
                    pp = f"{ip}.paint_arrows[{pi}]"
                    if not isinstance(pa, dict):
                        errors.append(f"{pp}: expected object")
                        continue
                    _check_svg_path(errors, pa.get("path"), f"{pp}.path")
                    _check_svg_path(errors, pa.get("head"), f"{pp}.head")
                    _check_enum(errors, pa.get("tone", "amber"), VALID_ACCENT_TONES, f"{pp}.tone", required=True)

    # Optional micro-components strip below stage
    micro = data.get("micro_components")
    if micro is not None:
        if not isinstance(micro, list):
            errors.append("micro_components: expected list")
        else:
            for i, mc in enumerate(micro):
                mp = f"micro_components[{i}]"
                if not isinstance(mc, dict):
                    errors.append(f"{mp}: expected object")
                    continue
                _check_str(errors, mc.get("title"), f"{mp}.title")
                _check_str(errors, mc.get("caption"), f"{mp}.caption", required=False)
                _check_str(errors, mc.get("badge"), f"{mp}.badge", required=False)
                _check_enum(errors, mc.get("badge_tone"), VALID_TONES, f"{mp}.badge_tone")
                _validate_bar(errors, mc.get("bar"), f"{mp}.bar")
                _validate_rows(errors, mc.get("rows"), f"{mp}.rows")
                _validate_actions(errors, mc.get("actions"), f"{mp}.actions")

    return errors
