"""Runtime config from env (R14). Model is PINNED per spec §8/§11."""
import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgres://dealflow:dealflow@localhost:5432/dealflow"
)

# PINNED: only funded/allowed model for all agents (spec §8, §11).
AGENT_MODEL = os.environ.get("AGENT_MODEL", "deepseek/deepseek-v4-flash")

# Global concurrency cap across pools (spec §11 risk mitigation).
MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "4"))

# Per-agent-turn wall clock. A deep feynman enrich (many web_search + fetch turns)
# can run a couple of minutes; bounded so a hung process is reclaimed.
AGENT_TIMEOUT = int(os.environ.get("AGENT_TIMEOUT", "240"))

# Lease must exceed pi's retry window (2+4+8s) AND the full agent turn (R6): otherwise
# a still-working agent's lease expires and a redundant duplicate is dispatched. Keep
# LEASE_SECONDS > AGENT_TIMEOUT.
LEASE_SECONDS = int(os.environ.get("LEASE_SECONDS", str(AGENT_TIMEOUT + 60)))
