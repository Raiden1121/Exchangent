import pytest

from exangent.adapters.store import Store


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


def test_store_reuses_identical_pdf_within_session(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    session_id = store.create_session()
    first = store.add_document(session_id, "exchange.pdf", b"same bytes")
    second = store.add_document(session_id, "renamed.pdf", b"same bytes")
    assert first["id"] == second["id"]
    assert len(store.get_documents(session_id)) == 1
