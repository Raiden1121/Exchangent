import socket
from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest
from fastapi.testclient import TestClient

from exangent import config
from exangent.adapters.store import ResearchJobConflict, Store
from exangent.api.main import app
from exangent.config import Settings
from exangent.domain.models import AdvisorState, ConfirmedPreference, ProfileFacts


@pytest.fixture
def research_client(tmp_path, monkeypatch):
    store = Store(tmp_path / "research.sqlite", tmp_path / "uploads")
    old_store = getattr(app.state, "store", None)
    old_service = getattr(app.state, "web_research_service", None)
    app.state.store = store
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


def _confirm_summary(store: Store, session_id: str) -> None:
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="review",
            summary_revision=1,
            confirmed_facts=ProfileFacts(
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
) -> None:
    document = store.add_document(session_id, "partners.pdf", b"public candidate list")
    store.save_candidates(
        session_id,
        document["id"],
        [
            {
                "id": candidate_id,
                "name": names[index] if names else f"Partner University {index}",
                "country": "Exampleland",
                "program": f"Program {index}",
                "home_reviewed": home_reviewed,
                "official_url": official_url,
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
            "title": "Official school page",
        }
    ]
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
    url = "https://follow-up.example.edu/exchange"
    _add_reviewed_candidates(store, session_id, ["candidate-follow-up"], official_url=url)
    _install_research_service(
        research_client,
        FakeWebSearcher(),
        FakePageReader(
            {
                url: _public_page(
                    url,
                    "Eligibility: applicants must provide their nationality and select an exchange term.",
                )
            }
        ),
    )

    started = _start_research(client, session_id, ["candidate-follow-up"])
    job = _get_job(client, session_id, started["job_id"])
    state = AdvisorState.model_validate(store.get_advisor_state(session_id))

    assert job["phase"] == "follow_up"
    assert job["missing_facts"] == ["nationality", "term"]
    assert state.phase == "follow_up"
    assert state.pending_field == "nationality"
    assert state.pending_question.count("？") + state.pending_question.count("?") == 1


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
