"""Structured, explicitly estimated comparisons of confirmed preferences."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from exangent.domain.living_cost import ExchangeRateSnapshot


class EstimateEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    excerpt: str
    title: str
    url: str | None = None
    observed_at: date | None = None
    document_year: str | None = None
    preference_id: str | None = None
    metric: str | None = None
    scope: str | None = None
    status: Literal["usable", "partial", "conflict"] | None = None
    city: str | None = None
    campus: str | None = None
    airport: str | None = None
    period: str | None = None
    unit: str | None = None


class SchoolEstimateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    school_id: str
    school_name: str
    country: str
    aliases: list[str] = Field(default_factory=list, max_length=20)
    city: str | None = None
    evidence: list[EstimateEvidence] = Field(default_factory=list)
    research_unavailable_preference_ids: list[str] = Field(default_factory=list)
    exchange_rates: ExchangeRateSnapshot | None = None


class EstimateQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str
    excerpt: str


class EstimateRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lower: float = Field(ge=0)
    upper: float = Field(ge=0)
    unit: str = Field(min_length=1, max_length=30)
    period: str | None = Field(default=None, max_length=40)
    includes_housing: bool | None = None
    approx_twd_lower: float | None = Field(default=None, ge=0)
    approx_twd_upper: float | None = Field(default=None, ge=0)
    conversion_note: str | None = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def ordered(self):
        if self.upper < self.lower:
            raise ValueError("estimate upper bound must be >= lower bound")
        if (self.approx_twd_lower is None) != (self.approx_twd_upper is None):
            raise ValueError("both TWD bounds are required together")
        if (self.approx_twd_lower is not None and self.approx_twd_upper is not None
                and self.approx_twd_upper < self.approx_twd_lower):
            raise ValueError("TWD upper bound must be >= lower bound")
        if self.approx_twd_lower is not None and not self.conversion_note:
            raise ValueError("TWD estimate needs a conversion note")
        return self


class PreferenceEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    school_id: str
    preference_id: str
    score: float | None = Field(default=None, ge=0, le=1)
    value: str = Field(default="", max_length=300)
    reason: str = Field(default="", max_length=600)
    basis: Literal["source_grounded", "mixed", "general_knowledge", "unknown"]
    uncertainty: str = Field(default="", max_length=300)
    source_quotes: list[EstimateQuote] = Field(default_factory=list, max_length=5)
    estimate_range: EstimateRange | None = None
    generated_at: datetime | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.score is None) != (self.basis == "unknown"):
            raise ValueError("unknown estimates must have no score; scored estimates need a basis")
        return self


class PreferenceEstimateBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estimates: list[PreferenceEstimate] = Field(default_factory=list)
