import hashlib
import json
import os
from importlib import import_module
from pathlib import Path

import pytest
from exangent.domain.school_identity import country_code_for_label
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def test_bilingual_country_cells_resolve_only_one_country():
    assert country_code_for_label("法國 France") == "FRA"
    assert country_code_for_label("日本 Japan") == "JPN"
    assert country_code_for_label("美國 United States") == "USA"
    assert country_code_for_label("美國U.S.A.") == "USA"
    assert country_code_for_label("斯洛伐克 Slovenská") == "SVK"
    assert country_code_for_label("法國 德國") is None
    assert country_code_for_label("美國France") is None


@pytest.mark.parametrize(
    ("label", "expected"),
    # Distinct country cells observed in the reviewed 116 school-list import.
    [
        ("Philippines 菲律賓", "PHL"), ("丹麥 Denmark", "DNK"),
        ("加拿大 Canada", "CAN"), ("南韓 South", "KOR"),
        ("南韓 South Korea", "KOR"), ("印尼 Indonesia", "IDN"),
        ("土耳其 Turkey", "TUR"), ("大陸地區 China", "CHN"),
        ("奧地利 Austria", "AUT"), ("巴哈馬 Bahamas", "BHS"),
        ("德國 Germany", "DEU"), ("挪威 Norway", "NOR"),
        ("捷克 Czech", "CZE"), ("摩納哥 Monaco", "MCO"),
        ("斯洛伐克 Slovenská", "SVK"), ("新加坡 Singapore", "SGP"),
        ("日本 Japan", "JPN"), ("比利時 Belgium", "BEL"),
        ("法國 France", "FRA"), ("波蘭 Poland", "POL"),
        ("泰國 Thailand", "THA"), ("澳洲 Austrilia", "AUS"),
        ("瑞典 Sweden", "SWE"), ("瑞士 Switzerland", "CHE"),
        ("立陶宛 Lithuania", "LTU"), ("羅馬尼亞 Romania", "ROU"),
        ("美國U.S.A.", "USA"), ("義大利 Italy", "ITA"),
        ("芬蘭 Finland", "FIN"), ("英國 England", "GBR"),
        ("荷蘭 Netherland s", "NLD"), ("葡萄牙 Portugal", "PRT"),
        ("西班牙 Spain", "ESP"), ("越南 Vietnam", "VNM"),
        ("香港地區 Hong Kong", "HKG"), ("馬來西亞 Malayasia", "MYS"),
    ],
)
def test_current_partner_list_country_labels_all_resolve(label, expected):
    assert country_code_for_label(label) == expected


def _implementation():
    try:
        importer = import_module("exangent.services.school_import")
        store_module = import_module("exangent.adapters.school_store")
    except ModuleNotFoundError:
        importer = None
        store_module = None
    scan = getattr(importer, "scan_material_root", None)
    store_type = getattr(store_module, "SchoolStore", None)
    assert callable(scan), "school material folder indexing must be implemented"
    assert isinstance(store_type, type), "school material index needs its own SQLite store"
    return scan, store_type


