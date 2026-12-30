"""Render a validated UI walkthrough JSON spec into self-contained HTML."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
from typing import Any

from .schema import WalkthroughError, validate

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z_]+\}\}")


def _safe_json(data: Any) -> str:
    """Serialize strict JSON safely for inline <script type='application/json'> embedding."""
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _theme_css(theme: dict[str, Any] | None) -> str:
    if not theme:
        return ""
    blocks: list[str] = []
    for mode, selector in (("dark", '#app[data-theme="dark"]'), ("light", '#app[data-theme="light"]')):
        palette = theme.get(mode)
        if not isinstance(palette, dict) or not palette:
            continue
        lines = [f"  --{key.replace('_', '-')}: {val.strip()};" for key, val in palette.items()]
        blocks.append(f"{selector} {{\n" + "\n".join(lines) + "\n}")
    return "\n".join(blocks)


def total_beats(spec: dict[str, Any]) -> int:
    states = spec.get("states") or []
    intents = spec.get("intents") or []
    return len(states) + len(intents)


def render_walkthrough(
    spec: Any,
    *,
    initial_beat: int = 0,
    autoplay: bool = True,
    theme: str | None = None,
) -> str:
    """Validate spec and return a complete, self-contained HTML document."""
    errors = validate(spec)
    if errors:
        raise WalkthroughError(errors)

    beat_count = total_beats(spec)
    if isinstance(initial_beat, bool) or not isinstance(initial_beat, int) or not (0 <= initial_beat < beat_count):
        raise WalkthroughError([f"--beat: expected integer 0..{beat_count - 1}, got {initial_beat!r}"])

    default_theme = (spec.get("theme") or {}).get("default") or "dark"
    chosen_theme = theme or default_theme
    if chosen_theme not in ("dark", "light"):
        raise WalkthroughError([f"--theme: expected 'dark' or 'light', got {chosen_theme!r}"])

    template = (TEMPLATES_DIR / "walkthrough.html").read_text(encoding="utf-8")
    css = (TEMPLATES_DIR / "walkthrough.css").read_text(encoding="utf-8")
    js = (TEMPLATES_DIR / "walkthrough.js").read_text(encoding="utf-8")

    config = {
        "initialBeat": initial_beat,
        "autoplay": bool(autoplay),
        "theme": chosen_theme,
    }

    replacements = {
        "{{TITLE}}": html.escape(spec["title"].strip(), quote=True),
        "{{CSS}}": css,
        "{{THEME_OVERRIDES}}": _theme_css(spec.get("theme")),
        "{{INITIAL_THEME}}": chosen_theme,
        "{{THEME_LABEL}}": "Light" if chosen_theme == "light" else "Dark",
        "{{SPEC_JSON}}": _safe_json(spec),
        "{{CONFIG_JSON}}": _safe_json(config),
        "{{JS}}": js,
    }
    # Single-pass substitution prevents spec strings like "{{JS}}" from double-interpolating
    return _PLACEHOLDER_RE.sub(lambda m: replacements.get(m.group(0), m.group(0)), template)
