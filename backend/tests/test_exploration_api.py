import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Event, Lock
from time import sleep

import pytest
from fastapi.testclient import TestClient

from exangent.adapters.azure.foundry_web import FoundryWebSearchUnavailable
from exangent.adapters.school_store import ExplorationConcurrencyError, SchoolStore
from exangent.adapters.store import Store
from exangent.api import main as api_main
from exangent.domain.exploration_ranking import SchoolRankingFacts
from exangent.domain.models import (
    AdvisorState,
    AdvisorSummaryRequest,
    Candidate,
    ConfirmedPreference,
    Evidence,
    PreferenceFactor,
    ProfileFacts,
    Requirement,
)
from exangent.domain.school_identity import make_school_identity
from exangent.domain.school_information import SchoolFact, SchoolSource
from exangent.services.advisor import AdvisorService
from exangent.services.exploration import (
    ExplorationError,
    ExplorationService,
    SelectedSchoolResearcher,
)
from exangent.services.school_information import SchoolInformationService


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


def test_newly_confirmed_step_three_summary_can_start_exploration(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    state = store.get_advisor_state(session_id)
    facts = state["confirmed_facts"]
    preferences = state["confirmed_preferences"]
    state.update({
        "phase": "review",
        "draft": {"facts": facts, "preference_draft": preferences},
        "confirmed_facts": None,
        "confirmed_preferences": None,
        "confirmed_at": None,
        "confirmed_revision": None,
        "pending_confirmation": True,
        "research_status": "not_started",
    })
    store.save_advisor_state(session_id, state)
    advisor = AdvisorService(store, None, None)

    confirmed = advisor.confirm_summary(session_id, AdvisorSummaryRequest(
        expected_revision=4,
        expected_turn_count=0,
        facts=facts,
        preferences=preferences,
    ))
    assert confirmed["phase"] == "review"
    assert confirmed["confirmed_revision"] == confirmed["summary_revision"]

    service = ExplorationService(store, school_store, researcher=Researcher(), advisor_service=advisor)
    api_main.app.state.exploration_service = service
    with TestClient(api_main.app) as client:
        started = client.post(f"/api/sessions/{session_id}/exploration")
        ranking = client.get(f"/api/sessions/{session_id}/exploration/ranking")

    assert started.status_code == 202, started.text
    assert started.json()["total_schools"] == 1
    assert ranking.status_code == 200
    assert len(ranking.json()["all"]) == 1


def test_unconfirmed_review_phase_cannot_start_exploration(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    state = store.get_advisor_state(session_id)
    state["phase"] = "review"
    state["pending_confirmation"] = True
    store.save_advisor_state(session_id, state)

    with pytest.raises(ExplorationError, match="確認目前版本"):
        ExplorationService(store, school_store, researcher=Researcher()).start(session_id)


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


def test_ninety_three_schools_use_two_workers_and_publish_each_school(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 93)

    class TimedResearcher(Researcher):
        def __init__(self):
            super().__init__()
            self.lock = Lock()
            self.active = 0
            self.maximum = 0

        def __call__(self, candidate, school_id):
            with self.lock:
                self.active += 1
                self.maximum = max(self.maximum, self.active)
            try:
                sleep(0.002)
                return super().__call__(candidate, school_id)
            finally:
                with self.lock:
                    self.active -= 1

    researcher = TimedResearcher()
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])

    progress = service.get_job(session_id, started["job_id"])
    assert researcher.maximum == 2
    assert progress["processed_schools"] == 93
    assert progress["batch_history"] == [20, 20, 20, 20, 13]
    ranking = service.get_ranking(session_id)
    assert len(ranking["all"]) + len(ranking["unknown"]) == 93
    assert sum(bool(school["facts"]) for school in ranking["unknown"]) == 93
    assert ranking["home_rules_missing"] is True


