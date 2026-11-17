from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from exangent.domain.language import (
    exam_key,
    exam_restrictions_supported,
    language_key,
)
from exangent.domain.language_scores import (
    MappedLanguageLevel,
    map_language_test,
    validate_language_test,
)
from exangent.domain.models import (
    AdvisorSlot,
    Candidate,
    EligibilityCoverage,
    EligibilityCoverageSource,
    EligibilityEvidenceState,
    EligibilityResult,
    Evidence,
    EvidenceConflict,
    HomeAdministrativeTodo,
    HomeDocumentEvidenceState,
    HomeScreeningResult,
    HostPageEvidenceState,
    LanguageTest,
    MissingFieldPrompt,
    Profile,
    ProfileFacts,
    Requirement,
    RequirementCheck,
)
from exangent.domain.sources import canonicalize_https_url

_CEFR_LEVEL_RANKS = {level: rank for rank, level in enumerate(("A1", "A2", "B1", "B2", "C1", "C2"))}


def _same_grade_scale(actual: str, expected: object) -> bool:
    if not actual or expected in (None, ""):
        return False
    if actual.casefold() == str(expected).casefold():
        return True
    try:
        left, right = Decimal(actual), Decimal(str(expected))
    except InvalidOperation:
        return False
    return left.is_finite() and right.is_finite() and left == right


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


def _degree_key(value: object) -> str:
    normalized = str(value).strip().casefold().replace("'", "").replace("’", "")
    return {
        "bachelor": "bachelor", "bachelors": "bachelor", "學士": "bachelor",
        "master": "master", "masters": "master", "碩士": "master",
        "phd": "doctor", "doctor": "doctor", "doctoral": "doctor", "博士": "doctor",
    }.get(normalized, normalized)


def _status_reason(status: str) -> str:
    return {
        "met": "已符合此項條件",
        "unmet": "未符合此項條件",
        "unknown": "資料或條件不足，無法判定",
    }[status]


def _combine(statuses: list[str], operator: str) -> str:
    if not statuses:
        return "unknown"
    if operator == "all_of":
        if "unmet" in statuses:
            return "unmet"
        if "unknown" in statuses:
            return "unknown"
        return "met"
    if "met" in statuses:
        return "met"
    if "unknown" in statuses:
        return "unknown"
    return "unmet"


def _check_cefr_level(requirement: Requirement, profile: Profile) -> str:
    return _cefr_details(requirement, profile)[0]


def _cefr_details(
    requirement: Requirement, profile: Profile
) -> tuple[str, LanguageTest | None, MappedLanguageLevel | None]:
    value = requirement.value
    if not isinstance(value, dict):
        return "unknown", None, None

    framework = str(value.get("framework", ""))
    language = str(value.get("language", "")).strip()
    minimum_level = str(value.get("minimum_level", "")).upper()
    if framework.casefold() != "cefr" or not language or minimum_level not in _CEFR_LEVEL_RANKS:
        return "unknown", None, None
    if requirement.operator not in {"eq", "gte"}:
        return "unknown", None, None
    accepted = value.get("accepted_exams")
    excluded = value.get("excluded_exams")
    if any(
        entry is not None and (not isinstance(entry, list) or not entry or not all(
            isinstance(name, str) and name.strip() for name in entry
        )) for entry in (accepted, excluded)
    ):
        return "unknown", None, None
    if not exam_restrictions_supported(requirement.evidence.excerpt, accepted, excluded):
        return "unknown", None, None
    allowed = {exam_key(name) for name in accepted} if accepted is not None else None
    blocked = {exam_key(name) for name in excluded} if excluded is not None else set()

    required_rank = _CEFR_LEVEL_RANKS[minimum_level]
    statuses: list[tuple[str, LanguageTest | None, MappedLanguageLevel | None]] = []
    for credential in profile.language_levels:
        if credential.framework.casefold() != "cefr" or language_key(credential.language) != language_key(language):
            continue
        if allowed is not None or blocked:
            statuses.append(("unknown", None, None))
            continue
        actual_level = credential.level.upper()
        if actual_level not in _CEFR_LEVEL_RANKS:
            statuses.append(("unknown", None, None))
        elif requirement.operator == "eq":
            statuses.append(("met" if actual_level == minimum_level else "unmet", None, None))
        else:
            actual_rank = _CEFR_LEVEL_RANKS[actual_level]
            statuses.append(("met" if actual_rank >= required_rank else "unmet", None, None))
    for test in profile.language_tests:
        key = exam_key(test.exam)
        if (allowed is not None and key not in allowed) or key in blocked:
            continue
        mapped = map_language_test(test)
        if mapped.language is None or language_key(mapped.language) != language_key(language):
            continue
        if mapped.status != "mapped" or mapped.level not in _CEFR_LEVEL_RANKS:
            statuses.append(("unknown", test, mapped))
        else:
            rank = _CEFR_LEVEL_RANKS[mapped.level]
            passed = mapped.level == minimum_level if requirement.operator == "eq" else rank >= required_rank
            statuses.append(("met" if passed else "unmet", test, mapped))
    for desired in ("met", "unknown", "unmet"):
        for outcome in statuses:
            if outcome[0] == desired:
                return outcome
    return "unknown", None, None


