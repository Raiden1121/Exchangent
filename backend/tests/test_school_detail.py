from datetime import UTC, date, datetime
from hashlib import sha256
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from exangent.adapters.official_pdf_reader import OfficialPdfDocument, OfficialPdfPage
from exangent.adapters.page_reader import PageReadError
from exangent.adapters.school_store import SchoolSelectionError, SchoolStore
from exangent.adapters.store import Store
from exangent.api import main as api_main
from exangent.domain.exploration_ranking import SchoolRankingFacts, school_identity_key
from exangent.domain.models import (
    AdvisorState,
    Candidate,
    Evidence,
    ProfileFacts,
    Requirement,
)
from exangent.domain.preference_estimate import EstimateRange, PreferenceEstimate
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import (
    SchoolFact,
    SchoolSource,
    city_identity_key,
)
from exangent.domain.school_summary import SchoolSummaryResult
from exangent.domain.sources import SharedOfficialPage
from exangent.services.deep_school_research import DeepSchoolResearcher
from exangent.services.exploration import ExplorationService
from exangent.services.retrieval import RetrievalService
from exangent.services.school_answering import SchoolAnsweringService
from exangent.services.school_detail import SchoolDetailError, SchoolDetailService
from exangent.services.school_information import SchoolInformationService
from exangent.services.school_summary import SchoolSummaryService


def _home_rule() -> Requirement:
    return Requirement(
        side="home",
        field="major",
        operator="eq",
        value="Computer Science",
        evidence=Evidence(
            kind="home_pdf",
            title="home rules.pdf",
            page=1,
            excerpt="Applicants must be majoring in Computer Science.",
        ),
        home_rule_classification="eligibility",
        home_rule_classification_confirmed=True,
    )


def _host_rule(url: str, content_hash: str) -> Requirement:
    return Requirement(
        side="host",
        field="major",
        operator="eq",
        value="Electrical Engineering",
        evidence=Evidence(
            kind="host_web",
            title="Host eligibility requirements",
            excerpt="Applicants must be majoring in Electrical Engineering.",
            url=url,
            observed_at=datetime.now(UTC).isoformat(),
            source_version=content_hash,
            source_sha256=content_hash,
        ),
    )


def seed_session(
    store: Store,
    names: list[str],
    *,
    host_requirement: Requirement | None = None,
    language_text: str = "",
) -> tuple[str, list[Candidate]]:
    session_id = store.create_session()
    state = AdvisorState(
        phase="ready",
        summary_revision=1,
        confirmed_revision=1,
        confirmed_at=datetime(2026, 11, 17, 8, 0, tzinfo=UTC),
        confirmed_facts=ProfileFacts(major="Computer Science"),
    )
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    document = store.add_document(session_id, "partners.pdf", b"reviewed partner school list")
    candidates = [
        Candidate(
            id=f"{session_id[:8]}-candidate-{index}",
            name=name,
            country="France",
            program=f"Exchange program {index}",
            language_text=language_text,
            document_id=document["id"],
            source_page=index + 1,
            source_filename="partners.pdf",
            home_reviewed=True,
            requirements=[host_requirement] if index == 0 and host_requirement else [],
        )
        for index, name in enumerate(names)
    ]
    store.save_document_review(
        session_id,
        document["id"],
        [candidate.model_dump(mode="json") for candidate in candidates],
        [_home_rule().model_dump(mode="json")],
        [],
    )
    return session_id, candidates


def save_fact(school_store: SchoolStore, country: str, name: str, value: str) -> None:
    school_id = make_school_identity(country, name).identity_key
    assert school_id
    content_hash = sha256(value.encode()).hexdigest()
    source = SchoolSource(
        source_id=f"source-{name.replace(' ', '-')}",
        source_type="general_web",
        school_id=school_id,
        school_name=name,
        country=country,
        url=f"https://{name.lower().replace(' ', '-')}.example.edu/student-life",
        title=f"{name} student life",
        content_hash=content_hash,
        observed_at=date(2026, 11, 17),
    )
    fact = SchoolFact(
        id=f"fact-{name.replace(' ', '-')}",
        school_id=school_id,
        field="student_life",
        value=value,
        excerpt=value,
        source_id=source.source_id,
        source_type="general_web",
        source_title=source.title,
        source_url=source.url,
        content_hash=content_hash,
        observed_at=date(2026, 11, 17),
    )
    school_store.save_school_information(source, [fact])


