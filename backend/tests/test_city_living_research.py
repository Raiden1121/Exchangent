from datetime import date

from exangent.adapters.azure.foundry_web import FoundryWebSearchUnavailable
from exangent.adapters.school_store import SchoolStore
from exangent.domain.models import Candidate
from exangent.services.exploration import SelectedSchoolResearcher
from exangent.services.school_information import SchoolInformationService


def test_city_index_requires_exact_city_country_baseline_date_and_authorized_source(tmp_path):
    from exangent.domain.city_cost_index import CityCostIndex
    from exangent.services.city_cost_index import CityCostIndexService

    class FixtureProvider:
        def __init__(self, item):
            self.item = item

        def fetch(self, country, city):
            return self.item

    valid = CityCostIndex(
        city="Toruń", country="Poland", metric="cost_of_living_index", value=42.5,
        baseline="New York City = 100", includes_rent=False, period="2026-11",
        source_url="https://licensed.example.org/torun", provider="fixture",
        observed_at=date(2026, 11, 17), licence_status="authorized_api",
    )
    store = SchoolStore(tmp_path / "indexes.sqlite")
    assert CityCostIndexService(store, FixtureProvider(valid)).lookup("Poland", "Toruń") == valid
    assert CityCostIndexService(store, FixtureProvider(valid.model_copy(update={"country": "Poland?"}))).lookup("Poland", "Toruń") is None
    assert CityCostIndexService(store, FixtureProvider(valid.model_copy(update={"licence_status": "unknown"}))).lookup("Poland", "Toruń") is None


class Searcher:
    def __init__(self):
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        if '"Munich"' in query:
            return [{"url": "https://students.example.de/munich-budget", "title": "Munich student budget"}]
        for name in ("University One", "University Two"):
            if name in query:
                return [{"url": f"https://{name.replace(' ', '').lower()}.example.de/about", "title": name}]
        return []


class Reader:
    def read(self, url):
        if "munich-budget" in url:
            return {"final_url": url, "title": "Munich student budget",
                    "text": "Munich, Germany. Total student living expenses are EUR 1100 per month.",
                    "document_year": "2026"}
        name = "University One" if "universityone" in url else "University Two"
        return {"final_url": url, "title": name,
                "text": f"{name} has a campus in Munich, Germany. {name} welcomes exchange students."}


class Extractor:
    def extract(self, text, school_name, source):
        if source.source_type == "city_web":
            return [{"field": "living_cost", "value": "EUR 1100 per month",
                     "excerpt": "Total student living expenses are EUR 1100 per month."}]
        return [{"field": "campus_city", "value": "Munich",
                 "excerpt": f"{school_name} has a campus in Munich, Germany."}]


def candidate(name):
    return Candidate(id=name, name=name, document_id="list", source_page=1, country="Germany",
                     program="Exchange", home_reviewed=True, raw_cells={"City": "Munich"})


def test_selected_schools_share_verified_city_budget_without_repeating_city_search(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    searcher = Searcher()
    information = SchoolInformationService(store, extractor=Extractor(), page_reader=Reader(),
                                           today=date(2026, 11, 17))
    researcher = SelectedSchoolResearcher(store, information_service=information,
                                          web_searcher=searcher, today=date(2026, 11, 17))

    first = researcher(candidate("University One"), "school-one")
    second = researcher(candidate("University Two"), "school-two")

    assert any(fact.field == "campus_city" for fact in first.facts)
    assert any(fact.source_type == "city_web" and fact.status == "usable" for fact in first.facts)
    assert any(fact.source_type == "city_web" for fact in second.facts)
    assert sum('"Munich"' in query for query in searcher.queries) == 1
    assert all(source.school_id != "school-two" for source in first.sources if source.source_type == "city_web")


def test_research_reports_real_search_and_cached_city_steps(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    searcher = Searcher()
    information = SchoolInformationService(store, extractor=Extractor(), page_reader=Reader(),
                                           today=date(2026, 11, 17))
    researcher = SelectedSchoolResearcher(store, information_service=information,
                                          web_searcher=searcher, today=date(2026, 11, 17))
    first_events = []
    second_events = []

    researcher(candidate("University One"), "school-one", progress=lambda *event: first_events.append(event))
    researcher(candidate("University Two"), "school-two", progress=lambda *event: second_events.append(event))

    assert ("school_search", "running", "正在搜尋學校公開頁面。") in first_events
    assert any(stage == "source_review" and status == "complete" for stage, status, _ in first_events)
    assert any(stage == "city_budget" and status == "partial" for stage, status, _ in first_events)
    assert any(stage == "city_budget" and status == "partial" and "重用已保存" in detail
               for stage, status, detail in second_events)


def test_unverified_city_does_not_trigger_city_budget_search(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    searcher = Searcher()

    class NoCityExtractor:
        def extract(self, text, school_name, source):
            return [{"field": "overview", "value": "welcomes exchange students",
                     "excerpt": f"{school_name} welcomes exchange students."}]

    information = SchoolInformationService(store, extractor=NoCityExtractor(), page_reader=Reader(),
                                           today=date(2026, 11, 17))
    researcher = SelectedSchoolResearcher(store, information_service=information,
                                          web_searcher=searcher, today=date(2026, 11, 17))
    chosen = candidate("University One")
    chosen.raw_cells = {}

    result = researcher(chosen, "school-one")

    assert not any(fact.source_type == "city_web" for fact in result.facts)
    assert not any('"Munich"' in query for query in searcher.queries)


def test_city_budget_retries_one_transient_search_failure(tmp_path, monkeypatch):
    store = SchoolStore(tmp_path / "app.sqlite")

    class RetrySearcher(Searcher):
        def search(self, query):
            if '"Munich"' in query and not getattr(self, "failed_once", False):
                self.failed_once = True
                self.queries.append(query)
                raise FoundryWebSearchUnavailable("HTTP 429", retryable=True)
            return super().search(query)

    searcher = RetrySearcher()
    information = SchoolInformationService(store, extractor=Extractor(), page_reader=Reader(),
                                           today=date(2026, 11, 17))
    researcher = SelectedSchoolResearcher(store, information_service=information,
                                          web_searcher=searcher, today=date(2026, 11, 17))
    monkeypatch.setattr("exangent.services.exploration.sleep", lambda _: None)

    result = researcher(candidate("University One"), "school-one")

    assert sum('"Munich"' in query for query in searcher.queries) == 2
    assert any(fact.source_type == "city_web" and fact.status == "usable" for fact in result.facts)
