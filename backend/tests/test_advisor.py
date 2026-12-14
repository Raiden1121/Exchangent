import json
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from exangent import config
from exangent.adapters.azure import foundry_agent, language
from exangent.adapters.azure.foundry_agent import FoundryAgentUnavailable
from exangent.adapters.azure.language import LanguageServiceUnavailable
from exangent.adapters.store import Store
from exangent.api.main import app
from exangent.config import Settings
from exangent.domain.models import (
    AdvisorServiceError,
    AdvisorState,
    AdvisorTurnHistory,
    ConfirmedPreference,
    Evidence,
    LanguageTest,
    MissingFieldPrompt,
    PreferenceFactor,
    ProfileFacts,
    Requirement,
)
from exangent.services.advisor_evidence import fact_matches_quote
from exangent.services.explicit_facts import extract_explicit_core_facts
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("field", "value", "quote", "pending_field", "expected"),
    [
        ("term", "2027 秋季", "2027", "additional_info", False),
        ("term", "2027 秋季", "2027 秋季", "additional_info", True),
        ("home_institution", "國立東京大學", "我想去國立東京大學交換", "introduction", False),
        ("home_institution", "國立中央大學", "我就讀國立中央大學", "introduction", True),
        ("home_institution", "國立中央大學", "我不就讀國立中央大學", "introduction", False),
        ("nationality", "日本", "我想去日本交換", "additional_info", False),
        ("nationality", "台灣", "我是台灣人", "introduction", True),
        ("year", 2, "大二", "introduction", False),
        ("year", 2, "大二", "year", True),
        ("language_tests", [LanguageTest(exam="TOEFL", score=100)],
         "TOEFL 80，IELTS 100", "language_tests", False),
    ],
)
def test_fact_evidence_requires_the_claimed_meaning(
    field, value, quote, pending_field, expected
):
    assert fact_matches_quote(field, value, quote, pending_field=pending_field) is expected


def test_year_quote_cannot_hide_current_year_context():
    assert not fact_matches_quote(
        "year", 2, "大二", pending_field="year", full_answer="目前大二"
    )


def test_year_question_accepts_study_year_fragment_with_calendar_context():
    assert fact_matches_quote(
        "year", 4, "大四", pending_field="year",
        full_answer="大四（2027 秋季）",
    )


@pytest.mark.parametrize(
    ("answer", "field", "expected"),
    [
        ("我預計 2027 年出發", "introduction", 2027),
        ("2027", "departure_year", 2027),
        ("2027 秋季交換", "introduction", 2027),
        ("目前大二", "introduction", None),
        ("GPA 3.8，2027 年畢業", "introduction", None),
        ("2027 年入學", "introduction", None),
        ("我不是 2027 年出發，出發年份還沒確定", "introduction", None),
        ("我預計 2027 年出發，但還沒確定", "introduction", None),
        ("我不是 2027 年出發，是 2028 年出發", "introduction", 2028),
    ],
)
def test_departure_calendar_year_requires_explicit_exchange_context(answer, field, expected):
    assert extract_explicit_core_facts(answer, field).get("departure_year") == expected


def test_departure_year_quote_cannot_hide_graduation_context():
    assert fact_matches_quote(
        "departure_year", 2027, "2027", pending_field="introduction",
        full_answer="我在 2027 年畢業",
    ) is False
    assert fact_matches_quote(
        "departure_year", 2027, "2027", pending_field="introduction",
        full_answer="我預計 2027 年出發",
    ) is True
    assert fact_matches_quote(
        "departure_year", 2027, "2027", pending_field="introduction",
        full_answer="我不是 2027 年出發，出發年份還沒確定",
    ) is False


def test_negated_departure_year_is_not_recovered_into_the_draft(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我不是 2027 年出發，出發年份還沒確定"},
    ).json()

    assert body["draft"]["facts"]["departure_year"] is None


def test_calendar_departure_year_cannot_be_saved_as_a_complete_term(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"term": "2027"},
        "fact_evidence": {"term": "2027"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我預計 2027 年出發"},
    ).json()

    assert body["draft"]["facts"]["departure_year"] == 2027
    assert body["draft"]["facts"]["term"] == ""
    assert not fact_matches_quote(
        "term", "2027 秋季", "2027 秋季", pending_field="introduction",
        full_answer="我不是 2027 秋季交換，是 2028 春季交換",
    )


def test_departure_year_is_distinct_from_study_year_and_term(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"departure_year": 2027, "term": "2027 秋季"},
        "fact_evidence": {"departure_year": "2027", "term": "2027 秋季"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我預計 2027 秋季交換"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["departure_year"] == 2027
    assert body["draft"]["facts"]["year"] is None
    assert body["draft"]["facts"]["term"] == "2027 秋季"


def test_plain_calendar_year_answer_updates_departure_year_only(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你預計哪一年出發交換？", pending_field="departure_year",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"departure_year": 2027},
        "fact_evidence": {"departure_year": "2027"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "2027"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["departure_year"] == 2027
    assert body["draft"]["facts"]["year"] is None
    assert body["draft"]["facts"]["term"] == ""


class FakeLanguageAnalyzer:
    def __init__(self):
        self.raw_inputs = []

    def analyze(self, text: str) -> dict:
        self.raw_inputs.append(text)
        redacted = text.replace("Ray Lee", "[PERSON]").replace("0912345678", "[PHONE]")
        return {
            "redacted_text": redacted,
            "entities": [{"text": "日本", "category": "Location", "offset": 0, "length": 2}],
            "pii_entities": [{"category": "Person", "offset": 0, "length": 7}],
        }


class FakeFoundryAgent:
    def __init__(self):
        self.proposals = deque()
        self.seen_histories = []
        self.seen_drafts = []

    def next_turn(self, history, draft):
        self.seen_histories.append(history)
        self.seen_drafts.append(draft)
        if self.proposals:
            proposal = self.proposals.popleft()
            if isinstance(proposal, dict) and "fact_evidence" not in proposal:
                latest_answer = history[-1]["content"]
                if latest_answer.startswith("[使用者正在修正欄位 "):
                    latest_answer = latest_answer.split("] ", 1)[1]
                proposal = {
                    **proposal,
                    "fact_evidence": {
                        field: latest_answer
                        for field, value in proposal.get("fact_updates", {}).items()
                        if value is not None
                    },
                }
            return proposal
        return {
            "question": "你目前就讀哪一所大學？",
            "question_field": "home_institution",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }


class BrokenLanguageAnalyzer:
    def analyze(self, text: str) -> dict:
        raise LanguageServiceUnavailable("service unreachable")


class BrokenFoundryAgent(FakeFoundryAgent):
    def next_turn(self, history, draft):
        self.seen_histories.append(history)
        self.seen_drafts.append(draft)
        raise FoundryAgentUnavailable("service unreachable")


class RepairUnavailableAgent(FakeFoundryAgent):
    def next_turn(self, history, draft):
        if self.seen_drafts:
            raise FoundryAgentUnavailable("service unreachable")
        return super().next_turn(history, draft)


@pytest.fixture
def advisor_client(tmp_path, monkeypatch):
    store = Store(tmp_path / "advisor.sqlite", tmp_path / "uploads")
    old_store = getattr(app.state, "store", None)
    old_language = getattr(app.state, "advisor_language_analyzer", None)
    old_agent = getattr(app.state, "advisor_foundry_agent", None)
    old_service = getattr(app.state, "advisor_service", None)
    old_turn_limit = getattr(app.state, "advisor_max_turns", None)
    old_tool_limit = getattr(app.state, "advisor_max_tool_calls", None)
    language = FakeLanguageAnalyzer()
    agent = FakeFoundryAgent()
    app.state.store = store
    app.state.advisor_language_analyzer = language
    app.state.advisor_foundry_agent = agent
    app.state.advisor_service = None
    app.state.advisor_max_turns = 20
    app.state.advisor_max_tool_calls = 1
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
            session_id = client.post("/api/sessions").json()["id"]
            yield client, store, session_id, language, agent
    finally:
        app.state.store = old_store
        if old_language is None:
            delattr(app.state, "advisor_language_analyzer")
        else:
            app.state.advisor_language_analyzer = old_language
        if old_agent is None:
            delattr(app.state, "advisor_foundry_agent")
        else:
            app.state.advisor_foundry_agent = old_agent
        if old_service is None:
            if hasattr(app.state, "advisor_service"):
                delattr(app.state, "advisor_service")
        else:
            app.state.advisor_service = old_service
        if old_turn_limit is None:
            delattr(app.state, "advisor_max_turns")
        else:
            app.state.advisor_max_turns = old_turn_limit
        if old_tool_limit is None:
            delattr(app.state, "advisor_max_tool_calls")
        else:
            app.state.advisor_max_tool_calls = old_tool_limit


def _start(client: TestClient, session_id: str) -> dict:
    # Most historical interview tests exercise sessions saved before the
    # structured form rollout; keep that legacy state explicit.
    if app.state.store.get_advisor_state(session_id) is None:
        app.state.store.create_advisor_state(
            session_id,
            AdvisorState(
                intake_mode="legacy",
                pending_question="請介紹你的申請資料。",
                pending_field="introduction",
            ).model_dump(mode="json"),
        )
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert response.status_code == 200
    return response.json()


def test_legacy_introduction_asks_for_departure_calendar_year(advisor_client):
    client, _, session_id, _, _ = advisor_client

    body = _start(client, session_id)

    assert body["question_field"] == "introduction"
    assert "出發" in body["question"] and "西元年份" in body["question"]
    assert "學校" not in body["question"]
    assert "年級" not in body["question"]


def test_agent_may_ask_missing_departure_year_after_major_and_degree(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你預計在哪個西元年份出發交換？",
        "question_field": "departure_year", "complete": False,
        "fact_updates": {"major": "資管系", "degree": "學士"},
        "fact_evidence": {"major": "資管系", "degree": "學士"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我主修資管系，學士班"},
    ).json()

    assert body["service_error"] is None
    assert body["question_field"] == "departure_year"
    assert body["draft"]["facts"]["major"] == "資管系"
    assert body["draft"]["facts"]["degree"] == "學士"


@pytest.mark.parametrize(
    ("field", "question"),
    [
        ("home_institution", "你目前就讀哪所大學？"),
        ("year", "你出發時是幾年級？"),
        ("term", "你預計申請哪個交換學期？"),
    ],
)
def test_general_interview_rejects_unneeded_school_study_year_and_term(
    advisor_client, field, question,
):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="還想補充什麼？", pending_field="additional_info",
        draft={"facts": ProfileFacts(
            major="資管系", degree="學士", departure_year=2027,
        )},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": question, "question_field": field, "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我想去交通方便的城市"},
    ).json()

    assert body["service_error"] is None
    assert body["question_field"] == "additional_info"
    assert agent.seen_drafts[1]["question_repair"]["reason"] == "not_needed_in_intake"


@pytest.mark.parametrize(
    ("field", "old_question"),
    [
        ("introduction", "請介紹學校、科系、學位與出發時年級。"),
        ("home_institution", "你目前就讀哪所大學？"),
        ("year", "你出發時是幾年級？"),
    ],
)
def test_legacy_intake_replaces_obsolete_question_without_changing_facts(
    advisor_client, field, old_question,
):
    client, store, session_id, _, _ = advisor_client
    old = AdvisorState(
        pending_question=old_question, pending_field=field,
        draft={"facts": ProfileFacts(major="資管系", degree="學士", year=4)},
        history=[] if field == "introduction" else [AdvisorTurnHistory(
            question="請介紹你自己。", field="introduction",
            redacted_answer="我主修資管系，學士班",
        )],
    )
    store.create_advisor_state(session_id, old.model_dump(mode="json"))

    body = _start(client, session_id)

    assert body["question_field"] == ("introduction" if field == "introduction" else "departure_year")
    assert "西元年份" in body["question"]
    assert body["draft"]["facts"]["year"] == 4
    assert body["draft"]["facts"]["departure_year"] is None
    assert body["turn_count"] == 0
    assert body["summary_revision"] == 0


def test_legacy_pending_retry_keeps_original_question_and_answer(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(
        pending_question="你出發時是幾年級？", pending_field="year",
        retry_available=True, agent_status="unavailable",
        service_error=AdvisorServiceError(
            code="foundry_agent_unavailable", message="請重試", stage="agent"
        ),
    )
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    store.save_pending_advisor_turn(
        session_id,
        turn={
            "question": state.pending_question, "field": "year",
            "raw_text": "大四", "redacted_text": "大四", "skipped": False,
        },
        state=state.model_dump(mode="json"), expected_turn_count=0,
    )

    body = _start(client, session_id)

    assert body["question_field"] == "year"
    assert body["retry_available"] is True
    assert store.get_pending_advisor_turn(session_id)["raw_text"] == "大四"


def test_legacy_question_refresh_detects_concurrent_state_change(advisor_client, monkeypatch):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(
        pending_question="請介紹學校與出發時年級。", pending_field="introduction",
    )
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    original_save = store.save_advisor_state

    def competing_save(session_id_arg, new_state, **kwargs):
        competing = state.model_copy(update={"pending_question": "另一分頁的新問題"})
        original_save(session_id_arg, competing.model_dump(mode="json"))
        return original_save(session_id_arg, new_state, **kwargs)

    monkeypatch.setattr(store, "save_advisor_state", competing_save)

    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "concurrent_advisor_turn"
    assert store.get_advisor_state(session_id)["pending_question"] == "另一分頁的新問題"


def test_agent_complete_keeps_open_supplement_and_requires_user_confirmation(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {
            "home_institution": "國立中央大學", "major": "資訊工程系",
            "degree": "學士", "year": 3,
        },
        "fact_evidence": {
            "home_institution": "國立中央大學", "major": "資訊工程系",
            "degree": "學士", "year": "交換時大三",
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我就讀國立中央大學資訊工程系學士，預計交換時大三。"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert body["can_continue_interview"] is True
    assert body["summary_revision"] == 1
    assert body["confirmed_at"] is None
    assert body["draft"]["facts"]["year"] == 3


def test_answer_can_add_other_unknown_facts_and_preferences_with_current_evidence(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="還有其他資料想補充嗎？", pending_field="additional_info",
        draft={"facts": ProfileFacts(home_institution="國立中央大學", degree="學士")},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {
            "term": "2027 秋季", "home_institution": "國立臺灣大學",
        },
        "fact_evidence": {
            "term": "2027 秋季", "home_institution": "國立臺灣大學",
        },
        "preference_factors": [{
            "key": "transport", "value": "交通方便", "evidence": "交通方便",
        }],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "GPA 3.8／4.3，預計 2027 秋季交換，想去交通方便的城市，不是國立臺灣大學。"},
    )
    assert response.status_code == 200, response.text
    facts = response.json()["draft"]["facts"]
    assert "grade" not in facts and "grade_scale" not in facts
    assert facts["term"] == "2027 秋季"
    assert facts["home_institution"] == "國立中央大學"
    assert response.json()["draft"]["preference_draft"]["factors"][0]["key"] == "transport"


def test_cross_question_fact_without_matching_evidence_is_not_saved(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="還有其他資料想補充嗎？", pending_field="additional_info",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"term": "2027 秋季"},
        "fact_evidence": {},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我的 GPA 是 3.8，還沒有決定交換學期。"},
    )
    assert response.status_code == 200, response.text
    assert "grade" not in response.json()["draft"]["facts"]
    assert "grade_scale" not in response.json()["draft"]["facts"]
    assert response.json()["draft"]["facts"]["term"] == ""
    assert response.json()["turn_count"] == 1
    assert response.json()["service_error"] is None


def test_negated_fragment_cannot_create_an_applicant_fact(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="還有其他資料想補充嗎？", pending_field="additional_info",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"term": "2027 秋季"},
        "fact_evidence": {"term": "不是 2027 秋季"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我不是 2027 秋季交換，目前還沒有決定。"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["facts"]["term"] == ""
    assert response.json()["service_error"] is None


def _summary_payload(state: dict) -> dict:
    return {
        "expected_revision": state["summary_revision"],
        "expected_turn_count": state["turn_count"],
        "facts": state["draft"]["facts"],
        "preferences": {
            "factors": [
                {**factor, "confirmed": True}
                for factor in state["draft"]["preference_draft"]["factors"]
            ]
        },
    }


def test_facts_patch_merges_only_supplied_fields_and_clears_explicit_values(advisor_client):
    client, _, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    path = f"/api/sessions/{session_id}/advisor/facts"
    saved = client.patch(path, json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {
            "major": "資訊管理學系", "departure_year": 2027,
            "language_tests": [{"exam": "IELTS", "score": 7.0, "sections": {}, "taken_at": "2026-10-01"}],
        },
    })
    assert saved.status_code == 200, saved.text
    first = saved.json()
    assert first["draft"]["facts"]["departure_year"] == 2027
    assert "grade" not in first["draft"]["facts"]
    assert "grade_scale" not in first["draft"]["facts"]
    assert first["draft"]["facts"]["language_tests"][0]["exam"] == "IELTS"
    assert first["summary_revision"] == started["summary_revision"] + 1

    cleared = client.patch(path, json={
        "expected_revision": first["summary_revision"],
        "expected_turn_count": first["turn_count"],
        "changes": {"major": "", "language_tests": []},
    })
    assert cleared.status_code == 200, cleared.text
    facts = cleared.json()["draft"]["facts"]
    assert facts["major"] == ""
    assert facts["language_tests"] == []
    assert "grade" not in facts and "grade_scale" not in facts
    assert facts["departure_year"] == 2027


def test_language_preview_uses_backend_mapping_without_changing_session(advisor_client):
    client, store, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    before = store.get_advisor_state(session_id)
    response = client.post(
        f"/api/sessions/{session_id}/advisor/language-preview",
        json={"exam": "TOEIC", "score": 855, "sections": {}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["level"] == "B2"
    assert response.json()["estimated"] is True
    assert store.get_advisor_state(session_id) == before
    assert started["draft"]["facts"]["language_tests"] == []
    source = client.get("/api/reference/language-comparison.pdf")
    assert source.status_code == 200
    assert source.headers["content-type"] == "application/pdf"


@pytest.mark.parametrize("changes", [
    {"grade": 3.5},
    {"language_tests": [{"exam": "IELTS", "score": 6.3}]},
    {"language_tests": [{"exam": "TOEIC", "score": 1000}]},
    {"language_tests": [{"exam": "TOEIC", "score": 855, "sections": {"Listening": 400}}]},
    {"language_tests": [{"exam": "TOEIC", "score": 855, "sections": {"Listening": 400, "Reading": 400}}]},
    {"language_tests": [{"exam": "TOEFL iBT", "score": 4.2, "score_scale": "1-6"}]},
    {"language_tests": [{"exam": "TOEFL iBT", "score": 4, "score_scale": "1-6", "reported_legacy_total": 121}]},
    {"language_tests": [{"exam": "TOEFL iBT", "score": 4.5, "score_scale": "1-6", "reported_legacy_total": 120}]},
    {"language_tests": [{"exam": "TOEFL iBT", "score": 4.5, "score_scale": "1-6", "taken_at": "2025-10-25"}]},
    {"language_tests": [{"exam": "TOEFL iBT", "score": 90, "score_scale": "0-120", "taken_at": "2026-10-25"}]},
])
def test_facts_patch_rejects_removed_gpa_fields_and_unsupported_scores_atomically(advisor_client, changes):
    client, store, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    response = client.patch(f"/api/sessions/{session_id}/advisor/facts", json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"], "changes": changes,
    })
    assert response.status_code == 422, response.text
    assert store.get_advisor_state(session_id)["summary_revision"] == started["summary_revision"]


def test_new_ibt_score_keeps_reported_old_total_separate(advisor_client):
    client, _, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    response = client.patch(f"/api/sessions/{session_id}/advisor/facts", json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {"language_tests": [{
            "exam": "TOEFL iBT", "score": 4.5, "score_scale": "1-6",
            "reported_legacy_total": 90,
        }]},
    })
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["facts"]["language_tests"][0]["reported_legacy_total"] == 90


def test_section_only_exam_saves_without_inventing_total(advisor_client):
    client, _, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    response = client.patch(f"/api/sessions/{session_id}/advisor/facts", json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {"language_tests": [{
            "exam": "TOEIC Speaking and Writing",
            "sections": {"Speaking": 160, "Writing": 160},
        }]},
    })
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["facts"]["language_tests"][0]["score"] is None


@pytest.mark.parametrize("changes", [
    {"grade": 3.8},
    {"language_tests": [{"exam": "IELTS"}]},
    {"language_tests": [{"exam": "IELTS", "score": -1}]},
    {"language_tests": [{"exam": "IELTS", "score": 7, "taken_at": "yesterday"}]},
])
def test_facts_patch_rejects_removed_gpa_fields_and_partial_test_without_mutation(advisor_client, changes):
    client, store, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    response = client.patch(f"/api/sessions/{session_id}/advisor/facts", json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": changes,
    })
    assert response.status_code == 422, response.text
    persisted = store.get_advisor_state(session_id)
    assert persisted["summary_revision"] == started["summary_revision"]
    assert persisted["draft"]["facts"] == started["draft"]["facts"]


def test_facts_patch_conflicts_with_concurrent_turn_or_research(advisor_client):
    client, store, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    path = f"/api/sessions/{session_id}/advisor/facts"
    saved = client.patch(path, json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {"degree": "學士"},
    })
    assert saved.status_code == 200, saved.text
    stale = client.patch(path, json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {"degree": "碩士"},
    })
    assert stale.status_code == 409
    assert store.get_advisor_state(session_id)["draft"]["facts"]["degree"] == "學士"

    confirmed = client.put(f"/api/sessions/{session_id}/advisor/summary", json=_summary_payload(saved.json()))
    assert confirmed.status_code == 200, confirmed.text
    state = store.get_advisor_state(session_id)
    state["phase"] = "ready"
    state["research_status"] = "complete"
    state["research_revision"] = state["summary_revision"]
    store.save_advisor_state(session_id, state)
    revised = client.patch(path, json={
        "expected_revision": state["summary_revision"],
        "expected_turn_count": state["turn_count"],
        "changes": {"degree": "碩士"},
    })
    assert revised.status_code == 200, revised.text
    assert revised.json()["research_status"] == "stale"
    assert revised.json()["pending_confirmation"] is True