def _language_check_details(
    requirement: Requirement, profile: Profile, status: str
) -> tuple[str, str | None, str | None, bool]:
    reason = _status_reason(status)
    value = requirement.value
    if requirement.field != "language" or not isinstance(value, dict) or "framework" not in value:
        return reason, None, None, False
    _, test, mapped = _cefr_details(requirement, profile)
    if test is None or mapped is None or mapped.status != "mapped":
        return reason, None, None, False
    name = {"toeic_lr": "TOEIC", "toefl_ibt": "TOEFL iBT", "toefl_itp": "TOEFL ITP",
            "ielts": "IELTS", "tfi": "TFI"}.get(exam_key(test.exam), test.exam)
    suffix = "（總分估計）" if mapped.estimated else ""
    score_label = f" {test.score:g}" if test.score is not None else ""
    reason += f"；{name}{score_label} → CEFR {mapped.level} 參考級別{suffix}（{mapped.source_version}）"
    return reason, mapped.source_url, mapped.source_version, mapped.estimated


def _check_language_exam(requirement: Requirement, profile: Profile) -> str:
    value = requirement.value
    if not isinstance(value, dict):
        return "unknown"

    exam = str(value.get("exam", "")).strip()
    if not exam or requirement.operator is None:
        return "unknown"
    matching = [test for test in profile.language_tests if exam_key(test.exam) == exam_key(exam)]
    if not matching:
        return "unknown"

    statuses = []
    for test in matching:
        try:
            test = validate_language_test(test)
        except ValueError:
            statuses.append("unknown")
            continue
        actual = test.score
        if exam_key(exam) == "toefl_ibt":
            required_scale = value.get("score_scale")
            if required_scale is None:
                try:
                    required_scale = "0-120" if float(value.get("score")) > 6 else None
                except (TypeError, ValueError):
                    required_scale = None
            test_scale = test.score_scale or ("0-120" if test.score is not None and test.score > 6 else None)
            if required_scale is None or test_scale is None:
                statuses.append("unknown")
                continue
            if test_scale != required_scale:
                if test_scale == "1-6" and required_scale == "0-120" and not value.get("sections"):
                    actual = test.reported_legacy_total
                else:
                    statuses.append("unknown")
                    continue
        sections = value.get("sections", {})
        outcome = (
            "met" if value.get("score") is None and isinstance(sections, dict) and sections else
            _compare(actual, requirement.operator, value.get("score"))
        )
        if not isinstance(sections, dict):
            return "unknown"
        for section, minimum in sections.items():
            section_status = _compare(test.sections.get(section), "gte", minimum)
            if section_status == "unmet":
                outcome = "unmet"
            elif section_status == "unknown" and outcome != "unmet":
                outcome = "unknown"
        statuses.append(outcome)
    return "met" if "met" in statuses else ("unknown" if "unknown" in statuses else "unmet")


def _check_leaf(requirement: Requirement, profile: Profile) -> str:
    field = requirement.field
    if field is None or requirement.operator is None:
        return "unknown"
    if field == "language" and isinstance(requirement.value, dict):
        if "framework" in requirement.value:
            return _check_cefr_level(requirement, profile)
        return _check_language_exam(requirement, profile)
    elif field == "grade":
        value = requirement.value
        if not isinstance(value, dict) or not _same_grade_scale(profile.grade_scale, value.get("scale")):
            return "unknown"
        return _compare(profile.grade, requirement.operator, value.get("minimum"))
    elif field == "unparsed":
        return "unknown"
    elif field == "degree" and requirement.operator in {"eq", "in", "not_in"}:
        expected = requirement.value
        if isinstance(expected, list):
            expected = [_degree_key(item) for item in expected]
        else:
            expected = _degree_key(expected)
        return _compare(_degree_key(profile.degree), requirement.operator, expected)
    return _compare(getattr(profile, field, None), requirement.operator, requirement.value)


def requirement_fact_status(
    requirement: Requirement | dict, facts: ProfileFacts | dict
) -> str:
    """Check whether confirmed applicant facts satisfy one reviewed rule."""
    rule = Requirement.model_validate(requirement)
    profile = ProfileFacts.model_validate(facts)
    if rule.all_of is not None:
        statuses = [
            requirement_fact_status(child, profile)
            for child in rule.all_of
            if child.mandatory
        ]
        return _combine(statuses, "all_of")
    if rule.any_of is not None:
        statuses = [
            requirement_fact_status(child, profile)
            for child in rule.any_of
            if child.mandatory
        ]
        return _combine(statuses, "any_of")
    return _check_leaf(rule, profile)


def refresh_missing_requirement_prompts(
    prompts: list[MissingFieldPrompt | dict], facts: ProfileFacts | dict
) -> list[MissingFieldPrompt]:
    """Recompute each rule prompt after facts change, including its next missing slot."""
    profile = ProfileFacts.model_validate(facts)
    refreshed: dict[tuple[str, str, str], MissingFieldPrompt] = {}
    for value in prompts:
        prompt = MissingFieldPrompt.model_validate(value)
        requirement = prompt.requirement
        if requirement is None or requirement_fact_status(requirement, profile) != "unknown":
            continue
        fields = list(dict.fromkeys(_missing_slots(requirement, profile))) or [prompt.field]
        for field in fields:
            question = _FOLLOW_UP_QUESTIONS[field]
            rule_value = requirement.value if isinstance(requirement.value, dict) else {}
            if field == "language_tests" and requirement.field == "language":
                exam = str(rule_value.get("exam", "")).strip()
                if exam:
                    details = []
                    if rule_value.get("score") is not None:
                        details.append(f"總分至少 {rule_value['score']}")
                    sections = rule_value.get("sections", {})
                    if isinstance(sections, dict):
                        details.extend(
                            f"{name} 至少 {minimum} 分"
                            for name, minimum in sections.items()
                        )
                    suffix = f"（{'、'.join(details)}）" if details else ""
                    question = f"你有符合頁面要求的 {exam} 檢定成績嗎{suffix}？"
            elif field == "language_levels" and requirement.field == "language":
                framework = str(rule_value.get("framework", "CEFR"))
                language = str(rule_value.get("language", "")).strip()
                level = str(rule_value.get("minimum_level", "")).strip()
                if language and level:
                    question = f"你能提供 {language} 的 {framework} {level} 級別嗎？"

            refreshed_prompt = prompt.model_copy(
                update={"field": field, "question": question}
            )
            key = (
                field,
                prompt.candidate_id,
                requirement.model_dump_json(),
            )
            refreshed.setdefault(key, refreshed_prompt)
    return list(refreshed.values())


