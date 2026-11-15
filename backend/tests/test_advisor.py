import json
from collections import deque
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from exangent import config
from exangent.adapters.azure import foundry_agent, language
from exangent.adapters.azure.foundry_agent import FoundryAgentUnavailable
from exangent.adapters.azure.language import LanguageServiceUnavailable
from exangent.adapters.store import Store
from exangent.api.main import app
from exangent.config import Settings
from exangent.domain.models import (
    AdvisorState,
    ConfirmedPreference,
    Evidence,
    MissingFieldPrompt,
    ProfileFacts,
    Requirement,
)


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
            return self.proposals.popleft()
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
    response = client.post(f"/api/sessions/{session_id}/advisor/turns", json={})
    assert response.status_code == 200
    return response.json()


def test_advisor_turn_starts_with_exactly_one_question(advisor_client):
    client, _, session_id, _, _ = advisor_client

    body = _start(client, session_id)

    assert body["phase"] == "intake"
    assert body["question"]
    assert body["question"].count("？") + body["question"].count("?") == 1
    assert body["draft"]["facts"]["home_institution"] == ""


def test_follow_up_answer_updates_confirmed_facts_and_finishes_interview(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    initial_facts = ProfileFacts(home_institution="Home University", grade=3.8, grade_scale="4.3")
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
            "fact_updates": {"nationality": "Canadian"},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "加拿大籍"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "follow_up"
    assert body["draft"]["facts"]["nationality"] == "Canadian"
    assert body["question_field"] == "term"
    assert "學期" in body["question"]

    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"term": "Spring 2027"},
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
    assert final["confirmed_facts"]["nationality"] == "Canadian"
    assert final["confirmed_facts"]["term"] == "Spring 2027"
    assert final["summary_revision"] == 3


def test_follow_up_keeps_missing_grade_scale_after_answering_another_field(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    facts = ProfileFacts(home_institution="Home University", grade=3.5)
    store.create_advisor_state(
        session_id,
        AdvisorState(
            phase="follow_up",
            pending_question="你的國籍或護照身份是什麼？",
            pending_field="nationality",
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["grade_scale", "nationality"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"nationality": "Canadian"},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "加拿大籍"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "follow_up"
    assert body["question_field"] == "grade_scale"
    assert "評分尺度" in body["question"]
    assert body["unresolved"] == ["grade_scale"]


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


def test_follow_up_retargets_missing_gpa_scale_after_grade_is_supplied(advisor_client):
    client, store, session_id, _language, agent = advisor_client
    requirement = Requirement(
        side="host",
        field="grade",
        operator="gte",
        value={"minimum": 3.0, "scale": "4.3"},
        evidence=Evidence(
            kind="host_web",
            title="Exchange Requirements",
            url="https://host.example.edu/eligibility",
            excerpt="GPA at least 3.0 on a 4.3 scale is required.",
        ),
    )
    prompt = MissingFieldPrompt(
        field="grade",
        candidate_id="school-1",
        question="你目前可提供的 GPA 或平均成績是多少？",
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
            pending_field="grade",
            pending_prompts=[prompt],
            draft={"facts": facts},
            confirmed_facts=facts,
            confirmed_preferences=ConfirmedPreference(),
            confirmed_at="2026-11-14T00:00:00Z",
            summary_revision=2,
            research_status="complete",
            research_revision=2,
            unresolved=["grade"],
        ).model_dump(mode="json"),
    )
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"grade": 3.5},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "GPA 3.5"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["phase"] == "follow_up"
    assert body["question_field"] == "grade_scale"
    assert "評分尺度" in body["question"]
    assert body["unresolved"] == ["grade_scale"]
    assert body["pending_prompts"][0]["field"] == "grade_scale"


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
    assert factor["confirmed"] is False
    assert body["draft"]["facts"]["grade"] is None
    assert body["phase"] == "intake"


def test_preference_draft_preserves_the_original_phrase_for_review(advisor_client):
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
    assert response.json()["draft"]["preference_draft"]["source_texts"] == [
        original_phrase
    ]


def test_skip_keeps_required_fact_unknown_and_revision_can_fill_it(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "你的 GPA 與滿分制是多少？",
            "question_field": "grade",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    assert client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "大三"}
    ).status_code == 200

    skipped = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    )
    assert skipped.status_code == 200
    assert skipped.json()["draft"]["facts"]["grade"] is None
    assert "grade" in skipped.json()["unresolved"]

    agent.proposals.append(
        {
            "question": "請提供語言考試成績，或確認沒有成績。",
            "question_field": "language_tests",
            "complete": False,
            "fact_updates": {"grade": 3.7, "grade_scale": "4.0"},
            "preference_factors": [],
            "unresolved": ["language_tests"],
            "tool_call_count": 1,
        }
    )
    revised = client.post(
        f"/api/sessions/{session_id}/advisor/turns",
        json={"answer": "GPA 3.7 / 4.0", "revise_field": "grade"},
    )
    assert revised.status_code == 200
    assert revised.json()["draft"]["facts"]["grade"] == 3.7
    assert revised.json()["draft"]["facts"]["grade_scale"] == "4.0"
    assert "language_tests" in revised.json()["unresolved"]
    assert revised.json()["history"][1]["skipped"] is True
    assert revised.json()["history"][1]["field"] == "grade"
    assert revised.json()["history"][2]["revised_field"] == "grade"
    assert revised.json()["history"][2]["redacted_answer"] == "GPA 3.7 / 4.0"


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