def test_summary_confirm_rejects_unseen_turn_with_same_revision(advisor_client):
    client, _, session_id, _, agent = advisor_client
    started = _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    answered = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "還沒決定"}
    )
    assert answered.status_code == 200, answered.text
    assert answered.json()["summary_revision"] == started["summary_revision"]
    assert answered.json()["turn_count"] == started["turn_count"] + 1

    stale = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=_summary_payload(started)
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_summary_revision"


def test_new_intake_asks_only_ranking_preferences_and_ignores_fact_proposals(advisor_client):
    client, _, session_id, _, agent = advisor_client
    opened = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert opened.status_code == 200, opened.text
    assert opened.json()["intake_mode"] == "structured_preferences"
    assert opened.json()["question_field"] == "preferences"
    assert "GPA" not in opened.json()["question"]
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"major": "資管系"},
        "preference_factors": [{"key": "destination", "value": "日本", "evidence": "日本"}],
        "unresolved": [], "tool_call_count": 1,
    })
    saved = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "想去日本，GPA 4.0"}
    )
    assert saved.status_code == 200, saved.text
    assert "grade" not in saved.json()["draft"]["facts"]
    assert saved.json()["draft"]["facts"]["major"] == ""
    assert saved.json()["draft"]["preference_draft"]["factors"][0]["value"] == "日本"


def test_structured_intake_repaired_proposal_with_repeated_question_keeps_preference(advisor_client):
    client, store, session_id, _, agent = advisor_client
    opened = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    agent.proposals.extend([
        "invalid proposal",
        {
            "question": opened["question"], "question_field": "preferences",
            "complete": False, "fact_updates": {},
            "preference_factors": [{"key": "destination", "value": "日本", "evidence": "日本"}],
            "unresolved": [], "tool_call_count": 1,
        },
    ])

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "想去日本"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service_error"] is None
    assert body["retry_available"] is False
    assert body["turn_count"] == opened["turn_count"] + 1
    assert body["question_field"] == "additional_info"
    assert [(item["key"], item["value"]) for item in body["draft"]["preference_draft"]["factors"]] == [
        ("destination", "日本")
    ]
    assert store.get_pending_advisor_turn(session_id) is None


def test_preference_category_replace_and_explicit_remove_keep_other_categories(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(
        phase="intake", pending_question="你選校在意什麼？", pending_field="preferences",
        draft={"preference_draft": {"factors": [
            {"key": "destination", "value": "德國", "evidence": "德國"},
            {"key": "budget", "value": "每月 EUR 1000", "evidence": "每月 EUR 1000"},
        ]}},
    ).model_dump(mode="json")
    state["intake_mode"] = "structured_preferences"
    store.create_advisor_state(session_id, state)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {},
        "preference_factors": [{"key": "destination", "value": "日本", "evidence": "日本"}],
        "remove_preference_keys": ["budget"],
        "unresolved": [], "tool_call_count": 1,
    })
    changed = client.post(f"/api/sessions/{session_id}/advisor/turns", json={
        "answer": "想改成日本", "revise_field": "preferences",
        "revise_preference_key": "destination",
    })
    assert changed.status_code == 200, changed.text
    factors = changed.json()["draft"]["preference_draft"]["factors"]
    assert {(item["key"], item["value"]) for item in factors} == {
        ("destination", "日本"), ("budget", "每月 EUR 1000")
    }
    removed = client.request("DELETE", f"/api/sessions/{session_id}/advisor/preferences/destination", json={
        "expected_revision": changed.json()["summary_revision"],
        "expected_turn_count": changed.json()["turn_count"],
    })
    assert removed.status_code == 200, removed.text
    assert [item["key"] for item in removed.json()["draft"]["preference_draft"]["factors"]] == ["budget"]


def test_legacy_retry_and_revision_finish_before_mode_switch(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(
        phase="intake", pending_question="你預計出發時幾年級？", pending_field="year",
        retry_available=True, agent_status="unavailable",
        service_error=AdvisorServiceError(code="foundry_agent_unavailable", message="請重試"),
    ).model_dump(mode="json")
    state.pop("intake_mode", None)
    store.create_advisor_state(session_id, state)
    store.save_pending_advisor_turn(session_id, {
        "question": state["pending_question"], "field": "year", "raw_text": "大四",
        "redacted_text": "大四", "skipped": False, "revise_field": None,
    }, state, expected_turn_count=0, expected_state=state)

    loaded = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["question_field"] == "year"
    assert loaded.json()["retry_available"] is True
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"year": 4}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })
    retried = client.post(f"/api/sessions/{session_id}/advisor/turns", json={"retry": True})
    assert retried.status_code == 200, retried.text
    assert retried.json()["draft"]["facts"]["year"] == 4
    switched = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert switched.status_code == 200, switched.text
    assert switched.json()["intake_mode"] == "structured_preferences"
    assert switched.json()["draft"]["facts"]["year"] == 4


def test_failed_turn_may_be_retried_or_explicitly_abandoned(advisor_client):
    client, store, session_id, _, agent = advisor_client
    opened = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    agent.proposals.extend(["invalid proposal", "still invalid"])
    failed = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "想去日本"}
    )
    assert failed.status_code == 200
    assert failed.json()["retry_available"] is True
    assert store.get_pending_advisor_turn(session_id)["raw_text"] == "想去日本"
    abandoned = client.post(f"/api/sessions/{session_id}/advisor/turns/abandon", json={
        "expected_revision": opened["summary_revision"],
        "expected_turn_count": opened["turn_count"],
    })
    assert abandoned.status_code == 200, abandoned.text
    assert abandoned.json()["retry_available"] is False
    assert store.get_pending_advisor_turn(session_id) is None
    assert abandoned.json()["draft"]["preference_draft"]["factors"] == []