def _check(requirement: Requirement, profile: Profile) -> RequirementCheck:
    if requirement.all_of is not None:
        children = requirement.all_of
        subchecks = [_check(child, profile) for child in children]
        active_statuses = [
            check.status for child, check in zip(children, subchecks) if child.mandatory
        ]
        status = _combine(active_statuses, "all_of")
    elif requirement.any_of is not None:
        children = requirement.any_of
        subchecks = [_check(child, profile) for child in children]
        active_statuses = [
            check.status for child, check in zip(children, subchecks) if child.mandatory
        ]
        status = _combine(active_statuses, "any_of")
    else:
        subchecks = []
        status = _check_leaf(requirement, profile)
    reason, reference_url, reference_version, reference_estimated = _language_check_details(
        requirement, profile, status
    ) if not subchecks else (_status_reason(status), None, None, False)
    return RequirementCheck(
        requirement=requirement,
        status=status,
        reason=reason,
        reference_url=reference_url,
        reference_version=reference_version,
        reference_estimated=reference_estimated,
        subchecks=subchecks,
    )


_FOLLOW_UP_QUESTIONS: dict[AdvisorSlot, str] = {
    "home_institution": "你目前就讀哪一所大學？",
    "degree": "你目前就讀的學位類別是什麼？",
    "year": "你預計出發時會是大學幾年級？",
    "major": "你的主修科系是什麼？",
    "grade": "你目前可提供的 GPA 或平均成績是多少？",
    "grade_scale": "你的成績使用哪一種滿分或評分尺度？",
    "language_tests": "你有符合頁面要求的英語檢定成績嗎？",
    "language_levels": "你目前可直接確認的 CEFR 語言級別與語言是什麼？",
    "nationality": "你的國籍或護照身份是什麼？",
    "term": "你預計申請哪一個交換學期？",
    "preferences": "你想補充哪一項交換偏好？",
}


def _is_usable_host_source(source: HostPageEvidenceState) -> bool:
    return (
        source.approval_status == "approved"
        and source.provenance is not None
        and source.authorized_at is not None
        and source.readable
        and source.current_version
        and source.freshness == "fresh"
    )


def _home_source_for(
    requirement: Requirement, evidence_state: EligibilityEvidenceState
) -> HomeDocumentEvidenceState | None:
    if requirement.evidence.kind != "home_pdf":
        return None
    if requirement.source_id and requirement.source_id.startswith("home_pdf:document:"):
        return next(
            (
                source
                for source in evidence_state.home_sources
                if source.source_id == requirement.source_id
                and source.reviewed
                and source.rules_reviewed
            ),
            None,
        )
    matching_sources = [
        source
        for source in evidence_state.home_sources
        if source.filename == requirement.evidence.title
    ]
    if len(matching_sources) != 1:
        return None
    source = matching_sources[0]
    return source if source.reviewed and source.rules_reviewed else None


def _host_source_for(
    requirement: Requirement, evidence_state: EligibilityEvidenceState
) -> HostPageEvidenceState | None:
    if requirement.evidence.kind != "host_web":
        return None
    rule_url = requirement.evidence.url
    if rule_url:
        try:
            rule_url = canonicalize_https_url(rule_url)
        except ValueError:
            return None
    for source in evidence_state.host_sources:
        if rule_url and source.canonical_url == rule_url:
            return source
        if not rule_url and requirement.source_id == source.source_id:
            return source
    return None


def _host_source_problem(source: HostPageEvidenceState | None) -> str:
    if source is None:
        return "host_source_missing"
    if source.approval_status != "approved" or source.provenance is None or source.authorized_at is None:
        return "host_source_unapproved"
    if not source.current_version:
        return f"host_source_version_changed:{source.topic_class}"
    if source.freshness != "fresh":
        return f"host_source_stale:{source.topic_class}"
    if not source.readable:
        return "host_source_unreadable"
    if not source.requirements_covered:
        return "host_requirements_not_covered"
    return ""


