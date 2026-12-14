import hashlib
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Evidence(BaseModel):
    kind: Literal["home_pdf", "host_web", "geo_reference"]
    title: str
    excerpt: str
    page: int | None = None
    url: str | None = None
    observed_at: str | None = None
    source_version: str | None = None
    source_sha256: str | None = None


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: Literal["home", "host"]
    field: Literal[
        "home_institution",
        "grade",
        "language",
        "major",
        "nationality",
        "term",
        "degree",
        "year",
        "unparsed",
    ] | None = None
    operator: Literal["gte", "eq", "in", "not_in", "unparsed"] | None = None
    value: Any = None
    evidence: Evidence
    mandatory: bool = True
    source_id: str | None = None
    home_rule_classification: Literal["eligibility", "administrative", "unresolved"] = "unresolved"
    home_rule_classification_confirmed: bool = False
    all_of: list["Requirement"] | None = None
    any_of: list["Requirement"] | None = None

    @model_validator(mode="after")
    def validate_leaf_or_group(self) -> "Requirement":
        has_all_of = self.all_of is not None
        has_any_of = self.any_of is not None
        if has_all_of and has_any_of:
            raise ValueError("a requirement cannot use both all_of and any_of")

        if self.source_id is None or not self.source_id.strip():
            locator = self.evidence.url or self.evidence.title.strip()
            if locator:
                self.source_id = f"{self.evidence.kind}:{locator}"
                if self.evidence.page is not None:
                    self.source_id += f"#page={self.evidence.page}"

        if self.evidence.kind == "geo_reference":
            raise ValueError("geography evidence cannot support eligibility requirements")

        if has_all_of or has_any_of:
            children = self.all_of if has_all_of else self.any_of
            if not children:
                raise ValueError("a requirement group must contain at least one child")
            if self.field is not None or self.operator is not None:
                raise ValueError("a requirement group cannot also define a leaf field or operator")
            return self

        if self.field is None or self.operator is None:
            raise ValueError("a leaf requirement must define both field and operator")
        if self.value is None:
            raise ValueError("a leaf requirement must define a comparison value")
        if isinstance(self.value, str) and not self.value.strip():
            raise ValueError("a leaf requirement comparison value cannot be blank")
        if isinstance(self.value, (list, dict, set, tuple)) and not self.value:
            raise ValueError("a leaf requirement comparison value cannot be empty")
        return self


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
    score: float | None = None
    sections: dict[str, float] = Field(default_factory=dict)
    taken_at: str | None = None
    score_scale: Literal["0-120", "1-6"] | None = None
    reported_legacy_total: float | None = None


class LanguageLevel(BaseModel):
    """A directly reported proficiency level, such as English CEFR B2."""

    model_config = ConfigDict(extra="forbid")

    framework: str = "CEFR"
    language: str
    level: str
    assessed_at: str | None = None


class ProfileFacts(BaseModel):
    """Applicant facts used by deterministic eligibility checks."""

    model_config = ConfigDict(extra="forbid")

    home_institution: str = ""
    degree: str = ""
    year: int | None = None
    departure_year: int | None = Field(default=None, ge=1000, le=9999)
    major: str = ""
    language_tests: list[LanguageTest] = Field(default_factory=list)
    language_levels: list[LanguageLevel] = Field(default_factory=list)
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
    "climate",
    "other",
]

_CLIMATE_WORD = re.compile(
    r"天氣|氣候|氣溫|溫度|降雨|下雨|雨季|多雨|少雨|乾燥|濕度|"
    r"\b(?:weather|climate|temperature|rainfall|rainy|precipitation|humidity)\b",
    re.IGNORECASE,
)
_COURSE_WORD = re.compile(r"課程|學科|系所|\b(?:course|class|major|program)\b", re.IGNORECASE)
AdvisorSlot = Literal[
    "home_institution",
    "degree",
    "year",
    "departure_year",
    "major",
    "language_tests",
    "language_levels",
    "nationality",
    "term",
    "preferences",
]
AdvisorQuestionSlot = AdvisorSlot | Literal["introduction", "additional_info"]


