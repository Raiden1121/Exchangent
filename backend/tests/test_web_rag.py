import socket
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from importlib import import_module
from threading import Event

import pytest
from fastapi.testclient import TestClient

from exangent import config
from exangent.adapters.store import ResearchJobConflict, Store
from exangent.api.main import app
from exangent.config import Settings
from exangent.domain.models import (
    AdvisorState,
    ConfirmedPreference,
    Evidence,
    ProfileFacts,
    Requirement,
)


def test_private_notice_sections_are_retrieved_only_within_their_session(tmp_path):
    from exangent.services.home_document_rules import PageSection
    from exangent.services.retrieval import RetrievalService

    class FakeEmbeddings:
        model_version = "test-v1"

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    store = Store(tmp_path / "sections.sqlite", tmp_path / "uploads")
    first, second = store.create_session(), store.create_session()
    document = store.add_document(first, "notice.pdf", b"private notice", page_count=1)
    store.set_document_analysis(first, document["id"], "review_required", [], document_type="home_rules")
    retrieval = RetrievalService(store, FakeEmbeddings())
    retrieval.index_private_document_sections(
        first, document["id"], "home_rules", None,
        [PageSection(page=1, heading="申請資格", exact_text="僅限本校學生申請")],
    )
    assert retrieval.retrieve_private_document_sections(first, "申請資格", "home_rules")[0]["page"] == 1
    assert retrieval.retrieve_private_document_sections(second, "申請資格", "home_rules") == []


@pytest.fixture
def research_client(tmp_path, monkeypatch):
    store = Store(tmp_path / "research.sqlite", tmp_path / "uploads")
    old_store = getattr(app.state, "store", None)
    old_service = getattr(app.state, "web_research_service", None)
    old_advisor_service = getattr(app.state, "advisor_service", None)
    app.state.store = store
    app.state.advisor_service = None
    if hasattr(app.state, "web_research_service"):
        delattr(app.state, "web_research_service")
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: Settings.model_construct(
            azure_enabled=False,
            azure_document_intelligence_endpoint="",
            azure_document_intelligence_key="",
            azure_language_endpoint="",
            azure_language_key="",
            azure_openai_endpoint="",
            azure_openai_key="",
            azure_chat_deployment="",
            azure_embedding_deployment="",
            azure_foundry_project_endpoint="",
        ),
    )
    try:
        with TestClient(app) as client:
            yield client, store
    finally:
        app.state.store = old_store
        app.state.advisor_service = old_advisor_service
        if old_service is None:
            if hasattr(app.state, "web_research_service"):
                delattr(app.state, "web_research_service")
        else:
            app.state.web_research_service = old_service


def test_research_requires_a_confirmed_summary(research_client):
    client, _store = research_client
    session_id = client.post("/api/sessions").json()["id"]

    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": ["candidate-1"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "confirmed_summary_required"


def test_research_requires_confirmed_revision_to_match_draft(research_client):
    client, store = research_client
    session_id = client.post("/api/sessions").json()["id"]
    _confirm_summary(store, session_id)
    state = store.get_advisor_state(session_id)
    state["confirmed_revision"] = None
    store.save_advisor_state(session_id, state)
    _add_reviewed_candidates(store, session_id, ["candidate-1"])

    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": ["candidate-1"]},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "confirmed_summary_required"


def test_research_start_conflicts_when_interview_reopens_after_state_read(research_client, monkeypatch):
    client, store = research_client
    session_id = client.post("/api/sessions").json()["id"]
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-1"])
    read_started = Event()
    resume_read = Event()
    original = store.get_reviewed_candidates

    def paused_reviewed_candidates(loaded_session_id):
        read_started.set()
        assert resume_read.wait(timeout=5)
        return original(loaded_session_id)

    monkeypatch.setattr(store, "get_reviewed_candidates", paused_reviewed_candidates)
    with ThreadPoolExecutor(max_workers=1) as workers:
        research = workers.submit(
            client.post, f"/api/sessions/{session_id}/advisor/research",
            json={"candidate_ids": ["candidate-1"]},
        )
        assert read_started.wait(timeout=5)
        reopened = client.post(f"/api/sessions/{session_id}/advisor/continue")
        resume_read.set()
        conflict = research.result(timeout=5)

    assert reopened.status_code == 200, reopened.text
    assert conflict.status_code == 409
    assert store.get_advisor_state(session_id)["phase"] == "intake"


def test_research_worker_does_not_replace_reopened_interview_with_same_revision(
    research_client, monkeypatch
):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-1"])
    service = _install_research_service(research_client, FakeWebSearcher(), FakePageReader())
    job = service.start(session_id, {"candidate_ids": ["candidate-1"]})
    entered = Event()
    resume = Event()

    def paused_candidate(_session_id, _candidate):
        entered.set()
        assert resume.wait(timeout=5)
        return service._failed_outcome("candidate-1", "unavailable", "暫時無法研究。"), []

    monkeypatch.setattr(service, "_research_candidate", paused_candidate)
    with ThreadPoolExecutor(max_workers=1) as workers:
        worker = workers.submit(service.run_job, session_id, job["job_id"])
        assert entered.wait(timeout=5)
        reopened = store.get_advisor_state(session_id)
        reopened.update({
            "phase": "intake", "pending_field": "additional_info",
            "pending_question": "還想補充什麼？", "pending_confirmation": True,
        })
        store.save_advisor_state(session_id, reopened)
        resume.set()
        result = worker.result(timeout=5)

    assert result["status"] == "stale"
    saved = store.get_advisor_state(session_id)
    assert saved["phase"] == "intake"
    assert saved["pending_confirmation"] is True
    assert saved["pending_field"] == "additional_info"


def test_research_worker_detects_state_change_between_final_read_and_save(
    research_client, monkeypatch
):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-1"])
    service = _install_research_service(research_client, FakeWebSearcher(), FakePageReader())
    job = service.start(session_id, {"candidate_ids": ["candidate-1"]})
    entered = Event()
    resume = Event()
    original_save = store.save_advisor_state

    def paused_save(*args, **kwargs):
        entered.set()
        assert resume.wait(timeout=5)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(store, "save_advisor_state", paused_save)
    with ThreadPoolExecutor(max_workers=1) as workers:
        worker = workers.submit(service.run_job, session_id, job["job_id"])
        assert entered.wait(timeout=5)
        changed = store.get_advisor_state(session_id)
        changed.update({
            "phase": "intake", "pending_field": "additional_info",
            "pending_question": "還想補充什麼？", "pending_confirmation": True,
        })
        original_save(session_id, changed)
        resume.set()
        result = worker.result(timeout=5)

    assert result["status"] == "stale"
    assert store.get_advisor_state(session_id)["pending_confirmation"] is True


def test_source_decision_cannot_replace_reopened_interview(
    research_client, monkeypatch
):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    researching = store.get_advisor_state(session_id)
    researching.update({"phase": "research", "research_status": "running"})
    store.save_advisor_state(session_id, researching)
    service = _install_research_service(research_client, FakeWebSearcher(), FakePageReader())
    job = store.create_research_job(session_id, {
        "summary_revision": 1, "status": "awaiting_approval", "phase": "research",
        "outcomes": [{
            "candidate_id": "candidate-1", "status": "awaiting_approval",
            "sources": [{
                "canonical_url": "https://host.example.edu/exchange",
                "approval_status": "pending",
            }],
            "errors": [],
        }],
    })
    entered = Event()
    resume = Event()
    original_save = store.save_advisor_state

    def paused_save(*args, **kwargs):
        entered.set()
        assert resume.wait(timeout=5)
        return original_save(*args, **kwargs)

    monkeypatch.setattr(store, "save_advisor_state", paused_save)
    with ThreadPoolExecutor(max_workers=1) as workers:
        worker = workers.submit(
            service._reconcile_source_decision, session_id, "candidate-1",
            "https://host.example.edu/exchange", "rejected", None,
        )
        assert entered.wait(timeout=5)
        reopened = store.get_advisor_state(session_id)
        reopened.update({
            "phase": "intake", "pending_field": "additional_info",
            "pending_question": "還想補充什麼？", "pending_confirmation": True,
        })
        original_save(session_id, reopened)
        resume.set()
        worker.result(timeout=5)

    assert store.get_research_job(session_id, job["job_id"])["status"] == "stale"
    assert store.get_advisor_state(session_id)["pending_confirmation"] is True