def test_missing_gpa_and_language_scores_stay_unresolved_when_skipped(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": "你的 GPA 是多少？",
            "question_field": "grade",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    assert client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "資管系"}
    ).status_code == 200
    agent.proposals.append(
        {
            "question": "你有托福、雅思或其他英檢成績嗎？",
            "question_field": "language_tests",
            "complete": False,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": ["grade"],
            "tool_call_count": 1,
        }
    )
    skipped = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"skip": True}
    ).json()
    assert skipped["draft"]["facts"]["grade"] is None
    assert skipped["draft"]["facts"]["language_tests"] == []
    assert set(skipped["unresolved"]) >= {"grade", "language_tests"}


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
            "unresolved": ["grade", "language_tests"],
            "tool_call_count": 1,
        }
    )
    completed = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "中大"}
    )
    assert completed.status_code == 200
    assert completed.json()["phase"] == "review"

    summary = {
        "expected_revision": 0,
        "facts": {
            "home_institution": "國立中央大學",
            "degree": "Bachelor",
            "year": 3,
            "major": "資管",
            "grade": None,
            "grade_scale": "",
            "language_tests": [],
            "nationality": "",
            "term": "",
        },
        "preferences": {
            "factors": [
                {
                    "key": "regional_travel",
                    "value": "鄰近國家",
                    "evidence": "附近國家",
                    "negated": False,
                    "confidence": None,
                    "confirmed": True,
                }
            ]
        },
    }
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