def test_intake_can_confirm_unknown_facts_and_clears_pending_question(advisor_client):
    client, _, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    confirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary",
        json=_summary_payload(started),
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["phase"] == "review"
    assert body["question"] is None
    assert body["confirmed_revision"] == body["summary_revision"]
    assert body["pending_confirmation"] is False
    assert "grade" not in body["confirmed_facts"]
    assert "grade_scale" not in body["confirmed_facts"]


def test_saved_toeic_score_has_derived_language_reference_in_advisor_response(advisor_client):
    client, _, session_id, _, _ = advisor_client
    started = _start(client, session_id)
    patched = client.patch(f"/api/sessions/{session_id}/advisor/facts", json={
        "expected_revision": started["summary_revision"],
        "expected_turn_count": started["turn_count"],
        "changes": {"language_tests": [{"exam": "TOEIC", "score": 855}]},
    })
    assert patched.status_code == 200, patched.text
    reference = patched.json()["language_references"][0]
    assert reference["language"] == "English"
    assert reference["level"] == "B2"
    assert reference["estimated"] is True
    assert patched.json()["draft"]["facts"]["language_levels"] == []


def test_structured_summary_requires_a_language_exam(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="你選校時在意哪些條件？", pending_field="preferences",
    ).model_dump(mode="json"))
    started = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    response = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=_summary_payload(started)
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "language_test_required"


def test_ready_session_can_reopen_and_reconfirm_without_research_change(advisor_client):
    client, store, session_id, _, _ = advisor_client
    facts = ProfileFacts(home_institution="國立中央大學")
    store.create_advisor_state(session_id, AdvisorState(
        phase="ready", draft={"facts": facts}, confirmed_facts=facts,
        confirmed_preferences=ConfirmedPreference(), confirmed_at="2026-11-16T00:00:00Z",
        summary_revision=2, confirmed_revision=2, research_revision=2,
        research_status="complete",
    ).model_dump(mode="json"))
    reopened = client.post(f"/api/sessions/{session_id}/advisor/continue")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["phase"] == "intake"
    assert reopened.json()["question_field"] == "additional_info"
    assert reopened.json()["pending_confirmation"] is True
    assert reopened.json()["research_status"] == "complete"

    reconfirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary",
        json=_summary_payload(reopened.json()),
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["phase"] == "ready"
    assert reconfirmed.json()["research_status"] == "complete"
    assert store.get_advisor_state(session_id)["research_revision"] == 2


def test_legacy_review_can_reopen_with_a_free_form_question(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="review", pending_confirmation=True, summary_revision=3,
    ).model_dump(mode="json"))
    reopened = client.post(f"/api/sessions/{session_id}/advisor/continue")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["phase"] == "intake"
    assert reopened.json()["question_field"] == "additional_info"
    assert reopened.json()["summary_revision"] == 3


def test_continue_is_blocked_while_research_is_running(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="research", research_status="running", confirmed_at="2026-11-16T00:00:00Z",
    ).model_dump(mode="json"))
    response = client.post(f"/api/sessions/{session_id}/advisor/continue")
    assert response.status_code == 409


def test_slow_agent_turn_cannot_replace_confirmation_with_same_revision(advisor_client):
    client, store, session_id, _, agent = advisor_client
    started = _start(client, session_id)
    entered = Event()
    release = Event()

    def slow_turn(history, draft):
        entered.set()
        assert release.wait(timeout=5)
        return {
            "question": None, "question_field": None, "complete": True,
            "fact_updates": {}, "fact_evidence": {}, "preference_factors": [],
            "unresolved": [], "tool_call_count": 1,
        }

    agent.next_turn = slow_turn
    with ThreadPoolExecutor(max_workers=1) as workers:
        turn_future = workers.submit(
            client.post, f"/api/sessions/{session_id}/advisor/turns",
            json={"answer": "稍後再補充"},
        )
        assert entered.wait(timeout=5)
        confirmed = client.put(
            f"/api/sessions/{session_id}/advisor/summary",
            json=_summary_payload(started),
        )
        release.set()
        late_turn = turn_future.result(timeout=5)

    assert confirmed.status_code == 200, confirmed.text
    assert late_turn.status_code == 409
    assert store.get_advisor_state(session_id)["phase"] == "review"
    assert store.get_advisor_turns(session_id) == []


def test_supplement_after_research_requires_reconfirmation_and_research_refresh(advisor_client):
    client, store, session_id, _, agent = advisor_client
    facts = ProfileFacts(home_institution="國立中央大學")
    store.create_advisor_state(session_id, AdvisorState(
        phase="ready", draft={"facts": facts}, confirmed_facts=facts,
        confirmed_preferences=ConfirmedPreference(), confirmed_at="2026-11-16T00:00:00Z",
        summary_revision=2, confirmed_revision=2, research_revision=2,
        research_status="complete",
    ).model_dump(mode="json"))
    assert client.post(f"/api/sessions/{session_id}/advisor/continue").status_code == 200
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"language_tests": [{"exam": "IELTS", "score": 7.0}]},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    answer = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "IELTS 7.0"},
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["draft"]["facts"]["language_tests"][0]["score"] == 7.0
    assert "grade" not in body["draft"]["facts"]
    assert body["summary_revision"] == 3
    assert body["confirmed_revision"] == 2
    assert body["pending_confirmation"] is True
    assert body["research_status"] == "stale"
    confirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=_summary_payload(body)
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["phase"] == "review"
    assert confirmed.json()["research_status"] == "stale"


def test_failed_supplement_cannot_be_confirmed_while_retry_is_pending(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="還想補充什麼？", pending_field="additional_info",
    ).model_dump(mode="json"))
    started = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    app.state.advisor_service.language_analyzer = BrokenLanguageAnalyzer()
    failed = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "GPA 3.8"}
    )
    assert failed.status_code == 200
    assert failed.json()["retry_available"] is True
    confirm = client.put(
        f"/api/sessions/{session_id}/advisor/summary",
        json=_summary_payload(started),
    )
    assert confirm.status_code == 409
    assert store.get_pending_advisor_turn(session_id)["field"] == "additional_info"
    app.state.advisor_service.language_analyzer = FakeLanguageAnalyzer()
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    retried = client.post(f"/api/sessions/{session_id}/advisor/turns", json={"retry": True})
    assert retried.status_code == 200, retried.text
    assert retried.json()["retry_available"] is False
    assert "grade" not in retried.json()["draft"]["facts"]
    assert store.get_pending_advisor_turn(session_id) is None


def test_review_at_turn_limit_cannot_call_agent_again(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="review", turn_count=20, pending_confirmation=True,
    ).model_dump(mode="json"))
    state = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    assert state["can_continue_interview"] is False
    assert client.post(f"/api/sessions/{session_id}/advisor/continue").status_code == 409
    assert agent.seen_histories == []


def test_history_recovery_keeps_intake_open_after_core_facts_are_found(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="intake", pending_question="你的主修科系是什麼？", pending_field="major",
        draft={"facts": ProfileFacts(home_institution="國立中央大學", degree="學士", year=3)},
        history=[AdvisorTurnHistory(
            question="請自我介紹", redacted_answer="我就讀國立中央大學資訊工程系學士，預計交換時大三",
            field="introduction",
        )], turn_count=1,
    ).model_dump(mode="json"))
    loaded = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["phase"] == "intake"
    assert loaded.json()["question_field"] == "departure_year"
    assert loaded.json()["draft"]["facts"]["major"] == "資訊工程系"
    assert loaded.json()["summary_revision"] == 1


def test_history_recovery_invalidates_an_older_research_job(advisor_client):
    client, store, session_id, _, _ = advisor_client
    facts = ProfileFacts(home_institution="國立中央大學", degree="學士", year=3)
    store.create_advisor_state(session_id, AdvisorState(
        phase="intake", pending_question="你的主修科系是什麼？", pending_field="major",
        draft={"facts": facts}, confirmed_facts=facts,
        confirmed_preferences=ConfirmedPreference(), confirmed_at="2026-11-16T00:00:00Z",
        summary_revision=2, confirmed_revision=2, research_status="complete",
        research_revision=2,
        history=[AdvisorTurnHistory(
            question="請自我介紹", redacted_answer="我就讀國立中央大學資訊工程系學士，預計交換時大三",
            field="introduction",
        )], turn_count=1,
    ).model_dump(mode="json"))
    job = store.create_research_job(session_id, {
        "summary_revision": 2, "status": "awaiting_approval", "phase": "research",
    })
    loaded = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["summary_revision"] == 3
    assert loaded.json()["pending_confirmation"] is True
    assert loaded.json()["research_status"] == "stale"
    assert store.get_research_job(session_id, job["job_id"])["status"] == "stale"


def test_prior_major_recovered_during_answer_advances_draft_revision(advisor_client):
    client, store, session_id, _, agent = advisor_client
    previous = AdvisorTurnHistory(question="你的科系是什麼？", redacted_answer="資管系", field="major")
    saved = AdvisorState(
        phase="intake", pending_question="你的學位是什麼？", pending_field="degree",
        history=[previous], turn_count=1,
    ).model_dump(mode="json")
    store.create_advisor_state(session_id, saved)
    store.save_advisor_turn(session_id, {
        "question": previous.question, "field": "major", "redacted_text": "資管系",
    }, saved, expected_turn_count=0)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "fact_evidence": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "還沒決定"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["facts"]["major"] == "資管系"
    assert response.json()["summary_revision"] == 1


def test_open_supplement_cannot_be_skipped(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="intake", pending_question="還想補充什麼？", pending_field="additional_info",
    ).model_dump(mode="json"))
    skipped = client.post(f"/api/sessions/{session_id}/advisor/turns", json={"skip": True})
    assert skipped.status_code == 409
    assert store.get_advisor_turns(session_id) == []


def test_advisor_turn_starts_with_exactly_one_question(advisor_client):
    client, _, session_id, _, _ = advisor_client

    body = _start(client, session_id)

    assert body["phase"] == "intake"
    assert body["question"]
    assert body["question"].count("？") + body["question"].count("?") == 1
    assert body["draft"]["facts"]["home_institution"] == ""


def test_legacy_session_opens_with_free_introduction(advisor_client):
    client, _, session_id, _, _ = advisor_client

    body = _start(client, session_id)

    assert body["question_field"] == "introduction"
    assert "介紹" in body["question"]
    assert all(word in body["question"] for word in ("科系", "學位", "西元年份"))
    assert "學校" not in body["question"]
    assert "年級" not in body["question"]
    assert "姓名" in body["question"]
    assert body["turn_count"] == 0
    assert body["draft"]["facts"] == ProfileFacts().model_dump(mode="json")


def test_agent_receives_missing_and_skipped_core_fields(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你是讀學士班、碩士班，還是博士班？",
        "question_field": "degree", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學資訊管理系。"},
    ).json()

    assert first["question_field"] == "degree"
    assert agent.seen_drafts[0]["known_fact_fields"] == []
    assert agent.seen_drafts[0]["missing_core_fields"] == [
        "major", "degree", "departure_year",
    ]
    assert agent.seen_drafts[0]["skipped_fields"] == []
    agent.proposals.append({
        "question": "你預計哪一年出發交換？",
        "question_field": "departure_year", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": ["degree"],
        "tool_call_count": 1,
    })

    skipped = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    ).json()

    assert skipped["question_field"] == "departure_year"
    assert agent.seen_drafts[1]["known_fact_fields"] == ["home_institution", "major"]
    assert agent.seen_drafts[1]["missing_core_fields"] == ["departure_year"]
    assert agent.seen_drafts[1]["skipped_fields"] == ["degree"]


def test_introduction_extracts_multiple_facts_and_asks_for_missing_degree(advisor_client, caplog):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "還有其他想補充的資料嗎？", "question_field": "additional_info", "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系", "year": 3,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你提到資訊管理系；目前讀的是學士、碩士，還是博士？",
        "question_field": "degree", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學資訊管理系，預計交換出發時大三。"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["major"] == "資訊管理系"
    assert body["draft"]["facts"]["year"] == 3
    assert body["draft"]["facts"]["degree"] == ""
    assert body["question_field"] == "degree"
    assert body["question"] == "你提到資訊管理系；目前讀的是學士、碩士，還是博士？"
    assert agent.seen_drafts[1]["question_repair"]["reason"] == "core_field_missing"
    assert agent.seen_drafts[1]["question_repair"]["allowed_question_fields"] == [
        "degree", "departure_year",
    ]
    assert agent.seen_drafts[1]["question_repair"]["max_question_marks"] == 1
    assert agent.seen_drafts[1]["missing_core_fields"] == ["degree", "departure_year"]
    assert "stage=question_validation reason=core_field_missing" in caplog.text
    assert "我在中央大學資訊管理系" not in caplog.text
    assert body["history"][0]["field"] == "introduction"


def test_introduction_keeps_explicit_facts_when_agent_omits_updates(advisor_client, caplog):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "請問你目前就讀的學校名稱是？",
        "question_field": "home_institution", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你目前讀的是學士、碩士，還是博士？",
        "question_field": "degree", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "就讀中央大學 資管系 大三 希望在大四下(2028春季)交換 希望生活費不要太高"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["major"] == "資管系"
    assert body["draft"]["facts"]["year"] == 4
    assert body["draft"]["facts"]["degree"] == ""
    assert body["question_field"] == "degree"
    assert body["turn_count"] == 1
    assert "reason=agent_omitted_or_misread_fact" in caplog.text
    assert "希望生活費不要太高" not in caplog.text