def _confirm_summary(
    store: Store, session_id: str, *, facts: ProfileFacts | None = None
) -> None:
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="review",
            summary_revision=1,
            confirmed_facts=facts
            or ProfileFacts(
                home_institution="Home University",
                grade=3.8,
                grade_scale="4.3",
                language_tests=[{"exam": "TOEFL", "score": 100}],
            ),
            confirmed_preferences=ConfirmedPreference(
                factors=[
                    {
                        "key": "budget",
                        "value": "每月預算大約 99999 元",
                        "evidence": "每月預算大約 99999 元",
                    }
                ]
            ),
            confirmed_at="2026-11-14T00:00:00Z",
            confirmed_revision=1,
        ).model_dump(mode="json"),
    )


def _add_reviewed_candidates(
    store: Store,
    session_id: str,
    candidate_ids: list[str],
    *,
    official_url: str | None = None,
    home_reviewed: bool = True,
    names: list[str] | None = None,
    requirements: list[Requirement] | None = None,
) -> None:
    document = store.add_document(session_id, "partners.pdf", b"public candidate list")
    store.save_candidates(
        session_id,
        document["id"],
        [
            {
                "id": candidate_id,
                "name": names[index] if names else f"Partner University {index}",
                "source_page": index + 1,
                "country": "Exampleland",
                "program": f"Program {index}",
                "home_reviewed": home_reviewed,
                "official_url": official_url,
                "requirements": [
                    item.model_dump(mode="json") for item in (requirements or [])
                ],
            }
            for index, candidate_id in enumerate(candidate_ids)
        ],
    )
    store.set_document_analysis(session_id, document["id"], "reviewed", [])


class FakeWebSearcher:
    def __init__(self, leads=None):
        self.leads = leads or []
        self.queries: list[str] = []

    def search(self, query: str) -> list[dict]:
        self.queries.append(query)
        return list(self.leads)


class FakePageReader:
    def __init__(self, pages=None, errors=None):
        self.pages = pages or {}
        self.errors = errors or {}
        self.urls: list[str] = []

    def read(self, url: str) -> dict:
        self.urls.append(url)
        if url in self.errors:
            raise self.errors[url]
        return self.pages[url]


def _install_research_service(research_client, searcher, reader, **kwargs):
    client, store = research_client
    del client
    module = import_module("exangent.services.web_research")
    service_type = getattr(module, "WebResearchService", None)
    assert service_type is not None, "Task 3 WebResearchService has not been implemented"

    service = service_type(store, searcher, reader, **kwargs)
    app.state.web_research_service = service
    return service


def _load_page_reader():
    module = import_module("exangent.adapters.page_reader")
    reader_type = getattr(module, "OfficialPageReader", None)
    error_type = getattr(module, "PageReadError", None)
    assert reader_type is not None, "Task 3 public page reader has not been implemented"
    assert error_type is not None, "Task 3 page read errors have not been implemented"

    return reader_type, error_type


def _seed_shared_page(store, *, school_id, url, topic="general", fetched_at="2026-11-14T00:00:00Z", text="Official exchange information."):
    return store.save_shared_official_page(
        {
            "school_id": school_id,
            "school_name": "Partner University",
            "canonical_url": url,
            "topic_class": topic,
            "fetched_at": fetched_at,
            "public_text": text,
            "embedding_version": "unindexed-v1",
        }
    )


def _public_page(url: str, text: str, *, final_url: str | None = None) -> dict:
    return {
        "canonical_url": url,
        "final_url": final_url or url,
        "title": "Official exchange information",
        "text": text,
        "content_type": "text/html",
    }


def _new_session(client) -> str:
    return client.post("/api/sessions").json()["id"]


