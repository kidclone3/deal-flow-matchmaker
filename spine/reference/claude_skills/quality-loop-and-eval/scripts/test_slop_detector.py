"""Tests for slop_detector — the pre-send slop/placeholder/empty-section guard."""

import pytest

from slop_detector import (
    detect_slop,
    has_empty_sections,
    has_slop,
    main,
)


# --- clean text -----------------------------------------------------------

def test_clean_text_has_no_hits():
    text = (
        "Hi Dana, I lead partnerships at NIC. Your Series-A fintech focus lines "
        "up with Acme Ventures' ANZ thesis and their typical cheque size. Worth a "
        "15-minute call next week?"
    )
    assert detect_slop(text) == []
    assert has_slop(text) is False


def test_empty_string_is_clean():
    assert detect_slop("") == []
    assert has_slop("") is False


# --- each slop marker fires -----------------------------------------------

@pytest.mark.parametrize(
    "text,marker",
    [
        ("As an AI language model, I cannot browse.", "as_an_ai"),
        ("Reach out to [INSERT company name] soon.", "insert_placeholder"),
        ("Lorem ipsum dolor sit amet.", "lorem_ipsum"),
        ("Check size: TBD before the call.", "tbd"),
        ("This is a placeholder paragraph.", "placeholder"),
        ("Dear <name>, thanks for connecting.", "angle_placeholder"),
        ("TODO: personalise this opener.", "todo"),
    ],
)
def test_each_marker_is_detected(text, marker):
    matches = detect_slop(text)
    assert any(m.marker == marker for m in matches), f"expected {marker} in {matches}"


def test_detection_is_case_insensitive():
    assert any(m.marker == "as_an_ai" for m in detect_slop("AS AN Ai here"))
    assert any(m.marker == "lorem_ipsum" for m in detect_slop("LOREM IPSUM"))


def test_match_reports_position_and_text():
    text = "prefix TBD suffix"
    (match,) = [m for m in detect_slop(text) if m.marker == "tbd"]
    assert match.text.lower() == "tbd"
    assert text[match.start:match.end] == match.text


def test_word_boundary_avoids_false_positives():
    # "tbd"/"todo" as substrings inside real words must not fire.
    assert not any(m.marker == "tbd" for m in detect_slop("statbder is not a word but has tbd inside"[:12]))
    assert detect_slop("mastodon toddler") == []


def test_multiple_markers_sorted_by_position():
    text = "TODO: greet <name>. As an AI I note this is a placeholder."
    markers = [m.marker for m in detect_slop(text)]
    assert markers[0] == "todo"
    starts = [m.start for m in detect_slop(text)]
    assert starts == sorted(starts)


# --- unfilled template braces ---------------------------------------------

def test_unfilled_template_braces_detected():
    matches = detect_slop("Hi {{first_name}}, welcome to {{company}}.")
    tmpl = [m for m in matches if m.marker == "unfilled_template"]
    assert len(tmpl) == 2
    assert tmpl[0].text == "{{first_name}}"


def test_filled_text_without_braces_is_clean():
    assert not any(
        m.marker == "unfilled_template"
        for m in detect_slop("Hi Dana, welcome to Acme.")
    )


# --- empty-section detection (fail-loud) ----------------------------------

def test_empty_sections_dict_of_strings():
    sections = {"opener": "Hi Dana,", "value_prop": "   ", "cta": ""}
    assert set(has_empty_sections(sections)) == {"value_prop", "cta"}


def test_empty_sections_list_of_dicts_content_shape():
    sections = [
        {"name": "opener", "content": "Hi Dana,"},
        {"name": "match_rationale", "content": "", "visible": False},
        {"name": "cta", "content": "\n\t "},
    ]
    assert has_empty_sections(sections) == ["match_rationale", "cta"]


def test_all_sections_populated_returns_empty_list():
    sections = {"opener": "Hi", "body": "grounded pitch", "cta": "call?"}
    assert has_empty_sections(sections) == []


def test_empty_sections_list_of_pairs_and_index_fallback():
    assert has_empty_sections([("a", "x"), ("b", "  ")]) == ["b"]
    # nameless list items fall back to their index
    assert has_empty_sections(["filled", ""]) == ["1"]


def test_empty_sections_rejects_bad_type():
    with pytest.raises(TypeError):
        has_empty_sections(42)


# --- CLI ------------------------------------------------------------------

def test_cli_exit_codes(tmp_path, capsys):
    clean = tmp_path / "clean.txt"
    clean.write_text("Hi Dana, worth a quick call?", encoding="utf-8")
    assert main([str(clean)]) == 0

    dirty = tmp_path / "dirty.txt"
    dirty.write_text("As an AI, I drafted this {{name}}.", encoding="utf-8")
    assert main([str(dirty)]) == 1
    out = capsys.readouterr().out
    assert "slop marker" in out