def _write_pdf(path: Path, pages: list[str]) -> bytes:
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        content = DecodedStreamObject()
        safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        content.set_data(f"BT /F1 12 Tf 20 150 Td ({safe_text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        writer.write(stream)
    return path.read_bytes()


def test_scan_indexes_multiple_countries_aliases_years_hashes_and_excludes_student_reports(tmp_path):
    scan, store_type = _implementation()
    root = tmp_path / "materials"
    current_path = root / "France" / "UTT" / "Factsheet 2026-27.pdf"
    current_bytes = _write_pdf(current_path, ["UTT student factsheet", "Academic year 2026-2027"])
    old_path = root / "France" / "UTT" / "Factsheet 2021-22.pdf"
    _write_pdf(old_path, ["UTT factsheet for 2021-2022"])
    japan_path = root / "Japan" / "UTT" / "Factsheet.pdf"
    _write_pdf(japan_path, ["UTT school factsheet"])
    french_source_sample = root / "France" / "UTT" / "factsheet-sample.pdf"
    french_sample_bytes = _write_pdf(
        french_source_sample,
        ["University of Technology of Troyes", "2025 Fall-2026 Spring"],
    )
    experience_path = root / "France" / "UTT" / "Student reflection Jane Doe.pdf"
    _write_pdf(experience_path, ["Student reflection about my exchange experience"])
    unknown_year_path = root / "France" / "UTT" / "School profile.pdf"
    _write_pdf(unknown_year_path, ["UTT school profile without a stated year"])
    os.utime(unknown_year_path, (946684800, 946684800))
    store = store_type(tmp_path / "existing.sqlite")

    report = scan(
        root,
        store,
        aliases={"France": {"UTT": ["Université de technologie de Troyes", "University of Technology of Troyes"]}},
    )

    indexed = {item.relative_path: item for item in report.items}
    current = indexed["France/UTT/Factsheet 2026-27.pdf"]
    old = indexed["France/UTT/Factsheet 2021-22.pdf"]
    japan = indexed["Japan/UTT/Factsheet.pdf"]
    french_sample = indexed["France/UTT/factsheet-sample.pdf"]
    profile = indexed["France/UTT/School profile.pdf"]
    experience = indexed["France/UTT/Student reflection Jane Doe.pdf"]
    assert current.status == "indexed"
    assert current.country_code == "FRA"
    assert current.page_count == 2
    assert current.page_numbers == [1, 2]
    assert current.sha256 == hashlib.sha256(current_bytes).hexdigest()
    assert current.data_year == "2026-2027"
    assert old.data_year == "2021-2022"
    assert french_sample.status == "indexed"
    assert french_sample.data_year == "2025-2026"
    assert french_sample.page_count == 2
    assert french_sample.sha256 == hashlib.sha256(french_sample_bytes).hexdigest()
    assert current.identity_key != japan.identity_key
    assert old.identity_key == current.identity_key
    assert "Université de technologie de Troyes" in current.aliases
    assert {item.relative_path for item in store.find_materials("France", "University of Technology of Troyes")} == {
        current.relative_path,
        old.relative_path,
        profile.relative_path,
        french_sample.relative_path,
    }
    assert store.find_materials("Japan", "University of Technology of Troyes") == []
    assert profile.data_year is None
    assert experience.status == "excluded_student_experience"
    assert all(item.relative_path != experience.relative_path for item in store.list_materials(current.identity_key))


def test_scan_reports_unmatched_corrupt_unknown_country_and_external_symlink(tmp_path):
    scan, store_type = _implementation()
    root = tmp_path / "material-root"
    root.mkdir()
    _write_pdf(root / "France" / "Partner information.pdf", ["General school information"])
    _write_pdf(root / "Atlantis" / "Example University" / "Factsheet.pdf", ["Factsheet 2025"])
    _write_pdf(root / "France" / "Other schools" / "Many schools.pdf", ["Several schools in one file"])
    corrupt = root / "Germany" / "Host University" / "broken.pdf"
    corrupt.parent.mkdir(parents=True, exist_ok=True)
    corrupt.write_bytes(b"not a PDF")
    external = tmp_path / "outside.pdf"
    _write_pdf(external, ["must not be followed"])
    escaped = root / "Germany" / "Host University" / "outside.pdf"
    escaped.symlink_to(external)
    store = store_type(tmp_path / "same-project.sqlite")

    report = scan(root, store)

    statuses = {Path(item.relative_path).name: item.status for item in report.items}
    assert statuses["Partner information.pdf"] == "unmatched_school"
    assert statuses["Factsheet.pdf"] == "unresolved_country"
    assert statuses["Many schools.pdf"] == "unmatched_school"
    assert statuses["broken.pdf"] == "corrupt_pdf"
    assert statuses["outside.pdf"] == "symlink_escape"
    assert not any(item.sha256 == hashlib.sha256(external.read_bytes()).hexdigest() for item in report.items)


def test_import_cli_writes_a_local_machine_readable_report(tmp_path):
    try:
        importer = import_module("exangent.cli.import_school_materials")
    except ModuleNotFoundError:
        importer = None
    assert callable(getattr(importer, "main", None)), "a local school import CLI must be implemented"
    root = tmp_path / "Japan" / "Example University"
    _write_pdf(root / "Factsheet 2026.pdf", ["Academic year 2026"])
    report_path = tmp_path / "private-import-report.json"

    exit_code = importer.main(
        ["--root", str(tmp_path), "--report", str(report_path), "--db", str(tmp_path / "index.sqlite")]
    )

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert exit_code == 0
    assert report["counts"]["indexed"] == 1
    assert report["items"][0]["relative_path"] == "Japan/Example University/Factsheet 2026.pdf"
