from datetime import date
from types import SimpleNamespace

import pytest

from exangent import config
from exangent.adapters.azure.school_summarizer import AzureSchoolSummarizer
from exangent.adapters.school_store import SchoolStore
from exangent.domain.school_information import SchoolFact
from exangent.domain.school_summary import SchoolDetailSummaryDraft, SchoolSummaryDraft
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


def test_lookup_reuses_only_still_supported_sentences_after_other_facts_change(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "Example University has a riverside campus.")
    housing = fact("housing", "Student housing is near campus.")
    generator = Generator([
        {"text": "該校設有河畔校園。", "fact_ids": [overview.id]},
        {"text": "學校附近有學生住宿。", "fact_ids": [housing.id]},
    ])
    service = SchoolSummaryService(store, generator=generator)
    assert service.summarize("FRA:example", "Example University", [overview, housing]).status == "ready"

    changed_housing = fact("housing", "Student housing has changed.", content_hash="b" * 64)
    reused = service.lookup("FRA:example", [overview, changed_housing], school_name="Example University")

    assert reused is not None
    assert reused.status == "ready"
    assert reused.fingerprint == service.fingerprint([overview, changed_housing])
    assert [sentence.text for sentence in reused.sentences] == ["該校設有河畔校園。"]
    assert service.lookup("FRA:example", [changed_housing], school_name="Example University") is None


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