def _start_research(client, session_id: str, candidate_ids: list[str]) -> dict:
    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": candidate_ids},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _get_job(client, session_id: str, job_id: str) -> dict:
    response = client.get(
        f"/api/sessions/{session_id}/advisor/research/{job_id}"
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_search_query_contains_only_public_school_name_and_generic_topics(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-query"],
        names=["Newcastle University"],
    )
    searcher = FakeWebSearcher(
        [{"title": "Exchange program", "url": "https://newcastle.example.edu/exchange"}]
    )
    reader = FakePageReader(
        {
            "https://newcastle.example.edu/exchange": _public_page(
                "https://newcastle.example.edu/exchange",
                "Exchange applicants should review courses and requirements.",
            )
        }
    )
    _install_research_service(research_client, searcher, reader)

    started = _start_research(client, session_id, ["candidate-query"])
    job = _get_job(client, session_id, started["job_id"])

    assert len(searcher.queries) == 1
    query = searcher.queries[0]
    assert "Newcastle University" in query
    assert "exchange" in query.casefold()
    assert "student living costs" in query
    assert "3.8" not in query
    assert "TOEFL" not in query
    assert "99999" not in query
    assert "每月預算大約" not in query
    assert "Home University" not in query
    assert job["outcomes"][0]["candidate_id"] == "candidate-query"
    assert job["outcomes"][0]["research_steps"] == ["search"]


def test_second_session_must_confirm_a_shared_cache_proposal_before_use(research_client):
    client, store = research_client
    first_session = _new_session(client)
    second_session = _new_session(client)
    for session_id, candidate_id in (
        (first_session, "candidate-first"),
        (second_session, "candidate-second"),
    ):
        _confirm_summary(store, session_id)
        _add_reviewed_candidates(
            store, session_id, [candidate_id], names=["Shared Partner University"]
        )
    url = "https://shared-partner.example.edu/exchange"
    searcher = FakeWebSearcher([{"title": "Exchange", "url": url}])
    reader = FakePageReader(
        {url: _public_page(url, "Exchange students review course requirements.")}
    )
    _install_research_service(research_client, searcher, reader)

    first_job = _start_research(client, first_session, ["candidate-first"])
    _get_job(client, first_session, first_job["job_id"])
    second_job = _start_research(client, second_session, ["candidate-second"])
    second_result = _get_job(client, second_session, second_job["job_id"])

    assert second_result["status"] == "awaiting_approval"
    assert second_result["phase"] == "research"
    assert second_result["approval_requests"] == [
        {
            "candidate_id": "candidate-second",
            "canonical_url": url,
            "title": "Exchange",
        }
    ]
    assert second_result["outcomes"][0]["research_steps"] == ["search", "cache_hit"]
    assert len(reader.urls) == 1
    assert store.get_usable_page(
        second_session, "candidate-second", "general"
    ) is None
    decision = client.put(
        f"/api/sessions/{second_session}/advisor/sources/candidate-second",
        json={"canonical_url": url, "decision": "approve"},
    )
    assert decision.status_code == 200, decision.text
    updated = _get_job(client, second_session, second_job["job_id"])
    assert updated["status"] == "complete"
    assert updated["phase"] == "ready"
    assert updated["approval_requests"] == []
    assert store.get_usable_page(
        second_session, "candidate-second", "general"
    )["canonical_url"] == url


def test_expired_page_cannot_complete_job_when_approval_arrives_late(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-late-approval"])
    url = "https://late-approval.example.edu/exchange"
    fixed_now = datetime(2026, 11, 14, tzinfo=UTC)
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange", "url": url}]),
        FakePageReader({url: _public_page(url, "Official exchange details.")}),
        now=lambda: fixed_now,
    )

    started = _start_research(client, session_id, ["candidate-late-approval"])
    source = store.get_session_candidate_sources(session_id, "candidate-late-approval")[0]
    with store._db() as db:
        db.execute(
            "UPDATE shared_official_pages SET fetched_at=? WHERE id=?",
            ((fixed_now - timedelta(days=31)).isoformat(), source["page_id"]),
        )

    decision = client.put(
        f"/api/sessions/{session_id}/advisor/sources/candidate-late-approval",
        json={"canonical_url": url, "decision": "approve"},
    )
    assert decision.status_code == 200, decision.text
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["status"] == "refresh_required"
    assert job["phase"] == "research"
    assert job["outcomes"][0]["status"] == "stale"
    assert job["outcomes"][0]["sources"][0]["freshness"] == "expired"
    assert state.phase == "research"
    assert store.get_usable_page(session_id, "candidate-late-approval", "general", fixed_now) is None


def test_expired_known_url_is_refetched_before_any_search(research_client):
    client, store = research_client
    first_session = _new_session(client)
    _confirm_summary(store, first_session)
    url = "https://refetch-partner.example.edu/exchange"
    _add_reviewed_candidates(store, first_session, ["candidate-seed"])
    initial_search = FakeWebSearcher([{"title": "Exchange", "url": url}])
    initial_reader = FakePageReader(
        {url: _public_page(url, "Exchange courses and requirements.")}
    )
    _install_research_service(research_client, initial_search, initial_reader)
    seed_job = _start_research(client, first_session, ["candidate-seed"])
    seed_result = _get_job(client, first_session, seed_job["job_id"])
    school_id = seed_result["outcomes"][0]["sources"][0]["school_id"]
    with store._db() as db:
        db.execute(
            "UPDATE shared_official_pages SET fetched_at='2026-01-01T00:00:00+00:00' "
            "WHERE school_id=? AND canonical_url=?",
            (school_id, url),
        )

    second_session = _new_session(client)
    _confirm_summary(store, second_session)
    _add_reviewed_candidates(
        store, second_session, ["candidate-refetch"], official_url=url
    )
    refresh_search = FakeWebSearcher()
    refresh_reader = FakePageReader(
        {url: _public_page(url, "Updated exchange courses and requirements.")}
    )
    _install_research_service(research_client, refresh_search, refresh_reader)

    job = _start_research(client, second_session, ["candidate-refetch"])
    result = _get_job(client, second_session, job["job_id"])

    assert refresh_search.queries == []
    assert refresh_reader.urls == [url]
    assert result["status"] == "complete"
    assert result["outcomes"][0]["research_steps"] == ["refetch"]
    assert store.get_usable_page(
        second_session, "candidate-refetch", "general"
    )["public_text"] == "Updated exchange courses and requirements."


def test_broken_pdf_url_falls_back_to_bounded_web_search(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    broken_url = "https://partner.example.edu/old-exchange"
    found_url = "https://partner.example.edu/incoming-exchange"
    _add_reviewed_candidates(
        store, session_id, ["candidate-broken"], official_url=broken_url
    )
    _install_research_service(research_client, FakeWebSearcher(), FakePageReader())
    _reader_type, PageReadError = _load_page_reader()

    searcher = FakeWebSearcher([{"title": "Incoming exchange", "url": found_url}])
    reader = FakePageReader(
        {found_url: _public_page(found_url, "Incoming exchange application information.")},
        errors={broken_url: PageReadError("http_error", "source returned 404", retry_search=True)},
    )
    _install_research_service(research_client, searcher, reader)

    started = _start_research(client, session_id, ["candidate-broken"])
    result = _get_job(client, session_id, started["job_id"])

    assert searcher.queries
    assert broken_url in reader.urls
    assert found_url in reader.urls
    assert result["status"] == "awaiting_approval"
    assert result["outcomes"][0]["errors"][0]["canonical_url"] == broken_url
    assert result["outcomes"][0]["errors"][0]["code"] == "http_error"


def test_research_rejects_reader_domain_mismatch(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-domain"])
    found_url = "https://partner.example.edu/exchange"
    reader = FakePageReader(
        {
            found_url: _public_page(
                found_url,
                "Misdirected content.",
                final_url="https://unrelated.example.net/exchange",
            )
        }
    )
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange", "url": found_url}]),
        reader,
    )

    started = _start_research(client, session_id, ["candidate-domain"])
    result = _get_job(client, session_id, started["job_id"])

    assert result["status"] == "complete"
    assert result["outcomes"][0]["status"] == "failed"
    assert result["outcomes"][0]["errors"][0]["code"] == "domain_mismatch"
    assert store.get_shared_official_page_versions(
        result["outcomes"][0].get("school_id", "unknown"), found_url, "general"
    ) == []


def test_research_job_is_not_visible_to_another_session(research_client):
    client, store = research_client
    first_session, second_session = _new_session(client), _new_session(client)
    _confirm_summary(store, first_session)
    _add_reviewed_candidates(store, first_session, ["candidate-job"])
    url = "https://job-partner.example.edu/exchange"
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange", "url": url}]),
        FakePageReader({url: _public_page(url, "Exchange details.")}),
    )

    started = _start_research(client, first_session, ["candidate-job"])
    response = client.get(
        f"/api/sessions/{second_session}/advisor/research/{started['job_id']}"
    )

    assert response.status_code == 404


def test_rejecting_a_proposed_source_keeps_it_unusable(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-reject"])
    url = "https://reject-partner.example.edu/exchange"
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange", "url": url}]),
        FakePageReader({url: _public_page(url, "Official exchange details.")}),
    )

    started = _start_research(client, session_id, ["candidate-reject"])
    response = client.put(
        f"/api/sessions/{session_id}/advisor/sources/candidate-reject",
        json={"canonical_url": url, "decision": "reject"},
    )

    assert response.status_code == 200, response.text
    job = _get_job(client, session_id, started["job_id"])
    assert job["status"] == "complete"
    assert job["approval_requests"] == []
    assert job["outcomes"][0]["status"] == "failed"
    assert store.get_usable_page(session_id, "candidate-reject", "general") is None


def test_session_cannot_start_another_job_while_source_approval_is_pending(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-active-job"])
    url = "https://active-job.example.edu/exchange"
    searcher = FakeWebSearcher([{"title": "Exchange", "url": url}])
    _install_research_service(
        research_client,
        searcher,
        FakePageReader({url: _public_page(url, "Official exchange details.")}),
    )
    _start_research(client, session_id, ["candidate-active-job"])

    duplicate = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": ["candidate-active-job"]},
    )

    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "research_job_in_progress"
    assert len(searcher.queries) == 1


def test_store_atomically_rejects_a_second_active_research_job(research_client):
    client, store = research_client
    session_id = _new_session(client)
    store.create_research_job(
        session_id,
        {"summary_revision": 1, "status": "awaiting_approval", "phase": "research"},
    )

    with pytest.raises(ResearchJobConflict):
        store.create_research_job(
            session_id,
            {"summary_revision": 1, "status": "queued", "phase": "research"},
        )

    assert len(store.get_research_jobs(session_id)) == 1


def test_source_decision_for_unreviewed_candidate_returns_not_found(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-valid"])
    _install_research_service(research_client, FakeWebSearcher(), FakePageReader())

    response = client.put(
        f"/api/sessions/{session_id}/advisor/sources/candidate-not-reviewed",
        json={"canonical_url": "https://unknown.example.edu/exchange", "decision": "approve"},
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "candidate_not_found"


def test_research_requires_a_reviewed_candidate_list(research_client):
    client, store = research_client
    session_id = client.post("/api/sessions").json()["id"]
    _confirm_summary(store, session_id)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": ["candidate-1"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "reviewed_candidate_list_required"


def test_research_rejects_candidate_outside_the_reviewed_list(research_client):
    client, store = research_client
    session_id = client.post("/api/sessions").json()["id"]
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-reviewed"])

    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": ["candidate-other"]},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "candidate_not_in_reviewed_list"


def test_twenty_one_candidates_return_a_narrowing_prompt_without_research(research_client):
    client, store = research_client
    session_id = client.post("/api/sessions").json()["id"]
    _confirm_summary(store, session_id)
    candidate_ids = [f"candidate-{index}" for index in range(21)]
    _add_reviewed_candidates(store, session_id, candidate_ids)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/research",
        json={"candidate_ids": candidate_ids},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "narrowing_required"
    assert response.json()["limit"] == 20
    assert response.json()["question"]


def test_page_reader_rejects_private_network_before_fetching():
    reader_type, PageReadError = _load_page_reader()
    fetches = []

    def private_resolver(host, port, *, type):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    reader = reader_type(resolver=private_resolver, fetcher=lambda *args: fetches.append(args))

    with pytest.raises(PageReadError) as error:
        reader.read("https://example.edu/exchange")

    assert error.value.code == "unsafe_target"
    assert fetches == []


def test_page_reader_rejects_cross_domain_redirect():
    reader_type, PageReadError = _load_page_reader()
    requests = []

    def public_resolver(host, port, *, type):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]

    def redirect(url, ip, timeout, max_bytes):
        requests.append(url)
        return 302, {"location": "https://attacker.example/collect"}, b""

    reader = reader_type(resolver=public_resolver, fetcher=redirect)
    with pytest.raises(PageReadError) as error:
        reader.read("https://example.edu/exchange")

    assert error.value.code == "domain_mismatch"
    assert requests == ["https://example.edu/exchange"]


def test_page_reader_revalidates_dns_after_same_host_redirect():
    reader_type, PageReadError = _load_page_reader()
    resolutions = 0
    fetches = []

    def changing_resolver(host, port, *, type):
        nonlocal resolutions
        resolutions += 1
        address = "8.8.8.8" if resolutions == 1 else "10.0.0.8"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    def redirect_once(url, ip, timeout, max_bytes):
        fetches.append((url, ip))
        return 302, {"location": "/new-page"}, b""

    reader = reader_type(resolver=changing_resolver, fetcher=redirect_once)
    with pytest.raises(PageReadError) as error:
        reader.read("https://example.edu/exchange")

    assert error.value.code == "unsafe_target"
    assert resolutions == 2
    assert fetches == [("https://example.edu/exchange", "8.8.8.8")]


def test_page_reader_rejects_oversized_response():
    reader_type, PageReadError = _load_page_reader()

    def public_resolver(host, port, *, type):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]

    reader = reader_type(
        max_bytes=8,
        resolver=public_resolver,
        fetcher=lambda *args: (200, {"content-type": "text/plain"}, b"x" * 9),
    )
    with pytest.raises(PageReadError) as error:
        reader.read("https://example.edu/exchange")

    assert error.value.code == "page_too_large"


def test_research_discovered_restriction_creates_one_follow_up_question(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    url = "https://follow-up-university.example.edu/exchange"
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-follow-up"],
        names=["Follow Up University"],
        official_url=url,
    )
    _install_research_service(
        research_client,
        FakeWebSearcher(),
        FakePageReader(
            {
                url: _public_page(
                    url,
                    "Eligibility: applicants must provide their nationality and select an exchange term. Year of study is also listed.",
                )
            }
        ),
    )

    started = _start_research(client, session_id, ["candidate-follow-up"])
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["phase"] == "follow_up"
    assert job["missing_facts"] == ["nationality"]
    assert [item["field"] for item in job["missing_fields"]] == ["nationality"]
    assert all(item["candidate_id"] == "candidate-follow-up" for item in job["missing_fields"])
    assert all(item["citations"][0]["url"] == url for item in job["missing_fields"])
    assert job["source_coverage"]["pages"][0]["readable"] is True
    assert job["source_coverage"]["pages"][0]["approval_status"] == "approved"
    assert state.phase == "follow_up"
    assert state.pending_field == "nationality"
    assert state.unresolved == ["nationality"]
    assert state.pending_question.count("？") + state.pending_question.count("?") == 1


def test_research_uses_evaluator_for_missing_gpa_scale_and_test_sections(research_client):
    client, store = research_client
    session_id = _new_session(client)
    now = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    url = "https://complete-facts.example.edu/exchange/requirements"
    requirements = [
        Requirement(
            side="host",
            field="grade",
            operator="gte",
            value={"minimum": 3.0, "scale": "4.3"},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url=url,
                excerpt="Minimum GPA: 3.0/4.3.",
                observed_at=now.isoformat(),
            ),
        ),
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": "IELTS", "score": 6.5, "sections": {"Reading": 6.0}},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url=url,
                excerpt="IELTS overall 6.5, Reading 6.0.",
                observed_at=now.isoformat(),
            ),
        ),
    ]
    _confirm_summary(
        store,
        session_id,
        facts=ProfileFacts(
            home_institution="Home University",
            grade=3.5,
            language_tests=[
                {"exam": "IELTS", "score": 7.0, "sections": {"Listening": 7.0}}
            ],
        ),
    )
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-complete-facts"],
        official_url=url,
        requirements=requirements,
    )
    page = _seed_shared_page(
        store,
        school_id="complete-facts-school",
        url=url,
        topic="condition",
        fetched_at=now.isoformat(),
        text="Minimum GPA: 3.0/4.3. IELTS overall 6.5, Reading 6.0.",
    )
    _approve_page(store, session_id, "candidate-complete-facts", page)
    _install_research_service(
        research_client, FakeWebSearcher(), FakePageReader(), now=lambda: now
    )

    started = _start_research(client, session_id, ["candidate-complete-facts"])
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["phase"] == "follow_up"
    assert [item["field"] for item in job["missing_fields"]] == [
        "grade_scale",
        "language_tests",
    ]
    assert job["missing_facts"] == ["grade_scale", "language_tests"]
    assert state.phase == "follow_up"
    assert state.pending_field == "grade_scale"
    assert state.pending_prompts
    assert state.pending_prompts[0].requirement.field == "grade"
    assert state.unresolved == ["grade_scale", "language_tests"]


