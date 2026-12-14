import hashlib
from datetime import date
from importlib import import_module
from pathlib import Path

import pytest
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


def test_acronym_school_official_domain_accepts_cited_campus_city(tmp_path):
    """ECE's official exchange page uses its brand rather than the PDF's full name."""
    domain, services, store_module = _components()
    url = "https://www.ece.fr/en/study-in-france-at-ece-exchange-programme/"
    excerpt = "All incoming exchange students are welcomed exclusively at our Paris campus."
    reader = FakePageReader({
        "final_url": url,
        "title": "ECE Exchange Program: Study in France",
        "text": f"ECE welcomes exchange students in France. {excerpt}",
    })
    extractor = FakeExtractor([{"field": "campus_city", "value": "Paris", "excerpt": excerpt}])
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    service = services.SchoolInformationService(store, page_reader=reader,
                                                extractor=extractor, today=date(2026, 11, 30))
    source = domain.SchoolSource(
        source_type="general_web", school_id="FRA:ece巴黎工程學院",
        school_name="ECE巴黎工程學院", country="法國 France",
        aliases=["ECE巴黎工程學院", "ECE Ecole d'Ingenieurs"], url=url,
    )

    facts = service.extract_school_facts(source.school_id, source)

    assert [(fact.field, fact.value, fact.excerpt, fact.source_url) for fact in facts] == [
        ("campus_city", "Paris", excerpt, url),
    ]


def test_acronym_school_rejects_same_brand_text_on_unrelated_domain(tmp_path):
    domain, services, store_module = _components()
    url = "https://www.other-school.fr/ece-exchange/"
    reader = FakePageReader({
        "final_url": url,
        "title": "ECE Exchange Program: Study in France",
        "text": "ECE welcomes exchange students in France. Our Paris campus is open.",
    })
    extractor = FakeExtractor([{"field": "campus_city", "value": "Paris",
                                "excerpt": "Our Paris campus is open."}])
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"), page_reader=reader,
        extractor=extractor, today=date(2026, 11, 30),
    )
    source = domain.SchoolSource(
        source_type="general_web", school_id="FRA:ece巴黎工程學院",
        school_name="ECE巴黎工程學院", country="法國 France",
        aliases=["ECE巴黎工程學院", "ECE Ecole d'Ingenieurs"], url=url,
    )

    assert service.extract_school_facts(source.school_id, source) == []
    assert extractor.calls == []


@pytest.mark.parametrize(("city", "country", "amount", "currency"), [
    ("Munich", "Germany", "1100", "EUR"),
    ("Prague", "Czech Republic", "22000", "CZK"),
    ("Stockholm", "Sweden", "12500", "SEK"),
])
def test_city_budget_source_uses_verified_city_and_country_not_school_name(
    tmp_path, city, country, amount, currency
):
    domain, services, store_module = _components()
    excerpt = f"Total student living costs in {city} are {currency} {amount} per month."
    reader = FakePageReader({"final_url": "https://student-service.example.org/budget",
                             "title": f"{city} student budget", "text": f"{city}, {country}. {excerpt}",
                             "document_year": "2026"})
    extractor = FakeExtractor([{"field": "living_cost", "value": f"{currency} {amount} per month",
                                "excerpt": excerpt}])
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    service = services.SchoolInformationService(store, extractor=extractor,
                                                page_reader=reader, today=date(2026, 11, 17))
    city_key = domain.city_identity_key(country, city)
    source = domain.SchoolSource(source_type="city_web", school_id=city_key,
                                 school_name=city, city_name=city, country=country,
                                 url="https://student-service.example.org/budget")

    facts = service.extract_school_facts(city_key, source)

    assert len(facts) == 1
    assert facts[0].status == "usable"
    assert facts[0].source_type == "city_web"
    assert facts[0].document_year == "2026"


def test_city_budget_source_rejects_a_different_city(tmp_path):
    domain, services, store_module = _components()
    reader = FakePageReader({"final_url": "https://student-service.example.org/budget",
                             "title": "Berlin student budget",
                             "text": "Berlin, Germany. Total student living costs are EUR 1000 per month.",
                             "document_year": "2026"})
    extractor = FakeExtractor([{"field": "living_cost", "value": "EUR 1000 per month",
                                "excerpt": "Total student living costs are EUR 1000 per month."}])
    service = services.SchoolInformationService(store_module.SchoolStore(tmp_path / "school.sqlite"),
                                                extractor=extractor, page_reader=reader,
                                                today=date(2026, 11, 17))
    city_key = domain.city_identity_key("Germany", "Munich")
    source = domain.SchoolSource(source_type="city_web", school_id=city_key,
                                 school_name="Munich", city_name="Munich", country="Germany",
                                 url="https://student-service.example.org/budget")

    assert service.extract_school_facts(city_key, source) == []
    assert extractor.calls == []