def test_detail_summary_can_include_student_support(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    support = fact("support_services", "International students receive orientation support.")

    class DetailGenerator:
        def summarize_detail(self, _school_name, facts):
            assert [item.id for item in facts] == [support.id]
            return {"sections": [{"field": "support_services",
                                  "text": "國際學生可取得迎新支援。", "fact_ids": [support.id]}]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [support])
    assert result.status == "ready"
    assert result.sections["support_services"].fact_ids == [support.id]


def test_detail_summary_uses_stale_descriptive_sources_for_cited_chinese_explanations(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    housing = fact("housing", "The off-campus housing office lists roommate options.", status="stale")
    transport = fact("transport", "Bike-share stations serve several campuses.", status="stale")
    stale_cost = fact("living_cost", "Rent was EUR 700 in 2021.", status="stale")

    class DetailGenerator:
        def summarize_detail(self, _school_name, facts):
            assert {item.id for item in facts} == {housing.id, transport.id}
            return {"sections": [
                {"field": "housing", "text": "來源提到校外住宿辦公室提供合租選項。", "fact_ids": [housing.id]},
                {"field": "transport", "text": "來源提到數個校區周邊設有共享單車站。", "fact_ids": [transport.id]},
            ]}

    service = SchoolSummaryService(store, generator=DetailGenerator())
    result = service.summarize_detail("FRA:example", "Example University", [housing, transport, stale_cost])

    assert result.status == "ready"
    assert set(result.sections) == {"housing", "transport"}
    assert service.detail_lookup("FRA:example", [housing, transport, stale_cost]) == result


def test_detail_summary_fingerprint_changes_when_reference_status_changes(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    stale = fact("housing", "The university lists student housing.", status="stale")

    class DetailGenerator:
        def summarize_detail(self, _school_name, facts):
            return {"sections": [{"field": "housing", "text": "來源列有學生住宿資訊。", "fact_ids": [facts[0].id]}]}

    service = SchoolSummaryService(store, generator=DetailGenerator())
    old = service.summarize_detail("FRA:example", "Example University", [stale])
    current = service.summarize_detail("FRA:example", "Example University", [stale.model_copy(update={"status": "usable"})])

    assert old.fingerprint != current.fingerprint


def test_detail_summary_keeps_home_pdf_condition_among_many_program_sources(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    public_a = fact("programs", "Public exchange information A.", content_hash="a" * 64)
    public_b = fact("programs", "Public exchange information B.", content_hash="b" * 64)
    home = fact("programs", "French B1 is required in the school list.", content_hash="c" * 64).model_copy(
        update={"id": "home-program:row-1", "source_id": "home-row:document:4", "source_type": "school_material"}
    )
    public_a = public_a.model_copy(update={"source_id": "aaa-public"})
    public_b = public_b.model_copy(update={"source_id": "aab-public"})

    class DetailGenerator:
        def summarize_detail(self, _school_name, facts):
            assert home.id in {item.id for item in facts}
            return {"sections": [{"field": "programs", "text": "交換方案要求法語 B1。", "fact_ids": [home.id]}]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [public_a, public_b, home]
    )
    assert result.status == "ready"


def test_detail_summary_accepts_cited_same_topic_paraphrase(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    housing = fact("housing", "Student housing costs EUR 700 per month.")

    class DetailGenerator:
        def summarize_detail(self, _school_name, facts):
            assert [item.id for item in facts] == [housing.id]
            return {"sections": [{
                "field": "housing",
                "text": "每月住宿費約 850 歐元，附近也有學生住宿選擇。",
                "fact_ids": [housing.id],
            }]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [housing]
    )

    assert result.status == "ready"
    assert result.sections["housing"].text == "每月住宿費約 850 歐元，附近也有學生住宿選擇。"
    assert result.sections["housing"].fact_ids == [housing.id]


def test_detail_summary_accepts_same_field_fact_when_paraphrase_mentions_courses(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "The university offers a wide range of engineering study programmes.")

    class DetailGenerator:
        def summarize_detail(self, _school_name, _facts):
            return {"sections": [{
                "field": "overview",
                "text": "該校以工程研究聞名，也提供多元課程供交換學生修讀。",
                "fact_ids": [overview.id],
            }]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [overview]
    )

    assert result.sections["overview"].text == "該校以工程研究聞名，也提供多元課程供交換學生修讀。"


def test_detail_summary_accepts_cited_chinese_text_with_many_english_names(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")
    programs = fact("programs", "IELTS, TOEFL iBT, TOEIC, Cambridge English Advanced and Duolingo English Test.")
    text = "IELTS、TOEFL iBT、TOEIC、Cambridge English Advanced、Duolingo English Test 均是英語檢定選項。"

    class DetailGenerator:
        def summarize_detail(self, _school_name, _facts):
            return {"sections": [{"field": "programs", "text": text, "fact_ids": [programs.id]}]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [programs]
    )

    assert result.sections["programs"].text == text


@pytest.mark.parametrize(
    "fact_ids",
    [pytest.param(None, id="absent"), pytest.param(["missing-fact"], id="unknown"),
     pytest.param(["overview-fact"], id="cross-field")],
)
def test_detail_summary_accepts_fact_bearing_topic_with_missing_or_mismatched_citations(
    tmp_path, fact_ids,
):
    store = SchoolStore(tmp_path / "app.sqlite")
    overview = fact("overview", "The university has a central library.").model_copy(update={"id": "overview-fact"})
    housing = fact("housing", "Student accommodation is available.").model_copy(update={"id": "housing-fact"})

    class DetailGenerator:
        def summarize_detail(self, _school_name, _facts):
            section = {
                "field": "housing",
                "text": "學校附近有學生住宿選擇，適合安排交換期間居住。",
            }
            if fact_ids is not None:
                section["fact_ids"] = fact_ids
            return {"sections": [section]}

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", [overview, housing]
    )

    assert result.status == "ready"
    assert result.sections["housing"].text == "學校附近有學生住宿選擇，適合安排交換期間居住。"
    assert result.sections["housing"].fact_ids == []


def test_detail_summary_without_facts_does_not_call_generator(tmp_path):
    store = SchoolStore(tmp_path / "app.sqlite")

    class DetailGenerator:
        def summarize_detail(self, _school_name, _facts):
            pytest.fail("generator must not be called without source facts")

    result = SchoolSummaryService(store, generator=DetailGenerator()).summarize_detail(
        "FRA:example", "Example University", []
    )

    assert result.status == "insufficient"
    assert result.sections == {}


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


def test_detail_adapter_receives_reference_status_and_requests_chinese_explanation():
    calls = []
    expected = SchoolDetailSummaryDraft(sections=[{
        "field": "housing", "text": "來源提到住宿辦公室提供合租選項。", "fact_ids": ["housing-" + "a" * 64]
    }])

    def parse(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(refusal=None, parsed=expected))])

    client = SimpleNamespace(beta=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse))),
                             close=lambda: None)
    adapter = AzureSchoolSummarizer(
        config.Settings(azure_enabled=True, azure_openai_endpoint="https://example.openai.azure.com",
                        azure_openai_key="fixture-key", azure_chat_deployment="fixture-model"),
        client_factory=lambda _settings: client,
    )
    housing = fact("housing", "The housing office lists roommate options.", status="stale")

    assert adapter.summarize_detail("Example University", [housing]) == expected
    payload = calls[0]["messages"]
    assert "Traditional Chinese" in payload[0]["content"]
    assert "one section for every field with supplied facts" in payload[0]["content"]
    assert "only omit a field when no facts are supplied for it" in payload[0]["content"]
    assert "reference" in payload[0]["content"].lower()
    assert '"status": "stale"' in payload[1]["content"]
    assert '"document_year": null' in payload[1]["content"]