def _source_coverage_records(
    evidence_state: EligibilityEvidenceState,
) -> list[EligibilityCoverageSource]:
    records = [
        EligibilityCoverageSource(
            side="home",
            source_id=source.source_id,
            status="covered" if source.reviewed and source.rules_reviewed else "not_reviewed",
            version=source.content_hash,
        )
        for source in evidence_state.home_sources
    ]
    for source in evidence_state.host_sources:
        problem = _host_source_problem(source)
        status = {
            "": "covered",
            "host_source_missing": "missing",
            "host_source_unapproved": "unapproved",
            "host_source_version_changed": "version_changed",
            "host_source_stale": "stale",
            "host_source_unreadable": "unreadable",
            "host_requirements_not_covered": "not_covered",
        }.get(problem.split(":", 1)[0], "missing")
        records.append(
            EligibilityCoverageSource(
                side="host",
                source_id=source.source_id,
                status=status,
                version=source.content_hash,
                page_id=source.page_id,
                url=source.canonical_url,
                topic_class=source.topic_class,
                fetched_at=source.fetched_at,
                approval_status=source.approval_status,
                requirements_covered=source.requirements_covered,
            )
        )
    if not evidence_state.home_sources:
        records.append(
            EligibilityCoverageSource(
                side="home", source_id="home_pdf:missing", status="missing"
            )
        )
    if not evidence_state.host_sources:
        records.append(
            EligibilityCoverageSource(
                side="host", source_id="host_web:missing", status="missing"
            )
        )
    return records


def _rule_is_trusted(
    requirement: Requirement, evidence_state: EligibilityEvidenceState
) -> tuple[bool, str]:
    if not evidence_state.candidate_reviewed:
        return False, "candidate_not_reviewed"
    if requirement.side == "home":
        source = _home_source_for(requirement, evidence_state)
        return (source is not None, "" if source else "home_source_not_reviewed")
    source = _host_source_for(requirement, evidence_state)
    problem = _host_source_problem(source)
    return (not problem, problem)


def _requirement_evidence_is_covered(
    requirement: Requirement, evidence_state: EligibilityEvidenceState
) -> bool:
    if requirement.all_of is not None:
        children = [child for child in requirement.all_of if child.mandatory]
        return bool(children) and all(
            _requirement_evidence_is_covered(child, evidence_state) for child in children
        )
    if requirement.any_of is not None:
        children = [child for child in requirement.any_of if child.mandatory]
        return bool(children) and any(
            _requirement_evidence_is_covered(child, evidence_state) for child in children
        )
    return _rule_is_trusted(requirement, evidence_state)[0]


def _rule_leaves(
    requirements: list[Requirement],
    *,
    all_of_only: bool = True,
    include_optional: bool = False,
):
    for requirement in requirements:
        if not requirement.mandatory and not include_optional:
            continue
        if requirement.all_of is not None:
            yield from _rule_leaves(
                requirement.all_of,
                all_of_only=all_of_only,
                include_optional=include_optional,
            )
        elif requirement.any_of is not None:
            if not all_of_only:
                yield from _rule_leaves(
                    requirement.any_of,
                    all_of_only=all_of_only,
                    include_optional=include_optional,
                )
        else:
            yield requirement


def _requirement_branches(requirement: Requirement) -> list[list[Requirement]]:
    if requirement.all_of is not None:
        branches: list[list[Requirement]] = [[]]
        children = [child for child in requirement.all_of if child.mandatory]
        for child in children:
            child_branches = _requirement_branches(child)
            if not child_branches:
                return []
            branches = [left + right for left in branches for right in child_branches]
        return branches
    if requirement.any_of is not None:
        return [
            branch
            for child in requirement.any_of
            if child.mandatory
            for branch in _requirement_branches(child)
        ]
    return [[requirement]]


def _requirement_sets_branches(requirements: list[Requirement]) -> list[list[Requirement]]:
    branches: list[list[Requirement]] = [[]]
    for requirement in requirements:
        if not requirement.mandatory:
            continue
        rule_branches = _requirement_branches(requirement)
        if not rule_branches:
            return []
        branches = [left + right for left in branches for right in rule_branches]
    return branches


def _numeric_minimum(requirement: Requirement) -> float | None:
    value = requirement.value
    if requirement.field == "grade" and isinstance(value, dict):
        value = value.get("minimum")
    try:
        return float(value) if requirement.operator == "gte" else None
    except (TypeError, ValueError):
        return None


def _positive_values(requirement: Requirement) -> set[str] | None:
    if requirement.operator == "eq":
        return {str(requirement.value).strip().casefold()}
    if requirement.operator == "in" and isinstance(requirement.value, list):
        return {str(value).strip().casefold() for value in requirement.value}
    return None


def _constraints_are_incompatible(requirements: list[Requirement]) -> bool:
    allowed: set[str] | None = None
    excluded: set[str] = set()
    minimum: float | None = None
    for requirement in requirements:
        positive = _positive_values(requirement)
        if positive is not None:
            allowed = positive if allowed is None else allowed.intersection(positive)
        if requirement.operator == "not_in" and isinstance(requirement.value, list):
            excluded.update(str(value).strip().casefold() for value in requirement.value)
        bound = _numeric_minimum(requirement)
        if bound is not None:
            minimum = bound if minimum is None else max(minimum, bound)

    if allowed is None:
        return False
    possible = allowed - excluded
    if minimum is not None:
        possible = {
            value
            for value in possible
            if _as_number(value) is None or _as_number(value) >= minimum
        }
    return not possible


def _as_number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def _branch_is_consistent(branch: list[Requirement]) -> bool:
    fields = {rule.field for rule in branch if rule.field is not None}
    return all(
        not _constraints_are_incompatible(
            [rule for rule in branch if rule.field == field]
        )
        for field in fields
    )