def test_detail_and_comparison_expose_only_verified_city_monthly_total(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    school_store.create_detail_research_job(session_id, school_id, "version-v1", {"status": "queued"})
    canonical = make_school_identity("France", candidates[0].name).identity_key
    school_source = SchoolSource(source_id="campus", source_type="general_web", school_id=canonical,
                                 school_name=candidates[0].name, country="France",
                                 url="https://lille.example.edu/campus", content_hash="a" * 64)
    school_store.save_school_information(school_source, [SchoolFact(
        id="city-fact", school_id=canonical, field="campus_city", value="Lille",
        excerpt="University of Lille has a campus in Lille.", source_id="campus",
        source_type="general_web", source_title="Campus", source_url=school_source.url,
        content_hash="a" * 64,
    ), SchoolFact(
        id="partial-cost", school_id=canonical, field="living_cost", value="EUR 400 per month",
        excerpt="Dormitory rent is EUR 400 per month.", source_id="campus",
        source_type="general_web", source_title="Campus", source_url=school_source.url,
        content_hash="a" * 64, document_year="2026",
    )])
    key = city_identity_key("France", "Lille")
    city_source = SchoolSource(source_id="city-budget", source_type="city_web", school_id=key,
                               school_name="Lille", city_name="Lille", country="France",
                               url="https://students.example.fr/lille-budget", content_hash="b" * 64)
    school_store.save_school_information(city_source, [SchoolFact(
        id="budget-fact", school_id=key, field="living_cost", value="EUR 950 per month",
        excerpt="Lille student living costs including rent are EUR 950 per month (2026).",
        source_id="city-budget", source_type="city_web", source_title="Student budget",
        source_url=city_source.url, content_hash="b" * 64, document_year="2026",
    )])

    service = SchoolDetailService(store, school_store)
    detail = service.get_detail(session_id, school_id)
    comparison = service.get_comparison(session_id)

    assert detail["monthly_living_total"]["origin"] == "source"
    assert detail["monthly_living_total"]["city"] == "Lille"
    assert detail["monthly_living_total"]["lower"] == "950"
    assert detail["monthly_living_total"]["source_url"] == city_source.url
    assert comparison["schools"][0]["topics"]["living_cost"]["monthly_living_total"] == detail["monthly_living_total"]
    monkeypatch.setattr(service, "linked_material_pages", lambda *_args: pytest.fail("cost lookup read private pages"))
    evidence = SchoolAnsweringService(store, service).retrieval_service.retrieve(
        session_id, "每月生活費是多少？", school_id,
    )
    assert [item["source_id"] for item in evidence] == ["city-budget"]


def test_detail_ai_city_total_is_display_only_when_verified_city_has_no_source_total(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    canonical = make_school_identity("France", candidates[0].name).identity_key
    source = SchoolSource(source_id="campus", source_type="general_web", school_id=canonical,
        school_name=candidates[0].name, country="France", url="https://lille.example.edu/campus",
        content_hash="a" * 64)
    school_store.save_school_information(source, [SchoolFact(
        id="city-fact", school_id=canonical, field="campus_city", value="Lille",
        excerpt="University of Lille has a campus in Lille.", source_id=source.source_id,
        source_type="general_web", source_title="Campus", source_url=source.url, content_hash="a" * 64,
    )])

    class Estimator:
        def estimate(self, preferences, schools):
            assert schools[0].city == "Lille"
            return [PreferenceEstimate(school_id=school_id, preference_id=preferences[0].id,
                score=.5, basis="general_knowledge", value="estimate", estimate_range=EstimateRange(
                    lower=800, upper=1100, unit="EUR", period="month", includes_housing=True))]

    service = SchoolDetailService(store, school_store, researcher=EmptyResearcher(),
                                  estimate_service=Estimator())
    job = service.start_research(session_id, school_id)
    service.run_research(session_id, school_id, job["job_id"])
    total = service.get_detail(session_id, school_id)["monthly_living_total"]
    assert total["origin"] == "ai_estimate"
    assert total["city"] == "Lille"
    assert total["lower"] == "800"
    assert total["source_url"] is None


def test_detail_uses_still_cited_step4_introduction_when_detail_summary_is_missing(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    canonical = make_school_identity("France", candidates[0].name).identity_key
    assert canonical
    source = SchoolSource(
        source_id="campus-source", source_type="general_web", school_id=canonical,
        school_name=candidates[0].name, country="France", url="https://lille.example.edu/campus",
        title="Campus", content_hash="a" * 64, observed_at=date(2026, 11, 17),
    )
    overview = SchoolFact(
        id="campus-fact", school_id=canonical, field="overview",
        value="University of Lille has a city campus.", excerpt="University of Lille has a city campus.",
        source_id=source.source_id, source_type="general_web", source_title=source.title,
        source_url=source.url, content_hash=source.content_hash or "",
        observed_at=date(2026, 11, 17),
    )
    school_store.save_school_information(source, [overview])

    class Generator:
        def summarize(self, _school_name, _facts):
            return {"sentences": [{"text": "該校設有市區校園。", "fact_ids": [overview.id]}]}

    summaries = SchoolSummaryService(school_store, generator=Generator())
    summaries.summarize(canonical, candidates[0].name, [overview])
    detail = SchoolDetailService(store, school_store, researcher=EmptyResearcher(),
                                 summary_service=summaries).get_detail(session_id, school_id)

    assert detail["detail_summary"]["sections"]["overview"]["text"] == "該校設有市區校園。"


def test_research_summarizes_saved_reference_facts_shown_in_detail(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    canonical = make_school_identity("France", candidates[0].name).identity_key
    assert canonical
    source = SchoolSource(
        source_id="housing-source", source_type="general_web", school_id=canonical,
        school_name=candidates[0].name, country="France", url="https://lille.example.edu/housing",
        title="Housing", content_hash="a" * 64, observed_at=date(2026, 11, 17),
    )
    housing = SchoolFact(
        id="housing-fact", school_id=canonical, field="housing",
        value="The housing office lists roommate options.",
        excerpt="The housing office lists roommate options.",
        source_id=source.source_id, source_type="general_web", source_title=source.title,
        source_url=source.url, content_hash=source.content_hash or "",
        observed_at=date(2026, 11, 17),
    )
    school_store.save_school_information(source, [housing])

    class Generator:
        def summarize_detail(self, _school_name, facts):
            assert [item.id for item in facts] == [housing.id]
            return {"sections": [{"field": "housing", "text": "來源提到住宿辦公室提供合租選項。", "fact_ids": [housing.id]}]}

    service = SchoolDetailService(store, school_store, researcher=EmptyResearcher(),
                                  summary_service=SchoolSummaryService(school_store, generator=Generator()))
    job = service.start_research(session_id, school_id)
    service.run_research(session_id, school_id, job["job_id"])
    detail = service.get_detail(session_id, school_id)

    assert detail["housing"][0]["status"] == "stale"
    assert detail["detail_summary"]["sections"]["housing"]["text"] == "來源提到住宿辦公室提供合租選項。"
    events = detail["research_progress"]["activity"]
    assert [event["stage"] for event in events] == ["prepare", "summary", "result"]
    assert events[1]["status"] == "complete"
    assert detail["research_progress"]["current_activity"] == events[-1]


def test_detail_uses_home_pdf_language_in_cited_chinese_program_explanation(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    language = "Minimum of B1 level of French, B2 and above recommended. Some units may require a higher level."
    session_id, candidates = seed_session(store, ["University of Lille"], language_text=language)
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])

    class Generator:
        def summarize_detail(self, _school_name, facts):
            program = next(item for item in facts if item.field == "programs")
            assert program.value.find(language) >= 0
            return {"sections": [{"field": "programs", "text": "交換方案的法語條件至少為 B1，建議達 B2；部分單位可能要求更高程度。",
                                  "fact_ids": [program.id]}]}

    service = SchoolDetailService(store, school_store, researcher=EmptyResearcher(),
                                  summary_service=SchoolSummaryService(school_store, generator=Generator()))
    job = service.start_research(session_id, school_id)
    service.run_research(session_id, school_id, job["job_id"])
    detail = service.get_detail(session_id, school_id)

    program_fact = next(item for item in detail["facts"] if item["field"] == "programs")
    assert program_fact["source_id"].startswith("home-row:")
    assert detail["detail_summary"]["sections"]["programs"]["fact_ids"] == [program_fact["id"]]


class EmptyResearcher:
    def __call__(self, _candidate: Candidate, _school_id: str) -> SchoolRankingFacts:
        return SchoolRankingFacts(gaps=["No additional school facts in this fixed fixture."])


def test_selection_and_research_quota_are_session_scoped_and_retries_are_free(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, [f"University {index}" for index in range(6)])
    keys = [school_identity_key(item) for item in candidates]
    selected = school_store.save_detail_selection(session_id, "selection-v1", 0, keys[:5])
    assert selected["school_ids"] == keys[:5]
    assert school_store.save_detail_selection(session_id, "selection-v1", 0, keys[:5])["revision"] == 1
    with pytest.raises(SchoolSelectionError):
        school_store.save_detail_selection(session_id, "selection-v1", 1, keys)
    jobs = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (key, "version-1", {"status": "queued"}) for key in keys[:5]
    ])
    assert len(jobs) == 5 and all(created for _job, created in jobs)
    retry = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (key, "version-1", {"status": "queued"}) for key in keys[:5]
    ])
    assert all(not created for _job, created in retry)
    with pytest.raises(SchoolSelectionError):
        school_store.save_detail_selection(session_id, "selection-v1", 1, [*keys[1:5], keys[5]])


