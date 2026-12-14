"""Keep unclassified, redacted preference clauses visible across interview turns."""

from __future__ import annotations

import re

from exangent.domain.models import (
    AdvisorAgentProposal,
    PendingPreference,
    PreferenceDraft,
    PreferenceFactor,
    pending_preference_id,
)

_CLAUSE_BREAK = re.compile(
    r"[，,；;。\n]+|(?:而且|另外|以及|並且|且|也希望|還希望|但是|但|不過)|\b(?:and|but|also)\b",
    re.IGNORECASE,
)
_NO_MORE = re.compile(r"^(?:我)?(?:沒有其他|沒其他|沒有了|先這樣|就這樣|確認目前|前往下一步)")
_APPLICANT_FACT = re.compile(
    r"^(?:我(?:就讀|目前就讀|的學位|主修|是.{0,20}(?:學生|國籍|護照))|電話|聯絡方式|學號|護照|GPA|TOEFL|IELTS|TOEIC)"
)
_REDACTION = re.compile(r"\[(?:PERSON|PHONE|EMAIL|PRIVATE|ADDRESS|ID|姓名|電話)[^\]]*\]", re.IGNORECASE)
_NOT_INTERESTED = re.compile(r"^(?:我)?(?:不在意|不要求|沒有特別偏好|沒特別偏好|無所謂|都可以)")
_REDUNDANT_CONFIRMATION = re.compile(
    r"(?:(?:這|那|上述).{0,80}(?:是|算|屬於).{0,50}偏好|"
    r"(?:是否|是不是).{0,80}偏好)[嗎?？]"
)


def redundant_preference_confirmation(question: str | None) -> bool:
    """Recognize a yes/no repeat of an already saved preference."""
    return bool(question and _REDUNDANT_CONFIRMATION.search(question))


def _clauses(answer: str) -> list[str]:
    return [part.strip(" \t。.!！?？") for part in _CLAUSE_BREAK.split(answer)
            if part.strip(" \t。.!！?？")]


def _not_preference(text: str) -> bool:
    return bool(_NO_MORE.match(text) or _APPLICANT_FACT.match(text)
                or _NOT_INTERESTED.match(text) or text in {"我是", "我", ""})


def original_clause_for_quote(redacted_answer: str, quote: str) -> str:
    """Keep the applicant's full preference clause after removing PII tokens."""
    for clause in _clauses(redacted_answer):
        if quote in clause:
            return _REDACTION.sub("", clause).strip() or quote
    return quote


def update_pending_preferences(
    draft: PreferenceDraft,
    proposal: AdvisorAgentProposal,
    redacted_answer: str | None,
    factors: list[PreferenceFactor],
) -> int:
    """Apply validated quotes and retain every uncovered answer clause for review.

    A factor's short quote covers its containing clause, so introductory words
    around a valid factor do not become a separate pending preference.
    """
    if not redacted_answer:
        return 0
    active_id = draft.active_pending_id
    if proposal.clarified_preference_id in {item.id for item in draft.pending_items}:
        active_id = proposal.clarified_preference_id
    factor_quotes = [factor.evidence for factor in factors]
    pending_quotes = [quote for quote in proposal.pending_preference_quotes
                      if quote and quote in redacted_answer]
    non_preference_quotes = [quote for quote in proposal.non_preference_quotes
                             if quote and quote in redacted_answer and _not_preference(_REDACTION.sub("", quote).strip())]
    uncovered: list[str] = []
    for raw_clause in _clauses(redacted_answer):
        clause = _REDACTION.sub("", raw_clause).strip()
        if (_not_preference(clause)
                or any(quote in raw_clause for quote in non_preference_quotes)
                or any(quote in raw_clause for quote in factor_quotes)):
            continue
        quoted = next((quote for quote in pending_quotes if quote in raw_clause), None)
        text = _REDACTION.sub("", quoted).strip() if quoted else clause
        if text not in uncovered:
            uncovered.append(text)

    uncovered_count = len(uncovered)

    active = next((item for item in draft.pending_items if item.id == active_id), None)
    if active and uncovered:
        active.latest_text = uncovered.pop(0)
        active.follow_up_count += 1
    elif (active and factor_quotes and not uncovered
          and proposal.clarified_preference_id == active.id):
        # The clarification produced a validated factor with no leftover wish.
        draft.pending_items = [item for item in draft.pending_items if item.id != active.id]

    for text in uncovered:
        if text in {item.latest_text for item in draft.pending_items}:
            continue
        draft.pending_items.append(PendingPreference(
            id=pending_preference_id(text, len(draft.pending_items)),
            original_text=text, latest_text=text,
        ))
    remaining_ids = {item.id for item in draft.pending_items}
    draft.active_pending_id = (
        active_id if active_id in remaining_ids
        else draft.pending_items[0].id if draft.pending_items else None
    )
    draft.unresolved = [item.latest_text for item in draft.pending_items]
    return uncovered_count