def _branch_conflicts(
    home_branch: list[Requirement], host_branch: list[Requirement]
) -> list[tuple[Requirement, Requirement]]:
    conflicts = []
    fields = {rule.field for rule in home_branch if rule.field is not None}
    for field in fields:
        home_field_rules = [rule for rule in home_branch if rule.field == field]
        host_field_rules = [rule for rule in host_branch if rule.field == field]
        if not host_field_rules:
            continue
        if _constraints_are_incompatible(home_field_rules + host_field_rules):
            conflicts.extend(
                (home_rule, host_rule)
                for home_rule in home_field_rules
                for host_rule in host_field_rules
            )
    return conflicts


def _conflicting_rules(
    home_rules: list[Requirement],
    host_rules: list[Requirement],
    evidence_state: EligibilityEvidenceState,
) -> list[tuple[Requirement, Requirement, str]]:
    home_branches = _requirement_sets_branches(home_rules)
    host_branches = _requirement_sets_branches(host_rules)
    consistent_home = [branch for branch in home_branches if _branch_is_consistent(branch)]
    consistent_host = [branch for branch in host_branches if _branch_is_consistent(branch)]
    # An untrusted alternative could still satisfy the source's OR condition;
    # do not report a cross-source conflict while that possibility is unknown.
    if any(
        not all(_rule_is_trusted(rule, evidence_state)[0] for rule in branch)
        for branch in [*consistent_home, *consistent_host]
    ):
        return []
    viable_home = consistent_home
    viable_host = consistent_host
    if not viable_home or not viable_host:
        return []

    all_conflicts: list[tuple[Requirement, Requirement, str]] = []
    for home_branch in viable_home:
        for host_branch in viable_host:
            conflicts = _branch_conflicts(home_branch, host_branch)
            if not conflicts:
                return []
            all_conflicts.extend(
                (home_rule, host_rule, "home_host_requirements_disagree")
                for home_rule, host_rule in conflicts
            )

    unique: dict[tuple[str, str], tuple[Requirement, Requirement, str]] = {}
    for home_rule, host_rule, reason in all_conflicts:
        key = (home_rule.source_id or "", host_rule.source_id or "")
        unique.setdefault(key, (home_rule, host_rule, reason))
    return list(unique.values())


def _override_check(
    check: RequirementCheck,
    requirement: Requirement,
    *,
    status: str,
    reason: str,
) -> RequirementCheck:
    if check.requirement is requirement:
        return check.model_copy(update={"status": status, "reason": reason})
    if not check.subchecks:
        return check
    subchecks = [
        _override_check(child, requirement, status=status, reason=reason)
        for child in check.subchecks
    ]
    children = check.requirement.all_of or check.requirement.any_of or []
    operator = "all_of" if check.requirement.all_of is not None else "any_of"
    combined = _combine(
        [
            subcheck.status
            for child, subcheck in zip(children, subchecks)
            if child.mandatory
        ],
        operator,
    )
    return check.model_copy(
        update={"subchecks": subchecks, "status": combined, "reason": _status_reason(combined)}
    )


def _requirement_checks(
    requirement: Requirement,
    facts: ProfileFacts,
    evidence_state: EligibilityEvidenceState,
    issues: list[str],
    *,
    required: bool = True,
) -> RequirementCheck:
    if requirement.all_of is not None:
        subchecks = [
            _requirement_checks(
                child,
                facts,
                evidence_state,
                issues,
                required=required and child.mandatory,
            )
            for child in requirement.all_of
        ]
        statuses = [
            child.status
            for requirement_child, child in zip(requirement.all_of, subchecks)
            if requirement_child.mandatory
        ]
        status = _combine(statuses, "all_of")
        return RequirementCheck(
            requirement=requirement,
            status=status,
            reason=_status_reason(status),
            subchecks=subchecks,
        )
    if requirement.any_of is not None:
        subchecks = [
            _requirement_checks(
                child,
                facts,
                evidence_state,
                issues,
                required=required and child.mandatory,
            )
            for child in requirement.any_of
        ]
        statuses = [
            child.status
            for requirement_child, child in zip(requirement.any_of, subchecks)
            if requirement_child.mandatory
        ]
        status = _combine(statuses, "any_of")
        return RequirementCheck(
            requirement=requirement,
            status=status,
            reason=_status_reason(status),
            subchecks=subchecks,
        )

    trusted, trust_reason = _rule_is_trusted(requirement, evidence_state)
    if not trusted:
        if required:
            issues.append(trust_reason)
        status = "unknown"
    else:
        status = _check_leaf(requirement, facts)
    reason, reference_url, reference_version, reference_estimated = (
        _language_check_details(requirement, facts, status)
        if trusted else (trust_reason, None, None, False)
    )
    return RequirementCheck(
        requirement=requirement,
        status=status,
        reason=reason,
        reference_url=reference_url,
        reference_version=reference_version,
        reference_estimated=reference_estimated,
    )


