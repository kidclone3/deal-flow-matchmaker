"""Runtime config from env (R14). Model is PINNED per spec §8/§11."""
import os

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgres://dealflow:dealflow@localhost:5432/dealflow"
)

# PINNED: only funded/allowed model for all agents (spec §8, §11).
AGENT_MODEL = os.environ.get("AGENT_MODEL", "deepseek/deepseek-v4-flash")

# Lease must exceed pi's worst-case built-in retry window (2+4+8s + turn time); R6 → >= 120s.
LEASE_SECONDS = int(os.environ.get("LEASE_SECONDS", "120"))

# Global concurrency cap across pools (spec §11 risk mitigation).
MAX_CONCURRENCY = int(os.environ.get("MAX_CONCURRENCY", "4"))
