from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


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


class ProfileFacts(BaseModel):
    """Applicant facts used by deterministic eligibility checks."""

    model_config = ConfigDict(extra="forbid")

    home_institution: str = ""
    degree: str = ""
    year: int | None = None
    major: str = ""
    grade: float | None = None
    grade_scale: str = ""
    language_tests: list[LanguageTest] = Field(default_factory=list)
    nationality: str = ""
    term: str = ""


# Plan 04 will update the eligibility evaluator to import ProfileFacts directly.
# Keep the old import working while that dependent task is still pending.
Profile = ProfileFacts


PreferenceKey = Literal[
    "destination",
    "regional_travel",
    "budget",
    "course_interest",
    "lifestyle",
    "transport",
]
AdvisorSlot = Literal[
    "home_institution",
    "degree",
    "year",
    "major",
    "grade",
    "grade_scale",
    "language_tests",
    "nationality",
    "term",
    "preferences",
]


class NamedEntity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    category: str
    offset: int
    length: int


class PreferenceFactor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: PreferenceKey
    value: str
    evidence: str = ""
    negated: bool = False
    confidence: float | None = Field(default=None, ge=0, le=1)
    confirmed: bool = False


class PreferenceDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_texts: list[str] = Field(default_factory=list)
    redacted_texts: list[str] = Field(default_factory=list)
    factors: list[PreferenceFactor] = Field(default_factory=list)
    entities: list[NamedEntity] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class ConfirmedPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factors: list[PreferenceFactor] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_confirmed_factors(self) -> "ConfirmedPreference":
        self.factors = [factor.model_copy(update={"confirmed": True}) for factor in self.factors]
        return self


class AdvisorDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: ProfileFacts = Field(default_factory=ProfileFacts)
    preference_draft: PreferenceDraft = Field(default_factory=PreferenceDraft)


class AdvisorTurnHistory(BaseModel):
    """A session-private transcript entry; answer text is PII-redacted."""

    model_config = ConfigDict(extra="forbid")

    question: str
    redacted_answer: str | None = None
    skipped: bool = False
    field: AdvisorSlot
    revised_field: AdvisorSlot | None = None
    next_question: str | None = None


class AdvisorServiceError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class AdvisorState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phase: Literal["intake", "review", "research", "follow_up", "ready"] = "intake"
    pending_question: str | None = None
    pending_field: AdvisorSlot | None = None
    draft: AdvisorDraft = Field(default_factory=AdvisorDraft)
    history: list[AdvisorTurnHistory] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    turn_count: int = 0
    follow_up_turn_count: int = 0
    summary_revision: int = 0
    confirmed_facts: ProfileFacts | None = None
    confirmed_preferences: ConfirmedPreference | None = None
    confirmed_at: datetime | None = None
    research_status: Literal["not_started", "stale", "running", "complete"] = "not_started"
    research_revision: int | None = None
    agent_status: Literal["available", "unavailable"] = "available"
    service_error: AdvisorServiceError | None = None


class AdvisorTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str | None = Field(default=None, max_length=4000)
    skip: bool = False
    revise_field: AdvisorSlot | None = None

    @model_validator(mode="after")
    def validate_action(self) -> "AdvisorTurnRequest":
        if self.answer is not None and not self.answer.strip():
            raise ValueError("answer must not be blank")
        if self.skip and (self.answer is not None or self.revise_field is not None):
            raise ValueError("skip cannot include an answer or revision field")
        if self.revise_field is not None and self.answer is None:
            raise ValueError("revision requires an answer")
        return self


class AdvisorSummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    facts: ProfileFacts
    preferences: ConfirmedPreference


class ResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_ids: list[str] = Field(min_length=1, max_length=100)


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    candidate_id: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def reject_blank_question(self) -> "QuestionRequest":
        if not self.question.strip():
            raise ValueError("question must not be blank")
        return self


class CandidateSourceDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canonical_url: str = Field(min_length=1, max_length=2048)
    decision: Literal["approve", "reject"]


class AdvisorFactUpdates(BaseModel):
    """Allowlisted, nullable facts accepted from one interview answer."""

    model_config = ConfigDict(extra="forbid")

    home_institution: str | None = None
    degree: str | None = None
    year: int | None = None
    major: str | None = None
    grade: float | None = None
    grade_scale: str | None = None
    language_tests: list[LanguageTest] | None = None
    nationality: str | None = None
    term: str | None = None


class AdvisorAgentProposal(BaseModel):
    """Untrusted structured proposal emitted through one Foundry function call."""

    model_config = ConfigDict(extra="forbid")

    question: str | None
    question_field: AdvisorSlot | None
    complete: bool
    fact_updates: AdvisorFactUpdates = Field(default_factory=AdvisorFactUpdates)
    preference_factors: list[PreferenceFactor] = Field(default_factory=list)
    unresolved: list[AdvisorSlot] = Field(default_factory=list)
    tool_call_count: int = Field(default=1, ge=0)

    @model_validator(mode="after")
    def validate_single_question(self) -> "AdvisorAgentProposal":
        if self.complete:
            if self.question or self.question_field:
                raise ValueError("a complete proposal cannot contain a follow-up question")
        else:
            if not self.question or not self.question.strip():
                raise ValueError("an incomplete proposal must contain one question")
            if self.question.count("?") + self.question.count("？") > 1:
                raise ValueError("the Agent must ask at most one question per turn")
        return self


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
