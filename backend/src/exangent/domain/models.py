from typing import Any, Literal

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    kind: Literal["home_pdf", "host_web"]
    title: str
    excerpt: str
    page: int | None = None
    url: str | None = None
    observed_at: str | None = None


class Requirement(BaseModel):
    side: Literal["home", "host"]
    field: str
    operator: str
    value: Any
    evidence: Evidence
    mandatory: bool = True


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
    name: str
    document_id: str
    source_page: int
    country: str = ""
    program: str = ""
    quota: str = ""
    language_text: str = ""
    notes_text: str = ""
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