def test_cost_year_in_excerpt_overrides_newer_page_update_date(tmp_path):
    domain, services, store_module = _components()
    excerpt = "In 2022, total student living costs in Munich were EUR 900 per month."
    reader = FakePageReader({"final_url": "https://student-service.example.org/budget",
                             "title": "Munich student budget", "text": f"Munich, Germany. {excerpt}",
                             "document_year": "2026"})
    extractor = FakeExtractor([{"field": "living_cost", "value": "EUR 900 per month",
                                "excerpt": excerpt}])
    service = services.SchoolInformationService(store_module.SchoolStore(tmp_path / "school.sqlite"),
                                                extractor=extractor, page_reader=reader,
                                                today=date(2026, 11, 17))
    city_key = domain.city_identity_key("Germany", "Munich")
    source = domain.SchoolSource(source_type="city_web", school_id=city_key,
                                 school_name="Munich", city_name="Munich", country="Germany",
                                 url="https://student-service.example.org/budget")

    facts = service.extract_school_facts(city_key, source)

    assert len(facts) == 1
    assert facts[0].document_year == "2022"
    assert facts[0].status == "stale"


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


def test_navigation_link_is_not_saved_as_school_information(tmp_path):
    domain, services, store_module = _components()
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"),
        extractor=FakeExtractor([
            {"field": "academic_calendar", "value": "Search here: https://utt.example.edu/calendar/", "excerpt": "Search here: https://utt.example.edu/calendar/"},
            {"field": "student_life", "value": "Student life includes local clubs", "excerpt": "Student life includes local clubs."},
        ]),
        page_reader=FakePageReader({
            "final_url": "https://utt.example.edu/life",
            "title": "University of Technology of Troyes",
            "text": "University of Technology of Troyes. Search here: https://utt.example.edu/calendar/ Student life includes local clubs.",
        }),
    )
    source = domain.SchoolSource(
        source_type="general_web", school_id="FRA:utt",
        school_name="University of Technology of Troyes", country="France",
        url="https://utt.example.edu/life",
    )

    facts = service.extract_school_facts("FRA:utt", source)

    assert [fact.field for fact in facts] == ["student_life"]


def test_unchanged_source_keeps_fact_id_for_summary_cache(tmp_path):
    domain, services, store_module = _components()
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"),
        extractor=FakeExtractor([{"field": "overview", "value": "University of Technology of Troyes has a campus.",
                                  "excerpt": "University of Technology of Troyes has a campus."}]),
        page_reader=FakePageReader({
            "final_url": "https://utt.example.edu/about",
            "title": "University of Technology of Troyes",
            "text": "University of Technology of Troyes has a campus.",
        }),
    )
    source = domain.SchoolSource(
        source_id="stable-source", source_type="general_web", school_id="FRA:utt",
        school_name="University of Technology of Troyes", country="France",
        url="https://utt.example.edu/about",
    )

    first = service.extract_school_facts("FRA:utt", source)
    second = service.extract_school_facts("FRA:utt", source)

    assert first[0].id == second[0].id


def test_transient_page_failure_is_retried_once_without_relaxing_school_identity(tmp_path):
    domain, services, store_module = _components()
    from exangent.adapters.page_reader import PageReadError

    class FlakyReader:
        def __init__(self):
            self.calls = 0

        def read(self, url):
            self.calls += 1
            if self.calls == 1:
                raise PageReadError("network_error", "temporary network failure", retry_search=True)
            return {
                "final_url": url,
                "title": "University of Technology of Troyes",
                "text": "University of Technology of Troyes provides student clubs.",
            }

    reader = FlakyReader()
    service = services.SchoolInformationService(
        store_module.SchoolStore(tmp_path / "school.sqlite"),
        extractor=FakeExtractor([{
            "field": "student_life", "value": "student clubs", "excerpt": "provides student clubs."
        }]),
        page_reader=reader,
    )
    source = domain.SchoolSource(
        source_type="general_web", school_id="FRA:utt",
        school_name="University of Technology of Troyes", country="France",
        url="https://utt.example.edu/life",
    )

    assert len(service.extract_school_facts("FRA:utt", source)) == 1
    assert reader.calls == 2


def test_persistent_rate_limit_is_not_cached_as_a_permanent_no_data_result(tmp_path):
    domain, services, store_module = _components()
    from exangent.adapters.page_reader import PageReadError

    class RateLimitedReader:
        def __init__(self):
            self.calls = 0

        def read(self, _url):
            self.calls += 1
            raise PageReadError("http_error", "Official page returned HTTP 429.", retry_search=True)

    reader = RateLimitedReader()
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    service = services.SchoolInformationService(store, extractor=FakeExtractor([]), page_reader=reader)
    source = domain.SchoolSource(
        source_type="general_web", school_id="FRA:utt",
        school_name="University of Technology of Troyes", country="France",
        url="https://utt.example.edu/life",
    )

    assert service.extract_school_facts("FRA:utt", source) == []
    assert reader.calls == 2
    assert store.has_retryable_school_information_gap("FRA:utt")


