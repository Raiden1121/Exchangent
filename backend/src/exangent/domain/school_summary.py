"""Cited Chinese summaries derived only from verified school facts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SummarySentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=240)
    fact_ids: list[str] = Field(min_length=1, max_length=4)


class SchoolSummaryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sentences: list[SummarySentence] = Field(default_factory=list, max_length=8)


class DetailSummarySection(SummarySentence):
    field: str


class SchoolDetailSummaryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[DetailSummarySection] = Field(default_factory=list, max_length=12)


class SchoolSummaryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "insufficient", "failed"]
    fingerprint: str
    sentences: list[SummarySentence] = Field(default_factory=list, max_length=3)
    missing_fields: list[str] = Field(default_factory=list)
    sections: dict[str, SummarySentence] = Field(default_factory=dict)
