"""Preference-driven research contracts and independent evidence tests."""

from exangent.domain.exploration_ranking import build_ranking_snapshot
from exangent.domain.models import Candidate, HomeScreeningResult, PreferenceFactor
from exangent.domain.ranking import confirmed_preference_factors


def test_open_preference_survives_confirmation_and_ranking_snapshot():
    factor = PreferenceFactor(key="other", value="需要安靜的讀書空間", confirmed=True)
    selected = confirmed_preference_factors([factor])
    assert selected == [factor]
    item = Candidate(
        id="one", name="Example University", country="France", program="Exchange",
        document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True,
    )
    snapshot = build_ranking_snapshot(
        [{"candidate": item.model_dump(mode="json"), "result": HomeScreeningResult(status="met").model_dump(mode="json")}],
        {}, [factor], {}, "selection-v1",
    )
    assert snapshot.preferences[0].value == "需要安靜的讀書空間"


def test_planner_uses_confirmed_original_text_and_public_school_fields_only():
    from exangent.services.preference_research import PreferenceResearchPlanner
    calls = []

    class Adapter:
        def plan(self, payload):
            calls.append(payload)
            return {"intents": [{
                "preference_id": payload["preferences"][0]["id"],
                "text": "生活費用不要太高", "topic": "已選學校城市相對物價",
                "scope": "city", "metric": "monthly_student_budget", "direction": "lower",
                "query_templates": ["{city} {country} student monthly living budget"],
            }]}

    planner = PreferenceResearchPlanner(adapter=Adapter())
    intents = planner.plan(
        [PreferenceFactor(key="lifestyle", value="生活費用不要太高", confirmed=True),
         PreferenceFactor(key="transport", value="未確認偏好", confirmed=False)],
        [{"name": "Example University", "country": "France", "city": "Lyon", "campus": "Main",
          "gpa": "3.9", "passport": "private"}],
    )
    assert len(intents) == 1
    assert intents[0].metric == "monthly_student_budget"
    assert calls[0]["preferences"][0]["text"] == "生活費用不要太高"
    assert calls[0]["schools"] == [{"name": "Example University", "country": "France", "city": "Lyon", "campus": "Main"}]


def test_planner_replaces_unavailable_city_index_with_school_budget_search():
    from exangent.services.preference_research import PreferenceResearchPlanner

    class Adapter:
        def plan(self, payload):
            return {"intents": [{
                "preference_id": payload["preferences"][0]["id"],
                "text": "生活費不要太高", "topic": "相對城市物價",
                "scope": "city", "metric": "city_price_index", "direction": "lower",
                "query_templates": ["{city} city cost of living index for students"],
            }]}

    intent = PreferenceResearchPlanner(adapter=Adapter()).plan(
        [PreferenceFactor(key="lifestyle", value="生活費不要太高", confirmed=True)],
        [{"name": "Example University", "country": "France", "city": ""}],
    )[0]

    assert intent.metric == "monthly_student_budget"
    assert intent.scope == "school"
    assert intent.unresolved_reason is None
    assert intent.query_templates == ["{school} {country} student monthly living cost rent housing"]


def test_planner_rejects_queries_outside_selected_scope():
    from exangent.services.preference_research import PreferenceResearchPlanner
    class Adapter:
        def plan(self, payload):
            return {"intents": [{
                "preference_id": payload["preferences"][0]["id"],
                "text": "離機場近", "topic": "校區到機場交通", "scope": "campus",
                "metric": "transit_minutes", "direction": "lower",
                "query_templates": ["https://private.example/person", "{other_school} airport time"],
            }]}

    planner = PreferenceResearchPlanner(adapter=Adapter())
    intents = planner.plan([PreferenceFactor(key="transport", value="離機場近", confirmed=True)],
                           [{"name": "Example University", "country": "France"}])
    assert intents[0].query_templates == []
    assert intents[0].unresolved_reason


def test_planner_keeps_unplanned_confirmed_preference_as_unresolved():
    from exangent.services.preference_research import PreferenceResearchPlanner

    class Adapter:
        def plan(self, _payload):
            return {"intents": []}

    intents = PreferenceResearchPlanner(adapter=Adapter()).plan(
        [PreferenceFactor(key="other", value="需要安靜的讀書空間", confirmed=True)],
        [{"name": "Example University", "country": "France"}],
    )
    assert len(intents) == 1
    assert intents[0].metric == "unknown"
    assert intents[0].unresolved_reason


