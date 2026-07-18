"""Tests for coverage_check — the dead-tag gate."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import coverage_check as cc

HERE = Path(__file__).parent


def test_no_dead_tags_when_all_present():
    need_map = {"raise_capital": ["fintech", "seed"], "find_pilot": ["retail"]}
    present = ["fintech", "seed", "retail", "extra"]
    assert cc.find_dead_tags(need_map, present) == []


def test_dead_tag_detected():
    need_map = {"mentorship": ["advisory", "mentorship"], "capital": ["fintech"]}
    present = ["fintech"]
    dead = cc.find_dead_tags(need_map, present)
    assert dead == ["advisory", "mentorship"]  # sorted, both dead


def test_dead_tag_is_case_insensitive():
    need_map = {"a": ["FinTech"]}
    present = ["fintech"]
    assert cc.find_dead_tags(need_map, present) == []


def test_dead_tag_preserves_first_spelling():
    need_map = {"a": ["AI/ML"]}
    present = ["saas"]
    assert cc.find_dead_tags(need_map, present) == ["AI/ML"]


def test_report_flags_starved_need():
    # a need whose EVERY tag is dead can never match — flagged separately
    need_map = {
        "ok_need": ["fintech", "ghosttag"],   # has one live tag -> can match
        "dead_need": ["nope1", "nope2"],       # all dead -> starved
    }
    present = ["fintech"]
    report = cc.coverage_report(need_map, present)
    assert report["ok"] is False
    assert report["starved_needs"] == ["dead_need"]
    assert set(report["dead_tags"]) == {"ghosttag", "nope1", "nope2"}


def test_report_ok_when_clean():
    need_map = {"a": ["fintech"]}
    report = cc.coverage_report(need_map, ["fintech"])
    assert report["ok"] is True
    assert report["dead_tags"] == []
    assert report["starved_needs"] == []


def test_collect_present_tags_unions_fields_and_normalises():
    rows = [
        {"sector_tags": ["FinTech"], "capability_tags": ["GTM"]},
        {"sector_tags": ["saas"], "capability_tags": []},
    ]
    present = cc.collect_present_tags(rows, ["sector_tags", "capability_tags"])
    assert present == {"fintech", "gtm", "saas"}


def test_collect_present_tags_handles_missing_field():
    rows = [{"sector_tags": ["fintech"]}]  # no capability_tags key
    present = cc.collect_present_tags(rows, ["sector_tags", "capability_tags"])
    assert present == {"fintech"}


# --- CLI: exit code contract --------------------------------------------------

def _run_cli(payload: dict, tmp_path: Path):
    cfg = tmp_path / "cov.json"
    cfg.write_text(json.dumps(payload), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(HERE / "coverage_check.py"), str(cfg)],
        capture_output=True,
        text=True,
    )


def test_cli_exits_zero_when_clean(tmp_path):
    proc = _run_cli(
        {"need_tag_map": {"a": ["fintech"]}, "present_tags": ["fintech"]},
        tmp_path,
    )
    assert proc.returncode == 0
    assert "OK" in proc.stdout


def test_cli_exits_nonzero_on_dead_tags(tmp_path):
    proc = _run_cli(
        {"need_tag_map": {"a": ["ghost"]}, "present_tags": ["fintech"]},
        tmp_path,
    )
    assert proc.returncode == 1
    assert "DEAD TAGS" in proc.stdout


def test_cli_derives_present_tags_from_partner_rows(tmp_path):
    proc = _run_cli(
        {
            "need_tag_map": {"a": ["fintech"], "b": ["ghost"]},
            "partner_rows": [{"sector_tags": ["fintech"]}],
            "tag_fields": ["sector_tags"],
        },
        tmp_path,
    )
    assert proc.returncode == 1
    assert "ghost" in proc.stdout