def _missing_slots(requirement: Requirement, facts: ProfileFacts) -> list[AdvisorSlot]:
    if requirement.all_of is not None:
        return [slot for child in requirement.all_of for slot in _missing_slots(child, facts)]
    if requirement.any_of is not None:
        return [slot for child in requirement.any_of for slot in _missing_slots(child, facts)]

    field = requirement.field
    if field == "grade":
        value = requirement.value if isinstance(requirement.value, dict) else {}
        if facts.grade is None:
            return ["grade"]
        if not _same_grade_scale(facts.grade_scale, value.get("scale")):
            return ["grade_scale"]
        return []
    if field == "language":
        value = requirement.value if isinstance(requirement.value, dict) else {}
        if "framework" in value:
            if _check_cefr_level(requirement, facts) != "unknown":
                return []
            language = str(value.get("language", "")).casefold()
            framework = str(value.get("framework", "CEFR")).casefold()
            if not any(
                item.framework.casefold() == framework and language_key(item.language) == language_key(language)
                for item in facts.language_levels
            ):
                return ["language_tests" if value.get("accepted_exams") else "language_levels"]
            return []
        exam = exam_key(str(value.get("exam", "")))
        matching = [item for item in facts.language_tests if exam_key(item.exam) == exam]
        if not matching:
            return ["language_tests"]
        sections = value.get("sections", {})
        if isinstance(sections, dict) and any(
            section not in matching[-1].sections for section in sections
        ):
            return ["language_tests"]
        return []

    if field in {"home_institution", "degree", "major", "nationality", "term"}:
        if not str(getattr(facts, field, "")).strip():
            return [field]  # type: ignore[list-item]
    elif field == "year" and facts.year is None:
        return ["year"]
    return []


def _missing_prompts(
    requirement: Requirement,
    check: RequirementCheck,
    candidate_id: str,
    facts: ProfileFacts,
    evidence_state: EligibilityEvidenceState,
) -> list[MissingFieldPrompt]:
    if not requirement.mandatory or check.status != "unknown":
        return []
    if requirement.all_of is not None or requirement.any_of is not None:
        prompts = []
        for child_rule, child_check in zip(
            requirement.all_of or requirement.any_of or [], check.subchecks
        ):
            prompts.extend(
                _missing_prompts(
                    child_rule,
                    child_check,
                    candidate_id,
                    facts,
                    evidence_state,
                )
            )
        return prompts

    if not _rule_is_trusted(requirement, evidence_state)[0]:
        return []

    prompts = []
    for field in dict.fromkeys(_missing_slots(requirement, facts)):
        question = _FOLLOW_UP_QUESTIONS[field]
        if field == "language_tests" and isinstance(requirement.value, dict):
            exam = str(requirement.value.get("exam", "")).strip()
            if exam:
                question = f"你有符合頁面要求的 {exam} 檢定成績嗎？"
        prompts.append(
            MissingFieldPrompt(
                field=field,
                candidate_id=candidate_id,
                question=question,
                reason="required_by_confirmed_eligibility_rule",
                requirement=requirement,
                citations=[requirement.evidence],
            )
        )
    return prompts


def _citation_for_home_source(source: HomeDocumentEvidenceState) -> Evidence:
    return Evidence(kind="home_pdf", title=source.filename, excerpt="", observed_at=None)


def _citation_for_host_source(source: HostPageEvidenceState) -> Evidence:
    return Evidence(
        kind="host_web",
        title=f"Official {source.topic_class} page",
        excerpt="",
        url=source.canonical_url,
        observed_at=source.fetched_at.isoformat() if source.fetched_at else None,
    )


def _dedupe_citations(citations: list[Evidence]) -> list[Evidence]:
    unique: dict[tuple[object, ...], Evidence] = {}
    for citation in citations:
        key = (
            citation.kind,
            citation.title,
            citation.page,
            citation.url,
            citation.observed_at,
            citation.excerpt,
            citation.source_version,
            citation.source_sha256,
        )
        unique.setdefault(key, citation)
    return list(unique.values())