def test_planner_rejects_format_width_private_query_and_unquoted_target():
    from exangent.services.preference_research import PreferenceResearchPlanner

    class Adapter:
        def plan(self, payload):
            return {"intents": [{
                "preference_id": payload["preferences"][0]["id"], "text": "離機場近",
                "topic": "機場路線", "scope": "campus", "metric": "transit_minutes",
                "direction": "lower", "requested_airport": "Paris Airport",
                "query_templates": ["{school:>1000000000} airport", "{school} GPA 4.0 airport"],
            }]}

    intents = PreferenceResearchPlanner(adapter=Adapter()).plan(
        [PreferenceFactor(key="transport", value="離機場近", confirmed=True)],
        [{"name": "Example University", "country": "France"}],
    )
    assert intents[0].query_templates == []
    assert intents[0].unresolved_reason


def test_planner_redacts_private_exam_value_before_llm():
    from exangent.services.preference_research import PreferenceResearchPlanner

    seen = []

    class Adapter:
        def plan(self, payload):
            seen.append(payload)
            return {"intents": []}

    PreferenceResearchPlanner(adapter=Adapter()).plan(
        [PreferenceFactor(key="other", value="GPA 3.8，想要安靜空間", confirmed=True)],
        [{"name": "Example University", "country": "France"}],
    )
    assert "3.8" not in seen[0]["preferences"][0]["text"]


def test_topic_research_uses_planned_query_and_verifies_campus_airport_excerpt(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    queries = []
    class Searcher:
        def search(self, query):
            queries.append(query)
            return [{"url": "https://university.example.edu/airport", "title": "Airport route"}]
    class Reader:
        def read(self, _url):
            return {"title": "Example University route", "text": (
                "Example University Main campus to Paris Airport: 35 minutes by train (2026)."
            )}
    class Extractor:
        def extract(self, _text, _intent):
            return {"observations": [{"excerpt": (
                "Example University Main campus to Paris Airport: 35 minutes by train (2026)."
            ), "value_text": "35", "unit": "minutes", "airport": "Paris Airport",
                "campus": "Main", "transport_mode": "train", "period": "2026"}]}

    store = SchoolStore(tmp_path / "schools.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    intent = ResearchIntent(preference_id="pref-one", text="離機場近", topic="校區到機場交通",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} {campus} airport public transport time"])
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True,
                          raw_cells={"campus": "Main"})
    result = service.research(candidate, "school-one", "Paris", intent)
    assert queries == ["Example University Main airport public transport time"]
    assert result.status == "usable"
    assert result.evidence[0].numeric_value == 35
    assert result.evidence[0].airport == "Paris Airport"


def test_airport_search_uses_english_alias_and_retains_route_when_campus_is_unknown(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    queries = []

    class Searcher:
        def search(self, query):
            queries.append(query)
            return [{"url": "https://example.edu/airport", "title": "Example University airport route"}]

    class Reader:
        def read(self, _url):
            return {"title": "Example University route", "text": (
                "Example University Main campus to Paris Airport: 35 minutes by train (2026)."
            )}

    class Extractor:
        def extract(self, _text, _intent):
            return {"observations": [{
                "excerpt": "Example University Main campus to Paris Airport: 35 minutes by train (2026).",
                "value_text": "35", "unit": "minutes", "airport": "Paris Airport",
                "campus": "Main", "transport_mode": "train", "period": "2026",
            }]}

    store = SchoolStore(tmp_path / "schools.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    candidate = Candidate(
        id="one", name="範例大學", country="France", program="Exchange",
        document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True,
        raw_cells={"學校(英文)": "Example University"},
    )
    intent = ResearchIntent(
        preference_id="pref-one", text="離機場近", topic="校區到機場交通",
        scope="campus", metric="transit_minutes", direction="lower",
        query_templates=["public transit time from {campus} of {school} to nearest airport"],
    )

    result = service.research(candidate, "school-one", None, intent)

    assert queries == ["Example University France campus airport public transport time"]
    assert result.status == "partial"
    assert result.evidence[0].status == "partial"
    assert result.evidence[0].numeric_value == 35


def test_unknown_metric_with_safe_query_still_searches_free_text_preference(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService

    queries = []
    class Searcher:
        def search(self, query):
            queries.append(query)
            return []

    service = PreferenceResearchService(SchoolStore(tmp_path / "schools.sqlite"), searcher=Searcher())
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True)
    intent = ResearchIntent(preference_id="pref-free", text="安靜的校園", topic="自習空間",
                            scope="school", metric="unknown", direction="match",
                            query_templates=["{school} quiet study spaces"])
    service.research(candidate, "school-one", "Paris", intent)
    assert queries == ["Example University quiet study spaces"]


def test_topic_research_reads_official_pdf_on_verified_school_host(tmp_path):
    from exangent.adapters.official_pdf_reader import (
        OfficialPdfDocument,
        OfficialPdfPage,
    )
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.domain.school_identity import make_school_identity
    from exangent.domain.school_information import SchoolSource
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    class Searcher:
        def search(self, _query):
            return [{"url": "https://university.example.edu/routes.pdf", "title": "Example University routes"}]

    class Reader:
        def read(self, _url):
            return {"title": "Example University", "text": "Example University Main campus."}

    class PdfReader:
        def read(self, url, *, allowed_hosts):
            assert allowed_hosts == {"university.example.edu"}
            return OfficialPdfDocument(url, "b" * 64, (
                OfficialPdfPage(1, "Example University Main campus to Paris Airport: 35 minutes by train (2026)."),
            ))

    class Extractor:
        def extract(self, text, _intent):
            if "35 minutes" not in text:
                return {"observations": []}
            return {"observations": [{"excerpt": text, "value_text": "35", "unit": "minutes",
                                      "airport": "Paris Airport", "campus": "Main",
                                      "transport_mode": "train", "period": "2026"}]}

    store = SchoolStore(tmp_path / "schools.sqlite")
    school_id = make_school_identity("France", "Example University").identity_key
    store.save_school_information(SchoolSource(
        source_id="verified-page", source_type="general_web", school_id=school_id,
        school_name="Example University", country="France", campus_name="Main",
        url="https://university.example.edu/info", content_hash="a" * 64,
    ), [])
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(), pdf_reader=PdfReader(),
    )
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf",
                          home_reviewed=True, raw_cells={"campus": "Main"})
    intent = ResearchIntent(preference_id="pref-one", text="離機場近", topic="校區到機場交通",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} {campus} airport route PDF"])
    result = service.research(candidate, school_id, "Paris", intent)
    assert result.status == "usable"
    assert result.evidence[0].source_page == 1
    assert result.evidence[0].content_hash == "b" * 64


