"""Shared conservative labels for applicant tests and official requirements."""

import re
import unicodedata

_EXAM_ALIASES = {
    "多益": "toeic_lr", "多益英語測驗": "toeic_lr", "toeic": "toeic_lr",
    "toeic l&r": "toeic_lr", "toeic listening and reading": "toeic_lr",
    "托福網路測驗": "toefl_ibt", "toefl ibt": "toefl_ibt",
    "托福紙筆測驗": "toefl_itp", "toefl itp": "toefl_itp",
    "雅思": "ielts", "ielts": "ielts",
    "國際法語測驗": "tfi", "tfi": "tfi",
    "toefl junior": "toefl_junior", "中學托福測驗": "toefl_junior",
    "toeic bridge": "toeic_bridge", "toeic-bridge": "toeic_bridge", "多益普及英語測驗": "toeic_bridge",
    "toeic speaking and writing": "toeic_sw",
    "toeic speaking and writing tests": "toeic_sw",
    "多益口說與寫作測驗": "toeic_sw",
}

_LANGUAGE_ALIASES = {
    "英文": "english", "英語": "english", "english": "english",
    "法文": "french", "法語": "french", "french": "french",
}

_EXAM_MENTIONS = {
    "toeic_lr": r"(?i)\bTOEIC\b(?![-\s]*(?:Bridge\b|Speaking\b|S\s*(?:&|/|and)\s*W\b))|多益(?!普及|口說)",
    "toefl_ibt": r"(?i)\bTOEFL\s*iBT\b|托福網路",
    "toefl_itp": r"(?i)\bTOEFL\s*ITP\b|托福紙筆",
    "ielts": r"(?i)\bIELTS\b|雅思",
    "tfi": r"(?i)\bTFI\b|國際法語",
    "toefl_junior": r"(?i)\bTOEFL\s*Junior\b|中學托福",
    "toeic_bridge": r"(?i)\bTOEIC[-\s]*Bridge\b|多益普及",
    "toeic_sw": r"(?i)\bTOEIC\s*Speaking\b|多益口說",
}

_NEGATIVE_POLICY = re.compile(
    r"(?i)\b(?:not|no|never|cannot|can't|doesn't|isn't)\b.{0,35}"
    r"\b(?:accept(?:ed)?|recogniz(?:ed)?|recognis(?:ed)?|allow(?:ed)?|eligible|permitted|valid)\b|"
    r"\b(?:unacceptable|excluded|excluding|except|rejected)\b|"
    r"不(?:予)?(?:接受|採認|承認|認可|適用)|非(?:可)?接受|不列入.{0,8}接受|排除|禁止"
)
_POSITIVE_POLICY = re.compile(
    r"(?i)\b(?:only|accepted|recognized|recognised|allowed|eligible|permitted)\b|"
    r"僅接受|只接受|可接受|接受|採認|認可|限用|僅限|可使用"
)
_EXCLUSIVE_POLICY = re.compile(r"(?i)\bonly\b|僅接受|只接受|限用|僅限")
_AMBIGUOUS_POLICY = re.compile(r"(?i)\bnot\b.{0,18}\b(?:only|exclusively)\b|不只|不僅")
_OTHER_EXAM_MENTION = re.compile(
    r"(?i)\b(?:Cambridge(?:\s+English)?|Duolingo(?:\s+English\s+Test)?|PTE(?:\s+Academic)?|"
    r"GEPT|CAE|CPE|OET)\b|全民英檢|劍橋英語|培生英語"
)
_GENERIC_TOEFL_MENTION = re.compile(r"(?i)\bTOEFL\b(?![-\s]*(?:iBT|ITP|Junior)\b)|托福(?!網路|紙筆|中學)")


def normalized_exam_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def exam_key(value: str) -> str:
    normalized = normalized_exam_name(value).replace("－", "-").casefold()
    return _EXAM_ALIASES.get(normalized, normalized)


def language_key(value: str) -> str:
    return _LANGUAGE_ALIASES.get(normalized_exam_name(value).casefold(), normalized_exam_name(value).casefold())


def exam_mentioned(exam: str, source_text: str) -> bool:
    key = exam_key(exam)
    marker = _EXAM_MENTIONS.get(key)
    if marker:
        return re.search(marker, source_text) is not None
    return normalized_exam_name(exam).casefold() in source_text.casefold()


def _clause_exams(clause: str) -> set[str]:
    names = {key for key, marker in _EXAM_MENTIONS.items() if re.search(marker, clause)}
    names.update(exam_key(match.group()) for match in _OTHER_EXAM_MENTION.finditer(clause))
    if _GENERIC_TOEFL_MENTION.search(clause):
        names.add("toefl")
    return names


def has_exam_restriction(source_text: str) -> bool:
    clauses = re.split(r"[;；,，。\n]", source_text)
    explicit = any(
        (_NEGATIVE_POLICY.search(clause) or _POSITIVE_POLICY.search(clause))
        and _clause_exams(clause)
        for clause in clauses
    )
    named = set().union(*(_clause_exams(clause) for clause in clauses))
    return bool(explicit or len(named) >= 2)


def exam_restrictions_supported(
    source_text: str, accepted: list[str] | None, excluded: list[str] | None
) -> bool:
    """Ground CEFR exam lists in explicit source polarity, or keep them unknown."""
    if accepted is None and excluded is None:
        return not has_exam_restriction(source_text)
    if not has_exam_restriction(source_text):
        return False
    source_accepted: set[str] = set()
    source_excluded: set[str] = set()
    exclusive_sets: list[set[str]] = []
    for clause in re.split(r"[;；,，。\n]", source_text):
        names = _clause_exams(clause)
        if not names:
            continue
        if _AMBIGUOUS_POLICY.search(clause):
            return False
        negative = _NEGATIVE_POLICY.search(clause) is not None
        positive = _POSITIVE_POLICY.search(_NEGATIVE_POLICY.sub("", clause)) is not None
        if negative and positive:
            return False
        if negative:
            source_excluded.update(names)
        elif positive:
            source_accepted.update(names)
        elif len(names) >= 2:
            return False
        if _EXCLUSIVE_POLICY.search(clause):
            exclusive_sets.append(names)
    if source_accepted & source_excluded:
        return False
    if any(source_accepted != names for names in exclusive_sets):
        return False
    return (
        source_accepted == {exam_key(name) for name in accepted or []}
        and source_excluded == {exam_key(name) for name in excluded or []}
    )