def evaluate(
    confirmed_facts: ProfileFacts | dict,
    candidate: Candidate | dict,
    home_rules: list[Requirement | dict],
    host_rules: list[Requirement | dict],
    evidence_state: EligibilityEvidenceState | dict,
) -> EligibilityResult:
    """Evaluate only reviewed home rules and current, approved host evidence."""
    facts = ProfileFacts.model_validate(confirmed_facts)
    candidate_model = Candidate.model_validate(candidate)
    home_rule_models = [Requirement.model_validate(rule) for rule in home_rules]
    host_rule_models = [Requirement.model_validate(rule) for rule in host_rules]
    evidence = EligibilityEvidenceState.model_validate(evidence_state)
    if not candidate_model.home_reviewed and evidence.candidate_reviewed:
        evidence = evidence.model_copy(update={"candidate_reviewed": False})

    issues: list[str] = []
    if not evidence.candidate_reviewed or not candidate_model.home_reviewed:
        issues.append("candidate_not_reviewed")

    home_covered = (
        evidence.candidate_reviewed
        and candidate_model.home_reviewed
        and bool(evidence.home_sources)
        and all(source.reviewed and source.rules_reviewed for source in evidence.home_sources)
    )
    mandatory_host_rules = [rule for rule in host_rule_models if rule.mandatory]
    if mandatory_host_rules:
        host_covered = evidence.candidate_reviewed and all(
            _requirement_evidence_is_covered(rule, evidence)
            for rule in mandatory_host_rules
        )
    else:
        host_covered = evidence.candidate_reviewed and any(
            _is_usable_host_source(source) and source.requirements_covered
            for source in evidence.host_sources
        )
    if not home_covered:
        issues.append("home_evidence_not_covered")
    if not host_covered:
        issues.append("host_evidence_not_covered")

    conflicts = _conflicting_rules(home_rule_models, host_rule_models, evidence)
    checks = [
        _requirement_checks(rule, facts, evidence, issues, required=rule.mandatory)
        for rule in [*home_rule_models, *host_rule_models]
    ]
    for home_rule, host_rule, reason in conflicts:
        # Mark only the disputed clauses unknown. Independent trusted failures
        # remain decisive, as required by the eligibility precedence rule.
        for index, rule in enumerate([*home_rule_models, *host_rule_models]):
            checks[index] = _override_check(
                checks[index], home_rule, status="unknown", reason=reason
            )
            checks[index] = _override_check(
                checks[index], host_rule, status="unknown", reason=reason
            )

    all_rules = [*home_rule_models, *host_rule_models]
    missing_fields: list[MissingFieldPrompt] = []
    for index, rule in enumerate(all_rules):
        missing_fields.extend(
            _missing_prompts(
                rule,
                checks[index],
                candidate_model.id,
                facts,
                evidence,
            )
        )

    staleness_reasons = []
    for conflict_home, conflict_host, reason in conflicts:
        del conflict_home, conflict_host
        issues.append(reason)
    for rule in _rule_leaves(
        host_rule_models, all_of_only=False, include_optional=False
    ):
        source = _host_source_for(rule, evidence)
        if source is not None:
            problem = _host_source_problem(source)
            if problem.startswith(("host_source_stale", "host_source_version_changed")):
                staleness_reasons.append(f"{problem}:{source.canonical_url}")

    mandatory_checks = [
        check
        for rule, check in zip(all_rules, checks)
        if rule.mandatory
    ]
    if any(check.status == "unmet" for check in mandatory_checks):
        status = "ineligible"
    elif (
        issues
        or staleness_reasons
        or conflicts
        or any(check.status == "unknown" for check in mandatory_checks)
    ):
        status = "unknown"
    else:
        status = "eligible"

    citations = [
        requirement.evidence
        for requirement in [*home_rule_models, *host_rule_models]
    ]
    citations.extend(
        _citation_for_home_source(source) for source in evidence.home_sources
    )
    citations.extend(
        _citation_for_host_source(source) for source in evidence.host_sources if source.readable
    )
    sources_coverage = _source_coverage_records(evidence)
    if not evidence.candidate_reviewed or not candidate_model.home_reviewed:
        for item in sources_coverage:
            item.status = "not_reviewed"
    coverage = EligibilityCoverage(
        home_covered=home_covered,
        host_covered=host_covered,
        sources=sources_coverage,
    )
    return EligibilityResult(
        status=status,
        checks=checks,
        issues=list(dict.fromkeys(issues)),
        citations=_dedupe_citations(citations),
        missing_fields=_dedupe_missing_fields(missing_fields),
        conflicts=_dedupe_conflicts(conflicts),
        staleness_reasons=list(dict.fromkeys(staleness_reasons)),
        coverage=coverage,
    )


def evaluate_requirement(
    confirmed_facts: ProfileFacts | dict,
    requirement: Requirement | dict,
    evidence_state: EligibilityEvidenceState | dict,
) -> RequirementCheck:
    """Evaluate one traced requirement without combining it with other sources."""
    facts = ProfileFacts.model_validate(confirmed_facts)
    rule = Requirement.model_validate(requirement)
    evidence = EligibilityEvidenceState.model_validate(evidence_state)
    return _requirement_checks(rule, facts, evidence, [], required=rule.mandatory)


def _dedupe_missing_fields(prompts: list[MissingFieldPrompt]) -> list[MissingFieldPrompt]:
    unique: dict[tuple[str, str, str], MissingFieldPrompt] = {}
    for prompt in prompts:
        rule_key = (
            prompt.requirement.model_dump_json()
            if prompt.requirement is not None
            else ""
        )
        key = (prompt.field, prompt.candidate_id, rule_key)
        unique.setdefault(key, prompt)
    return list(unique.values())


def _dedupe_conflicts(
    conflicts: list[tuple[Requirement, Requirement, str]],
) -> list[EvidenceConflict]:
    unique: dict[tuple[str, str, str], EvidenceConflict] = {}
    for home_rule, host_rule, reason in conflicts:
        key = (home_rule.field or "unknown", home_rule.source_id or "", host_rule.source_id or "")
        unique.setdefault(
            key,
            EvidenceConflict(
                field=home_rule.field or "unknown",
                reason=reason,
                citations=[home_rule.evidence, host_rule.evidence],
            ),
        )
    return list(unique.values())


def _legacy_home_source(candidate: Candidate, requirement: Requirement) -> HomeDocumentEvidenceState:
    filename = requirement.evidence.title
    return HomeDocumentEvidenceState(
        document_id=candidate.document_id,
        source_id=f"home_pdf:{filename}",
        filename=filename,
        content_hash="legacy-reviewed",
        review_revision=1,
        reviewed=candidate.home_reviewed,
        rules_reviewed=candidate.home_reviewed,
    )


def _legacy_host_source(
    index: int, requirement: Requirement | None, *, verified: bool
) -> HostPageEvidenceState:
    evidence = requirement.evidence if requirement is not None else None
    url = evidence.url if evidence and evidence.url else f"https://legacy-{index}.example.invalid/"
    observed_at = evidence.observed_at if evidence else None
    now = datetime.now(UTC)
    freshness = "fresh"
    try:
        fetched_at = datetime.fromisoformat(observed_at) if observed_at else (now if evidence is None else None)
    except ValueError:
        fetched_at = None
    if evidence is not None and fetched_at is None:
        freshness = "unknown"
    elif fetched_at is not None:
        if fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
            freshness = "unknown"
        else:
            age = now - fetched_at.astimezone(UTC)
            freshness = "fresh" if timedelta(0) <= age <= timedelta(hours=24) else "stale"
    return HostPageEvidenceState(
        page_id=f"legacy-page-{index}",
        source_id=f"host_web:{url}",
        canonical_url=url,
        topic_class="condition",
        content_hash="legacy-verified",
        fetched_at=fetched_at,
        approval_status="approved" if verified else "pending",
        provenance="session_user_confirmation" if verified else None,
        authorized_at=datetime.now(UTC) if verified else None,
        readable=True,
        requirements_covered=verified,
        current_version=True,
        freshness=freshness,
    )