def test_structured_official_rules_can_request_optional_school_study_year_and_term(research_client):
    client, store = research_client
    session_id = _new_session(client)
    now = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    url = "https://source-facts.example.edu/exchange/requirements"
    source = Evidence(
        kind="host_web", title="Exchange Requirements", url=url,
        excerpt="Home University applicants in year 3 may apply for Fall 2027.",
        observed_at=now.isoformat(),
    )
    requirements = [
        Requirement(side="host", field="home_institution", operator="eq", value="Home University", evidence=source),
        Requirement(side="host", field="year", operator="gte", value=3, evidence=source),
        Requirement(side="host", field="term", operator="eq", value="Fall 2027", evidence=source),
    ]
    _confirm_summary(
        store, session_id,
        facts=ProfileFacts(major="Computer Science", degree="Bachelor", departure_year=2027),
    )
    _add_reviewed_candidates(
        store, session_id, ["candidate-typed-optional"],
        official_url=url, requirements=requirements,
    )
    page = _seed_shared_page(
        store, school_id="typed-optional-school", url=url, topic="condition",
        fetched_at=now.isoformat(), text=source.excerpt,
    )
    _approve_page(store, session_id, "candidate-typed-optional", page)
    _install_research_service(research_client, FakeWebSearcher(), FakePageReader(), now=lambda: now)

    started = _start_research(client, session_id, ["candidate-typed-optional"])
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["phase"] == "follow_up"
    assert {item["field"] for item in job["missing_fields"]} == {
        "home_institution", "year", "term",
    }
    assert {prompt.field for prompt in state.pending_prompts} == {
        "home_institution", "year", "term",
    }
    assert all(prompt.requirement is not None for prompt in state.pending_prompts)


