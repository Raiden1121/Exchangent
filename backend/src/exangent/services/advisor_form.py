"""Validation and partial merging for applicant-entered Step 3 facts."""

from datetime import date
from math import isfinite

from exangent.domain.language import normalized_exam_name
from exangent.domain.language_scores import validate_language_test
from exangent.domain.models import (
    AdvisorFormFactChanges,
    LanguageLevel,
    LanguageTest,
    ProfileFacts,
)


def _calendar_date(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期請使用 YYYY-MM-DD。")
    return value


def _nonnegative(value: float, label: str) -> float:
    if not isfinite(value) or value < 0:
        raise ValueError(f"{label}必須是有限的非負數。")
    return value


def _tests(values: list[LanguageTest] | None) -> list[LanguageTest]:
    result = []
    for item in values or []:
        exam = normalized_exam_name(item.exam)
        if not exam:
            raise ValueError("每筆語言檢定都需要考試名稱。")
        sections = {}
        for name, score in item.sections.items():
            normalized_name = " ".join(name.split())
            if not normalized_name or normalized_name in sections:
                raise ValueError("語言檢定分項名稱無效或重複。")
            sections[normalized_name] = _nonnegative(score, "語言檢定分項分數")
        result.append(validate_language_test(LanguageTest(
            exam=exam,
            score=_nonnegative(item.score, "語言檢定總分") if item.score is not None else None,
            sections=sections,
            taken_at=_calendar_date(item.taken_at),
            score_scale=item.score_scale,
            reported_legacy_total=item.reported_legacy_total,
        )))
    return result


def _levels(values: list[LanguageLevel] | None) -> list[LanguageLevel]:
    result = []
    for item in values or []:
        language = " ".join(item.language.split())
        framework = " ".join(item.framework.split())
        level = " ".join(item.level.split())
        if not language or not framework or not level:
            raise ValueError("每筆語言級別都需要語言、標準及級別。")
        result.append(LanguageLevel(
            language=language,
            framework=framework,
            level=level,
            assessed_at=_calendar_date(item.assessed_at),
        ))
    return result


def merge_form_changes(facts: ProfileFacts, changes: AdvisorFormFactChanges) -> ProfileFacts:
    """Merge only supplied fields; explicit null/empty values clear their fields."""
    data = facts.model_dump()
    for name in changes.model_fields_set:
        value = getattr(changes, name)
        if name in {"language_tests", "language_levels"}:
            data[name] = _tests(value) if name == "language_tests" else _levels(value)
        elif name in {"major", "degree", "nationality", "home_institution", "term"}:
            data[name] = (value or "").strip()
        else:
            data[name] = value
    return ProfileFacts.model_validate(data)
