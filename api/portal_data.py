"""Database helpers and canonical profile representation for the founder portal."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spine.ids import entity_id

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "seed" / "partner_research_snapshot.json"
PROFILE_KEYS = (
    "company_name", "website", "country", "sectors", "stage", "goals",
    "problem", "solution", "target_customers", "traction", "team_size",
    "collaboration_ask", "goal_details",
)
DEFAULT_VISIBILITY = {
    "company_name": "public", "website": "public", "country": "public",
    "sectors": "public", "stage": "nic", "goals": "nic",
    "problem": "public", "solution": "public", "target_customers": "public",
    "traction": "nic", "team_size": "nic", "collaboration_ask": "nic",
    "goal_details": "nic",
}


def as_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


async def seed_partner_snapshot(pool) -> int:
    doc = json.loads(SNAPSHOT.read_text())
    async with pool.acquire() as conn:
        async with conn.transaction():
            for partner in doc["partners"]:
                profile = {
                    "seed": {
                        "country": partner["country"],
                        "hint_website": partner.get("website"),
                    },
                    "normalized": {
                        "sectors": partner["sectors"],
                        "looking_for": partner["looking_for"],
                        "stage": partner.get("stage"),
                        "description_en": partner.get("description_en"),
                        "description_vi": partner.get("description_vi"),
                    },
                    "snapshot": {
                        "checked_at": doc["checked_at"],
                        "sources": partner["sources"],
                    },
                }
                await conn.execute(
                    "INSERT INTO entities (id,type,name,profile,status) VALUES ($1,$2,$3,$4::jsonb,'ready') "
                    "ON CONFLICT (id) DO UPDATE SET type=EXCLUDED.type,name=EXCLUDED.name,"
                    "profile=EXCLUDED.profile || entities.profile || "
                    "jsonb_build_object('snapshot',EXCLUDED.profile->'snapshot'),"
                    "status='ready',updated_at=now()",
                    partner["id"], partner["type"], partner["name"], json.dumps(profile),
                )
    return doc["partner_count"]


async def ensure_operator(pool, email: str, password_hash: str) -> None:
    await pool.execute(
        "INSERT INTO users (id,email,password_hash,role) VALUES ($1,$2,$3,'nic_operator') "
        "ON CONFLICT DO NOTHING",
        uuid.uuid4(), email.strip().lower(), password_hash,
    )


async def owned_entity(pool, user_id: uuid.UUID):
    row = await pool.fetchrow(
        "SELECT e.id,e.name,e.status,e.profile,e.created_at,e.updated_at "
        "FROM entity_owners o JOIN entities e ON e.id=o.entity_id WHERE o.user_id=$1",
        user_id,
    )
    if row is None:
        return None
    out = dict(row)
    out["profile"] = as_json(out["profile"]) or {}
    return out


def profile_payload(entity: dict | None) -> dict:
    if entity is None:
        return {"entity_id": None, "status": "not_started", "values": {},
                "visibility": {}, "research": None, "updated_at": None}
    profile = entity.get("profile") or {}
    fields = profile.get("founder", {}).get("fields", {})
    return {
        "entity_id": entity["id"], "status": entity["status"],
        "values": {key: value.get("value") for key, value in fields.items()},
        "visibility": {key: value.get("visibility", "nic") for key, value in fields.items()},
        "research": profile.get("research"),
        "updated_at": entity.get("updated_at"),
    }


async def save_founder_profile(pool, user_id: uuid.UUID, payload: dict) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    current = await owned_entity(pool, user_id)
    if current:
        startup_id = current["id"]
        profile = current["profile"]
    else:
        startup_id = entity_id("startup", payload["company_name"])
        collision = await pool.fetchval("SELECT EXISTS(SELECT 1 FROM entities WHERE id=$1)", startup_id)
        if collision:
            startup_id = f"{startup_id}-{str(user_id)[:8]}"
        profile = {}

    fields = {}
    visibility = payload.get("visibility") or {}
    for key in PROFILE_KEYS:
        fields[key] = {
            "value": payload.get(key),
            "visibility": visibility.get(key, DEFAULT_VISIBILITY[key]),
            "source_type": "founder",
            "source_url": None,
            "confidence": 1.0,
            "observed_at": now,
            "confirmed_by_founder": True,
        }
    profile["founder"] = {"fields": fields}
    profile["seed"] = {
        "country": payload["country"], "hint_website": payload["website"],
        "sectors": payload["sectors"],
    }
    # Private fields stay visible to their founder but never enter the matcher or drafts.
    allowed = lambda key: fields[key]["visibility"] != "private"
    profile["normalized"] = {
        "sectors": payload["sectors"] if allowed("sectors") else [],
        "looking_for": payload["goals"] if allowed("goals") else [],
        "stage": payload.get("stage") if allowed("stage") else None,
        "description_en": payload["solution"] if allowed("solution") else None,
        "description_vi": payload["solution"] if allowed("solution") else None,
    }

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO entities (id,type,name,profile,status) VALUES ($1,'startup',$2,$3::jsonb,'draft') "
                "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name,profile=EXCLUDED.profile,"
                "status='draft',updated_at=now()",
                startup_id, payload["company_name"], json.dumps(profile),
            )
            await conn.execute(
                "INSERT INTO entity_owners (entity_id,user_id) VALUES ($1,$2) ON CONFLICT DO NOTHING",
                startup_id, user_id,
            )
            await conn.execute(
                "INSERT INTO profile_revisions (entity_id,actor_user_id,source_type,payload) "
                "VALUES ($1,$2,'founder',$3::jsonb)",
                startup_id, user_id, json.dumps(profile),
            )
    return profile_payload(await owned_entity(pool, user_id))


async def confirm_profile(pool, user_id: uuid.UUID) -> dict:
    entity = await owned_entity(pool, user_id)
    if entity is None:
        raise ValueError("profile missing")
    profile = entity["profile"]
    for field in profile.get("founder", {}).get("fields", {}).values():
        field["confirmed_by_founder"] = True
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE entities SET profile=$2::jsonb,status='ready',updated_at=now() WHERE id=$1",
                entity["id"], json.dumps(profile),
            )
            await conn.execute(
                "INSERT INTO profile_revisions (entity_id,actor_user_id,source_type,payload) "
                "VALUES ($1,$2,'founder_confirmed',$3::jsonb)",
                entity["id"], user_id, json.dumps(profile),
            )
    return profile_payload(await owned_entity(pool, user_id))


async def add_research_result(pool, user_id: uuid.UUID, run_id: uuid.UUID,
                              result: dict, source_count: int) -> dict:
    entity = await owned_entity(pool, user_id)
    if entity is None:
        raise ValueError("profile missing")
    profile = entity["profile"]
    profile["research"] = result
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE entities SET profile=$2::jsonb,status='needs_review',updated_at=now() WHERE id=$1",
                entity["id"], json.dumps(profile),
            )
            await conn.execute(
                "UPDATE founder_research_runs SET status='completed',source_count=$2,updated_at=now() "
                "WHERE id=$1", run_id, source_count,
            )
            await conn.execute(
                "INSERT INTO profile_revisions (entity_id,actor_user_id,source_type,payload) "
                "VALUES ($1,$2,'web_research',$3::jsonb)",
                entity["id"], user_id, json.dumps(profile),
            )
    return profile_payload(await owned_entity(pool, user_id))


async def latest_research(pool, user_id: uuid.UUID) -> dict | None:
    row = await pool.fetchrow(
        "SELECT r.* FROM founder_research_runs r JOIN entity_owners o ON o.entity_id=r.startup_id "
        "WHERE o.user_id=$1 ORDER BY r.created_at DESC LIMIT 1", user_id,
    )
    return dict(row) if row else None
