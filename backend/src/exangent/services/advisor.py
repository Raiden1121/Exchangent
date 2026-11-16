"""Interview orchestration, privacy boundary, and confirmed-summary workflow."""

import logging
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

_INTRO_CORE_FIELDS = ("home_institution", "major", "degree", "year")
_EXPLICIT_DEGREES = {
    "學士": "學士", "學士班": "學士",
    "碩士": "碩士", "碩士班": "碩士",
    "博士": "博士", "博士班": "博士",
}
_FOUNDRY_ERROR_MESSAGES = {
    "permission": "Foundry 專案權限不足，請確認帳號的 Agent 權限後重試。",
    "authentication": "Foundry 登入憑證無法使用，請重新登入 Azure 後重試。",
    "quota": "Foundry 目前達到使用限制，請稍後重試。",
    "configuration": "Foundry 專案或模型連線無法使用，請檢查設定後重試。",
}
logger = logging.getLogger(__name__)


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
        else:
            state_data = self.store.recover_failed_advisor_turn(session_id) or state_data
        state = AdvisorState.model_validate(state_data)

        if request.answer is None and not request.skip and request.revise_field is None and not request.retry:
            return self._response(state)
        if request.retry:
            pending = self.store.get_pending_advisor_turn(session_id)
            if (
                pending is None
                or pending["expected_turn_count"] != state.turn_count
                or pending["question"] != state.pending_question
                or pending["field"] != state.pending_field
                or (not pending["skipped"] and not pending["raw_text"])
            ):
                raise AdvisorRequestError(
                    "pending_answer_unavailable", "沒有可重試的回答，請重新輸入。", 409
                )
            request = AdvisorTurnRequest(
                answer=pending["raw_text"],
                skip=bool(pending["skipped"]),
                revise_field=pending["revise_field"],
            )
        elif request.revise_field and not state.revision_mode:
            resume_phase = state.phase if state.phase in {"intake", "follow_up"} else None
            state = state.model_copy(
                update={
                    "phase": "intake",
                    "pending_question": self._revision_question(request.revise_field),
                    "pending_field": request.revise_field,
                    "revision_mode": True,
                    "resume_question": state.pending_question if resume_phase else None,
                    "resume_field": state.pending_field if resume_phase else None,
                    "resume_phase": resume_phase,
                    "pending_confirmation": state.pending_confirmation or state.confirmed_at is not None,
                },
                deep=True,
            )
        is_follow_up = state.phase == "follow_up"
        if state.phase not in {"intake", "follow_up"} or state.pending_question is None:
            raise AdvisorRequestError(
                "invalid_advisor_transition",
                "The interview is no longer accepting answers.",
                409,
            )
        if (is_follow_up and state.follow_up_turn_count >= 5 and not state.pending_prompts) or (
            not is_follow_up and not state.revision_mode and state.turn_count >= self.max_turns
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
        proposal_repair_used = False
        agent_context = self._question_context(state, request.skip)
        for attempt in range(2):
            proposed: Any = None
            proposal: AdvisorAgentProposal | None = None
            validation_stage = "structure"
            try:
                proposed = self.foundry_agent.next_turn(history, agent_context)
                if isinstance(proposed, dict) and proposed.get("complete") is True:
                    has_question = (
                        isinstance(proposed.get("question"), str)
                        and bool(proposed["question"].strip())
                    )
                    if has_question and proposed.get("question_field"):
                        logger.warning("Advisor proposal normalized: reason=complete_with_question")
                        proposed = {**proposed, "complete": False}
                    elif not has_question and proposed.get("question_field"):
                        logger.warning("Advisor proposal normalized: reason=stale_question_field")
                        proposed = {**proposed, "question": None, "question_field": None}
                proposal = AdvisorAgentProposal.model_validate(proposed)
                if proposal.tool_call_count > self.max_tool_calls:
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text,
                        redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="invalid_advisor_proposal",
                        message="Agent 回應無法整理成可靠的申請資料，請重試這一題。",
                        stage="structure", reason="tool_call_limit",
                    )
                if (
                    state.pending_field == "degree"
                    and not request.skip
                    and not proposal.fact_updates.degree
                    and "degree" not in proposal.clear_fields
                ):
                    explicit_degree = (redacted_text or "").strip().rstrip("。.!！?？").strip()
                    if explicit_degree in _EXPLICIT_DEGREES:
                        proposal.fact_updates.degree = _EXPLICIT_DEGREES[explicit_degree]
                validation_stage = "scope"
                self._validate_proposal_scope(state, request, proposal)
                draft = state.draft.model_copy(deep=True)
                validation_stage = "facts"
                updated_fields = self._apply_fact_updates(draft.facts, proposal)
                validation_stage = "evidence"
                factors = self._validated_factors(proposal, redacted_text, request.skip)
                break
            except FoundryToolCallLimitExceeded:
                return self._finish_unavailable_turn(
                    session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="advisor_tool_call_limit_exceeded",
                    message="Agent 回應未完成，請重試這一題。",
                )
            except FoundryAgentUnavailable as exc:
                return self._finish_unavailable_turn(
                    session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="foundry_agent_unavailable",
                    message=_FOUNDRY_ERROR_MESSAGES.get(
                        exc.category, "Foundry Agent 暫時無法回應，請稍後重試。"
                    ),
                )
            except (AdvisorRequestError, ValidationError, ValueError, TypeError):
                if validation_stage == "scope":
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text,
                        redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="invalid_advisor_proposal",
                        message="Agent 回應無法整理成可靠的申請資料，請重試這一題。",
                        stage="scope", reason="out_of_scope_fact",
                    )
                reason = (
                    "invalid_fact_or_evidence" if proposal is not None
                    else self._proposal_repair_reason(proposed)
                )
                logger.warning(
                    "Advisor proposal rejected: stage=%s reason=%s",
                    validation_stage, reason,
                )
                if attempt == 0:
                    proposal_repair_used = True
                    agent_context = self._question_context(state, request.skip)
                    agent_context["proposal_repair"] = {
                        "reason": reason,
                        "regenerate_full_proposal": True,
                    }
                    continue
                return self._finish_unavailable_turn(
                    session_id, state, raw_text=raw_text,
                    redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="invalid_advisor_proposal",
                    message="Agent 回應無法整理成可靠的申請資料，請重試這一題。",
                    stage=validation_stage, reason=reason,
                )
        replaced_keys = set(proposal.remove_preference_keys)
        if state.revision_mode and state.pending_field == "preferences":
            replaced_keys.update(factor.key for factor in factors)
        if replaced_keys:
            draft.preference_draft.factors = [
                factor for factor in draft.preference_draft.factors
                if factor.key not in replaced_keys
            ]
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
        cleared_without_replacement = set(proposal.clear_fields) - set(
            proposal.fact_updates.model_dump(exclude_none=True)
        )
        unresolved.difference_update(updated_fields - cleared_without_replacement)
        unresolved.update(cleared_without_replacement)
        unresolved.update(deferred_fields)
        if request.skip and state.pending_field not in {"preferences", "introduction"}:
            unresolved.add(state.pending_field or "unknown")
        if draft.facts.grade is not None and not draft.facts.grade_scale:
            unresolved.add("grade_scale")
        elif draft.facts.grade_scale:
            unresolved.discard("grade_scale")

        skipped_fields = {turn.field for turn in state.history if turn.skipped}
        if request.skip and state.pending_field is not None:
            skipped_fields.add(state.pending_field)
        missing_core = (
            self._missing_core_fields(draft.facts, skipped_fields)
            if self._uses_intro_flow(state) and not is_follow_up else []
        )
        if self._uses_intro_flow(state) and not state.revision_mode:
            unresolved.update(missing_core)
            unresolved.difference_update(
                field for field, value in draft.facts.model_dump().items()
                if value not in (None, "", [])
            )
        remaining_follow_up = (
            sorted(
                field for field in unresolved
                if field in {
                    "nationality", "term", "year", "grade", "grade_scale",
                    "language_tests", "language_levels", "major", "degree",
                }
                and field not in updated_fields
                and field not in deferred_fields
                and field not in skipped_fields
                and (
                    field in {"language_tests", "language_levels"}
                    or getattr(draft.facts, field) in (None, "", [])
                )
            )
            if is_follow_up else []
        )
        can_continue = (
            (self._uses_intro_flow(state) or is_follow_up)
            and not state.revision_mode
            and not pending_prompts
            and not (
                is_follow_up
                and proposal.question_field in deferred_fields
                and not remaining_follow_up
            )
            and not (
                (is_follow_up and state.follow_up_turn_count + 1 >= 5)
                or (not is_follow_up and state.turn_count + 1 >= self.max_turns)
            )
        )
        if can_continue:
            issue = self._question_issue(
                proposal, draft.facts, skipped_fields, missing_core,
                remaining_follow_up, state.pending_question,
            )
            if issue:
                logger.warning(
                    "Advisor proposal rejected: stage=question_validation reason=%s",
                    issue,
                )
                if proposal_repair_used:
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text,
                        redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="invalid_advisor_proposal",
                        message="Agent 無法產生可靠的下一題，請重試上次回答。",
                        stage="question_validation", reason=issue,
                    )
                repair_context = self._question_context(state.model_copy(update={"draft": draft}), request.skip)
                repair_context["question_repair"] = {
                    "reason": issue,
                    "accepted_fact_fields": sorted(updated_fields),
                    "only_rewrite_question": True,
                    "allowed_question_fields": missing_core or remaining_follow_up,
                    "max_question_marks": 1,
                }
                repair_context["remaining_follow_up_fields"] = remaining_follow_up
                repair_reason = "invalid_structure"
                try:
                    repaired = AdvisorAgentProposal.model_validate(
                        self.foundry_agent.next_turn(history, repair_context)
                    )
                    if repaired.tool_call_count > self.max_tool_calls:
                        repair_reason = "tool_call_limit"
                    elif (
                        repaired.fact_updates.model_dump(exclude_none=True)
                        or repaired.preference_factors
                        or repaired.clear_fields
                        or repaired.remove_preference_keys
                    ):
                        repair_reason = "repair_changed_data"
                    else:
                        repair_reason = self._question_issue(
                            repaired, draft.facts, skipped_fields, missing_core,
                            remaining_follow_up, state.pending_question,
                        )
                    if repair_reason:
                        raise ValueError("Invalid question-only repair proposal")
                    proposal.question = repaired.question
                    proposal.question_field = repaired.question_field
                    proposal.complete = repaired.complete
                except FoundryAgentUnavailable as exc:
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="foundry_agent_unavailable",
                        message=_FOUNDRY_ERROR_MESSAGES.get(
                            exc.category, "Foundry Agent 暫時無法回應，請稍後重試。"
                        ),
                    )
                except FoundryToolCallLimitExceeded:
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="advisor_tool_call_limit_exceeded",
                        message="Agent 回應未完成，請重試這一題。",
                    )
                except (ValidationError, ValueError, TypeError):
                    return self._finish_unavailable_turn(
                        session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="invalid_advisor_proposal",
                        message="Agent 無法產生可靠的下一題，請重試上次回答。",
                        stage="question_repair", reason=repair_reason,
                    )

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
        if ignored_deferred_question:
            phase = "ready"
        if pending_prompts:
            pending_prompt = pending_prompts[0]
            unresolved.add(pending_prompt.field)
            next_field = pending_prompt.field
            next_question = pending_prompt.question
            phase = "follow_up"
        if state.revision_mode:
            phase = state.resume_phase or "review"
            next_question = state.resume_question
            next_field = state.resume_field
            if phase == "follow_up":
                pending_prompts = state.pending_prompts
        if next_field and next_field != "preferences":
            unresolved.add(next_field)
        turn_count = state.turn_count + 1
        follow_up_turn_count = state.follow_up_turn_count + 1 if is_follow_up else state.follow_up_turn_count
        if not is_follow_up and not state.revision_mode and phase == "intake" and turn_count >= self.max_turns:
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

        draft_changed = draft != state.draft
        summary_revision = state.summary_revision + (1 if (state.revision_mode or is_follow_up) and draft_changed else 0)
        pending_confirmation = (
            True if phase == "review" or (is_follow_up and phase == "ready")
            else state.pending_confirmation
        )
        research_status = (
            "stale" if state.confirmed_at is not None and draft_changed
            else state.research_status
        )
        research_revision = None if research_status == "stale" else state.research_revision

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
                "summary_revision": summary_revision,
                "pending_confirmation": pending_confirmation,
                "research_status": research_status,
                "research_revision": research_revision,
                "retry_available": False,
                "revision_mode": False,
                "resume_question": None,
                "resume_field": None,
                "resume_phase": None,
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
        if research_status == "stale" and state.confirmed_at is not None:
            self.store.invalidate_research_jobs(session_id, summary_revision)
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
        if state.phase not in {"review", "ready"} or (
            state.phase == "ready" and not state.pending_confirmation
        ):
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
        expected_preferences = ConfirmedPreference(
            factors=state.draft.preference_draft.factors
        )
        if request.facts != state.draft.facts or preferences != expected_preferences:
            raise AdvisorRequestError(
                "summary_draft_mismatch",
                "摘要已變更，請重新檢查對話中的需求整理。",
                409,
            )
        changed = (
            state.confirmed_facts != request.facts
            or state.confirmed_preferences != preferences
        )
        revision = max(1, state.summary_revision)
        research_status = (
            "stale" if changed and state.confirmed_at is not None else state.research_status
        )
        research_revision = None if research_status == "stale" else state.research_revision
        confirmed_at = datetime.now(UTC) if changed or state.confirmed_at is None else state.confirmed_at
        new_state = state.model_copy(
            update={
                "pending_question": None if state.phase == "review" else state.pending_question,
                "pending_field": None if state.phase == "review" else state.pending_field,
                "confirmed_facts": request.facts,
                "confirmed_preferences": preferences,
                "confirmed_at": confirmed_at,
                "summary_revision": revision,
                "confirmed_revision": revision,
                "pending_confirmation": False,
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
                expected_turn_count=state.turn_count,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "stale_summary_revision",
                "The summary changed after it was loaded. Reload it before confirming.",
                409,
            ) from exc
        if changed and state.confirmed_at is not None and state.phase != "ready":
            self.store.invalidate_research_jobs(session_id, revision)
        return self._response(new_state)

    def _state_with_opening_question(self) -> AdvisorState:
        return AdvisorState(
            phase="intake",
            pending_question=(
                "可以介紹一下你自己嗎？請包含目前就讀的學校、科系、學位，"
                "以及預計交換出發時的年級；也可補充其他申請資訊與交換偏好。"
                "無須提供姓名、電話或證件號碼。"
            ),
            pending_field="introduction",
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

    @staticmethod
    def _question_context(state: AdvisorState, skipped: bool) -> dict[str, Any]:
        facts = state.draft.facts.model_dump(mode="json")
        skipped_fields = {turn.field for turn in state.history if turn.skipped}
        if skipped and state.pending_field is not None:
            skipped_fields.add(state.pending_field)
        return {
            "known_fact_fields": [
                name for name, value in facts.items() if value not in (None, "", [])
            ],
            "missing_core_fields": (
                [] if state.phase == "follow_up" else AdvisorService._missing_core_fields(
                    state.draft.facts, skipped_fields
                )
            ),
            "skipped_fields": sorted(skipped_fields),
            "preference_keys": sorted({
                factor.key for factor in state.draft.preference_draft.factors
            }),
            "unresolved": state.unresolved,
            "pending_field": state.pending_field,
            "pending_prompts": [
                prompt.model_dump(mode="json") for prompt in state.pending_prompts
            ],
            "deferred_prompts": [
                prompt.model_dump(mode="json") for prompt in state.deferred_prompts
            ],
        }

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
        if target_field == "introduction":
            invalid_updates = set()
            invalid_clears = set(proposal.clear_fields)
        else:
            invalid_updates = {
                name for name, value in updates.items()
                if name not in allowed and getattr(state.draft.facts, name) != value
            }
            invalid_clears = set(proposal.clear_fields) - allowed
        if invalid_updates or invalid_clears:
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "Agent proposed facts outside the field being answered.",
                502,
            )
        if proposal.remove_preference_keys and target_field != "preferences":
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "Agent proposed removing preferences outside a preference correction.",
                502,
            )
        if request.skip and (updates or proposal.clear_fields or proposal.preference_factors or proposal.remove_preference_keys):
            raise AdvisorRequestError(
                "invalid_advisor_proposal",
                "A skipped answer cannot update applicant facts or preferences.",
                502,
            )

    @staticmethod
    def _uses_intro_flow(state: AdvisorState) -> bool:
        return state.pending_field == "introduction" or any(
            turn.field == "introduction" for turn in state.history
        )

    @staticmethod
    def _proposal_repair_reason(proposed: Any) -> str:
        if isinstance(proposed, dict):
            if proposed.get("complete") is False and not proposed.get("question"):
                return "incomplete_without_question"
            if proposed.get("complete") is True and (
                proposed.get("question") or proposed.get("question_field")
            ):
                return "complete_with_question"
        return "invalid_structure"

    @staticmethod
    def _missing_core_fields(facts: ProfileFacts, skipped_fields: set[str]) -> list[str]:
        return [
            field for field in _INTRO_CORE_FIELDS
            if getattr(facts, field) in (None, "", []) and field not in skipped_fields
        ]

    @staticmethod
    def _question_issue(
        proposal: AdvisorAgentProposal,
        facts: ProfileFacts,
        skipped_fields: set[str],
        missing_core: list[str],
        remaining_follow_up: list[str],
        previous_question: str | None,
    ) -> str | None:
        if proposal.complete:
            if missing_core:
                return "core_field_missing"
            return "unresolved_fields_remaining" if remaining_follow_up else None
        field = proposal.question_field
        if field is None:
            return "question_field_missing"
        if proposal.question and proposal.question.count("?") + proposal.question.count("？") > 1:
            return "multiple_questions"
        if proposal.question and previous_question and proposal.question.strip() == previous_question.strip():
            return "repeated_question"
        if missing_core and field not in missing_core:
            return "core_field_missing"
        if remaining_follow_up and field not in remaining_follow_up:
            return "unresolved_fields_remaining"
        if field in skipped_fields:
            return "field_skipped"
        if field != "preferences" and getattr(facts, field) not in (None, "", []):
            return "field_already_answered"
        return None

    def _apply_fact_updates(
        self, facts: ProfileFacts, proposal: AdvisorAgentProposal
    ) -> set[str]:
        updates = proposal.fact_updates.model_dump(exclude_none=True)
        if not updates and not proposal.clear_fields:
            return set()
        merged = facts.model_dump()
        defaults = ProfileFacts().model_dump()
        for name in proposal.clear_fields:
            merged[name] = defaults[name]
        merged.update(updates)
        validated = ProfileFacts.model_validate(merged)
        for name in validated.__class__.model_fields:
            setattr(facts, name, getattr(validated, name))
        return set(updates) | set(proposal.clear_fields)

    @staticmethod
    def _revision_question(field: str) -> str:
        labels = {
            "home_institution": "就讀學校", "degree": "學位類別", "year": "出發時年級",
            "major": "主修科系", "grade": "GPA 與滿分制", "grade_scale": "GPA 滿分制",
            "language_tests": "語言檢定", "language_levels": "語言級別",
            "nationality": "國籍或護照身份", "term": "預計交換學期", "preferences": "交換偏好",
        }
        return f"請告訴我你要如何修正{labels[field]}？"

    def _validated_factors(
        self,
        proposal: AdvisorAgentProposal,
        redacted_text: str | None,
        skipped: bool,
    ) -> list[Any]:
        if skipped:
            return []
        factors = []
        discarded_count = 0
        for factor in proposal.preference_factors:
            if not factor.evidence or not redacted_text or factor.evidence not in redacted_text:
                discarded_count += 1
                continue
            factors.append(factor.model_copy(update={"confirmed": False}))
        if discarded_count:
            logger.warning(
                "Advisor preference factors discarded: count=%d reason=missing_current_answer_evidence",
                discarded_count,
            )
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
        stage: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        if stage is not None and reason is not None:
            logger.warning("Advisor proposal rejected: stage=%s reason=%s", stage, reason)
        new_state = state.model_copy(
            update={
                "agent_status": "unavailable",
                "service_error": AdvisorServiceError(
                    code=code, message=message, stage=stage, reason=reason
                ),
                "retry_available": True,
            },
            deep=True,
        )
        try:
            self.store.save_pending_advisor_turn(
                session_id,
                {
                    "question": state.pending_question or "",
                    "field": state.pending_field or "unknown",
                    "raw_text": raw_text,
                    "redacted_text": redacted_text,
                    "skipped": skipped,
                    "revise_field": revised_field,
                },
                new_state.model_dump(mode="json"),
                expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "另一筆回答已先儲存，請重新載入訪談。", 409
            ) from exc
        return self._response(new_state)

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
                expected_summary_revision=prior_state.summary_revision,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn",
                "Another answer was saved first. Reload the interview before continuing.",
                409,
            ) from exc

    def _response(self, state: AdvisorState) -> dict[str, Any]:
        draft = state.draft.model_dump(mode="json")
        draft["preference_draft"]["source_texts"] = []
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
            "draft": draft,
            "history": [turn.model_dump(mode="json") for turn in state.history],
            "unresolved": state.unresolved,
            "turn_count": state.turn_count,
            "summary_revision": state.summary_revision,
            "confirmed_revision": state.confirmed_revision,
            "pending_confirmation": state.pending_confirmation,
            "retry_available": state.retry_available,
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
