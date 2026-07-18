#!/usr/bin/env python3
"""Tag-vocabulary coverage check — the ``countGoalTagHits`` lesson, as a gate.

MES's single most recurring bug (pattern doc §9 pain #1) was tag-vocabulary
drift: a need would map to tag strings — "Mentorship", "Advisory" — that existed
in *zero* partner rows, so array-overlap matching silently returned nothing and
empty sections shipped to paying users. The failure is invisible at runtime: no
error, just no matches.

This script makes that failure loud and CI-catchable. Given

  * ``need_tag_map``   — need id -> the tag vocabulary it matches on, and
  * the tags actually present across your partner rows,

it asserts every mapped tag occurs in >= 1 partner row, and flags any *need*
whose tags are all dead (a need that can therefore never match anything).

Importable:  ``find_dead_tags(...)`` / ``coverage_report(...)``
Runnable:    ``python coverage_check.py coverage.json``  (exit 1 if dead tags)
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Iterable


def _norm(tag: str) -> str:
    return tag.strip().casefold()


def collect_present_tags(rows: Iterable[dict[str, Any]], fields: list[str]) -> set[str]:
    """Union of all tag values found in ``fields`` across partner ``rows``.

    Convenience for the common case where you have raw partner rows rather than a
    pre-computed tag set. Returns *normalised* tags.
    """
    present: set[str] = set()
    for row in rows:
        for field in fields:
            for tag in row.get(field) or []:
                present.add(_norm(tag))
    return present


def find_dead_tags(
    need_tag_map: dict[str, list[str]],
    present_tags: Iterable[str],
) -> list[str]:
    """Return the sorted, de-duplicated tags that occur in NO partner row.

    Comparison is case-insensitive; the returned strings preserve the first
    spelling seen in ``need_tag_map`` so the report is readable.
    """
    present = {_norm(t) for t in present_tags}
    dead: dict[str, str] = {}  # normalised -> first-seen original
    for tags in need_tag_map.values():
        for tag in tags:
            key = _norm(tag)
            if key not in present and key not in dead:
                dead[key] = tag
    return sorted(dead.values(), key=_norm)


def coverage_report(
    need_tag_map: dict[str, list[str]],
    present_tags: Iterable[str],
) -> dict[str, Any]:
    """Full structured report: dead tags, and needs that can never match.

    A need with at least one live tag can still match; a need whose tags are
    *all* dead is a silent hole in the funnel — surfaced separately because it
    is the more dangerous of the two.
    """
    present = {_norm(t) for t in present_tags}
    dead = find_dead_tags(need_tag_map, present)
    dead_norm = {_norm(t) for t in dead}

    starved_needs: list[str] = []
    for need, tags in need_tag_map.items():
        norm_tags = [_norm(t) for t in tags]
        if norm_tags and all(t in dead_norm for t in norm_tags):
            starved_needs.append(need)

    return {
        "ok": not dead,
        "dead_tags": dead,
        "starved_needs": sorted(starved_needs),
        "checked_tags": sum(len(v) for v in need_tag_map.values()),
        "present_tag_count": len(present),
    }


# --- CLI ----------------------------------------------------------------------

def _run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Assert every mapped tag occurs in >=1 partner row. "
            "Exit 1 if any tag is dead."
        )
    )
    parser.add_argument(
        "config",
        help=(
            'JSON: {"need_tag_map": {need: [tag,...]}, '
            'AND EITHER "present_tags": [tag,...] '
            'OR "partner_rows": [...] + "tag_fields": [field,...]}'
        ),
    )
    parser.add_argument("--json", action="store_true", help="emit report as JSON")
    args = parser.parse_args(argv)

    with open(args.config, encoding="utf-8") as fh:
        payload = json.load(fh)

    need_tag_map = payload.get("need_tag_map", {})
    if "present_tags" in payload:
        present = set(payload["present_tags"])
    else:
        present = collect_present_tags(
            payload.get("partner_rows", []),
            payload.get("tag_fields", []),
        )

    report = coverage_report(need_tag_map, present)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"Checked {report['checked_tags']} mapped tags against "
            f"{report['present_tag_count']} present tags."
        )
        if report["ok"]:
            print("OK — every mapped tag occurs in at least one partner row.")
        else:
            print(f"DEAD TAGS ({len(report['dead_tags'])}): "
                  + ", ".join(report["dead_tags"]))
            if report["starved_needs"]:
                print("Needs that can NEVER match (all tags dead): "
                      + ", ".join(report["starved_needs"]))

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(_run_cli())
