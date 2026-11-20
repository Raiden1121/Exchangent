import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from exangent.adapters.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "shared-sources.sqlite", tmp_path / "uploads")


def _candidate(
    store: Store,
    session_id: str,
    *,
    candidate_id: str,
    reviewed: bool = True,
    document_status: str | None = None,
    official_url: str | None = None,
):
    document = store.add_document(
        session_id,
        f"{candidate_id}.pdf",
        f"private:{candidate_id}".encode(),
    )
    store.save_candidates(
        session_id,
        document["id"],
        [
            {
                "id": candidate_id,
                "name": "Example University",
                "country": "Exampleland",
                "program": "Exchange",
                "home_reviewed": reviewed,
                "official_url": official_url,
            }
        ],
    )
    store.set_document_analysis(
        session_id,
        document["id"],
        document_status or ("reviewed" if reviewed else "review_required"),
        [],
    )
    return document


def _page(
    *,
    school_id: str = "exampleland:university-1",
    school_name: str = "Example University",
    topic_class: str = "general",
    fetched_at: datetime | None = None,
    canonical_url: str = "https://exchange.example.edu/visiting",
    public_text: str = "Official exchange information.",
    embedding_version: str = "embed-v1",
) -> dict:
    return {
        "school_id": school_id,
        "school_name": school_name,
        "canonical_url": canonical_url,
        "topic_class": topic_class,
        "public_text": public_text,
        "fetched_at": (fetched_at or datetime.now(UTC)).isoformat(),
        "embedding_version": embedding_version,
    }


def _approved_link(session_id: str, candidate_id: str, page: dict) -> dict:
    return {
        "session_id": session_id,
        "candidate_id": candidate_id,
        "page_id": page["id"],
        "approval_status": "approved",
        "provenance": "session_user_confirmation",
    }


def _authorize(store: Store, session_id: str, candidate_id: str, page: dict) -> dict:
    return store.confirm_candidate_source(session_id, candidate_id, page["id"])


def test_sessions_share_approved_public_page_but_keep_private_data_isolated(store):
    first_session = store.create_session()
    second_session = store.create_session()
    first_document = _candidate(store, first_session, candidate_id="candidate-first")
    second_document = _candidate(store, second_session, candidate_id="candidate-second")
    store.create_advisor_state(
        first_session,
        {"phase": "review", "private_summary": "first applicant facts"},
    )
    store.save_advisor_turn(
        first_session,
        {
            "question": "What else would you like to add?",
            "raw_text": "private first-session answer",
            "redacted_text": "[REDACTED]",
            "skipped": False,
            "field": "additional_info",
            "next_question": None,
        },
        {"phase": "review", "turn_count": 1},
        expected_turn_count=0,
    )
    public_page = store.save_shared_official_page(_page())
    _authorize(store, first_session, "candidate-first", public_page)
    assert (
        store.get_usable_page(
            second_session, "candidate-second", "general", datetime.now(UTC)
        )
        is None
    )
    _authorize(store, second_session, "candidate-second", public_page)

    first_result = store.get_usable_page(
        first_session, "candidate-first", "general", datetime.now(UTC)
    )
    second_result = store.get_usable_page(
        second_session, "candidate-second", "general", datetime.now(UTC)
    )

    assert first_result["id"] == second_result["id"] == public_page["id"]
    assert [item["filename"] for item in store.get_documents(first_session)] == [
        "candidate-first.pdf"
    ]
    assert [item["filename"] for item in store.get_documents(second_session)] == [
        "candidate-second.pdf"
    ]
    with pytest.raises(KeyError, match="document not found"):
        store.document_path(second_session, first_document["id"])
    assert store.document_path(first_session, first_document["id"]).exists()
    assert store.get_advisor_turns(second_session) == []
    assert store.get_advisor_state(second_session) is None
    assert store.get_advisor_turns(first_session)[0]["raw_text"] == (
        "private first-session answer"
    )
    assert second_document["id"] != first_document["id"]


@pytest.mark.parametrize("approval_status", ["pending", "rejected"])
def test_unapproved_or_rejected_source_never_becomes_usable(
    store, approval_status
):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-pending")
    page = store.save_shared_official_page(_page())
    store.link_candidate_source(
        {
            "session_id": session_id,
            "candidate_id": "candidate-pending",
            "page_id": page["id"],
            "approval_status": approval_status,
            "provenance": None,
        }
    )

    assert (
        store.get_usable_page(
            session_id, "candidate-pending", "general", datetime.now(UTC)
        )
        is None
    )


