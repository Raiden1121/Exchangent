import hashlib
from datetime import date
from importlib import import_module
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def _write_pdf(path: Path, pages: list[str]) -> bytes:
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=250, height=250)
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
        content.set_data(f"BT /F1 12 Tf 20 210 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as stream:
        writer.write(stream)
    return path.read_bytes()


def _components():
    domain = import_module("exangent.domain.school_information")
    services = import_module("exangent.services.school_information")
    store_module = import_module("exangent.adapters.school_store")
    return domain, services, store_module


class FakeExtractor:
    def __init__(self, proposals):
        self.proposals = proposals
        self.calls = []

    def extract(self, text, school_name, source):
        self.calls.append((text, school_name, source))
        return self.proposals


class FakePageReader:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def read(self, url):
        self.calls.append(url)
        return self.result


def _indexed_service(tmp_path, extractor, *, pages=None):
    _, services, store_module = _components()
    importer = import_module("exangent.services.school_import")
    school_store = store_module.SchoolStore(tmp_path / "school.sqlite")
    school_name = "University of Technology of Troyes"
    path = tmp_path / "materials" / "France" / school_name / "Factsheet 2025-26.pdf"
    content = _write_pdf(
        path,
        pages or [f"{school_name}. Academic year 2025-2026.", "The university offers engineering courses."],
    )
    report = importer.scan_material_root(tmp_path / "materials", school_store)
    item = next(entry for entry in report.items if entry.relative_path.endswith("Factsheet 2025-26.pdf"))
    source_type = _components()[0].SchoolSource
    source = source_type(
        source_type="school_material",
        school_id=item.identity_key,
        school_name=school_name,
        country="France",
        aliases=["UTT", school_name],
        content_hash=hashlib.sha256(content).hexdigest(),
        relative_path=item.relative_path,
        page_number=2,
        document_year="2025-2026",
    )
    service = services.SchoolInformationService(
        school_store,
        material_root=tmp_path / "materials",
        extractor=extractor,
        today=date(2026, 11, 17),
    )
    return source, service, item.identity_key, school_name


def test_document_fact_keeps_source_page_hash_and_year_and_checks_exact_excerpt(tmp_path):
    extractor = FakeExtractor(
        [{"field": "courses", "value": "Engineering courses", "excerpt": "The university offers engineering courses."}]
    )
    source, service, school_id, _ = _indexed_service(tmp_path, extractor)

    facts = service.extract_school_facts(school_id, source)

    assert len(facts) == 1
    assert facts[0].field == "courses"
    assert facts[0].source_id == source.source_id
    assert facts[0].document_year == "2025-2026"
    assert facts[0].excerpt == "The university offers engineering courses."
    assert facts[0].status == "usable"
    assert extractor.calls[0][0] == "The university offers engineering courses."


def test_relevant_general_web_fact_is_used_without_per_page_approval(tmp_path):
    domain, services, store_module = _components()
    extractor = FakeExtractor(
        [{"field": "student_life", "value": "Student life includes local clubs", "excerpt": "Student life includes local clubs."}]
    )
    page_reader = FakePageReader(
        {
            "canonical_url": "https://utt.example.edu/life",
            "final_url": "https://utt.example.edu/life",
            "title": "University of Technology of Troyes student life",
            "text": "University of Technology of Troyes student life. Student life includes local clubs.",
            "content_type": "text/html",
        }
    )
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"),
        extractor=extractor,
        page_reader=page_reader,
        today=date(2026, 11, 17),
    )
    source = domain.SchoolSource(
        source_type="general_web",
        school_id="FRA:utt",
        school_name="University of Technology of Troyes",
        country="France",
        aliases=["UTT", "University of Technology of Troyes"],
        url="https://utt.example.edu/life",
        observed_at=date(2026, 11, 17),
    )

    facts = service.extract_school_facts("FRA:utt", source)

    assert facts[0].status == "usable"
    assert page_reader.calls == [source.url]


