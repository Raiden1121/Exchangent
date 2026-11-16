"""Validate new applicant facts against this turn's PII-redacted answer."""

import re
from typing import Any

from exangent.domain.models import AdvisorAgentProposal, ProfileFacts
from exangent.services.explicit_facts import extract_explicit_core_facts

_NUMBERS = re.compile(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])")
_GPA_PAIR = re.compile(r"(\d+(?:\.\d+)?)\s*[／/]\s*(\d+(?:\.\d+)?)")
_EXAM_LABEL = re.compile(
    r"(?i)\b(?:TOEFL|IELTS|TOEIC|JLPT|TOPIK|DELF|DALF|DELE|TestDaF|Goethe)\b"
)
_SEASONS = {"spring": "春季", "fall": "秋季", "autumn": "秋季", "summer": "夏季", "winter": "冬季"}
_TERM_SEASON = re.compile(r"(?i)春季|夏季|秋季|冬季|上學期|下學期|spring|summer|fall|autumn|winter")
_TERM_YEAR = re.compile(r"(?<!\d)[12]\d{3}(?!\d)")
_CLAUSE_BOUNDARY = re.compile(r"[，,。；;!?？]")
_DEGREES = {"bachelor": "學士", "master": "碩士", "doctor": "博士", "phd": "博士"}


def _normal(text: str) -> str:
    value = text.lower()
    for source, target in {**_SEASONS, **_DEGREES}.items():
        value = value.replace(source, target)
    return re.sub(r"[\s,，。.!！?？／/\-–:：()（）]", "", value)


def _test_matches_quote(test: Any, quote: str) -> bool:
    exam = re.search(rf"(?i)(?<!\w){re.escape(test.exam)}(?!\w)", quote)
    if exam is None:
        return False
    next_exam = _EXAM_LABEL.search(quote, exam.end())
    segment = quote[exam.end():next_exam.start() if next_exam else None]
    first_score = _NUMBERS.search(segment)
    if test.score is not None and (first_score is None or float(first_score.group()) != float(test.score)):
        return False
    for section, score in test.sections.items():
        section_score = re.search(
            rf"(?i){re.escape(section)}\s*[:：]?\s*(\d+(?:\.\d+)?)", segment
        )
        if section_score is None or float(section_score.group(1)) != float(score):
            return False
    return True