def test_source_link_requires_a_reviewed_candidate_in_the_same_session(store):
    first_session = store.create_session()
    second_session = store.create_session()
    _candidate(store, first_session, candidate_id="candidate-unreviewed", reviewed=False)
    _candidate(store, second_session, candidate_id="candidate-other-session")
    page = store.save_shared_official_page(_page())

    with pytest.raises(ValueError, match="reviewed candidate"):
        store.confirm_candidate_source(first_session, "candidate-unreviewed", page["id"])
    with pytest.raises(ValueError, match="reviewed candidate"):
        store.confirm_candidate_source(first_session, "candidate-other-session", page["id"])


def test_source_link_rejects_candidate_when_its_document_is_not_reviewed(store):
    session_id = store.create_session()
    _candidate(
        store,
        session_id,
        candidate_id="candidate-draft",
        document_status="awaiting_analysis",
    )
    page = store.save_shared_official_page(_page())

    with pytest.raises(ValueError, match="reviewed candidate"):
        store.confirm_candidate_source(session_id, "candidate-draft", page["id"])


def test_source_approval_stops_working_if_document_review_is_reopened(store):
    session_id = store.create_session()
    document = _candidate(store, session_id, candidate_id="candidate-reopened")
    store.set_document_analysis(session_id, document["id"], "reviewed", [])
    page = store.save_shared_official_page(_page())
    _authorize(store, session_id, "candidate-reopened", page)
    store.set_document_analysis(session_id, document["id"], "review_required", [])

    assert (
        store.get_usable_page(
            session_id, "candidate-reopened", "general", datetime.now(UTC)
        )
        is None
    )


