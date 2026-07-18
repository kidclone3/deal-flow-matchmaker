"""Tests for the deterministic first-stage claims verifier."""

from claims_verifier import verify_claims

# A partner row + startup intake + cited research, concatenated. This is the
# only ground truth an outreach draft is allowed to reference.
CORPUS = (
    "Acme Ventures is a Series A investor based in Sydney. "
    "They have deployed 1,200,000 AUD across 12 portfolio companies. "
    "Portfolio includes Globex and Initech. "
    "The startup Northwind Labs builds carbon-accounting software."
)


def test_clean_grounded_output_has_zero_flags():
    output = (
        "Acme Ventures leads Series A rounds in Sydney and has deployed "
        "1.2 million AUD across 12 companies. We think Northwind Labs is a fit."
    )
    result = verify_claims(output, CORPUS)
    assert result.is_grounded
    assert result.total_flags == 0
    # Result must never carry the corpus -- telemetry is counts-only.
    assert not hasattr(result, "source_corpus")
    assert not hasattr(result, "corpus")


def test_hallucinated_figure_is_flagged():
    output = "Acme Ventures has deployed 5.5 million AUD this year."
    result = verify_claims(output, CORPUS)
    assert result.numeral_flags == 1
    assert any("5.5" in c.text for c in result.flagged)


def test_hallucinated_company_name_is_flagged():
    output = "We recommend connecting with Globex Capital in the near future."
    result = verify_claims(output, CORPUS)
    assert result.proper_noun_flags == 1
    assert any("Globex Capital" in c.text for c in result.flagged)


def test_citation_markers_urls_and_code_are_ignored():
    # 999999 lives inside a code span; the URL and [3] carry digits too.
    output = (
        "Acme Ventures [3] invested via https://acme.vc/fund-99 and the "
        "internal note `revenue=999999` confirms backing of 12 companies."
    )
    result = verify_claims(output, CORPUS)
    assert result.is_grounded, [c.text for c in result.flagged]


def test_rounding_tolerance_accepts_honest_rounding():
    corpus = "The fund manages 1,150,000 AUD."
    output = "The fund manages 1.2 million AUD."
    result = verify_claims(output, corpus)
    assert result.numeral_flags == 0


def test_counts_only_view_excludes_raw_strings():
    output = "Globex Capital committed 5.5 million AUD."
    counts = verify_claims(output, CORPUS).counts()
    # counts() is the persistable telemetry: numbers only, no flagged text.
    assert counts["total_flags"] == 2
    assert all(isinstance(v, int) for v in counts.values())
    assert "flagged" not in counts