def test_new_exploration_version_can_replace_old_shortlist_without_resetting_used_quota(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, [f"University {index}" for index in range(6)])
    keys = [school_identity_key(item) for item in candidates]
    school_store.save_detail_selection(session_id, "selection-v1", 0, keys[:2])
    school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (key, "version-1", {"status": "queued"}) for key in keys[:2]
    ])
    replaced = school_store.save_detail_selection(session_id, "selection-v2", 0, keys[1:5])
    assert replaced["selection_version"] == "selection-v2"
    assert replaced["revision"] == 1
    assert replaced["school_ids"] == keys[1:5]
    assert replaced["remaining_slots"] == 3
    with pytest.raises(SchoolSelectionError):
        school_store.save_detail_selection(session_id, "selection-v2", 1, keys[2:6])


def test_deep_research_uses_separate_topic_queries_and_retries_missing_topics(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["University of Lille"])

    class Search:
        def __init__(self):
            self.calls = []

        def search(self, query):
            self.calls.append(query)
            return []

    search = Search()
    researcher = DeepSchoolResearcher(
        school_store, introduction=lambda _candidate, _school: SchoolRankingFacts(),
        web_searcher=search, today=date(2026, 11, 17),
    )
    school_id = make_school_identity("France", candidates[0].name).identity_key
    assert school_id
    researcher(candidates[0], school_id)
    researcher(candidates[0], school_id)
    assert len(search.calls) == 14
    assert any("exchange university overview" in query for query in search.calls)
    assert any("student life clubs campus" in query for query in search.calls)
    assert any("course catalogue" in query for query in search.calls)
    assert any("accommodation" in query for query in search.calls)
    assert any("student support" in query for query in search.calls)


@pytest.mark.parametrize(("candidate_name", "english_name", "site_name"), [
    ("紐約州立大學奧斯威格分校 ( 自費 )", "State University of New York Oswego", "SUNY Oswego"),
    ("亞利桑那大學(自費)", "University of Arizona ( UA )", "University of Arizona"),
])
def test_deep_research_accepts_verified_official_short_name_and_parenthetical_alias(
    tmp_path, candidate_name, english_name, site_name,
):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["SUNY example"])
    candidate = candidates[0].model_copy(update={
        "name": candidate_name,
        "raw_cells": {"學校(英文)": english_name},
    })
    class Search:
        def __init__(self):
            self.queries = []

        def search(self, query):
            self.queries.append(query)
            return ([{"url": "https://school.example.edu/about", "title": site_name}]
                    if "overview" in query else [])
    class Reader:
        def read(self, url):
            return {"final_url": url, "title": site_name,
                    "text": f"{site_name} is a public university with an exchange program."}
    class Extractor:
        def extract_topic(self, text, _name, _source, field):
            return [{"field": "overview", "value": "public university",
                     "excerpt": f"{site_name} is a public university with an exchange program."}] if field == "overview" else []
    info = SchoolInformationService(school_store, extractor=Extractor(), page_reader=Reader(),
                                    today=date(2026, 11, 18))
    school_id = school_identity_key(candidate)
    search = Search()
    DeepSchoolResearcher(school_store, introduction=lambda *_args: SchoolRankingFacts(),
                         information_service=info, web_searcher=search, today=date(2026, 11, 18))(
        candidate, school_id)
    assert any(fact.field == "overview" and fact.status == "usable"
               for fact in info.get_intro_facts(school_id).facts)
    if site_name == "University of Arizona":
        assert all("( UA )" not in query for query in search.queries)


def test_deep_topic_does_not_claim_courses_from_an_overview_page(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["University of Lille"])
    class Search:
        def search(self, _query):
            return [{"url": "https://lille.example.edu/about", "title": "University of Lille"}]
    class Reader:
        def read(self, url):
            return {"final_url": url, "title": "University of Lille",
                    "text": "University of Lille is a research university."}
    class Extractor:
        def extract(self, _text, _name, _source):
            return [{"field": "overview", "value": "research university",
                     "excerpt": "University of Lille is a research university."}]
    info = SchoolInformationService(school_store, extractor=Extractor(), page_reader=Reader(),
                                    today=date(2026, 11, 17))
    outcomes = []
    school_id = school_identity_key(candidates[0])
    DeepSchoolResearcher(school_store, introduction=lambda *_args: SchoolRankingFacts(),
                         information_service=info, web_searcher=Search(), today=date(2026, 11, 17))(
        candidates[0], school_id, lambda field, status, data: outcomes.append((field, status, data)))
    assert any(field == "courses" and status == "missing" and data["usable_fact_ids"] == []
               for field, status, data in outcomes if data)


def test_deep_research_reports_actual_topic_search_review_and_reuse(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])

    class Search:
        calls = 0

        def search(self, _query):
            self.calls += 1
            return [{"url": "https://lille.example.edu/courses", "title": "University of Lille courses"}]

    search = Search()
    researcher = DeepSchoolResearcher(
        school_store, introduction=lambda *_args: SchoolRankingFacts(),
        web_searcher=search, today=date(2026, 11, 18),
    )
    events = []
    researcher(candidates[0], school_id, activity=lambda *event: events.append(event))
    assert ("topic:overview:search", "running", "正在搜尋學校介紹公開頁面。") in events
    assert any(stage == "topic:overview:review" and status == "running" for stage, status, _ in events)
    assert any(stage == "topic:overview:result" and "尚無可核對" in detail
               for stage, _status, detail in events)
    assert any(stage == "topic:overview:review" and "採用 0 個" in detail
               for stage, _status, detail in events)

    school_store.record_public_search_attempt(
        f"detail:4:{school_id}:courses", date(2026, 11, 18), pipeline_version=4,
    )
    events.clear()
    researcher(candidates[0], school_id, activity=lambda *event: events.append(event))
    assert ("topic:courses:search", "skipped", "重用今日已查找的課程資料，未重新搜尋。") in events
    assert not any(stage == "topic:courses:search" and status == "running" for stage, status, _ in events)


