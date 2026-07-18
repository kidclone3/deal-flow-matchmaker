"""Matchmaker plugin — the app's code-stage bodies, agent-stage handlers, and
named ports (spec §C/§F, Seam 1/2).

The platform imports this module at boot (``plugin: apps.matchmaker.plugin`` in
``app.yaml``); its module-level decorators register everything the generic
supervisor resolves by name. Handlers do the app-domain writes (entities / edges /
matches / the artifact blackboard) and return a declarative :class:`Advance` /
:class:`Reject` — the platform's DAG engine performs the queue-advance transaction
and reads the next stage from the manifest. So ``match``'s per-partner fan-out and
``verify``'s reject→retry are ordinary return values, not special cases.

Phase 4 keeps the deal-flow prompt/schema/domain bodies where they already live
(``spine.sagas`` / ``spine.outreach`` / ``spine.matcher``) and calls them from
here; Phase 5 inlines them into this module. The platform core (``spindle/``) stays
free of every deal-flow string either way.
"""
from __future__ import annotations

from spine import config, outreach, sagas
from spine.ids import slugify
from spine.matcher import rule_filter
from spine.matcher.llm_judge import (
    LlmJudgeMatcher,
    _candidate_view,
    _startup_view,
    build_rank_prompt,
)
from spindle import registry
from spindle.app.context import Advance, AgentStageHandler, Reject, StageCtx


class _Replay:
    """A pre-run RPC result — lets the ``match`` handler reuse the Matcher port's
    parse/map logic over data the supervisor already fetched (no second worker)."""

    __slots__ = ("success", "data")

    def __init__(self, data):
        self.success = True
        self.data = data


# ---------------------------------------------------------------- code stages

@registry.stage("link")
async def link(ctx: StageCtx) -> Advance:
    """Merge enrich + extract artifacts → upsert the entity (status='ready') and
    write relationship edges. Idempotent (R9). Terminal onboarding stage."""
    ent = await ctx.store.get_entity(ctx.target_id)
    enrichment = await ctx.store.get_artifact(ctx.saga_id, "enrich", ctx.target_id) or {}
    extraction = await ctx.store.get_artifact(ctx.saga_id, "extract", ctx.target_id) or {}

    profile = dict(enrichment)
    profile["seed"] = ent["profile"] if ent else {}
    profile["normalized"] = extraction
    await ctx.store.upsert_entity(ctx.target_id, ent["type"], ent["name"],
                                  profile=profile, status="ready")

    for rel in enrichment.get("relationships") or []:
        dst_name, kind = rel.get("dst_name"), rel.get("kind")
        if not dst_name or not kind:
            continue
        await ctx.store.upsert_edge(
            ctx.target_id, f"name:{slugify(dst_name)}", kind,
            dst_name=dst_name, dst_resolved=False,
            source_url=rel.get("source_url"), payload=rel,
        )
    return Advance(event_kind="EntityReady",
                   event_payload={"entity_id": ctx.target_id}, next_targets=[])


@registry.stage("filter")
async def filter_partners(ctx: StageCtx) -> Advance:
    """Permissive rule-filter (R2) over ready partners → candidate handful, then
    advance to the agent-backed ``match`` stage (or end if nothing passes)."""
    startup = await ctx.store.get_entity(ctx.target_id)
    norm = (startup["profile"].get("normalized") or {}) if startup else {}
    startup_view = {
        "sectors": norm.get("sectors"),
        "looking_for": norm.get("looking_for") or ["funding"],
        "stage": norm.get("stage"),
    }
    partners = await ctx.store.list_ready_partners()
    candidates = rule_filter(startup_view, partners)
    candidates.sort(key=lambda c: (c["low_confidence_filter"], not c["purpose_match"]))
    candidates = candidates[: config.MATCH_MAX_CANDIDATES]

    await ctx.store.record_artifact(
        ctx.saga_id, "filter",
        {"candidates": candidates,
         "stats": {"partners": len(partners), "passed": len(candidates)}},
        entity_id=ctx.target_id, target_id=ctx.target_id, trace_id=ctx.trace_id,
    )
    return Advance(
        event_kind="FilterCompleted",
        event_payload={"startup_id": ctx.target_id, "candidates": len(candidates)},
        next_targets=[ctx.target_id] if candidates else [],
    )


# ---------------------------------------------------------------- agent stages

@registry.agent_stage("enrich")
class EnrichStage(AgentStageHandler):
    """feynman web research → provenance-rich profile + relationships."""

    async def build_prompt(self, ctx: StageCtx) -> str:
        job = {"target_id": ctx.target_id, "saga_id": ctx.saga_id, "attempts": ctx.attempts}
        return await sagas.build_prompt("enrich", job, ctx.store)

    def validate(self, data) -> bool:
        return sagas.validate("enrich", data)

    async def persist_and_advance(self, ctx: StageCtx, data) -> Advance:
        await ctx.store.record_artifact(ctx.saga_id, "enrich", data,
                                        entity_id=ctx.target_id, target_id=ctx.target_id,
                                        trace_id=ctx.trace_id)
        return Advance(event_kind="Enriched", event_payload={"target_id": ctx.target_id})


