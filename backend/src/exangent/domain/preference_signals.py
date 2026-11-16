"""Conservative, cited signals for concrete lifestyle and transport preferences."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from exangent.domain.models import Evidence

PreferenceFeature = Literal[
    "campus_housing", "student_clubs", "sports_facilities",
    "campus_shuttle", "metro_rail", "bus",
]


class PreferenceSignal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str
    source_id: str
    key: Literal["lifestyle", "transport"]
    feature: PreferenceFeature
    polarity: Literal["available", "unavailable"]
    evidence: Evidence


_FEATURES: dict[PreferenceFeature, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "campus_housing": (
        "lifestyle", ("校內住宿", "宿舍", "on-campus housing", "campus housing", "dormitory"),
        ("on-campus housing", "campus housing", "dormitor(?:y|ies)", "校內住宿", "學生宿舍"),
    ),
    "student_clubs": (
        "lifestyle", ("學生社團", "社團", "student clubs", "student societies"),
        ("student clubs?", "student societies", "學生社團", "學生組織"),
    ),
    "sports_facilities": (
        "lifestyle", ("運動設施", "體育設施", "sports facilities", "gym"),
        ("sports facilities", "sports center", "sports centre", "gymnasium", "運動設施", "體育設施"),
    ),
    "campus_shuttle": (
        "transport", ("校園接駁", "接駁車", "campus shuttle"),
        ("campus shuttle", "shuttle bus", "校園接駁", "接駁車"),
    ),
    "metro_rail": (
        "transport", ("地鐵", "捷運", "鐵路", "火車", "metro", "rail", "train"),
        ("metro station", "subway station", "railway station", "train station", "地鐵站", "捷運站", "火車站"),
    ),
    "bus": (
        "transport", ("公車", "巴士", "bus"),
        ("bus stop", "bus service", "bus route", "公車站", "巴士站", "公車路線"),
    ),
}

_NEGATION = re.compile(
    r"(?i)\b(?:no|not|without|does not|do not|isn't|are not|unavailable)\b|"
    r"不提供|沒有|無提供|未設置|無校內|不設"
)
_NEGATION_BEFORE_FEATURE = re.compile(
    r"(?i)(?:\b(?:no|without)\s+|(?:不提供|沒有|無提供|未設置|不設)\s*)$"
)
_NEGATION_AFTER_FEATURE = re.compile(
    r"(?i)^\s*(?:service\s+)?(?:is\s+|are\s+|does\s+|do\s+)?"
    r"(?:not\b|unavailable\b|isn't\b|aren't\b|並?不提供|沒有|未設置|不設|無提供)"
)
_RESTRICTED_SCOPE = re.compile(
    r"(?i)\b(?:only|exclusively|restricted to)\b|"
    r"\b(?:undergraduate|graduate|postgraduate|bachelor(?:'s)?|"
    r"master(?:'s)?|doctoral|phd)\s+students?\b|"
    r"僅限|只限|專供|研究生|碩士生|博士生|學士生"
)
_AFFIRMATION = re.compile(
    r"(?i)\b(?:available|offers?|provides?|has|operates?|located near|nearby|"
    r"within walking distance|accessible via|serves?)\b|"
    r"提供|設有|開設|鄰近|附近有|可搭乘|有固定|可使用"
)


def requested_feature(key: str, value: str) -> PreferenceFeature | None:
    """Return a single concrete feature; broad or compound wishes need clarification."""
    normalized = value.casefold().strip()
    found = [
        feature for feature, (feature_key, aliases, _) in _FEATURES.items()
        if feature_key == key and any(alias in normalized for alias in aliases)
    ]
    return found[0] if len(found) == 1 else None


def extract_preference_signals(
    *, candidate_id: str, source_id: str, evidence: Evidence, text: str
) -> list[PreferenceSignal]:
    """Extract only explicit facility/service statements, keeping the exact sentence."""
    if evidence.kind not in {"host_web", "home_pdf"} or not evidence.source_version:
        return []
    signals: list[PreferenceSignal] = []
    for sentence in re.split(
        r"(?<=[.!?。！？])\s*|[;；]|\n+|\b(?:but|however)\b|但(?:是)?", text,
        flags=re.IGNORECASE,
    ):
        sentence = sentence.strip()
        if not sentence or len(sentence) > 500 or _RESTRICTED_SCOPE.search(sentence):
            continue
        for feature, (key, _, source_terms) in _FEATURES.items():
            matches = [
                match for term in source_terms
                if (match := re.search(term, sentence, re.IGNORECASE))
            ]
            if not matches:
                continue
            negated = any(
                _NEGATION_BEFORE_FEATURE.search(sentence[:match.start()])
                or _NEGATION_AFTER_FEATURE.search(sentence[match.end():])
                for match in matches
            )
            if not negated and (
                _NEGATION.search(sentence) or not _AFFIRMATION.search(sentence)
            ):
                continue
            signals.append(PreferenceSignal(
                candidate_id=candidate_id, source_id=source_id, key=key,
                feature=feature, polarity="unavailable" if negated else "available",
                evidence=evidence.model_copy(update={"excerpt": sentence}),
            ))
    return signals