def test_year_answer_is_saved_even_when_agent_omits_update(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你預計交換出發時是幾年級？", pending_field="year",
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理系", degree="學士",
        )},
        history=[AdvisorTurnHistory(
            question="請介紹你自己。", field="introduction",
            redacted_answer="我讀中央大學資訊管理系學士班，目前大三。",
        )],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "大四"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["year"] == 4
    assert body["question_field"] == "additional_info"
    assert body["phase"] == "intake"


def test_general_intake_rejects_grade_question_even_after_repair(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="請問你出發時是大學幾年級？", pending_field="year",
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理系", degree="學士",
        )},
        history=[AdvisorTurnHistory(
            question="請介紹你自己。", field="introduction",
            redacted_answer="我在中央大學資訊管理系讀學士班。",
        )],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "請問你預計交換出發的學年是哪一年？",
        "question_field": "year", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "請問交換出發時是大學幾年級？",
        "question_field": "year", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "還不確定"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["year"] is None
    assert body["question_field"] == "additional_info"
    assert body["question"] != "請問交換出發時是大學幾年級？"


def test_calendar_year_does_not_fill_departure_grade(advisor_client, caplog):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="請問交換出發時是幾年級？", pending_field="year",
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理系", degree="學士",
        )},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "請問那時是大學幾年級？", "question_field": "year",
        "complete": False, "fact_updates": {"year": 2028},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "2028"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["year"] is None
    assert body["draft"]["facts"]["departure_year"] is None
    assert body["question_field"] == "additional_info"
    assert "reason=no_departure_grade_evidence" in caplog.text
    assert "2028" not in caplog.text


def test_introduction_does_not_treat_desired_host_as_home_school(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前就讀哪一所大學？", "question_field": "home_institution",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "希望在東京大學交換，還沒說目前就讀的學校。"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == ""
    assert body["question_field"] == "additional_info"


def test_refresh_recovers_previous_departure_grade_without_reasking(advisor_client):
    client, store, session_id, _, _ = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="請問你預計交換出發時的年級是幾年級？",
        pending_field="year", turn_count=7, unresolved=["year"],
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理學系", degree="學士",
        )},
        history=[
            AdvisorTurnHistory(
                question="請介紹你自己。", field="introduction",
                redacted_answer="就讀中央大學 資管系 大三 希望在大四下(2028春季)交換",
            ),
            AdvisorTurnHistory(
                question="你出發時是幾年級？", field="year",
                redacted_answer="大四",
            ),
        ],
    ).model_dump(mode="json"))

    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()

    assert body["draft"]["facts"]["year"] == 4
    assert body["draft"]["facts"]["departure_year"] == 2028
    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert "year" not in body["unresolved"]
    assert store.get_advisor_state(session_id)["draft"]["facts"]["year"] == 4


def test_degree_answer_that_repeats_major_keeps_contextual_agent_follow_up(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前讀的是哪一種學位？", "question_field": "degree",
        "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系", "year": 4,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學讀資管系，預計大四出發。"},
    )
    agent.proposals.append({
        "question": "資管系是科系；你目前讀的是學士班、碩士班，還是博士班？",
        "question_field": "degree", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": ["degree"],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "資管系"},
    ).json()

    assert body["service_error"] is None
    assert body["question_field"] == "degree"
    assert body["question"] == "資管系是科系；你目前讀的是學士班、碩士班，還是博士班？"
    assert len(agent.seen_drafts) == 2


def test_agent_rephrases_exactly_repeated_question_after_unhelpful_answer(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前讀的是哪種學位？", "question_field": "degree",
        "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系", "year": 4,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "中央大學資管系，預計大四出發。"},
    )
    agent.proposals.append({
        "question": "你目前讀的是哪種學位？", "question_field": "degree",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": ["degree"], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "資管系是科系；請問你讀學士班、碩士班還是博士班？",
        "question_field": "degree", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "資管系"}
    ).json()

    assert body["service_error"] is None
    assert body["question"] == "資管系是科系；請問你讀學士班、碩士班還是博士班？"
    assert agent.seen_drafts[2]["question_repair"]["reason"] == "repeated_question"


def test_invalid_question_repair_keeps_valid_answer_and_opens_supplement(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你預計出發時是幾年級？", pending_field="year",
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理系", degree="學士",
        )},
        history=[AdvisorTurnHistory(
            question="請介紹你自己。", field="introduction",
            redacted_answer="就讀中央大學資訊管理系，學士班。",
        )],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "你預計出發時是幾年級？", "question_field": "year",
        "complete": False, "fact_updates": {"year": 4},
        "fact_evidence": {"year": "大四"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "出發時的年級是大學幾年級？", "question_field": "year",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "大四"}
    ).json()

    assert body["service_error"] is None
    assert body["retry_available"] is False
    assert body["draft"]["facts"]["year"] == 4
    assert body["question_field"] == "additional_info"
    assert body["turn_count"] == 1
    assert store.get_pending_advisor_turn(session_id) is None


def test_question_repair_ignores_its_fact_updates(advisor_client, caplog):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你預計在哪個年級出發？", "question_field": "year", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你目前讀的是哪種學位？", "question_field": "degree",
        "complete": False, "fact_updates": {"degree": "學士"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我讀中央大學資訊管理系"},
    ).json()

    assert body["service_error"] is None
    assert body["retry_available"] is False
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["major"] == "資訊管理系"
    assert body["draft"]["facts"]["degree"] == ""
    assert body["question_field"] == "degree"
    assert "reason=extra_data_ignored fields=['fact_updates']" in caplog.text
    assert "我讀中央大學資訊管理系" not in caplog.text


