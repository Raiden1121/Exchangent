"""Deterministic ranking from confirmed preferences and current evidence only."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from exangent.domain import geography
from exangent.domain.models import (
    Candidate,
    ConfirmedPreference,
    EligibilityResult,
    Evidence,
    GeoSignal,
    PreferenceFactor,
    ProfileFacts,
)
from exangent.domain.preference_signals import PreferenceSignal, requested_feature

MatchStatus = Literal["matched", "not_matched", "unknown", "not_scored"]
_SUPPORTED_KEYS = {"destination", "budget", "course_interest", "regional_travel", "lifestyle", "transport", "climate", "other"}
_KEY_ORDER = {
    "destination": 0,
    "budget": 1,
    "term": 2,
    "course_interest": 3,
    "regional_travel": 4,
    "lifestyle": 5,
    "transport": 6,
    "climate": 7,
    "other": 8,
}
_GENERIC_NEARBY_PHRASES = (
    "nearby countries",
    "nearby country",
    "neighboring countries",
    "neighbouring countries",
    "neighboring country",
    "neighbouring country",
    "附近國家",
    "鄰近國家",
    "鄰國",
    "周邊國家",
    "周圍國家",
    "附近国家",
    "邻近国家",
    "邻国",
    "周边国家",
)
_CURRENCY_CODES = (
    "TWD|NTD|USD|EUR|GBP|JPY|CNY|RMB|CAD|AUD|NZD|CHF|SGD|HKD|KRW|MYR|THB|"
    "INR|IDR|PHP|VND|SEK|NOK|DKK|PLN|CZK|HUF|TRY|ZAR|BRL|MXN"
)
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_CODE_MONEY_RE = re.compile(
    rf"(?i)(?<![A-Z])(?:(?P<prefix>{_CURRENCY_CODES})\s*(?P<amount1>{_NUMBER})|"
    rf"(?P<amount2>{_NUMBER})\s*(?P<suffix>{_CURRENCY_CODES}))(?![A-Z])"
)
_SAFE_SYMBOLS = (("NT$", "TWD"), ("€", "EUR"), ("£", "GBP"))


class CandidateRankingEvidence(BaseModel):
    """Eligibility and optional verified-country evidence for one reviewed row."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    evaluated_summary_revision: int = Field(ge=0)
    eligibility: EligibilityResult
    host_country_verified: bool = False
    host_country_code: str | None = None
    host_country_evidence: Evidence | None = None
    geo_signal: GeoSignal | None = None
    approved_preference_sources: dict[str, str] = Field(default_factory=dict)
    preference_signals: list[PreferenceSignal] = Field(default_factory=list)


class RankingEvidenceSnapshot(BaseModel):
    """Current revision/source versions plus per-candidate evaluator snapshots."""

    model_config = ConfigDict(extra="forbid")

    summary_revision: int = Field(ge=0)
    current_source_versions: dict[str, str] = Field(default_factory=dict)
    candidates: list[CandidateRankingEvidence] = Field(default_factory=list)


class PreferenceMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    value: str
    status: MatchStatus
    explanation: str
    citations: list[Evidence] = Field(default_factory=list)


class RankedCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int = Field(ge=1)
    candidate: Candidate
    score: float = Field(ge=0, le=1)
    matches: list[PreferenceMatch] = Field(default_factory=list)
    missing_data: list[str] = Field(default_factory=list)


class _Budget(BaseModel):
    amount: Decimal
    currency: str
    period: str


class _Outcome(BaseModel):
    status: MatchStatus
    explanation: str
    citations: list[Evidence] = Field(default_factory=list)