def test_completed_school_becomes_visible_while_its_batch_is_still_running(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 3)
    hold = Event()

    class HoldingResearcher(Researcher):
        def __call__(self, candidate, school_id):
            if candidate.name != "University 000":
                assert hold.wait(5)
            return super().__call__(candidate, school_id)

    service = ExplorationService(store, school_store, researcher=HoldingResearcher())
    started = service.start(session_id)
    initial_revision = service.get_job(session_id, started["job_id"])["ranking_revision"]
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(service.run_job, session_id, started["job_id"])
            for _ in range(100):
                progress = service.get_job(session_id, started["job_id"])
                if progress["processed_schools"]:
                    break
                sleep(0.02)
            assert progress["processed_schools"] == 1
            assert progress["outcomes"][0]["research_status"] == "researched"
            for _ in range(100):
                progress = service.get_job(session_id, started["job_id"])
                if progress["ranking_revision"] > initial_revision:
                    break
                sleep(0.02)
            assert progress["ranking_revision"] > initial_revision
            ranking = service.get_ranking(session_id)
            assert (ranking["all"] or ranking["unknown"])[0]["facts"]
            hold.set()
            future.result(timeout=5)
    finally:
        hold.set()


def test_expired_worker_resumes_without_researching_completed_schools(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 3)
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)
    job = school_store.get_exploration_job(session_id, started["job_id"])
    first = job["groups"][0]
    candidate = Candidate.model_validate(job["home_results"][0]["candidate"])
    first_facts = researcher(candidate, first["school_id"])
    researcher.calls.clear()
    outcomes = job["outcomes"]
    outcomes[0] = {**outcomes[0], "status": "researched", "research_status": "researched", "fact_count": 1}
    school_store.update_exploration_job(session_id, started["job_id"], {
        "status": "running", "phase": "research", "processed_schools": 1,
        "outcomes": outcomes,
        "facts_by_school": {first["school_id"]: first_facts.model_dump(mode="json")},
        "lease_token": "dead-worker", "lease_until": "2020-01-01T00:00:00+00:00",
    })

    service.run_job(session_id, started["job_id"])

    progress = service.get_job(session_id, started["job_id"])
    assert progress["processed_schools"] == 3
    assert progress["status"] == "complete"
    assert len(researcher.calls) == 2
    assert candidate.id not in researcher.calls
    assert len(service.get_ranking(session_id)["all"]) == 3


def test_reclaimed_worker_lease_rejects_late_snapshot_from_old_worker(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(session_id)
    job_id = started["job_id"]
    assert school_store.claim_exploration_job(session_id, job_id)
    old_token = school_store.get_exploration_job(session_id, job_id)["lease_token"]
    school_store.update_exploration_job(session_id, job_id, {"lease_until": "2020-01-01T00:00:00+00:00"})
    assert school_store.claim_exploration_job(session_id, job_id)
    snapshot = school_store.get_exploration_snapshot(session_id, job_id)

    with pytest.raises(ExplorationConcurrencyError):
        school_store.save_exploration_snapshot(
            session_id, job_id, snapshot["snapshot_id"], snapshot,
            expected_revision=snapshot["revision"], lease_token=old_token,
        )


def test_pipeline_version_change_creates_new_job_without_snapshot_collision(services, monkeypatch):
    import exangent.services.exploration as exploration_module

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    monkeypatch.setattr(exploration_module, "RESEARCH_PIPELINE_VERSION", 2)
    old = service.start(session_id)
    monkeypatch.setattr(exploration_module, "RESEARCH_PIPELINE_VERSION", 3)

    new = service.start(session_id)

    assert new["job_id"] != old["job_id"]
    assert service.get_job(session_id, old["job_id"])["status"] == "stale"
    assert school_store.get_exploration_snapshot(session_id, new["job_id"])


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


def test_unknown_home_rules_still_research_selected_school_introductions(services):
    store, school_store = services
    session_id, candidate_ids = seed_ready_session(store, 2)
    candidates = store.get_reviewed_candidates(session_id)
    store.save_document_review(session_id, candidates[0]["document_id"], candidates, [], [])
    researcher = Researcher()
    service = ExplorationService(store, school_store, researcher=researcher)

    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)
    progress = service.get_job(session_id, started["job_id"])

    assert researcher.calls == candidate_ids
    assert ranking["top10"] == []
    assert len(ranking["unknown"]) == 2
    assert all(school["facts"] for school in ranking["unknown"])
    assert all(outcome["status"] == "researched" for outcome in progress["outcomes"])


