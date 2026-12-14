"""Sourced descriptive facts used by school introduction and comparison views."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from exangent.domain.school_identity import (
    country_code_for_label,
    normalize_identity_name,
)

SchoolSourceType = Literal["school_material", "general_web", "city_web"]
SchoolFactStatus = Literal["usable", "stale", "conflict"]
SCHOOL_INFORMATION_FIELDS = (
    "overview",
    "programs",
    "courses",
    "housing",
    "living_cost",
    "transport",
    "student_life",
    "facilities",
    "academic_calendar",
    "support_services",
    "campus_city",
)
VOLATILE_FIELDS = {"programs", "courses", "housing", "living_cost", "transport", "academic_calendar"}


class SchoolSource(BaseModel):
    """A bounded source reference; raw source text is never persisted in this model."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=200)
    source_type: SchoolSourceType
    school_id: str = Field(min_length=1, max_length=300)
    school_name: str = Field(min_length=1, max_length=300)
    country: str = Field(min_length=1, max_length=120)
    aliases: list[str] = Field(default_factory=list, max_length=40)
    campus_name: str | None = Field(default=None, max_length=200)
    city_name: str | None = Field(default=None, max_length=200)
    content_hash: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    relative_path: str | None = Field(default=None, max_length=1000)
    page_number: int | None = Field(default=None, ge=1)
    url: str | None = Field(default=None, max_length=2048)
    title: str = Field(default="", max_length=300)
    observed_at: date | None = None
    document_year: str | None = Field(default=None, max_length=30)
    valid_period: str | None = Field(default=None, max_length=120)

    @field_validator("school_id", "school_name", "country")
    @classmethod
    def require_nonblank_identity(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("school source identity fields cannot be blank")
        return value.strip()

    @model_validator(mode="after")
    def require_source_locator(self) -> SchoolSource:
        if self.source_type == "school_material":
            if not self.relative_path or self.page_number is None or not self.content_hash:
                raise ValueError("school material source requires path, page number, and SHA-256")
        elif not self.url:
            raise ValueError("general web source requires a URL")
        if self.source_type == "city_web" and not self.city_name:
            raise ValueError("city web source requires a verified city")
        return self


class SchoolFactProposal(BaseModel):
    """Untrusted structured extraction; the service validates every excerpt."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(pattern=r"^[a-z_]{2,40}$")
    value: str = Field(min_length=1, max_length=1000)
    excerpt: str = Field(min_length=1, max_length=1200)

    @field_validator("value", "excerpt")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("fact text cannot be blank")
        return value.strip()


class SchoolFactExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[SchoolFactProposal] = Field(default_factory=list, max_length=80)


class SchoolFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid4()))
    school_id: str
    field: str
    value: str
    excerpt: str
    excerpt_zh_hant: str | None = None
    source_id: str
    source_type: SchoolSourceType
    source_title: str
    source_url: str | None = None
    source_page: int | None = None
    content_hash: str
    observed_at: date | None = None
    document_year: str | None = None
    valid_period: str | None = None
    status: SchoolFactStatus = "usable"

    @field_validator("field")
    @classmethod
    def allow_only_descriptive_fields(cls, value: str) -> str:
        if value not in SCHOOL_INFORMATION_FIELDS:
            raise ValueError("field is not an allowed descriptive school information field")
        return value


class SchoolIntroFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    school_id: str
    facts: list[SchoolFact] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    sources: list[SchoolSource] = Field(default_factory=list)


def city_identity_key(country: str, city: str) -> str | None:
    code = country_code_for_label(country)
    normalized = normalize_identity_name(city)
    return f"city:{code}:{normalized}" if code and normalized else None


def verified_city(candidate, school_facts: list[SchoolFact]) -> str | None:
    """Use an explicit reviewed city cell or a school-page campus claim; reject ambiguity."""
    reviewed = {
        value.strip() for header, value in candidate.raw_cells.items()
        if header.strip().casefold() in {"city", "campus city", "城市", "校區城市"} and value.strip()
    }
    extracted = {
        fact.value.strip() for fact in school_facts
        if fact.field == "campus_city" and fact.status == "usable"
        and fact.source_type != "city_web"
    }
    all_cities = reviewed | extracted
    return next(iter(all_cities)) if len({normalize_identity_name(item) for item in all_cities}) == 1 else None


def normalize_excerpt(value: str) -> str:
    """Normalize whitespace only, retaining all meaningful source characters."""
    return " ".join(value.split())


def year_end(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\b(20\d{2})(?:\s*[-–—/]\s*(20\d{2}|\d{2}))?\b", value)
    if not match:
        return None
    start, end = match.groups()
    if not end:
        return int(start)
    return int(end if len(end) == 4 else f"{start[:2]}{end}")


def as_utc_datetime(value: date | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at datetime must be timezone-aware")
        return value.astimezone(UTC)
    return datetime.combine(value, datetime.min.time(), tzinfo=UTC)
