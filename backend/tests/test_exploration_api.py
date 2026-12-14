import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Barrier, Event, Lock
from time import sleep

import pytest
from fastapi.testclient import TestClient

from exangent.adapters.azure.foundry_web import FoundryWebSearchUnavailable
from exangent.adapters.school_store import ExplorationConcurrencyError, SchoolStore
from exangent.adapters.store import Store
from exangent.api import main as api_main
from exangent.domain.exploration_ranking import SchoolRankingFacts
from exangent.domain.living_cost import ExchangeRateSnapshot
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
    RESEARCH_PIPELINE_VERSION,
    ExplorationError,
    ExplorationService,
    SelectedSchoolResearcher,
)
from exangent.services.school_information import SchoolInformationService
from exangent.services.school_summary import SchoolSummaryService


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
def services(tmp_path, monkeypatch):
    class OfflinePlanner:
        def plan(self, _factors, _schools):
            return []

    class OfflineSummaryGenerator:
        def summarize(self, _school_name, _facts):
            return {"sentences": []}

    class OfflineExplanationGenerator:
        def explain(self, _school_name, _matches):
            return {"sentences": []}

    from exangent.services.preference_explanation import PreferenceExplanationService

    monkeypatch.setattr("exangent.services.exploration.PreferenceResearchPlanner", OfflinePlanner)
    monkeypatch.setattr("exangent.services.exploration.SchoolSummaryService",
                        lambda school_store: SchoolSummaryService(
                            school_store, generator=OfflineSummaryGenerator()))
    monkeypatch.setattr("exangent.services.exploration.PreferenceExplanationService",
                        lambda: PreferenceExplanationService(generator=OfflineExplanationGenerator()))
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


def test_exploration_activity_is_independent_per_school_and_visible_in_progress(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 2)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(session_id)
    job_id = started["job_id"]
    school_ids = [item["school_id"] for item in school_store.get_exploration_job(session_id, job_id)["outcomes"]]

    school_store.upsert_exploration_activity(job_id, school_ids[0], "school_search", "running", "正在搜尋學校公開頁面。")
    school_store.upsert_exploration_activity(job_id, school_ids[1], "material", "complete", "已讀取保存的學校資料。")
    school_store.upsert_exploration_activity(job_id, school_ids[0], "school_search", "complete", "已找到相關公開頁面。")
    progress = service.get_job(session_id, job_id)
    by_school = {item["school_id"]: item for item in progress["outcomes"]}

    assert len(by_school[school_ids[0]]["activity"]) == 1
    assert by_school[school_ids[0]]["activity"][0]["status"] == "complete"
    assert by_school[school_ids[0]]["activity"][0]["created_at"]
    assert by_school[school_ids[1]]["activity"][0]["stage"] == "material"
    assert by_school[school_ids[0]]["current_activity"]["detail"] == "已找到相關公開頁面。"


def test_estimated_preferences_are_saved_and_slider_only_reranks(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 2)

    class Estimator:
        def __init__(self):
            self.calls = 0

        def estimate(self, preferences, schools):
            from exangent.domain.preference_estimate import PreferenceEstimate

            self.calls += 1
            return [PreferenceEstimate(
                school_id=school.school_id, preference_id=preference.id,
                score=0.9 if school.school_name.endswith("000") else 0.2,
                value="依一般知識估計", reason="同批比較", basis="general_knowledge",
            ) for preference in preferences for school in schools]

    estimator = Estimator()
    service = ExplorationService(store, school_store, researcher=Researcher(), estimate_service=estimator)
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    ranking = service.get_ranking(session_id)
    assert [item["score"] for item in ranking["all"]] == [0.9, 0.2]
    assert ranking["all"][0]["preference_matches"][0]["estimate_basis"] == "general_knowledge"
    assert service.get_job(session_id, job_id)["estimate_status"] == "complete"
    service.update_weights(session_id, snapshot_id=ranking["snapshot_id"],
                           expected_revision=ranking["revision"], weights={ranking["preferences"][0]["id"]: 5})
    assert estimator.calls == 1


