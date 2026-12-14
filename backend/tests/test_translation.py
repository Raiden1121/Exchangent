"""Translator boundary: preserve originals and never invent translated text."""

import sqlite3

import httpx
import pytest

from exangent.adapters.azure.translator import AzureTranslator, TranslationUnavailable
from exangent.adapters.school_store import SchoolStore
from exangent.config import Settings
from exangent.domain.school_information import SchoolFact, SchoolSource
from exangent.services.school_information import SchoolInformationService


def test_translator_sends_bounded_text_with_language_direction_and_region():
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{"translations": [{"text": "student living costs", "to": "en"}]}])

    settings = Settings(
        azure_enabled=True, azure_translator_endpoint="https://translator.example.test",
        azure_translator_key="test-secret", azure_translator_region="eastasia",
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = AzureTranslator(settings=settings, client=client).translate(
            "學生生活費", source="zh-Hant", target="en"
        )

    assert result == "student living costs"
    assert len(requests) == 1
    assert requests[0].url.path == "/translate"
    assert requests[0].url.params["api-version"] == "3.0"
    assert requests[0].url.params["from"] == "zh-Hant"
    assert requests[0].url.params["to"] == "en"
    assert requests[0].headers["Ocp-Apim-Subscription-Region"] == "eastasia"
    assert requests[0].headers["Ocp-Apim-Subscription-Key"] == "test-secret"


def test_translator_rejects_empty_or_failed_response():
    settings = Settings(
        azure_enabled=True, azure_translator_endpoint="https://translator.example.test",
        azure_translator_key="test-secret",
    )
    with (httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[]))) as client,
          pytest.raises(TranslationUnavailable)):
        AzureTranslator(settings=settings, client=client).translate("生活費", source="zh-Hant", target="en")


def test_translator_accepts_azure_custom_resource_endpoint():
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=[{"translations": [{"text": "學生生活費", "to": "zh-Hant"}]}])

    settings = Settings(
        azure_enabled=True, azure_translator_endpoint="https://study.cognitiveservices.azure.com",
        azure_translator_key="test-secret", azure_translator_region="eastasia",
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert AzureTranslator(settings=settings, client=client).translate(
            "student living costs", source="en", target="zh-Hant",
        ) == "學生生活費"
    assert requests[0].url.path == "/translator/text/v3.0/translate"


def test_translator_does_not_send_text_when_unconfigured():
    settings = Settings(azure_enabled=False)
    with pytest.raises(TranslationUnavailable):
        AzureTranslator(settings=settings).translate("生活費", source="zh-Hant", target="en")


def test_accepted_english_fact_keeps_original_and_persists_chinese_translation(tmp_path):
    class Reader:
        def read(self, url):
            return {"final_url": url, "title": "Example University overview",
                    "text": "Example University has a quiet campus in Lyon."}

    class Extractor:
        def extract(self, text, school_name, source):
            return [{"field": "overview", "value": "quiet campus in Lyon",
                     "excerpt": "Example University has a quiet campus in Lyon."}]

    class Translator:
        def translate(self, text, *, source, target):
            assert (source, target) == ("en", "zh-Hant")
            assert text == "Example University has a quiet campus in Lyon."
            return "範例大學在里昂有安靜的校園。"

    store = SchoolStore(tmp_path / "school.sqlite")
    service = SchoolInformationService(store, extractor=Extractor(), page_reader=Reader(), translator=Translator())
    source = SchoolSource(source_type="general_web", school_id="school-one", school_name="Example University",
                          country="France", url="https://example.edu/overview", title="Example University overview")
    facts = service.extract_school_facts("school-one", source)

    assert facts[0].excerpt == "Example University has a quiet campus in Lyon."
    assert facts[0].excerpt_zh_hant == "範例大學在里昂有安靜的校園。"
    assert store.list_school_information_facts("school-one")[0].excerpt_zh_hant == "範例大學在里昂有安靜的校園。"


def test_existing_english_fact_is_backfilled_without_changing_source(tmp_path):
    class Translator:
        def translate(self, text, *, source, target):
            return "範例大學在里昂。"

    store = SchoolStore(tmp_path / "school.sqlite")
    source = SchoolSource(source_id="source-one", source_type="general_web", school_id="school-one",
                          school_name="Example University", country="France", url="https://example.edu/about",
                          content_hash="a" * 64)
    fact = SchoolFact(id="fact-one", school_id="school-one", field="overview", value="Example University in Lyon",
                      excerpt="Example University is in Lyon.", source_id="source-one", source_type="general_web",
                      source_title="About", source_url="https://example.edu/about", content_hash="a" * 64)
    store.save_school_information(source, [fact])

    result = SchoolInformationService(store, translator=Translator()).get_intro_facts("school-one")

    assert result.facts[0].excerpt == fact.excerpt
    assert result.facts[0].source_url == fact.source_url
    assert result.facts[0].excerpt_zh_hant == "範例大學在里昂。"
    assert store.list_school_information_facts("school-one")[0].excerpt_zh_hant == "範例大學在里昂。"


def test_translation_failure_leaves_saved_original_and_link_intact(tmp_path):
    class Translator:
        def translate(self, *_args, **_kwargs):
            raise TranslationUnavailable("temporarily unavailable")

    store = SchoolStore(tmp_path / "school.sqlite")
    source = SchoolSource(source_id="source-one", source_type="general_web", school_id="school-one",
                          school_name="Example University", country="France", url="https://example.edu/about",
                          content_hash="a" * 64)
    fact = SchoolFact(id="fact-one", school_id="school-one", field="overview", value="Example University in Lyon",
                      excerpt="Example University is in Lyon.", source_id="source-one", source_type="general_web",
                      source_title="About", source_url=source.url, content_hash="a" * 64)
    store.save_school_information(source, [fact])

    result = SchoolInformationService(store, translator=Translator()).get_intro_facts("school-one")

    assert result.facts[0].excerpt == fact.excerpt
    assert result.facts[0].source_url == source.url
    assert result.facts[0].excerpt_zh_hant is None


def test_existing_sqlite_facts_table_adds_translation_column_without_losing_rows(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE school_information_facts (
            id TEXT PRIMARY KEY, school_id TEXT NOT NULL, field TEXT NOT NULL,
            value TEXT NOT NULL, excerpt TEXT NOT NULL, source_id TEXT NOT NULL,
            source_type TEXT NOT NULL, source_title TEXT NOT NULL, source_url TEXT,
            source_page INTEGER, content_hash TEXT NOT NULL, observed_at TEXT,
            document_year TEXT, valid_period TEXT, status TEXT NOT NULL,
            UNIQUE(source_id, field, value, excerpt)
        )""")
        db.execute("""INSERT INTO school_information_facts
            (id, school_id, field, value, excerpt, source_id, source_type, source_title,
             source_url, content_hash, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                "fact-one", "school-one", "overview", "Example University in Lyon",
                "Example University is in Lyon.", "source-one", "general_web", "About",
                "https://example.edu/about", "a" * 64, "usable",
            ))

    facts = SchoolStore(path).list_school_information_facts("school-one")

    assert len(facts) == 1
    assert facts[0].excerpt == "Example University is in Lyon."
    assert facts[0].source_url == "https://example.edu/about"
    assert facts[0].excerpt_zh_hant is None