def test_rejects_wrong_school_wrong_campus_and_drive_as_general_web_sources(tmp_path):
    domain, services, store_module = _components()
    page_reader = FakePageReader(
        {
            "canonical_url": "https://other.example.edu/life",
            "final_url": "https://other.example.edu/life",
            "title": "Example University Paris Campus",
            "text": "Example University Paris Campus. Rent is EUR 400 per month.",
            "content_type": "text/html",
        }
    )
    extractor = FakeExtractor([])
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"), extractor=extractor, page_reader=page_reader
    )
    source = domain.SchoolSource(
        source_type="general_web",
        school_id="FRA:utt",
        school_name="University of Technology of Troyes",
        country="France",
        aliases=["UTT", "University of Technology of Troyes"],
        campus_name="Troyes",
        url="https://other.example.edu/life",
    )

    assert service.extract_school_facts("FRA:utt", source) == []
    assert extractor.calls == []
    page_reader.result = {
        "canonical_url": "https://utt.example.edu/paris",
        "final_url": "https://utt.example.edu/paris",
        "title": "University of Technology of Troyes Paris Campus",
        "text": "University of Technology of Troyes Paris Campus. Rent is EUR 400 per month.",
        "content_type": "text/html",
    }
    assert service.extract_school_facts("FRA:utt", source) == []
    assert extractor.calls == []
    assert service.extract_school_facts(
        "FRA:utt", source.model_copy(update={"url": "https://drive.google.com/file/d/abc"})
    ) == []


def test_rejects_model_excerpt_that_is_missing_from_source_and_returns_gap_when_no_facts(tmp_path):
    domain, services, store_module = _components()
    page_reader = FakePageReader(
        {
            "canonical_url": "https://utt.example.edu/about",
            "final_url": "https://utt.example.edu/about",
            "title": "University of Technology of Troyes",
            "text": "University of Technology of Troyes provides student services.",
            "content_type": "text/html",
        }
    )
    extractor = FakeExtractor(
        [
            {"field": "living_cost", "value": "EUR 999", "excerpt": "Housing costs exactly EUR 999."},
            {
                "field": "living_cost",
                "value": "EUR 999 per month",
                "excerpt": "University of Technology of Troyes provides student services.",
            },
        ]
    )
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    service = services.SchoolInformationService(store, extractor=extractor, page_reader=page_reader)
    source = domain.SchoolSource(
        source_type="general_web",
        school_id="FRA:utt",
        school_name="University of Technology of Troyes",
        country="France",
        aliases=["University of Technology of Troyes"],
        url="https://utt.example.edu/about",
    )

    assert service.extract_school_facts("FRA:utt", source) == []
    intro = service.get_intro_facts("FRA:utt")
    assert intro.facts == []
    assert intro.gaps


def test_disabled_azure_extraction_returns_a_gap_without_fabricating_an_intro(tmp_path):
    domain, services, store_module = _components()
    from exangent import config
    from exangent.adapters.azure.school_extractor import AzureSchoolExtractor

    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    page_reader = FakePageReader(
        {
            "canonical_url": "https://utt.example.edu/about",
            "final_url": "https://utt.example.edu/about",
            "title": "University of Technology of Troyes",
            "text": "University of Technology of Troyes provides student services.",
            "content_type": "text/html",
        }
    )
    service = services.SchoolInformationService(
        store,
        extractor=AzureSchoolExtractor(config.Settings(azure_enabled=False)),
        page_reader=page_reader,
    )
    source = domain.SchoolSource(
        source_type="general_web",
        school_id="FRA:utt",
        school_name="University of Technology of Troyes",
        country="France",
        aliases=["University of Technology of Troyes"],
        url="https://utt.example.edu/about",
    )

    assert service.extract_school_facts("FRA:utt", source) == []
    intro = service.get_intro_facts("FRA:utt")
    assert intro.facts == []
    assert any("擷取服務目前無法使用" in gap for gap in intro.gaps)


