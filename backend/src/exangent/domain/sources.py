"""Validated models for shared public pages and per-session source approval."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PageTopic = Literal["general", "condition", "quota", "deadline"]
PAGE_TOPIC_CLASSES = ("general", "condition", "quota", "deadline")
SourceApprovalStatus = Literal["pending", "approved", "rejected"]
SourceProvenance = Literal["reviewed_pdf_url", "session_user_confirmation"]


def canonicalize_https_url(value: str) -> str:
    """Normalize a public HTTPS URL without changing its path or query meaning."""
    candidate = value.strip()
    if any(ord(char) < 32 for char in candidate):
        raise ValueError("canonical URL must not contain control characters")
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("canonical URL is invalid") from exc
    if parsed.scheme.lower() != "https":
        raise ValueError("canonical URL must use HTTPS")
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("canonical URL must have a host and no user credentials")
    normalized_host = hostname.lower()
    if ":" in normalized_host and not normalized_host.startswith("["):
        normalized_host = f"[{normalized_host}]"
    netloc = normalized_host if port in (None, 443) else f"{normalized_host}:{port}"
    return urlunsplit(("https", netloc, parsed.path or "/", parsed.query, ""))


class SharedOfficialPage(BaseModel):
    """One immutable public page version shared across local sessions.

    ``school_id`` is an opaque, stable institution identity. Callers must not
    derive it from ``school_name`` alone because different schools can share a
    display name.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid4()))
    school_id: str = Field(min_length=1, max_length=200)
    school_name: str = Field(min_length=1, max_length=300)
    canonical_url: str = Field(min_length=1, max_length=2048)
    topic_class: PageTopic
    content_hash: str | None = None
    fetched_at: datetime
    public_text: str = Field(min_length=1, max_length=2_000_000)
    embedding_version: str = Field(min_length=1, max_length=200)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("school_id", "school_name", "public_text", "embedding_version")
    @classmethod
    def reject_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value must not be blank")
        return value

    @field_validator("canonical_url")
    @classmethod
    def normalize_canonical_url(cls, value: str) -> str:
        return canonicalize_https_url(value)

    @field_validator("fetched_at", "recorded_at")
    @classmethod
    def require_aware_utc_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("page timestamps must include a timezone")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def verify_content_hash(self) -> "SharedOfficialPage":
        expected = sha256(self.public_text.encode("utf-8")).hexdigest()
        if self.content_hash is not None and self.content_hash.lower() != expected:
            raise ValueError("content hash does not match public text")
        self.content_hash = expected
        return self


class SessionCandidateSource(BaseModel):
    """Session-owned approval for using a shared page for one reviewed candidate."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid4()))
    session_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    page_id: str = Field(min_length=1)
    approval_status: SourceApprovalStatus
    provenance: SourceProvenance | None = None
    authorized_at: datetime | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("authorized_at", "updated_at")
    @classmethod
    def require_aware_utc_datetime(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("source timestamps must include a timezone")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def require_provenance_for_approval(self) -> "SessionCandidateSource":
        if self.approval_status == "approved" and self.provenance is None:
            raise ValueError("approved source requires official-source provenance")
        if self.approval_status != "approved" and self.provenance is not None:
            raise ValueError("only an approved source may carry provenance")
        return self
