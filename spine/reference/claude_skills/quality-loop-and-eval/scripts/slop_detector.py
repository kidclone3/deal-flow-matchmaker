#!/usr/bin/env python3
"""Cheap pre-send guard for LLM slop, placeholders, and empty outputs.

Part of the Deal-flow Matchmaker `quality-loop-and-eval` skill. This is the
deterministic tripwire that runs *before* an outreach draft or match slate is
sent or surfaced to a human reviewer. It answers two questions the LLM cannot
be trusted to answer about its own output:

  1. Did the model leave tell-tale slop or unfilled placeholders in the text?
     (`detect_slop`) e.g. "As an AI...", "[INSERT company]", "{{first_name}}",
     "<name>", "TBD", "lorem ipsum". Shipping any of these to a real VC or
     corporate innovation lead burns credibility instantly.

  2. Did a section come back blank? (`has_empty_sections`) A "completed" output
     can silently contain `{content: "", visible: false}` sections. The
     fail-loud rule (pattern doc §9 pain point #3) says: surface the gap, never
     ship it quietly.

Stdlib only, Python 3.11+. Importable and runnable as a CLI:

    python slop_detector.py draft.txt            # scan a file for slop
    echo "As an AI, I..." | python slop_detector.py --json
    python slop_detector.py --help
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any, NamedTuple

__all__ = ["SlopMatch", "MARKERS", "detect_slop", "has_slop", "has_empty_sections"]


class SlopMatch(NamedTuple):
    """One detected slop marker and where it was found."""

    marker: str  # stable identifier for the kind of slop
    text: str  # the exact substring that matched
    start: int  # start offset in the scanned text
    end: int  # end offset in the scanned text


# Each entry is (marker_name, regex). Short alphabetic markers are word-boundary
# anchored so we don't fire on innocent substrings (e.g. "tbd" inside a longer
# token). Bracket/template markers are structural and matched literally.
# All patterns are compiled case-insensitive.
_MARKER_SPECS: list[tuple[str, str]] = [
    ("as_an_ai", r"as an ai"),
    ("insert_placeholder", r"\[insert"),
    ("lorem_ipsum", r"lorem ipsum"),
    ("tbd", r"\btbd\b"),
    ("placeholder", r"\bplaceholder\b"),
    ("angle_placeholder", r"<name>"),
    ("todo", r"\btodo\b"),
    # Unfilled mustache/handlebars-style templating left in the output, e.g.
    # "Hi {{first_name}}," — a merge field that never got merged.
    ("unfilled_template", r"\{\{[^{}]*\}\}"),
]

MARKERS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _MARKER_SPECS
]


def detect_slop(text: str) -> list[SlopMatch]:
    """Return every slop/placeholder marker found in ``text``.

    Case-insensitive. Results are sorted by position so the caller can point a
    human at the first offending span. An empty list means the text is clean of
    known slop (it does not mean the text is *good* — that is the LLM judge's
    job; this is only the cheap tripwire).
    """
    if not text:
        return []
    matches: list[SlopMatch] = []
    for name, pattern in MARKERS:
        for m in pattern.finditer(text):
            matches.append(SlopMatch(marker=name, text=m.group(0), start=m.start(), end=m.end()))
    matches.sort(key=lambda sm: (sm.start, sm.marker))
    return matches


def has_slop(text: str) -> bool:
    """True if ``text`` contains any slop marker. Convenience over ``detect_slop``."""
    return bool(detect_slop(text))


def _section_content(value: Any) -> str:
    """Extract the textual content of a section value.

    Accepts a raw string, or a dict shaped like ``{"content": ...}`` (the shape
    a per-section generator stores). Anything else is stringified.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("content", "") or "")
    return "" if value is None else str(value)


def has_empty_sections(sections: Any) -> list[str]:
    """Return the identifiers of sections whose content is blank/whitespace-only.

    This is the fail-loud check. ``sections`` may be:

      * a ``dict`` mapping section name -> content (str) or -> ``{"content": ...}``
      * a ``list`` of dicts, each carrying a name (``name``/``key``/``id``/
        ``section``) and a ``content`` field; nameless items fall back to their
        index
      * a ``list`` of ``(name, content)`` pairs

    An empty return list means every section has real content. A non-empty list
    is the gap you must surface (retry once on a fallback model, then flag) —
    never ship it as a silently-blank section.
    """
    empty: list[str] = []

    if isinstance(sections, dict):
        for name, value in sections.items():
            if not _section_content(value).strip():
                empty.append(str(name))
        return empty

    if isinstance(sections, (list, tuple)):
        for index, item in enumerate(sections):
            if isinstance(item, dict):
                name = (
                    item.get("name")
                    or item.get("key")
                    or item.get("id")
                    or item.get("section")
                    or index
                )
                content = _section_content(item)
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                name, raw = item
                content = _section_content(raw)
            else:
                name = index
                content = _section_content(item)
            if not content.strip():
                empty.append(str(name))
        return empty

    raise TypeError(f"sections must be a dict or list, got {type(sections).__name__}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="slop_detector",
        description="Detect LLM slop / unfilled placeholders in a draft (pre-send guard).",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="File to scan. Reads stdin when omitted.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit findings as JSON instead of human-readable text.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Exit code 1 when slop is found, 0 when clean."""
    args = _build_parser().parse_args(argv)
    text = open(args.path, encoding="utf-8").read() if args.path else sys.stdin.read()

    matches = detect_slop(text)

    if args.json:
        print(json.dumps([m._asdict() for m in matches], indent=2))
    elif not matches:
        print("clean: no slop markers found")
    else:
        print(f"{len(matches)} slop marker(s) found:")
        for m in matches:
            print(f"  [{m.marker}] {m.text!r} at {m.start}-{m.end}")

    return 1 if matches else 0


if __name__ == "__main__":
    raise SystemExit(main())
