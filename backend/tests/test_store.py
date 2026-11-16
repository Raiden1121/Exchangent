import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, local

import pytest

from exangent.adapters.store import AdvisorConcurrencyError, Store
from exangent.domain.models import AdvisorState


@pytest.mark.parametrize("operation", ["state", "turn", "pending"])
def test_advisor_writes_reject_changed_state_even_when_counters_match(tmp_path, operation):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    original = AdvisorState(
        pending_question="你目前就讀哪一所大學？", pending_field="home_institution"
    ).model_dump(mode="json")
    store.create_advisor_state(session_id, original)
    changed = {**original, "pending_question": "目前資料已確認"}
    store.save_advisor_state(session_id, changed)

    with pytest.raises(AdvisorConcurrencyError):
        if operation == "state":
            store.save_advisor_state(
                session_id, original, expected_turn_count=0,
                expected_summary_revision=0, expected_state=original,
            )
        elif operation == "turn":
            store.save_advisor_turn(
                session_id,
                {"question": original["pending_question"], "field": "home_institution"},
                {**original, "turn_count": 1}, expected_turn_count=0,
                expected_summary_revision=0, expected_state=original,
            )
        else:
            store.save_pending_advisor_turn(
                session_id,
                {"question": original["pending_question"], "field": "home_institution"},
                original, expected_turn_count=0, expected_summary_revision=0,
                expected_state=original,
            )

    assert store.get_advisor_state(session_id) == changed
    assert store.get_advisor_turns(session_id) == []
    assert store.get_pending_advisor_turn(session_id) is None


def test_advisor_additional_info_is_only_a_conversation_slot():
    state = AdvisorState(pending_question="還想補充什麼？", pending_field="additional_info")
    assert AdvisorState.model_validate(state.model_dump(mode="json")).pending_field == "additional_info"


