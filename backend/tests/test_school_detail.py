from datetime import UTC, date, datetime
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from exangent.adapters.school_store import SchoolStore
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
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import SchoolFact, SchoolSource
from exangent.domain.sources import SharedOfficialPage
from exangent.services.exploration import ExplorationService
from exangent.services.school_answering import SchoolAnsweringService
from exangent.services.school_detail import SchoolDetailError, SchoolDetailService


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


class EmptyResearcher:
    def __call__(self, _candidate: Candidate, _school_id: str) -> SchoolRankingFacts:
        return SchoolRankingFacts(gaps=["No additional school facts in this fixed fixture."])


def test_unselected_school_detail_returns_not_found(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
    service = SchoolDetailService(store, school_store)

    with pytest.raises(SchoolDetailError) as error:
        service.get_detail(session_id, school_identity_key(candidates[0]) + "-other")

    assert error.value.status_code == 404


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
                "text": evidence[0]["excerpt"],
                "evidence_ids": [evidence[0]["evidence_id"]],
            }]
        },
    ).answer(session_id, school_identity_key(candidates[0]), "學生有什麼社團？")

    assert answer["insufficient_evidence"] is False
    assert "robotics club" in answer["answer"]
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
    assert after["all"][0]["rank"] == before["all"][0]["rank"] == 1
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


def test_school_detail_api_enforces_selected_school_scope(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    session_id, candidates = seed_session(store, ["University of Lille"])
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
        assert valid.status_code == 200
        assert invalid.status_code == 404
        assert research.status_code == 202
        assert question.status_code == 200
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
