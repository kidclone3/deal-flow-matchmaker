import json
from pathlib import Path
from urllib.parse import urlparse

import jsonschema
import pytest

from api.deterministic import rank
from api.research import MetadataParser
from api.security import normalize_email, validate_password

ROOT = Path(__file__).resolve().parent.parent


def test_partner_snapshot_has_exact_accepted_cohort_and_valid_provenance():
    snapshot = json.loads((ROOT / "seed/partner_research_snapshot.json").read_text())
    schema = json.loads((ROOT / "schemas/partner_snapshot.json").read_text())
    jsonschema.validate(snapshot, schema)

    counts = {}
    for partner in snapshot["partners"]:
        counts[partner["type"]] = counts.get(partner["type"], 0) + 1
        website_host = urlparse(
            partner["website"] if (partner.get("website") or "").startswith("http")
            else "https://" + (partner.get("website") or "")
        ).hostname
        for source in partner["sources"]:
            if source["tier"] == "official":
                source_host = urlparse(source["url"]).hostname
                assert website_host and (
                    source_host == website_host or source_host.endswith("." + website_host)
                )

    assert counts == {
        "corporation": 7,
        "investor": 20,
        "research_institution": 1,
        "university": 4,
    }


def test_deterministic_matcher_filters_by_goal_and_returns_explainable_top_five():
    startup = {
        "profile": {
            "founder": {"fields": {
                "goals": {"value": ["funding"]},
                "sectors": {"value": ["ai"]},
                "country": {"value": "Vietnam"},
                "stage": {"value": "seed"},
                "goal_details": {"value": {}},
            }},
            "normalized": {"looking_for": ["funding"], "sectors": ["ai"], "stage": "seed"},
        }
    }
    partners = []
    for i in range(7):
        partners.append({
            "id": f"investor:{i}", "type": "investor", "name": f"Investor {i}",
            "profile": {"seed": {"country": "Vietnam"},
                        "normalized": {"sectors": ["ai"], "stage": "seed"}},
        })
    partners.append({
        "id": "corporation:wrong", "type": "corporation", "name": "Wrong type",
        "profile": {"seed": {"country": "Vietnam"}, "normalized": {"sectors": ["ai"]}},
    })

    matches = rank(startup, partners)

    assert len(matches) == 5
    assert {item["partner"]["type"] for item in matches} == {"investor"}
    assert all(item["score_breakdown"]["goal_type"] == 30 for item in matches)
    assert all(item["rationale_vi"] and item["risk_vi"] for item in matches)
    assert all(0 <= item["confidence"] <= 1 for item in matches)


def test_metadata_parser_prefers_public_description():
    parser = MetadataParser()
    parser.feed(
        "<html><head><title>Green Loop</title>"
        '<meta property="og:description" content="Circular supply-chain software">'
        "</head></html>"
    )
    assert parser.title == "Green Loop"
    assert parser.description == "Circular supply-chain software"


def test_local_credentials_validation():
    assert normalize_email(" Founder@Startup.VN ") == "founder@startup.vn"
    assert validate_password("Founder123") == "Founder123"
    with pytest.raises(Exception):
        validate_password("password-only")
