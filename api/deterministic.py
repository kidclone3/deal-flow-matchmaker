"""Transparent no-key matching fallback for the localhost founder demo."""
from __future__ import annotations

from typing import Any

from spine.matcher import normalize_sectors

GOAL_TYPES = {
    "funding": {"investor"},
    "corporate_pilot": {"corporation"},
    "rd_collaboration": {"university", "research_institution"},
}


def _value(profile: dict, key: str, default=None):
    return profile.get("founder", {}).get("fields", {}).get(key, {}).get("value", default)


def _stage_score(startup_stage: str | None, partner_stage: str | None) -> float:
    if not startup_stage or not partner_stage:
        return 8.0
    order = {"pre_seed": 0, "pre-seed": 0, "seed": 1, "early_stage": 1,
             "series_a": 2, "series_b": 3, "growth": 4}
    a, b = order.get(startup_stage.lower()), order.get(partner_stage.lower())
    if a is None or b is None:
        return 8.0
    return 15.0 if abs(a - b) <= 1 else 4.0


def rank(startup: dict, partners: list[dict[str, Any]]) -> list[dict]:
    profile = startup.get("profile") or {}
    norm = profile.get("normalized") or {}
    goals = list(norm.get("looking_for") or _value(profile, "goals", []))
    sectors = normalize_sectors(norm.get("sectors") or _value(profile, "sectors", []))
    country = _value(profile, "country", "")
    stage = norm.get("stage") or _value(profile, "stage")
    details = _value(profile, "goal_details", {}) or {}
    allowed = set().union(*(GOAL_TYPES.get(goal, set()) for goal in goals))
    scored = []

    for partner in partners:
        if partner["type"] not in allowed:
            continue
        pprofile = partner.get("profile") or {}
        pnorm = pprofile.get("normalized") or {}
        pseed = pprofile.get("seed") or {}
        psectors = normalize_sectors(pnorm.get("sectors") or [])
        overlap = sectors & psectors
        sector_score = 40.0 * (len(overlap) / len(sectors)) if sectors else 10.0
        type_score = 30.0
        if partner["type"] == "investor":
            eligibility = _stage_score(stage, pnorm.get("stage"))
        elif partner["type"] == "corporation":
            pilot = details.get("corporate_pilot") or {}
            eligibility = 8.0 + (4.0 if pilot.get("use_case") else 0.0) + (3.0 if pilot.get("kpi") else 0.0)
        else:
            research = details.get("rd_collaboration") or {}
            eligibility = 8.0 + (4.0 if research.get("domain") else 0.0) + (3.0 if research.get("trl") else 0.0)
        geography = 10.0 if country and country == pseed.get("country") else 7.0
        relationship = 0.0
        total = min(100.0, type_score + sector_score + eligibility + geography + relationship)
        available = sum([bool(goals), bool(sectors), bool(country), bool(stage or details)])
        confidence = available / 4
        shared = ", ".join(sorted(overlap)) if overlap else "chưa có sector giao nhau được xác nhận"
        risk_vi = ("Chưa có dữ liệu quan hệ ấm; NIC cần xác nhận mức độ quan tâm thực tế."
                   if overlap else "Sector chưa giao nhau rõ; cần NIC kiểm tra use case trước khi giới thiệu.")
        risk_en = ("No warm relationship data is available; NIC should confirm current interest."
                   if overlap else "Sector overlap is unclear; NIC should validate the use case first.")
        rationale_vi = (
            f"{partner['name']} phù hợp với mục tiêu {', '.join(goals)}. "
            f"Tín hiệu lĩnh vực: {shared}. Điểm được tạo bằng bộ quy tắc minh bạch ở chế độ local."
        )
        rationale_en = (
            f"{partner['name']} fits the founder goal(s): {', '.join(goals)}. "
            f"Sector signal: {shared}. This score was produced by the transparent local ruleset."
        )
        scored.append({
            "partner": partner, "composite": round(total, 2),
            "semantic": None,
            "sector_overlap": round(len(overlap) / len(sectors), 3) if sectors else None,
            "confidence": round(confidence, 2),
            "score_breakdown": {
                "goal_type": type_score, "sector": round(sector_score, 2),
                "eligibility": eligibility, "geography": geography,
                "relationship": relationship,
            },
            "rationale_vi": rationale_vi, "rationale_en": rationale_en,
            "risk_vi": risk_vi, "risk_en": risk_en,
        })
    return sorted(scored, key=lambda item: (-item["composite"], item["partner"]["name"]))[:5]
