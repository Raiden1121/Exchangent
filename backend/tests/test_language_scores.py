"""Applicant score references use explicit exams and dated source tables."""

import importlib

import pytest

from exangent.domain.language import exam_key
from exangent.domain.models import LanguageTest


def mapped(test: LanguageTest):
    module = importlib.import_module("exangent.domain.language_scores")
    function = getattr(module, "map_language_test", None)
    assert callable(function), "score mapping must be a shared backend function"
    return function(test)


@pytest.mark.parametrize(("label", "key"), [
    ("多益", "toeic_lr"), ("TOEIC Listening and Reading", "toeic_lr"),
    ("托福網路測驗", "toefl_ibt"), ("TOEFL iBT", "toefl_ibt"),
    ("TOEFL ITP", "toefl_itp"), ("TOEFL", "toefl"),
])
def test_exam_aliases_keep_specific_toefl_types_distinct(label, key):
    assert exam_key(label) == key


@pytest.mark.parametrize(("test", "level", "basis"), [
    (LanguageTest(exam="多益", score=855), "B2", "total_estimate"),
    (LanguageTest(exam="TOEIC", score=855, sections={"Listening": 490, "Reading": 365}), "B1", "sections"),
    (LanguageTest(exam="TOEFL ITP", score=543), "B2", "total"),
    (LanguageTest(exam="IELTS", score=6.5), "B2", "overall"),
    (LanguageTest(exam="IELTS", score=7), "C1", "overall"),
    (LanguageTest(exam="TOEFL iBT", score=95, score_scale="0-120"), "C1", "total"),
    (LanguageTest(exam="TOEFL iBT", score=4, score_scale="1-6"), "B2", "total"),
    (LanguageTest(exam="TFI", score=700, sections={"Listening": 395, "Reading": 305}), "B2", "sections"),
])
def test_supported_total_and_section_scores_have_sourced_level(test, level, basis):
    result = mapped(test)
    assert result.status == "mapped"
    assert result.level == level
    assert result.basis == basis
    assert result.source_url
    assert result.source_version


@pytest.mark.parametrize("test", [
    LanguageTest(exam="TOEFL", score=100),
    LanguageTest(exam="TOEFL iBT", score=5),
    LanguageTest(exam="TFI", score=700),
    LanguageTest(exam="Other Test", score=80),
    LanguageTest(exam="IELTS", score=3.5),
])
def test_unsupported_or_ambiguous_score_does_not_invent_cefr(test):
    result = mapped(test)
    assert result.status == "unknown"
    assert result.level is None
    assert result.reason


def test_toeic_sections_take_precedence_over_total_estimate():
    result = mapped(LanguageTest(exam="TOEIC", score=855, sections={"Listening": 490, "Reading": 365}))
    assert result.level == "B1"
    assert result.estimated is False


def test_unvalidated_legacy_toeic_score_between_five_point_steps_stays_unknown():
    result = mapped(LanguageTest(exam="TOEIC", score=856))
    assert result.status == "unknown"
    assert result.level is None


def test_section_only_exam_records_skill_levels_without_whole_language_claim():
    test = LanguageTest.model_validate({
        "exam": "TOEIC Speaking and Writing", "sections": {"Speaking": 160, "Writing": 160},
    })
    result = mapped(test)
    assert result.status == "unknown"
    assert result.level is None
    assert result.section_levels == {"Speaking": "B2", "Writing": "B2"}
    assert result.source_url
    assert result.source_version


def test_new_ibt_inconsistent_reported_old_total_does_not_map():
    result = mapped(LanguageTest(
        exam="TOEFL iBT", score=4.5, score_scale="1-6", reported_legacy_total=120,
    ))
    assert result.status == "unknown"
    assert result.level is None


@pytest.mark.parametrize("test", [
    LanguageTest(exam="TOEFL iBT", score=4.5, score_scale="1-6", taken_at="2025-10-25"),
    LanguageTest(exam="TOEFL iBT", score=90, score_scale="0-120", taken_at="2026-10-25"),
    LanguageTest(exam="TOEFL iBT", score=90, taken_at="2026-10-25"),
])
def test_ibt_score_scale_cannot_conflict_with_test_date(test):
    assert mapped(test).status == "unknown"


def test_bridge_and_junior_do_not_promote_skill_scores_to_whole_language():
    bridge = mapped(LanguageTest(exam="TOEIC Bridge", score=170, sections={"Listening": 84, "Reading": 86}))
    junior = mapped(LanguageTest(exam="TOEFL Junior", score=850, sections={"Listening": 290, "Language": 280, "Reading": 280}))
    assert bridge.level is None and bridge.section_levels == {"Listening": "B1", "Reading": "B1"}
    assert junior.level is None and junior.section_levels == {"Listening": "B2", "Language": "B2", "Reading": "B2"}
