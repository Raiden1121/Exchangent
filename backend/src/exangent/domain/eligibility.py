from exangent.domain.models import (
    Candidate,
    EligibilityResult,
    Profile,
    Requirement,
    RequirementCheck,
)


def _compare(actual: object, operator: str, expected: object) -> str:
    if actual is None or actual == "":
        return "unknown"
    if operator == "gte":
        try:
            return "met" if float(actual) >= float(expected) else "unmet"
        except (ValueError, TypeError):
            return "unknown"
    if operator == "eq":
        return "met" if str(actual).casefold() == str(expected).casefold() else "unmet"
    if operator in {"in", "not_in"} and isinstance(expected, list):
        found = str(actual).casefold() in {str(item).casefold() for item in expected}
        return "met" if (found == (operator == "in")) else "unmet"
    return "unknown"


def _check(requirement: Requirement, profile: Profile) -> RequirementCheck:
    field = requirement.field
    if field == "language" and isinstance(requirement.value, dict):
        required = requirement.value
        exam = str(required.get("exam", ""))
        matching = [test for test in profile.language_tests if test.exam.casefold() == exam.casefold()]
        if not matching:
            status = "unknown"
        else:
            statuses = []
            for test in matching:
                outcome = _compare(test.score, requirement.operator, required.get("score"))
                for section, minimum in required.get("sections", {}).items():
                    outcome_section = _compare(test.sections.get(section), "gte", minimum)
                    if outcome_section == "unmet":
                        outcome = "unmet"
                    elif outcome_section == "unknown" and outcome != "unmet":
                        outcome = "unknown"
                statuses.append(outcome)
            status = "met" if "met" in statuses else ("unknown" if "unknown" in statuses else "unmet")
    elif field == "grade":
        value = requirement.value
        if not isinstance(value, dict) or profile.grade_scale.casefold() != str(value.get("scale", "")).casefold():
            status = "unknown"
        else:
            status = _compare(profile.grade, requirement.operator, value.get("minimum"))
    elif field == "unparsed":
        status = "unknown"
    else:
        status = _compare(getattr(profile, field, None), requirement.operator, requirement.value)
    return RequirementCheck(requirement=requirement, status=status, reason={
        "met": "已符合此項條件",
        "unmet": "未符合此項條件",
        "unknown": "資料或條件不足，無法判定",
    }[status])


def evaluate_candidate(candidate: Candidate, profile: Profile) -> EligibilityResult:
    checks = [_check(rule, profile) for rule in candidate.requirements if rule.mandatory]
    issues = []
    if not candidate.home_reviewed:
        issues.append("尚未核對母校交換文件")
    if not candidate.host_verified:
        issues.append("尚未確認目標校官方來源")
    if any(check.status == "unmet" for check in checks):
        status = "ineligible"
    elif issues or any(check.status == "unknown" for check in checks):
        status = "unknown"
    else:
        status = "eligible"
    return EligibilityResult(status=status, checks=checks, issues=issues)