def test_deep_topic_accepts_official_pdf_with_exact_page_citation(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    class Search:
        def search(self, query):
            return [{"url": "https://lille.example.edu/courses.pdf", "title": "University of Lille course guide"}] if "course catalogue" in query else []
    class Pdf:
        def read(self, url, *, allowed_hosts):
            assert allowed_hosts == {"lille.example.edu"}
            return OfficialPdfDocument(url, "a" * 64, (OfficialPdfPage(1, "University of Lille course guide"),
                OfficialPdfPage(2, "University of Lille offers exchange courses in English.")))
    class Extractor:
        def extract(self, text, _name, _source):
            return [{"field": "courses", "value": "exchange courses in English",
                     "excerpt": "University of Lille offers exchange courses in English."}] if "offers exchange courses" in text else []
    info = SchoolInformationService(school_store, extractor=Extractor(), today=date(2026, 11, 17))
    outcomes = []
    DeepSchoolResearcher(school_store, introduction=lambda *_args: SchoolRankingFacts(),
                         information_service=info, web_searcher=Search(), pdf_reader=Pdf(),
                         today=date(2026, 11, 17))(
        candidates[0], school_id, lambda field, status, data: outcomes.append((field, status, data)))
    facts = [fact for fact in info.get_intro_facts(school_id).facts if fact.field == "courses"]
    assert len(facts) == 1 and facts[0].source_page == 2, info.get_intro_facts(school_id).gaps
    assert any(field == "courses" and status == "partial" and data["accepted_source_ids"]
               for field, status, data in outcomes if data)


def test_deep_topic_reports_pdf_read_failure_and_allows_retry(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    _session_id, candidates = seed_session(store, ["University of Lille"])
    class Search:
        def __init__(self):
            self.course_calls = 0
        def search(self, query):
            if "course catalogue" in query:
                self.course_calls += 1
                return [{"url": "https://lille.example.edu/courses.pdf", "title": "University of Lille course guide"}]
            return []
    class Pdf:
        def read(self, _url, *, allowed_hosts):
            assert allowed_hosts == {"lille.example.edu"}
            raise PageReadError("ocr_unavailable", "Scanned PDF could not be analyzed.")
    search = Search()
    outcomes = []
    researcher = DeepSchoolResearcher(school_store, introduction=lambda *_args: SchoolRankingFacts(),
                                      web_searcher=search, pdf_reader=Pdf(), today=date(2026, 11, 17))
    school_id = school_identity_key(candidates[0])
    researcher(candidates[0], school_id, lambda field, status, data: outcomes.append((field, status, data)))
    researcher(candidates[0], school_id)
    assert search.course_calls == 2
    assert any(field == "courses" and status == "failed" and "PDF" in data["gap_reason"]
               for field, status, data in outcomes if data)


def test_school_conversation_keeps_followups_and_school_boundaries(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon"])
    for candidate in candidates:
        save_fact(school_store, "France", candidate.name, "Student clubs are available.")
    detail = SchoolDetailService(store, school_store, researcher=EmptyResearcher())
    captured = []

    def answer(question, evidence):
        captured.append(question)
        return {"claims": [{"text": evidence[0]["excerpt"], "evidence_ids": [evidence[0]["evidence_id"]]}]}

    service = SchoolAnsweringService(store, detail, answer_generator=answer)
    lille, lyon = (school_identity_key(candidate) for candidate in candidates)
    school_store.save_detail_selection(session_id, "selection-v1", 0, [lille, lyon])
    first = service.message(session_id, lille, "學生生活有哪些？")
    second = service.message(session_id, lille, "還有嗎？")
    assert len(first["messages"]) == 2
    assert len(second["messages"]) == 2
    assert "上一題：學生生活有哪些？" in captured[1]
    assert len(service.history(session_id, lille)["messages"]) == 4
    assert service.history(session_id, lyon)["messages"] == []
    new_source = SchoolSource(
        source_id="new-lille-source", source_type="general_web",
        school_id=make_school_identity("France", candidates[0].name).identity_key,
        school_name=candidates[0].name, country="France",
        url="https://lille.example.edu/new", title="Updated Lille information",
        content_hash="c" * 64, observed_at=date(2026, 11, 17),
    )
    school_store.save_school_information(new_source, [SchoolFact(
        id="new-lille-fact", school_id=new_source.school_id, field="housing",
        value="Student housing is available.", excerpt="Student housing is available.",
        source_id=new_source.source_id, source_type="general_web", source_title=new_source.title,
        source_url=new_source.url, content_hash="c" * 64, observed_at=date(2026, 11, 17),
    )])
    assert service.history(session_id, lille)["messages"] == []


def test_linked_uploaded_school_pdf_is_scoped_to_one_school_and_cited_by_page(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon"])
    lille, lyon = (school_identity_key(item) for item in candidates)
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=300)
    font = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")}))
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 20 210 Td (University of Lille, France. Housing includes dormitories.) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    buffer = BytesIO()
    writer.write(buffer)
    document = store.add_document(session_id, "Lille factsheet.pdf", buffer.getvalue(), page_count=1)
    store.set_document_analysis(session_id, document["id"], "reviewed", [],
        extracted_text="University of Lille, France. Housing includes dormitories.",
        document_type="school_material")
    revision = next(item for item in store.get_documents(session_id) if item["id"] == document["id"])["review_revision"]
    store.save_school_document_links(session_id, document["id"], revision,
        [{"school_id": candidates[0].id, "first_page": 1, "last_page": 1}])
    detail = SchoolDetailService(store, school_store, researcher=EmptyResearcher())
    lille_detail = detail.get_detail(session_id, lille)
    lyon_detail = detail.get_detail(session_id, lyon)
    assert lille_detail["linked_materials"][0]["page_number"] == 1
    assert any(item["source_id"].startswith("uploaded-school:") for item in lille_detail["sources"])
    assert lyon_detail["linked_materials"] == []
    scoped = SchoolAnsweringService(store, detail).retrieval_service
    assert any(item["page"] == 1 and item["kind"] == "school_pdf" for item in scoped.retrieve(session_id, "housing", lille))
    assert not any(item["kind"] == "school_pdf" for item in scoped.retrieve(session_id, "housing", lyon))
    class Embeddings:
        model_version = "fixed-embedding-v1"
        def __init__(self):
            self.calls = []
        def embed(self, texts):
            self.calls.extend(texts)
            return [[1.0 if "housing" in text.casefold() else 0.1, 1.0] for text in texts]
    embeddings = Embeddings()
    vector_scoped = SchoolAnsweringService(store, detail,
        section_retrieval=RetrievalService(store, embeddings=embeddings)).retrieval_service
    assert any(item["kind"] == "school_pdf" for item in vector_scoped.retrieve(session_id, "housing", lille))
    assert store.get_private_document_sections(session_id, "school_material", candidates[0].id, embeddings.model_version)
    assert not any(item["kind"] == "school_pdf" for item in vector_scoped.retrieve(session_id, "housing", lyon))
    assert len(embeddings.calls) >= 2
    next_revision = next(item for item in store.get_documents(session_id)
                         if item["id"] == document["id"])["review_revision"]
    store.save_school_document_links(session_id, document["id"], next_revision, [])
    assert RetrievalService(store, embeddings=embeddings).retrieve_private_document_sections(
        session_id, "housing", "school_material", candidates[0].id) == []


def test_session_deletion_cascades_shortlist_and_school_messages(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    school_store.append_detail_exchange(session_id, school_id, "facts-v1", "住宿？",
                                        {"answer": "證據不足", "citations": [], "insufficient_evidence": True})
    store.delete_session(session_id)
    assert school_store.get_detail_selection(session_id) is None
    assert school_store.list_detail_messages(session_id, school_id, "facts-v1") == []


def test_shortlist_batch_and_school_messages_api(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon"])
    exploration = ExplorationService(store, school_store, researcher=EmptyResearcher())
    exploration.start(session_id)
    version = school_store.latest_exploration_job(session_id)["selection_version"]
    lille, lyon = (school_identity_key(candidate) for candidate in candidates)
    detail_service = SchoolDetailService(store, school_store, researcher=EmptyResearcher())
    previous = {name: getattr(api_main.app.state, name, None) for name in
                ("store", "school_store", "exploration_service", "school_detail_service")}
    api_main.app.state.store = store
    api_main.app.state.school_store = school_store
    api_main.app.state.exploration_service = exploration
    api_main.app.state.school_detail_service = detail_service
    try:
        with TestClient(api_main.app) as client:
            selected = client.put(f"/api/sessions/{session_id}/exploration/selection", json={
                "selection_version": version, "expected_revision": 0, "school_ids": [lille]
            })
            assert selected.status_code == 200
            assert selected.json()["school_ids"] == [lille]
            assert client.get(f"/api/sessions/{session_id}/exploration/selection").json()["revision"] == 1
            batch = client.post(f"/api/sessions/{session_id}/exploration/research-batch", json={
                "selection_version": version
            })
            assert batch.status_code == 202
            assert batch.json()["max_concurrency"] == 2
            assert len(batch.json()["jobs"]) == 1
            message = client.post(f"/api/sessions/{session_id}/exploration/schools/{lille}/messages", json={
                "question": "住宿有哪些選擇？"
            })
            assert message.status_code == 200
            assert message.json()["messages"][1]["insufficient_evidence"] is True
            history = client.get(f"/api/sessions/{session_id}/exploration/schools/{lille}/messages")
            assert len(history.json()["messages"]) == 2
            assert client.get(f"/api/sessions/{session_id}/exploration/schools/{lyon}/messages").status_code == 404
    finally:
        for name, value in previous.items():
            if value is None and hasattr(api_main.app.state, name):
                delattr(api_main.app.state, name)
            elif value is not None:
                setattr(api_main.app.state, name, value)


def test_unselected_school_detail_returns_not_found(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    service = SchoolDetailService(store, school_store)

    with pytest.raises(SchoolDetailError) as error:
        service.get_detail(session_id, school_identity_key(candidates[0]) + "-other")

    assert error.value.status_code == 404


def test_detail_exposes_missing_home_rules_reason_separately_from_host_status(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    store.save_document_review(
        session_id, candidates[0].document_id,
        [candidate.model_dump(mode="json") for candidate in candidates], [], [],
    )

    detail = SchoolDetailService(store, school_store).get_detail(
        session_id, school_identity_key(candidates[0])
    )

    assert "home_rules_missing" in detail["programs"][0]["home_issues"]
    assert detail["host_status"]["status"] == "not_checked"


def test_detail_exposes_verified_city_and_current_city_monthly_range(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_key = make_school_identity("France", candidates[0].name).identity_key
    city_key = city_identity_key("France", "Lille")
    school_source = SchoolSource(
        source_id="school-location", source_type="general_web", school_id=school_key,
        school_name=candidates[0].name, country="France", url="https://school.example.fr/about",
        title="Campus", content_hash="a" * 64, document_year="2026",
    )
    location = SchoolFact(
        id="location", school_id=school_key, field="campus_city", value="Lille",
        excerpt="University of Lille has a campus in Lille.", source_id=school_source.source_id,
        source_type="general_web", source_title="Campus", source_url=school_source.url,
        content_hash="a" * 64, document_year="2026",
    )
    city_source = SchoolSource(
        source_id="lille-budget", source_type="city_web", school_id=city_key,
        school_name="Lille", city_name="Lille", country="France",
        url="https://students.example.fr/lille", title="Lille student budget",
        content_hash="b" * 64, document_year="2026",
    )
    city_cost = SchoolFact(
        id="city-cost", school_id=city_key, field="living_cost",
        value="TWD 25,000–30,000 per month",
        excerpt="Total student living expenses are TWD 25,000–30,000 per month in Lille.",
        source_id=city_source.source_id, source_type="city_web", source_title=city_source.title,
        source_url=city_source.url, content_hash="b" * 64, document_year="2026",
    )
    school_store.save_school_information(school_source, [location])
    school_store.save_school_information(city_source, [city_cost])

    detail = SchoolDetailService(store, school_store).get_detail(session_id, school_identity_key(candidates[0]))

    assert detail["city"] == "Lille"
    assert detail["living_cost"][0]["monthly_range"]["lower_twd"] == "25000.00"
    assert detail["living_cost"][0]["monthly_range"]["upper_twd"] == "30000.00"
    assert detail["living_cost"][0]["source_type"] == "city_web"


def test_detail_cost_summary_excludes_undated_total_from_comparison(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["Budget School"])
    school_key = school_identity_key(candidates[0])
    fact_key = make_school_identity("France", "Budget School").identity_key
    excerpt = "Monthly student budget including housing. Housing SEK 6,000; Total: SEK 12,150."
    source = SchoolSource(
        source_id="budget", source_type="general_web", school_id=fact_key,
        school_name="Budget School", country="France", url="https://school.example.edu/budget",
        title="Student budget", content_hash="a" * 64,
    )
    school_store.save_school_information(source, [SchoolFact(
        id="undated-budget", school_id=fact_key, field="living_cost", value=excerpt,
        excerpt=excerpt, source_id="budget", source_type="general_web",
        source_title="Student budget", source_url=source.url, content_hash="a" * 64,
        status="stale",
    )])
    detail = SchoolDetailService(store, school_store).get_detail(session_id, school_key)
    assert detail["school_cost"]["monthly_budget"]["status"] == "reference"
    assert "年份" in detail["school_cost"]["comparison_reason"]


def test_similar_school_name_details_are_isolated_to_exact_selected_identity(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lille Nord"])
    save_fact(school_store, "France", "University of Lille", "University of Lille offers a robotics club.")
    save_fact(school_store, "France", "University of Lille Nord", "University of Lille Nord offers an alpine club.")
    service = SchoolDetailService(store, school_store)

    detail = service.get_detail(session_id, school_identity_key(candidates[0]))

    assert [program["candidate_id"] for program in detail["programs"]] == [candidates[0].id]
    assert "robotics club" in str(detail["facts"])
    assert "alpine club" not in str(detail["facts"])


def test_school_question_citations_are_limited_to_the_requested_identity(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lille Nord"])
    save_fact(school_store, "France", "University of Lille", "University of Lille offers a robotics club.")
    save_fact(school_store, "France", "University of Lille Nord", "University of Lille Nord offers an alpine club.")
    detail_service = SchoolDetailService(store, school_store)

    answer = SchoolAnsweringService(
        store,
        detail_service,
        answer_generator=lambda _question, evidence: {
            "claims": [{
                "text": "里爾大學有機器人社團。",
                "evidence_ids": [evidence[0]["evidence_id"]],
            }]
        },
    ).answer(session_id, school_identity_key(candidates[0]), "學生有什麼社團？")

    assert answer["insufficient_evidence"] is False
    assert "機器人社團" in answer["answer"]
    assert "alpine club" not in str(answer["citations"])


def test_school_answer_without_relevant_data_returns_evidence_insufficient(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    detail_service = SchoolDetailService(store, school_store)

    answer = SchoolAnsweringService(store, detail_service).answer(
        session_id,
        school_identity_key(candidates[0]),
        "有什麼住宿選擇？",
    )

    assert answer["insufficient_evidence"] is True
    assert answer["answer"].startswith("證據不足")


def test_school_answer_searches_only_selected_school_after_saved_evidence_is_insufficient(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon"])
    lille = school_identity_key(candidates[0])
    lyon = school_identity_key(candidates[1])
    canonical_lille = make_school_identity("France", candidates[0].name).identity_key
    school_store.save_detail_selection(session_id, "selection-v1", 0, [lille, lyon])
    searches = []

    class Search:
        def search(self, query):
            searches.append(query)
            return [{"url": "https://lille.example.edu/housing", "title": "Lille housing"}]

    class Translator:
        def translate(self, text, *, source, target):
            assert (source, target) == ("zh-Hant", "en")
            assert "住宿" in text
            return "exchange student housing"

    class Information:
        def extract_school_facts(self, school_id, source, *, expected_field):
            assert school_id == canonical_lille and source.school_id == canonical_lille
            assert expected_field == "housing"
            fact = SchoolFact(id="new-housing", school_id=canonical_lille, field="housing",
                value="Student housing is available.", excerpt="Student housing is available.",
                source_id=source.source_id, source_type="general_web", source_title=source.title,
                source_url=source.url, content_hash="c" * 64)
            school_store.save_school_information(source.model_copy(update={"content_hash": "c" * 64}), [fact])
            return [fact]

    service = SchoolAnsweringService(store, SchoolDetailService(store, school_store),
        web_searcher=Search(), information_service=Information(), translator=Translator(),
        answer_generator=lambda _question, evidence: {"claims": [{
            "text": "這所學校提供學生住宿。", "evidence_ids": [evidence[0]["evidence_id"]],
        }]})
    result = service.message(session_id, lille, "住宿有哪些？")

    assert len(searches) == 1
    assert service.retrieval_service.retrieve(session_id, "住宿有哪些？", lille)
    assert result["messages"][-1]["insufficient_evidence"] is False
    assert result["messages"][-1]["citations"][0]["url"] == "https://lille.example.edu/housing"
    assert len(searches) == 1
    assert '"University of Lille" France' in searches[0]
    assert "exchange student housing" in searches[0]
    assert "Lyon" not in searches[0]
    assert service._english_question("exchange student housing") == "exchange student housing"
    assert school_store.list_school_information_facts(make_school_identity("France", candidates[1].name).identity_key) == []


def test_school_answer_rejects_a_claim_not_supported_by_its_citation(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    save_fact(school_store, "France", "University of Lille", "University of Lille offers a robotics club.")
    detail_service = SchoolDetailService(store, school_store)

    answer = SchoolAnsweringService(
        store,
        detail_service,
        answer_generator=lambda _question, evidence: {
            "claims": [{
                "text": "Housing is free for exchange students.",
                "evidence_ids": [evidence[0]["evidence_id"]],
            }]
        },
    ).answer(session_id, school_identity_key(candidates[0]), "學生有什麼社團？")

    assert answer["insufficient_evidence"] is True
    assert answer["citations"] == []


def test_verified_host_mismatch_is_a_separate_warning_and_keeps_original_rank(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    url = "https://exchange.example.edu/eligibility"
    provisional_hash = "a" * 64
    host_rule = _host_rule(url, provisional_hash)
    session_id, candidates = seed_session(
        store,
        ["University of Lille"],
        host_requirement=host_rule,
    )
    text = "Applicants must be majoring in Electrical Engineering."
    page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host:lille",
            school_name="University of Lille",
            canonical_url=url,
            topic_class="condition",
            fetched_at=datetime.now(UTC),
            public_text=text,
            embedding_version="test",
        )
    )
    updated_candidate = candidates[0].model_copy(
        update={
            "requirements": [
                _host_rule(url, page["content_hash"]),
            ]
        }
    )
    store.save_document_review(
        session_id,
        candidates[0].document_id,
        [updated_candidate.model_dump(mode="json")],
        [_home_rule().model_dump(mode="json")],
        [],
    )
    store.confirm_candidate_source(session_id, updated_candidate.id, page["id"])
    exploration = ExplorationService(store, school_store, researcher=EmptyResearcher())
    started = exploration.start(session_id)
    exploration.run_job(session_id, started["job_id"])
    before = exploration.get_ranking(session_id)
    detail = SchoolDetailService(store, school_store).get_detail(
        session_id,
        school_identity_key(updated_candidate),
    )
    after = exploration.get_ranking(session_id)

    assert detail["host_status"]["status"] == "restriction_mismatch"
    assert detail["host_status"]["sources"]
    assert after["all"][0]["rank"] == before["all"][0]["rank"] is None
    assert after["all"][0]["host_status"]["status"] == "restriction_mismatch"
    assert detail["host_status"]["label"] != "可申請"


def test_approved_general_page_does_not_prove_host_ineligibility(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    url = "https://exchange.example.edu/student-life"
    session_id, candidates = seed_session(
        store,
        ["University of Lille"],
        host_requirement=_host_rule(url, "b" * 64),
    )
    page = store.save_shared_official_page(
        SharedOfficialPage(
            school_id="host:lille",
            school_name="University of Lille",
            canonical_url=url,
            topic_class="general",
            fetched_at=datetime.now(UTC),
            public_text="The school has a vibrant student life.",
            embedding_version="test",
        )
    )
    store.confirm_candidate_source(session_id, candidates[0].id, page["id"])

    detail = SchoolDetailService(store, school_store).get_detail(
        session_id,
        school_identity_key(candidates[0]),
    )

    assert detail["host_status"]["status"] == "not_checked"
    assert detail["host_status"]["status"] != "restriction_mismatch"


def test_detail_research_is_idempotent_and_exposes_partial_progress(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])

    class CountingResearcher:
        def __init__(self):
            self.calls = 0

        def __call__(self, _candidate, _school_id):
            self.calls += 1
            return SchoolRankingFacts(gaps=["No new facts were found."])

    researcher = CountingResearcher()
    service = SchoolDetailService(store, school_store, researcher=researcher)
    school_id = school_identity_key(candidates[0])
    first = service.start_research(session_id, school_id)
    second = service.start_research(session_id, school_id)
    result = service.run_research(session_id, school_id, first["job_id"])
    repeated = service.run_research(session_id, school_id, first["job_id"])
    detail = service.get_detail(session_id, school_id)

    assert first["job_id"] == second["job_id"] == repeated["job_id"]
    assert second["reused"] is True
    assert result["status"] == "partial"
    assert detail["research_progress"]["processed_schools"] == 1
    assert researcher.calls == 1


def test_step_four_completion_does_not_mark_unstarted_detail_research_complete(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.create_exploration_job(session_id, "step-four-version", {
        "status": "complete", "phase": "complete", "processed_schools": 1,
        "total_schools": 1, "outcomes": [{"school_id": school_id, "status": "complete"}],
    })

    progress = SchoolDetailService(store, school_store).get_detail(session_id, school_id)["research_progress"]

    assert progress["status"] == "not_started"
    assert progress.get("job_id") is None


def test_detail_progress_exposes_saved_topic_outcomes(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    service = SchoolDetailService(store, school_store)
    job = service.start_research(session_id, school_id)
    school_store.update_detail_research_job(session_id, school_id, job["job_id"], {
        "status": "running", "phase": "courses", "topic_status": "usable",
        "topic_outcomes": {"courses": {
            "field": "courses", "status": "usable", "accepted_source_ids": ["course-source"],
            "usable_fact_ids": ["course-fact"], "gap_reason": None,
            "updated_at": "2026-11-18T00:00:00Z",
        }},
    })

    progress = service.get_detail(session_id, school_id)["research_progress"]

    assert progress["status"] == "running"
    assert progress["topic_outcomes"]["courses"]["accepted_source_ids"] == ["course-source"]


def test_failed_detail_job_retries_without_restarting_complete_school(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon"])
    school_ids = [school_identity_key(candidate) for candidate in candidates]
    school_store.save_detail_selection(session_id, "selection-v1", 0, school_ids)
    jobs = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, "detail-v1", {"status": "queued", "phase": "queued", "gaps": []})
        for school_id in school_ids
    ])
    school_store.update_detail_research_job(session_id, school_ids[0], jobs[0][0]["job_id"], {
        "status": "complete", "phase": "complete",
        "activity": [{"stage": "result", "status": "complete", "detail": "第一校已完成"}],
    })
    school_store.update_detail_research_job(session_id, school_ids[1], jobs[1][0]["job_id"], {
        "status": "failed", "phase": "complete", "gaps": ["previous error"],
        "topic_outcomes": {"courses": {"status": "failed"}},
        "activity": [{"stage": "search", "status": "failed", "detail": "舊失敗"}],
        "current_activity": {"stage": "search", "status": "failed", "detail": "舊失敗"},
    })

    retried = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, "detail-v1", {"status": "queued", "phase": "queued", "gaps": []})
        for school_id in school_ids
    ])

    assert retried[0][0]["job_id"] == jobs[0][0]["job_id"]
    assert retried[0][0]["status"] == "complete" and retried[0][1] is False
    assert retried[0][0]["activity"][0]["detail"] == "第一校已完成"
    assert retried[1][0]["job_id"] == jobs[1][0]["job_id"]
    assert retried[1][0]["status"] == "queued" and retried[1][1] is True
    assert retried[1][0]["gaps"] == []
    assert retried[1][0].get("topic_outcomes") == {}
    assert retried[1][0].get("activity") == []
    assert retried[1][0].get("current_activity") is None


def test_unhandled_research_error_marks_school_failed_instead_of_partial(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])

    class FailingResearcher:
        def __call__(self, _candidate, _school_id):
            raise RuntimeError("search unavailable")

    service = SchoolDetailService(store, school_store, researcher=FailingResearcher())
    job = service.start_research(session_id, school_id)

    result = service.run_research(session_id, school_id, job["job_id"])

    assert result["status"] == "failed"
    assert service.get_detail(session_id, school_id)["research_progress"]["status"] == "failed"
    assert result["activity"][-1]["status"] == "failed"
    assert result["activity"][-1]["stage"] == "result"
    assert service.get_detail(session_id, school_id)["research_progress"]["current_activity"]["stage"] == "result"


def test_failed_chinese_summary_is_reported_as_a_research_gap(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])

    class Researcher:
        def __call__(self, _candidate, _school_id):
            return SchoolRankingFacts()

    class Summary:
        def summarize_detail(self, *_args):
            return SchoolSummaryResult(status="failed", fingerprint="failed")

    service = SchoolDetailService(store, school_store, researcher=Researcher(), summary_service=Summary())
    job = service.start_research(session_id, school_id)
    result = service.run_research(session_id, school_id, job["job_id"])
    assert result["status"] == "partial"
    assert any("中文摘要" in gap for gap in result["gaps"])
    assert any(event["stage"] == "summary" and event["status"] == "failed"
               for event in result["activity"])


def test_post_claim_school_change_marks_detail_job_stale(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    service = SchoolDetailService(store, school_store)
    job = service.start_research(session_id, school_id)
    original = service._selected_school
    calls = 0

    def changed_selection(*args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise SchoolDetailError("school is not selected in this session", 404)
        return original(*args)

    monkeypatch.setattr(service, "_selected_school", changed_selection)
    result = service.run_research(session_id, school_id, job["job_id"])

    assert result["status"] == "stale"
    assert school_store.get_detail_research_job(session_id, school_id, job["job_id"])["status"] == "stale"


def test_unexpected_research_exception_does_not_leave_detail_job_running(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])

    class FailingResearcher:
        def __call__(self, _candidate, _school_id):
            raise KeyError("unexpected research shape")

    service = SchoolDetailService(store, school_store, researcher=FailingResearcher())
    job = service.start_research(session_id, school_id)
    result = service.run_research(session_id, school_id, job["job_id"])

    assert result["status"] == "failed"
    assert school_store.get_detail_research_job(session_id, school_id, job["job_id"])["status"] == "failed"


def test_version_change_during_research_marks_detail_job_stale(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    service = SchoolDetailService(store, school_store, researcher=lambda *_args: SchoolRankingFacts())
    job = service.start_research(session_id, school_id)
    original = service._version_key
    calls = 0

    def changing_version(*args):
        nonlocal calls
        calls += 1
        return original(*args) if calls < 3 else "changed-version"

    monkeypatch.setattr(service, "_version_key", changing_version)
    result = service.run_research(session_id, school_id, job["job_id"])

    assert result["status"] == "stale"
    assert school_store.get_detail_research_job(session_id, school_id, job["job_id"])["status"] == "stale"


def test_detail_progress_uses_current_version_when_an_older_version_is_restored(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    service = SchoolDetailService(store, school_store)
    first = service.start_research(session_id, school_id)
    school_store.update_detail_research_job(session_id, school_id, first["job_id"], {"status": "complete"})

    monkeypatch.setattr("exangent.services.school_detail.DETAIL_SUMMARY_VERSION", 999)
    second = service.start_research(session_id, school_id)
    school_store.update_detail_research_job(session_id, school_id, second["job_id"], {"status": "complete"})
    monkeypatch.undo()

    progress = service.get_detail(session_id, school_id)["research_progress"]

    assert progress["job_id"] == first["job_id"]
    assert progress["status"] == "complete"


def test_batch_requeues_stale_job_for_the_same_version(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    first = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, "detail-v1", {"status": "queued", "phase": "queued", "gaps": []}),
    ])[0][0]
    school_store.update_detail_research_job(session_id, school_id, first["job_id"], {"status": "stale"})

    retried, created = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, "detail-v1", {"status": "queued", "phase": "queued", "gaps": []}),
    ])[0]

    assert retried["job_id"] == first["job_id"]
    assert retried["status"] == "queued"
    assert created is True


def test_legacy_partial_exception_is_treated_as_failed_and_retried(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    service = SchoolDetailService(store, school_store)
    version_key = service._version_key(session_id, school_id, candidates)
    job = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, version_key, {"status": "queued", "phase": "queued", "gaps": []}),
    ])[0][0]
    school_store.update_detail_research_job(session_id, school_id, job["job_id"], {
        "status": "partial", "phase": "complete", "gaps": ["深入研究失敗：RuntimeError。"],
    })

    progress = service.get_detail(session_id, school_id)["research_progress"]
    retried, created = school_store.create_detail_research_jobs_batch(session_id, "selection-v1", [
        (school_id, version_key, {"status": "queued", "phase": "queued", "gaps": []}),
    ])[0]

    assert progress["status"] == "failed"
    assert retried["status"] == "queued" and created is True


def test_comparison_uses_only_started_shortlist_and_tracks_evidence_version(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille", "University of Lyon", "University of Nice"])
    keys = [school_identity_key(item) for item in candidates]
    school_store.save_detail_selection(session_id, "selection-v1", 0, keys)
    for key in keys[:2]:
        school_store.create_detail_research_job(session_id, key, "version-v1", {"status": "queued"})
    save_fact(school_store, "France", candidates[0].name, "Student clubs are available.")
    service = SchoolDetailService(store, school_store, researcher=EmptyResearcher())
    before = service.get_comparison(session_id)
    assert before["selection_version"] == "selection-v1"
    assert [row["school_id"] for row in before["schools"]] == keys[:2]
    assert before["schools"][0]["topics"]["courses"]["status"] == "missing"
    assert before["schools"][0]["topics"]["programs"]["source_ids"]
    assert before["schools"][0]["home_status"] in {"pass", "unknown"}
    original_version = before["schools"][0]["data_version"]
    source = SchoolSource(source_id="new-course", source_type="general_web",
        school_id=make_school_identity("France", candidates[0].name).identity_key,
        school_name=candidates[0].name, country="France", title="Course guide",
        url="https://lille.example.edu/courses", content_hash="d" * 64,
        observed_at=date(2026, 11, 17), document_year="2026")
    school_store.save_school_information(source, [SchoolFact(
        id="course-fact", school_id=source.school_id, field="courses", value="English courses",
        excerpt="English courses", source_id=source.source_id, source_type="general_web",
        source_title=source.title, source_url=source.url, content_hash="d" * 64,
        observed_at=date(2026, 11, 17), document_year="2026")])
    after = service.get_comparison(session_id)
    assert after["schools"][0]["topics"]["courses"]["status"] == "available"
    assert after["schools"][0]["topics"]["courses"]["source_ids"] == ["new-course"]
    assert after["schools"][0]["topics"]["courses"]["summary"] is None
    assert after["schools"][0]["data_version"] != original_version
    assert after["schools"][1]["data_version"] == before["schools"][1]["data_version"]


def test_comparison_keeps_long_fact_backed_topic_summary(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    school_store.create_detail_research_job(session_id, school_id, "version-v1", {"status": "queued"})
    identity = make_school_identity("France", candidates[0].name)
    summary_text = "該校提供工程、設計、商業與資訊科技課程，並提供跨領域課程供交換學生依學習計畫選修。" * 5
    assert 180 < len(summary_text) <= 240
    source = SchoolSource(
        source_id="long-course-summary", source_type="general_web", school_id=identity.identity_key,
        school_name=candidates[0].name, country="France", title="Course guide",
        url="https://lille.example.edu/courses", content_hash="e" * 64,
        observed_at=date(2026, 11, 17), document_year="2026",
    )
    course_fact = SchoolFact(
        id="long-course-fact", school_id=identity.identity_key, field="courses",
        value=summary_text, excerpt=summary_text, source_id=source.source_id,
        source_type="general_web", source_title=source.title, source_url=source.url,
        content_hash=source.content_hash or "", observed_at=date(2026, 11, 17), document_year="2026",
    )
    school_store.save_school_information(source, [course_fact])

    class Generator:
        def summarize_detail(self, _school_name, facts):
            return {"sections": [{"field": "courses", "text": summary_text,
                                  "fact_ids": [next(item.id for item in facts if item.field == "courses")]}]}

    summary_service = SchoolSummaryService(school_store, generator=Generator())
    summary_service.summarize_detail(school_id, candidates[0].name, [course_fact])
    comparison = SchoolDetailService(
        store, school_store, researcher=EmptyResearcher(), summary_service=summary_service,
    ).get_comparison(session_id)

    assert comparison["schools"][0]["topics"]["courses"]["summary"] == summary_text


def test_detail_research_version_changes_with_search_or_summary_pipeline(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    service = SchoolDetailService(store, school_store)
    school_id = school_identity_key(candidates[0])
    original = service._version_key(session_id, school_id, candidates)

    monkeypatch.setattr("exangent.services.school_detail.RESEARCH_PIPELINE_VERSION", 999)
    assert service._version_key(session_id, school_id, candidates) != original
    monkeypatch.setattr("exangent.services.school_detail.RESEARCH_PIPELINE_VERSION", 6)
    monkeypatch.setattr("exangent.services.school_detail.DETAIL_SUMMARY_VERSION", 999)
    assert service._version_key(session_id, school_id, candidates) != original


def test_school_detail_api_enforces_selected_school_scope(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    school_id = school_identity_key(candidates[0])
    school_store.save_detail_selection(session_id, "selection-v1", 0, [school_id])
    school_store.create_detail_research_job(session_id, school_id, "version-v1", {"status": "queued"})
    sentinel = object()
    previous_store = getattr(api_main.app.state, "store", sentinel)
    previous_school_store = getattr(api_main.app.state, "school_store", sentinel)
    previous_exploration = getattr(api_main.app.state, "exploration_service", sentinel)
    previous_detail = getattr(api_main.app.state, "school_detail_service", sentinel)
    api_main.app.state.store = store
    api_main.app.state.school_store = school_store
    api_main.app.state.exploration_service = ExplorationService(
        store, school_store, researcher=EmptyResearcher()
    )
    try:
        with TestClient(api_main.app) as client:
            valid = client.get(
                f"/api/sessions/{session_id}/exploration/schools/{school_identity_key(candidates[0])}"
            )
            invalid = client.get(
                f"/api/sessions/{session_id}/exploration/schools/{school_identity_key(candidates[0])}-other"
            )
            research = client.post(
                f"/api/sessions/{session_id}/exploration/schools/{school_identity_key(candidates[0])}/research"
            )
            question = client.post(
                f"/api/sessions/{session_id}/exploration/schools/{school_identity_key(candidates[0])}/questions",
                json={"question": "住宿有哪些選擇？"},
            )
            comparison = client.get(f"/api/sessions/{session_id}/exploration/comparison")
        assert valid.status_code == 200
        assert invalid.status_code == 404
        assert research.status_code == 202
        assert question.status_code == 200
        assert comparison.status_code == 200
        assert comparison.json()["schools"][0]["school_id"] == school_id
        assert question.json()["insufficient_evidence"] is True
    finally:
        if previous_store is sentinel:
            if hasattr(api_main.app.state, "store"):
                delattr(api_main.app.state, "store")
        else:
            api_main.app.state.store = previous_store
        if previous_school_store is sentinel:
            if hasattr(api_main.app.state, "school_store"):
                delattr(api_main.app.state, "school_store")
        else:
            api_main.app.state.school_store = previous_school_store
        if previous_exploration is sentinel:
            if hasattr(api_main.app.state, "exploration_service"):
                delattr(api_main.app.state, "exploration_service")
        else:
            api_main.app.state.exploration_service = previous_exploration
        if previous_detail is sentinel:
            if hasattr(api_main.app.state, "school_detail_service"):
                delattr(api_main.app.state, "school_detail_service")
        else:
            api_main.app.state.school_detail_service = previous_detail