class HomeDocumentEvidenceState(BaseModel):
    """Whether a session reviewed a home-PDF source and its rule coverage."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    source_id: str
    filename: str
    content_hash: str
    review_revision: int
    reviewed: bool
    rules_reviewed: bool


class HostPageEvidenceState(BaseModel):
    """Version, freshness, readability, and session approval for one host page."""

    model_config = ConfigDict(extra="forbid")

    page_id: str
    source_id: str
    canonical_url: str
    topic_class: Literal["general", "condition", "quota", "deadline"]
    content_hash: str
    fetched_at: datetime | None = None
    approval_status: Literal["pending", "approved", "rejected"]
    provenance: Literal["reviewed_pdf_url", "session_user_confirmation"] | None = None
    authorized_at: datetime | None = None
    readable: bool
    requirements_covered: bool = False
    current_version: bool
    freshness: Literal["fresh", "stale", "unknown"]


class EligibilityEvidenceState(BaseModel):
    """Evidence gate snapshot scoped to one reviewed candidate and session."""

    model_config = ConfigDict(extra="forbid")

    candidate_reviewed: bool = False
    home_sources: list[HomeDocumentEvidenceState] = Field(default_factory=list)
    host_sources: list[HostPageEvidenceState] = Field(default_factory=list)


class EligibilityCoverageSource(BaseModel):
    side: Literal["home", "host"]
    source_id: str
    status: Literal[
        "covered",
        "not_covered",
        "not_reviewed",
        "missing",
        "unapproved",
        "stale",
        "version_changed",
        "unreadable",
    ]
    version: str | None = None
    page_id: str | None = None
    url: str | None = None
    topic_class: Literal["general", "condition", "quota", "deadline"] | None = None
    fetched_at: datetime | None = None
    approval_status: Literal["pending", "approved", "rejected"] | None = None
    requirements_covered: bool = False


class EligibilityCoverage(BaseModel):
    home_covered: bool
    host_covered: bool
    sources: list[EligibilityCoverageSource] = Field(default_factory=list)


class MissingFieldPrompt(BaseModel):
    """Typed follow-up request linked to the evidence that introduced it."""

    model_config = ConfigDict(extra="forbid")

    field: AdvisorSlot
    candidate_id: str
    question: str
    reason: str
    requirement: Requirement | None = None
    citations: list[Evidence] = Field(default_factory=list)


class EvidenceConflict(BaseModel):
    field: str
    reason: str
    citations: list[Evidence] = Field(min_length=2)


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
    item_id: str = ""
    original_text: str = ""
    subjective: bool = False

    @model_validator(mode="after")
    def stable_item_identity(self) -> "PreferenceFactor":
        # Older sessions stored weather wishes under the generic category.
        # Reclassify only clear climate phrases; preserve each item's existing ID.
        if self.key in {"other", "lifestyle"}:
            phrase = f"{self.value} {self.evidence}"
            if _CLIMATE_WORD.search(phrase) and not _COURSE_WORD.search(phrase):
                self.key = "climate"
        if not self.item_id:
            identity = f"{self.key}\0{self.value}\0{self.evidence}"
            self.item_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
        if not self.original_text:
            self.original_text = self.evidence
        return self


class PendingPreference(BaseModel):
    """One PII-redacted preference awaiting the applicant's decision."""

    model_config = ConfigDict(extra="forbid")

    id: str
    original_text: str
    latest_text: str
    follow_up_count: int = Field(default=0, ge=0)


def pending_preference_id(text: str, ordinal: int) -> str:
    return hashlib.sha256(f"{ordinal}:{text}".encode()).hexdigest()[:20]


class PreferenceDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_texts: list[str] = Field(default_factory=list)
    redacted_texts: list[str] = Field(default_factory=list)
    factors: list[PreferenceFactor] = Field(default_factory=list)
    entities: list[NamedEntity] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    pending_items: list[PendingPreference] = Field(default_factory=list)
    active_pending_id: str | None = None

    @model_validator(mode="after")
    def migrate_legacy_unresolved(self) -> "PreferenceDraft":
        if not self.pending_items and self.unresolved:
            self.pending_items = [
                PendingPreference(
                    id=pending_preference_id(text, index),
                    original_text=text, latest_text=text,
                )
                for index, text in enumerate(self.unresolved) if text.strip()
            ]
        if self.pending_items and self.active_pending_id is None:
            self.active_pending_id = self.pending_items[0].id
        return self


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
    field: AdvisorQuestionSlot
    revised_field: AdvisorSlot | None = None
    next_question: str | None = None


class AdvisorServiceError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    stage: str | None = None
    reason: str | None = None