def test_store_keeps_sessions_isolated_and_deletes_uploaded_files(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    alice = store.create_session()
    bob = store.create_session()
    document = store.add_document(alice, "exchange.pdf", b"%PDF-1.4 example")
    store.save_profile(alice, {"major": "Computer Science"})
    store.save_candidates(alice, document["id"], [{"id": "school-1", "name": "Example U"}])

    assert store.get_profile(alice)["major"] == "Computer Science"
    assert store.get_profile(bob) is None
    assert len(store.get_candidates(alice)) == 1
    assert store.get_candidates(bob) == []
    path = store.document_path(alice, document["id"])
    assert path.exists()
    with pytest.raises(KeyError):
        store.document_path(bob, document["id"])

    store.delete_session(alice)
    assert not store.session_exists(alice)
    assert not path.exists()
    assert store.session_exists(bob)


@pytest.mark.parametrize("operation", ["delete", "expiry"])
def test_session_cleanup_serializes_file_enumeration_with_document_upload(
    tmp_path, monkeypatch, operation
):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    if operation == "expiry":
        with sqlite3.connect(store.db_path) as db:
            db.execute(
                "UPDATE sessions SET created_at=datetime('now', '-25 hours') WHERE id=?",
                (session_id,),
            )

    upload_directory = store.upload_dir / session_id
    upload_has_written_pdf = Event()
    release_upload = Event()
    cleanup_requested_write_lock = Event()
    operation_context = local()
    original_write_bytes = Path.write_bytes
    original_connect = sqlite3.connect

    def pause_pdf_write(path, content):
        result = original_write_bytes(path, content)
        if path.parent == upload_directory:
            upload_has_written_pdf.set()
            if not release_upload.wait(timeout=5):
                raise TimeoutError("test did not release the in-progress upload")
        return result

    class TrackingConnection(sqlite3.Connection):
        def execute(self, statement, *args, **kwargs):
            if (
                getattr(operation_context, "active", False)
                and statement.strip().upper() == "BEGIN IMMEDIATE"
            ):
                cleanup_requested_write_lock.set()
            return super().execute(statement, *args, **kwargs)

    def tracking_connect(*args, **kwargs):
        kwargs["factory"] = TrackingConnection
        return original_connect(*args, **kwargs)

    monkeypatch.setattr(Path, "write_bytes", pause_pdf_write)
    monkeypatch.setattr(sqlite3, "connect", tracking_connect)

    def clean_session():
        operation_context.active = True
        try:
            if operation == "expiry":
                return store.cleanup_expired()
            store.delete_session(session_id)
            return None
        finally:
            operation_context.active = False

    with ThreadPoolExecutor(max_workers=2) as workers:
        upload = workers.submit(store.add_document, session_id, "during-delete.pdf", b"private bytes")
        assert upload_has_written_pdf.wait(timeout=2)
        cleanup = workers.submit(clean_session)
        requested_lock_before_upload_commit = cleanup_requested_write_lock.wait(timeout=2)
        release_upload.set()

        uploaded_document = upload.result(timeout=5)
        cleanup_result = cleanup.result(timeout=5)

    assert requested_lock_before_upload_commit
    assert cleanup_result == (1 if operation == "expiry" else None)
    assert uploaded_document["created"] is True
    assert not store.session_exists(session_id)
    assert not upload_directory.exists()


def test_upload_rechecks_session_after_waiting_for_delete(tmp_path, monkeypatch):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    upload_passed_initial_session_check = Event()
    continue_upload = Event()
    upload_context = local()
    original_session_exists = store.session_exists

    def pause_after_initial_session_check(checked_session_id):
        exists = original_session_exists(checked_session_id)
        if getattr(upload_context, "active", False) and exists:
            upload_passed_initial_session_check.set()
            if not continue_upload.wait(timeout=5):
                raise TimeoutError("test did not resume the in-progress upload")
        return exists

    monkeypatch.setattr(store, "session_exists", pause_after_initial_session_check)

    def upload_after_check():
        upload_context.active = True
        try:
            return store.add_document(session_id, "after-delete.pdf", b"private bytes")
        finally:
            upload_context.active = False

    with ThreadPoolExecutor(max_workers=1) as workers:
        upload = workers.submit(upload_after_check)
        assert upload_passed_initial_session_check.wait(timeout=2)
        store.delete_session(session_id)
        continue_upload.set()
        with pytest.raises(KeyError, match="session not found"):
            upload.result(timeout=5)

    assert not store.session_exists(session_id)
    assert not (store.upload_dir / session_id).exists()


def test_store_reuses_identical_pdf_within_session(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    first = store.add_document(session_id, "exchange.pdf", b"same bytes")
    second = store.add_document(session_id, "renamed.pdf", b"same bytes")
    assert first["id"] == second["id"]
    assert len(store.get_documents(session_id)) == 1


def test_store_persists_analysis_status_issues_and_document_candidates(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"same bytes")
    candidate = {"id": "candidate-1", "name": "Example University", "raw_cells": {"Quota": "不限"}}

    store.save_candidates(session_id, document["id"], [candidate])
    store.set_document_analysis(
        session_id,
        document["id"],
        "needs_manual_review",
        ["School name is missing from source row 4."],
    )

    saved_document = store.get_documents(session_id)[0]
    assert saved_document["analysis_status"] == "needs_manual_review"
    assert saved_document["review_issues"] == ["School name is missing from source row 4."]
    assert store.get_candidates(session_id, document_id=document["id"]) == [candidate]
    assert store.get_candidates(session_id, document_id="different-document") == []


def test_document_analysis_claim_is_single_winner(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    document = store.add_document(session_id, "partners.pdf", b"bytes")

    assert store.claim_document_analysis(session_id, document["id"]) is True
    assert store.claim_document_analysis(session_id, document["id"]) is False
    assert store.get_documents(session_id)[0]["analysis_status"] == "analysis_running"


def test_existing_document_schema_migrates_analysis_state_without_losing_rows(tmp_path):
    db_path = tmp_path / "legacy.sqlite"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    session_id = "legacy-session"
    document_id = "legacy-document"
    document_path = upload_dir / f"{document_id}.pdf"
    document_path.write_bytes(b"legacy PDF bytes")
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE sessions (id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE documents (
                id TEXT PRIMARY KEY, session_id TEXT NOT NULL, filename TEXT NOT NULL,
                sha256 TEXT NOT NULL, path TEXT NOT NULL, page_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(session_id, sha256)
            );
            """
        )
        db.execute("INSERT INTO sessions(id) VALUES (?)", (session_id,))
        db.execute(
            "INSERT INTO documents(id, session_id, filename, sha256, path, page_count) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (document_id, session_id, "legacy.pdf", "digest", str(document_path), 2),
        )

    store = Store(db_path, upload_dir)

    migrated_document = store.get_documents(session_id)[0]
    assert migrated_document["id"] == document_id
    assert migrated_document["page_count"] == 2
    assert migrated_document["analysis_status"] == "awaiting_analysis"
    assert migrated_document["review_issues"] == []
    assert migrated_document["extracted_text"] == ""
    assert migrated_document["home_requirements"] == []
    assert migrated_document["rule_drafting_status"] == "not_configured"
    assert migrated_document["review_revision"] == 0
    assert store.document_path(session_id, document_id) == document_path


def test_session_survives_store_restart(tmp_path):
    db_path = tmp_path / "app.sqlite"
    upload_dir = tmp_path / "uploads"
    first_store = Store(db_path, upload_dir)
    session_id = first_store.create_session()
    document = first_store.add_document(session_id, "exchange.pdf", b"%PDF-1.4 example")
    document_path = first_store.document_path(session_id, document["id"])

    reopened_store = Store(db_path, upload_dir)

    assert reopened_store.session_exists(session_id)
    assert reopened_store.get_documents(session_id)[0]["filename"] == "exchange.pdf"
    assert reopened_store.document_path(session_id, document["id"]) == document_path
    assert document_path.exists()


def test_expired_session_cleanup_removes_only_expired_session_files(tmp_path):
    db_path = tmp_path / "app.sqlite"
    upload_dir = tmp_path / "uploads"
    store = Store(db_path, upload_dir)
    expired_session = store.create_session()
    expired_document = store.add_document(expired_session, "expired.pdf", b"expired")
    expired_path = store.document_path(expired_session, expired_document["id"])
    active_session = store.create_session()
    active_document = store.add_document(active_session, "active.pdf", b"active")
    active_path = store.document_path(active_session, active_document["id"])

    with sqlite3.connect(db_path) as db:
        db.execute(
            "UPDATE sessions SET created_at='2000-01-01 00:00:00' WHERE id=?",
            (expired_session,),
        )

    cleanup = getattr(store, "cleanup_expired", None)
    assert callable(cleanup), "Store.cleanup_expired must be implemented"
    assert cleanup(max_age_hours=24) == 1
    assert not store.session_exists(expired_session)
    assert not expired_path.exists()
    assert store.session_exists(active_session)
    assert store.document_path(active_session, active_document["id"]) == active_path
    assert active_path.exists()