def evaluate_candidate(candidate: Candidate, profile: Profile) -> EligibilityResult:
    """Compatibility wrapper for callers predating explicit evidence snapshots."""
    home_rules = [rule for rule in candidate.requirements if rule.side == "home"]
    host_rules = [rule for rule in candidate.requirements if rule.side == "host"]
    home_sources_by_filename: dict[str, HomeDocumentEvidenceState] = {}
    for rule in _rule_leaves(home_rules, all_of_only=False, include_optional=True):
        if rule.field is None or rule.evidence.kind != "home_pdf":
            continue
        source = _legacy_home_source(candidate, rule)
        home_sources_by_filename.setdefault(source.filename, source)
    home_sources = list(home_sources_by_filename.values())
    if not home_sources and candidate.home_reviewed:
        home_sources = [
            HomeDocumentEvidenceState(
                document_id=candidate.document_id,
                source_id=f"home_pdf:{candidate.source_filename or 'reviewed-home.pdf'}",
                filename=candidate.source_filename or "reviewed-home.pdf",
                content_hash="legacy-reviewed",
                review_revision=1,
                reviewed=True,
                rules_reviewed=True,
            )
        ]
    host_sources = [
        _legacy_host_source(index, rule, verified=candidate.host_verified)
        for index, rule in enumerate(
            [
                rule
                for rule in _rule_leaves(
                    host_rules, all_of_only=False, include_optional=True
                )
            ],
            start=1,
        )
    ]
    if not host_sources and candidate.host_verified:
        host_sources = [_legacy_host_source(1, None, verified=True)]
    evidence_state = EligibilityEvidenceState(
        candidate_reviewed=candidate.home_reviewed,
        home_sources=home_sources,
        host_sources=host_sources,
    )
    return evaluate(
        profile,
        candidate,
        home_rules,
        host_rules,
        evidence_state,
    )


def evaluate_home(
    confirmed_facts: ProfileFacts | dict,
    candidate: Candidate | dict,
    home_rules: list[Requirement | dict],
    evidence_state: EligibilityEvidenceState | dict,
) -> HomeScreeningResult:
    """Screen a selected school against reviewed home rules without host evidence."""
    facts = ProfileFacts.model_validate(confirmed_facts)
    candidate_model = Candidate.model_validate(candidate)
    rules = [Requirement.model_validate(rule) for rule in home_rules]
    if any(rule.side != "home" for rule in rules):
        raise ValueError("evaluate_home only accepts home-side rules")
    evidence = EligibilityEvidenceState.model_validate(evidence_state)

    checks: list[RequirementCheck] = []
    prompts: list[MissingFieldPrompt] = []
    todos: list[HomeAdministrativeTodo] = []
    citations = [rule.evidence for rule in rules]
    issues: list[str] = []
    has_unknown_classification = False

    if not rules:
        issues.append("home_rules_missing")

    for rule in rules:
        classification = rule.home_rule_classification
        if classification == "administrative":
            if rule.home_rule_classification_confirmed:
                todos.append(
                    HomeAdministrativeTodo(requirement=rule, citation=rule.evidence)
                )
            else:
                has_unknown_classification = True
                issues.append("home_rule_classification_unconfirmed")
                checks.append(
                    RequirementCheck(
                        requirement=rule,
                        status="unknown",
                        reason="系統無法確認這項本校規則的類型，暫不納入初排。",
                    )
                )
            continue

        if classification != "eligibility" or not rule.home_rule_classification_confirmed:
            has_unknown_classification = True
            issues.append(
                "home_rule_classification_unresolved"
                if classification == "unresolved"
                else "home_rule_classification_unconfirmed"
            )
            checks.append(
                RequirementCheck(
                    requirement=rule,
                    status="unknown",
                    reason="系統尚無法可靠判定這項本校規則，需補充可信來源或由資料維護者處理。",
                )
            )
            continue

        rule_issues: list[str] = []
        check = _requirement_checks(rule, facts, evidence, rule_issues, required=rule.mandatory)
        checks.append(check)
        issues.extend(rule_issues)
        prompts.extend(
            [
                prompt.model_copy(update={"candidate_id": "home_rules"})
                for prompt in _missing_prompts(rule, check, candidate_model.id, facts, evidence)
            ]
        )

    prompts = _dedupe_missing_fields(prompts)
    checks_by_mandatory = [
        check
        for rule, check in zip(
            [rule for rule in rules if rule.home_rule_classification != "administrative" or not rule.home_rule_classification_confirmed],
            checks,
        )
        if check.requirement.mandatory
    ]
    if any(check.status == "unmet" for check in checks_by_mandatory):
        status = "unmet"
    elif (
        has_unknown_classification
        or "home_rules_missing" in issues
        or any(check.status == "unknown" for check in checks_by_mandatory)
        or any(issue not in {""} for issue in issues)
    ):
        status = "unknown"
    else:
        status = "met"

    return HomeScreeningResult(
        status=status,
        checks=checks,
        supplemental_prompts=prompts,
        administrative_todos=todos,
        citations=_dedupe_citations(citations),
        issues=list(dict.fromkeys(issues)),
    )