def test_all_six_selected_schools_rank_when_one_has_no_public_facts(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 6)

    class FiveSourcedSchools(Researcher):
        def __call__(self, candidate, school_id):
            if candidate.name.endswith("005"):
                self.calls.append(candidate.id)
                return SchoolRankingFacts()
            return super().__call__(candidate, school_id)

    class GeneralKnowledgeEstimator:
        def estimate(self, preferences, schools):
            from exangent.domain.preference_estimate import PreferenceEstimate

            assert len(schools) == 6
            assert schools[-1].evidence == []
            return [PreferenceEstimate(
                school_id=school.school_id, preference_id=preference.id,
                score=0.9 - index * 0.1,
                value="依學校所在國家與一般知識推估", reason="仍須核對實際校區資料。",
                basis="general_knowledge", uncertainty="未取得公開來源",
            ) for preference in preferences for index, school in enumerate(schools)]

    service = ExplorationService(
        store, school_store, researcher=FiveSourcedSchools(),
        estimate_service=GeneralKnowledgeEstimator(),
    )
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    ranking = service.get_ranking(session_id)

    assert service.get_job(session_id, job_id)["estimate_status"] == "complete"
    assert ranking["score_enabled"] is True
    assert [school["rank"] for school in ranking["all"]] == [1, 2, 3, 4, 5, 6]
    assert ranking["all"][-1]["facts"] == []
    assert ranking["all"][-1]["preference_matches"][0]["estimate_basis"] == "general_knowledge"