def test_toefl_rule_prompt_is_carried_into_advisor_state(research_client):
    client, store = research_client
    session_id = _new_session(client)
    now = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    url = "https://toefl.example.edu/exchange/requirements"
    requirement = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "TOEFL", "score": 100},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url=url,
            excerpt="TOEFL iBT 100 or higher is required.",
            observed_at=now.isoformat(),
        ),
    )
    ielts_requirement = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "IELTS", "score": 6.5, "sections": {"Reading": 6.0}},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url=url,
            excerpt="IELTS overall 6.5 and Reading 6.0 are required.",
            observed_at=now.isoformat(),
        ),
    )
    _confirm_summary(
        store,
        session_id,
        facts=ProfileFacts(home_institution="Home University"),
    )
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-toefl-prompt"],
        official_url=url,
        requirements=[requirement, ielts_requirement],
    )
    page = _seed_shared_page(
        store,
        school_id="toefl-school",
        url=url,
        topic="condition",
        fetched_at=now.isoformat(),
        text="TOEFL iBT 100 or higher and IELTS overall 6.5 with Reading 6.0 are required.",
    )
    _approve_page(store, session_id, "candidate-toefl-prompt", page)
    _install_research_service(
        research_client, FakeWebSearcher(), FakePageReader(), now=lambda: now
    )

    started = _start_research(client, session_id, ["candidate-toefl-prompt"])
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["phase"] == "follow_up"
    assert job["missing_fields"][0]["requirement"]["value"]["exam"] == "TOEFL"
    assert [
        prompt.requirement.value["exam"] for prompt in state.pending_prompts
    ] == ["TOEFL", "IELTS"]
    assert state.pending_prompts[0].requirement.value["exam"] == "TOEFL"
    assert "TOEFL" in state.pending_question


def test_source_approval_rechecks_structured_rules_for_missing_profile_details(research_client):
    client, store = research_client
    session_id = _new_session(client)
    now = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
    url = "https://approval-facts.example.edu/exchange/requirements"
    requirements = [
        Requirement(
            side="host",
            field="grade",
            operator="gte",
            value={"minimum": 3.0, "scale": "4.3"},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url=url,
                excerpt="Minimum GPA: 3.0/4.3.",
                observed_at=now.isoformat(),
            ),
        ),
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": "IELTS", "score": 6.5, "sections": {"Reading": 6.0}},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url=url,
                excerpt="IELTS overall 6.5, Reading 6.0.",
                observed_at=now.isoformat(),
            ),
        ),
    ]
    _confirm_summary(
        store,
        session_id,
        facts=ProfileFacts(
            home_institution="Home University",
            grade=3.5,
            language_tests=[{"exam": "IELTS", "score": 7.0}],
        ),
    )
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-approval-facts"],
        requirements=requirements,
    )
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange Requirements", "url": url}]),
        FakePageReader(
            {
                url: _public_page(
                    url,
                    "Minimum GPA: 3.0/4.3. IELTS overall 6.5, Reading 6.0.",
                )
            }
        ),
        now=lambda: now,
    )

    started = _start_research(client, session_id, ["candidate-approval-facts"])
    pending = _get_job(client, session_id, started["job_id"])
    assert pending["phase"] == "research"
    assert pending["missing_fields"] == []

    approval = client.put(
        f"/api/sessions/{session_id}/advisor/sources/candidate-approval-facts",
        json={"canonical_url": url, "decision": "approve"},
    )
    assert approval.status_code == 200, approval.text

    complete = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))
    assert complete["phase"] == "follow_up"
    assert [item["field"] for item in complete["missing_fields"]] == [
        "grade_scale",
        "language_tests",
    ]
    assert state.phase == "follow_up"
    assert state.pending_field == "grade_scale"
    assert state.pending_prompts
    assert state.pending_prompts[0].requirement.field == "grade"
    assert state.unresolved == ["grade_scale", "language_tests"]


def test_unapproved_web_text_cannot_trigger_follow_up_until_source_is_approved(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    _add_reviewed_candidates(store, session_id, ["candidate-web-follow-up"])
    url = "https://web-follow-up.example.edu/exchange"
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Eligibility", "url": url}]),
        FakePageReader(
            {
                url: _public_page(
                    url,
                    "Eligibility: applicants must hold citizenship in an eligible country.",
                )
            }
        ),
    )

    started = _start_research(client, session_id, ["candidate-web-follow-up"])
    pending = _get_job(client, session_id, started["job_id"])
    assert pending["phase"] == "research"
    assert pending["missing_facts"] == []

    approved = client.put(
        f"/api/sessions/{session_id}/advisor/sources/candidate-web-follow-up",
        json={"canonical_url": url, "decision": "approve"},
    )

    assert approved.status_code == 200, approved.text
    complete = _get_job(client, session_id, started["job_id"])
    assert complete["phase"] == "follow_up"
    assert complete["missing_facts"] == ["nationality"]


class FakeEmbeddingProvider:
    model_version = "test-embedding-v1"

    def __init__(self, *, fail=False):
        self.fail = fail
        self.batches: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(list(texts))
        if self.fail:
            raise RuntimeError("embedding service unavailable")
        vocabulary = (
            "first", "second", "third", "budget", "course", "travel", "quota",
            "program", "tuition", "updated", "stale", "fresh", "private", "shared",
        )
        vectors = []
        for text in texts:
            lowered = text.casefold()
            vector = [float(lowered.count(token)) for token in vocabulary]
            if not any(vector):
                vector[0] = 1.0
            vectors.append(vector)
        return vectors


def _load_retrieval_service():
    module = import_module("exangent.services.retrieval")
    service_type = getattr(module, "RetrievalService", None)
    error_type = getattr(module, "RetrievalError", None)
    assert service_type is not None, "Task 4 RetrievalService has not been implemented"
    assert error_type is not None, "Task 4 retrieval errors have not been implemented"
    return service_type, error_type


def _add_indexable_candidate(
    store: Store,
    session_id: str,
    candidate_id: str,
    source_text: str,
    *,
    page: int = 2,
    program_id: str | None = None,
    country: str = "Exampleland",
) -> dict:
    document = store.add_document(
        session_id, f"{candidate_id}.pdf", f"PDF fixture for {candidate_id}".encode()
    )
    candidate = {
        "id": candidate_id,
        "name": "Example University",
        "document_id": document["id"],
        "source_filename": document["filename"],
        "source_page": page,
        "country": country,
        "program": source_text,
        "program_id": program_id or candidate_id,
        "quota": "",
        "language_text": "",
        "notes_text": "",
        "home_reviewed": True,
        "raw_cells": {"Partner program": source_text},
    }
    store.save_candidates(session_id, document["id"], [candidate])
    store.set_document_analysis(session_id, document["id"], "reviewed", [])
    return candidate


def _retrieval(research_client, embeddings, *, now=None):
    _client, store = research_client
    service_type, error_type = _load_retrieval_service()
    return service_type(store, embeddings, now=now), error_type


