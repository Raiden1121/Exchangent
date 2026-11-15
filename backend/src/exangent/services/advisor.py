"""Interview orchestration, privacy boundary, and confirmed-summary workflow."""

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from exangent.adapters.azure.foundry_agent import (
    FoundryAgentUnavailable,
    FoundryToolCallLimitExceeded,
)
from exangent.adapters.azure.language import LanguageServiceUnavailable
from exangent.adapters.store import AdvisorConcurrencyError, Store
from exangent.domain.eligibility import refresh_missing_requirement_prompts
from exangent.domain.models import (
    AdvisorAgentProposal,
    AdvisorDraft,
    AdvisorServiceError,
    AdvisorState,
    AdvisorSummaryRequest,
    AdvisorTurnHistory,
    AdvisorTurnRequest,
    ConfirmedPreference,
    MissingFieldPrompt,
    NamedEntity,
    ProfileFacts,
)


class AdvisorRequestError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AdvisorService:
    def __init__(
        self,
        store: Store,
        language_analyzer: Any,
        foundry_agent: Any,
        *,
        max_turns: int = 20,
        max_tool_calls: int = 1,
    ) -> None:
        self.store = store
        self.language_analyzer = language_analyzer
        self.foundry_agent = foundry_agent
        self.max_turns = max_turns
        self.max_tool_calls = max_tool_calls

    def turn(self, session_id: str, request: AdvisorTurnRequest) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            state_data = self.store.create_advisor_state(
                session_id,
                self._state_with_opening_question().model_dump(mode="json"),
            )
        state = AdvisorState.model_validate(state_data)

        if request.answer is None and not request.skip and request.revise_field is None:
            return self._response(state)
        is_follow_up = state.phase == "follow_up"
        if state.phase not in {"intake", "follow_up"} or state.pending_question is None:
            raise AdvisorRequestError(
                "invalid_advisor_transition",
                "The interview is no longer accepting answers.",
                409,
            )
        if (is_follow_up and state.follow_up_turn_count >= 5 and not state.pending_prompts) or (
            not is_follow_up and state.turn_count >= self.max_turns
        ):
            raise AdvisorRequestError(
                "advisor_turn_limit_exceeded",
                "The interview turn limit has been reached.",
                409,
            )

        raw_text = request.answer
        redacted_text: str | None = None
        entities: list[NamedEntity] = []
        if request.skip:
            agent_user_text = f"[使用者略過欄位 {state.pending_field}]"
        else:
            try:
                result = self.language_analyzer.analyze(raw_text or "")
                redacted_text = result.get("redacted_text")
                if not isinstance(redacted_text, str):
                    raise LanguageServiceUnavailable("Azure Language returned no redacted answer.")
                entities = [
                    NamedEntity.model_validate(entity)
                    for entity in result.get("entities", [])
                    if isinstance(entity, dict)
                    and isinstance(entity.get("text"), str)
                    and entity["text"] in redacted_text
                    and entity.get("category") in {"Location", "Organization", "Skill"}
                ]
                agent_user_text = redacted_text
            except LanguageServiceUnavailable:
                return self._finish_unavailable_turn(
                    session_id,
                    state,
                    raw_text=raw_text,
                    redacted_text=None,
                    revised_field=request.revise_field,
                    skipped=False,
                    code="language_redaction_unavailable",
                    message="目前無法安全遮蔽個人資料；回答只保存在本機，未傳給 Agent。",
                )

        if request.revise_field:
            agent_user_text = (
                f"[使用者正在修正欄位 {request.revise_field}] {agent_user_text}"
            )
        history = self._agent_history(state, agent_user_text)
        try:
            proposed = self.foundry_agent.next_turn(
                history,
                {
                    "facts": state.draft.facts.model_dump(mode="json"),
                    "preferences": {
                        "factors": [
                            factor.model_dump(mode="json")
                            for factor in state.draft.preference_draft.factors
                        ],
                        "entities": [
                            entity.model_dump(mode="json")
                            for entity in state.draft.preference_draft.entities
                        ],
                        "unresolved": state.draft.preference_draft.unresolved,
                    },
                    "unresolved": state.unresolved,
                    "pending_field": state.pending_field,
                    "pending_prompts": [
                        prompt.model_dump(mode="json")
                        for prompt in state.pending_prompts
                    ],
                    "deferred_prompts": [
                        prompt.model_dump(mode="json")
                        for prompt in state.deferred_prompts
                    ],
                },
            )
            proposal = AdvisorAgentProposal.model_validate(proposed)
        except FoundryToolCallLimitExceeded as exc:
            raise AdvisorRequestError(
                "advisor_tool_call_limit_exceeded",
                "Agent requested more function calls than this interview allows.",
                502,
            ) from exc
        except FoundryAgentUnavailable:
            return self._finish_unavailable_turn(
                session_id,
                state,
                raw_text=raw_text,
                redacted_text=redacted_text,
                revised_field=request.revise_field,
                skipped=request.skip,
                code="foundry_agent_unavailable",
                message="目前無法使用 Foundry Agent；已保留本機草稿，請稍後再試。",
            )
        except (ValidationError, ValueError, TypeError) as exc:
            if isinstance(exc, AdvisorRequestError):
                raise
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "Agent returned a proposal that did not pass validation.",
                502,
            ) from exc
        if proposal.tool_call_count > self.max_tool_calls:
            raise AdvisorRequestError(
                "advisor_tool_call_limit_exceeded",
                "Agent requested more function calls than this interview allows.",
                502,
            )
        if not proposal.complete and not proposal.question_field:
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "An incomplete interview proposal must identify its next field.",
                502,
            )
        self._validate_proposal_scope(state, request, proposal)

        draft = state.draft.model_copy(deep=True)
        updated_fields = self._apply_fact_updates(draft.facts, proposal)
        factors = self._validated_factors(proposal, redacted_text, request.skip)
        draft.preference_draft.factors.extend(factors)
        if raw_text and factors:
            draft.preference_draft.source_texts.append(raw_text)
        if redacted_text:
            draft.preference_draft.redacted_texts.append(redacted_text)
        draft.preference_draft.entities.extend(entities)

        pending_prompts = (
            refresh_missing_requirement_prompts(state.pending_prompts, draft.facts)
            if is_follow_up and state.pending_prompts
            else []
        )
        deferred_prompts = (
            refresh_missing_requirement_prompts(state.deferred_prompts, draft.facts)
            if is_follow_up and state.deferred_prompts
            else list(state.deferred_prompts)
        )
        if request.skip and is_follow_up and state.pending_prompts:
            skipped_prompt = state.pending_prompts[0]
            skipped_key = self._requirement_prompt_key(skipped_prompt)
            skipped_prompts = [
                prompt
                for prompt in pending_prompts
                if self._requirement_prompt_key(prompt) == skipped_key
            ]
            if skipped_prompts:
                deferred_prompts = refresh_missing_requirement_prompts(
                    [*deferred_prompts, *skipped_prompts], draft.facts
                )
                pending_prompts = [
                    prompt
                    for prompt in pending_prompts
                    if self._requirement_prompt_key(prompt) != skipped_key
                ]
        deferred_fields = {prompt.field for prompt in deferred_prompts}

        unresolved = set(state.unresolved)
        unresolved.update(proposal.unresolved)
        unresolved.difference_update(updated_fields)
        unresolved.update(deferred_fields)
        if proposal.question_field and proposal.question_field != "preferences":
            unresolved.add(proposal.question_field)
        if request.skip and state.pending_field != "preferences":
            unresolved.add(state.pending_field or "unknown")
        if draft.facts.grade is not None and not draft.facts.grade_scale:
            unresolved.add("grade_scale")
        elif draft.facts.grade_scale:
            unresolved.discard("grade_scale")

        next_question = None if proposal.complete else proposal.question
        next_field = None if proposal.complete else proposal.question_field
        ignored_deferred_question = (
            is_follow_up and next_field is not None and next_field in deferred_fields
        )
        if ignored_deferred_question:
            next_question = None
            next_field = None
        phase = (
            ("ready" if proposal.complete else "follow_up")
            if is_follow_up
            else ("review" if proposal.complete else "intake")
        )
        if is_follow_up and (proposal.complete or ignored_deferred_question):
            remaining = sorted(
                field
                for field in unresolved
                if field in {
                    "nationality",
                    "term",
                    "year",
                    "grade",
                    "grade_scale",
                    "language_tests",
                    "language_levels",
                    "major",
                    "degree",
                }
                and field not in updated_fields
                and field not in deferred_fields
                and not (request.skip and field == state.pending_field)
            )
            if remaining:
                next_field = remaining[0]
                next_question = self._follow_up_question(next_field)
                phase = "follow_up"
            elif ignored_deferred_question:
                phase = "ready"
        if pending_prompts:
            pending_prompt = pending_prompts[0]
            unresolved.add(pending_prompt.field)
            next_field = pending_prompt.field
            next_question = pending_prompt.question
            phase = "follow_up"
        turn_count = state.turn_count + 1
        follow_up_turn_count = state.follow_up_turn_count + 1 if is_follow_up else state.follow_up_turn_count
        if not is_follow_up and not proposal.complete and turn_count >= self.max_turns:
            if next_field and next_field != "preferences":
                unresolved.add(next_field)
            phase = "review"
            next_question = None
            next_field = None
        if is_follow_up and follow_up_turn_count >= 5:
            if pending_prompts:
                deferred_prompts = refresh_missing_requirement_prompts(
                    [*deferred_prompts, *pending_prompts], draft.facts
                )
                unresolved.update(prompt.field for prompt in deferred_prompts)
                pending_prompts = []
            elif not proposal.complete and next_field and next_field != "preferences":
                unresolved.add(next_field)
            phase = "ready"
            next_question = None
            next_field = None

        confirmed_facts = state.confirmed_facts
        summary_revision = state.summary_revision
        research_status = state.research_status
        research_revision = state.research_revision
        confirmed_at = state.confirmed_at
        if is_follow_up and phase == "ready" and draft.facts != state.confirmed_facts:
            confirmed_facts = draft.facts.model_copy(deep=True)
            summary_revision += 1
            research_status = "complete"
            research_revision = summary_revision
            confirmed_at = datetime.now(UTC)

        new_state = state.model_copy(
            update={
                "phase": phase,
                "pending_question": next_question,
                "pending_field": next_field,
                "pending_prompts": pending_prompts if phase == "follow_up" else [],
                "deferred_prompts": deferred_prompts,
                "draft": draft,
                "history": [
                    *state.history,
                    self._history_entry(
                        state,
                        redacted_text=redacted_text,
                        skipped=request.skip,
                        revised_field=request.revise_field,
                        next_question=next_question,
                    ),
                ],
                "unresolved": sorted(unresolved),
                "turn_count": turn_count,
                "follow_up_turn_count": follow_up_turn_count,
                "confirmed_facts": confirmed_facts,
                "summary_revision": summary_revision,
                "confirmed_at": confirmed_at,
                "research_status": research_status,
                "research_revision": research_revision,
                "agent_status": "available",
                "service_error": None,
            },
            deep=True,
        )
        self._persist_turn(
            session_id,
            state,
            new_state,
            raw_text=raw_text,
            redacted_text=redacted_text,
            skipped=request.skip,
            next_question=next_question,
        )
        return self._response(new_state)

    def confirm_summary(self, session_id: str, request: AdvisorSummaryRequest) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError(
                "invalid_advisor_transition",
                "Complete the interview before confirming a summary.",
                409,
            )
        state = AdvisorState.model_validate(state_data)
        can_correct_confirmed_summary = (
            state.confirmed_at is not None
            and state.phase in {"research", "follow_up", "ready"}
        )
        if state.phase != "review" and not can_correct_confirmed_summary:
            raise AdvisorRequestError(
                "invalid_advisor_transition",
                "Complete the interview before confirming a summary.",
                409,
            )
        if request.expected_revision != state.summary_revision:
            raise AdvisorRequestError(
                "stale_summary_revision",
                "The summary changed after it was loaded. Reload it before confirming.",
                409,
            )

        preferences = ConfirmedPreference.model_validate(request.preferences)
        changed = (
            state.confirmed_facts != request.facts
            or state.confirmed_preferences != preferences
        )
        first_confirmation = state.confirmed_at is None
        revision = state.summary_revision + 1 if changed or first_confirmation else state.summary_revision
        research_status = state.research_status
        research_revision = state.research_revision
        if changed and state.confirmed_at is not None:
            research_status = "stale"
            research_revision = None
        confirmed_at = datetime.now(UTC) if changed or state.confirmed_at is None else state.confirmed_at
        phase = "review" if changed and state.confirmed_at is not None else state.phase
        new_state = state.model_copy(
            update={
                "phase": phase,
                "pending_question": None if phase == "review" else state.pending_question,
                "pending_field": None if phase == "review" else state.pending_field,
                "pending_prompts": [] if phase == "review" else state.pending_prompts,
                "deferred_prompts": [] if phase == "review" else state.deferred_prompts,
                "draft": AdvisorDraft(
                    facts=request.facts,
                    preference_draft=state.draft.preference_draft,
                ),
                "confirmed_facts": request.facts,
                "confirmed_preferences": preferences,
                "confirmed_at": confirmed_at,
                "summary_revision": revision,
                "research_status": research_status,
                "research_revision": research_revision,
            },
            deep=True,
        )
        try:
            self.store.save_advisor_state(
                session_id,
                new_state.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "stale_summary_revision",
                "The summary changed after it was loaded. Reload it before confirming.",
                409,
            ) from exc
        if changed and state.confirmed_at is not None:
            self.store.invalidate_research_jobs(session_id, revision)
        return self._response(new_state)

    def _state_with_opening_question(self) -> AdvisorState:
        return AdvisorState(
            phase="intake",
            pending_question="你目前就讀哪一所大學？",
            pending_field="home_institution",
        )

    def _agent_history(
        self, state: AdvisorState, current_text: str
    ) -> list[dict[str, str]]:
        history: list[dict[str, str]] = []
        for turn in state.history:
            history.append({"role": "assistant", "content": turn.question})
            if turn.skipped:
                content = f"[使用者略過欄位 {turn.field}]"
            else:
                content = turn.redacted_answer or "[回答已保留在本機，無可用的遮蔽文字]"
                if turn.revised_field:
                    content = f"[修正欄位 {turn.revised_field}] {content}"
            history.append({"role": "user", "content": content})
        if state.pending_question:
            history.append({"role": "assistant", "content": state.pending_question})
        history.append({"role": "user", "content": current_text})
        return history

    def _validate_proposal_scope(
        self,
        state: AdvisorState,
        request: AdvisorTurnRequest,
        proposal: AdvisorAgentProposal,
    ) -> None:
        updates = proposal.fact_updates.model_dump(exclude_none=True)
        target_field = request.revise_field or state.pending_field
        allowed = {
            "grade": {"grade", "grade_scale"},
            "language_tests": {"language_tests"},
            "preferences": set(),
        }.get(target_field, {target_field} if target_field else set())
        if not set(updates).issubset(allowed):
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "Agent proposed facts outside the field being answered.",
                502,
            )
        if request.skip and (updates or proposal.preference_factors):
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "A skipped answer cannot update applicant facts or preferences.",
                502,
            )

    def _apply_fact_updates(
        self, facts: ProfileFacts, proposal: AdvisorAgentProposal
    ) -> set[str]:
        updates = proposal.fact_updates.model_dump(exclude_none=True)
        if not updates:
            return set()
        merged = facts.model_dump()
        merged.update(updates)
        validated = ProfileFacts.model_validate(merged)
        for name in validated.__class__.model_fields:
            setattr(facts, name, getattr(validated, name))
        return set(updates)

    def _validated_factors(
        self,
        proposal: AdvisorAgentProposal,
        redacted_text: str | None,
        skipped: bool,
    ) -> list[Any]:
        if skipped:
            return []
        factors = []
        for factor in proposal.preference_factors:
            if not factor.evidence or not redacted_text or factor.evidence not in redacted_text:
                raise AdvisorRequestError(
                    "invalid_advisor_proposal",
                    "Agent preference evidence must quote the current redacted answer.",
                    502,
                )
            factors.append(factor.model_copy(update={"confirmed": False}))
        return factors

    def _finish_unavailable_turn(
        self,
        session_id: str,
        state: AdvisorState,
        *,
        raw_text: str | None,
        redacted_text: str | None,
        revised_field: str | None,
        skipped: bool,
        code: str,
        message: str,
    ) -> dict[str, Any]:
        unresolved = set(state.unresolved)
        if state.pending_field and state.pending_field != "preferences":
            unresolved.add(state.pending_field)
        draft = state.draft.model_copy(deep=True)
        if redacted_text:
            draft.preference_draft.redacted_texts.append(redacted_text)
        follow_up = state.phase == "follow_up"
        next_question = state.pending_question if follow_up else None
        new_state = state.model_copy(
            update={
                "phase": state.phase if follow_up else "review",
                "pending_question": next_question,
                "pending_field": state.pending_field if follow_up else None,
                "draft": draft,
                "history": [
                    *state.history,
                    self._history_entry(
                        state,
                        redacted_text=redacted_text,
                        skipped=skipped,
                        revised_field=revised_field,
                        next_question=next_question,
                    ),
                ],
                "unresolved": sorted(unresolved),
                "turn_count": state.turn_count + 1,
                "follow_up_turn_count": state.follow_up_turn_count + (1 if follow_up else 0),
                "agent_status": "unavailable",
                "service_error": AdvisorServiceError(code=code, message=message),
            },
            deep=True,
        )
        self._persist_turn(
            session_id,
            state,
            new_state,
            raw_text=raw_text,
            redacted_text=redacted_text,
            skipped=skipped,
            next_question=next_question,
        )
        return self._response(new_state)

    @staticmethod
    def _follow_up_question(field: str) -> str:
        questions = {
            "nationality": "你的國籍或護照身份是什麼？",
            "term": "你預計申請哪一個交換學期？",
            "year": "你預計出發時會是大學幾年級？",
            "grade": "你目前可提供的 GPA 或平均成績是多少？",
            "grade_scale": "你的成績使用哪一種滿分或評分尺度？",
            "language_tests": "你有符合頁面要求的英語檢定成績嗎？",
            "language_levels": "你目前可直接確認的 CEFR 語言級別與語言是什麼？",
            "major": "你的主修科系是什麼？",
            "degree": "你目前就讀的學位類別是什麼？",
        }
        return questions[field]

    @staticmethod
    def _requirement_prompt_key(prompt: MissingFieldPrompt) -> tuple[str, str]:
        requirement_key = (
            prompt.requirement.model_dump_json() if prompt.requirement is not None else ""
        )
        return prompt.candidate_id, requirement_key

    def _history_entry(
        self,
        state: AdvisorState,
        *,
        redacted_text: str | None,
        skipped: bool,
        revised_field: str | None,
        next_question: str | None,
    ) -> AdvisorTurnHistory:
        return AdvisorTurnHistory(
            question=state.pending_question or "",
            redacted_answer=redacted_text,
            skipped=skipped,
            field=state.pending_field or "home_institution",
            revised_field=revised_field,
            next_question=next_question,
        )

    def _persist_turn(
        self,
        session_id: str,
        prior_state: AdvisorState,
        new_state: AdvisorState,
        *,
        raw_text: str | None,
        redacted_text: str | None,
        skipped: bool,
        next_question: str | None,
    ) -> None:
        try:
            self.store.save_advisor_turn(
                session_id,
                {
                    "question": prior_state.pending_question or "",
                    "raw_text": raw_text,
                    "redacted_text": redacted_text,
                    "skipped": skipped,
                    "field": prior_state.pending_field or "unknown",
                    "next_question": next_question,
                },
                new_state.model_dump(mode="json"),
                expected_turn_count=prior_state.turn_count,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn",
                "Another answer was saved first. Reload the interview before continuing.",
                409,
            ) from exc

    def _response(self, state: AdvisorState) -> dict[str, Any]:
        return {
            "phase": state.phase,
            "question": state.pending_question,
            "question_field": state.pending_field,
            "pending_prompts": [
                prompt.model_dump(mode="json") for prompt in state.pending_prompts
            ],
            "deferred_prompts": [
                prompt.model_dump(mode="json") for prompt in state.deferred_prompts
            ],
            "draft": state.draft.model_dump(mode="json"),
            "history": [turn.model_dump(mode="json") for turn in state.history],
            "unresolved": state.unresolved,
            "turn_count": state.turn_count,
            "summary_revision": state.summary_revision,
            "confirmed_at": state.confirmed_at.isoformat() if state.confirmed_at else None,
            "confirmed_facts": (
                state.confirmed_facts.model_dump(mode="json")
                if state.confirmed_facts is not None
                else None
            ),
            "confirmed_preferences": (
                state.confirmed_preferences.model_dump(mode="json")
                if state.confirmed_preferences is not None
                else None
            ),
            "research_status": state.research_status,
            "agent_status": state.agent_status,
            "service_error": (
                state.service_error.model_dump(mode="json")
                if state.service_error is not None
                else None
            ),
        }
