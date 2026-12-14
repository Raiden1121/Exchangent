"""Preference-driven research contracts and independent evidence tests."""

import pytest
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


def test_rank_500_and_low_cost_both_enter_confirmed_ranking_snapshot():
    factors = [
        PreferenceFactor(key="other", value="世界排名 500 名內", evidence="世界排名 500 名內",
                         subjective=True, confirmed=True),
        PreferenceFactor(key="budget", value="生活費不要太高", evidence="生活費不要太高",
                         confirmed=True),
    ]
    candidate = Candidate(id="one", name="Example University", country="France",
                          program="Exchange", document_id="notice", source_page=1,
                          source_filename="notice.pdf", home_reviewed=True)
    snapshot = build_ranking_snapshot(
        [{"candidate": candidate.model_dump(mode="json"),
          "result": HomeScreeningResult(status="met").model_dump(mode="json")}],
        {}, factors, {}, "selection-v1",
    )
    assert {item.value for item in snapshot.preferences} == {
        "世界排名 500 名內", "生活費不要太高",
    }
    assert all(item.default_weight == 3 for item in snapshot.preferences)


def test_climate_preference_plans_verified_city_climate_normals_without_agent_guess():
    from exangent.services.preference_research import PreferenceResearchPlanner

    class FailingAdapter:
        def plan(self, _payload):
            pytest.fail("Weather has an established city research plan")

    factor = PreferenceFactor(key="climate", value="天氣約20-30度 不要長年下雨",
                              evidence="天氣約20-30度 不要長年下雨", confirmed=True)
    intents = PreferenceResearchPlanner(adapter=FailingAdapter()).plan(
        [factor], [{"name": "Example University", "country": "France", "city": "Lyon"}],
    )

    assert len(intents) == 1
    assert intents[0].scope == "city"
    assert intents[0].metric == "climate_normals"
    assert all("{city}" in query and "temperature" in query for query in intents[0].query_templates)


