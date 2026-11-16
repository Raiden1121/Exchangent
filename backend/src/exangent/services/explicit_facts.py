"""Conservative recovery of applicant facts from PII-redacted interview text."""

import re
from typing import Any

_SCHOOL = re.compile(
    r"(?:就讀|目前在|目前讀|現在在|現在讀|我在|我讀|"
    r"(?<![\u4e00-\u9fff])在|(?<![\u4e00-\u9fff])讀)\s*"
    r"(?P<value>(?:國立|私立)?[\u4e00-\u9fff]{2,16}?(?:大學|學院))"
)
_SCHOOL_ONLY = re.compile(r"(?:國立|私立)?[\u4e00-\u9fff]{2,16}(?:大學|學院)")
_MAJOR = re.compile(
    r"(?:主修|就讀|讀|念|在|[，。；;、\s])\s*"
    r"(?!我(?:在|讀|就讀|主修)|就讀|主修|讀|在)"
    r"(?P<value>[\u4e00-\u9fffA-Za-z]{2,18}?(?:學系|系|學程))"
)
_STUDY_YEAR = re.compile(
    r"(?:大學|大|碩|博)\s*([一二三四五六七八1-8])(?:年級)?"
    r"|([一二三四五六七八1-8])\s*年級"
)
_YEAR_ONLY = re.compile(r"(?:第)?([一二三四五六七八1-8])(?:年級)?")
_YEAR_VALUES = dict(zip("一二三四五六七八", range(1, 9)))
_CALENDAR_YEAR = re.compile(r"(?<!\d)([12]\d{3})(?!\d)")
_DEPARTURE_AFTER_YEAR = re.compile(
    r"^\s*(?:年|學年度)?\s*(?:(?:春|夏|秋|冬)季|[上下]學期)?"
    r"\s*[）)]?"
    r"\s*(?:去|到|前往)?\s*(?:交換|出發|赴外)"
)
_DEPARTURE_BEFORE_YEAR = re.compile(
    r"(?:交換|出發|赴外)(?:預計|時間|年份|年度|在|於|是|為|:|：|\s)*$"
)
_CURRENT_CONTEXT = re.compile(r"(?:目前|現在|現為)(?:是|讀|就讀|在)?\s*$")
_DEPARTURE_CONTEXT = re.compile(r"(?:預計|希望|打算|想|將|交換|出發|赴外|計畫)")
_NEGATED_DEPARTURE = re.compile(r"(?:不是|並非|不會|不打算|不想|沒有|非)\s*$")
_UNCERTAIN_DEPARTURE = re.compile(r"(?:還沒|尚未|未|不)(?:確定|決定)|時間未定|日期未定")
_CLAUSE_BOUNDARY = re.compile(r"[，,。；;!?？]")
_DEGREES = ("學士", "碩士", "博士")


def _school(text: str, *, introduction: bool) -> str | None:
    match = _SCHOOL.search(text)
    if match and not text[match.end():].lstrip().startswith(("交換", "當交換生")):
        return match.group("value")
    candidate = text.strip().rstrip("。.!！?？").strip()
    if not introduction and _SCHOOL_ONLY.fullmatch(candidate):
        return candidate
    return None


def _major(text: str, school: str | None) -> str | None:
    without_school = text.replace(school, "", 1) if school else text
    match = _MAJOR.search(without_school)
    return match.group("value") if match else None


def _degree(text: str) -> str | None:
    stated = {degree for degree in _DEGREES if degree in text}
    return next(iter(stated)) if len(stated) == 1 else None


