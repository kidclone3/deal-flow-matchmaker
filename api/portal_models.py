"""Public request models for the founder portal API."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Goal = Literal["funding", "corporate_pilot", "rd_collaboration"]
Visibility = Literal["public", "nic", "private"]


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ProfileUpdate(BaseModel):
    company_name: str = Field(min_length=2, max_length=160)
    website: str = Field(min_length=4, max_length=500)
    country: str = Field(min_length=2, max_length=100)
    sectors: list[str] = Field(min_length=1, max_length=8)
    stage: str | None = Field(default=None, max_length=80)
    goals: list[Goal] = Field(min_length=1, max_length=2)
    problem: str = Field(min_length=10, max_length=1200)
    solution: str = Field(min_length=10, max_length=1200)
    target_customers: str = Field(min_length=2, max_length=800)
    traction: str | None = Field(default=None, max_length=1200)
    team_size: int | None = Field(default=None, ge=1, le=100000)
    collaboration_ask: str = Field(min_length=5, max_length=1200)
    goal_details: dict[str, Any] = Field(default_factory=dict)
    visibility: dict[str, Visibility] = Field(default_factory=dict)


class IntroRequestCreate(BaseModel):
    match_id: int
    founder_message: str | None = Field(default=None, max_length=1500)


class IntroRequestReview(BaseModel):
    status: Literal["approved", "rejected"]
    review_note: str | None = Field(default=None, max_length=1500)