def test_retry_degree_answer_advances_when_question_repair_echoes_data(advisor_client, caplog):
    client, store, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前讀的是學士、碩士還是博士學位？",
        "question_field": "degree", "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資管系", "year": 4,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "就讀中央大學資管系，大三，預計大四下交換。"},
    ).json()
    assert first["question_field"] == "degree"
    failed_state = AdvisorState.model_validate(store.get_advisor_state(session_id))
    failed_state.retry_available = True
    failed_state.agent_status = "unavailable"
    failed_state.service_error = AdvisorServiceError(
        code="invalid_advisor_proposal", message="請重試上次回答。",
        stage="question_repair", reason="repair_changed_data",
    )
    store.save_pending_advisor_turn(
        session_id,
        turn={
            "question": first["question"], "field": "degree",
            "raw_text": "學士", "redacted_text": "學士", "skipped": False,
        },
        state=failed_state.model_dump(mode="json"), expected_turn_count=1,
    )
    agent.proposals.append({
        "question": first["question"], "question_field": "degree",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": ["degree"], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"degree": "學士", "home_institution": "錯誤大學"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"retry": True}
    ).json()

    assert body["service_error"] is None
    assert body["retry_available"] is False
    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["major"] == "資管系"
    assert body["draft"]["facts"]["year"] == 4
    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["turn_count"] == 2
    assert store.get_pending_advisor_turn(session_id) is None
    assert "stage=question_validation reason=repeated_question" in caplog.text
    assert "reason=extra_data_ignored fields=['fact_updates']" in caplog.text
    assert "錯誤大學" not in caplog.text


def test_question_repair_service_failure_is_reported_as_foundry_unavailable(advisor_client):
    client, _, session_id, _, _ = advisor_client
    agent = RepairUnavailableAgent()
    client.app.state.advisor_foundry_agent = agent
    client.app.state.advisor_service = None
    _start(client, session_id)
    agent.proposals.append({
        "question": "你預計在哪個年級出發？", "question_field": "year", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我讀中央大學資訊管理系"},
    ).json()

    assert body["service_error"]["code"] == "foundry_agent_unavailable"
    assert body["retry_available"] is True


def test_invalid_incomplete_agent_proposal_is_regenerated_once(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": False,
        "fact_updates": {"home_institution": "中央大學"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你目前讀的是學士、碩士，還是博士？",
        "question_field": "degree", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系", "year": 4},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678。我在中央大學資訊管理系，預計大四出發。"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["major"] == "資訊管理系"
    assert body["draft"]["facts"]["year"] == 4
    assert body["question_field"] == "degree"
    assert len(agent.seen_drafts) == 2
    assert agent.seen_drafts[1]["proposal_repair"]["reason"] == "incomplete_without_question"
    assert "Ray Lee" not in str(agent.seen_histories)
    assert "0912345678" not in str(agent.seen_histories)
    assert "Ray Lee" not in str(agent.seen_drafts)
    assert "0912345678" not in str(agent.seen_drafts)


def test_invalid_proposal_regeneration_exhaustion_keeps_answer_retriable(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    malformed = {
        "question": None, "question_field": None, "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    }
    agent.proposals.extend([malformed, malformed])

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學讀書。"},
    ).json()

    assert body["service_error"]["code"] == "invalid_advisor_proposal"
    assert body["retry_available"] is True
    assert body["draft"]["facts"]["home_institution"] == ""
    assert len(agent.seen_drafts) == 2


def test_proposal_regeneration_does_not_allow_a_third_question_repair(advisor_client, caplog):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "還有其他想補充的資料嗎？", "question_field": "additional_info",
        "complete": False,
        "fact_updates": {"home_institution": "中央大學"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學讀書。"},
    ).json()

    assert body["service_error"]["code"] == "invalid_advisor_proposal"
    assert body["service_error"]["stage"] == "question_validation"
    assert body["service_error"]["reason"] == "core_field_missing"
    assert body["retry_available"] is True
    assert body["draft"]["facts"]["home_institution"] == ""
    assert len(agent.seen_drafts) == 2
    assert "stage=question_validation reason=core_field_missing" in caplog.text
    assert "我在中央大學讀書" not in caplog.text


def test_invalid_preference_evidence_is_dropped_without_losing_valid_facts(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    base = {
        "question": "你目前讀的是學士、碩士，還是博士？",
        "question_field": "degree", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系", "year": 4},
        "unresolved": [], "tool_call_count": 1,
    }
    agent.proposals.append({
        **base,
        "preference_factors": [{
            "key": "budget", "value": "低生活費", "evidence": "附近國家",
        }],
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我在中央大學資訊管理系，預計大四出發，希望生活費不要太貴。"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["preference_draft"]["factors"] == []
    assert len(agent.seen_drafts) == 1


@pytest.mark.parametrize(
    ("next_question", "next_field", "expected_phase", "expected_field"),
    [
        ("你預計哪一年出發交換？", "departure_year", "intake", "departure_year"),
        (None, "degree", "intake", "additional_info"),
    ],
)
def test_degree_answer_survives_stale_preference_from_previous_turn(
    advisor_client, next_question, next_field, expected_phase, expected_field,
):
    client, store, session_id, _, agent = advisor_client
    degree_question = "請問你目前就讀的學位是什麼？"
    store.create_advisor_state(session_id, AdvisorState(
        phase="intake", pending_question=degree_question, pending_field="degree",
        turn_count=1,
        history=[AdvisorTurnHistory(
            question="可以介紹一下你自己嗎？", field="introduction",
            redacted_answer="中央大學資訊管理系，目前大三，想在大四交換，生活費不要太貴。",
            next_question=degree_question,
        )],
        draft={"facts": ProfileFacts(
            home_institution="中央大學", major="資訊管理系", year=4,
        )},
    ).model_dump(mode="json"))
    store.save_advisor_turn(
        session_id,
        turn={
            "question": "可以介紹一下你自己嗎？", "field": "introduction",
            "raw_text": "中央大學資訊管理系，目前大三，想在大四交換，生活費不要太貴。",
            "redacted_text": "中央大學資訊管理系，目前大三，想在大四交換，生活費不要太貴。",
            "next_question": degree_question,
        },
        state=store.get_advisor_state(session_id),
        expected_turn_count=0,
    )
    agent.proposals.append({
        "question": next_question, "question_field": next_field,
        "complete": True, "fact_updates": {"degree": "學士"},
        "preference_factors": [{
            "key": "budget", "value": "低生活費", "evidence": "生活費不要太貴",
        }],
        "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "學士"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service_error"] is None
    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["draft"]["preference_draft"]["factors"] == []
    assert body["phase"] == expected_phase
    assert body["question_field"] == expected_field
    assert len(agent.seen_drafts) == 1


def test_complete_introduction_keeps_agent_question_after_four_facts(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "還有其他想補充的資料嗎？", "question_field": "additional_info", "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系",
            "degree": "學士", "year": 3,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我讀中央大學資訊管理系學士班，預計 2027 年出發，出發時大三。"},
    ).json()

    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["question_field"] == "additional_info"
    assert body["phase"] == "intake"


def test_introduction_does_not_reask_voluntarily_supplied_nationality(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你的國籍是什麼？", "question_field": "nationality", "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系",
            "degree": "學士", "year": 3, "nationality": "台灣",
        },
        "preference_factors": [], "unresolved": ["nationality"], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是台灣人，讀中央大學資訊管理系學士班，預計出發時大三。"},
    ).json()

    assert body["draft"]["facts"]["nationality"] == "台灣"
    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert "nationality" not in body["unresolved"]


def test_intro_complete_proposal_at_turn_limit_shows_review_not_locked_question(advisor_client):
    client, _, session_id, _, agent = advisor_client
    client.app.state.advisor_max_turns = 1
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "目前先不提供資料"},
    ).json()

    assert body["phase"] == "review"
    assert body["question"] is None
    assert body["question_field"] is None
    assert "departure_year" in body["unresolved"]
    assert "home_institution" not in body["unresolved"]


def test_agent_can_stop_specific_questions_with_unknown_core_facts(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "目前還不知道學校和科系"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service_error"] is None
    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert "departure_year" in body["unresolved"]
    assert "home_institution" not in body["unresolved"]
    assert "additional_info" not in body["unresolved"]


def test_research_in_progress_rejects_field_revision(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="research", research_status="running", confirmed_at="2026-11-16T00:00:00Z",
        confirmed_facts=ProfileFacts(home_institution="中央大學"),
        confirmed_preferences=ConfirmedPreference(), confirmed_revision=1,
        summary_revision=1,
    ).model_dump(mode="json"))

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "資訊管理系", "revise_field": "major"},
    )

    assert response.status_code == 409
    assert store.get_advisor_state(session_id)["phase"] == "research"
    assert agent.seen_histories == []


def test_intro_facts_survive_agent_question_with_two_parts(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你還有其他資料想補充嗎？喜歡去哪個國家？", "question_field": "additional_info",
        "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系",
            "degree": "學士", "year": 3,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "還有其他資料想補充嗎？", "question_field": "additional_info",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我讀中央大學資訊管理系學士班，預計 2027 年出發，出發時大三。"},
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["question_field"] == "additional_info"
    assert body["question"].count("？") + body["question"].count("?") == 1


def test_skipping_introduction_keeps_school_unknown_and_allows_supplement(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    ).json()

    assert body["phase"] == "intake"
    assert body["question_field"] == "additional_info"
    assert "departure_year" in body["unresolved"]
    assert "home_institution" not in body["unresolved"]
    assert "introduction" not in body["unresolved"]
    assert body["history"][0]["skipped"] is True


def test_skipped_core_field_stays_unknown_without_repeating(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前就讀的學位是什麼？", "question_field": "degree",
        "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系", "year": 3,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "中央大學資訊管理系，預計出發時大三"},
    ).json()
    assert first["question_field"] == "degree"
    agent.proposals.append({
        "question": "你目前就讀的學位是什麼？", "question_field": "degree",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    skipped = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    ).json()

    assert skipped["phase"] == "intake"
    assert skipped["question_field"] == "additional_info"
    assert "degree" in skipped["unresolved"]


def test_plain_degree_answer_is_saved_when_agent_omits_update(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前就讀的學位類別是什麼？", "question_field": "degree",
        "complete": False,
        "fact_updates": {
            "home_institution": "中央大學", "major": "資訊管理系", "year": 3,
        },
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "中央大學資訊管理系，預計出發時大三"},
    ).json()
    assert first["question_field"] == "degree"
    agent.proposals.append({
        "question": "你目前就讀的學位類別是什麼？", "question_field": "degree",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": ["degree"], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    second = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "學士"}
    ).json()

    assert second["service_error"] is None
    assert second["draft"]["facts"]["degree"] == "學士"
    assert second["question_field"] != "degree"
    assert "degree" not in second["unresolved"]


def test_single_field_answer_accepts_identical_known_fact_repeated_by_agent(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你目前就讀的學位是什麼？", pending_field="degree",
        draft={"facts": ProfileFacts(home_institution="中央大學")},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "你的主修科系是什麼？", "question_field": "major",
        "complete": False,
        "fact_updates": {"home_institution": "中央大學", "degree": "學士"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "學士"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["question_field"] == "major"


def test_single_field_answer_ignores_different_known_fact_from_agent(advisor_client, caplog):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你目前就讀的學位是什麼？", pending_field="degree",
        draft={"facts": ProfileFacts(home_institution="中央大學")},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "你的主修科系是什麼？", "question_field": "major",
        "complete": False,
        "fact_updates": {"home_institution": "其他大學", "degree": "學士"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "學士"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["home_institution"] == "中央大學"
    assert body["draft"]["facts"]["degree"] == "學士"
    assert body["question_field"] == "major"
    assert "reason=known_field" in caplog.text
    assert "其他大學" not in caplog.text


def test_plain_major_answer_is_saved_when_agent_omits_update(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你的主修科系是什麼？", pending_field="major",
        draft={"facts": ProfileFacts(home_institution="中央大學")},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "你目前就讀的學位是什麼？", "question_field": "degree",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "資管系"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["major"] == "資管系"
    assert body["question_field"] == "degree"


def test_retry_degree_recovers_a_previous_plain_major_answer(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你目前就讀的學位是什麼？", pending_field="degree",
        retry_available=True, agent_status="unavailable",
        service_error={
            "code": "invalid_advisor_proposal", "message": "請重試這一題。",
            "stage": "scope", "reason": "out_of_scope_fact",
        },
        history=[AdvisorTurnHistory(
            question="你的主修科系是什麼？", field="major",
            redacted_answer="資管系", next_question="你目前就讀的學位是什麼？",
        )],
        draft={"facts": ProfileFacts(home_institution="中央大學")},
    ).model_dump(mode="json"))
    store.save_pending_advisor_turn(
        session_id,
        turn={
            "question": "你目前就讀的學位是什麼？", "field": "degree",
            "raw_text": "學士", "redacted_text": "學士", "skipped": False,
        },
        state=store.get_advisor_state(session_id), expected_turn_count=0,
    )
    agent.proposals.append({
        "question": "你預計何時交換？", "question_field": "term",
        "complete": False, "fact_updates": {"degree": "學士"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"retry": True}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["major"] == "資管系"
    assert body["draft"]["facts"]["degree"] == "學士"
    assert store.get_pending_advisor_turn(session_id) is None


def test_introduction_sent_to_agent_uses_only_redacted_answer(advisor_client):
    client, store, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "你目前就讀的學位是什麼？", "question_field": "degree",
        "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678，讀中央大學資訊管理系。"},
    ).json()

    assert body["draft"]["facts"]["major"] == "資訊管理系"
    assert "Ray Lee" not in str(agent.seen_histories)
    assert "0912345678" not in str(agent.seen_histories)
    assert "Ray Lee" not in str(body["history"])
    assert "0912345678" not in str(body["history"])
    assert store.get_advisor_turns(session_id)[0]["raw_text"].startswith("我是 Ray Lee")


def test_question_repair_receives_only_redacted_dialogue(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append({
        "question": "還有其他想補充的資料嗎？", "question_field": "additional_info", "complete": False,
        "fact_updates": {"home_institution": "中央大學", "major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你目前讀學士、碩士還是博士？",
        "question_field": "degree", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678，讀中央大學資訊管理系。"},
    ).json()

    assert body["question_field"] == "degree"
    assert len(agent.seen_histories) == 2
    assert "Ray Lee" not in str(agent.seen_histories)
    assert "0912345678" not in str(agent.seen_histories)
    assert "Ray Lee" not in str(agent.seen_drafts)
    assert "0912345678" not in str(agent.seen_drafts)


def test_research_follow_up_uses_agent_wording_for_remaining_field(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="follow_up", pending_question="你的國籍是什麼？",
        pending_field="nationality", unresolved=["nationality", "term"],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"nationality": "台灣"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你打算哪個學期出國交換？",
        "question_field": "term", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "台灣"}
    ).json()

    assert body["service_error"] is None
    assert body["draft"]["facts"]["nationality"] == "台灣"
    assert body["question"] == "你打算哪個學期出國交換？"
    assert agent.seen_drafts[1]["question_repair"]["reason"] == "unresolved_fields_remaining"
    assert agent.seen_drafts[1]["missing_core_fields"] == []


def test_research_follow_up_does_not_reask_a_filled_stale_unresolved_field(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="follow_up", pending_question="你的國籍是什麼？",
        pending_field="nationality", unresolved=["nationality", "term"],
        draft={"facts": ProfileFacts(term="2027 春季")},
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"nationality": "台灣"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    body = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "台灣"}
    ).json()

    assert body["service_error"] is None
    assert body["phase"] == "ready"
    assert len(agent.seen_drafts) == 1


def test_skipped_research_field_does_not_block_finishing_another_field(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        phase="follow_up", pending_question="你預計交換哪個學期？",
        pending_field="term", unresolved=["nationality", "term"],
        history=[AdvisorTurnHistory(
            question="你的國籍是什麼？", field="nationality", skipped=True,
            next_question="你預計交換哪個學期？",
        )],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"term": "2027 春季"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "2027 春季"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service_error"] is None
    assert body["phase"] == "ready"
    assert body["draft"]["facts"]["term"] == "2027 春季"
    assert "nationality" in body["unresolved"]
    assert len(agent.seen_drafts) == 1


def test_deferred_requirement_question_repairs_to_other_missing_field(advisor_client):
    client, store, session_id, _, agent = advisor_client
    requirement = Requirement(
        side="host", field="language", operator="gte",
        value={"exam": "TOEFL", "score": 100},
        evidence=Evidence(
            kind="host_web", title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="TOEFL iBT 100 or higher is required.",
        ),
    )
    prompt = MissingFieldPrompt(
        field="language_tests", candidate_id="school-1",
        question="你有符合頁面要求的 TOEFL 檢定成績嗎？",
        reason="required_by_confirmed_eligibility_rule",
        requirement=requirement, citations=[requirement.evidence],
    )
    store.create_advisor_state(session_id, AdvisorState(
        phase="follow_up", pending_question="你的國籍是什麼？",
        pending_field="nationality", unresolved=["nationality", "term", "language_tests"],
        deferred_prompts=[prompt],
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": "你有 TOEFL 成績嗎？", "question_field": "language_tests",
        "complete": False, "fact_updates": {"nationality": "台灣"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    agent.proposals.append({
        "question": "你預計在哪個學期交換？", "question_field": "term",
        "complete": False, "fact_updates": {},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "台灣"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["service_error"] is None
    assert body["phase"] == "follow_up"
    assert body["question_field"] == "term"
    assert body["question"] == "你預計在哪個學期交換？"
    assert body["draft"]["facts"]["nationality"] == "台灣"
    assert agent.seen_drafts[1]["question_repair"]["reason"] == "unresolved_fields_remaining"


def test_follow_up_answer_updates_confirmed_facts_and_finishes_interview(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    initial_facts = ProfileFacts(home_institution="Home University")
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question="你的國籍是什麼？",
            pending_field="nationality",
            draft={"facts": initial_facts},
            confirmed_facts=initial_facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["nationality", "term"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"nationality": "加拿大籍"},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    agent.proposals.append({
        "question": "你預計申請哪個交換學期？", "question_field": "term",
        "complete": False, "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "加拿大籍"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "follow_up"
    assert body["draft"]["facts"]["nationality"] == "加拿大籍"
    assert body["question_field"] == "term"
    assert "學期" in body["question"]

    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"term": "2027 春季"},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    finished = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "2027 春季"}
    )

    assert finished.status_code == 200, finished.text
    final = finished.json()
    assert final["phase"] == "ready"
    assert final["draft"]["facts"]["nationality"] == "加拿大籍"
    assert final["draft"]["facts"]["term"] == "2027 春季"
    assert final["confirmed_facts"]["nationality"] == ""
    assert final["pending_confirmation"] is True
    assert final["summary_revision"] == 4


def test_requirement_prompt_reaches_agent_and_wrong_exam_does_not_clear_follow_up(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    requirement = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "TOEFL", "score": 100},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="TOEFL iBT 100 or higher is required.",
        ),
    )
    facts = ProfileFacts(
        home_institution="Home University",
        language_tests=[{"exam": "IELTS", "score": 7.0}],
    )
    prompt = MissingFieldPrompt(
        field="language_tests",
        candidate_id="school-1",
        question="你有符合頁面要求的 TOEFL 檢定成績嗎？",
        reason="required_by_confirmed_eligibility_rule",
        requirement=requirement,
        citations=[requirement.evidence],
    )
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question=prompt.question,
            pending_field="language_tests",
            pending_prompts=[prompt],
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["language_tests"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"language_tests": [{"exam": "IELTS", "score": 7.5}]},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "IELTS 7.5"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert agent.seen_drafts[-1]["pending_prompts"][0]["requirement"]["value"]["exam"] == "TOEFL"
    assert body["phase"] == "follow_up"
    assert body["question_field"] == "language_tests"
    assert "TOEFL" in body["question"]
    assert body["unresolved"] == ["language_tests"]
    assert body["draft"]["facts"]["language_tests"][0]["exam"] == "IELTS"


def test_follow_up_checks_every_rule_for_the_same_language_test_slot(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    toefl_rule = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "TOEFL", "score": 100},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="TOEFL iBT 100 or higher is required.",
        ),
    )
    ielts_rule = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "IELTS", "score": 6.5, "sections": {"Reading": 6.0}},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="IELTS overall 6.5 and Reading 6.0 are required.",
        ),
    )
    prompts = [
        MissingFieldPrompt(
            field="language_tests",
            candidate_id="school-1",
            question=f"你有符合頁面要求的 {exam} 檢定成績嗎？",
            reason="required_by_confirmed_eligibility_rule",
            requirement=rule,
            citations=[rule.evidence],
        )
        for exam, rule in (("TOEFL", toefl_rule), ("IELTS", ielts_rule))
    ]
    facts = ProfileFacts(home_institution="Home University")
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question=prompts[0].question,
            pending_field="language_tests",
            pending_prompts=prompts,
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["language_tests"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"language_tests": [{"exam": "TOEFL", "score": 105}]},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "TOEFL iBT 105"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "follow_up"
    assert body["question_field"] == "language_tests"
    assert "IELTS" in body["question"]
    assert body["unresolved"] == ["language_tests"]
    assert [
        item["requirement"]["value"]["exam"] for item in body["pending_prompts"]
    ] == ["IELTS"]


def test_skipping_one_typed_prompt_advances_and_keeps_it_unresolved(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    rules = [
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": exam, "score": minimum, **extra},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url="https://host.example.edu/eligibility",
                excerpt=f"{exam} is required.",
            ),
        )
        for exam, minimum, extra in (
            ("TOEFL", 100, {}),
            ("IELTS", 6.5, {"sections": {"Reading": 6.0}}),
        )
    ]
    prompts = [
        MissingFieldPrompt(
            field="language_tests",
            candidate_id="school-1",
            question=f"你有符合頁面要求的 {rule.value['exam']} 檢定成績嗎？",
            reason="required_by_confirmed_eligibility_rule",
            requirement=rule,
            citations=[rule.evidence],
        )
        for rule in rules
    ]
    facts = ProfileFacts(home_institution="Home University")
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question=prompts[0].question,
            pending_field="language_tests",
            pending_prompts=prompts,
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["language_tests"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    skipped = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    )

    assert skipped.status_code == 200, skipped.text
    after_skip = skipped.json()
    assert after_skip["phase"] == "follow_up"
    assert "IELTS" in after_skip["question"]
    assert [item["requirement"]["value"]["exam"] for item in after_skip["pending_prompts"]] == ["IELTS"]
    assert [item["requirement"]["value"]["exam"] for item in after_skip["deferred_prompts"]] == ["TOEFL"]
    assert after_skip["unresolved"] == ["language_tests"]

    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {
                "language_tests": [
                    {"exam": "IELTS", "score": 7.0, "sections": {"Reading": 6.5}}
                ]
            },
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    answered = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "IELTS 7.0, Reading 6.5"}
    )

    assert answered.status_code == 200, answered.text
    final = answered.json()
    assert final["phase"] == "ready"
    assert final["pending_prompts"] == []
    assert [item["requirement"]["value"]["exam"] for item in final["deferred_prompts"]] == ["TOEFL"]
    assert final["unresolved"] == ["language_tests"]


def test_skipping_only_prompt_ends_follow_up_if_agent_repeats_deferred_field(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    requirement = Requirement(
        side="host",
        field="language",
        operator="gte",
        value={"exam": "TOEFL", "score": 100},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="TOEFL iBT 100 or higher is required.",
        ),
    )
    prompt = MissingFieldPrompt(
        field="language_tests",
        candidate_id="school-1",
        question="你有符合頁面要求的 TOEFL 檢定成績嗎？",
        reason="required_by_confirmed_eligibility_rule",
        requirement=requirement,
        citations=[requirement.evidence],
    )
    facts = ProfileFacts(home_institution="Home University")
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question=prompt.question,
            pending_field="language_tests",
            pending_prompts=[prompt],
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["language_tests"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": "你有 TOEFL 成績嗎？",
            "question_field": "language_tests",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": ["language_tests"],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "ready"
    assert body["question"] is None
    assert body["pending_prompts"] == []
    assert [item["requirement"]["value"]["exam"] for item in body["deferred_prompts"]] == ["TOEFL"]
    assert body["unresolved"] == ["language_tests"]


def test_follow_up_limit_defers_typed_prompts_that_remain_in_queue(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    rules = [
        Requirement(
            side="host",
            field="language",
            operator="gte",
            value={"exam": exam, "score": minimum},
            evidence=Evidence(
                kind="host_web",
                title="Exchange Requirements",
                url="https://host.example.edu/eligibility",
                excerpt=f"{exam} is required.",
            ),
        )
        for exam, minimum in (("TOEFL", 100), ("IELTS", 6.5))
    ]
    prompts = [
        MissingFieldPrompt(
            field="language_tests",
            candidate_id="school-1",
            question=f"你有符合頁面要求的 {rule.value['exam']} 檢定成績嗎？",
            reason="required_by_confirmed_eligibility_rule",
            requirement=rule,
            citations=[rule.evidence],
        )
        for rule in rules
    ]
    facts = ProfileFacts(home_institution="Home University")
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question=prompts[0].question,
            pending_field="language_tests",
            pending_prompts=prompts,
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["language_tests"],
            follow_up_turn_count=4,
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"language_tests": [{"exam": "TOEFL", "score": 105}]},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "TOEFL iBT 105"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "ready"
    assert body["pending_prompts"] == []
    assert [item["requirement"]["value"]["exam"] for item in body["deferred_prompts"]] == ["IELTS"]
    assert body["unresolved"] == ["language_tests"]


def test_nearby_country_answer_is_a_reviewable_soft_preference(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "你目前就讀哪一所大學？",
            "question_field": "home_institution",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [
                {
                    "key": "regional_travel",
                    "value": "容易前往鄰近國家",
                    "evidence": "附近國家",
                    "negated": False,
                    "confidence": 0.9,
                }
            ],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我想交換時可以去附近國家玩"},
    )

    assert response.status_code == 200
    body = response.json()
    factor = body["draft"]["preference_draft"]["factors"][0]
    assert factor["key"] == "regional_travel"
    assert factor["original_text"] == "我想交換時可以去附近國家玩"
    assert factor["confirmed"] is False
    assert "grade" not in body["draft"]["facts"]
    assert body["phase"] == "intake"


def test_unclassified_preference_is_kept_and_agent_asks_what_user_means(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="還有其他選校偏好嗎？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "排名可以好一點"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft"]["preference_draft"]["unresolved"] == ["排名可以好一點"]
    assert body["question_field"] == "preferences"
    assert "排名可以好一點" in body["question"]


def test_mixed_clarification_keeps_pending_rank_and_budget_factor(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="排名好一點是什麼意思？", pending_field="preferences",
    )
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {},
        "preference_factors": [{"key": "budget", "value": "生活費不要太高",
                                "evidence": "生活費不要太高"}],
        "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "世界排名 500 名內，生活費不要太高"},
    )

    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert [factor["key"] for factor in draft["factors"]] == ["budget"]
    assert len(draft["pending_items"]) == 1
    assert draft["pending_items"][0]["original_text"] == "學校排名好一點"
    assert draft["pending_items"][0]["latest_text"] == "世界排名 500 名內"
    assert response.json()["question_field"] == "preferences"


def test_weather_preference_is_named_and_does_not_trigger_redundant_confirmation(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="還有其他選校偏好嗎？", pending_field="preferences",
    ).model_dump(mode="json"))
    answer = "天氣約20-30度 不要長年下雨"
    agent.proposals.append({
        "question": "你提到天氣約20-30度且不要長年下雨，這是你選校的主要氣候偏好嗎？",
        "question_field": "preferences", "complete": False,
        "fact_updates": {}, "preference_factors": [{
            "key": "other", "value": answer, "evidence": answer, "subjective": True,
        }], "unresolved": [], "tool_call_count": 1,
    })

    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={"answer": answer})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(item["key"], item["value"]) for item in body["draft"]["preference_draft"]["factors"]] == [
        ("climate", answer)
    ]
    assert body["question_field"] == "additional_info"
    assert "主要氣候偏好嗎" not in body["question"]


def test_existing_weather_preference_and_question_are_corrected_on_reload(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="這是你選校的主要氣候偏好嗎？", pending_field="preferences",
    )
    state.draft.preference_draft.factors = [
        PreferenceFactor(key="other", value="天氣約20-30度 不要長年下雨",
                         evidence="天氣約20-30度 不要長年下雨")
    ]
    legacy = state.model_dump(mode="json")
    legacy["draft"]["preference_draft"]["factors"][0]["key"] = "other"
    store.create_advisor_state(session_id, legacy)

    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft"]["preference_draft"]["factors"][0]["key"] == "climate"
    assert body["question_field"] == "additional_info"
    assert store.get_advisor_state(session_id)["draft"]["preference_draft"]["factors"][0]["key"] == "climate"


def test_rank_preference_does_not_become_weather():
    factor = PreferenceFactor(key="other", value="世界排名 500 名內", evidence="世界排名 500 名內")
    assert factor.key == "other"
    revised = PreferenceFactor(key="other", value="世界排名 500 名內",
                               evidence="世界排名 500 名內", original_text="天氣好一點")
    assert revised.key == "other"


def test_confirmed_legacy_weather_is_reclassified_and_requires_reconfirmation(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(
        intake_mode="structured_preferences", phase="ready",
        confirmed_at="2026-11-30T00:00:00Z", summary_revision=2,
        confirmed_revision=2, research_status="complete", research_revision=2,
    )
    factor = PreferenceFactor(key="climate", value="天氣不要長年下雨", evidence="天氣不要長年下雨")
    state.draft.preference_draft.factors = [factor]
    state.confirmed_preferences = ConfirmedPreference(factors=[factor])
    legacy = state.model_dump(mode="json")
    legacy["draft"]["preference_draft"]["factors"][0]["key"] = "other"
    legacy["confirmed_preferences"]["factors"][0]["key"] = "other"
    store.create_advisor_state(session_id, legacy)

    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["draft"]["preference_draft"]["factors"][0]["key"] == "climate"
    assert body["confirmed_preferences"]["factors"][0]["key"] == "climate"
    assert body["summary_revision"] == 3
    assert body["pending_confirmation"] is True
    assert body["research_status"] == "stale"


def test_multiple_unclassified_preference_clauses_remain_separate(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "希望學校排名好一點，課程安排彈性一些"},
    )
    assert response.status_code == 200, response.text
    items = response.json()["draft"]["preference_draft"]["pending_items"]
    assert [item["original_text"] for item in items] == ["希望學校排名好一點", "課程安排彈性一些"]
    assert items[0]["id"] != items[1]["id"]


def test_no_other_and_redacted_identity_do_not_become_pending_preferences(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="還有其他偏好嗎？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "沒有其他，我是 Ray Lee，電話 0912345678"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["preference_draft"]["pending_items"] == []


def test_pending_preference_requires_resolution_before_summary(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="請釐清偏好", pending_field="preferences")
    state.draft.preference_draft.unresolved = ["排名好一點"]
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    response = client.put(f"/api/sessions/{session_id}/advisor/summary", json={
        "expected_revision": body["summary_revision"],
        "expected_turn_count": body["turn_count"],
        "facts": body["draft"]["facts"], "preferences": {"factors": []},
    })
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "pending_preferences"


def test_accept_pending_phrase_as_subjective_other_factor(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="請釐清偏好", pending_field="preferences")
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    store.create_advisor_state(session_id, raw)
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    item_id = body["draft"]["preference_draft"]["pending_items"][0]["id"]
    response = client.post(
        f"/api/sessions/{session_id}/advisor/preferences/pending/{item_id}/accept",
        json={"expected_revision": body["summary_revision"],
              "expected_turn_count": body["turn_count"]},
    )
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert draft["pending_items"] == []
    assert draft["factors"][0]["key"] == "other"
    assert draft["factors"][0]["value"] == "學校排名好一點"
    assert draft["factors"][0]["subjective"] is True


def test_accepted_subjective_preference_enters_confirmed_step_four_input(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="review")
    state.draft.facts.language_tests = [LanguageTest(exam="TOEIC", score=800)]
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    store.create_advisor_state(session_id, raw)
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    item_id = body["draft"]["preference_draft"]["pending_items"][0]["id"]
    accepted = client.post(
        f"/api/sessions/{session_id}/advisor/preferences/pending/{item_id}/accept",
        json={"expected_revision": body["summary_revision"],
              "expected_turn_count": body["turn_count"]},
    ).json()
    response = client.put(f"/api/sessions/{session_id}/advisor/summary", json={
        "expected_revision": accepted["summary_revision"],
        "expected_turn_count": accepted["turn_count"],
        "facts": accepted["draft"]["facts"],
        "preferences": {"factors": accepted["draft"]["preference_draft"]["factors"]},
    })
    assert response.status_code == 200, response.text
    confirmed = response.json()["confirmed_preferences"]["factors"]
    assert [(item["key"], item["value"], item["subjective"])
            for item in confirmed] == [("other", "學校排名好一點", True)]
    assert confirmed[0]["confirmed"] is True


def test_remove_one_other_factor_keeps_the_other(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="review")
    state.draft.preference_draft.factors = [
        PreferenceFactor(key="other", value="學校排名好一點", evidence="排名好一點"),
        PreferenceFactor(key="other", value="社團活躍", evidence="社團活躍"),
    ]
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    item_id = body["draft"]["preference_draft"]["factors"][0]["item_id"]
    response = client.request("DELETE", f"/api/sessions/{session_id}/advisor/preferences/items/{item_id}",
        json={"expected_revision": body["summary_revision"],
              "expected_turn_count": body["turn_count"]})
    assert response.status_code == 200, response.text
    factors = response.json()["draft"]["preference_draft"]["factors"]
    assert [factor["value"] for factor in factors] == ["社團活躍"]


def test_revise_one_other_factor_preserves_another(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="review")
    state.draft.preference_draft.factors = [
        PreferenceFactor(key="other", value="排名好一點", evidence="排名好一點"),
        PreferenceFactor(key="other", value="社團活躍", evidence="社團活躍"),
    ]
    store.create_advisor_state(session_id, state.model_dump(mode="json"))
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    item_id = body["draft"]["preference_draft"]["factors"][0]["item_id"]
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [{
            "key": "other", "value": "世界排名 500 名內", "evidence": "世界排名 500 名內",
        }], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={
        "answer": "世界排名 500 名內", "revise_field": "preferences",
        "revise_preference_id": item_id,
    })
    assert response.status_code == 200, response.text
    factors = response.json()["draft"]["preference_draft"]["factors"]
    assert [factor["value"] for factor in factors] == ["社團活躍", "世界排名 500 名內"]


def test_agent_links_clarification_to_pending_item_and_resolves_it(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="請釐清排名", pending_field="preferences")
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    store.create_advisor_state(session_id, raw)
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    pending_id = body["draft"]["preference_draft"]["pending_items"][0]["id"]
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [{
            "key": "other", "value": "世界排名 500 名內", "evidence": "世界排名 500 名內",
        }], "clarified_preference_id": pending_id,
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "世界排名 500 名內"})
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert draft["pending_items"] == []
    assert [factor["value"] for factor in draft["factors"]] == ["世界排名 500 名內"]
    assert len(agent.seen_drafts) == 1