def normalize_preference_value(value: str) -> str:
    """Normalize preference text without changing its underlying meaning."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _normalize(value: str) -> str:
    return normalize_preference_value(value)


def _ranking_evidence(
    value: RankingEvidenceSnapshot | dict[str, Any],
) -> RankingEvidenceSnapshot:
    return (
        value
        if isinstance(value, RankingEvidenceSnapshot)
        else RankingEvidenceSnapshot.model_validate(value)
    )


def _candidate(value: Candidate | dict[str, Any]) -> Candidate:
    return value if isinstance(value, Candidate) else Candidate.model_validate(value)


def _facts(value: ProfileFacts | dict[str, Any]) -> ProfileFacts:
    return (
        value if isinstance(value, ProfileFacts) else ProfileFacts.model_validate(value)
    )


def _preference_factors(
    value: ConfirmedPreference
    | list[PreferenceFactor | dict[str, Any]]
    | dict[str, Any],
) -> list[PreferenceFactor]:
    if isinstance(value, ConfirmedPreference):
        return list(value.factors)
    # Parse factors directly so an unconfirmed draft is not promoted by the
    # ConfirmedPreference model's commit-time validator.
    raw_factors = value.get("factors", []) if isinstance(value, dict) else value
    if not isinstance(raw_factors, list):
        return []
    return [
        factor
        if isinstance(factor, PreferenceFactor)
        else PreferenceFactor.model_validate(factor)
        for factor in raw_factors
    ]


def confirmed_preference_factors(
    preferences: ConfirmedPreference
    | list[PreferenceFactor | dict[str, Any]]
    | dict[str, Any],
) -> list[PreferenceFactor]:
    """Return the stable, deduplicated confirmed preferences used by ranking."""
    selected: list[PreferenceFactor] = []
    seen: set[tuple[str, str]] = set()
    for factor in _preference_factors(preferences):
        if (
            not factor.confirmed
            or factor.negated
            or factor.key not in _SUPPORTED_KEYS
            or not factor.value.strip()
        ):
            continue
        identity = (factor.key, _normalize(factor.value))
        if identity in seen:
            continue
        seen.add(identity)
        selected.append(factor)
    return sorted(
        selected, key=lambda item: (_KEY_ORDER[item.key], _normalize(item.value))
    )


def _selected_factors(
    preferences: ConfirmedPreference
    | list[PreferenceFactor | dict[str, Any]]
    | dict[str, Any],
) -> list[PreferenceFactor]:
    """Compatibility wrapper for existing ranking internals."""
    return confirmed_preference_factors(preferences)


def _coverage_is_current(
    context: CandidateRankingEvidence, snapshot: RankingEvidenceSnapshot
) -> bool:
    result = context.eligibility
    coverage = result.coverage
    if result.status != "eligible" or coverage is None:
        return False
    if not coverage.home_covered or not coverage.host_covered or not coverage.sources:
        return False

    source_ids: set[str] = set()
    sides: set[str] = set()
    for source in coverage.sources:
        if (
            source.status != "covered"
            or not source.version
            or source.source_id in source_ids
        ):
            return False
        if snapshot.current_source_versions.get(source.source_id) != source.version:
            return False
        source_ids.add(source.source_id)
        sides.add(source.side)
    return sides == {"home", "host"}


def _context_is_current(
    context: CandidateRankingEvidence | None, snapshot: RankingEvidenceSnapshot
) -> bool:
    return bool(
        context
        and context.evaluated_summary_revision == snapshot.summary_revision
        and _coverage_is_current(context, snapshot)
    )


def _candidate_citation(
    candidate: Candidate,
    context: CandidateRankingEvidence,
    excerpt: str,
) -> Evidence:
    coverage = context.eligibility.coverage
    source = (
        next(
            (
                item
                for item in coverage.sources
                if item.side == "home" and item.status == "covered"
            ),
            None,
        )
        if coverage
        else None
    )
    return Evidence(
        kind="home_pdf",
        title=candidate.source_filename or candidate.document_id,
        excerpt=excerpt.strip()
        or f"{candidate.name}; {candidate.country}; {candidate.program}",
        page=candidate.source_page,
        source_version=source.version if source else None,
    )


def _destination_match(
    factor: PreferenceFactor, candidate: Candidate, context: CandidateRankingEvidence
) -> _Outcome:
    preferred = factor.value.strip()
    actual = candidate.country.strip()
    if not actual:
        return _Outcome(status="unknown", explanation="候選資料列未提供可比對的國家。")
    preferred_code = geography.resolve_country_code(preferred)
    actual_code = geography.resolve_country_code(actual)
    matched = (
        preferred_code == actual_code
        if preferred_code and actual_code
        else _normalize(preferred) == _normalize(actual)
    )
    excerpt = f"{candidate.name}; country: {actual}; program: {candidate.program}"
    citation = _candidate_citation(candidate, context, excerpt)
    if matched:
        return _Outcome(
            status="matched",
            explanation=f"候選資料列的國家為 {actual}，符合已確認目的地。",
            citations=[citation],
        )
    return _Outcome(
        status="not_matched",
        explanation=f"候選資料列記載國家為 {actual}，與已確認目的地 {preferred} 不同。",
        citations=[citation],
    )


def _budget_period(value: str) -> str | None:
    monthly = bool(
        re.search(
            r"(?i)(?:\bmonthly\b|\bmonth(?:ly)?\b|\bper\s+month\b|/\s*mo\b|/\s*month\b|每月|月費|月生活費)",
            value,
        )
    )
    annual = bool(
        re.search(
            r"(?i)(?:\bannually\b|\bannual\b|\byearly\b|\byear\b|\bper\s+year\b|/\s*yr\b|/\s*year\b|每年|年度)",
            value,
        )
    )
    weekly = bool(
        re.search(
            r"(?i)(?:\bweekly\b|\bweek(?:ly)?\b|\bper\s+week\b|/\s*week\b|每週|每周)",
            value,
        )
    )
    semester = bool(
        re.search(
            r"(?i)(?:\bsemester\b|\bper\s+term\b|/\s*semester\b|每學期|每学期)",
            value,
        )
    )
    periods = [
        period
        for period, found in (
            ("month", monthly),
            ("year", annual),
            ("week", weekly),
            ("semester", semester),
        )
        if found
    ]
    return periods[0] if len(periods) == 1 else None


def _parse_budget(value: str) -> tuple[_Budget | None, str]:
    explicit: set[tuple[str, str]] = set()
    for match in _CODE_MONEY_RE.finditer(value):
        currency = (match.group("prefix") or match.group("suffix")).upper()
        amount = match.group("amount1") or match.group("amount2")
        explicit.add((currency, amount))
    for symbol, currency in _SAFE_SYMBOLS:
        pattern = re.compile(
            rf"(?:{re.escape(symbol)}\s*({_NUMBER})|({_NUMBER})\s*{re.escape(symbol)})"
        )
        for match in pattern.finditer(value):
            explicit.add((currency, match.group(1) or match.group(2)))

    ambiguous_symbol = "$" in value or "¥" in value
    if len(explicit) != 1:
        if not explicit and ambiguous_symbol:
            return None, "幣別符號不明確，無法比較預算。"
        if not explicit:
            return None, "未找到明確幣別與金額。"
        return None, "費用包含多個幣別或金額，無法比較。"

    currency, raw_amount = next(iter(explicit))
    if ambiguous_symbol and not re.search(rf"(?i)\b{currency}\b", value):
        return None, "幣別符號不明確，無法比較預算。"
    period = _budget_period(value)
    if period is None:
        return None, "預算期間未明確標示或同時出現多種期間。"
    try:
        amount = Decimal(raw_amount.replace(",", ""))
    except InvalidOperation:
        return None, "金額格式無法解析。"
    return _Budget(amount=amount, currency=currency, period=period), ""


def parse_budget_preference(value: str) -> tuple[_Budget | None, str]:
    """Expose the existing conservative budget parser to the new ranker."""
    return _parse_budget(value)


def _cost_cells(candidate: Candidate) -> list[tuple[str, str]]:
    markers = (
        "cost",
        "expense",
        "living",
        "budget",
        "fee",
        "費用",
        "生活費",
        "預算",
    )
    return [
        (header, value.strip())
        for header, value in candidate.raw_cells.items()
        if any(marker in _normalize(header) for marker in markers) and value.strip()
    ]


def _budget_match(
    factor: PreferenceFactor, candidate: Candidate, context: CandidateRankingEvidence
) -> _Outcome:
    preferred, preference_problem = _parse_budget(factor.value)
    if preferred is None:
        return _Outcome(
            status="unknown", explanation=f"已確認的預算{preference_problem}"
        )
    cells = _cost_cells(candidate)
    if not cells:
        return _Outcome(
            status="unknown", explanation="候選資料列沒有可比較的費用欄位。"
        )
    if len(cells) != 1:
        return _Outcome(
            status="unknown", explanation="候選資料列有多個費用欄位，無法確定比較項目。"
        )
    header, raw_cost = cells[0]
    actual, candidate_problem = _parse_budget(raw_cost)
    citation = _candidate_citation(candidate, context, f"{header}: {raw_cost}")
    if actual is None:
        return _Outcome(
            status="unknown",
            explanation=f"候選費用{candidate_problem}",
            citations=[citation],
        )
    if actual.currency != preferred.currency:
        return _Outcome(
            status="unknown",
            explanation=f"預算幣別 {preferred.currency} 與候選費用幣別 {actual.currency} 不同，沒有匯率證據可比較。",
            citations=[citation],
        )
    if actual.period != preferred.period:
        return _Outcome(
            status="unknown",
            explanation=f"預算期間 {preferred.period} 與候選費用期間 {actual.period} 不同。",
            citations=[citation],
        )
    if actual.amount <= preferred.amount:
        return _Outcome(
            status="matched",
            explanation=f"候選列的 {actual.currency} {actual.amount} / {actual.period} 不高於已確認預算。",
            citations=[citation],
        )
    return _Outcome(
        status="not_matched",
        explanation=f"候選列的 {actual.currency} {actual.amount} / {actual.period} 高於已確認預算。",
        citations=[citation],
    )


def _term_parts(value: str) -> set[tuple[str, str]]:
    seasons = {
        "fall": "fall",
        "autumn": "fall",
        "spring": "spring",
        "summer": "summer",
        "winter": "winter",
        "秋": "fall",
        "春": "spring",
        "夏": "summer",
        "冬": "winter",
    }
    normalized = unicodedata.normalize("NFKC", value).casefold()
    found: set[tuple[str, str]] = set()
    for label, season in seasons.items():
        if label.isascii():
            pattern = rf"\b{label}\b[^0-9]{{0,20}}(20\d{{2}})|(20\d{{2}})[^0-9]{{0,20}}\b{label}\b"
        else:
            pattern = (
                rf"{label}[^0-9]{{0,12}}(20\d{{2}})|(20\d{{2}})[^0-9]{{0,12}}{label}"
            )
        for match in re.finditer(pattern, normalized):
            year = match.group(1) or match.group(2)
            if year:
                found.add((season, year))
    return found


def _term_match(
    facts: ProfileFacts, candidate: Candidate, context: CandidateRankingEvidence
) -> _Outcome:
    requested = _term_parts(facts.term)
    if not requested:
        return _Outcome(
            status="unknown", explanation="已確認學期未包含可辨識的季別與年份。"
        )
    program = candidate.program.strip()
    candidate_terms = _term_parts(program)
    relevant_cells = [
        (header, value.strip())
        for header, value in candidate.raw_cells.items()
        if any(
            token in _normalize(header)
            for token in ("term", "semester", "period", "學期", "期間")
        )
        and value.strip()
    ]
    for _, value in relevant_cells:
        candidate_terms.update(_term_parts(value))
    if not candidate_terms:
        return _Outcome(
            status="unknown", explanation="候選列沒有明確的交換學期與年份。"
        )
    excerpt = f"program: {program}"
    if relevant_cells:
        excerpt += "; " + "; ".join(
            f"{header}: {value}" for header, value in relevant_cells
        )
    citation = _candidate_citation(candidate, context, excerpt)
    if requested & candidate_terms:
        return _Outcome(
            status="matched",
            explanation=f"候選方案明列所確認的學期 {facts.term}。",
            citations=[citation],
        )
    return _Outcome(
        status="not_matched",
        explanation=f"候選方案明列的學期與所確認學期 {facts.term} 不同。",
        citations=[citation],
    )


def _interest_terms(value: str) -> list[str]:
    terms = [part.strip() for part in re.split(r"[,;，；、\n]+", value) if part.strip()]
    return terms or [value.strip()]


def _contains_interest(candidate_text: str, interest: str) -> bool:
    text = _normalize(candidate_text)
    term = _normalize(interest)
    if not term:
        return False
    if re.fullmatch(r"[\u3400-\u9fff]+", term):
        return term in text
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None


def _interest_match(
    factor: PreferenceFactor, candidate: Candidate, context: CandidateRankingEvidence
) -> _Outcome:
    candidate_values = [candidate.program, *candidate.raw_cells.values()]
    normalized_values = [value for value in candidate_values if value.strip()]
    terms = _interest_terms(factor.value)
    matches = [
        term
        for term in terms
        if any(_contains_interest(value, term) for value in normalized_values)
    ]
    if not matches:
        return _Outcome(
            status="unknown",
            explanation="候選列沒有列出可證明符合此課程興趣的資訊；未列出不代表沒有開課。",
        )
    cited_values = [value.strip() for value in candidate_values if value.strip()]
    citation = _candidate_citation(candidate, context, "; ".join(cited_values[:6]))
    return _Outcome(
        status="matched",
        explanation=f"候選資料列明列相關興趣：{', '.join(matches)}。",
        citations=[citation],
    )


def _is_generic_nearby_request(value: str) -> bool:
    normalized = _normalize(value)
    return any(_normalize(phrase) in normalized for phrase in _GENERIC_NEARBY_PHRASES)


def _contains_named_country(value: str) -> bool:
    remainder = _normalize(value)
    for phrase in _GENERIC_NEARBY_PHRASES:
        remainder = remainder.replace(_normalize(phrase), " ")
    words = re.findall(r"[\w]+", remainder, flags=re.UNICODE)
    for size in range(1, min(4, len(words)) + 1):
        for start in range(len(words) - size + 1):
            if geography.resolve_country_code(" ".join(words[start : start + size])):
                return True
    return False


def _host_country_evidence_is_current(
    context: CandidateRankingEvidence, snapshot: RankingEvidenceSnapshot
) -> bool:
    citation = context.host_country_evidence
    coverage = context.eligibility.coverage
    if (
        citation is None
        or coverage is None
        or citation.kind not in {"home_pdf", "host_web"}
    ):
        return False
    expected_side = "home" if citation.kind == "home_pdf" else "host"
    if not citation.source_version:
        return False
    for source in coverage.sources:
        if source.side != expected_side or source.status != "covered":
            continue
        if source.version != citation.source_version:
            continue
        if snapshot.current_source_versions.get(source.source_id) != source.version:
            continue
        if citation.kind == "host_web" and citation.url and source.url != citation.url:
            continue
        return True
    return False


def _geo_citation(signal: GeoSignal) -> Evidence:
    adjacent = (
        ", ".join(signal.adjacent_country_names) or "no land-adjacent countries listed"
    )
    host = signal.country_name or signal.country_code or "host country"
    excerpt = (
        f"{host} ({signal.country_code}) land-adjacent countries: {adjacent}. "
        f"Dataset: {signal.dataset_name} {signal.dataset_version}; approximate land-adjacency only."
    )
    return Evidence(
        kind="geo_reference",
        title=f"{signal.dataset_name} {signal.dataset_version}",
        excerpt=excerpt,
        url=signal.source_url,
        source_version=signal.dataset_version,
        source_sha256=signal.source_sha256,
    )


def _geo_signal_is_pinned(signal: GeoSignal) -> bool:
    return (
        signal.status == "known"
        and signal.dataset_name == geography.DATASET_NAME
        and signal.dataset_version == geography.DATASET_VERSION
        and signal.source_url == geography.SOURCE_URL
        and signal.source_archive_url == geography.SOURCE_ARCHIVE_URL
        and signal.source_sha256 == geography.SOURCE_SHA256
        and len(signal.adjacent_country_codes) == len(signal.adjacent_country_names)
        and len(signal.adjacent_country_codes)
        == len(set(signal.adjacent_country_codes))
    )


def _regional_travel_match(
    factor: PreferenceFactor,
    candidate: Candidate,
    context: CandidateRankingEvidence,
    snapshot: RankingEvidenceSnapshot,
) -> _Outcome:
    if not _is_generic_nearby_request(factor.value) or _contains_named_country(
        factor.value
    ):
        return _Outcome(
            status="not_scored",
            explanation="這是具名或特定旅遊需求；目前沒有路線證據，因此不計分。",
        )
    code = context.host_country_code
    if (
        not context.host_country_verified
        or not code
        or context.host_country_evidence is None
        or not _host_country_evidence_is_current(context, snapshot)
    ):
        return _Outcome(
            status="unknown",
            explanation="尚無最新版證據確認候選學校所在國家，無法查鄰接訊號。",
        )
    candidate_code = geography.resolve_country_code(candidate.country)
    if candidate_code is None or candidate_code != code:
        return _Outcome(
            status="unknown",
            explanation="候選列國家與已確認的主辦國代碼不一致或無法解析。",
        )
    signal = context.geo_signal
    if (
        signal is None
        or not _geo_signal_is_pinned(signal)
        or signal.country_code != code
    ):
        return _Outcome(
            status="unknown",
            explanation="最新版鄰接資料不可用或與已確認的主辦國不一致。",
        )

    geo_citation = _geo_citation(signal)
    citations = [geo_citation, context.host_country_evidence]
    if signal.adjacent_country_names:
        names = ", ".join(signal.adjacent_country_names)
        return _Outcome(
            status="matched",
            explanation=(
                f"{signal.country_name or candidate.country} 有陸地鄰國（{names}）；"
                "這只是鄰接近似訊號，不代表實際路線或入境可行。"
            ),
            citations=citations,
        )
    return _Outcome(
        status="not_matched",
        explanation=(
            f"{signal.country_name or candidate.country} 在此資料集沒有列出陸地鄰國；"
            "此訊號只描述陸地鄰接。"
        ),
        citations=citations,
    )


def _evaluate_factor(
    factor: PreferenceFactor,
    candidate: Candidate,
    context: CandidateRankingEvidence,
    snapshot: RankingEvidenceSnapshot,
) -> _Outcome:
    if factor.key == "destination":
        return _destination_match(factor, candidate, context)
    if factor.key == "budget":
        return _budget_match(factor, candidate, context)
    if factor.key == "course_interest":
        return _interest_match(factor, candidate, context)
    if factor.key in {"lifestyle", "transport"}:
        return _facility_match(factor, candidate, context, snapshot)
    if factor.key == "regional_travel":
        return _regional_travel_match(factor, candidate, context, snapshot)
    return _Outcome(status="not_scored", explanation="此偏好需要 Step 4 的專題研究資料。")


def _facility_match(
    factor: PreferenceFactor,
    candidate: Candidate,
    context: CandidateRankingEvidence,
    snapshot: RankingEvidenceSnapshot,
) -> _Outcome:
    feature = requested_feature(factor.key, factor.value)
    if feature is None:
        return _Outcome(
            status="not_scored",
            explanation="此偏好尚未指定單一可核對的設施或服務，請補充具體需求。",
        )
    valid: list[PreferenceSignal] = []
    for signal in context.preference_signals:
        citation = signal.evidence
        version = context.approved_preference_sources.get(signal.source_id)
        if (
            signal.candidate_id != candidate.id
            or signal.key != factor.key
            or signal.feature != feature
            or not version
            or citation.source_version != version
            or snapshot.current_source_versions.get(signal.source_id) != version
            or citation.kind not in {"host_web", "home_pdf"}
            or (citation.kind == "host_web" and (
                signal.source_id != f"host_web:{citation.url}" or not citation.url
            ))
            or (citation.kind == "home_pdf" and (
                citation.page != candidate.source_page
                or signal.source_id != f"home_pdf:document:{candidate.document_id}"
            ))
        ):
            continue
        valid.append(signal)
    if not valid or len({signal.polarity for signal in valid}) != 1:
        return _Outcome(
            status="unknown",
            explanation="目前沒有可核對且版本有效的官方資料，無法確認此需求。",
        )
    polarity = valid[0].polarity
    return _Outcome(
        status="matched" if polarity == "available" else "not_matched",
        explanation=(
            "官方資料明列此設施或服務。" if polarity == "available"
            else "官方資料明確表示不提供此設施或服務。"
        ),
        citations=[valid[0].evidence],
    )


def rank_eligible(
    facts: ProfileFacts | dict[str, Any],
    confirmed_preferences: ConfirmedPreference
    | list[PreferenceFactor | dict[str, Any]]
    | dict[str, Any],
    candidates: list[Candidate | dict[str, Any]],
    evidence: RankingEvidenceSnapshot | dict[str, Any],
) -> list[RankedCandidate]:
    """Rank at most five current, eligible programs by confirmed, supported factors.

    Each matched factor contributes one point, each unknown or non-matching
    factor contributes zero, and not-scored requests are excluded from the
    denominator. The resulting score is normalized to the inclusive range 0–1.
    The caller must obtain facts and preferences from ``evidence.summary_revision``.
    """
    profile = _facts(facts)
    snapshot = _ranking_evidence(evidence)
    parsed_candidates = [_candidate(item) for item in candidates]
    contexts_by_id: dict[str, CandidateRankingEvidence] = {}
    duplicate_context_ids: set[str] = set()
    for item in snapshot.candidates:
        if item.candidate_id in contexts_by_id:
            duplicate_context_ids.add(item.candidate_id)
        else:
            contexts_by_id[item.candidate_id] = item
    candidate_id_counts: dict[str, int] = {}
    for item in parsed_candidates:
        candidate_id_counts[item.id] = candidate_id_counts.get(item.id, 0) + 1

    factors = _selected_factors(confirmed_preferences)
    ranked: list[RankedCandidate] = []
    for item in parsed_candidates:
        if candidate_id_counts[item.id] != 1 or item.id in duplicate_context_ids:
            continue
        context = contexts_by_id.get(item.id)
        if not _context_is_current(context, snapshot):
            continue
        assert context is not None  # narrowed by the fail-closed evidence gate

        matches: list[PreferenceMatch] = []
        missing_data: list[str] = []
        if profile.term.strip():
            outcome = _term_match(profile, item, context)
            matches.append(
                PreferenceMatch(
                    key="term",
                    value=profile.term,
                    status=outcome.status,
                    explanation=outcome.explanation,
                    citations=outcome.citations,
                )
            )
            if outcome.status == "unknown":
                missing_data.append(f"term: {outcome.explanation}")

        for factor in factors:
            outcome = _evaluate_factor(factor, item, context, snapshot)
            matches.append(
                PreferenceMatch(
                    key=factor.key,
                    value=factor.value,
                    status=outcome.status,
                    explanation=outcome.explanation,
                    citations=outcome.citations,
                )
            )
            if outcome.status in {"unknown", "not_scored"}:
                missing_data.append(f"{factor.key}: {outcome.explanation}")

        scored = [match for match in matches if match.status != "not_scored"]
        score = (
            sum(match.status == "matched" for match in scored) / len(scored)
            if scored
            else 0.0
        )
        ranked.append(
            RankedCandidate(
                rank=1,
                candidate=item,
                score=round(score, 6),
                matches=matches,
                missing_data=missing_data,
            )
        )

    ranked.sort(
        key=lambda item: (-item.score, item.candidate.id.casefold(), item.candidate.id)
    )
    top_five = ranked[:5]
    return [
        item.model_copy(update={"rank": index})
        for index, item in enumerate(top_five, start=1)
    ]