def fact_matches_quote(
    field: str, value: Any, quote: str, *, pending_field: str | None,
    full_answer: str | None = None,
) -> bool:
    """Fail closed when the quoted words do not support the proposed value."""
    full_answer = full_answer or quote
    if re.search(r"(?:不是|並非|沒有|不想|不打算|不就讀|不讀|不在|尚未|還沒|未定|非)", quote):
        return False
    if field == "home_institution":
        proposed = _normal(str(value))
        if not proposed or proposed not in _normal(quote):
            return False
        if _normal(quote) == proposed:
            if _normal(full_answer) == proposed:
                return pending_field in {field, "introduction"}
            explicit_full = extract_explicit_core_facts(
                full_answer, "introduction"
            ).get(field)
            return explicit_full is not None and _normal(explicit_full) == proposed
        explicit = extract_explicit_core_facts(quote, "introduction").get(field)
        if explicit is not None:
            return _normal(explicit) == proposed
        return bool(re.search(r"(?i)\b(?:study|studying|enrolled)\s+at\s+", quote))
    if field == "nationality":
        proposed = _normal(str(value))
        if not proposed or proposed not in _normal(quote):
            return False
        if _normal(quote) == proposed:
            return pending_field == field and _normal(full_answer) == proposed
        return bool(re.search(
            rf"(?:國籍(?:是|為|:|：)?|我是|持有?|護照(?:是|為|:|：)?|來自)\s*"
            rf"{re.escape(str(value))}(?:籍|人|護照)?",
            quote,
        ))
    if field == "year":
        explicit_departure = extract_explicit_core_facts(full_answer, "introduction").get("year")
        if explicit_departure is not None:
            return (
                explicit_departure == value
                and (
                    extract_explicit_core_facts(quote, "introduction").get("year") == value
                    or extract_explicit_core_facts(quote, "year").get("year") == value
                )
            )
        if pending_field != "year":
            return False
        return (
            extract_explicit_core_facts(full_answer, "year").get("year") == value
            and extract_explicit_core_facts(quote, "year").get("year") == value
        )
    if field == "departure_year":
        source_field = "departure_year" if pending_field == "departure_year" else "introduction"
        return (
            extract_explicit_core_facts(full_answer, source_field).get("departure_year") == value
            and re.search(rf"(?<!\d){re.escape(str(value))}(?!\d)", quote) is not None
        )
    if field == "grade":
        labelled = re.search(r"(?i)\bGPA\s*(?:是|為|:|：)?\s*(\d+(?:\.\d+)?)", quote)
        if labelled:
            return float(labelled.group(1)) == float(value)
        numbers = list(_NUMBERS.finditer(quote))
        return bool(numbers and float(numbers[0].group()) == float(value) and (
            len(numbers) == 1 or re.search(r"\d+(?:\.\d+)?\s*[／/]\s*\d", quote)
        ))
    if field == "grade_scale":
        proposed = _normal(str(value))
        pairs = _GPA_PAIR.findall(full_answer)
        if pairs:
            return proposed in _normal(quote) and {proposed} == {
                _normal(denominator) for _, denominator in pairs
            }
        if _normal(quote) == proposed:
            return pending_field == field
        if re.search(r"(?:滿分|總分|分制|評分制)", quote):
            return proposed in _normal(quote)
        return pending_field == field and proposed in _normal(quote)
    if field == "language_tests":
        return bool(value) and all(_test_matches_quote(test, quote) for test in value)
    if field == "language_levels":
        return bool(value) and all(
            all(_normal(part) in _normal(quote) for part in (level.language, level.level))
            for level in value
        )
    if field == "term":
        value_text = str(value)
        if not (_TERM_YEAR.search(value_text) and _TERM_SEASON.search(value_text)):
            return False
        if not (_TERM_YEAR.search(quote) and _TERM_SEASON.search(quote)):
            return False
        proposed = _normal(value_text)
        if proposed not in _normal(quote):
            return False
        for match in re.finditer(re.escape(quote), full_answer):
            earlier = list(_CLAUSE_BOUNDARY.finditer(full_answer, 0, match.start()))
            clause_start = earlier[-1].end() if earlier else 0
            if not re.search(
                r"(?:不是|並非|不會|不打算|不想|沒有|非)\s*$",
                full_answer[clause_start:match.start()],
            ):
                return True
        return False
    proposed = _normal(str(value))
    quoted = _normal(quote)
    return bool(proposed and quoted and proposed in quoted)


def filter_fact_updates(
    proposal: AdvisorAgentProposal,
    previous: ProfileFacts,
    redacted_text: str | None,
    revision_field: str | None,
    pending_field: str | None,
) -> dict[str, str]:
    """Remove unsupported updates; return field-to-reason for content-free logs."""
    discarded: dict[str, str] = {}
    for field in type(proposal.fact_updates).model_fields:
        value = getattr(proposal.fact_updates, field)
        if value is None:
            continue
        old = getattr(previous, field)
        revision_targets = {"grade", "grade_scale"} if revision_field == "grade" else {revision_field}
        if old not in (None, "", []) and field not in revision_targets:
            discarded[field] = "known_field"
        else:
            quote = proposal.fact_evidence.get(field, "")
            if not quote or not redacted_text or quote not in redacted_text:
                discarded[field] = "missing_current_answer_evidence"
            elif not fact_matches_quote(
                field, value, quote, pending_field=revision_field or pending_field,
                full_answer=redacted_text,
            ):
                discarded[field] = "value_quote_mismatch"
        if field in discarded:
            setattr(proposal.fact_updates, field, None)
    return discarded
