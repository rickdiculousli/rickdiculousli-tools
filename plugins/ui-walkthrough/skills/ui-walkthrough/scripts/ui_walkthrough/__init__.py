"""Validate and render structured JSON walkthrough specs into self-contained HTML."""

from .render import render_walkthrough
from .schema import WalkthroughError, validate

__all__ = ["WalkthroughError", "render_walkthrough", "validate"]
