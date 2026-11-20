"""Country-qualified identities for imported partner-school material."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from exangent.domain.models import Candidate

COUNTRY_ALIASES = {
    "美國": "USA", "美利堅合眾國": "USA", "加拿大": "CAN", "墨西哥": "MEX",
    "巴西": "BRA", "阿根廷": "ARG", "智利": "CHL", "哥倫比亞": "COL",
    "秘魯": "PER", "烏拉圭": "URY", "英國": "GBR", "法國": "FRA",
    "德國": "DEU", "義大利": "ITA", "意大利": "ITA", "西班牙": "ESP",
    "荷蘭": "NLD", "比利時": "BEL", "瑞士": "CHE", "奧地利": "AUT",
    "瑞典": "SWE", "挪威": "NOR", "丹麥": "DNK", "芬蘭": "FIN",
    "波蘭": "POL", "捷克": "CZE", "匈牙利": "HUN", "葡萄牙": "PRT",
    "斯洛伐克": "SVK", "愛爾蘭": "IRL", "土耳其": "TUR", "希臘": "GRC", "日本": "JPN",
    "韓國": "KOR", "南韓": "KOR", "中國": "CHN", "香港": "HKG",
    "新加坡": "SGP", "馬來西亞": "MYS", "泰國": "THA", "越南": "VNM",
    "印尼": "IDN", "印度尼西亞": "IDN", "印度": "IND", "菲律賓": "PHL",
    "以色列": "ISR", "阿聯酋": "ARE", "澳洲": "AUS", "澳大利亞": "AUS",
    "紐西蘭": "NZL", "南非": "ZAF", "埃及": "EGY", "摩洛哥": "MAR",
}


def normalize_identity_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).casefold()
    without_marks = "".join(char for char in normalized if not unicodedata.combining(char))
    return " ".join(re.findall(r"[\w]+", without_marks, flags=re.UNICODE))


def candidate_school_aliases(candidate: Candidate) -> list[str]:
    """Names from the selected PDF row that can identify public school pages."""
    aliases = [candidate.name]
    for header, value in candidate.raw_cells.items():
        label = "".join(header.casefold().split())
        if (
            ("學校" in label and "英文" in label)
            or ("english" in label and ("school" in label or "university" in label))
        ) and value.strip():
            aliases.append(value.strip())
    for line in candidate.notes_text.splitlines():
        match = re.search(r"(?:^|[\s;；])(?:原名|原)\s*[:：]\s*([^,，;；\n\u4e00-\u9fff]{4,120})", line)
        if match and re.search(r"[A-Za-zÀ-ž]", match.group(1)):
            aliases.append(match.group(1).strip())
    return list(dict.fromkeys(aliases))


@lru_cache(maxsize=1)
def _country_names() -> dict[str, str]:
    path = Path(__file__).resolve().parents[1] / "data" / "country_adjacency.json"
    try:
        countries = json.loads(path.read_text(encoding="utf-8"))["countries"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return {}
    names: dict[str, str] = {}
    for code, record in countries.items():
        if not isinstance(record, dict):
            continue
        for name in [record.get("name"), *(record.get("names") or [])]:
            if isinstance(name, str) and normalize_identity_name(name):
                names[normalize_identity_name(name)] = str(code).upper()
    return names


@lru_cache(maxsize=2048)
def country_code_for_label(label: str) -> str | None:
    normalized = normalize_identity_name(label)
    if not normalized:
        return None
    if re.fullmatch(r"[a-z]{3}", normalized):
        code = normalized.upper()
        if code in _country_names().values():
            return code
    alias_code = COUNTRY_ALIASES.get(label.strip())
    exact_code = alias_code or _country_names().get(normalized)
    if exact_code:
        return exact_code
    # Partner lists often print both names in one cell (e.g. "法國 France").
    # Accept only country names found as complete, non-overlapping labels and
    # reject cells that identify more than one country.
    names = {
        **{normalize_identity_name(name): code for name, code in COUNTRY_ALIASES.items()},
        **_country_names(),
    }
    # Some partner lists join Chinese and Latin labels without a space,
    # for example "美國U.S.A.". Keep the country matching boundary while
    # treating the script change as a separator.
    matching_label = re.sub(
        r"(?<=[\u3400-\u9fff])(?=[a-z])|(?<=[a-z])(?=[\u3400-\u9fff])",
        " ", normalized,
    )
    spans: list[tuple[int, int]] = []
    codes: set[str] = set()
    for name, code in sorted(names.items(), key=lambda item: -len(item[0])):
        for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", matching_label):
            if any(match.start() < end and start < match.end() for start, end in spans):
                continue
            spans.append(match.span())
            codes.add(code)
    return next(iter(codes)) if len(codes) == 1 else None


@dataclass(frozen=True)
class SchoolIdentity:
    country_label: str
    country_code: str | None
    school_name: str
    aliases: list[str]
    identity_key: str | None


def make_school_identity(country: str, school_name: str, aliases: list[str] | None = None) -> SchoolIdentity:
    canonical_name = school_name.strip()
    all_aliases: list[str] = []
    seen = set()
    for alias in [canonical_name, *(aliases or [])]:
        value = alias.strip()
        key = normalize_identity_name(value)
        if value and key and key not in seen:
            seen.add(key)
            all_aliases.append(value)
    country_code = country_code_for_label(country)
    school_key = normalize_identity_name(canonical_name)
    return SchoolIdentity(
        country_label=country.strip(),
        country_code=country_code,
        school_name=canonical_name,
        aliases=all_aliases,
        identity_key=f"{country_code}:{school_key}" if country_code and school_key else None,
    )


@dataclass(frozen=True)
class SchoolMaterialIndex:
    root_key: str
    relative_path: str
    country: str | None
    country_code: str | None
    school_name: str | None
    aliases: list[str]
    identity_key: str | None
    source_type: str
    sha256: str | None
    page_count: int | None
    page_numbers: list[int]
    data_year: str | None
    status: str
    message: str | None = None


@dataclass(frozen=True)
class ImportReport:
    root: str
    items: list[SchoolMaterialIndex]

    @property
    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for item in self.items:
            result[item.status] = result.get(item.status, 0) + 1
        return result

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "counts": self.counts,
            "items": [asdict(item) for item in self.items],
        }
