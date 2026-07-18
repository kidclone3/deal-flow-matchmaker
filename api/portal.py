"""Founder portal API: auth, owned profile, research, matching and intro review."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from api import deterministic
from api.portal_data import (
    add_research_result, as_json, confirm_profile, latest_research, owned_entity,
    profile_payload, save_founder_profile,
)
from api.portal_models import Credentials, IntroRequestCreate, IntroRequestReview, ProfileUpdate
from api.research import fetch_website_metadata
from api.security import (
    AuthUser, current_user, end_session, hash_password, normalize_email,
    require_csrf, require_founder, require_operator, start_session, verify_password,
)
from spine import config

router = APIRouter(prefix="/api/v1")


def _user_payload(user: AuthUser, csrf: str | None = None) -> dict:
    out = {"id": str(user.id), "email": user.email, "role": user.role}
    if csrf:
        out["csrf_token"] = csrf
    return out


@router.post("/auth/register", status_code=201)
async def register(body: Credentials, request: Request, response: Response):
    email = normalize_email(body.email)
    password_hash = await hash_password(body.password)
    user_id = uuid.uuid4()
    try:
        await request.app.state.store.pool.execute(
            "INSERT INTO users (id,email,password_hash,role) VALUES ($1,$2,$3,'founder')",
            user_id, email, password_hash,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "email đã được đăng ký")
    csrf = await start_session(request.app.state.store.pool, response, user_id)
    return _user_payload(AuthUser(user_id, email, "founder"), csrf)


@router.post("/auth/login")
async def login(body: Credentials, request: Request, response: Response):
    email = normalize_email(body.email)
    row = await request.app.state.store.pool.fetchrow(
        "SELECT id,email,password_hash,role FROM users WHERE lower(email)=$1", email,
    )
    if row is None or not await verify_password(row["password_hash"], body.password):
        raise HTTPException(401, "email hoặc mật khẩu không đúng")
    csrf = await start_session(request.app.state.store.pool, response, row["id"])
    return _user_payload(AuthUser(row["id"], row["email"], row["role"]), csrf)


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response,
                 _user: AuthUser = Depends(require_csrf)):
    await end_session(request.app.state.store.pool, request, response)


@router.get("/auth/me")
async def me(request: Request, user: AuthUser = Depends(current_user)):
    return _user_payload(user, request.cookies.get(config.CSRF_COOKIE))


@router.get("/founder/profile")
async def get_profile(request: Request, user: AuthUser = Depends(require_founder)):
    return profile_payload(await owned_entity(request.app.state.store.pool, user.id))


@router.patch("/founder/profile")
async def update_profile(body: ProfileUpdate, request: Request,
                         user: AuthUser = Depends(require_founder),
                         _csrf: AuthUser = Depends(require_csrf)):
    return await save_founder_profile(
        request.app.state.store.pool, user.id, body.model_dump(),
    )


@router.post("/founder/profile/confirm")
async def confirm_founder_profile(request: Request,
                                  user: AuthUser = Depends(require_founder),
                                  _csrf: AuthUser = Depends(require_csrf)):
    try:
        return await confirm_profile(request.app.state.store.pool, user.id)
    except ValueError:
        raise HTTPException(409, "hãy tạo hồ sơ trước")


@router.post("/founder/research", status_code=202)
async def start_research(request: Request, user: AuthUser = Depends(require_founder),
                         _csrf: AuthUser = Depends(require_csrf)):
    pool = request.app.state.store.pool
    entity = await owned_entity(pool, user.id)
    if entity is None:
        raise HTTPException(409, "hãy lưu hồ sơ trước khi research")
    run_id = uuid.uuid4()
    mode = "agent" if config.RESEARCH_MODE == "agent" else "snapshot"
    await pool.execute(
        "INSERT INTO founder_research_runs (id,startup_id,requested_by,mode,status) "
        "VALUES ($1,$2,$3,$4,'running')",
        run_id, entity["id"], user.id, mode,
    )
    if mode == "agent":
        saga_id = f"research:{run_id}"
        trace_id = f"run:{str(run_id).replace('-', '')[:12]}"
        await request.app.state.store.create_saga(
            saga_id, "onboarding", entity["id"], current_step="enrich", trace_id=trace_id,
        )
        await request.app.state.store.enqueue_job(
            saga_id, "enrich", target_id=entity["id"], agent="enricher",
            input_ref={"source": "founder_portal"}, trace_id=trace_id,
        )
        await pool.execute("UPDATE entities SET status='enriching',updated_at=now() WHERE id=$1", entity["id"])
        return {"id": str(run_id), "mode": mode, "status": "running",
                "message": "Agent research đã được đưa vào hàng đợi."}

    website = entity["profile"].get("seed", {}).get("hint_website")
    try:
        metadata = await fetch_website_metadata(website)
        result = {
            "mode": "snapshot", "checked_at": date.today().isoformat(),
            "summary": metadata.get("description") or metadata.get("title"),
            "suggestions": {
                "website_title": metadata.get("title"),
                "website_description": metadata.get("description"),
            },
            "sources": [{
                "url": metadata["url"], "tier": "official",
                "observed_at": date.today().isoformat(), "confidence": 0.8,
            }],
        }
        updated = await add_research_result(pool, user.id, run_id, result, 1)
        return {"id": str(run_id), "mode": mode, "status": "completed", "profile": updated}
    except Exception as exc:
        result = {
            "mode": "snapshot", "checked_at": date.today().isoformat(),
            "summary": "Không thể đọc website; matching vẫn dùng dữ liệu founder đã xác nhận.",
            "suggestions": {}, "sources": [], "warning": str(exc),
        }
        updated = await add_research_result(pool, user.id, run_id, result, 0)
        return {"id": str(run_id), "mode": mode, "status": "completed",
                "warning": str(exc), "profile": updated}


@router.get("/founder/research/latest")
async def research_status(request: Request, user: AuthUser = Depends(require_founder)):
    pool = request.app.state.store.pool
    latest = await latest_research(pool, user.id)
    if latest is None:
        return None
    if latest["mode"] == "agent" and latest["status"] == "running":
        saga = await pool.fetchrow("SELECT status FROM saga_instances WHERE saga_id=$1", f"research:{latest['id']}")
        if saga and saga["status"] in {"done", "failed"}:
            status = "completed" if saga["status"] == "done" else "failed"
            await pool.execute(
                "UPDATE founder_research_runs SET status=$2,updated_at=now() WHERE id=$1",
                latest["id"], status,
            )
            latest["status"] = status
    latest["id"] = str(latest["id"])
    latest["requested_by"] = str(latest["requested_by"])
    return latest


async def _partner_rows(pool) -> list[dict]:
    rows = await pool.fetch(
        "SELECT id,type,name,profile FROM entities "
        "WHERE type <> 'startup' AND status='ready' AND profile ? 'snapshot'"
    )
    return [{**dict(row), "profile": as_json(row["profile"]) or {}} for row in rows]


@router.post("/founder/matches/run", status_code=202)
async def run_matches(request: Request, user: AuthUser = Depends(require_founder),
                      _csrf: AuthUser = Depends(require_csrf)):
    pool = request.app.state.store.pool
    entity = await owned_entity(pool, user.id)
    if entity is None or entity["status"] != "ready":
        raise HTTPException(409, "hãy review và xác nhận hồ sơ trước khi matching")
    results = deterministic.rank(entity, await _partner_rows(pool))
    trace_id = "fallback:" + uuid.uuid4().hex[:12]
    async with pool.acquire() as conn:
        async with conn.transaction():
            for item in results:
                await conn.execute(
                    "INSERT INTO matches (startup_id,partner_id,composite,semantic,sector_overlap,"
                    "rationale_en,rationale_vi,trace_id,status,mode,confidence,score_breakdown,risk_en,risk_vi) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'ranked','deterministic',$9,$10::jsonb,$11,$12) "
                    "ON CONFLICT (startup_id,partner_id) DO UPDATE SET composite=EXCLUDED.composite,"
                    "semantic=EXCLUDED.semantic,sector_overlap=EXCLUDED.sector_overlap,"
                    "rationale_en=EXCLUDED.rationale_en,rationale_vi=EXCLUDED.rationale_vi,"
                    "trace_id=EXCLUDED.trace_id,status='ranked',mode='deterministic',"
                    "confidence=EXCLUDED.confidence,score_breakdown=EXCLUDED.score_breakdown,"
                    "risk_en=EXCLUDED.risk_en,risk_vi=EXCLUDED.risk_vi,created_at=now()",
                    entity["id"], item["partner"]["id"], item["composite"], item["semantic"],
                    item["sector_overlap"], item["rationale_en"], item["rationale_vi"],
                    trace_id, item["confidence"], json.dumps(item["score_breakdown"]),
                    item["risk_en"], item["risk_vi"],
                )
    return {"trace_id": trace_id, "mode": "deterministic", "count": len(results)}


@router.get("/founder/matches")
async def founder_matches(request: Request, user: AuthUser = Depends(require_founder)):
    entity = await owned_entity(request.app.state.store.pool, user.id)
    if entity is None:
        return []
    rows = await request.app.state.store.pool.fetch(
        "SELECT m.*,p.name AS partner_name,p.type AS partner_type,p.profile AS partner_profile "
        "FROM matches m JOIN entities p ON p.id=m.partner_id WHERE m.startup_id=$1 "
        "ORDER BY m.composite DESC NULLS LAST", entity["id"],
    )
    out = []
    for row in rows:
        item = dict(row)
        item["partner_profile"] = as_json(item["partner_profile"]) or {}
        item["score_breakdown"] = as_json(item.get("score_breakdown"))
        out.append(item)
    return out


@router.get("/founder/matches/{match_id}")
async def founder_match(match_id: int, request: Request,
                        user: AuthUser = Depends(require_founder)):
    entity = await owned_entity(request.app.state.store.pool, user.id)
    row = await request.app.state.store.pool.fetchrow(
        "SELECT m.*,p.name AS partner_name,p.type AS partner_type,p.profile AS partner_profile "
        "FROM matches m JOIN entities p ON p.id=m.partner_id "
        "WHERE m.id=$1 AND m.startup_id=$2", match_id, entity["id"] if entity else "",
    )
    if row is None:
        raise HTTPException(404, "không tìm thấy match")
    item = dict(row)
    item["partner_profile"] = as_json(item["partner_profile"]) or {}
    item["score_breakdown"] = as_json(item.get("score_breakdown"))
    return item


@router.post("/founder/intro-requests", status_code=201)
async def create_intro_request(body: IntroRequestCreate, request: Request,
                               user: AuthUser = Depends(require_founder),
                               _csrf: AuthUser = Depends(require_csrf)):
    pool = request.app.state.store.pool
    entity = await owned_entity(pool, user.id)
    match = await pool.fetchrow(
        "SELECT id FROM matches WHERE id=$1 AND startup_id=$2",
        body.match_id, entity["id"] if entity else "",
    )
    if match is None:
        raise HTTPException(404, "match không thuộc hồ sơ của bạn")
    request_id = uuid.uuid4()
    try:
        row = await pool.fetchrow(
            "INSERT INTO intro_requests (id,startup_id,match_id,requested_by,founder_message) "
            "VALUES ($1,$2,$3,$4,$5) RETURNING *",
            request_id, entity["id"], body.match_id, user.id, body.founder_message,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "đã có yêu cầu giới thiệu cho match này")
    return dict(row)


@router.get("/founder/intro-requests")
async def list_intro_requests(request: Request, user: AuthUser = Depends(require_founder)):
    rows = await request.app.state.store.pool.fetch(
        "SELECT r.*,p.name AS partner_name,m.composite FROM intro_requests r "
        "JOIN matches m ON m.id=r.match_id JOIN entities p ON p.id=m.partner_id "
        "WHERE r.requested_by=$1 ORDER BY r.created_at DESC", user.id,
    )
    return [dict(row) for row in rows]


@router.get("/ops/intro-requests")
async def ops_intro_requests(request: Request, _user: AuthUser = Depends(require_operator)):
    rows = await request.app.state.store.pool.fetch(
        "SELECT r.*,u.email AS founder_email,s.name AS startup_name,p.name AS partner_name,"
        "m.composite FROM intro_requests r JOIN users u ON u.id=r.requested_by "
        "JOIN entities s ON s.id=r.startup_id JOIN matches m ON m.id=r.match_id "
        "JOIN entities p ON p.id=m.partner_id ORDER BY r.created_at DESC"
    )
    return [dict(row) for row in rows]


@router.patch("/ops/intro-requests/{request_id}")
async def review_intro_request(request_id: uuid.UUID, body: IntroRequestReview,
                               request: Request, user: AuthUser = Depends(require_operator),
                               _csrf: AuthUser = Depends(require_csrf)):
    row = await request.app.state.store.pool.fetchrow(
        "UPDATE intro_requests SET status=$2,review_note=$3,reviewed_by=$4,updated_at=now() "
        "WHERE id=$1 RETURNING *",
        request_id, body.status, body.review_note, user.id,
    )
    if row is None:
        raise HTTPException(404, "không tìm thấy intro request")
    return dict(row)


@router.get("/health")
async def portal_health(request: Request):
    pool = request.app.state.store.pool
    partner_count = await pool.fetchval(
        "SELECT count(*) FROM entities WHERE type <> 'startup' AND profile ? 'snapshot'"
    )
    return {
        "status": "ok", "database": "connected", "research_mode": config.RESEARCH_MODE,
        "agent_available": bool(os.environ.get("DEEPSEEK_API_KEY")),
        "partner_count": partner_count,
    }