def test_unknown_home_school_searches_public_page_without_imported_materials(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidates = store.get_reviewed_candidates(session_id)
    candidates[0]["name"] = "塞吉巴黎大學"
    candidates[0]["country"] = "法國 France"
    candidates[0]["raw_cells"] = {
        "學校(英文) Partner University(English)": "Cergy Paris Université",
    }
    store.save_document_review(session_id, candidates[0]["document_id"], candidates, [], [])

    class Search:
        def __init__(self):
            self.calls = []

        def search(self, query):
            self.calls.append(query)
            return [{"url": "https://cergy.example.edu/life", "title": "Student life"}]

    class Reader:
        def read(self, url):
            return {
                "final_url": url,
                "title": "Cergy Paris Université student life",
                "text": "Cergy Paris Université is in France. Student life includes local clubs.",
            }

    class Extractor:
        def extract(self, text, school_name, source):
            return [{
                "field": "student_life",
                "value": "Student life includes local clubs.",
                "excerpt": "Student life includes local clubs.",
            }]

    search = Search()
    information = SchoolInformationService(
        school_store, page_reader=Reader(), extractor=Extractor(), today=date(2026, 11, 17)
    )
    researcher = SelectedSchoolResearcher(
        school_store, information_service=information, web_searcher=search, today=date(2026, 11, 17)
    )
    service = ExplorationService(store, school_store, researcher=researcher)

    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)

    assert len(search.calls) == 1
    assert "Cergy Paris Université" in search.calls[0]
    assert ranking["top10"] == []
    assert ranking["unknown"][0]["facts"][0]["value"] == "Student life includes local clubs."
    assert ranking["unknown"][0]["facts"][0]["source_url"] == "https://cergy.example.edu/life"
    assert all("匯入資料" not in gap for gap in ranking["unknown"][0]["source_gaps"])


def test_empty_public_search_reports_that_search_was_attempted(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidates = store.get_reviewed_candidates(session_id)
    store.save_document_review(session_id, candidates[0]["document_id"], candidates, [], [])

    class EmptySearch:
        def search(self, _query):
            return []

    service = ExplorationService(
        store, school_store,
        researcher=SelectedSchoolResearcher(school_store, web_searcher=EmptySearch()),
    )
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    school = service.get_ranking(session_id)["unknown"][0]

    assert school["facts"] == []
    assert any("已搜尋公開網頁" in gap for gap in school["source_gaps"])


def test_same_day_empty_public_search_reuses_attempt_instead_of_searching_again(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class EmptySearch:
        def __init__(self):
            self.calls = 0

        def search(self, _query):
            self.calls += 1
            return []

    search = EmptySearch()
    researcher = SelectedSchoolResearcher(
        school_store, web_searcher=search, today=date(2026, 11, 17)
    )

    first = researcher(candidate, "ignored-group-key")
    second = researcher(candidate, "ignored-group-key")

    assert search.calls == 1
    assert first.gaps == second.gaps
    assert any("已搜尋公開網頁" in gap for gap in second.gaps)


def test_cached_overview_and_student_life_do_not_hide_missing_course_and_housing_search(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])
    school_id = make_school_identity(candidate.country, candidate.name).identity_key
    assert school_id is not None
    source = SchoolSource(
        source_id="cached-intro", source_type="general_web", school_id=school_id,
        school_name=candidate.name, country=candidate.country,
        url="https://example.edu/about", title="University introduction",
        content_hash="a" * 64, observed_at=date(2026, 11, 17),
    )
    school_store.save_school_information(source, [
        SchoolFact(
            school_id=school_id, field=field, value=value, excerpt=value,
            source_id=source.source_id, source_type="general_web",
            source_title=source.title, source_url=source.url,
            content_hash=source.content_hash or "", observed_at=date(2026, 11, 17),
        )
        for field, value in (("overview", "University introduction."), ("student_life", "Student clubs."))
    ])

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, _query):
            self.calls += 1
            return []

    search = Search()
    researcher = SelectedSchoolResearcher(school_store, web_searcher=search, today=date(2026, 11, 17))
    researcher(candidate, school_id)

    assert search.calls == 1


