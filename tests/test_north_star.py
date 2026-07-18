import os

import pytest
import pytest_asyncio

from tests.harness import db as hdb

pytestmark = pytest.mark.north_star


@pytest_asyncio.fixture
async def ns_store():
    if not await hdb.db_reachable():
        # As the regression GATE (scripts/north_star.sh sets NORTH_STAR_REQUIRE_DB=1) a
        # down Postgres is a hard FAILURE, not a skip — a skipped gate is a green gate
        # that verified nothing, which would silently certify Phases 1–6 as safe.
        if os.environ.get("NORTH_STAR_REQUIRE_DB"):
            pytest.fail("Postgres unreachable but NORTH_STAR_REQUIRE_DB set "
                        "(run: docker compose up -d postgres)")
        pytest.skip("Postgres not reachable (run: docker compose up -d postgres)")
    dbname, store = await hdb.create_ephemeral()
    try:
        yield store
    finally:
        await hdb.drop_ephemeral(dbname, store)


async def test_ephemeral_db_has_platform_tables(ns_store):
    n = await ns_store.pool.fetchval(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_name IN ('jobs','events','saga_instances','entities','matches')")
    assert n == 5


import json
from pathlib import Path

import jsonschema

from tests.harness.replay_launcher import STAGE_RESPONSES

_SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"


@pytest.mark.parametrize("stage,schema_file", [
    ("enrich", "enrich.json"), ("extract", "extract.json"),
    ("match", "rank.json"), ("draft", "draft.json"), ("verify", "verify.json"),
])
def test_canned_responses_match_r3_schemas(stage, schema_file):
    schema = json.loads((_SCHEMAS / schema_file).read_text())
    prompt = '... "partner_id": "investor:seed-capital-vn" ...'  # match needs an id
    jsonschema.validate(STAGE_RESPONSES[stage](prompt), schema)


from tests.harness import fixtures


async def test_bootstrap_enqueues_one_enrich_per_entity(ns_store):
    startup_ids = await fixtures.seed_and_enqueue_onboarding(ns_store)
    assert len(startup_ids) == fixtures.STARTUP_COUNT
    n_entities = await ns_store.pool.fetchval("SELECT count(*) FROM entities")
    n_enrich = await ns_store.pool.fetchval(
        "SELECT count(*) FROM jobs WHERE stage='enrich' AND status='ready'")
    assert n_entities == fixtures.ENTITY_COUNT
    assert n_enrich == fixtures.ENTITY_COUNT
