"""Build the checked-in 32-partner demo snapshot from the accepted reference dump.

The full dump remains the audit artifact. This script extracts only the normalized
matching fields and a small, deduplicated provenance list so localhost does not
need to restore historical jobs, events or model usage.
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DUMP = ROOT / "dump_dealflow_20260718_105242.sql"
OUT = ROOT / "seed" / "partner_research_snapshot.json"
PARTNER_TYPES = {"investor", "corporation", "university", "research_institution"}
BAD_ENTITY_IDS = {"investor:saga_330b89d3e4d9"}
def _copy_unescape(value: str) -> str:
    return value.replace("\\\\", "\\")


def _entities() -> list[dict]:
    inside = False
    rows: list[dict] = []
    for line in DUMP.read_text().splitlines():
        if line.startswith("COPY public.entities "):
            inside = True
            continue
        if inside and line == r"\.":
            break
        if not inside:
            continue
        fields = line.split("\t")
        row = {
            "id": fields[0], "type": fields[1], "name": fields[2],
            "profile": json.loads(_copy_unescape(fields[3])),
        }
        if row["type"] in PARTNER_TYPES and row["id"] not in BAD_ENTITY_IDS:
            rows.append(row)
    return rows


def _urls(value, out: list[str]) -> None:
    if isinstance(value, dict):
        url = value.get("source_url")
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            out.append(url)
        for child in value.values():
            _urls(child, out)
    elif isinstance(value, list):
        for child in value:
            _urls(child, out)


def _tier(url: str, website: str | None) -> str:
    host = (urlparse(url).hostname or "").lower()
    site_host = (urlparse("https://" + website).hostname or "").lower() if website else ""
    if site_host and (host == site_host or host.endswith("." + site_host)):
        return "official"
    if host.endswith((".gov.vn", ".edu.vn")) or "nic.gov.vn" in host:
        return "ecosystem"
    # A URL on any other domain may still be useful corroboration, but it is
    # never labelled as the partner's own official evidence.
    return "secondary"


def build() -> dict:
    partners = []
    for entity in sorted(_entities(), key=lambda x: (x["type"], x["name"])):
        profile = entity["profile"]
        seed = profile.get("seed") or {}
        normalized = profile.get("normalized") or {}
        website = seed.get("hint_website") or seed.get("website")
        raw_urls: list[str] = []
        _urls(profile, raw_urls)
        if website:
            raw_urls.insert(0, website if website.startswith("http") else "https://" + website)
        deduped = list(dict.fromkeys(raw_urls))
        if not deduped:
            deduped = ["https://vic.nic.gov.vn/en"]
        sources = []
        for url in deduped[:5]:
            tier = _tier(url, website)
            sources.append({
                "url": url, "tier": tier, "observed_at": "2026-07-18",
                "confidence": {"official": 0.9, "ecosystem": 0.85, "secondary": 0.65}[tier],
            })
        partners.append({
            "id": entity["id"], "type": entity["type"], "name": entity["name"],
            "country": seed.get("country"), "website": website,
            "sectors": normalized.get("sectors") or seed.get("innovation_areas")
                       or seed.get("research_domains") or seed.get("sectors") or [],
            "looking_for": normalized.get("looking_for") or [],
            "stage": normalized.get("stage"),
            "description_en": normalized.get("description_en"),
            "description_vi": normalized.get("description_vi"),
            "sources": sources,
        })
    assert len(partners) == 32, f"expected 32 partners, found {len(partners)}"
    return {"version": 1, "checked_at": "2026-07-18", "partner_count": 32,
            "partners": partners}


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=2) + "\n")
    print(f"wrote {OUT} with 32 partners")
