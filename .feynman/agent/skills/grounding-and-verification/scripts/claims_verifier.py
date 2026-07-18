#!/usr/bin/env python3
"""Deterministic first-stage claims verifier for the Deal-flow Matchmaker.

Given a generated ``output_text`` (an outreach draft, a match rationale, a
report section) and a ``source_corpus`` (the concatenation of the partner row's
fields + the startup's intake + any cited research), this module flags factual
claims that do NOT trace back to the corpus:

  * numerals  -- money / percent / magnitude figures the model may have invented
  * proper nouns -- multi-word names (companies, programs, funds) it may have
    fabricated ("I saw you led the Acme Growth Fund round")

It is stage 1 of the two-stage verifier described in the pattern doc §2.2:
cheap, exact, and deliberately a little over-eager. Whatever it flags is handed
to an LLM adjudicator (stage 2) that fails closed -- only positively-confirmed
fabrications trigger a rewrite. So false positives here are acceptable; false
negatives (a fabrication that slips through) are the expensive failure.

Design invariants:
  * stdlib only, pure functions, importable and runnable as a CLI.
  * The result carries COUNTS and the flagged claim strings, but NEVER the
    source corpus -- see ``VerificationResult``. Telemetry that leaves the
    trusted server boundary must be counts-only (pattern doc §2.3): metadata
    can ride past a trust/tier boundary and leak gated or private content.

CLI:
    python claims_verifier.py OUTPUT_FILE CORPUS_FILE [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, asdict

# --- tolerances -------------------------------------------------------------
# A model that writes "1.2 million" over a source that says "1,150,000" has not
# hallucinated -- it has rounded. Allow a small relative slack so honest
# rounding does not generate noise for the adjudicator to clear.
REL_TOL = 0.05
ABS_TOL = 0.01

# --- proper-noun heuristics -------------------------------------------------
# Words that are frequently capitalised for reasons other than being a name
# (sentence starts, pronouns, articles). They never count as a "significant"
# name token, so "Our Partners" or "We recommend" don't seed a spurious claim.
STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "of", "for", "to", "in", "on", "at",
    "as", "with", "by", "we", "you", "i", "our", "your", "their", "this",
    "that", "these", "those", "is", "are", "was", "were", "it", "its", "they",
    "he", "she", "his", "her", "if", "when", "while", "so", "then", "please",
}
# Lowercase words allowed *inside* a multi-word name (e.g. "Bank of England").
CONNECTORS = {"of", "the", "and", "for", "&", "de", "van", "der"}


# ---------------------------------------------------------------------------
# Cleaning: strip non-factual digits/text before extraction.
# ---------------------------------------------------------------------------
_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_CODE_SPAN_RE = re.compile(r"`[^`]*`")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_CITATION_RE = re.compile(r"\[[\d,\s]+\]")


def _strip_non_factual(text: str) -> str:
    """Remove code, URLs and citation markers so their digits/words are not
    mistaken for claims. A ``[3]`` is a citation, not the number three; a URL
    path is not a fabricated figure."""
    text = _CODE_FENCE_RE.sub(" ", text)
    text = _CODE_SPAN_RE.sub(" ", text)
    text = _URL_RE.sub(" ", text)
    text = _CITATION_RE.sub(" ", text)
    return text


# ---------------------------------------------------------------------------
# Numerals
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(
    r"""
    (?P<currency>[$€£]\s?)?
    (?P<num>\d[\d,]*(?:\.\d+)?)
    (?P<suffix>\s*(?:%|percent\b|thousand\b|million\b|billion\b|mn\b|bn\b|[kmbx]\b))?
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _magnitude(suffix: str) -> float:
    s = suffix.strip().lower()
    if s in ("k", "thousand"):
        return 1e3
    if s in ("m", "mn", "million"):
        return 1e6
    if s in ("b", "bn", "billion"):
        return 1e9
    return 1.0  # bare number, %, x-multiplier


def _parse_numerals(text: str) -> list[tuple[str, float]]:
    """Return (raw_text, numeric_value) for every money/percent/magnitude
    numeral. ``$1.2M``, ``12%``, ``1,150,000`` and ``3.5x`` all normalise to a
    comparable float."""
    out: list[tuple[str, float]] = []
    for m in _NUM_RE.finditer(text):
        raw = m.group(0).strip()
        try:
            value = float(m.group("num").replace(",", ""))
        except ValueError:
            continue
        value *= _magnitude(m.group("suffix") or "")
        out.append((raw, value))
    return out


def _numeral_in_corpus(value: float, corpus_values: list[float]) -> bool:
    for c in corpus_values:
        if abs(value - c) <= max(REL_TOL * max(abs(value), abs(c)), ABS_TOL):
            return True
    return False