def test_eligibility_or_admission_fields_cannot_enter_school_introduction(tmp_path):
    domain, services, store_module = _components()
    page_reader = FakePageReader(
        {
            "canonical_url": "https://utt.example.edu/about",
            "final_url": "https://utt.example.edu/about",
            "title": "University of Technology of Troyes",
            "text": "University of Technology of Troyes requires a 3.0 GPA.",
            "content_type": "text/html",
        }
    )
    extractor = FakeExtractor(
        [{"field": "eligibility", "value": "3.0 GPA", "excerpt": "requires a 3.0 GPA."}]
    )
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"), extractor=extractor, page_reader=page_reader
    )
    source = domain.SchoolSource(
        source_type="general_web",
        school_id="FRA:utt",
        school_name="University of Technology of Troyes",
        country="France",
        aliases=["University of Technology of Troyes"],
        url="https://utt.example.edu/about",
    )

    assert service.extract_school_facts("FRA:utt", source) == []
    assert service.get_intro_facts("FRA:utt").facts == []


def test_old_and_conflicting_course_or_cost_facts_are_warnings_not_intro_facts(tmp_path):
    domain, _, _ = _components()
    extractor = FakeExtractor(
        [
            {"field": "courses", "value": "Robotics", "excerpt": "The university offers robotics."},
            {"field": "living_cost", "value": "EUR 450 per month", "excerpt": "Rent is EUR 450 per month."},
        ]
    )
    source, service, school_id, school_name = _indexed_service(
        tmp_path,
        extractor,
        pages=[
            "University of Technology of Troyes. Academic year 2025-2026.",
            "The university offers robotics. Rent is EUR 450 per month.",
        ],
    )
    service.extract_school_facts(school_id, source)
    root = tmp_path / "materials"
    old_path = root / "France" / school_name / "Course list 2019-20.pdf"
    _write_pdf(old_path, [f"{school_name}. Academic year 2019-2020.", "The university offers French courses."])
    conflict_path = root / "France" / school_name / "Living costs 2025-26.pdf"
    _write_pdf(conflict_path, [f"{school_name}. Academic year 2025-2026.", "Rent is EUR 620 per month."])
    importer = import_module("exangent.services.school_import")
    report = importer.scan_material_root(root, service.school_store)
    old_item = next(item for item in report.items if item.relative_path.endswith("Course list 2019-20.pdf"))
    conflict_item = next(item for item in report.items if item.relative_path.endswith("Living costs 2025-26.pdf"))
    old = domain.SchoolSource(
        source_type="school_material",
        school_id=school_id,
        school_name=school_name,
        country="France",
        content_hash=old_item.sha256,
        relative_path=old_item.relative_path,
        page_number=2,
        document_year=old_item.data_year,
    )
    conflict = domain.SchoolSource(
        source_type="school_material",
        school_id=school_id,
        school_name=school_name,
        country="France",
        content_hash=conflict_item.sha256,
        relative_path=conflict_item.relative_path,
        page_number=2,
        document_year=conflict_item.data_year,
    )
    service.extractor = FakeExtractor(
        [{"field": "courses", "value": "French courses", "excerpt": "The university offers French courses."}]
    )
    service.extract_school_facts(school_id, old)
    service.extractor = FakeExtractor(
        [{"field": "living_cost", "value": "EUR 620 per month", "excerpt": "Rent is EUR 620 per month."}]
    )
    service.extract_school_facts(school_id, conflict)
    intro = service.get_intro_facts(school_id)

    assert all(fact.field != "living_cost" for fact in intro.facts)
    assert any("conflict" in warning.casefold() or "矛盾" in warning for warning in intro.warnings)
    assert any("stale" in warning.casefold() or "過期" in warning for warning in intro.warnings)


def test_student_experience_documents_never_become_school_facts(tmp_path):
    _, services, store_module = _components()
    importer = import_module("exangent.services.school_import")
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    school_name = "University of Technology of Troyes"
    path = tmp_path / "materials" / "France" / school_name / "Student reflection Jane Doe.pdf"
    _write_pdf(path, [f"{school_name}. Student reflection: life costs EUR 200 per month."])
    importer.scan_material_root(tmp_path / "materials", store)
    extractor = FakeExtractor(
        [{"field": "living_cost", "value": "EUR 200", "excerpt": "life costs EUR 200 per month."}]
    )
    service = services.SchoolInformationService(
        store, material_root=tmp_path / "materials", extractor=extractor
    )

    intro = service.get_intro_facts("FRA:university of technology of troyes")

    assert intro.facts == []
    assert extractor.calls == []