def test_old_session_rebuilds_latest_unresolved_clarification_from_redacted_history(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="還有其他偏好嗎？", pending_field="preferences",
                         history=[
                             AdvisorTurnHistory(question="有哪些偏好？", redacted_answer="學校排名好一點",
                                                field="preferences"),
                             AdvisorTurnHistory(question="排名好一點是什麼意思？",
                                                redacted_answer="世界排名 500 名內，生活費不要太高",
                                                field="preferences"),
                         ])
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    state.draft.preference_draft.factors = [
        PreferenceFactor(key="budget", value="生活費不要太高", evidence="生活費不要太高")
    ]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    raw["draft"]["preference_draft"].pop("active_pending_id")
    store.create_advisor_state(session_id, raw)
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert response.status_code == 200, response.text
    item = response.json()["draft"]["preference_draft"]["pending_items"][0]
    assert item["original_text"] == "學校排名好一點"
    assert item["latest_text"] == "世界排名 500 名內"
    assert "世界排名 500 名內" in response.json()["question"]


def test_old_session_repeated_original_phrase_still_recovers_new_clarification(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="請釐清", pending_field="preferences",
                         history=[
                             AdvisorTurnHistory(question="有哪些偏好？", redacted_answer="學校排名好一點",
                                                field="preferences"),
                             AdvisorTurnHistory(question="什麼意思？",
                                                redacted_answer="學校排名好一點，世界排名 500 名內",
                                                field="preferences"),
                         ])
    state.draft.preference_draft.unresolved = ["學校排名好一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    raw["draft"]["preference_draft"].pop("active_pending_id")
    store.create_advisor_state(session_id, raw)
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert response.status_code == 200, response.text
    items = response.json()["draft"]["preference_draft"]["pending_items"]
    assert len(items) == 1
    assert items[0]["latest_text"] == "世界排名 500 名內"


def test_agent_gets_one_repair_chance_for_uncovered_preference_clause(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.extend([
        {"question": None, "question_field": None, "complete": True,
         "fact_updates": {}, "preference_factors": [
             {"key": "budget", "value": "生活費不要太高", "evidence": "生活費不要太高"}],
         "unresolved": [], "tool_call_count": 1},
        {"question": None, "question_field": None, "complete": True,
         "fact_updates": {}, "preference_factors": [
             {"key": "other", "value": "世界排名 500 名內", "evidence": "世界排名 500 名內"},
             {"key": "budget", "value": "生活費不要太高", "evidence": "生活費不要太高"}],
         "unresolved": [], "tool_call_count": 1},
    ])
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "世界排名 500 名內，生活費不要太高"})
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert [item["key"] for item in draft["factors"]] == ["budget", "other"]
    assert draft["pending_items"] == []
    assert len(agent.seen_drafts) == 2


