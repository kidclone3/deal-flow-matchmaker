#!/usr/bin/env python3
"""pii_scan — a pre-commit-style scanner for likely-real personal data.

Why this exists
---------------
The reference project (Market Entry Secrets) committed hundreds of real people's
contact details — emails, LinkedIn profile URLs, phone numbers — into a *public*
git repo and its history (see pattern doc §6.3 / pain point #4). For the Deal-flow
Matchmaker, which handles contact data for corporations, academics, and investors
under a government sponsor, that is a landmine. The cheapest durable defence is a
deterministic gate that runs before a commit and refuses when it spots real-looking
PII, so the mistake never reaches the tree in the first place.

The rule this enforces: real contact data never lives in the repo. Synthetic data
only (allowlisted synthetic domains such as ``example.com`` pass); real records are
loaded at runtime through a privileged path, never checked in.

Usage
-----
    python pii_scan.py path/to/file ...        # scan files, exit 1 if any PII
    python pii_scan.py --staged               # scan git-staged files
    python pii_scan.py --allow acme-test.com path/...   # extend synthetic allowlist
    git diff --cached --name-only | python pii_scan.py -   # read paths from stdin

Importable API
--------------
    scan_text(text, *, allowlist=None, path=None) -> list[Finding]
    scan_paths(paths, *, allowlist=None) -> list[Finding]

Findings are exact (deterministic); the LLM decides what to do about them, the
Python decides whether they are there. Stdlib only, Python 3.11+.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass

# Reserved, non-routable domains that are safe to commit (RFC 2606 + common test).
# Real contact data must never be committed; synthetic fixtures use these instead.
DEFAULT_ALLOWLIST: frozenset[str] = frozenset(
    {"example.com", "example.org", "example.net", "example.edu"}
)

EMAIL_RE = re.compile(
    r"(?<![\w.+-])"                      # not mid-token
    r"([A-Za-z0-9._%+-]+)"               # local part
    r"@"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"  # domain label
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+)"  # .tld (>=1 dot)
)

# linkedin.com/in/<slug> (and the /pub/ legacy form) — a public profile handle is PII.
LINKEDIN_RE = re.compile(
    r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/[A-Za-z0-9\-_%]+",
    re.IGNORECASE,
)

# Phone candidate: a run of digits/separators, digit-count filtered below to cut
# false positives (ISO dates have 8 digits; real numbers with a country/area code
# carry 9-15). We over-match here and validate by digit count for determinism.
PHONE_CANDIDATE_RE = re.compile(r"(?<![\w])(\+?\d[\d\s().\-]{6,}\d)(?![\w])")
MIN_PHONE_DIGITS = 9
MAX_PHONE_DIGITS = 15
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

KIND_EMAIL = "email"
KIND_LINKEDIN = "linkedin"
KIND_PHONE = "phone"


@dataclass(frozen=True)
class Finding:
    """One likely-PII hit. ``path`` is None when scanning raw text."""

    kind: str
    value: str
    line: int
    path: str | None = None

    def render(self) -> str:
        where = self.path if self.path is not None else "<text>"
        return f"{where}:{self.line}: {self.kind}: {self.value}"


def _norm_allowlist(allowlist: object) -> frozenset[str]:
    if allowlist is None:
        return DEFAULT_ALLOWLIST
    return frozenset(d.lower() for d in allowlist)


def _domain_allowlisted(domain: str, allowlist: frozenset[str]) -> bool:
    d = domain.lower()
    # Match the domain itself or any subdomain of an allowlisted domain
    # (mail.example.com is as synthetic as example.com).
    return any(d == a or d.endswith("." + a) for a in allowlist)


def _scan_line(line: str, lineno: int, allowlist: frozenset[str], path: str | None) -> list[Finding]:
    out: list[Finding] = []

    for m in EMAIL_RE.finditer(line):
        if _domain_allowlisted(m.group(2), allowlist):
            continue
        out.append(Finding(KIND_EMAIL, m.group(0), lineno, path))

    for m in LINKEDIN_RE.finditer(line):
        out.append(Finding(KIND_LINKEDIN, m.group(0), lineno, path))

    for m in PHONE_CANDIDATE_RE.finditer(line):
        raw = m.group(1)
        digits = sum(c.isdigit() for c in raw)
        if not (MIN_PHONE_DIGITS <= digits <= MAX_PHONE_DIGITS):
            continue
        if _ISO_DATE_RE.match(raw.strip()):
            continue
        out.append(Finding(KIND_PHONE, raw.strip(), lineno, path))

    return out


def scan_text(text: str, *, allowlist: object = None, path: str | None = None) -> list[Finding]:
    """Return all likely-PII findings in ``text``, with 1-based line numbers."""
    al = _norm_allowlist(allowlist)
    findings: list[Finding] = []
    for i, line in enumerate(text.splitlines(), start=1):
        findings.extend(_scan_line(line, i, al, path))
    return findings


def scan_paths(paths, *, allowlist: object = None) -> list[Finding]:
    """Scan each path; unreadable/binary files are skipped, not fatal."""
    al = _norm_allowlist(allowlist)
    findings: list[Finding] = []
    for p in paths:
        try:
            with open(p, "r", encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            # Binary blobs and unreadable paths carry no scannable text.
            continue
        findings.extend(scan_text(text, allowlist=al, path=str(p)))
    return findings


def _staged_paths() -> list[str]:
    import subprocess

    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        capture_output=True,
        text=True,
        check=False,
    )
    return [p for p in result.stdout.splitlines() if p.strip()]


def _read_stdin_paths() -> list[str]:
    return [line.strip() for line in sys.stdin if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pii_scan",
        description="Fail if likely-real PII (emails, LinkedIn URLs, phone numbers) is present.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Files to scan. Use '-' to read newline-separated paths from stdin.",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Scan git-staged files instead of positional paths.",
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="DOMAIN",
        help="Extra synthetic domain to allowlist (repeatable). example.* are always allowed.",
    )
    args = parser.parse_args(argv)

    if args.staged:
        paths = _staged_paths()
    elif args.paths == ["-"]:
        paths = _read_stdin_paths()
    else:
        paths = args.paths

    if not paths and not args.staged:
        parser.error("no paths given (pass files, --staged, or '-' for stdin)")

    allowlist = set(DEFAULT_ALLOWLIST) | {d.lower() for d in args.allow}
    findings = scan_paths(paths, allowlist=allowlist)

    for f in findings:
        print(f.render(), file=sys.stderr)

    if findings:
        print(
            f"\npii_scan: {len(findings)} likely-PII finding(s). "
            "Remove real contact data — use synthetic fixtures and load real records at runtime.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