@registry.agent_stage("extract")
class ExtractStage(AgentStageHandler):
    """feynman normalize → canonical sectors (R2) + inferred looking_for."""

    async def build_prompt(self, ctx: StageCtx) -> str:
        job = {"target_id": ctx.target_id, "saga_id": ctx.saga_id, "attempts": ctx.attempts}
        return await sagas.build_prompt("extract", job, ctx.store)

    def validate(self, data) -> bool:
        return sagas.validate("extract", data)

    async def persist_and_advance(self, ctx: StageCtx, data) -> Advance:
        await ctx.store.record_artifact(ctx.saga_id, "extract", data,
                                        entity_id=ctx.target_id, target_id=ctx.target_id,
                                        trace_id=ctx.trace_id)
        return Advance(event_kind="Extracted", event_payload={"target_id": ctx.target_id})


@registry.agent_stage("match")
class MatchStage(AgentStageHandler):
    """Agent-backed rank+explain via the ``matcher`` port (R12). Persist ranked
    matches, then fan out one ``draft`` job per top-k partner (Seam 2)."""

    async def build_prompt(self, ctx: StageCtx) -> str:
        self._startup = await ctx.store.get_entity(ctx.target_id)
        art = await ctx.store.get_artifact(ctx.saga_id, "filter", ctx.target_id) or {}
        cand_ids = [c["partner_id"] for c in art.get("candidates", [])]
        cands = [await ctx.store.get_entity(pid) for pid in cand_ids]
        self._candidates = [c for c in cands if c is not None]
        return build_rank_prompt(
            _startup_view(self._startup),
            [_candidate_view(c) for c in self._candidates],
            top_k=config.MATCH_TOP_K, retry=ctx.attempts > 1,
        )

    def validate(self, data) -> bool:
        return outreach.validate("rank", data)

    async def persist_and_advance(self, ctx: StageCtx, data) -> Advance:
        async def _runner(_prompt):
            return _Replay(data)

        matcher = ctx.port("matcher")(_runner, top_k=config.MATCH_TOP_K)
        scored = await matcher.rank(self._startup, self._candidates,
                                    {"retry": ctx.attempts > 1})
        top = scored[: config.MATCH_TOP_K]
        if not top:
            raise ValueError("match produced no ranked candidates")  # retryable
        for m in top:
            await ctx.store.upsert_match(
                startup_id=ctx.target_id, partner_id=m.partner_id,
                composite=m.composite, semantic=m.semantic,
                sector_overlap=m.sector_overlap, rationale_en=m.rationale_en,
                rationale_vi=m.rationale_vi, trace_id=ctx.trace_id, status="ranked",
            )
        return Advance(
            event_kind="MatchesRanked",
            event_payload={"startup_id": ctx.target_id,
                           "partners": [m.partner_id for m in top]},
            next_targets=[m.partner_id for m in top],
        )


@registry.agent_stage("draft")
class DraftStage(AgentStageHandler):
    """Per-match bilingual draft (pi). Carries verify feedback on retry (R5)."""

    async def build_prompt(self, ctx: StageCtx) -> str:
        startup = await ctx.store.get_entity(ctx.subject_id)
        partner = await ctx.store.get_entity(ctx.target_id)
        match = await ctx.store.get_match(ctx.subject_id, ctx.target_id) or {}
        return outreach.draft_prompt(startup, partner, match,
                                     verify_feedback=ctx.retry_feedback,
                                     retry=ctx.attempts > 1)

    def validate(self, data) -> bool:
        return outreach.validate("draft", data)

    async def persist_and_advance(self, ctx: StageCtx, data) -> Advance:
        await ctx.store.set_match_draft(ctx.subject_id, ctx.target_id,
                                        data["draft_en"], data["draft_vi"])
        return Advance(event_kind="DraftReady",
                       event_payload={"partner_id": ctx.target_id})


@registry.agent_stage("verify")
class VerifyStage(AgentStageHandler):
    """Per-match verify (pi LLM-judge). pass → draft_ready + terminal; fail →
    Reject, which the DAG engine routes through the ``on_reject`` edge."""

    async def build_prompt(self, ctx: StageCtx) -> str:
        startup = await ctx.store.get_entity(ctx.subject_id)
        partner = await ctx.store.get_entity(ctx.target_id)
        match = await ctx.store.get_match(ctx.subject_id, ctx.target_id) or {}
        return outreach.verify_prompt(startup, partner, match, retry=ctx.attempts > 1)

    def validate(self, data) -> bool:
        return outreach.validate("verify", data)

    async def persist_and_advance(self, ctx: StageCtx, data) -> Advance | Reject:
        if data.get("pass"):
            await ctx.store.set_match_status(ctx.subject_id, ctx.target_id, "draft_ready")
            return Advance(event_kind="Verified",
                           event_payload={"partner_id": ctx.target_id}, next_targets=[])
        return Reject(feedback={"partner_id": ctx.target_id,
                                "issues": data.get("issues") or [],
                                "checks": data.get("checks")})


# ---------------------------------------------------------------- ports

# The Matcher is simply the first named port (spec §C): swap LlmJudgeMatcher for
# EmbeddingMatcher/GraphRagMatcher here with no saga change.
registry.port("matcher")(LlmJudgeMatcher)