def test_conjoined_answer_keeps_uncovered_wish_with_saved_factor(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [
            {"key": "budget", "value": "生活費低", "evidence": "生活費低"}],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "希望學校排名好一點且生活費低"})
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert [item["value"] for item in draft["factors"]] == ["生活費低"]
    assert [item["latest_text"] for item in draft["pending_items"]] == ["希望學校排名好一點"]


def test_english_mixed_answer_does_not_drop_unclassified_clause(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [
            {"key": "budget", "value": "low living costs", "evidence": "low living costs"}],
        "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "better world ranking and low living costs"})
    assert response.status_code == 200, response.text
    assert [item["latest_text"] for item in response.json()["draft"]["preference_draft"]["pending_items"]] == ["better world ranking"]


@pytest.mark.parametrize("answer, expected", [
    ("我有預算限制", "我有預算限制"),
    ("Ray Lee 希望學校排名好一點", "希望學校排名好一點"),
])
def test_unclassified_wish_survives_broad_fact_words_and_pii_mask(advisor_client, answer, expected):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={"answer": answer})
    assert response.status_code == 200, response.text
    assert [item["latest_text"] for item in response.json()["draft"]["preference_draft"]["pending_items"]] == [expected]


def test_agent_cannot_supply_unredacted_original_text_or_item_id(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [{
            "key": "regional_travel", "value": "附近國家", "evidence": "附近國家",
            "original_text": "Ray Lee", "item_id": "forged",
        }], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "Ray Lee 想去附近國家"})
    assert response.status_code == 200, response.text
    factor = response.json()["draft"]["preference_draft"]["factors"][0]
    assert factor["original_text"] == "想去附近國家"
    assert factor["item_id"] != "forged"


def test_explicitly_unimportant_rank_is_not_saved_as_a_preference(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        intake_mode="structured_preferences", phase="intake",
        pending_question="有哪些偏好？", pending_field="preferences",
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [{
            "key": "other", "value": "排名", "evidence": "不在意排名", "negated": True,
        }], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "我不在意排名"})
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert draft["factors"] == []
    assert draft["pending_items"] == []


def test_focusing_second_pending_preference_keeps_follow_up_on_that_item(advisor_client):
    client, store, session_id, _, agent = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="intake",
                         pending_question="請釐清第一項", pending_field="preferences")
    state.draft.preference_draft.unresolved = ["排名好一點", "社團活躍一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    store.create_advisor_state(session_id, raw)
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    second_id = body["draft"]["preference_draft"]["pending_items"][1]["id"]
    focused = client.post(
        f"/api/sessions/{session_id}/advisor/preferences/pending/{second_id}/clarify",
        json={"expected_revision": body["summary_revision"],
              "expected_turn_count": body["turn_count"]},
    )
    assert focused.status_code == 200, focused.text
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {}, "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    response = client.post(f"/api/sessions/{session_id}/advisor/turns",
                           json={"answer": "希望每週都有社團活動"})
    assert response.status_code == 200, response.text
    draft = response.json()["draft"]["preference_draft"]
    assert draft["pending_items"][0]["latest_text"] == "排名好一點"
    assert draft["pending_items"][1]["latest_text"] == "希望每週都有社團活動"
    assert draft["active_pending_id"] == second_id
    assert "希望每週都有社團活動" in response.json()["question"]


def test_focus_pending_from_review_reopens_preference_question(advisor_client):
    client, store, session_id, _, _ = advisor_client
    state = AdvisorState(intake_mode="structured_preferences", phase="review")
    state.draft.preference_draft.unresolved = ["排名好一點"]
    raw = state.model_dump(mode="json")
    raw["draft"]["preference_draft"].pop("pending_items")
    store.create_advisor_state(session_id, raw)
    body = client.post(f"/api/sessions/{session_id}/advisor/turns", json={}).json()
    item_id = body["draft"]["preference_draft"]["pending_items"][0]["id"]
    response = client.post(
        f"/api/sessions/{session_id}/advisor/preferences/pending/{item_id}/clarify",
        json={"expected_revision": body["summary_revision"],
              "expected_turn_count": body["turn_count"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "intake"
    assert response.json()["question_field"] == "preferences"
    assert "排名好一點" in response.json()["question"]


def test_preference_draft_preserves_the_original_phrase_for_review(advisor_client):
    client, store, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "你目前就讀哪一所大學？",
            "question_field": "home_institution",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [
                {
                    "key": "regional_travel",
                    "value": "附近國家",
                    "evidence": "附近國家",
                    "negated": False,
                    "confidence": 0.4,
                }
            ],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    original_phrase = "我想交換的時候可以去附近國家"

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": original_phrase},
    )

    assert response.status_code == 200
    assert response.json()["draft"]["preference_draft"]["source_texts"] == []
    assert store.get_advisor_state(session_id)["draft"]["preference_draft"]["source_texts"] == [original_phrase]


def test_pii_redacted_history_is_the_only_user_text_sent_to_foundry(advisor_client, caplog):
    client, store, session_id, language, agent = advisor_client
    _start(client, session_id)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678。"},
    )

    assert response.status_code == 200
    assert language.raw_inputs == ["我是 Ray Lee，電話 0912345678。"]
    serialized_history = str(agent.seen_histories[-1])
    serialized_draft = str(agent.seen_drafts[-1])
    assert "Ray Lee" not in serialized_history
    assert "0912345678" not in serialized_history
    assert "Ray Lee" not in serialized_draft
    assert "0912345678" not in serialized_draft
    assert "[PERSON]" in serialized_history
    assert "Ray Lee" not in caplog.text
    assert "0912345678" not in caplog.text
    saved_turns = store.get_advisor_turns(session_id)
    assert saved_turns[-1]["raw_text"] == "我是 Ray Lee，電話 0912345678。"
    assert saved_turns[-1]["redacted_text"] == "我是 [PERSON]，電話 [PHONE]。"
    stored_state = store.get_advisor_state(session_id)
    assert stored_state["history"][0]["redacted_answer"] == "我是 [PERSON]，電話 [PHONE]。"
    assert "Ray Lee" not in str(stored_state)
    assert "0912345678" not in str(stored_state)

    client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我也喜歡日本"},
    )
    next_history = str(agent.seen_histories[-1])
    assert "我是 [PERSON]，電話 [PHONE]。" in next_history
    assert "Ray Lee" not in next_history
    assert "0912345678" not in next_history


def test_home_institution_answer_keeps_school_name_for_the_agent(advisor_client):
    client, _, session_id, language, agent = advisor_client
    _start(client, session_id)

    def analyze_school(text: str) -> dict:
        return {
            "redacted_text": text,
            "entities": [],
            "pii_entities": [{"category": "Organization", "offset": 0, "length": 4}],
        }

    language.analyze = analyze_school
    agent.proposals.append({
        "question": "你的主修科系是什麼？",
        "question_field": "major",
        "complete": False,
        "fact_updates": {"home_institution": "中央大學"},
        "preference_factors": [],
        "unresolved": [],
        "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "中央大學"}
    )

    assert response.status_code == 200
    assert response.json()["history"][0]["redacted_answer"] == "中央大學"
    assert response.json()["draft"]["facts"]["home_institution"] == "中央大學"
    assert agent.seen_histories[-1][-1] == {"role": "user", "content": "中央大學"}


def test_language_entities_are_validated_before_persistence(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "還有其他偏好嗎？",
            "question_field": "preferences",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我想去日本交換"},
    )

    assert response.status_code == 200
    assert response.json()["draft"]["preference_draft"]["entities"] == [
        {"text": "日本", "category": "Location", "offset": 0, "length": 2}
    ]


def test_cefr_follow_up_is_not_dropped_after_answering_another_required_fact(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question="你的國籍是什麼？",
            pending_field="nationality",
            unresolved=["nationality", "language_levels"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"nationality": "Taiwan"},
            "preference_factors": [],
            "unresolved": ["language_levels"],
            "tool_call_count": 1,
        }
    )
    agent.proposals.append({
        "question": "你已確認的 CEFR 語言級別是什麼？",
        "question_field": "language_levels", "complete": False,
        "fact_updates": {}, "preference_factors": [], "unresolved": [],
        "tool_call_count": 1,
    })

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "Taiwan"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "follow_up"
    assert response.json()["question_field"] == "language_levels"
    assert "CEFR" in response.json()["question"]


def test_summary_must_be_confirmed_and_stale_revision_is_rejected(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"home_institution": "National Central University"},
            "preference_factors": [],
            "unresolved": ["language_tests"],
            "tool_call_count": 1,
        }
    )
    completed = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "中大"}
    )
    assert completed.status_code == 200
    assert completed.json()["phase"] == "intake"

    summary = _summary_payload(completed.json())
    confirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["summary_revision"] == 1
    assert confirmed.json()["confirmed_at"]
    assert confirmed.json()["research_status"] == "not_started"

    summary["facts"]["major"] = "資訊管理"
    stale = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_summary_revision"


def test_agent_completion_still_accepts_a_later_supplement(advisor_client):
    client, store, session_id, _, agent = advisor_client
    store.create_advisor_state(session_id, AdvisorState(
        pending_question="你目前就讀哪一所大學？", pending_field="home_institution",
    ).model_dump(mode="json"))
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "完成"}
    ).json()
    assert first["phase"] == "intake"
    assert first["question_field"] == "additional_info"

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "多補一段"}
    )

    assert response.status_code == 200
    assert response.json()["turn_count"] == 2


def test_agent_tool_call_limit_is_enforced(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    proposal = {
        "question": "你的科系是什麼？",
        "question_field": "major",
        "complete": False,
        "fact_updates": {},
        "preference_factors": [],
        "unresolved": [],
        "tool_call_count": 2,
    }
    agent.proposals.append(proposal)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "回答"}
    )

    assert response.status_code == 200
    assert response.json()["agent_status"] == "unavailable"
    assert response.json()["service_error"]["code"] == "invalid_advisor_proposal"
    assert response.json()["service_error"]["stage"] == "structure"
    assert response.json()["service_error"]["reason"] == "tool_call_limit"


def test_turn_limit_stops_intake_without_looping(advisor_client):
    client, _, session_id, _, agent = advisor_client
    client.app.state.advisor_max_turns = 1
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "下一題？",
            "question_field": "major",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": ["major"],
            "tool_call_count": 1,
        }
    )
    first = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "回答"}
    )
    assert first.status_code == 200
    assert first.json()["phase"] == "review"
    assert first.json()["question"] is None
    assert "major" in first.json()["unresolved"]

    second = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "再回答"}
    )
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "invalid_advisor_transition"


def test_language_failure_keeps_raw_turn_private_and_never_calls_foundry(advisor_client):
    client, store, session_id, _, agent = advisor_client
    client.app.state.advisor_language_analyzer = BrokenLanguageAnalyzer()
    _start(client, session_id)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678。"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["agent_status"] == "unavailable"
    assert body["service_error"]["code"] == "language_redaction_unavailable"
    assert body["phase"] == "intake"
    assert agent.seen_histories == []
    assert store.get_advisor_turns(session_id) == []
    pending = store.get_pending_advisor_turn(session_id)
    assert pending["raw_text"] == "我是 Ray Lee，電話 0912345678。"
    assert pending["redacted_text"] is None


def test_foundry_failure_keeps_only_redacted_copy_in_the_editable_draft(advisor_client):
    client, store, session_id, _, _ = advisor_client
    agent = BrokenFoundryAgent()
    client.app.state.advisor_foundry_agent = agent
    client.app.state.advisor_service = None
    _start(client, session_id)

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "我是 Ray Lee，電話 0912345678。"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["agent_status"] == "unavailable"
    assert body["service_error"]["code"] == "foundry_agent_unavailable"
    assert body["phase"] == "intake"
    assert "Ray Lee" not in str(agent.seen_histories)
    assert "0912345678" not in str(agent.seen_histories)
    assert body["draft"]["preference_draft"]["redacted_texts"] == []
    assert store.get_advisor_turns(session_id) == []
    pending = store.get_pending_advisor_turn(session_id)
    assert pending["raw_text"] == "我是 Ray Lee，電話 0912345678。"
    assert pending["redacted_text"] == "我是 [PERSON]，電話 [PHONE]。"