def test_climate_research_requires_verified_city_before_search(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.services.preference_research import (
        PreferenceResearchPlanner,
        PreferenceResearchService,
    )

    searches = []

    class Searcher:
        def search(self, query):
            searches.append(query)
            return []

    factor = PreferenceFactor(key="climate", value="20-30度且不要長年下雨", confirmed=True)
    intent = PreferenceResearchPlanner().plan([factor], [])[0]
    candidate = Candidate(id="one", name="Example University", country="France",
                          program="Exchange", document_id="notice", source_page=1,
                          home_reviewed=True)
    service = PreferenceResearchService(SchoolStore(tmp_path / "school.sqlite"), searcher=Searcher())

    missing = service.research(candidate, "school-one", None, intent)

    assert missing.status == "missing"
    assert "城市" in missing.reason
    assert searches == []


def test_climate_source_keeps_city_page_identity_and_exact_monthly_quote(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.services.preference_research import (
        PreferenceResearchPlanner,
        PreferenceResearchService,
    )
    from exangent.services.school_information import SchoolInformationService

    quote = "July mean daily maximum temperature is 26 C and rainy days average 6."
    class Searcher:
        def search(self, _query):
            return [{"url": "https://weather.example.org/lyon", "title": "Lyon France climate normals"}]

    class Reader:
        def read(self, url):
            return {"final_url": url, "title": "Lyon France climate normals",
                    "text": f"Climate normals for Lyon, France. {quote}",
                    "document_year": "2020"}

    class Extractor:
        def extract(self, _text, _intent):
            return {"observations": [{"excerpt": quote, "period": "2020"}]}

    store = SchoolStore(tmp_path / "school.sqlite")
    service = PreferenceResearchService(
        store, information_service=SchoolInformationService(store, page_reader=Reader()),
        searcher=Searcher(), extractor=Extractor(),
    )
    candidate = Candidate(id="one", name="Example University", country="France",
                          program="Exchange", document_id="notice", source_page=1,
                          home_reviewed=True)
    factor = PreferenceFactor(key="climate", value="天氣約20-30度 不要長年下雨", confirmed=True)
    intent = PreferenceResearchPlanner().plan([factor], [])[0]

    result = service.research(candidate, "school-one", "Lyon", intent)

    assert result.status == "usable"
    assert result.evidence[0].excerpt == quote
    assert result.evidence[0].source_url == "https://weather.example.org/lyon"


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


def test_planner_batches_thirteen_confirmed_preferences_without_dropping_one():
    from exangent.services.preference_research import PreferenceResearchPlanner
    calls = []

    class Adapter:
        def plan(self, payload):
            calls.append(payload)
            return {"intents": [{
                "preference_id": item["id"], "text": item["text"],
                "topic": item["text"], "scope": "school", "metric": "qualitative",
                "direction": "match", "query_templates": ["{school} campus student life"],
            } for item in payload["preferences"]]}

    factors = [PreferenceFactor(key="other", value=f"偏好 {index}", confirmed=True)
               for index in range(13)]
    intents = PreferenceResearchPlanner(adapter=Adapter()).plan(
        factors, [{"name": "Example University", "country": "France"}]
    )
    assert len(intents) == 13
    assert [len(call["preferences"]) for call in calls] == [12, 1]
    assert all(call["schools"] == calls[0]["schools"] for call in calls)


def test_planner_replaces_unavailable_city_index_with_verified_city_budget_search():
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
    assert intent.scope == "city"
    assert intent.unresolved_reason is None
    assert intent.query_templates == ["{city} {country} student monthly living cost rent housing"]


def test_chinese_preference_is_translated_only_in_selected_school_query(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService

    queries = []
    class Searcher:
        def search(self, query):
            queries.append(query)
            return []

    class Translator:
        def translate(self, text, *, source, target):
            assert text == "需要安靜的讀書空間"
            assert (source, target) == ("zh-Hant", "en")
            return "quiet study space"

    service = PreferenceResearchService(SchoolStore(tmp_path / "school.sqlite"),
                                        searcher=Searcher(), translator=Translator())
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, home_reviewed=True)
    intent = ResearchIntent(preference_id="quiet", text="需要安靜的讀書空間", topic="讀書空間",
                            scope="school", metric="qualitative", direction="match",
                            query_templates=["{school} {country} student facilities"])

    service.research(candidate, "school-one", None, intent)

    assert queries == ["Example University France student facilities quiet study space"]


def test_english_preference_searches_directly_without_translation(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.domain.preference_research import ResearchIntent
    from exangent.services.preference_research import PreferenceResearchService

    queries = []

    class Searcher:
        def search(self, query):
            queries.append(query)
            return []

    class Translator:
        def translate(self, *_args, **_kwargs):
            pytest.fail("English input should not call Translator")

    service = PreferenceResearchService(SchoolStore(tmp_path / "school.sqlite"),
                                        searcher=Searcher(), translator=Translator())
    candidate = Candidate(id="one", name="Example University", country="France", program="Exchange",
                          document_id="notice", source_page=1, home_reviewed=True)
    intent = ResearchIntent(preference_id="quiet", text="quiet study space", topic="study space",
                            scope="school", metric="qualitative", direction="match",
                            query_templates=["{school} {country} student facilities"])

    service.research(candidate, "school-one", None, intent)

    assert queries == ["Example University France student facilities quiet study space"]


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


def test_confirmed_school_rank_preference_is_searched_before_estimation(tmp_path):
    from exangent.adapters.school_store import SchoolStore
    from exangent.services.preference_research import (
        PreferenceResearchPlanner,
        PreferenceResearchService,
    )

    class AmbiguousPlanner:
        def plan(self, payload):
            return {"intents": [{
                "preference_id": payload["preferences"][0]["id"],
                "text": "500名內", "topic": "school ranking", "scope": "school",
                "metric": "unknown", "direction": "lower", "query_templates": [],
                "unresolved_reason": "ranking metric and source not specified",
            }]}

    queries = []

    class EmptySearch:
        def search(self, query):
            queries.append(query)
            return []

    factor = PreferenceFactor(key="other", value="500名內", original_text="學校排名好一點",
                              evidence="500名內", confirmed=True, subjective=True)
    intent = PreferenceResearchPlanner(adapter=AmbiguousPlanner()).plan(
        [factor], [{"name": "ECE巴黎工程學院", "country": "法國 France"}],
    )[0]
    candidate = Candidate(id="ece", name="ECE巴黎工程學院", country="法國 France",
                          document_id="list", source_page=1, home_reviewed=True,
                          raw_cells={"學校(英文)": "ECE Ecole d'Ingenieurs"})
    result = PreferenceResearchService(
        SchoolStore(tmp_path / "school.sqlite"), searcher=EmptySearch(),
    ).research(candidate, "FRA:ece巴黎工程學院", None, intent)

    assert result.status == "missing"
    assert intent.unresolved_reason is None
    assert any("QS World University Rankings" in query for query in queries)
    assert any("Times Higher Education" in query for query in queries)
    assert all("ECE Ecole d'Ingenieurs" in query for query in queries)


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