def _approve_page(store: Store, session_id: str, candidate_id: str, page: dict) -> dict:
    return store.confirm_candidate_source(session_id, candidate_id, page["id"])


def test_retrieval_keeps_private_pdf_vectors_isolated_by_session(research_client):
    client, store = research_client
    first_session = _new_session(client)
    second_session = _new_session(client)
    first = _add_indexable_candidate(store, first_session, "candidate-first-private", "first private program")
    second = _add_indexable_candidate(store, second_session, "candidate-second-private", "second private program")
    service, _ = _retrieval(research_client, FakeEmbeddingProvider())

    first_results = service.retrieve(first_session, "first")
    second_results = service.retrieve(second_session, "second")

    assert first_results
    assert second_results
    assert all(result["candidate_id"] == first["id"] for result in first_results)
    assert all("second private program" not in result["excerpt"] for result in first_results)
    assert all(result["candidate_id"] == second["id"] for result in second_results)
    evidence = first_results[0]
    assert evidence["kind"] == "home_pdf"
    assert evidence["document_id"] == first["document_id"]
    assert evidence["program_id"] == first["id"]
    assert evidence["page"] == 2
    assert evidence["evidence_id"]
    assert evidence["retrieved_at"]
    assert evidence["version_at"]


def test_session_deletion_removes_private_vectors_and_keeps_shared_page_vectors(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(
        store, session_id, "candidate-delete-vectors", "private exchange program"
    )
    page = _seed_shared_page(
        store,
        school_id="shared-survives-deletion",
        url="https://shared.example.edu/exchange",
        text="Reusable official exchange information.",
    )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)
    service.index_private_pdf(session_id, candidate)
    service.index_shared_page(page)

    store.delete_session(session_id)

    with sqlite3.connect(store.db_path) as db:
        private_count = db.execute(
            "SELECT COUNT(*) FROM private_pdf_vectors WHERE session_id=?", (session_id,)
        ).fetchone()[0]
    shared_vectors = store.get_shared_page_vectors([page["id"]], embeddings.model_version)
    assert private_count == 0
    assert len(shared_vectors) == 1


def test_shared_page_is_embedded_once_for_same_content_and_model(research_client):
    _client, store = research_client
    page = _seed_shared_page(
        store,
        school_id="example-school",
        url="https://example.edu/exchange",
        text="Official shared page with course information.",
    )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    service.index_shared_page(page)
    service.index_shared_page(page)

    vectors = store.get_shared_page_vectors([page["id"]], embeddings.model_version)
    assert len(vectors) == 1
    assert sum(len(batch) for batch in embeddings.batches) == 1


def test_shared_page_chunks_preserve_exact_text_spans(research_client):
    _client, store = research_client
    source_text = ("Course details and tuition. " * 80).rstrip()
    page = _seed_shared_page(
        store,
        school_id="chunked-school",
        url="https://chunked.example.edu/exchange",
        text=source_text,
    )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    vectors = service.index_shared_page(page)

    assert len(vectors) > 1
    assert all(
        vector["excerpt"] == source_text[vector["start_char"] : vector["end_char"]]
        for vector in vectors
    )


def test_retrieval_returns_cited_shared_evidence_after_session_approval(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(
        store, session_id, "candidate-approved-page", "Partner program: course available."
    )
    now = datetime(2026, 11, 15, tzinfo=UTC)
    page = _seed_shared_page(
        store,
        school_id="approved-school",
        url="https://approved.example.edu/exchange",
        text="Official course information, tuition, and application details.",
        fetched_at=now.isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], page)
    service, _ = _retrieval(
        research_client,
        FakeEmbeddingProvider(),
        now=lambda: now + timedelta(minutes=1),
    )

    results = service.retrieve(session_id, "course tuition", candidate_id=candidate["id"])

    assert {item["kind"] for item in results} == {"home_pdf", "host_web"}
    evidence = next(item for item in results if item["kind"] == "host_web")
    assert evidence["kind"] == "host_web"
    assert evidence["candidate_id"] == candidate["id"]
    assert evidence["excerpt"] == page["public_text"]
    assert evidence["url"] == page["canonical_url"]
    assert evidence["start_char"] == 0
    assert evidence["end_char"] == len(page["public_text"])
    assert evidence["retrieved_at"]
    assert evidence["version_at"] == page["fetched_at"]
    assert evidence["evidence_id"]


def test_new_shared_page_version_gets_its_own_embedding(research_client):
    _client, store = research_client
    url = "https://versioned.example.edu/exchange"
    first = _seed_shared_page(
        store,
        school_id="versioned-school",
        url=url,
        text="First official course page.",
    )
    updated = _seed_shared_page(
        store,
        school_id="versioned-school",
        url=url,
        text="Updated official course page.",
    )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    service.index_shared_page(first)
    service.index_shared_page(updated)

    assert first["id"] != updated["id"]
    assert len(store.get_shared_page_vectors([first["id"], updated["id"]], embeddings.model_version)) == 2
    assert sum(len(batch) for batch in embeddings.batches) == 2