class AdvisorState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intake_mode: Literal["legacy", "structured_preferences"] = "legacy"
    phase: Literal["intake", "review", "research", "follow_up", "ready"] = "intake"
    pending_question: str | None = None
    pending_field: AdvisorQuestionSlot | None = None
    pending_prompts: list[MissingFieldPrompt] = Field(default_factory=list)
    deferred_prompts: list[MissingFieldPrompt] = Field(default_factory=list)
    draft: AdvisorDraft = Field(default_factory=AdvisorDraft)
    history: list[AdvisorTurnHistory] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    turn_count: int = 0
    follow_up_turn_count: int = 0
    summary_revision: int = 0
    confirmed_revision: int | None = None
    pending_confirmation: bool = False
    retry_available: bool = False
    revision_mode: bool = False
    revision_preference_key: PreferenceKey | None = None
    revision_preference_id: str | None = None
    resume_question: str | None = None
    resume_field: AdvisorQuestionSlot | None = None
    resume_phase: Literal["intake", "follow_up"] | None = None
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
    revise_preference_key: PreferenceKey | None = None
    revise_preference_id: str | None = None
    retry: bool = False

    @model_validator(mode="after")
    def validate_action(self) -> "AdvisorTurnRequest":
        if self.answer is not None and not self.answer.strip():
            raise ValueError("answer must not be blank")
        if self.skip and (self.answer is not None or self.revise_field is not None):
            raise ValueError("skip cannot include an answer or revision field")
        if self.retry and (self.answer is not None or self.skip or self.revise_field is not None):
            raise ValueError("retry cannot include another action")
        if self.revise_field is not None and self.answer is None:
            raise ValueError("revision requires an answer")
        if self.revise_preference_key is not None and self.revise_field != "preferences":
            raise ValueError("preference key requires a preference revision")
        return self


class AdvisorSummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    expected_turn_count: int = Field(ge=0)
    facts: ProfileFacts
    preferences: ConfirmedPreference


class AdvisorFormFactChanges(BaseModel):
    """Fields owned by the Step 3 form; model_fields_set distinguishes clear from omitted."""

    model_config = ConfigDict(extra="forbid")

    major: str | None = None
    degree: str | None = None
    departure_year: int | None = Field(default=None, ge=1000, le=9999)
    language_tests: list[LanguageTest] | None = None
    language_levels: list[LanguageLevel] | None = None
    nationality: str | None = None
    home_institution: str | None = None
    year: int | None = Field(default=None, ge=1)
    term: str | None = None


class AdvisorFactsPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    expected_turn_count: int = Field(ge=0)
    changes: AdvisorFormFactChanges


class AdvisorVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    expected_turn_count: int = Field(ge=0)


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
    departure_year: int | None = Field(default=None, ge=1000, le=9999)
    major: str | None = None
    language_tests: list[LanguageTest] | None = None
    language_levels: list[LanguageLevel] | None = None
    nationality: str | None = None
    term: str | None = None


class AdvisorAgentProposal(BaseModel):
    """Untrusted structured proposal emitted through one Foundry function call."""

    model_config = ConfigDict(extra="forbid")

    question: str | None
    question_field: AdvisorSlot | None
    complete: bool
    fact_updates: AdvisorFactUpdates = Field(default_factory=AdvisorFactUpdates)
    fact_evidence: dict[AdvisorSlot, str] = Field(default_factory=dict)
    preference_factors: list[PreferenceFactor] = Field(default_factory=list)
    pending_preference_quotes: list[str] = Field(default_factory=list)
    non_preference_quotes: list[str] = Field(default_factory=list)
    clarified_preference_id: str | None = None
    clear_fields: list[AdvisorSlot] = Field(default_factory=list)
    remove_preference_keys: list[PreferenceKey] = Field(default_factory=list)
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
    material_url: str | None = None
    requirements: list[Requirement] = Field(default_factory=list)


class RequirementCheck(BaseModel):
    requirement: Requirement
    status: Literal["met", "unmet", "unknown"]
    reason: str
    reference_url: str | None = None
    reference_version: str | None = None
    reference_estimated: bool = False
    subchecks: list["RequirementCheck"] = Field(default_factory=list)


class EligibilityResult(BaseModel):
    status: Literal["eligible", "ineligible", "unknown"]
    checks: list[RequirementCheck]
    issues: list[str] = Field(default_factory=list)
    citations: list[Evidence] = Field(default_factory=list)
    missing_fields: list[MissingFieldPrompt] = Field(default_factory=list)
    conflicts: list[EvidenceConflict] = Field(default_factory=list)
    staleness_reasons: list[str] = Field(default_factory=list)
    coverage: EligibilityCoverage | None = None


class HomeAdministrativeTodo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement: Requirement
    status: Literal["pending"] = "pending"
    citation: Evidence


class HomeScreeningResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["met", "unmet", "unknown"]
    checks: list[RequirementCheck] = Field(default_factory=list)
    supplemental_prompts: list[MissingFieldPrompt] = Field(default_factory=list)
    administrative_todos: list[HomeAdministrativeTodo] = Field(default_factory=list)
    citations: list[Evidence] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class GeoSignal(BaseModel):
    """A bounded, versioned land-adjacency signal, never a travel guarantee."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["known", "unknown"]
    country_code: str | None = None
    country_name: str | None = None
    adjacent_country_codes: list[str] = Field(default_factory=list)
    adjacent_country_names: list[str] = Field(default_factory=list)
    dataset_name: str
    dataset_version: str
    source_url: str
    source_archive_url: str
    source_sha256: str
    reason: str | None = None
