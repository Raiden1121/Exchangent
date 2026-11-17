from datetime import date
from types import SimpleNamespace

from exangent import config
from exangent.adapters.azure.school_summarizer import AzureSchoolSummarizer
from exangent.adapters.school_store import SchoolStore
from exangent.domain.school_information import SchoolFact
from exangent.domain.school_summary import SchoolSummaryDraft
from exangent.services.school_summary import SchoolSummaryService


def fact(field: str, value: str, *, status: str = "usable", content_hash: str = "a" * 64) -> SchoolFact:
    return SchoolFact(
        id=f"{field}-{content_hash}", school_id="FRA:example", field=field,
        value=value, excerpt=value, source_id=f"source-{field}",
        source_type="general_web", source_title="Example University",
        source_url=f"https://example.edu/{field}", content_hash=content_hash,
        observed_at=date(2026, 11, 17), status=status,
    )


class Generator:
    def __init__(self, sentences):
        self.sentences = sentences
        self.calls = 0
        self.inputs = []

    def summarize(self, school_name, facts):
        self.calls += 1
        self.inputs.append([item.id for item in facts])
        return {"sentences": self.sentences}


def test_summary_is_cited_in_chinese_and_reused_until_fact_content_changes(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "Example University has a riverside campus.")
    generator = Generator([{"text": "該校設有河畔校園。", "fact_ids": [overview.id]}])
    service = SchoolSummaryService(store, generator=generator)

    first = service.summarize("FRA:example", "Example University", [overview])
    second = service.summarize("FRA:example", "Example University", [overview])
    changed = fact("overview", "Example University has a riverside campus.", content_hash="b" * 64)
    third = service.summarize("FRA:example", "Example University", [changed])

    assert first.status == "ready"
    assert first.sentences[0].fact_ids == [overview.id]
    assert second == first
    assert generator.calls == 2
    assert third.fingerprint != first.fingerprint


def test_summary_rejects_unsupported_claims_and_excludes_stale_conflict_and_navigation(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "Example University has a riverside campus.")
    stale = fact("courses", "The 2022 course list includes robotics.", status="stale")
    conflict = fact("living_cost", "Rent is EUR 800 per month.", status="conflict")
    navigation = fact("academic_calendar", "Search here: https://example.edu/calendar")
    generator = Generator([
        {"text": "該校有 500 個交換名額。", "fact_ids": [overview.id]},
        {"text": "可在 Berlin 修讀課程。", "fact_ids": [overview.id]},
        {"text": "該校已核准申請。", "fact_ids": [overview.id]},
        {"text": "該校提供住宿。", "fact_ids": [overview.id]},
        {"text": "該校設有河畔校園。", "fact_ids": [overview.id]},
        {"text": "提供機器人課程。", "fact_ids": [stale.id]},
    ])
    service = SchoolSummaryService(store, generator=generator)

    result = service.summarize("FRA:example", "Example University", [overview, stale, conflict, navigation])

    assert generator.inputs == [[overview.id]]
    assert [item.text for item in result.sentences] == ["該校設有河畔校園。"]
    assert result.status == "ready"
    assert "課程" in result.missing_fields
    assert "生活費" in result.missing_fields


def test_summary_rejects_mostly_english_output(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "Example University has a riverside campus.")
    generator = Generator([
        {"text": "Example University has a riverside campus 中文。", "fact_ids": [overview.id]},
        {"text": "該校設有河畔校園。", "fact_ids": [overview.id]},
    ])

    result = SchoolSummaryService(store, generator=generator).summarize(
        "FRA:example", "Example University", [overview]
    )

    assert [item.text for item in result.sentences] == ["該校設有河畔校園。"]


def test_summary_empty_or_failed_generation_never_invents_text(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")

    class FailingGenerator:
        def summarize(self, _name, _facts):
            raise RuntimeError("temporary outage")

    service = SchoolSummaryService(store, generator=FailingGenerator())
    empty = service.summarize("FRA:example", "Example University", [])
    failed = service.summarize("FRA:example", "Example University", [fact("overview", "Example University has a riverside campus.")])

    assert empty.status == "insufficient"
    assert empty.sentences == []
    assert failed.status == "failed"
    assert failed.sentences == []
    assert service.lookup("FRA:example", [fact("overview", "Example University has a riverside campus.")]) is None


def test_summary_can_use_several_overview_facts_but_keeps_request_bounded(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    many = [
        fact("overview", f"Example University has campus feature {index}.", content_hash=f"{index:064x}")
        for index in range(30)
    ]
    generator = Generator([{"text": "該校設有校園。", "fact_ids": [many[0].id]}])

    SchoolSummaryService(store, generator=generator).summarize("FRA:example", "Example University", many)

    assert generator.inputs[0] == [item.id for item in many[:3]]


def test_detail_summary_keeps_one_chinese_cited_sentence_per_topic_and_caches(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "Example University has an urban campus.")
    housing = fact("housing", "Student housing is available near campus.")
    stale_cost = fact("living_cost", "Monthly costs were EUR 700 in 2021.", status="stale")

    class DetailGenerator:
        calls = 0

        def summarize_detail(self, school_name, facts):
            self.calls += 1
            return {"sections": [
                {"field": "overview", "text": "該校設有市區校園。", "fact_ids": [overview.id]},
                {"field": "housing", "text": "學校附近有學生住宿選擇。", "fact_ids": [housing.id]},
                {"field": "living_cost", "text": "每月生活費約 700 歐元。", "fact_ids": [stale_cost.id]},
            ]}

    generator = DetailGenerator()
    service = SchoolSummaryService(store, generator=generator)
    first = service.summarize_detail("FRA:example", "Example University", [overview, housing, stale_cost])
    second = service.summarize_detail("FRA:example", "Example University", [overview, housing, stale_cost])

    assert first.status == "ready"
    assert set(first.sections) == {"overview", "housing"}
    assert first.sections["housing"].fact_ids == [housing.id]
    assert second == first
    assert generator.calls == 1


def test_azure_summary_adapter_requests_structured_citations_and_closes_client():
    calls = []
    closed = []
    expected = SchoolSummaryDraft(sentences=[{
        "text": "該校設有河畔校園。", "fact_ids": ["overview-1"]
    }])

    def parse(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(refusal=None, parsed=expected))])

    client = SimpleNamespace(
        beta=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse))),
        close=lambda: closed.append(True),
    )
    adapter = AzureSchoolSummarizer(
        config.Settings(azure_enabled=True, azure_openai_endpoint="https://example.openai.azure.com",
                        azure_openai_key="fixture-key", azure_chat_deployment="fixture-model"),
        client_factory=lambda _settings: client,
    )

    result = adapter.summarize("Example University", [fact("overview", "Example University has a riverside campus.")])

    assert result == expected
    assert calls[0]["response_format"] is SchoolSummaryDraft
    assert "fact_ids" in calls[0]["messages"][1]["content"] or "overview-" in calls[0]["messages"][1]["content"]
    assert "coherent paragraph" in calls[0]["messages"][0]["content"]
    assert closed == [True]
