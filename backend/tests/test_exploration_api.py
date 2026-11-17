from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from exangent.adapters.azure.foundry_web import FoundryWebSearchUnavailable
from exangent.adapters.school_store import SchoolStore
from exangent.adapters.store import Store
from exangent.api import main as api_main
from exangent.domain.exploration_ranking import SchoolRankingFacts
from exangent.domain.models import (
    AdvisorState,
    Candidate,
    ConfirmedPreference,
    Evidence,
    PreferenceFactor,
    ProfileFacts,
    Requirement,
)
from exangent.domain.school_information import SchoolFact
from exangent.services.exploration import (
    ExplorationError,
    ExplorationService,
    SelectedSchoolResearcher,
)


def _home_requirement():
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


def seed_ready_session(store: Store, count: int, *, duplicate_every: int = 0) -> tuple[str, list[str]]:
    session_id = store.create_session()
    state = AdvisorState(
        phase="ready",
        summary_revision=4,
        confirmed_revision=4,
        confirmed_at=datetime(2026, 11, 17, 8, 0, tzinfo=UTC),
        confirmed_facts=ProfileFacts(major="Computer Science"),
        confirmed_preferences=ConfirmedPreference(
            factors=[PreferenceFactor(key="destination", value="France", confirmed=True)]
        ),
    )
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    document = store.add_document(session_id, "partners.pdf", b"reviewed home school rules")
    candidates = []
    for index in range(count):
        school_number = index // 2 if duplicate_every and index % duplicate_every < duplicate_every - 1 else index
        candidates.append(
            Candidate(
                id=f"{session_id[:8]}-candidate-{index:03}",
                name=f"University {school_number:03}",
                document_id=document["id"],
                source_page=1,
                source_filename="partners.pdf",
                country="France",
                program=f"Exchange program {index:03}",
                home_reviewed=True,
            ).model_dump(mode="json")
        )
    store.save_document_review(
        session_id,
        document["id"],
        candidates,
        [_home_requirement().model_dump(mode="json")],
        [],
    )
    return session_id, [candidate["id"] for candidate in candidates]


class Researcher:
    def __init__(self, *, fail_ids: set[str] | None = None):
        self.calls: list[str] = []
        self.fail_ids = fail_ids or set()

    def __call__(self, candidate: Candidate, school_id: str) -> SchoolRankingFacts:
        self.calls.append(candidate.id)
        if candidate.id in self.fail_ids:
            raise RuntimeError("fixed fixture research failure")
        fact = SchoolFact(
            id=f"{candidate.id}-life",
            school_id=school_id,
            field="student_life",
            value="Student clubs and exchange events are available.",
            excerpt="Student clubs and exchange events are available.",
            source_id=f"source:{candidate.id}",
            source_type="general_web",
            source_title="School student life",
            source_url=f"https://{candidate.id}.example.edu/student-life",
            source_page=candidate.source_page,
            content_hash="a" * 64,
            observed_at=date(2026, 11, 17),
            document_year="2026-2027",
        )
        return SchoolRankingFacts(facts=[fact])


@pytest.fixture
def services(tmp_path):
    store = Store(tmp_path / "app.sqlite", tmp_path / "uploads")
    school_store = SchoolStore(store.db_path)
    sentinel = object()
    previous = getattr(api_main.app.state, "store", sentinel)
    previous_exploration = getattr(api_main.app.state, "exploration_service", sentinel)
    api_main.app.state.store = store
    try:
        yield store, school_store
    finally:
        if previous is sentinel:
            if hasattr(api_main.app.state, "store"):
                delattr(api_main.app.state, "store")
        else:
            api_main.app.state.store = previous
        if previous_exploration is sentinel:
            if hasattr(api_main.app.state, "exploration_service"):
                delattr(api_main.app.state, "exploration_service")
        else:
            api_main.app.state.exploration_service = previous_exploration


def test_start_uses_every_reviewed_candidate_and_batches_more_than_twenty(services):
    store, school_store = services
    session_id, candidate_ids = seed_ready_session(store, 25)
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)

    started = service.start(session_id)
    provisional = service.get_ranking(session_id)

    assert started["total_schools"] == 25
    assert started["batch_size"] == 20
    assert len(provisional["all"]) == 25
    assert provisional["provisional"] is True
    assert all(school["score"] == 1 for school in provisional["all"])

    service.run_job(session_id, started["job_id"])
    progress = service.get_job(session_id, started["job_id"])

    assert progress["status"] == "complete"
    assert progress["processed_schools"] == 25
    assert progress["total_schools"] == 25
    assert progress["batch_history"] == [20, 5]
    assert len(researcher.calls) == len(candidate_ids)