def test_duplicate_private_program_indexing_is_idempotent(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-duplicate", "first course program")
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    service.index_private_pdf(session_id, candidate)
    service.index_private_pdf(session_id, candidate)

    vectors = store.get_private_pdf_vectors(session_id, [candidate["id"]], embeddings.model_version)
    assert len(vectors) == 1
    assert sum(len(batch) for batch in embeddings.batches) == 1


def test_distinct_pdf_rows_with_duplicate_program_ids_keep_distinct_evidence(research_client):
    client, store = research_client
    session_id = _new_session(client)
    first = _add_indexable_candidate(
        store,
        session_id,
        "candidate-shared-program-a",
        "first version of partner listing",
        program_id="same-program-id",
    )
    second = _add_indexable_candidate(
        store,
        session_id,
        "candidate-shared-program-b",
        "second version of partner listing",
        program_id="same-program-id",
    )
    service, _ = _retrieval(research_client, FakeEmbeddingProvider())

    results = service.retrieve(session_id, "partner listing")

    assert {item["candidate_id"] for item in results} == {first["id"], second["id"]}
    assert {item["program_id"] for item in results} == {"same-program-id"}


def test_retrieval_can_filter_by_candidate_id(research_client):
    client, store = research_client
    session_id = _new_session(client)
    first = _add_indexable_candidate(store, session_id, "candidate-filter-first", "first course")
    second = _add_indexable_candidate(store, session_id, "candidate-filter-second", "second travel")
    service, _ = _retrieval(research_client, FakeEmbeddingProvider())

    results = service.retrieve(session_id, "program", candidate_id=first["id"])

    assert results
    assert all(result["candidate_id"] == first["id"] for result in results)
    assert all(result["candidate_id"] != second["id"] for result in results)


def test_nearby_country_retrieval_is_candidate_scoped_and_versioned(research_client):
    client, store = research_client
    session_id = _new_session(client)
    germany = _add_indexable_candidate(
        store, session_id, "candidate-germany", "Partner program", country="Germany"
    )
    japan = _add_indexable_candidate(
        store, session_id, "candidate-japan", "Partner program", country="Japan"
    )
    service, _ = _retrieval(research_client, FakeEmbeddingProvider())

    results = service.retrieve(session_id, "附近國家有哪些？")
    filtered = service.retrieve(
        session_id, "鄰近國家有哪些？", candidate_id=germany["id"]
    )

    assert len(results) == 2
    assert {item["candidate_id"] for item in results} == {germany["id"], japan["id"]}
    assert all(item["kind"] == "geo_reference" for item in results)
    germany_evidence = next(item for item in results if item["candidate_id"] == germany["id"])
    assert "Austria (AUT)" in germany_evidence["excerpt"]
    assert "粗略陸地鄰接代理" in germany_evidence["excerpt"]
    assert "不代表校區所在地或距離" in germany_evidence["excerpt"]
    assert "不代表實際可抵達" in germany_evidence["excerpt"]
    assert germany_evidence["dataset_name"] == "Natural Earth Admin 0 Countries 1:50m"
    assert germany_evidence["dataset_version"] == "5.1.1"
    assert len(germany_evidence["source_sha256"]) == 64
    assert germany_evidence["approximation_label"] == "rough_land_adjacency_proxy"
    assert [item["candidate_id"] for item in filtered] == [germany["id"]]


def test_non_regional_question_does_not_add_geography_evidence(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(
        store, session_id, "candidate-germany-pdf", "Partner program exchange", country="Germany"
    )
    service, _ = _retrieval(research_client, FakeEmbeddingProvider())

    results = service.retrieve(session_id, "partner program", candidate_id=candidate["id"])

    assert results
    assert all(item["kind"] == "home_pdf" for item in results)


def test_retrieval_omits_unapproved_and_stale_shared_pages(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(store, session_id, "candidate-unapproved", "")
    stale_candidate = _add_indexable_candidate(store, session_id, "candidate-stale", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    unapproved = _seed_shared_page(
        store,
        school_id="unapproved-school",
        url="https://unapproved.example.edu/exchange",
        text="Fresh but unapproved public course information.",
        fetched_at=now.isoformat(),
    )
    stale = _seed_shared_page(
        store,
        school_id="stale-school",
        url="https://stale.example.edu/exchange",
        text="Stale approved public course information.",
        fetched_at=(now - timedelta(days=31)).isoformat(),
    )
    _approve_page(store, session_id, stale_candidate["id"], stale)
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings, now=lambda: now)
    service.index_shared_page(unapproved)
    service.index_shared_page(stale)

    results = service.retrieve(session_id, "course")

    assert results == []
    assert store.get_shared_page_vectors([unapproved["id"], stale["id"]], embeddings.model_version)


def test_retrieval_returns_empty_without_embedding_when_no_evidence_exists(research_client):
    client, _store = research_client
    session_id = _new_session(client)
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    assert service.retrieve(session_id, "course") == []
    assert embeddings.batches == []


def test_retrieval_reports_embedding_failure_without_saving_partial_vectors(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-embed-failure", "first private program")
    embeddings = FakeEmbeddingProvider(fail=True)
    service, error_type = _retrieval(research_client, embeddings)

    with pytest.raises(error_type) as error:
        service.index_private_pdf(session_id, candidate)

    assert error.value.code == "embedding_unavailable"
    assert store.get_private_pdf_vectors(session_id, [candidate["id"]], embeddings.model_version) == []


def test_retrieval_reindexes_private_rows_after_review_edits(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-edited", "first program")
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)
    before = service.retrieve(session_id, "first")
    edited = {**candidate, "program": "second program", "raw_cells": {"Partner program": "second program"}}
    store.save_document_review(session_id, candidate["document_id"], [edited], [], [])

    after = service.retrieve(session_id, "second")

    assert before and after
    assert "first program" in before[0]["excerpt"]
    assert "second program" in after[0]["excerpt"]
    # Each pass embeds one query; the source row is embedded once initially
    # and once after the reviewed row changes.
    assert sum(len(batch) for batch in embeddings.batches) == 4


def test_new_shared_page_version_needs_its_own_session_approval(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-version-approval", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    url = "https://version-approval.example.edu/exchange"
    first = _seed_shared_page(
        store,
        school_id="version-approval-school",
        url=url,
        text="First fresh official page.",
        fetched_at=now.isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], first)
    updated = _seed_shared_page(
        store,
        school_id="version-approval-school",
        url=url,
        text="Updated fresh official page.",
        fetched_at=(now + timedelta(minutes=1)).isoformat(),
    )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings, now=lambda: now + timedelta(minutes=2))
    service.index_shared_page(first)
    service.index_shared_page(updated)

    assert store.get_usable_page(session_id, candidate["id"], "general", now + timedelta(minutes=2)) is None
    assert service.retrieve(session_id, "official", candidate_id=candidate["id"]) == []


def test_approval_for_an_old_page_version_does_not_authorize_new_content(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-exact-version", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    url = "https://exact-version.example.edu/exchange"
    old_page = _seed_shared_page(
        store,
        school_id="exact-version-school",
        url=url,
        text="Previously approved official requirements.",
        fetched_at=now.isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], old_page)
    new_page = _seed_shared_page(
        store,
        school_id="exact-version-school",
        url=url,
        text="Changed official requirements.",
        fetched_at=(now + timedelta(minutes=1)).isoformat(),
    )

    usable = store.get_usable_page(
        session_id, candidate["id"], "general", now + timedelta(minutes=2)
    )

    assert usable is None
    assert new_page["id"] != old_page["id"]


class FakeGroundedAnswerGenerator:
    def __init__(self, *, claim=None, citation_ids=None, error=None):
        self.claim = claim
        self.citation_ids = citation_ids
        self.error = error
        self.calls: list[dict] = []

    def generate(self, question: str, evidence: list[dict]) -> dict:
        self.calls.append({"question": question, "evidence": evidence})
        if self.error:
            raise self.error
        ids = self.citation_ids if self.citation_ids is not None else [evidence[0]["evidence_id"]]
        return {"claims": [{"text": self.claim or evidence[0]["excerpt"], "evidence_ids": ids}]}


def _load_answering_service():
    module = import_module("exangent.services.answering")
    service_type = getattr(module, "AnsweringService", None)
    error_type = getattr(module, "AnsweringError", None)
    assert service_type is not None, "Task 5 AnsweringService has not been implemented"
    assert error_type is not None, "Task 5 answer errors have not been implemented"
    return service_type, error_type


def _answering(research_client, generator, *, now=None, summary_provider=None):
    _client, store = research_client
    retrieval_type, _error_type = _load_retrieval_service()
    answering_type, error_type = _load_answering_service()
    retrieval_service = retrieval_type(store, FakeEmbeddingProvider(), now=now)
    return answering_type(
        store,
        retrieval_service=retrieval_service,
        answer_generator=generator,
        summary_provider=summary_provider,
    ), error_type


def test_answer_returns_private_pdf_page_citation(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(store, session_id, "candidate-answer-pdf", "Country: Japan; GPA: 2.8")
    generator = FakeGroundedAnswerGenerator(claim="Country: Japan; GPA: 2.8")
    service, _ = _answering(research_client, generator)

    result = service.answer(session_id, "What does the PDF say?")

    assert result["insufficient_evidence"] is False
    assert len(result["citations"]) == 1
    citation = result["citations"][0]
    assert citation["kind"] == "home_pdf"
    assert citation["page"] == 2
    assert citation["document_id"]
    assert "[1]" in result["answer"]
    assert citation["label"] == 1


def test_nearby_country_answer_citation_keeps_bounded_source_metadata(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(
        store, session_id, "candidate-answer-germany", "Partner program", country="Germany"
    )
    service, _ = _answering(research_client, FakeGroundedAnswerGenerator())

    result = service.answer(session_id, "德國附近國家有哪些？")

    assert result["insufficient_evidence"] is False
    citation = result["citations"][0]
    assert citation["kind"] == "geo_reference"
    assert citation["dataset_name"] == "Natural Earth Admin 0 Countries 1:50m"
    assert citation["dataset_version"] == "5.1.1"
    assert len(citation["source_sha256"]) == 64
    assert citation["approximation_label"] == "rough_land_adjacency_proxy"
    assert citation["interpretation_scope"] == "informational_only_not_eligibility"
    assert "簽證" in citation["excerpt"]


def test_answer_returns_approved_official_url_citation(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-answer-web", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    page = _seed_shared_page(
        store,
        school_id="answer-web-school",
        url="https://answer.example.edu/exchange",
        text="Official exchange students may enroll in English courses.",
        fetched_at=now.isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], page)
    generator = FakeGroundedAnswerGenerator(claim="Official exchange students may enroll in English courses.")
    service, _ = _answering(research_client, generator, now=lambda: now + timedelta(minutes=1))

    result = service.answer(session_id, "Which courses are available?", candidate["id"])

    citation = result["citations"][0]
    assert citation["kind"] == "host_web"
    assert citation["url"] == page["canonical_url"]
    assert citation["excerpt"] == page["public_text"]
    assert "[1]" in result["answer"]
    assert citation["label"] == 1


def test_optional_extractive_summary_links_back_to_original_web_span(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-answer-summary", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    text = "Official exchange courses are taught in English. Tuition is separate."
    page = _seed_shared_page(
        store,
        school_id="answer-summary-school",
        url="https://summary.example.edu/exchange",
        text=text,
        fetched_at=now.isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], page)

    class FakePublicSummarizer:
        def summarize_public_text(self, excerpt, *, max_sentences=3):
            assert max_sentences == 3
            start = excerpt.index("Tuition")
            sentence = "Tuition is separate."
            return [{"text": sentence, "offset": start, "length": len(sentence)}]

    generator = FakeGroundedAnswerGenerator(claim="Official exchange courses are taught in English.")
    service, _ = _answering(
        research_client,
        generator,
        now=lambda: now + timedelta(minutes=1),
        summary_provider=FakePublicSummarizer(),
    )

    result = service.answer(session_id, "How is tuition handled?", candidate["id"])

    citation = result["citations"][0]
    summary = citation["display_summary"]
    sentence = summary["sentences"][0]
    assert summary["is_display_aid"] is True
    assert text[sentence["start_char"] : sentence["end_char"]] == sentence["text"]
    assert citation["url"] == page["canonical_url"]
    assert result["answer"].startswith("Official exchange courses are taught in English.")


def test_answer_refuses_when_retrieval_has_no_evidence(research_client):
    client, _store = research_client
    session_id = _new_session(client)
    generator = FakeGroundedAnswerGenerator()
    service, _ = _answering(research_client, generator)

    result = service.answer(session_id, "Can I get a visa?")

    assert result == {
        "answer": "證據不足：目前核准的文件與學校資料沒有足夠資訊回答這個問題。",
        "citations": [],
        "insufficient_evidence": True,
    }
    assert generator.calls == []


def test_answer_rejects_fabricated_evidence_ids(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(store, session_id, "candidate-fabricated-citation", "Partner program: exchange")
    generator = FakeGroundedAnswerGenerator(
        claim="You are guaranteed admission.", citation_ids=["pdf:made-up-id"]
    )
    service, _ = _answering(research_client, generator)

    result = service.answer(session_id, "Am I guaranteed admission?")

    assert result["insufficient_evidence"] is True
    assert result["answer"].startswith("證據不足：")
    assert result["citations"] == []
    assert "guaranteed admission" not in result["answer"]


def test_answer_rejects_unsupported_claim_even_when_evidence_id_is_valid(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(
        store,
        session_id,
        "candidate-unsupported-claim",
        "Partner program: exchange",
    )
    generator = FakeGroundedAnswerGenerator(
        claim="You are guaranteed admission."
    )
    service, _ = _answering(research_client, generator)

    result = service.answer(session_id, "Am I guaranteed admission?")

    assert result["insufficient_evidence"] is True
    assert result["citations"] == []
    assert "guaranteed admission" not in result["answer"]


def test_answer_does_not_use_stale_approved_page(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-answer-stale", "")
    now = datetime(2026, 11, 15, tzinfo=UTC)
    stale = _seed_shared_page(
        store,
        school_id="answer-stale-school",
        url="https://stale-answer.example.edu/exchange",
        text="Old application deadline information.",
        fetched_at=(now - timedelta(days=31)).isoformat(),
    )
    _approve_page(store, session_id, candidate["id"], stale)
    generator = FakeGroundedAnswerGenerator()
    service, _ = _answering(research_client, generator, now=lambda: now)

    result = service.answer(session_id, "What is the deadline?")

    assert result["insufficient_evidence"] is True
    assert result["citations"] == []
    assert generator.calls == []


def test_answer_generation_isolated_to_requested_session(research_client):
    client, store = research_client
    first_session = _new_session(client)
    second_session = _new_session(client)
    _add_indexable_candidate(store, first_session, "candidate-answer-first", "First session private GPA rule")
    _add_indexable_candidate(store, second_session, "candidate-answer-second", "Second session private GPA rule")
    generator = FakeGroundedAnswerGenerator()
    service, _ = _answering(research_client, generator)

    result = service.answer(first_session, "What does my PDF say?")

    evidence = generator.calls[0]["evidence"]
    assert result["citations"]
    assert all(item["candidate_id"] == "candidate-answer-first" for item in evidence)
    assert all("Second session" not in item["excerpt"] for item in evidence)


def test_answer_propagates_sanitized_azure_failure(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _add_indexable_candidate(store, session_id, "candidate-answer-failure", "Private exchange program")
    generator = FakeGroundedAnswerGenerator(error=RuntimeError("secret service response"))
    service, error_type = _answering(research_client, generator)

    with pytest.raises(error_type) as error:
        service.answer(session_id, "Summarize my options")

    assert error.value.code == "azure_unavailable"
    assert "secret service response" not in str(error.value)


def test_research_skips_drive_material_url_and_searches_for_host_page(research_client):
    client, store = research_client
    session_id = _new_session(client)
    _confirm_summary(store, session_id)
    drive_url = "https://drive.google.com/drive/folders/school-materials"
    host_url = "https://partner-university.example.edu/exchange"
    _add_reviewed_candidates(
        store,
        session_id,
        ["candidate-drive-material"],
        names=["Partner University"],
        official_url=drive_url,
    )
    reader = FakePageReader({host_url: _public_page(host_url, "Exchange course information.")})
    _install_research_service(
        research_client,
        FakeWebSearcher([{"title": "Exchange programme", "url": host_url}]),
        reader,
    )

    started = _start_research(client, session_id, ["candidate-drive-material"])
    job = _get_job(client, session_id, started["job_id"])

    assert job["outcomes"][0]["sources"][0]["canonical_url"] == host_url
    assert drive_url not in reader.urls
    assert reader.urls == [host_url]


def test_retrieval_omits_legacy_approved_drive_material(research_client):
    client, store = research_client
    session_id = _new_session(client)
    candidate = _add_indexable_candidate(store, session_id, "candidate-legacy-drive", "")
    drive_url = "https://drive.google.com/file/d/old-school-facts/view"
    page = _seed_shared_page(
        store,
        school_id="exampleland:example-university",
        url=drive_url,
        text="This Drive folder describes the school.",
    )
    store.link_candidate_source(
        {
            "session_id": session_id,
            "candidate_id": candidate["id"],
            "page_id": page["id"],
            "approval_status": "pending",
        }
    )
    with store._db() as db:
        db.execute(
            "UPDATE session_candidate_sources SET approval_status='approved', "
            "provenance='session_user_confirmation', authorized_at=? "
            "WHERE session_id=? AND candidate_id=? AND page_id=?",
            (datetime.now(UTC).isoformat(), session_id, candidate["id"], page["id"]),
        )
    embeddings = FakeEmbeddingProvider()
    service, _ = _retrieval(research_client, embeddings)

    assert service.retrieve(session_id, "school information") == []
