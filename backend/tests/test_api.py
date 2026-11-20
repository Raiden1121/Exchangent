import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Lock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from exangent import config
from exangent.adapters.azure import document_intelligence, openai_client
from exangent.adapters.azure.language import AzureLanguageAnalyzer
from exangent.adapters.store import Store
from exangent.api import main as api_main
from exangent.api.main import app
from exangent.config import Settings


def _test_settings(azure_enabled: bool = False) -> Settings:
    return Settings.model_construct(
        azure_enabled=azure_enabled,
        azure_document_intelligence_endpoint="",
        azure_document_intelligence_key="",
        azure_language_endpoint="",
        azure_language_key="",
        azure_openai_endpoint="",
        azure_openai_key="",
        azure_chat_deployment="",
        azure_embedding_deployment="",
        azure_foundry_project_endpoint="",
    )


def _enabled_test_settings() -> Settings:
    return _test_settings(azure_enabled=True).model_copy(
        update={
            "azure_document_intelligence_endpoint": "https://di.example.test",
            "azure_document_intelligence_key": "local-test-key",
        }
    )


@pytest.fixture
def session_client(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    previous_store = getattr(app.state, "store", None)
    app.state.store = store
    monkeypatch.setattr(config, "get_settings", lambda: _test_settings())
    try:
        with TestClient(app) as client:
            yield client, store
    finally:
        app.state.store = previous_store


def test_create_session_returns_id_and_expiry(session_client):
    client, _ = session_client

    response = client.post("/api/sessions")

    assert response.status_code == 201
    body = response.json()
    UUID(body["id"])
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert expires_at.tzinfo is not None
    remaining = expires_at - datetime.now(UTC)
    assert 23 * 60 * 60 < remaining.total_seconds() <= 24 * 60 * 60


def test_unknown_session_is_404(session_client):
    client, _ = session_client

    response = client.delete("/api/sessions/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"detail": "session not found"}


def test_advisor_interview_requires_an_existing_session(session_client):
    client, _ = session_client

    response = client.post("/api/sessions/does-not-exist/advisor/turns", json={})

    assert response.status_code == 404
    assert response.json() == {"detail": "session not found"}


def test_research_endpoint_requires_an_existing_session(session_client):
    client, _ = session_client

    response = client.post(
        "/api/sessions/does-not-exist/advisor/research",
        json={"candidate_ids": ["candidate-1"]},
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "session not found"}


def test_delete_is_scoped_to_the_requested_session(session_client):
    client, store = session_client
    first_session = client.post("/api/sessions").json()["id"]
    second_session = client.post("/api/sessions").json()["id"]
    first_document = store.add_document(first_session, "first.pdf", b"first")
    second_document = store.add_document(second_session, "second.pdf", b"second")
    first_path = store.document_path(first_session, first_document["id"])
    second_path = store.document_path(second_session, second_document["id"])

    response = client.delete(f"/api/sessions/{first_session}")

    assert response.status_code == 204
    assert not store.session_exists(first_session)
    assert not first_path.exists()
    assert store.session_exists(second_session)
    assert store.document_path(second_session, second_document["id"]) == second_path
    assert second_path.exists()


def _seed_session_private_data(store: Store, session_id: str):
    document = store.add_document(session_id, "partners.pdf", b"private PDF bytes")
    candidate_id = f"candidate-{session_id}"
    store.save_candidates(
        session_id,
        document["id"],
        [{"id": candidate_id, "name": "Example University", "home_reviewed": True}],
    )
    store.set_document_analysis(session_id, document["id"], "reviewed", [])
    store.save_profile(session_id, {"major": "Private major"})
    store.create_advisor_state(session_id, {"turn_count": 0, "summary_revision": 1})
    store.save_advisor_turn(
        session_id,
        {
            "question": "What is your major?",
            "raw_text": "private answer",
            "redacted_text": "redacted answer",
            "field": "major",
        },
        {"turn_count": 1, "summary_revision": 1},
        expected_turn_count=0,
    )
    page = store.save_shared_official_page(
        {
            "school_id": "example-university",
            "school_name": "Example University",
            "canonical_url": "https://example.edu/exchange/requirements",
            "topic_class": "condition",
            "fetched_at": datetime.now(UTC),
            "public_text": "Public exchange requirements.",
            "embedding_version": "test-v1",
        }
    )
    store.confirm_candidate_source(session_id, candidate_id, page["id"])
    store.save_private_pdf_vector(
        {
            "session_id": session_id,
            "candidate_id": candidate_id,
            "document_id": document["id"],
            "program_id": candidate_id,
            "page": 1,
            "source_filename": "partners.pdf",
            "title": "Private partner row",
            "excerpt": "Private PDF excerpt.",
            "content_hash": "private-hash",
            "embedding_version": "test-v1",
            "vector": [0.1, 0.2],
            "version_at": datetime.now(UTC).isoformat(),
            "indexed_at": datetime.now(UTC).isoformat(),
        }
    )
    store.save_shared_page_vectors(
        [
            {
                "page_id": page["id"],
                "chunk_index": 0,
                "start_char": 0,
                "end_char": 30,
                "excerpt": "Public exchange requirements.",
                "content_hash": page["content_hash"],
                "embedding_version": "test-v1",
                "vector": [0.3, 0.4],
                "indexed_at": datetime.now(UTC).isoformat(),
            }
        ]
    )
    store.create_research_job(
        session_id,
        {"status": "complete", "phase": "ready", "progress": 100, "summary_revision": 1},
    )
    return document, page


def test_delete_removes_all_private_research_data_and_keeps_public_cache(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document, page = _seed_session_private_data(store, session_id)
    document_path = store.document_path(session_id, document["id"])

    response = client.delete(f"/api/sessions/{session_id}")

    assert response.status_code == 204
    assert not document_path.exists()
    with sqlite3.connect(store.db_path) as db:
        for table in (
            "documents",
            "profiles",
            "candidates",
            "session_candidate_sources",
            "private_pdf_vectors",
            "advisor_states",
            "advisor_turns",
            "research_jobs",
        ):
            assert db.execute(
                f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (session_id,)
            ).fetchone()[0] == 0, table
        assert db.execute(
            "SELECT COUNT(*) FROM shared_official_pages WHERE id=?", (page["id"],)
        ).fetchone()[0] == 1
        assert db.execute(
            "SELECT COUNT(*) FROM shared_page_vectors WHERE page_id=?", (page["id"],)
        ).fetchone()[0] == 1


def test_expired_session_is_purged_while_api_process_remains_running(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document, page = _seed_session_private_data(store, session_id)
    document_path = store.document_path(session_id, document["id"])
    previous_store = getattr(app.state, "store", None)
    app.state.store = store
    monkeypatch.setattr(config, "get_settings", lambda: _test_settings())
    monkeypatch.setattr(api_main, "SESSION_CLEANUP_INTERVAL_SECONDS", 0.01, raising=False)
    try:
        with TestClient(app):
            with sqlite3.connect(store.db_path) as db:
                db.execute(
                    "UPDATE sessions SET created_at=? WHERE id=?",
                    ((datetime.now(UTC) - timedelta(hours=25)).strftime("%Y-%m-%d %H:%M:%S"), session_id),
                )
            deadline = time.monotonic() + 1
            while store.session_exists(session_id) and time.monotonic() < deadline:
                time.sleep(0.01)

        assert not store.session_exists(session_id)
        assert not document_path.exists()
        with sqlite3.connect(store.db_path) as db:
            for table in (
                "documents",
                "profiles",
                "candidates",
                "session_candidate_sources",
                "private_pdf_vectors",
                "advisor_states",
                "advisor_turns",
                "research_jobs",
            ):
                assert db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (session_id,)
                ).fetchone()[0] == 0, table
            assert db.execute(
                "SELECT COUNT(*) FROM shared_official_pages WHERE id=?", (page["id"],)
            ).fetchone()[0] == 1
            assert db.execute(
                "SELECT COUNT(*) FROM shared_page_vectors WHERE page_id=?", (page["id"],)
            ).fetchone()[0] == 1
    finally:
        app.state.store = previous_store


def test_upload_rejects_non_pdf_before_cloud_preflight(session_client, monkeypatch):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", lambda: _test_settings(azure_enabled=True))

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("notice.pdf", b"not a PDF", "application/pdf")},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_pdf"
    assert store.get_documents(session_id) == []


def test_valid_pdf_is_stored_without_cloud_analysis(session_client, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("../../partner-list.pdf", make_pdf(2), "application/pdf")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "awaiting_analysis"
    assert body["candidates"] == []
    assert body["document_id"] == store.get_documents(session_id)[0]["id"]
    assert store.get_documents(session_id)[0]["filename"] == "partner-list.pdf"
    assert store.get_documents(session_id)[0]["page_count"] == 2


def test_document_list_restores_saved_school_rows_for_the_same_session(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document = store.add_document(
        session_id,
        "partners.pdf",
        b"reviewed candidate fixture",
        page_count=2,
    )
    store.save_candidates(
        session_id,
        document["id"],
        [
            {
                "id": "candidate-reviewed",
                "name": "Reviewed University",
                "document_id": document["id"],
                "source_page": 2,
                "country": "Japan",
                "program": "Exchange",
                "home_reviewed": True,
            }
        ],
    )
    store.set_document_analysis(session_id, document["id"], "reviewed", [])

    response = client.get(f"/api/sessions/{session_id}/documents")

    assert response.status_code == 200
    assert response.json()[0]["document_id"] == document["id"]
    assert response.json()[0]["status"] == "reviewed"
    assert response.json()[0]["candidates"][0]["home_reviewed"] is True
    assert "path" not in response.json()[0]


def test_document_list_requires_an_existing_session(session_client):
    client, _store = session_client

    response = client.get("/api/sessions/does-not-exist/documents")

    assert response.status_code == 404


def test_valid_upload_reports_named_missing_azure_service(session_client, monkeypatch, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", lambda: _test_settings(azure_enabled=True))

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("notice.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "azure_document_intelligence_not_configured"
    assert detail["missing"] == [
        "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT",
        "AZURE_DOCUMENT_INTELLIGENCE_KEY",
    ]
    assert store.get_documents(session_id) == []


def test_upload_settings_are_isolated_from_user_azure_environment(
    session_client, monkeypatch, make_pdf
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setenv("AZURE_ENABLED", "true")

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("notice.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "awaiting_analysis"
    assert len(store.get_documents(session_id)) == 1


def test_upload_blocks_unknown_legacy_page_count(session_client, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    store.add_document(session_id, "legacy.pdf", make_pdf(49), page_count=0)

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("new.pdf", make_pdf(2), "application/pdf")},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "existing_document_page_count_unknown"


def _upload_two_concurrently(store, session_id, files, monkeypatch):
    original_get_documents = store.get_documents
    first_reads = 0
    read_lock = Lock()
    both_started = Barrier(2)

    def synchronized_get_documents(requested_session_id):
        nonlocal first_reads
        documents = original_get_documents(requested_session_id)
        if requested_session_id == session_id:
            with read_lock:
                should_wait = first_reads < 2
                if should_wait:
                    first_reads += 1
            if should_wait:
                both_started.wait(timeout=5)
        return documents

    monkeypatch.setattr(store, "get_documents", synchronized_get_documents)

    def upload(file_info):
        filename, content = file_info
        with TestClient(app) as concurrent_client:
            return concurrent_client.post(
                f"/api/sessions/{session_id}/documents",
                files={"file": (filename, content, "application/pdf")},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(upload, file_info) for file_info in files]
        return [future.result(timeout=10) for future in futures]


def test_concurrent_uploads_cannot_exceed_document_limit(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    for page_count in range(1, 5):
        store.add_document(
            session_id,
            f"initial-{page_count}.pdf",
            make_pdf(page_count),
            page_count=page_count,
        )

    responses = _upload_two_concurrently(
        store,
        session_id,
        [("fifth.pdf", make_pdf(5)), ("sixth.pdf", make_pdf(6))],
        monkeypatch,
    )

    assert sorted(response.status_code for response in responses) == [201, 413]
    assert len(store.get_documents(session_id)) == 5


def test_concurrent_uploads_cannot_exceed_page_limit(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    store.add_document(
        session_id,
        "49-pages.pdf",
        make_pdf(49),
        page_count=49,
    )
    second_one_page_pdf = make_pdf(1).replace(b"%PDF-1.4", b"%PDF-1.3", 1)

    responses = _upload_two_concurrently(
        store,
        session_id,
        [("one-a.pdf", make_pdf(1)), ("one-b.pdf", second_one_page_pdf)],
        monkeypatch,
    )

    assert sorted(response.status_code for response in responses) == [201, 413]
    assert sum(doc["page_count"] for doc in store.get_documents(session_id)) == 50


def test_uploaded_pdf_can_only_be_read_from_its_own_session(session_client, make_pdf):
    client, _ = session_client
    first_session = client.post("/api/sessions").json()["id"]
    second_session = client.post("/api/sessions").json()["id"]
    content = make_pdf()
    upload = client.post(
        f"/api/sessions/{first_session}/documents",
        files={"file": ("notice.pdf", content, "application/pdf")},
    )
    document_id = upload.json()["document_id"]

    own_response = client.get(f"/api/sessions/{first_session}/documents/{document_id}/file")
    other_response = client.get(f"/api/sessions/{second_session}/documents/{document_id}/file")

    assert own_response.status_code == 200
    assert own_response.content == content
    assert other_response.status_code == 404


def test_upload_enforces_five_document_limit_per_session(session_client, make_pdf):
    client, _ = session_client
    session_id = client.post("/api/sessions").json()["id"]
    for page_count in range(1, 6):
        response = client.post(
            f"/api/sessions/{session_id}/documents",
            files={
                "file": (
                    f"notice-{page_count}.pdf",
                    make_pdf(page_count),
                    "application/pdf",
                )
            },
        )
        assert response.status_code == 201

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("sixth.pdf", make_pdf(6), "application/pdf")},
    )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "document_limit_exceeded"


def test_upload_enforces_fifty_page_session_limit(session_client, make_pdf):
    client, _ = session_client
    session_id = client.post("/api/sessions").json()["id"]
    first = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("large-notice.pdf", make_pdf(49), "application/pdf")},
    )
    assert first.status_code == 201

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partner-list.pdf", make_pdf(2), "application/pdf")},
    )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "page_limit_exceeded"


def test_enabled_upload_returns_review_drafts_and_deduplicates_analysis(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    calls = []
    analysis = {
        "content": "school table",
        "tables": [
            {
                "row_count": 2,
                "column_count": 3,
                "cells": [
                    {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 1, "content": "Partner University", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 2, "content": "Quota", "kind": "columnHeader"},
                    {"row_index": 1, "column_index": 0, "content": "Japan", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 1, "content": "National Taiwan University", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 2, "content": "2", "bounding_regions": [{"page_number": 1}]},
                ],
                "bounding_regions": [{"page_number": 1}],
            }
        ],
    }
    monkeypatch.setattr(
        document_intelligence,
        "analyze_pdf",
        lambda content: calls.append(content) or analysis,
    )
    content = make_pdf()

    first = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partners.pdf", content, "application/pdf")},
    )
    duplicate = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("renamed.pdf", content, "application/pdf")},
    )

    assert first.status_code == duplicate.status_code == 201
    assert first.json()["status"] == duplicate.json()["status"] == "review_required"
    assert first.json()["rule_drafting_status"] == "not_applicable"
    assert first.json()["home_requirements"] == []
    assert first.json()["candidates"][0]["name"] == "National Taiwan University"
    assert duplicate.json()["candidates"] == first.json()["candidates"]
    assert len(calls) == 1
    assert store.get_candidates(session_id, document_id=first.json()["document_id"])


def test_enabled_upload_without_a_table_returns_manual_review_state(
    session_client, make_pdf, monkeypatch
):
    client, _ = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    monkeypatch.setattr(
        document_intelligence,
        "analyze_pdf",
        lambda _: {"content": "no table detected", "tables": []},
    )

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("scan.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 201
    assert response.json()["status"] == "needs_manual_review"
    assert response.json()["candidates"] == []
    assert response.json()["review_issues"]


def test_notice_with_schedule_table_is_classified_without_candidates(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    monkeypatch.setattr(
        document_intelligence,
        "analyze_pdf",
        lambda _: {
            "content": "交換學生甄選簡章 申請資格",
            "tables": [{
                "row_count": 2,
                "column_count": 2,
                "cells": [
                    {"row_index": 0, "column_index": 0, "content": "項目", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 1, "content": "時間", "kind": "columnHeader"},
                    {"row_index": 1, "column_index": 0, "content": "繳交文件", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 1, "content": "10 月 22 日", "bounding_regions": [{"page_number": 1}]},
                ],
                "bounding_regions": [{"page_number": 1}],
            }],
        },
    )
    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("116exchangenotice.pdf", make_pdf(), "application/pdf")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["document_type"] == "home_rules"
    assert body["candidate_count"] == 0
    assert body["candidates"] == []
    assert store.get_documents(session_id)[0]["layout_snapshot"]["tables"]


def test_real_notice_upload_keeps_page_six_rules_pending_review(session_client, monkeypatch):
    from pathlib import Path

    client, _ = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    monkeypatch.setattr(
        document_intelligence, "analyze_pdf",
        lambda _: {"content": "交換學生甄選簡章", "tables": []},
    )
    content = (Path(__file__).resolve().parents[2] / "docs/116exchangenotice.pdf").read_bytes()
    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("116exchangenotice.pdf", content, "application/pdf")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["document_type"] == "home_rules"
    assert body["home_notice_state"] == "uploaded_insufficient"
    assert any(rule["evidence"]["page"] == 6 for rule in body["home_requirements"])
    assert all(rule["home_rule_classification"] != "eligibility" for rule in body["home_requirements"])


def test_real_notice_review_accepts_exact_pdf_page_quotes_when_layout_is_markdown(session_client):
    from pathlib import Path
    from exangent.services.home_document_rules import draft_home_sections, pdf_page_sections

    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    content = (Path(__file__).resolve().parents[2] / "docs/116exchangenotice.pdf").read_bytes()
    notice = store.add_document(session_id, "116exchangenotice.pdf", content, page_count=9)
    rules = draft_home_sections(pdf_page_sections(content), "116exchangenotice.pdf").requirements
    store.set_document_analysis(
        session_id, notice["id"], "review_required", [], document_type="home_rules",
        extracted_text="<table><tr><td>申請表</td></tr></table>",
        home_requirements=[rule.model_dump(mode="json") for rule in rules],
    )
    response = client.put(
        f"/api/sessions/{session_id}/documents/{notice['id']}/review",
        json={"candidates": [], "home_requirements": [rule.model_dump(mode="json") for rule in rules]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "reviewed"


def test_school_material_requires_matching_reviewed_school_link(session_client, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    catalog = store.add_document(session_id, "catalog.pdf", make_pdf(), page_count=1)
    store.set_document_analysis(session_id, catalog["id"], "reviewed", [], document_type="school_catalog")
    store.save_candidates(session_id, catalog["id"], [{
        "id": "copernicus", "name": "Nicolaus Copernicus University", "country": "Poland",
        "home_reviewed": True, "document_id": catalog["id"], "source_page": 1,
    }])
    material = store.add_document(session_id, "factsheet.pdf", make_pdf(2) + b"different", page_count=2)
    store.set_document_analysis(
        session_id, material["id"], "review_required", [],
        document_type="school_material", extracted_text="Nicolaus Copernicus University Poland housing",
        layout_snapshot={"pages": [
            {"page_number": 1, "text": "Nicolaus Copernicus University Poland housing"},
            {"page_number": 2, "text": "University of Lyon France housing"},
        ]},
    )
    endpoint = f"/api/sessions/{session_id}/documents/{material['id']}/school-links"
    response = client.put(endpoint, json={
        "expected_review_revision": 0,
        "links": [{"school_id": "copernicus", "first_page": 1, "last_page": 1}],
    })
    assert response.status_code == 200
    assert response.json()["links"][0]["school_id"] == "copernicus"
    assert store.get_school_document_links(session_id, "copernicus")
    wrong_page = client.put(endpoint, json={
        "expected_review_revision": 1,
        "links": [{"school_id": "copernicus", "first_page": 2, "last_page": 2}],
    })
    assert wrong_page.status_code == 422
    listed = client.get(f"/api/sessions/{session_id}/documents").json()
    assert next(item for item in listed if item["document_id"] == material["id"])["school_links"][0]["school_id"] == "copernicus"
    stale = client.put(endpoint, json={"expected_review_revision": 0, "links": []})
    assert stale.status_code == 409


def test_candidate_context_distinguishes_uploaded_unresolved_notice_from_missing(session_client, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    catalog = store.add_document(session_id, "schools.pdf", make_pdf(), page_count=1)
    store.set_document_analysis(session_id, catalog["id"], "reviewed", [], document_type="school_catalog")
    store.save_candidates(session_id, catalog["id"], [{
        "id": "school", "name": "Example University", "country": "France",
        "home_reviewed": True, "document_id": catalog["id"], "source_page": 1,
    }])
    assert store.get_candidate_eligibility_context(session_id, "school")["home_notice_state"] == "missing"
    notice = store.add_document(session_id, "notice.pdf", make_pdf(2) + b"notice", page_count=2)
    store.set_document_analysis(
        session_id, notice["id"], "review_required", [], document_type="home_rules",
        home_requirements=[{
            "side": "home", "field": "unparsed", "operator": "unparsed", "value": "60 分",
            "evidence": {"kind": "home_pdf", "title": "notice.pdf", "page": 2, "excerpt": "60 分"},
            "home_rule_classification": "unresolved", "home_rule_classification_confirmed": False,
        }],
    )
    assert store.get_candidate_eligibility_context(session_id, "school")["home_notice_state"] == "uploaded_insufficient"


def test_reprocess_catalog_reuses_layout_and_preserves_unique_reviewed_school(session_client, make_pdf):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document = store.add_document(session_id, "schools.pdf", make_pdf(), page_count=1)
    layout = {
        "content": "Partner University",
        "tables": [{
            "row_count": 2, "column_count": 3,
            "cells": [
                {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
                {"row_index": 0, "column_index": 1, "content": "Partner University", "kind": "columnHeader"},
                {"row_index": 0, "column_index": 2, "content": "Program", "kind": "columnHeader"},
                {"row_index": 1, "column_index": 0, "content": "France", "bounding_regions": [{"page_number": 1}]},
                {"row_index": 1, "column_index": 1, "content": "University A", "bounding_regions": [{"page_number": 1}]},
                {"row_index": 1, "column_index": 2, "content": "Business", "bounding_regions": [{"page_number": 1}]},
            ],
            "bounding_regions": [{"page_number": 1}],
        }],
    }
    store.set_document_analysis(
        session_id, document["id"], "reviewed", [], document_type="school_catalog",
        layout_snapshot=layout,
    )
    store.save_candidates(session_id, document["id"], [{
        "id": "old-school", "name": "University A", "country": "France", "program": "Business",
        "source_page": 1, "home_reviewed": True, "document_id": document["id"],
    }])
    endpoint = f"/api/sessions/{session_id}/documents/{document['id']}/reprocess"
    first = client.post(endpoint, json={"expected_review_revision": 0})
    assert first.status_code == 200, first.text
    assert first.json()["preserved_selection_count"] == 1
    assert first.json()["candidates"][0]["id"] == "old-school"
    assert first.json()["candidates"][0]["home_reviewed"] is True
    repeat = client.post(endpoint, json={"expected_review_revision": 0})
    assert repeat.status_code == 200
    assert repeat.json() == first.json()


def test_reprocess_notice_refreshes_page_grounded_rules_without_new_upload(session_client):
    from pathlib import Path

    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    content = (Path(__file__).resolve().parents[2] / "docs/116exchangenotice.pdf").read_bytes()
    notice = store.add_document(session_id, "116exchangenotice.pdf", content, page_count=9)
    store.set_document_analysis(
        session_id, notice["id"], "review_required", [], document_type="home_rules",
        layout_snapshot={"content": "甄選簡章", "tables": []},
    )
    result = client.post(
        f"/api/sessions/{session_id}/documents/{notice['id']}/reprocess",
        json={"expected_review_revision": 0},
    )
    assert result.status_code == 200, result.text
    stored = store.get_documents(session_id)[0]
    assert any(rule["evidence"]["page"] == 6 for rule in stored["home_requirements"])
    assert len(store.get_documents(session_id)) == 1


def test_invalid_analysis_result_sets_failed_state_and_retry_recovers(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    valid_analysis = {
        "content": "school table",
        "tables": [
            {
                "row_count": 2,
                "column_count": 2,
                "cells": [
                    {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 1, "content": "Partner University", "kind": "columnHeader"},
                    {"row_index": 1, "column_index": 0, "content": "Japan", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 1, "content": "National Taiwan University", "bounding_regions": [{"page_number": 1}]},
                ],
                "bounding_regions": [{"page_number": 1}],
            }
        ],
    }
    responses = [
        {"tables": [{"row_count": "invalid", "column_count": 1, "cells": []}]},
        valid_analysis,
    ]
    monkeypatch.setattr(
        document_intelligence,
        "analyze_pdf",
        lambda _: responses.pop(0),
    )
    content = make_pdf()

    failed = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partners.pdf", content, "application/pdf")},
    )

    assert failed.status_code == 502
    assert failed.json()["detail"]["code"] == "document_analysis_result_invalid"
    document_id = failed.json()["detail"]["document_id"]
    assert store.get_documents(session_id)[0]["analysis_status"] == "analysis_failed"

    retried = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partners.pdf", content, "application/pdf")},
    )

    assert retried.status_code == 201
    assert retried.json()["document_id"] == document_id
    assert retried.json()["status"] == "review_required"
    assert retried.json()["candidates"][0]["name"] == "National Taiwan University"


def test_adapter_exception_sets_failed_state_and_retry_recovers(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    monkeypatch.setattr(config, "get_settings", _enabled_test_settings)
    calls = []

    def analyze(_content):
        calls.append(True)
        if len(calls) == 1:
            raise ValueError("malformed Azure SDK result")
        return {"content": "no table detected", "tables": []}

    monkeypatch.setattr(document_intelligence, "analyze_pdf", analyze)
    content = make_pdf()

    failed = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partners.pdf", content, "application/pdf")},
    )

    assert failed.status_code == 502
    assert failed.json()["detail"]["code"] == "document_analysis_failed"
    document_id = failed.json()["detail"]["document_id"]
    assert store.get_documents(session_id)[0]["analysis_status"] == "analysis_failed"

    retried = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("partners.pdf", content, "application/pdf")},
    )

    assert retried.status_code == 201
    assert retried.json()["document_id"] == document_id
    assert retried.json()["status"] == "needs_manual_review"
    assert len(calls) == 2


def _review_candidate(candidate_id, document_id, *, page, name, country, raw_cells):
    return {
        "id": candidate_id,
        "name": name,
        "document_id": document_id,
        "source_page": page,
        "country": country,
        "program": "Exchange",
        "quota": "2",
        "language_text": raw_cells.get("Language", ""),
        "notes_text": raw_cells.get("Notes", ""),
        "raw_cells": raw_cells,
        "source_cells": [
            {"header": header, "content": content, "row_index": 1, "column_index": index}
            for index, (header, content) in enumerate(raw_cells.items())
        ],
        "review_issues": ["Confirm the extracted school name."],
        "source_filename": "partners.pdf",
        "home_reviewed": False,
        "host_verified": False,
        "official_url": None,
        "requirements": [],
    }


def _rule_proposal(
    *, field, operator, quote, minimum=None, scale="", alternatives=None
):
    return {
        "field": field,
        "operator": operator,
        "quote": quote,
        "mandatory": True,
        "minimum": minimum,
        "scale": scale,
        "exam": "",
        "score": None,
        "sections": [],
        "alternatives": alternatives or [],
    }


def test_document_review_edits_deletes_and_confirms_only_submitted_rows(
    session_client,
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    source_text = (
        "Partner University: Corrected University.\n"
        "Minimum cumulative GPA is 2.8 on a 4.3 scale.\n"
        "B2 English or B2 French.\n"
        "College of Business students are not eligible."
    )
    document = store.add_document(
        session_id,
        "partners.pdf",
        b"review-source",
        page_count=3,
    )
    candidates = [
        _review_candidate(
            "candidate-a",
            document["id"],
            page=2,
            name="OCR University",
            country="United Kingdom",
            raw_cells={"Language": "B2 English or B2 French", "Notes": "No special note"},
        ),
        _review_candidate(
            "candidate-b",
            document["id"],
            page=3,
            name="Unconfirmed University",
            country="France",
            raw_cells={"Language": "IELTS 6.5", "Notes": "College of Business students are not eligible"},
        ),
        _review_candidate(
            "candidate-c",
            document["id"],
            page=3,
            name="Deleted University",
            country="Germany",
            raw_cells={"Language": "", "Notes": ""},
        ),
    ]
    candidates[0]["host_verified"] = True
    candidates[0]["official_url"] = "https://old-partner.example.edu"
    candidates[0]["requirements"] = [
        {
            "side": "host",
            "field": "language",
            "operator": "gte",
            "value": {"exam": "IELTS", "score": 6.5},
            "evidence": {
                "kind": "host_web",
                "title": "Old partner requirements",
                "excerpt": "IELTS 6.5",
                "url": "https://old-partner.example.edu",
            },
        }
    ]
    store.save_candidates(session_id, document["id"], candidates)
    store.set_document_analysis(
        session_id,
        document["id"],
        "review_required",
        [],
        extracted_text=source_text,
    )
    payload = {
        "candidates": [
            {
                "id": "candidate-a",
                "name": "Corrected University",
                "source_page": 2,
                "country": "France",
                "program": "Engineering exchange",
                "quota": "不限",
                "language_text": "B2 English or B2 French",
                "notes_text": "No special note",
                "confirmed": True,
                "requirements": [
                    {
                        "side": "home",
                        "field": "unparsed",
                        "operator": "unparsed",
                        "value": "B2 English or B2 French",
                        "evidence": {
                            "kind": "home_pdf",
                            "title": "partners.pdf",
                            "excerpt": "B2 English or B2 French",
                            "page": 2,
                        },
                    }
                ],
            },
            {
                "id": "candidate-b",
                "name": "Unconfirmed University",
                "source_page": 3,
                "country": "France",
                "program": "Exchange",
                "quota": "2",
                "language_text": "IELTS 6.5",
                "notes_text": "College of Business students are not eligible",
                "confirmed": False,
                "requirements": [],
            },
        ],
        "home_requirements": [
            {
                "side": "home",
                "field": "grade",
                "operator": "gte",
                "value": {"minimum": 2.8, "scale": "4.3"},
                "home_rule_classification": "eligibility",
                "home_rule_classification_confirmed": True,
                "evidence": {
                    "kind": "home_pdf",
                    "title": "partners.pdf",
                    "excerpt": "Minimum cumulative GPA is 2.8 on a 4.3 scale",
                    "page": 1,
                },
            }
        ],
    }

    response = client.put(
        f"/api/sessions/{session_id}/documents/{document['id']}/review",
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "reviewed"
    assert body["review_revision"] == 1
    assert body["home_requirements"][0]["value"] == {"minimum": 2.8, "scale": "4.3"}
    assert body["home_requirements"][0]["home_rule_classification"] == "eligibility"
    assert body["home_requirements"][0]["home_rule_classification_confirmed"] is True
    assert [candidate["id"] for candidate in body["candidates"]] == [
        "candidate-a",
        "candidate-b",
    ]
    assert body["candidates"][0]["name"] == "Corrected University"
    assert body["candidates"][0]["country"] == "France"
    assert body["candidates"][0]["home_reviewed"] is True
    assert body["candidates"][0]["host_verified"] is False
    assert body["candidates"][0]["official_url"] == "https://old-partner.example.edu"
    assert body["candidates"][0]["requirements"][0]["side"] == "home"
    assert body["candidates"][0]["raw_cells"] == candidates[0]["raw_cells"]
    assert body["candidates"][1]["home_reviewed"] is False
    assert store.get_candidates(session_id, document_id=document["id"])[-1]["id"] == "candidate-b"

    payload["home_requirements"] = []
    revised = client.put(
        f"/api/sessions/{session_id}/documents/{document['id']}/review",
        json=payload,
    )

    assert revised.status_code == 200
    assert revised.json()["review_revision"] == 2
    assert revised.json()["home_requirements"] == []


def test_document_review_rejects_uncited_rules_and_hallucinated_school_ids(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document = store.add_document(session_id, "notice.pdf", b"review-source", page_count=1)
    candidate = _review_candidate(
        "candidate-a",
        document["id"],
        page=1,
        name="Example University",
        country="Japan",
        raw_cells={"Language": "IELTS 6.5"},
    )
    store.save_candidates(session_id, document["id"], [candidate])
    store.set_document_analysis(
        session_id,
        document["id"],
        "review_required",
        [],
        extracted_text="Example University: IELTS 6.5 required",
    )
    candidate_body = {
        "id": "candidate-a",
        "name": "Example University",
        "source_page": 1,
        "country": "Japan",
        "program": "Exchange",
        "quota": "2",
        "language_text": "IELTS 6.5",
        "notes_text": "",
        "confirmed": True,
        "requirements": [],
    }
    uncited = {
        "side": "home",
        "field": "grade",
        "operator": "gte",
        "value": {"minimum": 4.0, "scale": "4.0"},
        "evidence": {
            "kind": "home_pdf",
            "title": "notice.pdf",
            "excerpt": "Applicants need GPA 4.0",
            "page": 1,
        },
    }

    invalid_rule = client.put(
        f"/api/sessions/{session_id}/documents/{document['id']}/review",
        json={"candidates": [candidate_body], "home_requirements": [uncited]},
    )
    unsupported_value = {
        "side": "home",
        "field": "grade",
        "operator": "gte",
        "value": {"minimum": 4.0, "scale": "4.0"},
        "evidence": {
            "kind": "home_pdf",
            "title": "notice.pdf",
            "excerpt": "IELTS 6.5",
            "page": 1,
        },
    }
    unsupported = client.put(
        f"/api/sessions/{session_id}/documents/{document['id']}/review",
        json={"candidates": [candidate_body], "home_requirements": [unsupported_value]},
    )
    hallucinated = client.put(
        f"/api/sessions/{session_id}/documents/{document['id']}/review",
        json={
            "candidates": [{**candidate_body, "id": "invented-school"}],
            "home_requirements": [],
        },
    )

    assert invalid_rule.status_code == 422
    assert invalid_rule.json()["detail"]["code"] == "uncited_requirement"
    assert unsupported.status_code == 422
    assert unsupported.json()["detail"]["code"] == "unsupported_requirement_value"
    assert hallucinated.status_code == 422
    assert hallucinated.json()["detail"]["code"] == "unknown_candidate_id"
    assert store.get_documents(session_id)[0]["analysis_status"] == "review_required"


def test_document_review_is_scoped_to_owning_session(session_client):
    client, store = session_client
    owner_session = client.post("/api/sessions").json()["id"]
    other_session = client.post("/api/sessions").json()["id"]
    document = store.add_document(owner_session, "notice.pdf", b"review-source", page_count=1)
    store.set_document_analysis(
        owner_session,
        document["id"],
        "review_required",
        [],
        extracted_text="Source clause",
    )

    response = client.put(
        f"/api/sessions/{other_session}/documents/{document['id']}/review",
        json={"candidates": [], "home_requirements": []},
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "document_not_found"


def test_enabled_upload_attaches_rule_drafts_to_home_or_candidate_scope(
    session_client, make_pdf, monkeypatch
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    settings = _enabled_test_settings().model_copy(
        update={
            "azure_openai_endpoint": "https://openai.example.test",
            "azure_openai_key": "local-test-key",
            "azure_chat_deployment": "chat-test",
        }
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    text = "Minimum cumulative GPA is 2.8 on a 4.3 scale. B2 English or B2 French."
    analysis = {
        "content": text,
        "tables": [
            {
                "row_count": 2,
                "column_count": 3,
                "cells": [
                    {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 1, "content": "Partner University", "kind": "columnHeader"},
                    {"row_index": 0, "column_index": 2, "content": "Language requirement", "kind": "columnHeader"},
                    {"row_index": 1, "column_index": 0, "content": "Japan", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 1, "content": "Example University", "bounding_regions": [{"page_number": 1}]},
                    {"row_index": 1, "column_index": 2, "content": "B2 English or B2 French", "bounding_regions": [{"page_number": 1}]},
                ],
                "bounding_regions": [{"page_number": 1}],
            }
        ],
    }
    monkeypatch.setattr(document_intelligence, "analyze_pdf", lambda _: analysis)
    proposals = [
        _rule_proposal(
            field="grade",
            operator="gte",
            quote="Minimum cumulative GPA is 2.8 on a 4.3 scale",
            minimum=2.8,
            scale="4.3",
        ),
        _rule_proposal(
            field="unparsed",
            operator="unparsed",
            quote="B2 English or B2 French",
        ),
    ]
    model_calls = []
    monkeypatch.setattr(
        openai_client,
        "draft_requirement_proposals",
        lambda raw_text, evidence: model_calls.append((raw_text, evidence)) or proposals,
        raising=False,
    )

    response = client.post(
        f"/api/sessions/{session_id}/documents",
        files={"file": ("notice.pdf", make_pdf(), "application/pdf")},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["rule_drafting_status"] == "drafted"
    assert len(model_calls) == 1
    assert model_calls[0][0] == text
    assert body["home_requirements"][0]["field"] == "grade"
    assert body["home_requirements"][0]["home_rule_classification"] == "eligibility"
    assert body["home_requirements"][0]["home_rule_classification_confirmed"] is True
    assert body["candidates"][0]["requirements"][0]["field"] == "unparsed"
    assert body["candidates"][0]["requirements"][0]["evidence"]["excerpt"] == (
        "B2 English or B2 French"
    )
    assert store.get_documents(session_id)[0]["extracted_text"] == text


def test_school_catalog_does_not_draft_global_home_rules(session_client, make_pdf, monkeypatch):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    settings = _enabled_test_settings().model_copy(update={
        "azure_openai_endpoint": "https://openai.example.test",
        "azure_openai_key": "local-test-key",
        "azure_chat_deployment": "chat-test",
    })
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    language = "Recognized English test; TOEFL or IELTS"
    cells = [
        {"row_index": 0, "column_index": 0, "content": "Country", "kind": "columnHeader"},
        {"row_index": 0, "column_index": 1, "content": "Partner University", "kind": "columnHeader"},
        {"row_index": 0, "column_index": 2, "content": "Language requirement", "kind": "columnHeader"},
    ]
    for row, school in enumerate(("Example University", "Second University"), start=1):
        for column, value in enumerate(("France", school, language)):
            cells.append({"row_index": row, "column_index": column, "content": value,
                          "bounding_regions": [{"page_number": 1}]})
    monkeypatch.setattr(document_intelligence, "analyze_pdf", lambda _: {
        "content": f"School list\n{language}\n{language}",
        "tables": [{"row_count": 3, "column_count": 3, "cells": cells,
                    "bounding_regions": [{"page_number": 1}]}],
    })
    monkeypatch.setattr(openai_client, "draft_requirement_proposals",
                        lambda *_: (_ for _ in ()).throw(AssertionError("catalog must not draft rules")))

    response = client.post(f"/api/sessions/{session_id}/documents",
                           files={"file": ("school-list.pdf", make_pdf(), "application/pdf")})

    assert response.status_code == 201
    assert len(response.json()["candidates"]) == 2
    assert response.json()["home_requirements"] == []
    assert all(not row["requirements"] for row in response.json()["candidates"])
    assert response.json()["rule_drafting_status"] == "not_applicable"
    assert store.get_documents(session_id)[0]["home_requirements"] == []


def test_legacy_catalog_rules_are_excluded_from_home_screening(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document = store.add_document(session_id, "school-list.pdf", b"legacy catalog", page_count=1)
    rule = {
        "side": "home", "field": "unparsed", "operator": "unparsed",
        "value": "Recognized English test; TOEFL or IELTS",
        "evidence": {"kind": "home_pdf", "title": "school-list.pdf", "page": 1,
                     "excerpt": "Recognized English test; TOEFL or IELTS"},
    }
    candidates = []
    for index, name in enumerate(("Example University", "Second University")):
        candidate = _review_candidate(f"school-{index}", document["id"], page=1,
                                      name=name, country="France", raw_cells={"School": name})
        candidate.update(home_reviewed=True, requirements=[rule])
        candidates.append(candidate)
    store.save_candidates(session_id, document["id"], candidates)
    store.set_document_analysis(session_id, document["id"], "reviewed", [],
                                home_requirements=[rule], rule_drafting_status="reviewed")

    context = store.get_candidate_eligibility_context(session_id, "school-0")

    assert context["home_rules"] == []


def test_school_row_clause_cannot_become_a_global_rule_in_a_mixed_document(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    document = store.add_document(session_id, "partners.pdf", b"mixed document", page_count=1)
    row_rule = {
        "side": "home", "field": "unparsed", "operator": "unparsed", "value": "B2 French",
        "evidence": {"kind": "home_pdf", "title": "partners.pdf", "page": 1,
                     "excerpt": "B2 French"},
    }
    global_rule = {
        "side": "home", "field": "year", "operator": "gte", "value": 3,
        "evidence": {"kind": "home_pdf", "title": "partners.pdf", "page": 1,
                     "excerpt": "Third-year students only (3)"},
    }
    candidates = []
    for index, name in enumerate(("Example University", "Second University")):
        candidate = _review_candidate(f"mixed-{index}", document["id"], page=1,
                                      name=name, country="France",
                                      raw_cells={"School": name, "Language": "B2  French"})
        candidate.update(home_reviewed=True)
        candidates.append(candidate)
    store.save_candidates(session_id, document["id"], candidates)
    store.set_document_analysis(session_id, document["id"], "reviewed", [],
                                home_requirements=[row_rule, global_rule],
                                rule_drafting_status="reviewed")

    context = store.get_candidate_eligibility_context(session_id, "mixed-0")

    assert [rule["field"] for rule in context["home_rules"]] == ["year"]


def test_question_endpoint_returns_checked_citations(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]

    class FakeChatAnswerService:
        def __init__(self):
            self.store = store
            self.calls = []

        def answer(self, received_session_id, question, candidate_id=None):
            self.calls.append((received_session_id, question, candidate_id))
            return {
                "answer": "The PDF row lists Japan [1].",
                "citations": [
                    {
                        "label": 1,
                        "evidence_id": "pdf:test-evidence",
                        "kind": "home_pdf",
                        "title": "Example University",
                        "excerpt": "Country: Japan",
                        "page": 2,
                        "url": None,
                        "version_at": "2026-11-15T00:00:00Z",
                    }
                ],
                "insufficient_evidence": False,
            }

    old_service = getattr(app.state, "chat_answer_service", None)
    fake_service = FakeChatAnswerService()
    app.state.chat_answer_service = fake_service
    try:
        response = client.post(
            f"/api/sessions/{session_id}/questions",
            json={"question": "Which country is in the reviewed row?", "candidate_id": "candidate-1"},
        )
    finally:
        if old_service is None:
            delattr(app.state, "chat_answer_service")
        else:
            app.state.chat_answer_service = old_service

    assert response.status_code == 200
    assert response.json()["citations"][0]["page"] == 2
    assert response.json()["insufficient_evidence"] is False
    assert fake_service.calls == [(session_id, "Which country is in the reviewed row?", "candidate-1")]


def test_question_endpoint_wires_optional_azure_language_summary(session_client):
    client, _store = session_client
    session_id = client.post("/api/sessions").json()["id"]

    response = client.post(
        f"/api/sessions/{session_id}/questions",
        json={"question": "What evidence is available?"},
    )

    assert response.status_code == 200
    service = app.state.chat_answer_service
    assert isinstance(service.summary_provider, AzureLanguageAnalyzer)


def _seed_recommendation_state(
    store,
    session_id,
    *,
    phase="ready",
    summary_revision=1,
    research_status="complete",
    research_revision=1,
    pending_prompts=None,
):
    from exangent.domain.models import AdvisorState, ConfirmedPreference, ProfileFacts

    state = AdvisorState(
        phase=phase,
        summary_revision=summary_revision,
        confirmed_revision=summary_revision,
        confirmed_facts=ProfileFacts(year=3),
        confirmed_preferences=ConfirmedPreference(
            factors=[{"key": "destination", "value": "Japan", "confirmed": True}]
        ),
        confirmed_at=datetime.now(UTC),
        research_status=research_status,
        research_revision=research_revision,
        pending_prompts=pending_prompts or [],
    )
    store.create_advisor_state(session_id, state.model_dump(mode="json"))


def _seed_recommendation_candidates(store, session_id, rows):
    from exangent.adapters.store import Store
    from exangent.domain.models import Requirement
    from exangent.domain.sources import SharedOfficialPage

    assert isinstance(store, Store)
    document = store.add_document(session_id, "partners.pdf", b"reviewed partner rows")
    candidates = []
    for index, row in enumerate(rows, start=1):
        url = row.get("url", f"https://{row['id']}.example.edu/exchange/conditions")
        requirements = [
            rule.model_dump(mode="json") if isinstance(rule, Requirement) else rule
            for rule in row.get("requirements", [])
        ]
        candidates.append(
            {
                "id": row["id"],
                "name": row.get("name", "Host University"),
                "source_page": index,
                "country": row.get("country", "Japan"),
                "program": row.get("program", f"Program {index}"),
                "quota": "2 students",
                "language_text": "",
                "notes_text": "",
                "home_reviewed": True,
                "official_url": None,
                "requirements": requirements,
            }
        )
    store.save_document_review(session_id, document["id"], candidates, [], [])
    notice = store.add_document(session_id, "home-notice.pdf", b"Applicants must be in year one or above.", page_count=1)
    store.set_document_analysis(
        session_id, notice["id"], "reviewed", [], document_type="home_rules",
        rule_drafting_status="reviewed",
        home_requirements=[{
            "side": "home", "field": "year", "operator": "gte", "value": 1,
            "mandatory": True, "home_rule_classification": "eligibility",
            "home_rule_classification_confirmed": True,
            "evidence": {"kind": "home_pdf", "title": "home-notice.pdf", "page": 1,
                         "excerpt": "Applicants must be in year one or above."},
        }],
    )

    for row in rows:
        if row.get("with_host_source", True) is False:
            continue
        url = row.get("url", f"https://{row['id']}.example.edu/exchange/conditions")
        page = store.save_shared_official_page(
            SharedOfficialPage(
                school_id=row.get("school_id", row["id"]),
                school_name=row.get("name", "Host University"),
                canonical_url=url,
                topic_class="condition",
                fetched_at=datetime.now(UTC),
                public_text="Official exchange requirements were reviewed.",
                embedding_version="recommendation-api-test-v1",
            )
        )
        store.confirm_candidate_source(session_id, row["id"], page["id"])


def _recommendations(client, session_id):
    return client.post(f"/api/sessions/{session_id}/recommendations")


def test_recommendations_requires_a_confirmed_summary(session_client):
    client, _store = session_client
    session_id = client.post("/api/sessions").json()["id"]

    response = _recommendations(client, session_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "confirmed_summary_required"


def test_recommendations_rejects_revised_summary_until_researched(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    _seed_recommendation_state(
        store,
        session_id,
        phase="review",
        summary_revision=2,
        research_status="stale",
        research_revision=1,
    )
    _seed_recommendation_candidates(store, session_id, [{"id": "candidate-stale"}])

    response = _recommendations(client, session_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "research_not_current"


def test_recommendations_require_exact_confirmed_revision(session_client):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    _seed_recommendation_state(store, session_id)
    legacy = store.get_advisor_state(session_id)
    legacy["confirmed_revision"] = None
    store.save_advisor_state(session_id, legacy)
    _seed_recommendation_candidates(store, session_id, [{"id": "candidate-legacy"}])

    response = _recommendations(client, session_id)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "research_not_current"


def test_recommendations_returns_typed_pending_follow_up(session_client):
    from exangent.domain.models import MissingFieldPrompt

    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    _seed_recommendation_state(
        store,
        session_id,
        phase="follow_up",
        pending_prompts=[
            MissingFieldPrompt(
                field="language_tests",
                candidate_id="candidate-1",
                question="What is your IELTS score?",
                reason="required_by_confirmed_eligibility_rule",
            )
        ],
    )
    _seed_recommendation_candidates(store, session_id, [{"id": "candidate-1"}])

    response = _recommendations(client, session_id)

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "follow_up_required"
    assert detail["missing_fields"][0]["field"] == "language_tests"


def test_recommendations_group_three_statuses_and_keep_program_rows_distinct(
    session_client,
):
    from exangent.domain.models import Evidence, Requirement

    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    shared_name = "Same Host University"
    eligible_url = "https://same.example.edu/exchange/conditions"
    eligible_rule = Requirement(
        side="host",
        field="year",
        operator="gte",
        value=2,
        evidence=Evidence(
            kind="host_web",
            title="Exchange requirements",
            excerpt="Applicants must be at least in year two.",
            url=eligible_url,
        ),
    )
    ineligible_url = "https://restricted.example.edu/exchange/conditions"
    ineligible_rule = Requirement(
        side="host",
        field="year",
        operator="gte",
        value=4,
        evidence=Evidence(
            kind="host_web",
            title="Exchange requirements",
            excerpt="Applicants must be in year four.",
            url=ineligible_url,
        ),
    )
    unknown_url = "https://gpa.example.edu/exchange/conditions"
    unknown_rule = Requirement(
        side="host",
        field="grade",
        operator="gte",
        value={"minimum": 3.0, "scale": "4.3"},
        evidence=Evidence(
            kind="host_web",
            title="Exchange requirements",
            excerpt="GPA must be at least 3.0 on a 4.3 scale.",
            url=unknown_url,
        ),
    )
    rows = [
        {
            "id": "same-fall",
            "name": shared_name,
            "program": "Fall exchange",
            "school_id": "same-host",
            "url": eligible_url,
            "requirements": [eligible_rule],
        },
        {
            "id": "same-spring",
            "name": shared_name,
            "program": "Spring exchange",
            "school_id": "same-host",
            "url": eligible_url,
            "requirements": [eligible_rule],
        },
        {
            "id": "restricted",
            "program": "Restricted exchange",
            "url": ineligible_url,
            "requirements": [ineligible_rule],
        },
        {
            "id": "missing-gpa",
            "program": "GPA exchange",
            "url": unknown_url,
            "requirements": [unknown_rule],
        },
    ]
    _seed_recommendation_state(store, session_id)
    _seed_recommendation_candidates(store, session_id, rows)

    response = _recommendations(client, session_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary_revision"] == 1
    assert [item["candidate_id"] for item in body["eligible"]] == [
        "same-fall",
        "same-spring",
    ]
    assert [item["rank"] for item in body["eligible"]] == [1, 2]
    assert {item["program"] for item in body["eligible"]} == {
        "Fall exchange",
        "Spring exchange",
    }
    assert body["ineligible"][0]["candidate_id"] == "restricted"
    assert body["unknown"][0]["candidate_id"] == "missing-gpa"
    assert body["unknown"][0]["missing_fields"] == []
    assert body["unknown"][0]["checks"][0]["reason"] == "此 GPA 條件未納入系統資格判定。"

    host_source = next(
        source
        for source in body["eligible"][0]["sources"]
        if source["kind"] == "host_web"
    )
    assert host_source["url"] == eligible_url
    assert host_source["fetched_at"]
    assert body["eligible"][0]["preference_matches"][0]["key"] == "destination"


def test_recommendations_are_scoped_to_the_requested_session(session_client):
    client, store = session_client
    first_session = client.post("/api/sessions").json()["id"]
    second_session = client.post("/api/sessions").json()["id"]
    _seed_recommendation_state(store, first_session)
    _seed_recommendation_candidates(store, first_session, [{"id": "private-candidate"}])
    _seed_recommendation_state(store, second_session)

    response = _recommendations(client, second_session)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "reviewed_candidate_list_required"
    assert "private-candidate" not in response.text


def test_recommendations_return_needed_evidence_for_an_empty_eligible_set(
    session_client,
):
    client, store = session_client
    session_id = client.post("/api/sessions").json()["id"]
    _seed_recommendation_state(store, session_id)
    _seed_recommendation_candidates(
        store,
        session_id,
        [{"id": "host-unavailable", "with_host_source": False}],
    )
    store.create_research_job(
        session_id,
        {
            "summary_revision": 1,
            "status": "complete",
            "phase": "ready",
            "candidate_ids": ["host-unavailable"],
            "outcomes": [
                {
                    "candidate_id": "host-unavailable",
                    "status": "failed",
                    "errors": [
                        {
                            "code": "web_search_unavailable",
                            "message": "Search unavailable.",
                        }
                    ],
                }
            ],
            "source_coverage": {"failed": 1},
        },
    )

    response = _recommendations(client, session_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["eligible"] == []
    assert body["unknown"][0]["candidate_id"] == "host-unavailable"
    assert any(
        item["side"] == "host" and item["status"] == "missing"
        for item in body["unknown"][0]["needed_evidence"]
    )
    assert body["partial"] is True
    assert body["warnings"][0]["code"] == "web_evidence_unavailable"
    assert body["warnings"][0]["candidate_ids"] == ["host-unavailable"]
