"""Tests for taxonomy_validator — the closed-vocabulary + dead-field guards."""

from __future__ import annotations

import io
import json

import pytest

import taxonomy_validator as tv


# ---- primitives ---------------------------------------------------------------


def test_normalise_strips_and_lowercases():
    assert tv.normalise("  FinTech ") == "fintech"
    assert tv.normalise(None) == ""


@pytest.mark.parametrize(
    "value",
    ["", "  ", "unknown", "N/A", "n/a", "None", "null", "-", "--", "TBD", "?", "."],
)
def test_is_junk_true(value):
    assert tv.is_junk(value)


@pytest.mark.parametrize("value", ["fintech", "ai", "series-a", "healthtech"])
def test_is_junk_false(value):
    assert not tv.is_junk(value)


def test_build_canonical_set_excludes_junk_and_normalises():
    result = tv.build_canonical_set(["FinTech", "unknown", "  HealthTech "])
    assert result == {"fintech", "healthtech"}


# ---- individual checks --------------------------------------------------------


def test_find_junk_values_returns_originals():
    assert tv.find_junk_values(["fintech", "n/a", ""]) == ["n/a", ""]


def test_find_duplicate_canonical_after_normalisation():
    dupes = tv.find_duplicate_canonical(["fintech", "FinTech", "healthtech"])
    assert dupes == ["fintech"]


def test_find_duplicate_canonical_none():
    assert tv.find_duplicate_canonical(["fintech", "healthtech"]) == []


def test_find_dead_fields():
    declared = ["sector", "stage", "target_market", "revenue_stage"]
    wired = ["sector", "stage"]
    assert tv.find_dead_fields(declared, wired) == ["target_market", "revenue_stage"]


def test_find_dead_fields_case_insensitive():
    assert tv.find_dead_fields(["Sector"], ["sector"]) == []


def test_find_dead_fields_all_wired():
    assert tv.find_dead_fields(["sector"], ["sector", "stage"]) == []


# ---- validate() orchestration -------------------------------------------------


def _clean_payload() -> dict:
    return {
        "canonical_slugs": ["fintech", "healthtech", "ai"],
        "entities": [
            {"id": "partner-1", "tags": ["fintech", "ai"]},
            {"id": "partner-2", "tags": ["healthtech"]},
        ],
        "intake_fields": ["sector", "stage"],
        "wired_fields": ["sector", "stage"],
    }


def test_validate_clean_payload_passes():
    report = tv.validate(_clean_payload())
    assert report.ok is True
    assert report.summary["tag_drift"] == 0
    assert report.summary["unused_canonical"] == 0


def test_validate_detects_tag_drift():
    payload = _clean_payload()
    payload["entities"].append({"id": "partner-3", "tags": ["blockchain"]})
    report = tv.validate(payload)
    assert report.ok is False
    assert report.summary["tag_drift"] == 1
    assert report.errors["tag_drift"] == [{"entity_id": "partner-3", "tag": "blockchain"}]


def test_validate_drift_is_case_insensitive():
    payload = _clean_payload()
    payload["entities"].append({"id": "p", "tags": ["FINTECH"]})
    report = tv.validate(payload)
    # FINTECH normalises to a canonical member -> no drift
    assert report.summary["tag_drift"] == 0


def test_validate_detects_junk_tags_on_entities():
    payload = _clean_payload()
    payload["entities"].append({"id": "partner-3", "tags": ["n/a", ""]})
    report = tv.validate(payload)
    assert report.ok is False
    assert report.summary["junk_tags"] == 2
    # junk tags are not also reported as drift
    assert report.summary["tag_drift"] == 0


def test_validate_detects_junk_in_canonical_list():
    payload = _clean_payload()
    payload["canonical_slugs"].append("unknown")
    report = tv.validate(payload)
    assert report.ok is False
    assert report.errors["junk_canonical"] == ["unknown"]


def test_validate_detects_duplicate_canonical():
    payload = _clean_payload()
    payload["canonical_slugs"].append("FinTech")
    report = tv.validate(payload)
    assert report.ok is False
    assert report.errors["duplicate_canonical"] == ["fintech"]


def test_validate_detects_dead_fields():
    payload = _clean_payload()
    payload["intake_fields"].append("target_market")
    report = tv.validate(payload)
    assert report.ok is False
    assert report.errors["dead_fields"] == ["target_market"]


def test_validate_unused_canonical_is_warning_not_error():
    payload = _clean_payload()
    payload["canonical_slugs"].append("agtech")  # matched by no entity
    report = tv.validate(payload)
    assert report.ok is True  # warning does not fail a non-strict run
    assert report.warnings["unused_canonical"] == ["agtech"]


def test_validate_unused_canonical_fails_under_strict():
    payload = _clean_payload()
    payload["canonical_slugs"].append("agtech")
    report = tv.validate(payload, strict=True)
    assert report.ok is False


def test_validate_empty_payload_is_ok():
    report = tv.validate({})
    assert report.ok is True
    assert report.summary["entities"] == 0


def test_report_to_dict_is_json_serialisable():
    report = tv.validate(_clean_payload())
    json.dumps(report.to_dict())  # must not raise


# ---- CLI ----------------------------------------------------------------------


def test_main_returns_zero_on_clean(tmp_path):
    p = tmp_path / "clean.json"
    p.write_text(json.dumps(_clean_payload()))
    assert tv.main([str(p)]) == 0


def test_main_returns_one_on_error(tmp_path, capsys):
    payload = _clean_payload()
    payload["intake_fields"].append("target_market")
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(payload))
    assert tv.main([str(p)]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "dead_fields" in out


def test_main_json_flag(tmp_path, capsys):
    p = tmp_path / "clean.json"
    p.write_text(json.dumps(_clean_payload()))
    assert tv.main([str(p), "--json"]) == 0
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["ok"] is True


def test_main_stdin(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_clean_payload())))
    assert tv.main(["-"]) == 0


def test_main_bad_path_returns_two(capsys):
    assert tv.main(["/no/such/file.json"]) == 2
    err = capsys.readouterr().err
    assert "could not read input" in err
