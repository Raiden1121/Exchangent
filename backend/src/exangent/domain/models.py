from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Evidence(BaseModel):
    kind: Literal["home_pdf", "host_web"]
    title: str
    excerpt: str
    page: int | None = None
    url: str | None = None
    observed_at: str | None = None


class Requirement(BaseModel):
    side: Literal["home", "host"]
    field: Literal[
        "grade",
        "language",
        "major",
        "nationality",
        "term",
        "degree",
        "year",
        "unparsed",
    ]
    operator: Literal["gte", "eq", "in", "not_in", "unparsed"]
    value: Any
    evidence: Evidence
    mandatory: bool = True


class RequirementSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    minimum: float


class RequirementDraft(BaseModel):
    """Strict Azure structured-output schema before evidence validation."""

    model_config = ConfigDict(extra="forbid")

    field: Literal[
        "grade",
        "language",
        "major",
        "nationality",
        "term",
        "degree",
        "year",
        "unparsed",
    ]
    operator: Literal["gte", "eq", "in", "not_in", "unparsed"]
    quote: str
    mandatory: bool
    minimum: float | None
    scale: str
    exam: str
    score: float | None
    sections: list[RequirementSection]
    alternatives: list[str]


class RequirementDraftBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposals: list[RequirementDraft]


class CandidateReviewEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    source_page: int | None
    country: str
    program: str
    quota: str
    language_text: str
    notes_text: str
    confirmed: bool
    requirements: list[Requirement] = Field(default_factory=list)


class DocumentReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[CandidateReviewEntry]
    home_requirements: list[Requirement]


class LanguageTest(BaseModel):
    exam: str
    score: float
    sections: dict[str, float] = Field(default_factory=dict)
    taken_at: str | None = None


class Profile(BaseModel):
    home_institution: str = ""
    degree: str = ""
    year: int | None = None
    major: str = ""
    grade: float | None = None
    grade_scale: str = ""
    language_tests: list[LanguageTest] = Field(default_factory=list)
    nationality: str = ""
    term: str = ""
    budget: float | None = None
    preferred_countries: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)
    free_text: str = ""


class Candidate(BaseModel):
    id: str
    name: str = ""
    document_id: str
    source_page: int | None
    country: str = ""
    program: str = ""
    quota: str = ""
    language_text: str = ""
    notes_text: str = ""
    raw_cells: dict[str, str] = Field(default_factory=dict)
    source_cells: list[dict[str, Any]] = Field(default_factory=list)
    review_issues: list[str] = Field(default_factory=list)
    source_filename: str = ""
    home_reviewed: bool = False
    host_verified: bool = False
    official_url: str | None = None
    requirements: list[Requirement] = Field(default_factory=list)


class RequirementCheck(BaseModel):
    requirement: Requirement
    status: Literal["met", "unmet", "unknown"]
    reason: str


class EligibilityResult(BaseModel):
    status: Literal["eligible", "ineligible", "unknown"]
    checks: list[RequirementCheck]
    issues: list[str] = Field(default_factory=list)