def test_intake_cannot_continue_after_agent_moves_to_review(advisor_client):
    client, _, session_id, _, agent = advisor_client
    _start(client, session_id)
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
    assert client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "完成"}
    ).json()["phase"] == "review"

    response = client.post(
        f"/api/sessions/{session_id}/advisor/turns", json={"answer": "多補一段"}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "invalid_advisor_transition"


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

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "advisor_tool_call_limit_exceeded"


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
    assert body["phase"] == "review"
    assert agent.seen_histories == []
    turns = store.get_advisor_turns(session_id)
    assert turns[-1]["raw_text"] == "我是 Ray Lee，電話 0912345678。"
    assert turns[-1]["redacted_text"] is None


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
    assert body["phase"] == "review"
    assert "Ray Lee" not in str(agent.seen_histories)
    assert "0912345678" not in str(agent.seen_histories)
    assert body["draft"]["preference_draft"]["redacted_texts"] == [
        "我是 [PERSON]，電話 [PHONE]。"
    ]
    turns = store.get_advisor_turns(session_id)
    assert turns[-1]["raw_text"] == "我是 Ray Lee，電話 0912345678。"
    assert turns[-1]["redacted_text"] == "我是 [PERSON]，電話 [PHONE]。"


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
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {},
            "preference_factors": [],
            "unresolved": ["grade", "language_tests"],
            "tool_call_count": 1,
        }
    )
    client.post(f"/api/sessions/{session_id}/advisor/turns", json={"answer": "完成"})
    summary = {
        "expected_revision": 0,
        "facts": {
            "home_institution": "中大",
            "degree": "Bachelor",
            "year": 3,
            "major": "資管",
            "grade": None,
            "grade_scale": "",
            "language_tests": [],
            "nationality": "",
            "term": "",
        },
        "preferences": {"factors": []},
    }
    confirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    ).json()
    state = store.get_advisor_state(session_id)
    state["research_status"] = "complete"
    state["research_revision"] = confirmed["summary_revision"]
    store.save_advisor_state(session_id, state)

    summary["expected_revision"] = confirmed["summary_revision"]
    summary["facts"]["major"] = "資訊管理"
    edited = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    )

    assert edited.status_code == 200
    assert edited.json()["summary_revision"] == confirmed["summary_revision"] + 1
    assert edited.json()["research_status"] == "stale"
    assert store.get_advisor_state(session_id)["research_revision"] is None


def test_summary_can_be_corrected_after_research_and_invalidates_results(advisor_client):
    client, store, session_id, _, agent = advisor_client
    _start(client, session_id)
    agent.proposals.append(
        {
            "question": None,
            "question_field": None,
            "complete": True,
            "fact_updates": {"home_institution": "中大"},
            "preference_factors": [],
            "unresolved": [],
            "tool_call_count": 1,
        }
    )
    client.post(f"/api/sessions/{session_id}/advisor/turns", json={"answer": "中大"})
    summary = {
        "expected_revision": 0,
        "facts": {
            "home_institution": "中大",
            "degree": "Bachelor",
            "year": 3,
            "major": "資管",
            "grade": None,
            "grade_scale": "",
            "language_tests": [],
            "nationality": "",
            "term": "",
        },
        "preferences": {"factors": []},
    }
    confirmed = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    ).json()
    state = store.get_advisor_state(session_id)
    state.update(
        {
            "phase": "ready",
            "research_status": "complete",
            "research_revision": confirmed["summary_revision"],
        }
    )
    store.save_advisor_state(session_id, state)
    old_job = store.create_research_job(
        session_id,
        {
            "summary_revision": confirmed["summary_revision"],
            "status": "awaiting_approval",
            "phase": "research",
        },
    )

    summary["expected_revision"] = confirmed["summary_revision"]
    summary["facts"]["major"] = "資訊管理"
    edited = client.put(
        f"/api/sessions/{session_id}/advisor/summary", json=summary
    )

    assert edited.status_code == 200
    assert edited.json()["phase"] == "review"
    assert edited.json()["summary_revision"] == confirmed["summary_revision"] + 1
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
            if len([item for item in calls if item[0] == "response"]) == 1:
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
            return SimpleNamespace(output=[])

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
    assert [item[0] for item in calls].count("response") == 2
    create_call = next(item[1] for item in calls if item[0] == "create_agent")
    definition = create_call["definition"]
    assert definition.tool_choice == "required"
    assert definition.tools[0].name == "propose_advisor_turn"
    first_response = next(
        item[1] for item in calls if item[0] == "response"
    )
    assert "[PERSON]" in first_response["input"]
    assert "Ray Lee" not in first_response["input"]
    assert any(item[0] == "delete_conversation" for item in calls)