def _year(text: str, *, introduction: bool) -> int | None:
    if not introduction:
        plain = _YEAR_ONLY.fullmatch(text.strip().rstrip("。.!！?？").strip())
        if plain:
            value = plain.group(1)
            return int(value) if value.isdigit() else _YEAR_VALUES[value]

    candidates = []
    for match in _STUDY_YEAR.finditer(text):
        value = match.group(1) or match.group(2)
        number = int(value) if value.isdigit() else _YEAR_VALUES[value]
        before = text[max(0, match.start() - 18):match.start()]
        if _CURRENT_CONTEXT.search(before):
            continue
        if introduction:
            after = text[match.end():match.end() + 24]
            near_departure = _DEPARTURE_CONTEXT.search(before) or re.search(
                r"^(?:[上下學期春秋季\s（）()0-9]{0,16})(?:交換|出發|赴外)", after
            )
            if not near_departure:
                continue
        candidates.append(number)
    return candidates[0] if candidates and len(set(candidates)) == 1 else None


def _departure_year(text: str, *, direct_answer: bool) -> int | None:
    candidate = text.strip().rstrip("。.!！?？").strip()
    if direct_answer:
        plain = re.fullmatch(r"(?:西元)?\s*([12]\d{3})\s*年?", candidate)
        if plain:
            return int(plain.group(1))
    years = []
    for match in _CALENDAR_YEAR.finditer(text):
        earlier = list(_CLAUSE_BOUNDARY.finditer(text, 0, match.start()))
        clause_start = earlier[-1].end() if earlier else 0
        later = _CLAUSE_BOUNDARY.search(text, match.end())
        clause_end = later.start() if later else len(text)
        if _NEGATED_DEPARTURE.search(text[clause_start:match.start()]):
            continue
        if _UNCERTAIN_DEPARTURE.search(text[match.end():clause_end]):
            continue
        if later and re.match(
            r"[，,]\s*(?:但|不過|可是|只是)?\s*(?:(?:還沒|尚未|未|不)(?:確定|決定)|時間未定|日期未定)",
            text[clause_end:],
        ):
            continue
        before = text[max(0, match.start() - 20):match.start()]
        after = text[match.end():match.end() + 20]
        if _DEPARTURE_AFTER_YEAR.search(after) or _DEPARTURE_BEFORE_YEAR.search(before):
            years.append(int(match.group(1)))
    return years[0] if years and len(set(years)) == 1 else None


def extract_explicit_core_facts(text: str, field: str | None) -> dict[str, Any]:
    """Use only explicit, narrow patterns; the Agent handles other wording."""
    if not text or field not in {
        "introduction", "home_institution", "major", "degree", "year",
        "departure_year", "additional_info",
    }:
        return {}
    facts: dict[str, Any] = {}
    if field in {"introduction", "home_institution"}:
        school = _school(text, introduction=field == "introduction")
        if school:
            facts["home_institution"] = school
    if field == "introduction":
        major = _major(text, facts.get("home_institution"))
        if major:
            facts["major"] = major
    if field in {"introduction", "degree"}:
        degree = _degree(text)
        if degree:
            facts["degree"] = degree
    if field in {"introduction", "year"}:
        year = _year(text, introduction=field == "introduction")
        if year is not None:
            facts["year"] = year
    if field in {"introduction", "departure_year", "additional_info"}:
        departure_year = _departure_year(
            text, direct_answer=field == "departure_year"
        )
        if departure_year is not None:
            facts["departure_year"] = departure_year
    return facts


def explicit_core_evidence(text: str, name: str, value: Any) -> str | None:
    """Return a literal source fragment for a locally recovered core fact."""
    if name == "year":
        if extract_explicit_core_facts(text, "introduction").get("year") == value:
            return text
        for match in _STUDY_YEAR.finditer(text):
            if _year(match.group(0), introduction=False) == value:
                return match.group(0)
        return None
    if name == "departure_year":
        return str(value) if any(
            extract_explicit_core_facts(text, field).get("departure_year") == value
            for field in ("introduction", "departure_year")
        ) else None
    value_text = str(value)
    if name == "home_institution" and extract_explicit_core_facts(
        text, "introduction"
    ).get("home_institution") == value:
        return text
    return value_text if value_text in text else None
