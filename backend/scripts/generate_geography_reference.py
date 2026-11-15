"""Build the offline country adjacency JSON from the pinned Natural Earth ZIP.

This maintainer tool needs geopandas, shapely, and pyproj; they are not runtime
dependencies. It intentionally performs no network access.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import geopandas as gpd
from pyproj import Geod
from shapely.ops import unary_union
from shapely.strtree import STRtree

DATASET_NAME = "Natural Earth Admin 0 Countries 1:50m"
DATASET_VERSION = "5.1.1"
SOURCE_PAGE_URL = "https://www.naturalearthdata.com/downloads/50m-cultural-vectors/"
SOURCE_ARCHIVE_URL = (
    "https://naciscdn.org/naturalearth/50m/cultural/ne_50m_admin_0_countries.zip"
)
SOURCE_ARCHIVE_SHA256 = (
    "5fed433373581fa648920435f937d95f2d3c0200e067409c6478dcdf1b853139"
)
MIN_SHARED_BORDER_METERS = 100.0
DEFAULT_OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "exangent"
    / "data"
    / "country_adjacency.json"
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    result = str(value).strip()
    return "" if result.casefold() == "nan" else result


def _iso_code(properties: dict[str, Any]) -> str | None:
    code = _text(properties.get("ISO_A3_EH")).upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else None


def _is_ambiguous_country(properties: dict[str, Any]) -> str | None:
    feature_class = _text(properties.get("FCLASS_ISO"))
    feature_type = _text(properties.get("TYPE"))
    notes = " ".join(
        _text(properties.get(field))
        for field in ("NOTE_ADM0", "NOTE_BRK")
        if _text(properties.get(field))
    )
    lowered_notes = notes.casefold()
    if feature_class == "Admin-1 states provinces":
        return "Natural Earth classifies this feature as an Admin-1 under ISO."
    if feature_type in {"Disputed", "Indeterminate"} or any(
        term in lowered_notes for term in ("claimed", "disputed", "self admin")
    ):
        return "Natural Earth marks this feature's country identity as disputed."
    return None


def _line_length_meters(geometry: Any, geod: Geod) -> float:
    if geometry.is_empty:
        return 0.0
    if geometry.geom_type in {"LineString", "LinearRing"}:
        return abs(float(geod.geometry_length(geometry)))
    if hasattr(geometry, "geoms"):
        return sum(_line_length_meters(part, geod) for part in geometry.geoms)
    return 0.0


def _has_land_contact(first: Any, second: Any, geod: Geod) -> bool:
    if not first.intersects(second):
        return False
    shared_line = first.boundary.intersection(second.boundary)
    if _line_length_meters(shared_line, geod) >= MIN_SHARED_BORDER_METERS:
        return True
    overlap = first.intersection(second)
    if overlap.is_empty or overlap.geom_type not in {"Polygon", "MultiPolygon"}:
        return False
    area, _ = geod.geometry_area_perimeter(overlap)
    return abs(float(area)) >= MIN_SHARED_BORDER_METERS**2


def build_reference(archive_path: Path) -> dict[str, Any]:
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if digest != SOURCE_ARCHIVE_SHA256:
        raise ValueError(
            "Natural Earth archive SHA-256 does not match the pinned value."
        )
    with zipfile.ZipFile(archive_path) as archive:
        version_files = [
            name for name in archive.namelist() if name.endswith(".VERSION.txt")
        ]
        if len(version_files) != 1:
            raise ValueError(
                "Natural Earth archive must include exactly one VERSION file."
            )
        version = archive.read(version_files[0]).decode("ascii").strip()
    if version != DATASET_VERSION:
        raise ValueError(
            f"Expected Natural Earth {DATASET_VERSION}, found {version!r}."
        )

    frame = gpd.read_file(archive_path)
    by_code: dict[str, list[Any]] = defaultdict(list)
    names_by_code: dict[str, set[str]] = defaultdict(set)
    primary_names: dict[str, list[str]] = defaultdict(list)
    unresolved_features: list[tuple[str, Any]] = []
    ambiguous_reasons: dict[str, set[str]] = defaultdict(set)

    for _, row in frame.iterrows():
        properties = row.drop(labels=["geometry"]).to_dict()
        geometry = row.geometry
        if geometry is None or geometry.is_empty:
            continue
        name = (
            _text(properties.get("NAME_EN"))
            or _text(properties.get("ADMIN"))
            or "Unnamed feature"
        )
        code = _iso_code(properties)
        if code is None:
            unresolved_features.append((name, geometry))
            continue
        by_code[code].append(geometry)
        ambiguity = _is_ambiguous_country(properties)
        if ambiguity:
            ambiguous_reasons[code].add(f"{name}: {ambiguity}")

        feature_class = _text(properties.get("FCLASS_ISO"))
        feature_type = _text(properties.get("TYPE"))
        if (
            _text(properties.get("ISO_A3")).upper() == code
            or feature_class in {"Admin-0 country", "Admin-0 dependency"}
            or feature_type in {"Sovereign country", "Disputed"}
        ):
            for field in ("NAME_EN", "NAME", "NAME_LONG", "ADMIN", "FORMAL_EN"):
                value = _text(properties.get(field))
                if value:
                    names_by_code[code].add(value)
            if (
                feature_type == "Sovereign country"
                or feature_class == "Admin-0 country"
            ):
                primary_names[code].append(name)

    codes = sorted(by_code)
    country_geometries = [unary_union(by_code[code]) for code in codes]
    tree = STRtree(country_geometries)
    geod = Geod(ellps="WGS84")
    adjacent: dict[str, set[str]] = {code: set() for code in codes}

    for left_index, left_geometry in enumerate(country_geometries):
        for raw_right_index in tree.query(left_geometry):
            right_index = int(raw_right_index)
            if right_index <= left_index:
                continue
            if _has_land_contact(left_geometry, country_geometries[right_index], geod):
                left_code = codes[left_index]
                right_code = codes[right_index]
                adjacent[left_code].add(right_code)
                adjacent[right_code].add(left_code)

    for name, unresolved_geometry in unresolved_features:
        for raw_index in tree.query(unresolved_geometry):
            index = int(raw_index)
            if _has_land_contact(unresolved_geometry, country_geometries[index], geod):
                code = codes[index]
                ambiguous_reasons[code].add(
                    f"{name}: unresolved Natural Earth ISO identity touches this border."
                )

    countries: dict[str, dict[str, Any]] = {}
    for code in codes:
        names = sorted(names_by_code[code], key=str.casefold)
        countries[code] = {
            "name": next(
                iter(sorted(primary_names[code], key=str.casefold)),
                names[0] if names else code,
            ),
            "names": names,
            "adjacent_country_codes": sorted(adjacent[code]),
        }

    canonical_payload = {
        "countries": countries,
        "ambiguous_country_reasons": {
            code: sorted(reasons, key=str.casefold)
            for code, reasons in sorted(ambiguous_reasons.items())
        },
        "policy": {
            "code_field": "ISO_A3_EH",
            "border_method": "geodesic length of shared polygon boundary",
            "minimum_shared_border_meters": MIN_SHARED_BORDER_METERS,
            "point_contacts_count_as_border": False,
            "unresolved_iso_border_policy": "mark touching ISO-coded country as ambiguous",
        },
    }
    reference_sha256 = hashlib.sha256(
        json.dumps(
            canonical_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    return {
        "metadata": {
            "dataset_name": DATASET_NAME,
            "dataset_version": DATASET_VERSION,
            "source_url": SOURCE_PAGE_URL,
            "source_archive_url": SOURCE_ARCHIVE_URL,
            "source_sha256": digest,
            "source_feature_count": len(frame),
            "reference_sha256": reference_sha256,
            "derivation": canonical_payload["policy"],
        },
        **canonical_payload,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "archive", type=Path, help="Previously downloaded Natural Earth 5.1.1 ZIP"
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    reference = build_reference(args.archive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(reference, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {args.output}")
    print(f"Countries: {len(reference['countries'])}")
    print(f"Ambiguous countries: {len(reference['ambiguous_country_reasons'])}")
    print(f"Source SHA-256: {reference['metadata']['source_sha256']}")
    print(f"Reference SHA-256: {reference['metadata']['reference_sha256']}")


if __name__ == "__main__":
    main()