def test_public_search_retries_transient_failure_once_but_not_permanent_failure(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class Search:
        def __init__(self, retryable):
            self.calls = 0
            self.retryable = retryable

        def search(self, _query):
            self.calls += 1
            if self.calls == 1 or not self.retryable:
                raise FoundryWebSearchUnavailable("temporary" if self.retryable else "configuration", retryable=self.retryable)
            return []

    transient = Search(True)
    first = SelectedSchoolResearcher(school_store, web_searcher=transient, today=date(2026, 11, 17))
    first(candidate, "group")
    assert transient.calls == 2

    permanent = Search(False)
    second = SelectedSchoolResearcher(school_store, web_searcher=permanent, today=date(2026, 11, 18))
    second(candidate, "group")
    assert permanent.calls == 1


def test_persistent_search_rate_limit_does_not_cache_a_negative_result(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class RateLimitedSearch:
        def search(self, _query):
            raise FoundryWebSearchUnavailable("HTTP 429", retryable=True)

    researcher = SelectedSchoolResearcher(
        school_store, web_searcher=RateLimitedSearch(), today=date(2026, 11, 17)
    )
    researcher(candidate, "group")

    school_id = make_school_identity(candidate.country, candidate.name).identity_key
    assert school_id is not None
    assert school_store.last_public_search_attempt(school_id) is None


def test_unavailable_public_search_is_a_per_school_failure_not_no_verified_data(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class UnavailableSearch:
        def search(self, _query):
            raise FoundryWebSearchUnavailable("configuration unavailable")

    researcher = SelectedSchoolResearcher(
        school_store, web_searcher=UnavailableSearch(), today=date(2026, 11, 17)
    )
    service = ExplorationService(store, school_store, researcher=researcher)
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    progress = service.get_job(session_id, started["job_id"])

    assert progress["status"] == "partial"
    assert progress["outcomes"][0]["research_status"] == "research_failed"


def test_extraction_outage_does_not_cache_a_failed_school_search(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, _query):
            self.calls += 1
            return [{"url": "https://university.example.edu/life", "title": "Student life"}]

    class Reader:
        def read(self, url):
            return {"final_url": url, "title": "University 000 student life", "text": "University 000 has student clubs."}

    class BrokenExtractor:
        def extract(self, _text, _school_name, _source):
            raise RuntimeError("temporary service outage")

    search = Search()
    information = SchoolInformationService(
        school_store, page_reader=Reader(), extractor=BrokenExtractor(), today=date(2026, 11, 17)
    )
    researcher = SelectedSchoolResearcher(
        school_store, information_service=information, web_searcher=search, today=date(2026, 11, 17)
    )

    researcher(candidate, "group")
    researcher(candidate, "group")

    assert search.calls == 2


def test_old_exploration_job_is_stale_and_restarts_after_research_pipeline_update(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    state, _candidates, _home, _versions, selection_version = service._current_selection(session_id)
    legacy_key = hashlib.sha256(
        f"{selection_version}\0{state.summary_revision}".encode()
    ).hexdigest()
    old, _ = school_store.create_exploration_job(
        session_id, legacy_key,
        {"status": "complete", "selection_version": selection_version,
         "summary_revision": state.summary_revision},
    )

    assert service.get_job(session_id, old["job_id"])["status"] == "stale"
    restarted = service.start(session_id)
    assert restarted["job_id"] != old["job_id"]
    assert restarted["status"] == "queued"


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


