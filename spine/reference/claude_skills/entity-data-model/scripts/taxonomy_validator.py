#!/usr/bin/env python3
"""Taxonomy + entity-tag validator for the Deal-flow Matchmaker.

Guards the two data-model failures that quietly break a matchmaker:

  1. Tag/label vocabulary drift (pattern doc pain #1). Array-overlap matching
     silently returns nothing when an entity carries a tag that isn't in the
     canonical vocabulary, or when a canonical tag exists in ZERO entity rows.
     Empty match slates then ship to users with no error.
  2. Dead intake fields (pattern doc pain #8). A field you collect from a
     startup but never wire into matching or generation is wasted user effort
     and a false promise. This flags declared-but-unwired fields.

The rule the checks enforce: the canonical slug list is a CLOSED set. Every
entity tag must be a member of it; every member should earn its place by
matching at least one entity; every intake field must be referenced by some
matching/generation config.

Pure, stdlib-only, Python 3.11+. Importable functions + a JSON-reading CLI.
Run `python taxonomy_validator.py --help`.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field

# Values that masquerade as data but carry no meaning. Curation must never let
# these become real tags or filter options (mirrors MES `curateValues` junk
# sentinels). Compared case-insensitively after stripping whitespace.
JUNK_SENTINELS: frozenset[str] = frozenset(
    {"", "unknown", "n/a", "na", "none", "null", "-", "--", "tbd", "?", "."}
)


def normalise(value: str | None) -> str:
    """Lower-case + strip. The one canonical form for comparing slugs/tags."""
    return (value or "").strip().lower()


def is_junk(value: str | None) -> bool:
    """True when a value is a junk sentinel (empty, 'unknown', 'n/a', ...)."""
    return normalise(value) in JUNK_SENTINELS


def build_canonical_set(canonical_slugs: list[str]) -> set[str]:
    """Normalised membership set, junk sentinels excluded.

    Junk in the canonical list itself is a separate finding; here we just want
    the set of legitimate slugs to test entity tags against.
    """
    return {normalise(s) for s in canonical_slugs if not is_junk(s)}


def find_junk_values(values: list[str]) -> list[str]:
    """Return the original (un-normalised) values that are junk sentinels."""
    return [v for v in values if is_junk(v)]


def find_duplicate_canonical(canonical_slugs: list[str]) -> list[str]:
    """Slugs that appear more than once after normalisation.

    A duplicated canonical slug means the vocabulary isn't actually canonical —
    two spellings ('research_institution' vs 'Research Institution') will each
    look valid but split matches across both forms.
    """
    seen: set[str] = set()
    dupes: list[str] = []
    for slug in canonical_slugs:
        if is_junk(slug):
            continue
        norm = normalise(slug)
        if norm in seen and norm not in dupes:
            dupes.append(norm)
        seen.add(norm)
    return dupes


def find_dead_fields(declared_fields: list[str], wired_fields: list[str]) -> list[str]:
    """Intake fields declared but never referenced by matching/generation.

    `wired_fields` is the union of every field name any matching rule or
    generation prompt actually consumes. Anything declared but not wired is a
    dead field (pain #8): don't collect it, or wire it.
    """
    wired = {normalise(f) for f in wired_fields}
    return [f for f in declared_fields if normalise(f) not in wired]


@dataclass
class TagFinding:
    entity_id: str
    tag: str


@dataclass
class Report:
    ok: bool = True
    strict: bool = False
    summary: dict[str, int] = field(default_factory=dict)
    errors: dict[str, list] = field(default_factory=dict)
    warnings: dict[str, list] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def validate(payload: dict, *, strict: bool = False) -> Report:
    """Validate a taxonomy payload. Shape:

    {
      "canonical_slugs": ["fintech", "healthtech", ...],
      "entities": [{"id": "partner-1", "tags": ["fintech", "ai"]}, ...],
      "intake_fields": ["sector", "stage", "target_market"],   # optional
      "wired_fields":  ["sector", "stage"]                     # optional
    }

    Errors (fail the run): tag drift, junk tags on entities, junk / duplicate
    canonical slugs, dead intake fields.
    Warnings (fail only with strict=True): canonical slugs matched by zero
    entities (dead tags — pain #1).
    """
    canonical_slugs: list[str] = payload.get("canonical_slugs", [])
    entities: list[dict] = payload.get("entities", [])
    intake_fields: list[str] = payload.get("intake_fields", [])
    wired_fields: list[str] = payload.get("wired_fields", [])

    canonical_set = build_canonical_set(canonical_slugs)

    tag_drift: list[TagFinding] = []
    junk_tags: list[TagFinding] = []
    used_norms: set[str] = set()

    for ent in entities:
        ent_id = str(ent.get("id", "<no-id>"))
        for tag in ent.get("tags", []):
            if is_junk(tag):
                junk_tags.append(TagFinding(ent_id, tag))
                continue
            norm = normalise(tag)
            used_norms.add(norm)
            if norm not in canonical_set:
                tag_drift.append(TagFinding(ent_id, tag))

    junk_canonical = find_junk_values(canonical_slugs)
    duplicate_canonical = find_duplicate_canonical(canonical_slugs)
    dead_fields = find_dead_fields(intake_fields, wired_fields)
    unused_canonical = sorted(canonical_set - used_norms)

    errors = {
        "tag_drift": [asdict(f) for f in tag_drift],
        "junk_tags": [asdict(f) for f in junk_tags],
        "junk_canonical": junk_canonical,
        "duplicate_canonical": duplicate_canonical,
        "dead_fields": dead_fields,
    }
    warnings = {"unused_canonical": unused_canonical}

    summary = {
        "entities": len(entities),
        "canonical_slugs": len(canonical_set),
        "tag_drift": len(tag_drift),
        "junk_tags": len(junk_tags),
        "junk_canonical": len(junk_canonical),
        "duplicate_canonical": len(duplicate_canonical),
        "dead_fields": len(dead_fields),
        "unused_canonical": len(unused_canonical),
    }

    has_errors = any(v for v in errors.values())
    has_warnings = any(v for v in warnings.values())
    ok = not has_errors and (not strict or not has_warnings)

    return Report(ok=ok, strict=strict, summary=summary, errors=errors, warnings=warnings)


def _load(path: str) -> dict:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a Deal-flow Matchmaker taxonomy + entity tags "
        "against a closed canonical slug list.",
    )
    parser.add_argument(
        "input",
        help="Path to a JSON payload (or '-' for stdin). Keys: canonical_slugs, "
        "entities, intake_fields, wired_fields.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings (unused canonical slugs) as failures too.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the full report as JSON instead of a text summary.",
    )
    args = parser.parse_args(argv)

    try:
        payload = _load(args.input)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: could not read input: {exc}", file=sys.stderr)
        return 2

    report = validate(payload, strict=args.strict)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        _print_text(report)

    return 0 if report.ok else 1


def _print_text(report: Report) -> None:
    s = report.summary
    status = "PASS" if report.ok else "FAIL"
    print(f"[{status}] {s['entities']} entities, {s['canonical_slugs']} canonical slugs")
    for kind, items in report.errors.items():
        if not items:
            continue
        print(f"  error  {kind} ({len(items)}):")
        for item in items[:20]:
            print(f"    - {item}")
        if len(items) > 20:
            print(f"    ... and {len(items) - 20} more")
    for kind, items in report.warnings.items():
        if not items:
            continue
        print(f"  warn   {kind} ({len(items)}): {', '.join(map(str, items[:20]))}")


if __name__ == "__main__":
    raise SystemExit(main())