def test_total_progress_counts_unique_school_identities(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 4)
    candidates = store.get_reviewed_candidates(session_id)
    for index, candidate in enumerate(candidates):
        candidate["name"] = "Same University" if index < 2 else candidate["name"]
        candidate["country"] = "France"
    document_id = candidates[0]["document_id"]
    store.save_document_review(session_id, document_id, candidates, [_home_requirement().model_dump(mode="json")], [])
    service = ExplorationService(store, school_store, researcher=Researcher())

    started = service.start(session_id)

    assert started["total_schools"] == 3


def test_partial_school_failure_keeps_completed_facts_and_marks_gap(services):
    store, school_store = services
    session_id, candidate_ids = seed_ready_session(store, 3)
    researcher = Researcher(fail_ids={candidate_ids[1]})
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)

    service.run_job(session_id, started["job_id"])
    progress = service.get_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)

    assert progress["status"] == "partial"
    assert progress["processed_schools"] == 3
    assert candidate_ids[1] in {gap["candidate_id"] for gap in progress["gaps"]}
    assert len(ranking["all"]) == 3
    assert ranking["provisional"] is False
    assert any(school["source_gaps"] for school in ranking["all"])
    assert len(researcher.calls) == 3


def test_repeated_start_is_idempotent_for_same_selection_and_summary(services):
    store, school_store = services
    session_id, _candidate_ids = seed_ready_session(store, 2)
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)

    first = service.start(session_id)
    service.run_job(session_id, first["job_id"])
    second = service.start(session_id)

    assert second["job_id"] == first["job_id"]
    assert second["reused"] is True
    assert len(researcher.calls) == 2


def test_simultaneous_start_requests_share_one_job_and_snapshot(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 5)
    service = ExplorationService(store, school_store, researcher=Researcher())

    with ThreadPoolExecutor(max_workers=4) as pool:
        starts = list(pool.map(lambda _index: service.start(session_id), range(4)))

    assert len({item["job_id"] for item in starts}) == 1
    assert school_store.get_exploration_snapshot(session_id, starts[0]["job_id"])


def test_selection_or_summary_revision_marks_prior_work_stale(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 2)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])

    state = store.get_advisor_state(session_id)
    state["summary_revision"] += 1
    state["confirmed_revision"] += 1
    store.save_advisor_state(session_id, state)

    progress = service.get_job(session_id, started["job_id"])

    assert progress["status"] == "stale"


def test_weight_update_only_reranks_snapshot_and_checks_revision(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 2)
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)
    weight_id = ranking["weights"].popitem()[0]

    changed = service.update_weights(
        session_id,
        snapshot_id=ranking["snapshot_id"],
        expected_revision=ranking["revision"],
        weights={weight_id: 0},
    )

    assert changed["score_enabled"] is False
    assert len(researcher.calls) == 2
    with pytest.raises(ExplorationError, match="版本"):
        service.update_weights(
            session_id,
            snapshot_id=ranking["snapshot_id"],
            expected_revision=ranking["revision"],
            weights={weight_id: 2},
        )


def test_api_automatically_starts_all_selected_candidates_without_a_candidate_ids_body(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 21)
    researcher = Researcher()
    api_main.app.state.exploration_service = ExplorationService(store, school_store, researcher=researcher)

    with TestClient(api_main.app) as client:
        rejected = client.post(
            f"/api/sessions/{session_id}/exploration",
            json={"candidate_ids": ["user-selected-id"]},
        )
        started = client.post(f"/api/sessions/{session_id}/exploration")
        progress = client.get(
            f"/api/sessions/{session_id}/exploration/{started.json()['job_id']}"
        )
        ranking = client.get(f"/api/sessions/{session_id}/exploration/ranking")

    assert rejected.status_code == 422
    assert started.status_code == 202
    assert progress.status_code == 200
    assert progress.json()["total_schools"] == 21
    assert progress.json()["processed_schools"] == 21
    assert len(ranking.json()["top10"]) == 10
    assert len(ranking.json()["all"]) == 21
    assert ranking.json()["preferences"] == [
        {
            "id": next(iter(ranking.json()["weights"])),
            "key": "destination",
            "value": "France",
            "default_weight": 3,
        }
    ]


