"""Preliminary applicant fit against a reviewed exchange-school list row."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from exangent.domain.language import exam_key
from exangent.domain.language_scores import map_language_test
from exangent.domain.models import Candidate, ProfileFacts


class SchoolListCheck(BaseModel):
    field: Literal["major", "degree", "language", "notes"]
    status: Literal["met", "unmet", "unknown"]
    reason: str


class SchoolListFit(BaseModel):
    status: Literal["met", "unmet", "unknown"]
    source_title: str
    source_page: int | None
    checks: list[SchoolListCheck] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


_CEFR_RANK = {value: index for index, value in enumerate(("A1", "A2", "B1", "B2", "C1", "C2"))}


def _language_check(text: str, facts: ProfileFacts) -> tuple[SchoolListCheck, list[str]]:
    warnings: list[str] = []
    exam = re.search(r"\b(TOEIC|IELTS|TOEFL)(?:\s*(iBT|ITP|Junior|Bridge|L&R))?\b.{0,20}?\b(\d{1,3}(?:\.\d+)?)\b", text, re.IGNORECASE)
    if exam:
        name, variant, minimum = exam.group(1).upper(), (exam.group(2) or "").casefold(), float(exam.group(3))
        expected = {
            ("TOEIC", ""): "toeic_lr", ("TOEIC", "l&r"): "toeic_lr",
            ("TOEIC", "bridge"): "toeic_bridge", ("IELTS", ""): "ielts",
            ("TOEFL", "ibt"): "toefl_ibt", ("TOEFL", "itp"): "toefl_itp",
            ("TOEFL", "junior"): "toefl_junior",
        }.get((name, variant))
        if expected is None:
            return SchoolListCheck(field="language", status="unknown",
                                   reason=f"PDF 列出 {name} 分數，但未指定可安全比對的考試類型或分制。"), warnings
        matching = [test for test in facts.language_tests if exam_key(test.exam) == expected and test.score is not None]
        if expected == "toefl_ibt":
            scale = "1-6" if minimum <= 6 else "0-120"
            matching = [test for test in matching if test.score_scale == scale]
        if not matching:
            return SchoolListCheck(field="language", status="unknown", reason=f"PDF 列出 {name} {minimum:g}；尚無同一檢定及分制的成績。"), warnings
        best = max(test.score for test in matching if test.score is not None)
        status = "met" if best >= minimum else "unmet"
        if any(test.taken_at is None for test in matching):
            warnings.append("未提供檢定日期；若申請規則要求效期，須另行核對。")
        return SchoolListCheck(field="language", status=status,
                               reason=f"PDF 列出 {name} {minimum:g}；已確認 {name} {best:g}，依 PDF 初步{'符合' if status == 'met' else '不符'}。"), warnings

    level_match = re.search(r"\b(A1|A2|B1|B2|C1|C2)\b", text, re.IGNORECASE)
    if level_match:
        all_levels = {value.upper() for value in re.findall(r"\b(?:A1|A2|B1|B2|C1|C2)\b", text, re.IGNORECASE)}
        if len(all_levels) > 1:
            return SchoolListCheck(field="language", status="unknown",
                                   reason="PDF 列出多個語言級別或課程分支；尚未能可靠對應申請課程，語言條件待查。"), warnings
        minimum = level_match.group(1).upper()
        language = "French" if re.search(r"French|法文|法語", text, re.IGNORECASE) and not re.search(r"English|英文|英語", text, re.IGNORECASE) else "English"
        levels = [
            (item.level.upper(), False, "直接提供的語言級別")
            for item in facts.language_levels if item.language.casefold() == language.casefold()
        ]
        for test in facts.language_tests:
            mapped = map_language_test(test)
            if mapped.status == "mapped" and mapped.language == language and mapped.level:
                levels.append((mapped.level, mapped.estimated, f"{test.exam} {test.score:g}" if test.score is not None else test.exam))
        if not levels:
            return SchoolListCheck(field="language", status="unknown", reason=f"PDF 列出 {language} {minimum}；尚無可比較的語言級別。"), warnings
        best = max(levels, key=lambda value: _CEFR_RANK.get(value[0], -1))
        status = "met" if _CEFR_RANK.get(best[0], -1) >= _CEFR_RANK[minimum] else "unmet"
        if status == "unmet" and re.search(r"English|英文|英語", text, re.IGNORECASE) and re.search(
            r"French|法文|法語|German|德文|德語", text, re.IGNORECASE
        ):
            status = "unknown"
        if best[1]:
            warnings.append("語言級別來自檢定參照表估計；PDF 初判不代表姊妹校已接受此檢定。")
        if re.search(r"German|德文|德語", text, re.IGNORECASE) and re.search(r"English|英文|英語", text, re.IGNORECASE):
            warnings.append("PDF 區分德文與英文授課條件；目前以英文課程初判，實際選課仍需核對。")
        if any(test.taken_at is None for test in facts.language_tests):
            warnings.append("未提供檢定日期；若申請規則要求效期，須另行核對。")
        outcome = "符合" if status == "met" else "不符" if status == "unmet" else "待查"
        return SchoolListCheck(field="language", status=status,
                               reason=f"PDF 列出 {language} {minimum}；{best[2]} 參照約 {best[0]}，依 PDF 初步{outcome}語言程度。"), warnings
    return SchoolListCheck(field="language", status="unknown", reason="PDF 的語言限制尚無法可靠解析。"), warnings


def evaluate_school_list_fit(candidate: Candidate, confirmed_facts: ProfileFacts) -> SchoolListFit:
    """Use the reviewed PDF row as Step 4's primary, explicitly preliminary source."""
    checks: list[SchoolListCheck] = []
    warnings: list[str] = []
    if candidate.language_text.strip():
        check, language_warnings = _language_check(candidate.language_text, confirmed_facts)
        checks.append(check)
        warnings.extend(language_warnings)
    else:
        checks.append(SchoolListCheck(field="language", status="met", reason="PDF 未列語言限制。"))

    notes = candidate.notes_text.strip()
    restrictions = " ".join(part for part in (candidate.program.strip(), notes) if part)
    if "適合" in notes and "限科系" not in notes and "交換科系限" not in notes:
        checks.append(SchoolListCheck(field="notes", status="met", reason=f"PDF 備註「{notes}」是適合性提示，並非排除條件。"))
    negative_major = bool(re.search(r"不接受|不開放|不得申請|排除|not accepted|not open to|ineligible", restrictions, re.IGNORECASE))
    restricted_major = (negative_major or "限科系" in restrictions or "交換科系限" in restrictions
                        or bool(re.search(r"(?:限|僅限|只限).{1,12}(?:學院|院|系)(?:學生申請)?", restrictions)))
    if restricted_major:
        major = confirmed_facts.major.strip()
        if major and major in restrictions and not negative_major:
            checks.append(SchoolListCheck(field="major", status="met", reason=f"PDF 科系限制列有 {major}，依 PDF 初步符合。"))
        else:
            checks.append(SchoolListCheck(field="major", status="unknown", reason="PDF 列有科系限制，但無法可靠確認目前科系是否包含在內。"))
    else:
        checks.append(SchoolListCheck(field="major", status="met", reason="PDF 未列科系限制。"))
    if negative_major:
        checks.append(SchoolListCheck(field="notes", status="unknown",
                                      reason="PDF 備註含否定條件，尚未可靠解析適用對象，需人工核對。"))

    if "限大學部" in restrictions or "限學士" in restrictions:
        degree = confirmed_facts.degree.casefold()
        status = "met" if any(word in degree for word in ("學士", "大學部", "bachelor", "undergraduate")) else (
            "unknown" if not degree else "unmet"
        )
        checks.append(SchoolListCheck(field="degree", status=status,
                                      reason=f"PDF 限大學部學生；目前學位{confirmed_facts.degree or '未提供'}，依 PDF 初步{'符合' if status == 'met' else '不符' if status == 'unmet' else '待查'}。"))
    elif "限研究生" in restrictions or "限碩士" in restrictions:
        degree = confirmed_facts.degree.casefold()
        status = "met" if any(word in degree for word in ("碩士", "研究生", "master", "graduate")) else (
            "unknown" if not degree else "unmet"
        )
        checks.append(SchoolListCheck(field="degree", status=status,
                                      reason=f"PDF 限研究生；目前學位{confirmed_facts.degree or '未提供'}，依 PDF 初步{'符合' if status == 'met' else '不符' if status == 'unmet' else '待查'}。"))
    if re.search(r"限大[一二三四]|限.{0,6}年級|大[一二三四]以上", restrictions):
        checks.append(SchoolListCheck(
            field="notes", status="unknown",
            reason="PDF 列有年級限制；須依完整申請身分與年級另行核對。",
        ))
    if "限交換一學期" in notes:
        warnings.append("PDF 註明限交換一學期；需與預計交換期間核對。")

    status = "unmet" if any(check.status == "unmet" for check in checks) else (
        "unknown" if any(check.status == "unknown" for check in checks) else "met"
    )
    return SchoolListFit(status=status, source_title=candidate.source_filename,
                         source_page=candidate.source_page, checks=checks, warnings=warnings)
