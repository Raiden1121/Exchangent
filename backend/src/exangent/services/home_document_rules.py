"""Page-grounded home notice drafts that never infer eligibility from prose."""

import re
from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader

from exangent.domain.models import Evidence, Requirement


@dataclass(frozen=True)
class PageSection:
    page: int
    heading: str
    exact_text: str


@dataclass(frozen=True)
class HomeRuleDraftResult:
    requirements: list[Requirement]
    administrative_tasks: list[Requirement]
    coverage: dict[str, str]


def pdf_page_sections(content: bytes) -> list[PageSection]:
    """Keep each PDF page as a separate citable unit."""
    reader = PdfReader(BytesIO(content), strict=False)
    return [
        PageSection(page=index, heading="", exact_text=page.extract_text() or "")
        for index, page in enumerate(reader.pages, start=1)
    ]


def _numbered_clauses(text: str) -> list[str]:
    marks = list(re.finditer(r"(?m)^[ \t]*[1-9]\.\s*", text))
    if not marks:
        return [text.strip()] if text.strip() else []
    return [
        text[mark.start(): marks[index + 1].start() if index + 1 < len(marks) else len(text)].strip()
        for index, mark in enumerate(marks)
    ]


def _between(text: str, start: str, end: str) -> str:
    match = re.search(start, text, re.MULTILINE)
    if not match:
        return ""
    suffix = text[match.end():]
    end_match = re.search(end, suffix, re.MULTILINE)
    return suffix[:end_match.start() if end_match else len(suffix)]


def draft_home_sections(sections: list[PageSection], filename: str) -> HomeRuleDraftResult:
    """Preserve eligibility and language clauses for review with exact page citations.

    Numeric and nationality prose remains unparsed unless a later structured
    rule is independently supported and reviewed.
    """
    requirements: list[Requirement] = []
    for section in sections:
        text = section.exact_text
        qualification = _between(text, r"^[ \t]*三、\s*申請資格\s*:?", r"^[ \t]*四、")
        language = _between(text, r"^[ \t]*六、\s*語言能力\s*", r"^[ \t]*七、")
        clauses = _numbered_clauses(qualification)
        if language.strip():
            admin_start = language.find("檢定成績需於")
            if admin_start >= 0:
                clauses.append(language[:admin_start].strip())
                administrative_clause = language[admin_start:].strip()
                if administrative_clause in text:
                    requirements.append(Requirement(
                        side="home", field="unparsed", operator="unparsed",
                        value=administrative_clause,
                        evidence=Evidence(kind="home_pdf", title=filename,
                                          excerpt=administrative_clause, page=section.page),
                        home_rule_classification="administrative",
                        home_rule_classification_confirmed=True,
                    ))
            else:
                clauses.append(language.strip())
        for clause in clauses:
            if not clause or clause not in text:
                continue
            evidence = Evidence(kind="home_pdf", title=filename, excerpt=clause, page=section.page)
            requirements.append(Requirement(
                side="home", field="unparsed", operator="unparsed", value=clause,
                evidence=evidence, mandatory=True,
                home_rule_classification="unresolved",
                home_rule_classification_confirmed=False,
            ))
        if "步驟" in text and ("必繳" in text or "繳交" in text):
            for line in text.splitlines():
                item = line.strip()
                if not item or len(item) > 500 or not re.search(
                    r"必繳|選繳|請務必|請至註冊組|截止|逾期|繳交.*(?:文件|資料|申請)", item
                ):
                    continue
                if item not in text:
                    continue
                requirements.append(Requirement(
                    side="home", field="unparsed", operator="unparsed", value=item,
                    evidence=Evidence(kind="home_pdf", title=filename,
                                      excerpt=item, page=section.page),
                    home_rule_classification="administrative",
                    home_rule_classification_confirmed=True,
                ))
    administrative = [
        rule for rule in requirements if rule.home_rule_classification == "administrative"
    ]
    coverage = {
        "eligibility": "unresolved" if any(
            rule.home_rule_classification == "unresolved" for rule in requirements
        ) else "missing",
        "administrative": "found" if administrative else "missing",
    }
    return HomeRuleDraftResult(requirements, administrative, coverage)
