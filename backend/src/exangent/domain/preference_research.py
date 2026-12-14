"""Typed research questions derived from confirmed applicant preferences."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ResearchIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preference_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=300)
    topic: str = Field(min_length=1, max_length=120)
    scope: Literal["school", "city", "campus"]
    metric: Literal[
        "city_price_index", "monthly_student_budget", "transit_minutes",
        "distance_km", "climate_normals", "qualitative", "unknown",
    ]
    direction: Literal["lower", "higher", "match"]
    query_templates: list[str] = Field(default_factory=list, max_length=3)
    requested_airport: str | None = Field(default=None, max_length=160)
    requested_transport_mode: str | None = Field(default=None, max_length=80)
    unresolved_reason: str | None = Field(default=None, max_length=300)


class ResearchPlanDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intents: list[ResearchIntent] = Field(default_factory=list, max_length=12)


class PreferenceObservationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    excerpt: str = Field(min_length=1, max_length=1200)
    value_text: str | None = Field(default=None, max_length=80)
    unit: str | None = Field(default=None, max_length=80)
    definition: str | None = Field(default=None, max_length=160)
    baseline: str | None = Field(default=None, max_length=160)
    period: str | None = Field(default=None, max_length=80)
    airport: str | None = Field(default=None, max_length=160)
    campus: str | None = Field(default=None, max_length=160)
    transport_mode: str | None = Field(default=None, max_length=80)


class PreferenceObservationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observations: list[PreferenceObservationDraft] = Field(default_factory=list, max_length=5)


class PreferenceEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preference_id: str
    school_id: str
    metric: str
    scope: str
    status: Literal["usable", "partial", "conflict"]
    numeric_value: float | None = None
    raw_value: str | None = None
    unit: str | None = None
    definition: str | None = None
    baseline: str | None = None
    period: str | None = None
    city: str | None = None
    campus: str | None = None
    airport: str | None = None
    transport_mode: str | None = None
    excerpt: str
    excerpt_zh_hant: str | None = None
    source_id: str
    source_title: str
    source_url: str | None = None
    source_page: int | None = None
    content_hash: str
    observed_at: date | None = None
    document_year: str | None = None


class PreferenceTopicResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: ResearchIntent
    status: Literal["usable", "partial", "missing", "conflict", "unavailable"]
    reason: str
    evidence: list[PreferenceEvidence] = Field(default_factory=list)