def test_school_extractor_client_has_bounded_timeout_and_retry(monkeypatch):
    import openai

    from exangent import config
    from exangent.adapters.azure.school_extractor import _create_client

    options = {}
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: options.update(kwargs) or object())

    _create_client(config.Settings(
        azure_openai_endpoint="https://example.openai.azure.com",
        azure_openai_key="test-key",
    ))

    assert options["timeout"] <= 45
    assert options["max_retries"] == 1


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


def test_old_and_conflicting_course_or_cost_facts_remain_visible_but_not_usable(tmp_path):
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

    assert {fact.status for fact in intro.facts if fact.field == "living_cost"} == {"conflict"}
    assert any(fact.field == "courses" and fact.status == "stale" for fact in intro.facts)
    assert any("conflict" in warning.casefold() or "矛盾" in warning for warning in intro.warnings)
    assert any("stale" in warning.casefold() or "過期" in warning for warning in intro.warnings)


def test_different_sourced_overviews_are_complementary_not_conflicting(tmp_path):
    domain, services, store_module = _components()
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    school_id = "FRA:utt"
    for number, value in enumerate(("A public university in Troyes.", "Engineering and design are taught.")):
        source = domain.SchoolSource(
            source_id=f"web-{number}", source_type="general_web", school_id=school_id,
            school_name="University of Technology of Troyes", country="France",
            url=f"https://utt.example.edu/page-{number}", title=f"Page {number}",
            observed_at=date(2026, 11, 17), content_hash=f"{number + 1:064x}",
        )
        fact = domain.SchoolFact(
            school_id=school_id, field="overview", value=value, excerpt=value,
            source_id=source.source_id, source_type="general_web", source_title=source.title,
            source_url=source.url, content_hash=source.content_hash,
            observed_at=source.observed_at,
        )
        store.save_school_information(source, [fact])

    intro = services.SchoolInformationService(store, today=date(2026, 11, 17)).get_intro_facts(school_id)

    assert len(intro.facts) == 2
    assert {fact.status for fact in intro.facts} == {"usable"}
    assert not any("overview" in warning and "矛盾" in warning for warning in intro.warnings)


def test_rent_and_food_costs_are_not_treated_as_conflicting_amounts(tmp_path):
    domain, services, store_module = _components()
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    school_id = "FRA:utt"
    for number, (value, excerpt) in enumerate((
        ("EUR 450 per month", "Rent is EUR 450 per month."),
        ("EUR 300 per month", "Food is EUR 300 per month."),
    )):
        source = domain.SchoolSource(
            source_id=f"cost-{number}", source_type="general_web", school_id=school_id,
            school_name="University of Technology of Troyes", country="France",
            url=f"https://utt.example.edu/cost-{number}", title=f"Cost {number}",
            content_hash=f"{number + 1:064x}", document_year="2026-2027",
        )
        store.save_school_information(source, [domain.SchoolFact(
            school_id=school_id, field="living_cost", value=value, excerpt=excerpt,
            source_id=source.source_id, source_type="general_web", source_title=source.title,
            source_url=source.url, content_hash=source.content_hash,
            document_year=source.document_year,
        )])

    intro = services.SchoolInformationService(store, today=date(2026, 11, 17)).get_intro_facts(school_id)

    assert len(intro.facts) == 2
    assert all(fact.status == "usable" for fact in intro.facts)
    assert not any("矛盾" in warning for warning in intro.warnings)


def test_same_year_course_offered_and_not_offered_are_visible_conflicts(tmp_path):
    domain, services, store_module = _components()
    store = store_module.SchoolStore(tmp_path / "school.sqlite")
    school_id = "FRA:utt"
    for index, excerpt in enumerate(("Robotics courses are offered.", "Robotics courses are not offered.")):
        source = domain.SchoolSource(
            source_id=f"course-source-{index}", source_type="general_web",
            school_id=school_id, school_name="University of Technology of Troyes",
            country="France", url=f"https://utt.example.edu/course-{index}",
            title=f"Course page {index}", content_hash=f"{index + 1:064x}",
            document_year="2026-2027", observed_at=date(2026, 11, 17),
        )
        store.save_school_information(source, [domain.SchoolFact(
            school_id=school_id, field="courses", value="Robotics",
            excerpt=excerpt, source_id=source.source_id,
            source_type=source.source_type, source_title=source.title,
            source_url=source.url, content_hash=source.content_hash or "",
            document_year="2026-2027", observed_at=date(2026, 11, 17),
        )])

    intro = services.SchoolInformationService(store, today=date(2026, 11, 17)).get_intro_facts(school_id)

    assert len(intro.facts) == 2
    assert {fact.status for fact in intro.facts} == {"conflict"}
    assert any("課程" in warning and "矛盾" in warning for warning in intro.warnings)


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
