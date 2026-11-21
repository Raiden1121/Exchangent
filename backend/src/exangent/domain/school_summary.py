"""Cited Chinese summaries derived only from verified school facts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SummaryFailureReason = Literal[
    "azure_unavailable",
    "generation_failed",
    "validation_failed",
    "no_summary",
]
SummaryIssue = Literal["not_generated", "validation_failed"]


class SchoolSummaryGenerationError(RuntimeError):
    def __init__(self, reason: SummaryFailureReason, message: str):
        super().__init__(message)
        self.reason = reason


class SummarySentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=240)
    fact_ids: list[str] = Field(min_length=1, max_length=4)


class SchoolSummaryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sentences: list[SummarySentence] = Field(default_factory=list, max_length=8)


class DetailSummarySentence(BaseModel):
    """A Step 5 summary may survive citation-ID mismatch when its topic has facts."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=240)
    fact_ids: list[str] = Field(default_factory=list, max_length=4)


class DetailSummarySection(DetailSummarySentence):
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
    sections: dict[str, DetailSummarySentence] = Field(default_factory=dict)
    failure_reason: SummaryFailureReason | None = None
    issues: dict[str, SummaryIssue] = Field(default_factory=dict)
