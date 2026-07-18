"""Tests for pii_scan — the pre-commit PII gate.

Covers the spec matrix: clean text (no findings, exit 0), a real-looking email +
LinkedIn URL (findings, exit nonzero), synthetic/example.com allowlisted (no
finding), and a phone pattern.
"""
from __future__ import annotations

import pii_scan
from pii_scan import KIND_EMAIL, KIND_LINKEDIN, KIND_PHONE, scan_paths, scan_text


def _kinds(findings):
    return sorted(f.kind for f in findings)


def test_clean_text_has_no_findings():
    text = "This partner leads Series A deals in ANZ fintech.\nNo contact data here.\n"
    assert scan_text(text) == []


def test_real_email_is_flagged():
    findings = scan_text("Reach the founder at jane.doe@acme-industries.com today.")
    assert [f.kind for f in findings] == [KIND_EMAIL]
    assert findings[0].value == "jane.doe@acme-industries.com"
    assert findings[0].line == 1


def test_linkedin_profile_url_is_flagged():
    findings = scan_text("profile: https://www.linkedin.com/in/jane-doe-12345")
    assert [f.kind for f in findings] == [KIND_LINKEDIN]
    assert "linkedin.com/in/jane-doe-12345" in findings[0].value


def test_email_and_linkedin_together():
    text = (
        "Contact: bob@realcorp.io\n"
        "LinkedIn: linkedin.com/in/bob-smith\n"
    )
    findings = scan_text(text)
    assert _kinds(findings) == [KIND_EMAIL, KIND_LINKEDIN]
    # Line numbers are preserved for locating the offending row.
    lines = {f.kind: f.line for f in findings}
    assert lines[KIND_EMAIL] == 1
    assert lines[KIND_LINKEDIN] == 2


def test_synthetic_example_domain_is_allowlisted():
    findings = scan_text("test fixture user: someone@example.com")
    assert findings == []


def test_synthetic_subdomain_is_allowlisted():
    findings = scan_text("mail relay: no-reply@mail.example.org")
    assert findings == []


def test_custom_allowlist_domain_passes():
    text = "seed: qa@acme-sandbox.test"
    assert scan_text(text) != []  # not allowlisted by default
    assert scan_text(text, allowlist=["acme-sandbox.test"]) == []


def test_phone_pattern_is_flagged():
    for number in ("+61 2 9876 5432", "0412 345 678", "+1-555-123-4567"):
        findings = scan_text(f"call {number} to confirm")
        kinds = [f.kind for f in findings]
        assert KIND_PHONE in kinds, f"expected phone finding for {number!r}"


def test_iso_date_is_not_a_phone():
    assert scan_text("scheduled for 2026-07-18 in the morning") == []


def test_short_number_is_not_a_phone():
    # Order counts, prices, small ids must not trip the gate.
    assert scan_text("we matched 12 partners across 3 sectors") == []


def test_scan_paths_reports_file_and_line(tmp_path):
    f = tmp_path / "seed.sql"
    f.write_text(
        "-- header\n"
        "INSERT INTO partners (email) VALUES ('carol@venturefund.co');\n",
        encoding="utf-8",
    )
    findings = scan_paths([str(f)])
    assert len(findings) == 1
    assert findings[0].kind == KIND_EMAIL
    assert findings[0].path == str(f)
    assert findings[0].line == 2


def test_scan_paths_skips_unreadable(tmp_path):
    missing = tmp_path / "nope.txt"
    # No exception; just no findings for a path that cannot be read.
    assert scan_paths([str(missing)]) == []


def test_cli_exit_zero_on_clean_file(tmp_path):
    f = tmp_path / "clean.md"
    f.write_text("A grounded outreach draft with no contact data.\n", encoding="utf-8")
    assert pii_scan.main([str(f)]) == 0


def test_cli_exit_nonzero_on_pii(tmp_path):
    f = tmp_path / "dirty.csv"
    f.write_text("name,email\nJane,jane@realcorp.io\n", encoding="utf-8")
    assert pii_scan.main([str(f)]) == 1


def test_cli_allowlisted_file_exits_zero(tmp_path):
    f = tmp_path / "fixture.csv"
    f.write_text("name,email\nJane,jane@example.com\n", encoding="utf-8")
    assert pii_scan.main([str(f)]) == 0