def test_topic_research_rejects_wrong_school_page(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    class Searcher:
        def search(self, _query):
            return [{"url": "https://other.example.edu/airport", "title": "Other route"}]
    class Reader:
        def read(self, _url):
            return {"title": "Other University", "text": "Other University to airport 20 minutes."}
    class Extractor:
        def extract(self, *_args):
            raise AssertionError("Unverified page must not reach the extractor")

    store = SchoolStore(tmp_path / "schools.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    intent = ResearchIntent(preference_id="pref-one", text="離機場近", topic="校區到機場交通",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} airport travel time"])
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True)
    result = service.research(candidate, "school-one", "Paris", intent)
    assert result.status == "missing"
    assert result.evidence == []


def test_topic_research_rejects_period_not_supported_by_excerpt(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    class Searcher:
        def search(self, _query):
            return [{"url": "https://university.example.edu/airport", "title": "Airport route"}]

    class Reader:
        def read(self, _url):
            return {"title": "Example University route", "text": (
                "Example University Main campus to Paris Airport: 35 minutes by train."
            )}

    class Extractor:
        def extract(self, _text, _intent):
            return {"observations": [{
                "excerpt": "Example University Main campus to Paris Airport: 35 minutes by train.",
                "value_text": "35", "unit": "minutes", "airport": "Paris Airport",
                "campus": "Main", "transport_mode": "train", "period": "2026",
            }]}

    store = SchoolStore(tmp_path / "schools.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    intent = ResearchIntent(preference_id="pref-one", text="離機場近", topic="校區到機場交通",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} airport travel time"])
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True,
                          raw_cells={"campus": "Main"})
    result = service.research(candidate, "school-one", "Paris", intent)
    assert result.status == "missing"
    assert not result.evidence


def test_topic_research_rejects_another_campus_on_same_page(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService
    from exangent.services.school_information import SchoolInformationService

    class Searcher:
        def search(self, _query):
            return [{"url": "https://university.example.edu/airport", "title": "Airport route"}]

    class Reader:
        def read(self, _url):
            return {"title": "Example University routes", "text": (
                "Example University Main campus has classes. Downtown campus to Paris Airport: "
                "35 minutes by train (2026)."
            )}

    class Extractor:
        def extract(self, _text, _intent):
            return {"observations": [{
                "excerpt": "Example University Main campus has classes. Downtown campus to Paris Airport: "
                           "35 minutes by train (2026).",
                "value_text": "35", "unit": "minutes", "airport": "Paris Airport",
                "campus": "Downtown", "transport_mode": "train", "period": "2026",
            }]}

    store = SchoolStore(tmp_path / "schools.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    intent = ResearchIntent(preference_id="pref-one", text="離機場近", topic="校區到機場交通",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} airport travel time"])
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, source_filename="notice.pdf", home_reviewed=True,
                          raw_cells={"campus": "Main"})
    assert service.research(candidate, "school-one", "Paris", intent).status == "missing"
