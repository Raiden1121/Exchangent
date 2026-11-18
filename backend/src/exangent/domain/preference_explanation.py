"""Cited applicant-specific explanations of already verified comparison facts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PersonalizedSentence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=300)
    citation_ids: list[str] = Field(min_length=1, max_length=4)


class PersonalizedExplanationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sentences: list[PersonalizedSentence] = Field(default_factory=list, max_length=3)


class PersonalizedExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "insufficient", "unavailable"]
    sentences: list[PersonalizedSentence] = Field(default_factory=list)
