"""Versioned, conservative CEFR references derived from raw exam scores."""

from datetime import date
from math import isfinite
from typing import Literal

from pydantic import BaseModel, Field

from exangent.domain.language import exam_key
from exangent.domain.models import LanguageTest

PDF_SOURCE = "/api/reference/language-comparison.pdf"
PDF_VERSION = "2016-01 (user-provided 2018language.pdf)"
TOEIC_SOURCE = "https://www.ets.org/content/dam/ets-org/de/pdfs/toeic/toeic-4-skills-tests-mapping-table.pdf"
TOEIC_VERSION = "ETS Global 2025"
TOEFL_NEW_SOURCE = "https://www.ets.org/toefl/institutions/ibt/score-scale-update.html"
TOEFL_NEW_VERSION = "ETS 2026-01-21"
IELTS_SOURCE = "https://ielts.org/organisations/ielts-for-organisations/compare-ielts/ielts-and-the-cefr"
IELTS_VERSION = "IELTS official CEFR comparison"


class MappedLanguageLevel(BaseModel):
    status: Literal["mapped", "unknown"]
    language: str | None = None
    level: str | None = None
    basis: str | None = None
    source_url: str | None = None
    source_version: str | None = None
    estimated: bool = False
    reason: str | None = None
    section_levels: dict[str, str] = Field(default_factory=dict)


def _level(score: float, thresholds: tuple[tuple[float, str], ...]) -> str | None:
    return next((level for minimum, level in thresholds if score >= minimum), None)


def _unknown(
    reason: str, language: str | None = None, *, sections: dict[str, str] | None = None,
    source: str | None = None, version: str | None = None,
) -> MappedLanguageLevel:
    return MappedLanguageLevel(
        status="unknown", language=language, reason=reason, section_levels=sections or {},
        source_url=source, source_version=version,
    )


def _mapped(language: str, level: str, basis: str, source: str, version: str, *, estimated: bool = False, sections: dict[str, str] | None = None) -> MappedLanguageLevel:
    return MappedLanguageLevel(
        status="mapped", language=language, level=level, basis=basis,
        source_url=source, source_version=version, estimated=estimated,
        section_levels=sections or {},
    )


_TOEIC_TOTAL = ((945, "C1"), (785, "B2"), (550, "B1"), (225, "A2"), (120, "A1"))
_TOEIC_LISTENING = ((490, "C1"), (400, "B2"), (275, "B1"), (110, "A2"), (60, "A1"))
_TOEIC_READING = ((455, "C1"), (385, "B2"), (275, "B1"), (115, "A2"), (60, "A1"))
_TFI_LISTENING = ((395, "C1"), (300, "B2"), (160, "B1"), (85, "A2"))
_TFI_READING = ((430, "C1"), (305, "B2"), (185, "B1"), (105, "A2"))
_ITP_TOTAL = ((627, "C1"), (543, "B2"), (460, "B1"), (337, "A2"))
_IBT_OLD = ((95, "C1"), (72, "B2"), (42, "B1"))
_IBT_NEW = ((6, "C2"), (5, "C1"), (4, "B2"), (3, "B1"), (2, "A2"), (1, "A1"))
# ETS 1–6 band alignment with comparable 0–120 totals; this validates an entered
# score-report value and never generates one from the 1–6 band.
_IBT_COMPATIBLE_OLD = {
    1: (0, 11), 1.5: (12, 23), 2: (24, 33), 2.5: (34, 43),
    3: (44, 57), 3.5: (58, 71), 4: (72, 85), 4.5: (86, 94),
    5: (95, 106), 5.5: (107, 113), 6: (114, 120),
}
_IELTS = ((8.5, "C2"), (7, "C1"), (5.5, "B2"), (4, "B1"))
_BRIDGE_LISTENING = ((84, "B1"), (64, "A2"), (46, "A1"))
_BRIDGE_READING = ((86, "B1"), (70, "A2"), (46, "A1"))
_JUNIOR_LISTENING = ((290, "B2"), (250, "B1"), (225, "A2"))
_JUNIOR_LANGUAGE = ((280, "B2"), (245, "B1"), (210, "A2"))
_JUNIOR_READING = ((280, "B2"), (245, "B1"), (210, "A2"))
_SW_SPEAKING = ((180, "C1"), (160, "B2"), (120, "B1"), (90, "A2"), (50, "A1"))
_SW_WRITING = ((180, "C1"), (160, "B2"), (120, "B1"), (70, "A2"), (30, "A1"))
_RANK = {level: rank for rank, level in enumerate(("A1", "A2", "B1", "B2", "C1", "C2"))}


def _sections(test: LanguageTest) -> dict[str, float]:
    aliases = {"聽力": "Listening", "閱讀": "Reading", "讀力": "Reading",
               "口說": "Speaking", "寫作": "Writing"}
    return {aliases.get(name.strip(), name.strip().title()): score for name, score in test.sections.items()}