def test_fixed_over_twenty_selection_merges_programs_and_reranks_without_research(services):
    store, school_store = services
    session_id, _candidate_ids = seed_ready_session(store, 22)
    candidates = store.get_reviewed_candidates(session_id)
    candidates[0]["name"] = "Université Exemple"
    candidates[1]["name"] = "Université Exemple"
    candidates[1]["program"] = "Spring exchange program"
    for index, candidate in enumerate(candidates[2:], start=2):
        candidate["name"] = f"University {index:03}"
        candidate["country"] = "France" if index % 2 else "Japan"
    store.save_document_review(
        session_id,
        candidates[0]["document_id"],
        candidates,
        [_home_requirement().model_dump(mode="json")],
        [],
    )
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)

    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    before = service.get_ranking(session_id)

    assert service.get_job(session_id, started["job_id"])["batch_history"] == [20, 1]
    assert len(before["top10"]) == 10
    assert len(before["all"]) == 21
    shared_school = next(item for item in before["all"] if item["school_name"] == "Université Exemple")
    assert len(shared_school["programs"]) == 2
    assert shared_school["facts"][0]["document_year"] == "2026-2027"
    assert shared_school["facts"][0]["source_page"] == candidates[0]["source_page"]

    weight_id = next(iter(before["weights"]))
    after = service.update_weights(
        session_id,
        snapshot_id=before["snapshot_id"],
        expected_revision=before["revision"],
        weights={weight_id: 0},
    )

    assert after["score_enabled"] is False
    assert len(after["all"]) == 21
    assert len(researcher.calls) == 21


def test_exploration_jobs_and_rankings_are_scoped_to_their_session(services):
    store, school_store = services
    first_session, _ = seed_ready_session(store, 1)
    second_session, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(first_session)

    with pytest.raises(KeyError):
        service.get_job(second_session, started["job_id"])


def test_step_two_selection_change_marks_existing_job_stale(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 3)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(session_id)

    candidates = store.get_reviewed_candidates(session_id)
    candidates.pop()
    store.save_document_review(
        session_id,
        candidates[0]["document_id"],
        candidates,
        [_home_requirement().model_dump(mode="json")],
        [],
    )

    assert service.get_job(session_id, started["job_id"])["status"] == "stale"


def test_explicit_home_rule_mismatch_is_excluded_before_school_research(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 3)
    state = store.get_advisor_state(session_id)
    state["confirmed_facts"]["major"] = "Electrical Engineering"
    store.save_advisor_state(session_id, state)
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)

    started = service.start(session_id)
    provisional = service.get_ranking(session_id)
    service.run_job(session_id, started["job_id"])
    progress = service.get_job(session_id, started["job_id"])

    assert provisional["all"] == []
    assert len(provisional["ineligible"]) == 3
    assert progress["status"] == "complete"
    assert progress["processed_schools"] == 3
    assert researcher.calls == []


def test_default_research_without_sources_reports_gaps_and_never_invents_intro(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class DisabledSearch:
        def search(self, _query):
            raise FoundryWebSearchUnavailable("search disabled in this fixed fixture")

    researcher = SelectedSchoolResearcher(school_store, web_searcher=DisabledSearch())
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)

    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)

    assert ranking["all"][0]["facts"] == []
    assert ranking["all"][0]["source_gaps"]


def test_session_deletion_and_ttl_cleanup_cascade_exploration_data(services):
    store, school_store = services
    deleted_session, _ = seed_ready_session(store, 1)
    expired_session, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    deleted_job = service.start(deleted_session)
    expired_job = service.start(expired_session)

    store.delete_session(deleted_session)
    with store._db() as db:
        db.execute("UPDATE sessions SET created_at='2000-01-01 00:00:00' WHERE id=?", (expired_session,))
    assert store.cleanup_expired(max_age_hours=0) == 1

    with school_store._db() as db:
        assert db.execute(
            "SELECT 1 FROM school_exploration_jobs WHERE job_id IN (?,?)",
            (deleted_job["job_id"], expired_job["job_id"]),
        ).fetchall() == []
        assert db.execute(
            "SELECT 1 FROM school_exploration_snapshots WHERE session_id IN (?,?)",
            (deleted_session, expired_session),
        ).fetchall() == []


def test_api_weight_update_reuses_saved_snapshot_without_research(services):
    store, school_store = services
    session_id, candidate_ids = seed_ready_session(store, 2)
    researcher = Researcher()
    api_main.app.state.exploration_service = ExplorationService(
        store, school_store, researcher=researcher
    )

    with TestClient(api_main.app) as client:
        started = client.post(f"/api/sessions/{session_id}/exploration").json()
        ranking = client.get(f"/api/sessions/{session_id}/exploration/ranking").json()
        weight_id = next(iter(ranking["weights"]))
        changed = client.put(
            f"/api/sessions/{session_id}/exploration/weights",
            json={
                "snapshot_id": ranking["snapshot_id"],
                "expected_revision": ranking["revision"],
                "weights": {weight_id: 0},
            },
        )

    assert started["job_id"] == changed.json()["job_id"]
    assert changed.status_code == 200
    assert changed.json()["revision"] == ranking["revision"] + 1
    assert researcher.calls == candidate_ids


