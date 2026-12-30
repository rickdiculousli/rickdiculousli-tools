#!/usr/bin/env python3
"""Render a UI walkthrough JSON spec into a self-contained interactive HTML page."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ui_walkthrough import WalkthroughError, render_walkthrough  # noqa: E402
from ui_walkthrough.render import total_beats  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, help="Walkthrough JSON specification")
    parser.add_argument("-o", "--output", type=Path, help="HTML path (default: next to the JSON)")
    parser.add_argument("--beat", type=int, default=None, help="Freeze on a single 0-indexed beat for visual verification")
    parser.add_argument("--theme", choices=("dark", "light"), default=None, help="Override initial dark/light theme")
    parser.add_argument("--no-autoplay", action="store_true", help="Start paused on the initial beat")
    parser.add_argument(
        "--preview-dir",
        type=Path,
        default=None,
        help="Write frozen beat-0.html..beat-N.html snapshots into this directory for visual checking",
    )
    args = parser.parse_args(argv)

    if args.preview_dir is not None and (args.beat is not None or args.output is not None):
        print("--preview-dir cannot be combined with --beat or -o/--output", file=sys.stderr)
        return 1

    try:
        data = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        print(f"Cannot read {args.spec}: {error}", file=sys.stderr)
        return 1

    try:
        if args.preview_dir is not None:
            # Validate and render beat 0 before creating the preview directory
            first_html = render_walkthrough(data, initial_beat=0, autoplay=False, theme=args.theme)
            count = total_beats(data)
            rendered = [first_html] + [
                render_walkthrough(data, initial_beat=beat, autoplay=False, theme=args.theme)
                for beat in range(1, count)
            ]
            args.preview_dir.mkdir(parents=True, exist_ok=True)
            written: list[Path] = []
            for beat, html_doc in enumerate(rendered):
                target = args.preview_dir / f"beat-{beat}.html"
                target.write_text(html_doc, encoding="utf-8")
                written.append(target)
            for path in written:
                print(path)
            return 0

        initial_beat = 0 if args.beat is None else args.beat
        autoplay = False if (args.beat is not None or args.no_autoplay) else True
        html_doc = render_walkthrough(data, initial_beat=initial_beat, autoplay=autoplay, theme=args.theme)
    except WalkthroughError as error:
        print(f"{args.spec} has {len(error.errors)} problem(s); fix them and re-run:", file=sys.stderr)
        for message in error.errors:
            print(f"  {message}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"Cannot write preview files: {error}", file=sys.stderr)
        return 1

    output = args.output or args.spec.with_suffix(".html")
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(html_doc, encoding="utf-8")
    except OSError as error:
        print(f"Cannot write {output}: {error}", file=sys.stderr)
        return 1

    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