def test_untrusted_link_api_cannot_approve_a_source(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-pdf-source")
    page = store.save_shared_official_page(_page())

    with pytest.raises(ValueError, match="explicit source approval"):
        store.link_candidate_source(
        {
            "session_id": session_id,
            "candidate_id": "candidate-pdf-source",
            "page_id": page["id"],
            "approval_status": "approved",
            "provenance": "reviewed_pdf_url",
        }
        )


def test_user_confirmation_approves_only_the_exact_candidate_page_pair(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-confirmed")
    first_page = store.save_shared_official_page(_page())
    second_page = store.save_shared_official_page(
        _page(
            school_id="exampleland:university-2",
            canonical_url="https://other.example.edu/visiting",
        )
    )

    link = store.confirm_candidate_source(
        session_id, "candidate-confirmed", first_page["id"]
    )

    assert link["approval_status"] == "approved"
    assert link["provenance"] == "session_user_confirmation"
    assert link["page_id"] == first_page["id"]
    assert store.get_session_candidate_sources(session_id)[0]["provenance"] == (
        "session_user_confirmation"
    )
    assert store.get_usable_page(
        session_id, "candidate-confirmed", "general", datetime.now(UTC)
    )["id"] == first_page["id"]
    assert store.get_session_candidate_sources(session_id)[0]["page_id"] != second_page["id"]


def test_legacy_approval_without_an_authorization_record_is_not_usable(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-legacy-link")
    page = store.save_shared_official_page(_page())
    store.confirm_candidate_source(session_id, "candidate-legacy-link", page["id"])
    with sqlite3.connect(store.db_path) as db:
        db.execute(
            "UPDATE session_candidate_sources SET authorized_at=NULL "
            "WHERE session_id=? AND candidate_id=? AND page_id=?",
            (session_id, "candidate-legacy-link", page["id"]),
        )

    assert (
        store.get_usable_page(
            session_id, "candidate-legacy-link", "general", datetime.now(UTC)
        )
        is None
    )


def test_pdf_source_approval_requires_exact_extracted_reviewed_url(store):
    session_id = store.create_session()
    _candidate(
        store,
        session_id,
        candidate_id="candidate-pdf-url",
        official_url="HTTPS://Exchange.Example.EDU/visiting#program",
    )
    page = store.save_shared_official_page(_page())

    link = store.approve_candidate_source_from_pdf_url(
        session_id, "candidate-pdf-url", page["id"]
    )

    assert link["approval_status"] == "approved"
    assert link["provenance"] == "reviewed_pdf_url"
    assert store.get_usable_page(
        session_id, "candidate-pdf-url", "general", datetime.now(UTC)
    )["id"] == page["id"]


def test_pdf_source_approval_rejects_url_that_was_not_in_the_reviewed_pdf(store):
    session_id = store.create_session()
    _candidate(
        store,
        session_id,
        candidate_id="candidate-wrong-pdf-url",
        official_url="https://exchange.example.edu/different-school",
    )
    page = store.save_shared_official_page(_page())

    with pytest.raises(ValueError, match="does not match the reviewed PDF URL"):
        store.approve_candidate_source_from_pdf_url(
            session_id, "candidate-wrong-pdf-url", page["id"]
        )

    assert store.get_session_candidate_sources(session_id) == []


def test_same_school_name_with_distinct_ids_keeps_separate_page_versions(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-a")
    _candidate(store, session_id, candidate_id="candidate-b")
    page_a = store.save_shared_official_page(
        _page(school_id="exampleland:school-a", canonical_url="https://shared.example.edu/")
    )
    page_b = store.save_shared_official_page(
        _page(school_id="exampleland:school-b", canonical_url="https://shared.example.edu/")
    )
    _authorize(store, session_id, "candidate-a", page_a)
    _authorize(store, session_id, "candidate-b", page_b)

    result_a = store.get_usable_page(
        session_id, "candidate-a", "general", datetime.now(UTC)
    )
    result_b = store.get_usable_page(
        session_id, "candidate-b", "general", datetime.now(UTC)
    )

    assert page_a["school_name"] == page_b["school_name"]
    assert page_a["id"] != page_b["id"]
    assert result_a["school_id"] == "exampleland:school-a"
    assert result_b["school_id"] == "exampleland:school-b"


def test_new_page_version_is_selected_and_prior_versions_remain_auditable(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-versioned")
    fetched_at = datetime(2026, 1, 1, tzinfo=UTC)
    first = store.save_shared_official_page(
        _page(fetched_at=fetched_at, public_text="Version one.")
    )
    _authorize(store, session_id, "candidate-versioned", first)
    second = store.save_shared_official_page(
        _page(
            fetched_at=fetched_at + timedelta(days=1),
            public_text="Version two.",
        )
    )

    usable = store.get_usable_page(
        session_id,
        "candidate-versioned",
        "general",
        fetched_at + timedelta(days=2),
    )
    assert usable is None  # A refreshed content hash requires a new session approval.
    _authorize(store, session_id, "candidate-versioned", second)
    usable = store.get_usable_page(
        session_id,
        "candidate-versioned",
        "general",
        fetched_at + timedelta(days=2),
    )
    versions = store.get_shared_official_page_versions(
        "exampleland:university-1",
        "https://exchange.example.edu/visiting",
        "general",
    )

    assert usable["id"] == second["id"]
    assert usable["public_text"] == "Version two."
    assert len(versions) == 2
    assert {page["content_hash"] for page in versions} == {
        hashlib.sha256(b"Version one.").hexdigest(),
        hashlib.sha256(b"Version two.").hexdigest(),
    }


@pytest.mark.parametrize(
    ("topic_class", "age", "fresh"),
    [
        ("general", timedelta(days=30), True),
        ("general", timedelta(days=30, seconds=1), False),
        ("condition", timedelta(hours=24), True),
        ("condition", timedelta(hours=24, seconds=1), False),
        ("quota", timedelta(hours=24), True),
        ("quota", timedelta(hours=24, seconds=1), False),
        ("deadline", timedelta(hours=24), True),
        ("deadline", timedelta(hours=24, seconds=1), False),
    ],
)
def test_page_freshness_uses_topic_specific_expiry(store, topic_class, age, fresh):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id=f"candidate-{topic_class}-{fresh}")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    page = store.save_shared_official_page(
        _page(topic_class=topic_class, fetched_at=now - age)
    )
    candidate_id = f"candidate-{topic_class}-{fresh}"
    _authorize(store, session_id, candidate_id, page)

    result = store.get_usable_page(session_id, candidate_id, topic_class, now)

    assert (result is not None) is fresh


def test_wrong_topic_and_future_page_are_not_usable(store):
    session_id = store.create_session()
    _candidate(store, session_id, candidate_id="candidate-topic")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    page = store.save_shared_official_page(
        _page(topic_class="quota", fetched_at=now + timedelta(seconds=1))
    )
    _authorize(store, session_id, "candidate-topic", page)

    assert store.get_usable_page(session_id, "candidate-topic", "general", now) is None
    assert store.get_usable_page(session_id, "candidate-topic", "quota", now) is None


def test_session_delete_and_expiry_remove_only_private_source_links(store):
    deleted_session = store.create_session()
    expired_session = store.create_session()
    _candidate(store, deleted_session, candidate_id="candidate-deleted")
    _candidate(store, expired_session, candidate_id="candidate-expired")
    page = store.save_shared_official_page(_page())
    _authorize(store, deleted_session, "candidate-deleted", page)
    _authorize(store, expired_session, "candidate-expired", page)
    with sqlite3.connect(store.db_path) as db:
        db.execute(
            "UPDATE sessions SET created_at=datetime('now', '-25 hours') WHERE id=?",
            (expired_session,),
        )

    store.delete_session(deleted_session)
    assert store.cleanup_expired() == 1

    versions = store.get_shared_official_page_versions(
        "exampleland:university-1",
        "https://exchange.example.edu/visiting",
        "general",
    )
    assert len(versions) == 1
    assert versions[0]["id"] == page["id"]
    with sqlite3.connect(store.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM session_candidate_sources").fetchone()[0] == 0
    with pytest.raises(KeyError, match="session not found"):
        store.get_session_candidate_sources(deleted_session)
    with pytest.raises(KeyError, match="session not found"):
        store.get_session_candidate_sources(expired_session)


def test_page_url_is_canonicalized_and_content_hash_is_verified(store):
    page = store.save_shared_official_page(
        _page(
            canonical_url="HTTPS://Exchange.Example.EDU/visiting#section",
            public_text="Verified page text.",
        )
    )

    assert page["canonical_url"] == "https://exchange.example.edu/visiting"
    assert page["content_hash"] == hashlib.sha256(b"Verified page text.").hexdigest()
    with pytest.raises(ValueError, match="HTTPS"):
        store.save_shared_official_page(_page(canonical_url="http://example.edu/"))
    with pytest.raises(ValueError, match="content hash"):
        store.save_shared_official_page(
            {**_page(), "content_hash": "0" * 64}
        )


def test_legacy_approved_drive_page_is_quarantined_from_host_context_and_preferences(store):
    session_id = store.create_session()
    drive_url = "https://drive.google.com/file/d/legacy-school-materials/view"
    _candidate(
        store,
        session_id,
        candidate_id="legacy-drive-school",
        official_url=drive_url,
    )
    page = store.save_shared_official_page(
        _page(canonical_url=drive_url, public_text="School partner document folder.")
    )
    store.link_candidate_source(
        {
            "session_id": session_id,
            "candidate_id": "legacy-drive-school",
            "page_id": page["id"],
            "approval_status": "pending",
        }
    )
    with pytest.raises(ValueError, match="material portal"):
        store.confirm_candidate_source(session_id, "legacy-drive-school", page["id"])
    with store._db() as db:
        db.execute(
            "UPDATE session_candidate_sources SET approval_status='approved', "
            "provenance='session_user_confirmation', authorized_at=? "
            "WHERE session_id=? AND candidate_id=? AND page_id=?",
            (datetime.now(UTC).isoformat(), session_id, "legacy-drive-school", page["id"]),
        )

    context = store.get_candidate_eligibility_context(session_id, "legacy-drive-school")

    read_candidate = store.get_reviewed_candidates(session_id)[0]
    assert read_candidate["official_url"] is None
    assert read_candidate["material_url"] == drive_url
    assert context["candidate"]["official_url"] is None
    assert context["candidate"]["material_url"] == drive_url
    assert context["evidence_state"]["host_sources"] == []
    assert store.get_usable_page(session_id, "legacy-drive-school", "general") is None
    assert store.get_usable_preference_pages(session_id, "legacy-drive-school") == []
    assert store.get_shared_official_page(page["id"]) is None