# ---------------------------------------------------------------------------
# Proper nouns (multi-word names)
# ---------------------------------------------------------------------------
# A run starting at a capitalised word, extending through further capitalised
# words or lowercase connectors.
_RUN_RE = re.compile(
    r"[A-Z][\w.&'\-]*(?:\s+(?:of|the|and|for|&|de|van|der|[A-Z][\w.&'\-]*))*"
)


def _significant_tokens(run: str) -> list[str]:
    """Name tokens that carry identity -- capitalised and not a stopword."""
    toks = run.split()
    return [t for t in toks if t[:1].isupper() and t.lower() not in STOPWORDS]


def _trim(run: str) -> str:
    """Drop leading/trailing stop/connector words so 'Our Acme Fund and' ->
    'Acme Fund'."""
    toks = run.split()
    while toks and toks[0].lower() in STOPWORDS | CONNECTORS:
        toks.pop(0)
    while toks and toks[-1].lower() in STOPWORDS | CONNECTORS:
        toks.pop()
    return " ".join(toks)


def _extract_proper_nouns(text: str) -> list[str]:
    """Multi-word proper nouns: at least two identity-bearing capitalised
    tokens. Single-word capitals (Sydney, NIC) are left to a different check --
    they are too ambiguous for this stage."""
    found: list[str] = []
    for m in _RUN_RE.finditer(text):
        run = _trim(m.group(0))
        if len(_significant_tokens(run)) >= 2:
            found.append(run)
    return found


def _normalise(text: str) -> str:
    """Lowercase, drop punctuation, collapse whitespace -- for substring
    containment that ignores casing and stray punctuation."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Claim:
    text: str
    kind: str  # "numeral" | "proper_noun"


@dataclass
class VerificationResult:
    """Structured verdict. Deliberately holds NO copy of the source corpus --
    only counts and the flagged claim strings, so it is safe to persist as
    telemetry that may cross a trust/tier boundary (pattern doc §2.3)."""

    flagged: list[Claim] = field(default_factory=list)
    numerals_checked: int = 0
    proper_nouns_checked: int = 0

    @property
    def numeral_flags(self) -> int:
        return sum(1 for c in self.flagged if c.kind == "numeral")

    @property
    def proper_noun_flags(self) -> int:
        return sum(1 for c in self.flagged if c.kind == "proper_noun")

    @property
    def total_flags(self) -> int:
        return len(self.flagged)

    @property
    def is_grounded(self) -> bool:
        return not self.flagged

    def counts(self) -> dict[str, int]:
        """Counts-only view -- this is what you persist as telemetry."""
        return {
            "numerals_checked": self.numerals_checked,
            "proper_nouns_checked": self.proper_nouns_checked,
            "numeral_flags": self.numeral_flags,
            "proper_noun_flags": self.proper_noun_flags,
            "total_flags": self.total_flags,
        }

    def to_dict(self) -> dict:
        return {"flagged": [asdict(c) for c in self.flagged], **self.counts()}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def verify_claims(output_text: str, source_corpus: str) -> VerificationResult:
    """Flag numerals and multi-word proper nouns in ``output_text`` that do not
    appear in ``source_corpus``. Stage 1 of the two-stage verifier: exact,
    corpus-free result, over-eager by design."""
    cleaned = _strip_non_factual(output_text)

    corpus_values = [v for _, v in _parse_numerals(source_corpus)]
    norm_corpus = _normalise(source_corpus)

    result = VerificationResult()

    for raw, value in _parse_numerals(cleaned):
        result.numerals_checked += 1
        if not _numeral_in_corpus(value, corpus_values):
            result.flagged.append(Claim(text=raw, kind="numeral"))

    seen: set[str] = set()
    for name in _extract_proper_nouns(cleaned):
        key = _normalise(name)
        if not key or key in seen:
            continue
        seen.add(key)
        result.proper_nouns_checked += 1
        if key not in norm_corpus:
            result.flagged.append(Claim(text=name, kind="proper_noun"))

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output_file", help="File with the generated output.")
    parser.add_argument("corpus_file", help="File with the source corpus.")
    parser.add_argument("--json", action="store_true", help="Emit JSON.")
    args = parser.parse_args(argv)

    with open(args.output_file, encoding="utf-8") as f:
        output_text = f.read()
    with open(args.corpus_file, encoding="utf-8") as f:
        source_corpus = f.read()

    result = verify_claims(output_text, source_corpus)

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        c = result.counts()
        print(f"numerals checked : {c['numerals_checked']}")
        print(f"proper nouns     : {c['proper_nouns_checked']}")
        print(f"TOTAL FLAGS      : {c['total_flags']} "
              f"({c['numeral_flags']} numeral, {c['proper_noun_flags']} proper-noun)")
        for claim in result.flagged:
            print(f"  [{claim.kind}] {claim.text}")

    # Non-zero exit when anything is flagged, so this can gate a shell pipeline.
    return 1 if result.flagged else 0


if __name__ == "__main__":
    sys.exit(_main())