def test_estimate_failure_keeps_researched_school_facts(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class FailingEstimator:
        def estimate(self, _preferences, _schools):
            raise RuntimeError("fixture model outage")

    service = ExplorationService(store, school_store, researcher=Researcher(),
                                 estimate_service=FailingEstimator())
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["estimate_status"] == "failed"
    assert service.get_job(session_id, job_id)["status"] == "partial"
    assert service.get_ranking(session_id)["all"][0]["facts"]


def test_estimate_only_failure_can_retry_without_researching_again(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class RecoveringEstimator:
        def __init__(self):
            self.calls = 0

        def estimate(self, preferences, schools):
            from exangent.domain.preference_estimate import PreferenceEstimate

            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary model outage")
            return [PreferenceEstimate(school_id=school.school_id, preference_id=preference.id,
                                       score=0.7, value="預估", basis="general_knowledge")
                    for school in schools for preference in preferences]

    researcher = Researcher()
    estimator = RecoveringEstimator()
    service = ExplorationService(store, school_store, researcher=researcher, estimate_service=estimator)
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["estimate_status"] == "failed"
    service.retry(session_id, job_id)
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["estimate_status"] == "complete"
    assert len(researcher.calls) == 1
    assert estimator.calls == 2


def test_normal_unknown_estimate_completes_without_inventing_a_rank(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class UnknownEstimator:
        def estimate(self, preferences, schools):
            from exangent.domain.preference_estimate import PreferenceEstimate

            return [PreferenceEstimate(school_id=school.school_id, preference_id=preference.id,
                                       basis="unknown", reason="目前無合理估計")
                    for school in schools for preference in preferences]

    service = ExplorationService(store, school_store, researcher=Researcher(),
                                 estimate_service=UnknownEstimator())
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["estimate_status"] == "complete"
    assert service.get_job(session_id, job_id)["status"] == "complete"
    assert service.get_ranking(session_id)["all"][0]["rank"] is None


def test_saved_dated_rates_are_given_to_estimator(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    school_store.save_exchange_rate_snapshot(ExchangeRateSnapshot(
        snapshot_id="rates-2026-11-18", ecb_observed_at=date(2026, 11, 18),
        bank_observed_at=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
        bank_spot_sell_twd_per_unit={"EUR": 36},
    ))

    class CapturingEstimator:
        def __init__(self):
            self.schools = []

        def estimate(self, preferences, schools):
            from exangent.domain.preference_estimate import PreferenceEstimate

            self.schools = schools
            return [PreferenceEstimate(school_id=school.school_id, preference_id=preference.id,
                                       basis="unknown") for school in schools for preference in preferences]

    estimator = CapturingEstimator()
    service = ExplorationService(store, school_store, researcher=Researcher(), estimate_service=estimator)
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert estimator.schools[0].exchange_rates.snapshot_id == "rates-2026-11-18"


@pytest.mark.parametrize("status", ["partial", "missing"])
def test_city_budget_gap_activity_persists_without_failing_school(services, status):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class ReportingResearcher(SelectedSchoolResearcher):
        def __call__(self, candidate, school_id, progress=None):
            progress("city_budget", status, "城市費用資料尚不足。")
            return Researcher()(candidate, school_id)

    service = ExplorationService(store, school_store, researcher=ReportingResearcher(school_store))
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)

    outcome = service.get_job(session_id, job_id)["outcomes"][0]
    assert outcome["research_status"] == "researched"
    assert next(step for step in outcome["activity"] if step["stage"] == "city_budget")["status"] == status


def test_retry_partial_job_reuses_successful_school_and_recovers_failure(services):
    store, school_store = services
    session_id, candidate_ids = seed_ready_session(store, 2)
    researcher = Researcher(fail_ids={candidate_ids[1]})
    service = ExplorationService(store, school_store, researcher=researcher)
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["status"] == "partial"

    researcher.fail_ids.clear()
    retried = service.retry(session_id, job_id)
    assert retried["job_id"] == job_id
    assert retried["attempt"] == 2
    service.run_job(session_id, job_id)

    assert service.get_job(session_id, job_id)["status"] == "complete"
    assert len(researcher.calls) == 3
    assert school_store.get_exploration_job(session_id, job_id)["attempt"] == 2


def test_background_job_saves_intents_from_confirmed_preferences_only(services):
    from exangent.domain.preference_research import ResearchIntent

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    calls = []

    class Planner:
        def plan(self, factors, schools):
            calls.append((factors, schools))
            return [ResearchIntent(
                preference_id="pref-test", text="France", topic="確認目的地", scope="school",
                metric="qualitative", direction="match", query_templates=["{school} country"],
            )]

    service = ExplorationService(store, school_store, researcher=Researcher(), preference_planner=Planner())
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)

    saved = school_store.get_exploration_job(session_id, job_id)
    assert saved["research_intents"][0]["topic"] == "確認目的地"
    assert calls[0][0][0].value == "France"
    assert set(calls[0][1][0]) == {"name", "country", "city", "campus"}


def test_completed_job_exposes_cited_personalized_explanation(services):
    from exangent.domain.preference_explanation import (
        PersonalizedExplanation,
        PersonalizedSentence,
    )

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class Explainer:
        def explain(self, school_name, matches):
            assert school_name == "University 000"
            assert matches
            return PersonalizedExplanation(status="ready", sentences=[
                PersonalizedSentence(text="依已核對的資料，此校符合你選的目的地。", citation_ids=["source-1"])
            ])

    service = ExplorationService(store, school_store, researcher=Researcher(),
                                 explanation_service=Explainer())
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)

    school = service.get_ranking(session_id)["all"][0]
    assert school["personalized_explanation"]["status"] == "ready"
    assert school["personalized_explanation"]["sentences"][0]["text"].startswith("依已核對")


def test_missing_preference_topic_can_retry_without_discarding_school_facts(services):
    from exangent.domain.preference_research import (
        PreferenceTopicResult,
        ResearchIntent,
    )

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    intent = ResearchIntent(preference_id="pref-topic", text="離機場近", topic="校區到機場",
                            scope="campus", metric="transit_minutes", direction="lower",
                            query_templates=["{school} airport route"])

    class Planner:
        def plan(self, _factors, _schools):
            return [intent]

    class TopicResearcher(Researcher):
        def __call__(self, candidate, school_id):
            result = super().__call__(candidate, school_id)
            result.preference_topics = [PreferenceTopicResult(
                intent=intent, status="missing" if len(self.calls) == 1 else "usable",
                reason="尚未找到路線。" if len(self.calls) == 1 else "路線已核對。",
            )]
            return result

    researcher = TopicResearcher()
    service = ExplorationService(store, school_store, researcher=researcher, preference_planner=Planner())
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["status"] == "partial"

    service.retry(session_id, job_id)
    service.run_job(session_id, job_id)
    assert service.get_job(session_id, job_id)["status"] == "complete"
    assert len(researcher.calls) == 2
    assert service.get_ranking(session_id)["all"][0]["facts"]


def test_running_research_activity_is_visible_before_school_finishes(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    entered = Event()
    release = Event()

    class ReportingResearcher(SelectedSchoolResearcher):
        def __call__(self, candidate, school_id, progress=None):
            progress("school_search", "running", "正在搜尋學校公開頁面。")
            entered.set()
            assert release.wait(timeout=5)
            return Researcher()(candidate, school_id)

    service = ExplorationService(store, school_store, researcher=ReportingResearcher(school_store))
    job_id = service.start(session_id)["job_id"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.run_job, session_id, job_id)
        try:
            assert entered.wait(timeout=5)
            progress = service.get_job(session_id, job_id)
            assert progress["processed_schools"] == 0
            assert progress["outcomes"][0]["current_activity"]["detail"] == "正在搜尋學校公開頁面。"
        finally:
            release.set()
        future.result(timeout=10)

    finished = service.get_job(session_id, job_id)["outcomes"][0]
    assert finished["current_activity"]["stage"] == "result"
    assert finished["current_activity"]["status"] == "complete"


def test_failed_research_closes_running_activity_without_raw_error(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class FailingResearcher(SelectedSchoolResearcher):
        def __call__(self, candidate, school_id, progress=None):
            progress("source_review", "running", "正在讀取並核對學校相關頁面。")
            raise RuntimeError("private upstream diagnostic")

    service = ExplorationService(store, school_store, researcher=FailingResearcher(school_store))
    job_id = service.start(session_id)["job_id"]
    service.run_job(session_id, job_id)
    outcome = service.get_job(session_id, job_id)["outcomes"][0]

    assert outcome["research_status"] == "research_failed"
    assert outcome["activity"][0]["status"] == "failed"
    assert outcome["current_activity"]["status"] == "failed"
    assert "private upstream diagnostic" not in str(outcome["activity"])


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
            self.first_pair = Barrier(2)
            self.started = 0
            self.active = 0
            self.maximum = 0

        def __call__(self, candidate, school_id):
            with self.lock:
                self.started += 1
                first_pair = self.started <= 2
                self.active += 1
                self.maximum = max(self.maximum, self.active)
            try:
                if first_pair:
                    self.first_pair.wait(timeout=5)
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
    assert sum(bool(school["facts"]) for school in ranking["all"]) == 93
    assert ranking["home_rules_missing"] is True
    assert ranking["ranking_mode"] == "preference_exploration"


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


def test_searching_school_progress_shows_public_pages_before_school_finishes(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    started = service.start(session_id)
    job_id = started["job_id"]
    school_store.claim_exploration_job(session_id, job_id)
    job = school_store.get_exploration_job(session_id, job_id)
    outcome = {**job["outcomes"][0], "research_status": "searching"}
    school_store.update_exploration_job(
        session_id, job_id, {"outcomes": [outcome]}, lease_token=job["lease_token"]
    )
    school_id = make_school_identity("France", "University 000").identity_key
    assert school_id is not None
    school_store.save_school_information(
        SchoolSource(
            source_id="public-page-1", source_type="general_web", school_id=school_id,
            school_name="University 000", country="France",
            url="https://university.example.edu/exchange", title="Exchange students",
            content_hash="a" * 64, observed_at=date(2026, 11, 17),
        ),
        [],
    )

    progress = service.get_job(session_id, job_id)
    assert progress["processed_schools"] == 0
    assert progress["outcomes"][0]["public_source_count"] == 1
    assert progress["outcomes"][0]["new_public_source_count"] == 1
    assert progress["saved_public_sources"] == 1
    assert progress["new_public_sources"] == 1


def test_saved_public_source_baseline_is_not_counted_as_new(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    school_id = make_school_identity("France", "University 000").identity_key
    assert school_id is not None
    school_store.save_school_information(SchoolSource(
        source_id="saved-page", source_type="general_web", school_id=school_id,
        school_name="University 000", country="France",
        url="https://university.example.edu/exchange", title="Exchange students",
        content_hash="a" * 64, observed_at=date(2026, 11, 17),
    ), [])
    service = ExplorationService(store, school_store, researcher=Researcher())
    job_id = service.start(session_id)["job_id"]
    outcome = service.get_job(session_id, job_id)["outcomes"][0]
    assert outcome["public_source_count"] == 1
    assert outcome["new_public_source_count"] == 0
    assert service.get_job(session_id, job_id)["new_public_sources"] == 0


def test_preference_topic_source_counts_once_as_new(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    job_id = service.start(session_id)["job_id"]
    school_id = service.get_job(session_id, job_id)["outcomes"][0]["school_id"]
    school_store.update_exploration_job(session_id, job_id, {"facts_by_school": {school_id: {
        "preference_topics": [{"evidence": [
            {"source_id": "a", "source_url": "https://example.edu/cost"},
            {"source_id": "b", "source_url": "https://example.edu/cost/"},
        ]}],
    }}})
    progress = service.get_job(session_id, job_id)
    assert progress["saved_public_sources"] == 1
    assert progress["new_public_sources"] == 1


def test_saved_city_source_is_counted_for_school_with_known_city(services):
    from exangent.domain.school_information import city_identity_key

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    city_key = city_identity_key("France", "Paris")
    school_store.save_school_information(SchoolSource(
        source_id="paris-cost", source_type="city_web", school_id=city_key,
        school_name="Paris", city_name="Paris", country="France",
        url="https://example.edu/paris-cost", title="Paris costs",
        content_hash="c" * 64, observed_at=date(2026, 11, 18),
    ), [])
    service = ExplorationService(store, school_store, researcher=Researcher())
    job_id = service.start(session_id)["job_id"]
    school_id = service.get_job(session_id, job_id)["outcomes"][0]["school_id"]
    school_store.update_exploration_job(session_id, job_id, {"facts_by_school": {school_id: {"city": "Paris"}}})
    assert service.get_job(session_id, job_id)["saved_public_sources"] == 1


def test_new_saved_page_version_starts_fresh_job_after_completed_run(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    first_id = service.start(session_id)["job_id"]
    service.run_job(session_id, first_id)
    school_id = make_school_identity("France", "University 000").identity_key
    school_store.save_school_information(SchoolSource(
        source_id="updated-page", source_type="general_web", school_id=school_id,
        school_name="University 000", country="France", url="https://example.edu/new",
        title="New page", content_hash="b" * 64, observed_at=date(2026, 11, 18),
    ), [])
    restarted = service.start(session_id)
    assert restarted["job_id"] == first_id
    assert restarted["reused"] is False
    assert restarted["status"] == "queued"


def test_background_exploration_stops_when_session_is_deleted_during_planning(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class DeletingPlanner:
        def plan(self, _factors, _schools):
            store.delete_session(session_id)
            return []

    service = ExplorationService(
        store, school_store, researcher=Researcher(), preference_planner=DeletingPlanner(),
    )
    started = service.start(session_id)

    result = service.run_job(session_id, started["job_id"])

    assert result == {"job_id": started["job_id"], "status": "cancelled"}
    with pytest.raises(KeyError, match="exploration job not found"):
        school_store.get_exploration_job(session_id, started["job_id"])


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
    with pytest.raises(ExplorationConcurrencyError):
        school_store.upsert_exploration_activity(
            job_id, "school-1", "school_search", "running", "舊工作仍在搜尋。",
            lease_token=old_token,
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


def test_summary_version_change_creates_new_job_without_research_pipeline_change(services, monkeypatch):
    import exangent.services.exploration as exploration_module

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    service = ExplorationService(store, school_store, researcher=Researcher())
    old_version = exploration_module.SUMMARY_VERSION
    monkeypatch.setattr(exploration_module, "SUMMARY_VERSION", old_version - 1)
    old = service.start(session_id)
    monkeypatch.setattr(exploration_module, "SUMMARY_VERSION", old_version)

    new = service.start(session_id)

    assert new["job_id"] != old["job_id"]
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
    assert len(ranking["top10"]) == 2
    assert len(ranking["unknown"]) == 0
    assert all(school["home_status"] == "unknown" and school["facts"] for school in ranking["all"])
    assert all(outcome["status"] == "researched" for outcome in progress["outcomes"])


@pytest.mark.parametrize(
    ("school_name", "country", "english_name", "url", "page_text"),
    [
        ("塞吉巴黎大學", "法國 France", "Cergy Paris Université", "https://cergy.example.edu/life",
         "Cergy Paris Université is in France. Student life includes local clubs."),
        ("佛羅里達大學", "美國U.S.A.", "University of Florida", "https://florida.example.edu/life",
         "University of Florida is in the United States. Student life includes local clubs."),
        ("布拉提斯拉瓦經濟大學", "斯洛伐克 Slovenská", "University of Economics in Bratislava",
         "https://bratislava.example.edu/life",
         "University of Economics in Bratislava is in Slovakia. Student life includes local clubs."),
    ],
)
def test_unknown_home_school_searches_public_page_without_imported_materials(
    services, school_name, country, english_name, url, page_text,
):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidates = store.get_reviewed_candidates(session_id)
    candidates[0]["name"] = school_name
    candidates[0]["country"] = country
    candidates[0]["raw_cells"] = {
        "學校(英文) Partner University(English)": english_name,
    }
    store.save_document_review(session_id, candidates[0]["document_id"], candidates, [], [])

    class Search:
        def __init__(self):
            self.calls = []

        def search(self, query):
            self.calls.append(query)
            return [{"url": url, "title": "Student life"}]

    class Reader:
        def read(self, url):
            return {
                "final_url": url,
                "title": f"{english_name} student life",
                "text": page_text,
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
    assert "overview" in search.calls[0]
    assert all(english_name in query for query in search.calls)
    assert all("living costs" not in query for query in search.calls)
    assert len(ranking["top10"]) == 1
    assert ranking["all"][0]["facts"][0]["value"] == "Student life includes local clubs."
    assert ranking["all"][0]["facts"][0]["source_url"] == url
    assert all("匯入資料" not in gap for gap in ranking["all"][0]["source_gaps"])


def test_exchange_rates_are_fetched_only_for_a_comparable_monthly_total(services):
    store, school_store = services

    class Rates:
        def __init__(self):
            self.calls = 0

        def fetch_snapshot(self):
            self.calls += 1
            from exangent.domain.living_cost import ExchangeRateSnapshot

            return ExchangeRateSnapshot(ecb_observed_at=date(2026, 11, 17), bank_observed_at=None)

    provider = Rates()
    service = ExplorationService(store, school_store, rate_provider=provider)
    job = {"confirmed_preferences": {"factors": [{"key": "budget", "value": "TWD 50000 per month"}]}}

    def school_cost(value: str) -> SchoolRankingFacts:
        return SchoolRankingFacts(facts=[SchoolFact(
            id="cost", school_id="school", field="living_cost", value=value, excerpt=value,
            source_id="source", source_type="general_web", source_title="Student guide",
            content_hash="a" * 64, status="usable",
        )])

    service._attach_rates_if_needed(school_cost("Dormitory rent is EUR 850 per month."), job)
    assert provider.calls == 0

    service._attach_rates_if_needed(school_cost("Total student living costs are EUR 950 per month."), job)
    assert provider.calls == 1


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
    school = service.get_ranking(session_id)["all"][0]
    activity = service.get_job(session_id, started["job_id"])["outcomes"][0]["activity"]

    assert school["facts"] == []
    assert any("已搜尋公開網頁" in gap for gap in school["source_gaps"])
    assert next(item for item in activity if item["stage"] == "school_search")["status"] == "missing"


def test_rejected_school_pages_are_reported_as_rejected_not_as_empty_search(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class Search:
        def search(self, _query):
            return [{"url": "https://other.example.edu/about", "title": "Other university"}]

    class Reader:
        def read(self, url):
            return {"final_url": url, "title": "Other university",
                    "text": "Other university welcomes incoming students."}

    information = SchoolInformationService(school_store, page_reader=Reader())
    researcher = SelectedSchoolResearcher(school_store, information_service=information,
                                          web_searcher=Search())
    activity = []

    researcher(candidate, "school", progress=lambda stage, status, detail: activity.append((stage, status, detail)))

    assert any(stage == "school_search" and "1 個" in detail for stage, _, detail in activity)
    assert any(stage == "source_review" and status == "missing" and "1 個" in detail
               for stage, status, detail in activity)


def test_public_search_uses_later_relevant_page_after_pdf_and_wrong_school(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])

    class Search:
        def search(self, _query):
            return [
                {"url": "https://example.edu/facts.pdf", "title": "Factsheet"},
                {"url": "https://other.example.edu/about", "title": "Other university"},
                {"url": "https://example.edu/search", "title": "Search"},
                {"url": "https://example.edu/life", "title": "University 000 life"},
            ]

    class Reader:
        def read(self, url):
            if url.endswith(".pdf"):
                from exangent.adapters.page_reader import PageReadError
                raise PageReadError("unsupported_content_type", "not HTML")
            if url.endswith("/about"):
                return {"final_url": url, "title": "Other university", "text": "Other university has a campus."}
            if url.endswith("/search"):
                return {"final_url": url, "title": "University 000 search", "text": "University 000 Search here: https://example.edu/search"}
            return {"final_url": url, "title": "University 000 life", "text": "University 000 provides student clubs."}

    class Extractor:
        def extract(self, text, _name, _source):
            if "student clubs" in text:
                return [{"field": "student_life", "value": "student clubs", "excerpt": "provides student clubs."}]
            return []

    information = SchoolInformationService(
        school_store, page_reader=Reader(), extractor=Extractor(), today=date(2026, 11, 17)
    )
    researcher = SelectedSchoolResearcher(
        school_store, information_service=information, web_searcher=Search(), today=date(2026, 11, 17)
    )

    facts = researcher(candidate, "group").facts

    assert [fact.value for fact in facts] == ["student clubs"]
    assert all("Other university" not in fact.excerpt for fact in facts)


def test_reviewed_original_school_name_is_used_as_a_search_and_page_identity_alias():
    candidate = Candidate(
        id="candidate-1", name="布拉格捷克理工大學", country="Czech",
        document_id="document-1", source_page=1,
        notes_text="原名：České vysoké učení technické v Praze 限申請秋季交換",
        home_reviewed=True,
    )

    aliases = SelectedSchoolResearcher._candidate_aliases(candidate)

    assert aliases == ["布拉格捷克理工大學", "České vysoké učení technické v Praze"]


def test_zero_source_estimate_input_retains_school_english_alias():
    from exangent.domain.exploration_ranking import CandidateHomeResult
    from exangent.domain.models import HomeScreeningResult

    candidate = Candidate(
        id="candidate-1", name="米尼奧大學", country="葡萄牙",
        document_id="document-1", source_page=1, home_reviewed=True,
        raw_cells={"學校(英文)": "University of Minho"},
    )
    group = ExplorationService._group([
        CandidateHomeResult(candidate=candidate, result=HomeScreeningResult(status="unknown")),
    ])[0]

    estimate_input = ExplorationService._estimate_input(group, SchoolRankingFacts())

    assert estimate_input.school_name == "米尼奧大學"
    assert estimate_input.aliases == ["米尼奧大學", "University of Minho"]
    assert estimate_input.evidence == []


def test_estimate_input_distinguishes_empty_search_from_unavailable_research():
    from exangent.domain.preference_research import (
        PreferenceTopicResult,
        ResearchIntent,
    )

    def topic(preference_id, status, unresolved_reason=None):
        intent = ResearchIntent(
            preference_id=preference_id, text=preference_id, topic=preference_id,
            scope="school", metric="qualitative", direction="match",
            query_templates=["{school} campus life"], unresolved_reason=unresolved_reason,
        )
        return PreferenceTopicResult(intent=intent, status=status, reason="搜尋狀態")

    facts = SchoolRankingFacts(preference_research_active=True, preference_topics=[
        topic("unavailable", "unavailable"),
        topic("no_result", "missing"),
        topic("no_query", "missing", "無法規劃安全查詢"),
    ])
    group = {"school_id": "s1", "school_name": "Example", "country": "France"}

    estimate_input = ExplorationService._estimate_input(group, facts)

    assert set(estimate_input.research_unavailable_preference_ids) == {"unavailable", "no_query"}
    failed_input = ExplorationService._estimate_input(
        group, facts, research_status="research_failed",
        preference_ids=["unavailable", "no_result", "no_query"],
    )
    assert set(failed_input.research_unavailable_preference_ids) == {
        "unavailable", "no_result", "no_query",
    }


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
    reused_activity = []
    second = researcher(candidate, "ignored-group-key",
                        progress=lambda stage, status, detail: reused_activity.append((stage, status, detail)))

    assert search.calls == 1
    assert first.gaps == second.gaps
    assert any("已搜尋公開網頁" in gap for gap in second.gaps)
    assert any(stage == "source_review" and status == "missing"
               for stage, status, _ in reused_activity)


def test_new_research_pipeline_retries_previous_same_day_search_attempt(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])
    school_id = make_school_identity(candidate.country, candidate.name).identity_key
    assert school_id is not None
    school_store.record_public_search_attempt(school_id, date(2026, 11, 17), pipeline_version=13)

    class Search:
        def __init__(self):
            self.calls = 0

        def search(self, _query):
            self.calls += 1
            return []

    search = Search()
    researcher = SelectedSchoolResearcher(
        school_store, web_searcher=search, today=date(2026, 11, 17)
    )
    researcher(candidate, school_id)
    researcher(candidate, school_id)

    assert search.calls == 1


def test_old_search_attempt_table_migrates_without_reusing_old_pipeline_result(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE school_public_search_attempts "
            "(school_id TEXT PRIMARY KEY, searched_on TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO school_public_search_attempts VALUES (?,?)",
            ("FRA:university 000", "2026-11-17"),
        )

    store = SchoolStore(path)

    assert store.last_public_search_attempt("FRA:university 000") == date(2026, 11, 17)
    assert store.last_public_search_attempt("FRA:university 000", pipeline_version=4) is None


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


def test_city_cost_failure_keeps_cached_school_facts(services, monkeypatch):
    from exangent.domain.preference_research import ResearchIntent

    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    candidate = Candidate.model_validate(store.get_reviewed_candidates(session_id)[0])
    school_id = make_school_identity(candidate.country, candidate.name).identity_key
    assert school_id is not None
    source = SchoolSource(
        source_id="cached-city-intro", source_type="general_web", school_id=school_id,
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
        for field, value in (("overview", "University introduction."), ("campus_city", "Paris"))
    ])
    school_store.record_public_search_attempt(school_id, date(2026, 11, 17), pipeline_version=RESEARCH_PIPELINE_VERSION)
    researcher = SelectedSchoolResearcher(school_store, today=date(2026, 11, 17))
    def fail_city_search(*_args, **_kwargs):
        raise RuntimeError("temporary city cost provider failure")
    monkeypatch.setattr(researcher, "_search_city_budget", fail_city_search)
    events = []
    intent = ResearchIntent(
        preference_id="cost", text="生活費低一點", topic="城市每月總額",
        scope="city", metric="monthly_student_budget", direction="lower",
        query_templates=["{city} {country} student monthly living cost including rent"],
    )
    result = researcher(candidate, school_id, intents=[intent],
                        progress=lambda stage, status, detail: events.append((stage, status, detail)))
    assert any(fact.field == "overview" for fact in result.facts)
    assert any(stage == "city_budget" and status == "failed" for stage, status, _ in events)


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


def test_summary_arrives_after_researched_facts_without_changing_rank(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    calls = []
    started_job = []

    class Generator:
        def summarize(self, _school_name, facts):
            calls.append(facts[0].id)
            progress = school_store.get_exploration_job(session_id, started_job[0])
            assert progress["processed_schools"] == 1
            assert progress["facts_by_school"]
            assert school_store.get_exploration_snapshot(session_id, started_job[0])["revision"] >= 1
            return {"sentences": [{"text": "該校提供社團活動。", "fact_ids": [facts[0].id]}]}

    summaries = SchoolSummaryService(school_store, generator=Generator())
    service = ExplorationService(
        store, school_store, researcher=Researcher(),
        summary_service=summaries,
    )
    started = service.start(session_id)
    started_job.append(started["job_id"])
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)

    assert len(calls) == 1
    assert ranking["top10"][0]["rank"] == 1
    assert ranking["top10"][0]["summary_status"] == "ready"
    assert ranking["top10"][0]["summary"]["sentences"][0]["text"] == "該校提供社團活動。"
    assert ranking["top10"][0]["summary"]["sentences"][0]["fact_ids"] == calls
    assert service.get_job(session_id, started["job_id"])["outcomes"][0]["summary_status"] == "ready"
    canonical_school_id = make_school_identity("France", "University 000").identity_key
    assert canonical_school_id is not None
    assert summaries.lookup(
        canonical_school_id,
        [SchoolFact.model_validate(item) for item in ranking["top10"][0]["facts"]],
    ) is not None

    service.update_weights(
        session_id, snapshot_id=ranking["snapshot_id"], expected_revision=ranking["revision"],
        weights={key: 4 for key in ranking["weights"]},
    )
    assert len(calls) == 1


def test_summary_failure_keeps_researched_facts_and_marks_only_summary_failed(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class FailingGenerator:
        def summarize(self, _name, _facts):
            raise RuntimeError("summary outage")

    service = ExplorationService(
        store, school_store, researcher=Researcher(),
        summary_service=SchoolSummaryService(school_store, generator=FailingGenerator()),
    )
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)

    assert ranking["status"] == "complete"
    assert len(ranking["top10"][0]["facts"]) == 1
    assert ranking["top10"][0]["summary_status"] == "failed"
    assert ranking["top10"][0]["summary"] is None


def test_failed_current_summary_can_show_still_supported_prior_introduction(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)

    class Generator:
        def summarize(self, _school_name, facts):
            return {"sentences": [{"text": "該校提供社團活動。", "fact_ids": [facts[0].id]}]}

    service = ExplorationService(
        store, school_store, researcher=Researcher(),
        summary_service=SchoolSummaryService(school_store, generator=Generator()),
    )
    started = service.start(session_id)
    service.run_job(session_id, started["job_id"])
    ranking = service.get_ranking(session_id)
    school = ranking["top10"][0]
    original_fact = SchoolFact.model_validate(school["facts"][0])
    school["facts"].append(original_fact.model_copy(update={
        "id": "additional-overview", "field": "overview", "value": "The school has a campus.",
        "excerpt": "The school has a campus.",
    }).model_dump(mode="json"))

    refreshed = service._add_host_statuses(session_id, ranking, {
        "outcomes": [{"school_id": school["school_id"], "summary_status": "failed"}],
    })

    assert refreshed["top10"][0]["summary_status"] == "ready"
    assert refreshed["top10"][0]["summary"]["sentences"][0]["text"] == "該校提供社團活動。"


def test_interrupted_summary_resumes_from_saved_school_facts_without_new_search(services):
    store, school_store = services
    session_id, _ = seed_ready_session(store, 1)
    researcher = Researcher()

    class FailingGenerator:
        def summarize(self, _name, _facts):
            raise RuntimeError("temporary outage")

    initial = ExplorationService(
        store, school_store, researcher=researcher,
        summary_service=SchoolSummaryService(school_store, generator=FailingGenerator()),
    )
    started = initial.start(session_id)
    initial.run_job(session_id, started["job_id"])
    job = school_store.get_exploration_job(session_id, started["job_id"])
    outcomes = [{key: value for key, value in item.items() if key != "summary_status"}
                for item in job["outcomes"]]
    school_store.update_exploration_job(
        session_id, started["job_id"],
        {"status": "running", "lease_until": "2020-01-01T00:00:00+00:00", "outcomes": outcomes},
    )

    class Generator:
        def summarize(self, _name, facts):
            return {"sentences": [{"text": "該校提供社團活動。", "fact_ids": [facts[0].id]}]}

    resumed = ExplorationService(
        store, school_store, researcher=researcher,
        summary_service=SchoolSummaryService(school_store, generator=Generator()),
    )
    resumed.run_job(session_id, started["job_id"])

    assert len(researcher.calls) == 1
    assert resumed.get_ranking(session_id)["top10"][0]["summary_status"] == "ready"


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