def validate_language_test(test: LanguageTest) -> LanguageTest:
    """Check score-report shapes accepted by the Step 3 form."""
    key = exam_key(test.exam)
    score = test.score
    if score is None and key != "toeic_sw":
        raise ValueError("此檢定需要總分。")
    if score is not None and (not isfinite(score) or score < 0):
        raise ValueError("語言檢定總分必須是有效的非負數。")
    if key == "toeic_sw" and score is not None:
        raise ValueError("多益口說與寫作測驗沒有單一總分，請填各科成績。")
    ranges = {
        "toeic_lr": (10, 990, 5), "tfi": (10, 990, 5),
        "toefl_itp": (310, 677, 1), "ielts": (0, 9, 0.5),
        "toefl_junior": (600, 900, 1), "toeic_bridge": (20, 180, 1),
    }
    if key == "toefl_ibt":
        if test.taken_at:
            try:
                test_date = date.fromisoformat(test.taken_at)
            except ValueError as exc:
                raise ValueError("TOEFL iBT 考試日期無效。") from exc
            transition = date(2026, 1, 21)
            if test.score_scale == "1-6" and test_date < transition:
                raise ValueError("新版 TOEFL iBT 分制與考試日期不符。")
            if (test.score_scale == "0-120" or test.score_scale is None and score is not None and score > 6) and test_date >= transition:
                raise ValueError("舊制 TOEFL iBT 分制與考試日期不符，請核對成績單。")
        if test.score_scale == "1-6":
            ranges[key] = (1, 6, 0.5)
        elif test.score_scale in ("0-120", None):
            ranges[key] = (0, 120, 1)
    if key in ranges and score is not None:
        low, high, step = ranges[key]
        if not low <= score <= high or (score - low) / step != round((score - low) / step):
            raise ValueError("語言檢定總分不在此考試的有效範圍或刻度。")
    if key != "toefl_ibt" and test.score_scale is not None:
        raise ValueError("只有 TOEFL iBT 可指定分制。")
    if test.reported_legacy_total is not None:
        value = test.reported_legacy_total
        if key != "toefl_ibt" or test.score_scale != "1-6" or not isfinite(value) or not 0 <= value <= 120 or not value.is_integer():
            raise ValueError("可比舊制總分須是新版 TOEFL iBT 成績單上的 0–120 整數。")
        if score not in _IBT_COMPATIBLE_OLD or not _IBT_COMPATIBLE_OLD[score][0] <= value <= _IBT_COMPATIBLE_OLD[score][1]:
            raise ValueError("可比舊制總分與新版 TOEFL iBT 分數不相容，請核對成績單。")
    sections = _sections(test)
    if len(sections) != len(test.sections):
        raise ValueError("語言檢定分項名稱重複。")
    if key in {"toeic_lr", "tfi"} and sections:
        if set(sections) != {"Listening", "Reading"}:
            raise ValueError("請同時填寫聽力與閱讀分數。")
        if any(not isfinite(value) or value < 5 or value > 495 or value % 5 for value in sections.values()):
            raise ValueError("聽力與閱讀分數須為 5–495 的 5 分刻度。")
        if sum(sections.values()) != score:
            raise ValueError("語言檢定總分須等於聽力與閱讀分數相加。")
    elif key == "ielts" and sections:
        if not set(sections) <= {"Listening", "Reading", "Speaking", "Writing"} or any(
            not isfinite(value) or not 0 <= value <= 9 or value * 2 != int(value * 2)
            for value in sections.values()
        ):
            raise ValueError("IELTS 各科分數須為 0–9 的半分刻度。")
    elif key == "toefl_ibt" and sections:
        low, high, step = (1, 6, 0.5) if test.score_scale == "1-6" else (0, 30, 1)
        if not set(sections) <= {"Listening", "Reading", "Speaking", "Writing"} or any(
            not isfinite(value) or not low <= value <= high or (value - low) / step != round((value - low) / step)
            for value in sections.values()
        ):
            raise ValueError("TOEFL iBT 各科分數與分制不符。")
    elif key in {"toeic_bridge", "toefl_junior", "toeic_sw"}:
        allowed = {
            "toeic_bridge": {"Listening": (10, 90), "Reading": (10, 90)},
            "toefl_junior": {"Listening": (200, 300), "Language": (200, 300), "Reading": (200, 300)},
            "toeic_sw": {"Speaking": (0, 200), "Writing": (0, 200)},
        }[key]
        if not sections and key == "toeic_sw":
            raise ValueError("請填寫口說或寫作成績。")
        if any(
            name not in allowed or not isfinite(value) or not allowed[name][0] <= value <= allowed[name][1]
            or (key == "toeic_sw" and value % 10)
            for name, value in sections.items()
        ):
            raise ValueError("分項分數與此檢定的刻度不符。")
        if sections and key != "toeic_sw" and len(sections) == len(allowed) and sum(sections.values()) != score:
            raise ValueError("語言檢定總分須等於各科分數相加。")
    return test.model_copy(update={"sections": sections})