def test_deleting_session_removes_private_advisor_turns(advisor_client):
    client, store, session_id, _, _ = advisor_client
    _start(client, session_id)
    client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "中大"},
    )

    response = client.delete(f"/api/sessions/{session_id}")

    assert response.status_code == 204
    with pytest.raises(KeyError, match="session not found"):
        store.get_advisor_turns(session_id)


def test_summary_edits_increment_revision_and_mark_prior_research_stale(advisor_client):
    client, store, session_id, _, agent = advisor_client
    facts = ProfileFacts(home_institution="中央大學", major="資管系")
    store.create_advisor_state(session_id, AdvisorState(
        phase="review", draft={"facts": facts}, confirmed_facts=facts,
        confirmed_preferences=ConfirmedPreference(), confirmed_at="2026-11-16T00:00:00Z",
        summary_revision=2, confirmed_revision=2, research_status="complete",
        research_revision=2,
    ).model_dump(mode="json"))
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"major": "資訊管理系"},
        "fact_evidence": {"major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    edited = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "資訊管理系", "revise_field": "major"},
    )

    assert edited.status_code == 200
    assert edited.json()["summary_revision"] == 3
    assert edited.json()["pending_confirmation"] is True
    assert edited.json()["research_status"] == "stale"
    assert store.get_advisor_state(session_id)["research_revision"] is None


def test_summary_can_be_corrected_after_research_and_invalidates_results(advisor_client):
    client, store, session_id, _, agent = advisor_client
    facts = ProfileFacts(home_institution="中央大學", major="資管系")
    store.create_advisor_state(session_id, AdvisorState(
        phase="ready", draft={"facts": facts}, confirmed_facts=facts,
        confirmed_preferences=ConfirmedPreference(), confirmed_at="2026-11-16T00:00:00Z",
        summary_revision=2, confirmed_revision=2, research_status="complete",
        research_revision=2,
    ).model_dump(mode="json"))
    old_job = store.create_research_job(
        session_id,
        {
            "summary_revision": 2,
            "status": "awaiting_approval",
            "phase": "research",
        },
    )
    agent.proposals.append({
        "question": None, "question_field": None, "complete": True,
        "fact_updates": {"major": "資訊管理系"},
        "fact_evidence": {"major": "資訊管理系"},
        "preference_factors": [], "unresolved": [], "tool_call_count": 1,
    })
    edited = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "資訊管理系", "revise_field": "major"},
    )

    assert edited.status_code == 200
    assert edited.json()["phase"] == "review"
    assert edited.json()["summary_revision"] == 3
    assert edited.json()["research_status"] == "stale"
    saved = store.get_advisor_state(session_id)
    assert saved["research_revision"] is None
    assert saved["pending_field"] is None
    stale_job = store.get_research_job(session_id, old_job["job_id"])
    assert stale_job["status"] == "stale"
    assert stale_job["phase"] == "review"
    assert store.update_research_job(
        session_id, old_job["job_id"], {"status": "running", "progress": 1}
    )["status"] == "stale"


def test_language_adapter_redacts_before_ner_and_omits_pii_text(monkeypatch):
    calls = []
    closed = []

    class FakeClient:
        def recognize_pii_entities(self, documents, **kwargs):
            calls.append(("pii", documents, kwargs))
            return [
                SimpleNamespace(
                    is_error=False,
                    redacted_text="我是 [PERSON]，喜歡日本。",
                    entities=[
                        SimpleNamespace(category="Person", offset=3, length=4, text="Ray Lee")
                    ],
                )
            ]

        def recognize_entities(self, documents, **kwargs):
            calls.append(("ner", documents, kwargs))
            return [
                SimpleNamespace(
                    is_error=False,
                    entities=[
                        SimpleNamespace(
                            category="Location", offset=12, length=2, text="日本"
                        ),
                        SimpleNamespace(
                            category="Person", offset=3, length=8, text="[PERSON]"
                        ),
                    ],
                )
            ]

        def close(self):
            closed.append(True)

    settings = Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(language, "_create_client", lambda _: FakeClient())

    result = language.AzureLanguageAnalyzer().analyze("我是 Ray Lee，喜歡日本。")

    assert calls[0][0:2] == ("pii", ["我是 Ray Lee，喜歡日本。"])
    assert calls[0][2]["disable_service_logs"] is True
    assert calls[1][0:2] == ("ner", ["我是 [PERSON]，喜歡日本。"])
    assert calls[1][2]["disable_service_logs"] is True
    assert result["entities"] == [
        {"text": "日本", "category": "Location", "offset": 12, "length": 2}
    ]
    assert result["pii_entities"] == [
        {"category": "Person", "offset": 3, "length": 4}
    ]
    assert "Ray Lee" not in str(result)
    assert closed == [True]


def test_language_adapter_keeps_study_details_but_masks_direct_identifiers(monkeypatch):
    raw = "資管系 學士 2027年 王小明 0912-000-000"
    seen_by_ner = []

    class FakeClient:
        def recognize_pii_entities(self, documents, **kwargs):
            return [SimpleNamespace(
                is_error=False,
                redacted_text="資管系 ** ***** *** ************",
                entities=[
                    SimpleNamespace(category="Organization", offset=4, length=2, text="學士"),
                    SimpleNamespace(category="Date", offset=7, length=5, text="2027年"),
                    SimpleNamespace(category="Person", offset=13, length=3, text="王小明"),
                    SimpleNamespace(category="PhoneNumber", offset=17, length=12, text="0912-000-000"),
                ],
            )]

        def recognize_entities(self, documents, **kwargs):
            seen_by_ner.extend(documents)
            return [SimpleNamespace(is_error=False, entities=[])]

        def close(self):
            pass

    monkeypatch.setattr(config, "get_settings", lambda: Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    ))
    monkeypatch.setattr(language, "_create_client", lambda _: FakeClient())

    result = language.AzureLanguageAnalyzer().analyze(raw)

    assert result["redacted_text"] == "資管系 學士 2027年 *** ************"
    assert seen_by_ner == [result["redacted_text"]]
    assert "王小明" not in str(result)
    assert "0912-000-000" not in str(result)


def test_language_adapter_keeps_degree_person_type_but_masks_person(monkeypatch):
    class FakeClient:
        def recognize_pii_entities(self, documents, **kwargs):
            return [SimpleNamespace(
                is_error=False,
                redacted_text="** ***",
                entities=[
                    SimpleNamespace(category="PersonType", offset=0, length=2, text="學士"),
                    SimpleNamespace(category="Person", offset=3, length=3, text="王小明"),
                ],
            )]

        def recognize_entities(self, documents, **kwargs):
            return [SimpleNamespace(is_error=False, entities=[])]

        def close(self):
            pass

    monkeypatch.setattr(config, "get_settings", lambda: Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    ))
    monkeypatch.setattr(language, "_create_client", lambda _: FakeClient())

    result = language.AzureLanguageAnalyzer().analyze("學士 王小明")

    assert result["redacted_text"] == "學士 ***"
    assert "王小明" not in str(result)


def test_language_adapter_preserves_organizations_but_masks_person(monkeypatch):
    calls = []

    class FakeClient:
        def recognize_pii_entities(self, documents, **kwargs):
            calls.append(("pii", documents, kwargs))
            return [SimpleNamespace(
                is_error=False,
                redacted_text="****，***，***",
                entities=[
                    SimpleNamespace(category="Organization", offset=0, length=4, text="中央大學"),
                    SimpleNamespace(category="Organization", offset=5, length=3, text="台積電"),
                    SimpleNamespace(category="Person", offset=9, length=3, text="王小明"),
                ],
            )]

        def recognize_entities(self, documents, **kwargs):
            calls.append(("ner", documents, kwargs))
            return [SimpleNamespace(
                is_error=False,
                entities=[
                    SimpleNamespace(category="Organization", offset=0, length=4, text="中央大學"),
                    SimpleNamespace(category="Organization", offset=5, length=3, text="台積電"),
                    SimpleNamespace(category="Person", offset=9, length=3, text="王小明"),
                ],
            )]

        def close(self):
            pass

    settings = Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(language, "_create_client", lambda _: FakeClient())

    result = language.AzureLanguageAnalyzer().analyze("中央大學，台積電，王小明")

    assert result["redacted_text"] == "中央大學，台積電，***"
    assert result["entities"] == [
        {"text": "中央大學", "category": "Organization", "offset": 0, "length": 4},
        {"text": "台積電", "category": "Organization", "offset": 5, "length": 3},
    ]
    assert "王小明" not in str(result)
    assert calls[1][0:2] == ("ner", ["中央大學，台積電，***"])
    assert calls[0][2]["string_index_type"] == "UnicodeCodePoint"


def test_organization_span_does_not_override_an_overlapping_person_mask():
    entity = SimpleNamespace(category="Organization", offset=0, length=3, text="NCU")
    person = SimpleNamespace(category="Person", offset=0, length=3, text="NCU")

    assert language._restore_non_identifying_spans("NCU", "***", [entity]) == "NCU"
    assert language._restore_non_identifying_spans("NCU", "***", [entity, person]) == "***"


def test_national_id_mask_stays_while_general_date_is_visible():
    entities = [
        SimpleNamespace(category="TWNationalID", offset=0, length=10, text="A000000000"),
        SimpleNamespace(category="Date", offset=11, length=4, text="2027"),
    ]

    assert language._restore_non_identifying_spans(
        "A000000000 2027", "********** ****", entities
    ) == "********** 2027"


def test_foundry_adapter_uses_one_function_proposal_and_deletes_conversation(
    monkeypatch,
):
    pytest.importorskip("azure.ai.projects")
    pytest.importorskip("azure.identity")
    pytest.importorskip("openai")
    calls = []
    returned = {
        "question": "你的科系是什麼？",
        "question_field": "major",
        "complete": False,
        "fact_updates": {"major": "資管"},
        "preference_factors": [],
        "unresolved": [],
        "tool_call_count": 1,
    }

    class FakeConversations:
        def create(self):
            return SimpleNamespace(id="conversation-test")

        def delete(self, **kwargs):
            calls.append(("delete_conversation", kwargs))

    class FakeResponses:
        def create(self, **kwargs):
            calls.append(("response", kwargs))
            if len([item for item in calls if item[0] == "response"]) > 1:
                raise AssertionError("Agent requires a function call; no follow-up request is valid")
            return SimpleNamespace(
                output=[
                    SimpleNamespace(
                        type="function_call",
                        name="propose_advisor_turn",
                        arguments=json.dumps(returned),
                        call_id="call-test",
                    )
                ]
            )

    class FakeProject:
        agents = SimpleNamespace()

        def __init__(self):
            self.agents.create_version = lambda **kwargs: (
                calls.append(("create_agent", kwargs))
                or SimpleNamespace(name="exangent-advisor", version="1")
            )

        def get_openai_client(self, **kwargs):
            calls.append(("openai_client", kwargs))
            return SimpleNamespace(
                conversations=FakeConversations(), responses=FakeResponses()
            )

        def close(self):
            calls.append(("close_project", {}))

    fake_project = FakeProject()
    settings = Settings.model_construct(
        azure_enabled=True,
        azure_foundry_project_endpoint="https://foundry.example.test/api/projects/demo",
        azure_chat_deployment="chat-test",
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    import azure.ai.projects
    import azure.identity

    monkeypatch.setattr(azure.ai.projects, "AIProjectClient", lambda **kwargs: fake_project)
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: object())

    adapter = foundry_agent.FoundryAdvisorAgent()
    proposal = adapter.next_turn(
        [{"role": "user", "content": "我是 [PERSON]"}],
        {"facts": {}, "preferences": {}},
    )
    adapter.close()

    assert proposal["question_field"] == "major"
    assert [item[0] for item in calls].count("response") == 1
    create_call = next(item[1] for item in calls if item[0] == "create_agent")
    definition = create_call["definition"]
    assert definition.tool_choice == "required"
    assert definition.tools[0].name == "propose_advisor_turn"
    allowed_slots = {
        "home_institution", "degree", "year", "departure_year", "major",
        "language_tests", "language_levels", "nationality",
        "term", "preferences",
    }
    properties = definition.tools[0].parameters["properties"]
    assert "one question mark" in properties["question"]["description"]
    assert "max_question_marks" in definition.instructions
    assert set(properties["question_field"]["enum"]) == allowed_slots | {None}
    assert set(properties["clear_fields"]["items"]["enum"]) == allowed_slots
    assert set(properties["unresolved"]["items"]["enum"]) == allowed_slots
    fact_properties = properties["fact_updates"]["properties"]
    assert set(fact_properties) == allowed_slots - {"preferences"}
    assert fact_properties["degree"]["type"] == "string"
    assert fact_properties["year"]["type"] == "integer"
    assert properties["fact_updates"]["additionalProperties"] is False
    preference_item = properties["preference_factors"]["items"]
    assert set(preference_item["properties"]) == {
        "key", "value", "evidence", "negated", "confidence", "subjective",
    }
    assert "pending_preference_quotes" in properties
    assert "non_preference_quotes" in properties
    assert "clarified_preference_id" in properties
    assert set(preference_item["properties"]["key"]["enum"]) == {
        "destination", "regional_travel", "budget", "course_interest",
            "lifestyle", "transport", "climate", "other",
    }
    assert set(preference_item["required"]) == {"key", "value", "evidence"}
    first_response = next(
        item[1] for item in calls if item[0] == "response"
    )
    assert "[PERSON]" in first_response["input"]
    assert "Ray Lee" not in first_response["input"]
    assert any(item[0] == "delete_conversation" for item in calls)