def _two_section_level(test: LanguageTest, language: str, listening: tuple, reading: tuple, source: str, version: str) -> MappedLanguageLevel:
    if test.score is None:
        return _unknown("需要總分及聽力、閱讀成績。", language)
    sections = _sections(test)
    if not sections:
        return _unknown("需要聽力與閱讀兩科成績。", language)
    levels = {}
    for name, table in (("Listening", listening), ("Reading", reading)):
        if name in sections:
            level = _level(sections[name], table)
            if level:
                levels[name] = level
    if set(sections) != {"Listening", "Reading"} or len(levels) != 2:
        return _unknown("兩科成績不完整或低於對照表門檻。", language, sections=levels)
    if sections["Listening"] + sections["Reading"] != test.score:
        return _unknown("總分與聽力、閱讀加總不一致。", language, sections=levels)
    lower = min(levels.values(), key=_RANK.__getitem__)
    return _mapped(language, lower, "sections", source, version, sections=levels)


def map_language_test(test: LanguageTest) -> MappedLanguageLevel:
    """Return an auditable reference, never a converted exam score."""
    key = exam_key(test.exam)
    language = "French" if key == "tfi" else "English" if key in {
        "toeic_lr", "toefl_ibt", "toefl_itp", "ielts", "toefl_junior", "toeic_bridge", "toeic_sw"
    } else None
    try:
        test = validate_language_test(test)
    except ValueError as exc:
        return _unknown(str(exc), language)
    if key == "toeic_lr":
        if test.sections:
            return _two_section_level(test, "English", _TOEIC_LISTENING, _TOEIC_READING, PDF_SOURCE, PDF_VERSION)
        level = _level(test.score, _TOEIC_TOTAL) if test.score is not None and 10 <= test.score <= 990 else None
        return _mapped("English", level, "total_estimate", TOEIC_SOURCE, TOEIC_VERSION, estimated=True) if level else _unknown("總分低於對照門檻或超出範圍。", "English")
    if key == "tfi":
        return _two_section_level(test, "French", _TFI_LISTENING, _TFI_READING, PDF_SOURCE, PDF_VERSION)
    if key == "toefl_itp":
        level = _level(test.score, _ITP_TOTAL) if test.score is not None and 310 <= test.score <= 677 else None
        return _mapped("English", level, "total", PDF_SOURCE, PDF_VERSION) if level else _unknown("總分低於對照門檻或超出範圍。", "English")
    if key == "toefl_ibt":
        if test.score is None:
            return _unknown("需要 TOEFL iBT 總分。", "English")
        scale = test.score_scale or ("0-120" if test.score > 6 else None)
        if scale == "0-120":
            level = _level(test.score, _IBT_OLD) if 0 <= test.score <= 120 else None
            return _mapped("English", level, "total", PDF_SOURCE, PDF_VERSION) if level else _unknown("舊制總分低於對照門檻或超出範圍。", "English")
        if scale == "1-6":
            level = _level(test.score, _IBT_NEW) if 1 <= test.score <= 6 and test.score * 2 == int(test.score * 2) else None
            return _mapped("English", level, "total", TOEFL_NEW_SOURCE, TOEFL_NEW_VERSION) if level else _unknown("新制總分不在 1–6 的半分刻度。", "English")
        return _unknown("TOEFL iBT 分制不明，請確認成績單。", "English")
    if key == "ielts":
        level = _level(test.score, _IELTS) if test.score is not None and 0 <= test.score <= 9 and test.score * 2 == int(test.score * 2) else None
        return _mapped("English", level, "overall", IELTS_SOURCE, IELTS_VERSION, estimated=True) if level else _unknown("IELTS 總分低於對照門檻或不在半分刻度。", "English")
    if key in {"toefl_junior", "toeic_bridge", "toeic_sw"}:
        tables = {
            "toefl_junior": {"Listening": _JUNIOR_LISTENING, "Language": _JUNIOR_LANGUAGE, "Reading": _JUNIOR_READING},
            "toeic_bridge": {"Listening": _BRIDGE_LISTENING, "Reading": _BRIDGE_READING},
            "toeic_sw": {"Speaking": _SW_SPEAKING, "Writing": _SW_WRITING},
        }[key]
        levels = {
            name: level for name, score in _sections(test).items()
            if name in tables and (level := _level(score, tables[name])) is not None
        }
        return _unknown(
            "此檢定只有分項參照，不能推為整體 CEFR 級別。", language,
            sections=levels, source=PDF_SOURCE, version=PDF_VERSION,
        )
    return _unknown("此檢定沒有已核對的整體 CEFR 對照。", language)
