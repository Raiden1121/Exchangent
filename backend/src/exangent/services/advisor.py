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
from exangent.domain.language_scores import map_language_test
from exangent.domain.models import (
    AdvisorAgentProposal,
    AdvisorFactsPatchRequest,
    AdvisorServiceError,
    AdvisorState,
    AdvisorSummaryRequest,
    AdvisorTurnHistory,
    AdvisorTurnRequest,
    AdvisorVersionRequest,
    ConfirmedPreference,
    MissingFieldPrompt,
    NamedEntity,
    PreferenceFactor,
    PreferenceKey,
    ProfileFacts,
)
from exangent.services.advisor_evidence import filter_fact_updates
from exangent.services.advisor_form import merge_form_changes
from exangent.services.explicit_facts import (
    explicit_core_evidence,
    extract_explicit_core_facts,
)
from exangent.services.preference_clarification import (
    original_clause_for_quote,
    redundant_preference_confirmation,
    update_pending_preferences,
)

_INTRO_CORE_FIELDS = ("major", "degree", "departure_year")
_OPENING_QUESTION = (
    "可以介紹一下你的主修科系、學位，以及預計交換出發的西元年份嗎？"
    "也可補充其他申請資訊與交換偏好。無須提供姓名、電話或證件號碼。"
)
_DEPARTURE_YEAR_QUESTION = "你預計在哪個西元年份出發交換？"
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
_SUPPLEMENT_QUESTION = "目前還有想補充的申請資料或交換偏好嗎？可直接告訴我，也可以確認目前整理前往下一步。"
_PREFERENCE_QUESTION = "你選交換學校時最在意哪些條件？例如目的地、課程、預算或生活與交通需求。"
_PREFERENCE_SUPPLEMENT = "還有想補充或釐清的選校偏好嗎？也可以直接確認目前整理前往下一步。"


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

        def unavailable(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return self._finish_unavailable_turn(
                *args, expected_state=state_data, **kwargs
            )

        if request.answer is None and not request.skip and request.revise_field is None and not request.retry:
            state, state_data = self._recover_legacy_preference_history(
                session_id, state, state_data
            )
            recovered = self._recover_completed_core_from_history(session_id, state, state_data)
            if recovered is not state:
                state = recovered
                state_data = state.model_dump(mode="json")
            state, state_data = self._migrate_legacy_to_preferences(
                session_id, state, state_data
            )
            state, state_data = self._normalize_legacy_intake_question(
                session_id, state, state_data
            )
            state, state_data = self._normalize_saved_preference_question(
                session_id, state, state_data
            )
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
                revise_preference_key=state.revision_preference_key,
                revise_preference_id=state.revision_preference_id,
            )
        if state.intake_mode == "structured_preferences" and state.phase != "follow_up":
            if request.revise_field not in (None, "preferences"):
                raise AdvisorRequestError(
                    "form_field_required", "申請事實請使用上方表格修改。", 422
                )
            if (request.revise_field == "preferences"
                    and request.revise_preference_key is None
                    and request.revise_preference_id is None):
                raise AdvisorRequestError(
                    "preference_key_required", "請先選擇要修改的偏好項目。", 422
                )
            if request.revise_preference_id and not any(
                factor.item_id == request.revise_preference_id
                for factor in state.draft.preference_draft.factors
            ):
                raise AdvisorRequestError("preference_item_missing", "找不到這項偏好。", 404)
        if request.skip and state.pending_field == "additional_info":
            raise AdvisorRequestError(
                "invalid_advisor_transition", "開放式補充沒有需要略過的題目。", 409
            )
        if state.phase == "research" and request.revise_field:
            raise AdvisorRequestError(
                "invalid_advisor_transition", "官方資料研究尚未完成，請先等待研究結果。", 409
            )
        elif request.revise_field and not state.revision_mode:
            resume_phase = state.phase if state.phase in {"intake", "follow_up"} else None
            state = state.model_copy(
                update={
                    "phase": "intake",
                    "pending_question": self._revision_question(request.revise_field),
                    "pending_field": request.revise_field,
                    "revision_mode": True,
                    "revision_preference_key": request.revise_preference_key,
                    "revision_preference_id": request.revise_preference_id,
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
                return unavailable(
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
                    return unavailable(
                        session_id, state, raw_text=raw_text,
                        redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="invalid_advisor_proposal",
                        message="Agent 回應無法整理成可靠的申請資料，請重試這一題。",
                        stage="structure", reason="tool_call_limit",
                    )
                collecting_facts = state.intake_mode == "legacy" or is_follow_up
                if collecting_facts and state.pending_field == "degree" and not request.skip:
                    explicit_degree = (redacted_text or "").strip().rstrip("。.!！?？").strip()
                    if explicit_degree in _EXPLICIT_DEGREES:
                        proposal.fact_updates.degree = _EXPLICIT_DEGREES[explicit_degree]
                if collecting_facts and state.pending_field == "major" and not request.skip:
                    plain_major = self._plain_major_answer(redacted_text)
                    if plain_major:
                        proposal.fact_updates.major = plain_major
                        proposal.fact_evidence["major"] = plain_major
                if collecting_facts and not request.skip:
                    explicit_facts = extract_explicit_core_facts(
                        redacted_text or "", state.pending_field
                    )
                    recovered_fields = sorted(
                        name for name, value in explicit_facts.items()
                        if getattr(proposal.fact_updates, name) != value
                    )
                    if recovered_fields:
                        logger.warning(
                            "Advisor explicit facts recovered: "
                            "reason=agent_omitted_or_misread_fact fields=%s",
                            recovered_fields,
                        )
                    for name, value in explicit_facts.items():
                        setattr(proposal.fact_updates, name, value)
                        evidence = explicit_core_evidence(redacted_text or "", name, value)
                        if evidence:
                            proposal.fact_evidence[name] = evidence
                    invalid_year = (
                        (state.pending_field == "year" and "year" not in explicit_facts)
                        or (
                            state.pending_field == "introduction"
                            and proposal.fact_updates.year is not None
                            and not 1 <= proposal.fact_updates.year <= 8
                        )
                    )
                    if invalid_year:
                        if proposal.fact_updates.year is not None:
                            logger.warning(
                                "Advisor fact update ignored: "
                                "field=year reason=no_departure_grade_evidence"
                            )
                        proposal.fact_updates.year = None
                validation_stage = "scope"
                self._narrow_proposal_scope(state, request, proposal)
                self._validate_proposal_scope(state, request, proposal)
                discarded = filter_fact_updates(
                    proposal, state.draft.facts, redacted_text,
                    request.revise_field, state.pending_field,
                )
                for field, reason in discarded.items():
                    logger.warning(
                        "Advisor fact update discarded: field=%s reason=%s", field, reason
                    )
                draft = state.draft.model_copy(deep=True)
                validation_stage = "facts"
                updated_fields = self._apply_fact_updates(draft.facts, proposal)
                if collecting_facts and state.pending_field != "major" and request.revise_field is None and not draft.facts.major:
                    for previous_turn in reversed(state.history):
                        if previous_turn.field == "major":
                            if not previous_turn.skipped:
                                prior_major = self._plain_major_answer(previous_turn.redacted_answer)
                                if prior_major:
                                    draft.facts.major = prior_major
                                    updated_fields.add("major")
                            break
                validation_stage = "evidence"
                factors = self._validated_factors(proposal, redacted_text, request.skip)
                if (state.intake_mode == "structured_preferences" and not is_follow_up
                        and state.revision_mode and state.revision_preference_key is not None):
                    factors = [
                        factor for factor in factors
                        if factor.key == state.revision_preference_key
                    ]
                    if not factors:
                        raise ValueError("preference revision has no supported replacement")
                break
            except FoundryToolCallLimitExceeded:
                return unavailable(
                    session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="advisor_tool_call_limit_exceeded",
                    message="Agent 回應未完成，請重試這一題。",
                )
            except FoundryAgentUnavailable as exc:
                return unavailable(
                    session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="foundry_agent_unavailable",
                    message=_FOUNDRY_ERROR_MESSAGES.get(
                        exc.category, "Foundry Agent 暫時無法回應，請稍後重試。"
                    ),
                )
            except (AdvisorRequestError, ValidationError, ValueError, TypeError):
                if validation_stage == "scope":
                    return unavailable(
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
                return unavailable(
                    session_id, state, raw_text=raw_text,
                    redacted_text=redacted_text,
                    revised_field=request.revise_field, skipped=request.skip,
                    code="invalid_advisor_proposal",
                    message="Agent 回應無法整理成可靠的申請資料，請重試這一題。",
                    stage=validation_stage, reason=reason,
                )
        if (state.intake_mode == "structured_preferences" and not is_follow_up
                and state.pending_field == "preferences" and not state.revision_mode
                and redacted_text and factors):
            trial = state.draft.preference_draft.model_copy(deep=True)
            uncovered_count = update_pending_preferences(trial, proposal, redacted_text, factors)
            if uncovered_count:
                repair_context = self._question_context(state, request.skip)
                repair_context["proposal_repair"] = {
                    "reason": "uncovered_preference_clause",
                    "regenerate_full_proposal": True,
                }
                try:
                    repaired = AdvisorAgentProposal.model_validate(
                        self.foundry_agent.next_turn(history, repair_context)
                    )
                    if repaired.tool_call_count <= self.max_tool_calls:
                        repaired_factors = self._validated_factors(
                            repaired, redacted_text, request.skip
                        )
                        seen_factor_ids = {item.item_id for item in factors}
                        for item in repaired_factors:
                            if item.item_id not in seen_factor_ids:
                                factors.append(item)
                                seen_factor_ids.add(item.item_id)
                        proposal.pending_preference_quotes.extend(repaired.pending_preference_quotes)
                        proposal.non_preference_quotes.extend(repaired.non_preference_quotes)
                        if repaired.clarified_preference_id:
                            proposal.clarified_preference_id = repaired.clarified_preference_id
                except (FoundryAgentUnavailable, FoundryToolCallLimitExceeded,
                        ValidationError, ValueError, TypeError):
                    logger.warning("Advisor preference repair unavailable; uncovered clauses stay pending")

        if state.intake_mode == "structured_preferences" and not is_follow_up:
            replaced_keys = (
                {state.revision_preference_key}
                if state.revision_mode and state.revision_preference_key is not None
                else set()
            )
        else:
            replaced_keys = set(proposal.remove_preference_keys)
            if state.revision_mode and state.pending_field == "preferences":
                replaced_keys.update(factor.key for factor in factors)
        if replaced_keys:
            draft.preference_draft.factors = [
                factor for factor in draft.preference_draft.factors
                if factor.key not in replaced_keys
            ]
        if state.revision_mode and state.revision_preference_id:
            draft.preference_draft.factors = [
                factor for factor in draft.preference_draft.factors
                if factor.item_id != state.revision_preference_id
            ]
        draft.preference_draft.factors.extend(factors)
        if raw_text and factors:
            draft.preference_draft.source_texts.append(raw_text)
        if redacted_text:
            draft.preference_draft.redacted_texts.append(redacted_text)
        draft.preference_draft.entities.extend(entities)
        if (state.intake_mode == "structured_preferences" and not is_follow_up
                and state.pending_field == "preferences" and not request.skip
                and not state.revision_mode):
            update_pending_preferences(draft.preference_draft, proposal, redacted_text, factors)
        needs_preference_clarification = bool(
            state.intake_mode == "structured_preferences" and not is_follow_up
            and draft.preference_draft.pending_items and not state.revision_mode
        )
        if (state.intake_mode == "structured_preferences" and not is_follow_up
                and not state.revision_mode and not needs_preference_clarification
                and draft.preference_draft.factors
                and proposal.question_field == "preferences"
                and redundant_preference_confirmation(proposal.question)):
            proposal.question = None
            proposal.question_field = None
            proposal.complete = True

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
                    "nationality", "term", "year",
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
            not state.revision_mode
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
                remaining_follow_up, state.pending_question, is_follow_up,
                preferences_only=state.intake_mode == "structured_preferences" and not is_follow_up,
            )
            if (
                issue and proposal_repair_used
                and state.intake_mode == "structured_preferences" and not is_follow_up
            ):
                logger.warning("Advisor question repair fallback: reason=%s", issue)
                proposal.question = None
                proposal.question_field = None
                proposal.complete = True
                issue = None
            if issue:
                logger.warning(
                    "Advisor proposal rejected: stage=question_validation reason=%s",
                    issue,
                )
                if proposal_repair_used:
                    return unavailable(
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
                    "allowed_question_fields": (
                        ["preferences"]
                        if state.intake_mode == "structured_preferences" and not is_follow_up
                        else missing_core or remaining_follow_up
                    ),
                    "max_question_marks": 1,
                }
                repair_context["remaining_follow_up_fields"] = remaining_follow_up
                repair_reason = "invalid_structure"
                try:
                    repair_response = self.foundry_agent.next_turn(history, repair_context)
                    if isinstance(repair_response, dict):
                        ignored_fields = sorted(
                            name for name in (
                                "fact_updates", "preference_factors", "clear_fields",
                                "remove_preference_keys",
                            )
                            if repair_response.get(name)
                        )
                        if ignored_fields:
                            logger.warning(
                                "Advisor question repair normalized: "
                                "reason=extra_data_ignored fields=%s",
                                ignored_fields,
                            )
                        repair_response = {
                            name: repair_response[name]
                            for name in (
                                "question", "question_field", "complete", "tool_call_count",
                            )
                            if name in repair_response
                        }
                    repaired = AdvisorAgentProposal.model_validate(repair_response)
                    if repaired.tool_call_count > self.max_tool_calls:
                        repair_reason = "tool_call_limit"
                    else:
                        repair_reason = self._question_issue(
                            repaired, draft.facts, skipped_fields, missing_core,
                            remaining_follow_up, state.pending_question, is_follow_up,
                            preferences_only=state.intake_mode == "structured_preferences" and not is_follow_up,
                        )
                    if repair_reason:
                        raise ValueError("Invalid question-only repair proposal")
                    proposal.question = repaired.question
                    proposal.question_field = repaired.question_field
                    proposal.complete = repaired.complete
                except FoundryAgentUnavailable as exc:
                    return unavailable(
                        session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="foundry_agent_unavailable",
                        message=_FOUNDRY_ERROR_MESSAGES.get(
                            exc.category, "Foundry Agent 暫時無法回應，請稍後重試。"
                        ),
                    )
                except FoundryToolCallLimitExceeded:
                    return unavailable(
                        session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                        revised_field=request.revise_field, skipped=request.skip,
                        code="advisor_tool_call_limit_exceeded",
                        message="Agent 回應未完成，請重試這一題。",
                    )
                except (ValidationError, ValueError, TypeError):
                    if is_follow_up or repair_reason == "tool_call_limit":
                        return unavailable(
                            session_id, state, raw_text=raw_text, redacted_text=redacted_text,
                            revised_field=request.revise_field, skipped=request.skip,
                            code="invalid_advisor_proposal",
                            message="Agent 無法產生可靠的下一題，請重試上次回答。",
                            stage="question_repair", reason=repair_reason,
                        )
                    logger.warning("Advisor question repair fallback: reason=%s", repair_reason)
                    proposal.question = None
                    proposal.question_field = None
                    proposal.complete = True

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
            else "intake"
        )
        if phase == "intake" and proposal.complete:
            next_question = (
                _PREFERENCE_SUPPLEMENT if state.intake_mode == "structured_preferences"
                else _SUPPLEMENT_QUESTION
            )
            next_field = "additional_info"
        if needs_preference_clarification:
            pending_text = next(
                item.latest_text for item in draft.preference_draft.pending_items
                if item.id == draft.preference_draft.active_pending_id
            )
            next_question = f"你提到「{pending_text[:80]}」，想用什麼標準衡量這項偏好？"
            next_field = "preferences"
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
                pending_prompts = refresh_missing_requirement_prompts(
                    state.pending_prompts, draft.facts
                )
                deferred_prompts = refresh_missing_requirement_prompts(
                    state.deferred_prompts, draft.facts
                )
                if pending_prompts:
                    next_question = pending_prompts[0].question
                    next_field = pending_prompts[0].field
                elif next_field is None or (
                    next_field != "preferences"
                    and getattr(draft.facts, next_field) not in (None, "", [])
                ):
                    phase = "ready"
                    next_question = None
                    next_field = None
        if next_field and next_field not in {"preferences", "additional_info"}:
            unresolved.add(next_field)
        turn_count = state.turn_count + 1
        follow_up_turn_count = state.follow_up_turn_count + 1 if is_follow_up else state.follow_up_turn_count
        if not is_follow_up and not state.revision_mode and phase == "intake" and turn_count >= self.max_turns:
            if next_field and next_field not in {"preferences", "additional_info"}:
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
            elif (
                not proposal.complete
                and next_field
                and next_field not in {"preferences", "additional_info"}
            ):
                unresolved.add(next_field)
            phase = "ready"
            next_question = None
            next_field = None

        draft_changed = (
            draft.facts != state.draft.facts
            or draft.preference_draft.factors != state.draft.preference_draft.factors
            or draft.preference_draft.pending_items != state.draft.preference_draft.pending_items
        )
        summary_revision = state.summary_revision + (1 if draft_changed else 0)
        pending_confirmation = (
            True if phase == "review" or (is_follow_up and phase == "ready")
            or (state.confirmed_at is not None and draft_changed)
            else state.pending_confirmation
        )
        research_status = (
            "stale" if state.confirmed_at is not None and draft_changed
            else state.research_status
        )
        research_revision = None if research_status == "stale" else state.research_revision
        migrate_after_legacy_answer = (
            not is_follow_up and "intake_mode" not in state_data
            and state.confirmed_at is None
        )
        if migrate_after_legacy_answer and phase == "intake":
            next_question = _PREFERENCE_SUPPLEMENT
            next_field = "additional_info"
            unresolved = set()

        new_state = state.model_copy(
            update={
                "intake_mode": (
                    "structured_preferences" if migrate_after_legacy_answer else state.intake_mode
                ),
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
                "revision_preference_key": None,
                "revision_preference_id": None,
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
            expected_state=state_data,
        )
        if research_status == "stale" and state.confirmed_at is not None:
            self.store.invalidate_research_jobs(session_id, summary_revision)
        return self._response(new_state)

    def patch_facts(self, session_id: str, request: AdvisorFactsPatchRequest) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            state_data = self.store.create_advisor_state(
                session_id, self._state_with_opening_question().model_dump(mode="json")
            )
        state = AdvisorState.model_validate(state_data)
        if (request.expected_revision != state.summary_revision
                or request.expected_turn_count != state.turn_count):
            raise AdvisorRequestError(
                "stale_summary_revision", "資料已在另一個分頁變更，請重新核對。", 409
            )
        if (
            state.phase not in {"intake", "review", "ready"}
            or state.research_status == "running"
            or state.revision_mode
            or state.retry_available
            or self.store.get_pending_advisor_turn(session_id) is not None
            or any(
                job.get("status") in {"queued", "running", "awaiting_approval"}
                for job in self.store.get_research_jobs(session_id)
            )
        ):
            raise AdvisorRequestError(
                "invalid_advisor_transition", "目前無法儲存申請資料，請先完成正在處理的對話或研究。", 409
            )
        for name in {"home_institution", "year", "term"} & request.changes.model_fields_set:
            if getattr(state.draft.facts, name) in (None, ""):
                raise AdvisorRequestError(
                    "form_field_not_available", "此欄位需由官方資格條件指定後再補問。", 422
                )
        try:
            facts = merge_form_changes(state.draft.facts, request.changes)
        except (ValueError, ValidationError) as exc:
            raise AdvisorRequestError("invalid_form_facts", str(exc), 422) from exc
        if facts == state.draft.facts:
            return self._response(state)
        draft = state.draft.model_copy(deep=True)
        draft.facts = facts
        revision = state.summary_revision + 1
        research_status = "stale" if state.confirmed_at is not None else state.research_status
        revised = state.model_copy(update={
            "draft": draft,
            "summary_revision": revision,
            "pending_confirmation": state.pending_confirmation or state.confirmed_at is not None,
            "research_status": research_status,
            "research_revision": None if research_status == "stale" else state.research_revision,
            "unresolved": [
                field for field in state.unresolved
                if getattr(facts, field, None) in (None, "", [])
            ],
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, revised.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_turn_count=state.turn_count,
                expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "stale_summary_revision", "資料已在另一個分頁變更，請重新核對。", 409
            ) from exc
        if research_status == "stale":
            self.store.invalidate_research_jobs(session_id, revision)
        return self._response(revised)

    def queue_home_screening_prompts(
        self, session_id: str, prompts: list[MissingFieldPrompt | dict]
    ) -> dict[str, Any]:
        """Route missing, confirmed home-eligibility facts back through Step 3."""
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError(
                "advisor_state_missing", "請先完成 Step 3 摘要確認，再檢查本校資格。", 409
            )
        state = AdvisorState.model_validate(state_data)
        if state.confirmed_facts is None or state.confirmed_at is None:
            raise AdvisorRequestError(
                "summary_not_confirmed", "請先確認 Step 3 摘要，再檢查本校資格。", 409
            )
        if (
            state.phase not in {"review", "ready", "follow_up"}
            or state.pending_confirmation
            or state.confirmed_revision != state.summary_revision
        ):
            raise AdvisorRequestError(
                "advisor_not_ready_for_screening", "Step 3 尚未完成，請先回到摘要確認。", 409
            )

        refreshed = refresh_missing_requirement_prompts(
            [MissingFieldPrompt.model_validate(prompt) for prompt in prompts],
            state.confirmed_facts,
        )
        valid = [
            prompt
            for prompt in refreshed
            if prompt.reason == "required_by_confirmed_eligibility_rule"
            and prompt.requirement is not None
            and prompt.requirement.side == "home"
            and prompt.requirement.home_rule_classification == "eligibility"
            and prompt.requirement.home_rule_classification_confirmed
        ]
        pending = list(state.pending_prompts)
        deferred = list(state.deferred_prompts)
        known = {self._requirement_prompt_key(prompt) for prompt in [*pending, *deferred]}
        for prompt in valid:
            prompt = prompt.model_copy(update={"candidate_id": "home_rules"})
            key = self._requirement_prompt_key(prompt)
            if key not in known:
                pending.append(prompt)
                known.add(key)

        if not pending:
            return self._response(state)
        new_state = state.model_copy(
            update={
                "phase": "follow_up",
                "pending_prompts": pending,
                "pending_question": pending[0].question,
                "pending_field": pending[0].field,
                "follow_up_turn_count": state.follow_up_turn_count if state.phase == "follow_up" else 0,
                "unresolved": sorted(set(state.unresolved) | {prompt.field for prompt in pending}),
            },
            deep=True,
        )
        try:
            self.store.save_advisor_state(
                session_id,
                new_state.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_turn_count=state.turn_count,
                expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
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
        if state.phase not in {"intake", "review", "ready"} or (
            state.phase == "ready" and not state.pending_confirmation
        ) or state.revision_mode or state.retry_available or state.service_error is not None or self.store.get_pending_advisor_turn(session_id) is not None:
            raise AdvisorRequestError(
                "invalid_advisor_transition",
                "Complete the interview before confirming a summary.",
                409,
            )
        if (request.expected_revision != state.summary_revision
                or request.expected_turn_count != state.turn_count):
            raise AdvisorRequestError(
                "stale_summary_revision",
                "The summary changed after it was loaded. Reload it before confirming.",
                409,
            )
        if state.draft.preference_draft.pending_items:
            raise AdvisorRequestError(
                "pending_preferences", "請先逐項釐清、以原句納入或移除待釐清偏好。", 409
            )
        if state.intake_mode == "structured_preferences" and not request.facts.language_tests:
            raise AdvisorRequestError(
                "language_test_required", "請先填寫並儲存至少一筆語言檢定，再前往 Step 4。", 422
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
        reusable_research = (
            not changed
            and research_status == "complete"
            and state.research_revision == revision
        )
        new_state = state.model_copy(
            update={
                "phase": "ready" if reusable_research else "review",
                "pending_question": None,
                "pending_field": None,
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
                expected_state=state_data,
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

    def remove_preference_key(
        self, session_id: str, key: PreferenceKey, request: AdvisorVersionRequest
    ) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError("invalid_advisor_transition", "請先開始訪談。", 409)
        state = AdvisorState.model_validate(state_data)
        if (request.expected_revision != state.summary_revision
                or request.expected_turn_count != state.turn_count):
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409)
        if (
            state.phase not in {"intake", "review", "ready"}
            or state.research_status == "running"
            or state.revision_mode or state.retry_available
            or self.store.get_pending_advisor_turn(session_id) is not None
            or any(
                job.get("status") in {"queued", "running", "awaiting_approval"}
                for job in self.store.get_research_jobs(session_id)
            )
        ):
            raise AdvisorRequestError("invalid_advisor_transition", "目前無法修改偏好。", 409)
        draft = state.draft.model_copy(deep=True)
        factors = [factor for factor in draft.preference_draft.factors if factor.key != key]
        if len(factors) == len(draft.preference_draft.factors):
            return self._response(state)
        draft.preference_draft.factors = factors
        revision = state.summary_revision + 1
        research_status = "stale" if state.confirmed_at is not None else state.research_status
        changed = state.model_copy(update={
            "draft": draft, "summary_revision": revision,
            "pending_confirmation": state.pending_confirmation or state.confirmed_at is not None,
            "research_status": research_status,
            "research_revision": None if research_status == "stale" else state.research_revision,
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, changed.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_turn_count=state.turn_count, expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409) from exc
        if research_status == "stale":
            self.store.invalidate_research_jobs(session_id, revision)
        return self._response(changed)

    def change_preference_item(
        self, session_id: str, item_id: str, action: str,
        request: AdvisorVersionRequest,
    ) -> dict[str, Any]:
        """Version-checked operation on one pending or saved preference."""
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError("invalid_advisor_transition", "請先開始訪談。", 409)
        state = AdvisorState.model_validate(state_data)
        if (request.expected_revision != state.summary_revision
                or request.expected_turn_count != state.turn_count):
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409)
        if (state.phase not in {"intake", "review", "ready"}
                or state.research_status == "running" or state.retry_available
                or state.revision_mode
                or self.store.get_pending_advisor_turn(session_id) is not None):
            raise AdvisorRequestError("invalid_advisor_transition", "目前無法修改偏好。", 409)
        draft = state.draft.model_copy(deep=True)
        preferences = draft.preference_draft
        pending = next((item for item in preferences.pending_items if item.id == item_id), None)
        factor = next((item for item in preferences.factors if item.item_id == item_id), None)
        if action in {"accept_pending", "remove_pending", "focus_pending"} and pending is None:
            raise AdvisorRequestError("preference_item_missing", "找不到這項待釐清偏好。", 404)
        if action == "remove_factor" and factor is None:
            raise AdvisorRequestError("preference_item_missing", "找不到這項偏好。", 404)
        if action == "focus_pending" and state.turn_count >= self.max_turns:
            raise AdvisorRequestError("advisor_turn_limit_exceeded", "已達訪談回合上限；可保留原句或移除此項。", 409)
        if action == "accept_pending" and pending is not None:
            preferences.factors.append(PreferenceFactor(
                key="other", value=pending.latest_text, evidence=pending.latest_text,
                original_text=pending.original_text, subjective=True,
            ))
        if action in {"accept_pending", "remove_pending"}:
            preferences.pending_items = [
                item for item in preferences.pending_items if item.id != item_id
            ]
            preferences.active_pending_id = (
                preferences.pending_items[0].id if preferences.pending_items else None
            )
        if action == "focus_pending":
            preferences.active_pending_id = item_id
        if action == "remove_factor":
            preferences.factors = [
                item for item in preferences.factors if item.item_id != item_id
            ]
        preferences.unresolved = [item.latest_text for item in preferences.pending_items]
        next_question = state.pending_question
        next_field = state.pending_field
        if action != "remove_factor" and (state.phase == "intake" or action == "focus_pending"):
            if preferences.active_pending_id:
                active = next(item for item in preferences.pending_items
                              if item.id == preferences.active_pending_id)
                next_question = f"你提到「{active.latest_text[:80]}」，想用什麼標準衡量這項偏好？"
                next_field = "preferences"
            elif state.pending_field == "preferences":
                next_question = _PREFERENCE_SUPPLEMENT
                next_field = "additional_info"
        revision = state.summary_revision + 1
        research_status = "stale" if state.confirmed_at is not None else state.research_status
        changed = state.model_copy(update={
            "draft": draft, "summary_revision": revision,
            "phase": "intake" if action == "focus_pending" else state.phase,
            "pending_question": next_question, "pending_field": next_field,
            "pending_confirmation": state.pending_confirmation or state.confirmed_at is not None,
            "research_status": research_status,
            "research_revision": None if research_status == "stale" else state.research_revision,
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, changed.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_turn_count=state.turn_count, expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409) from exc
        if research_status == "stale":
            self.store.invalidate_research_jobs(session_id, revision)
        return self._response(changed)

    def abandon_pending_turn(
        self, session_id: str, request: AdvisorVersionRequest
    ) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError("pending_answer_unavailable", "沒有可放棄的回答。", 409)
        state = AdvisorState.model_validate(state_data)
        if (request.expected_revision != state.summary_revision
                or request.expected_turn_count != state.turn_count):
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409)
        if not state.retry_available or self.store.get_pending_advisor_turn(session_id) is None:
            raise AdvisorRequestError("pending_answer_unavailable", "沒有可放棄的回答。", 409)
        was_legacy = "intake_mode" not in state_data and state.phase != "follow_up"
        abandoned = state.model_copy(update={
            "intake_mode": "structured_preferences" if was_legacy else state.intake_mode,
            "phase": "intake" if was_legacy else state.phase,
            "pending_question": _PREFERENCE_QUESTION if was_legacy else state.pending_question,
            "pending_field": "preferences" if was_legacy else state.pending_field,
            "retry_available": False,
            "service_error": None,
            "agent_status": "available",
            "revision_mode": False,
            "revision_preference_key": None,
            "revision_preference_id": None,
            "resume_question": None,
            "resume_field": None,
            "resume_phase": None,
        }, deep=True)
        try:
            self.store.abandon_pending_advisor_turn(
                session_id, abandoned.model_dump(mode="json"), expected_state=state_data
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409) from exc
        return self._response(abandoned)

    def continue_interview(self, session_id: str) -> dict[str, Any]:
        state_data = self.store.get_advisor_state(session_id)
        if state_data is None:
            raise AdvisorRequestError(
                "invalid_advisor_transition", "請先開始訪談。", 409
            )
        state = AdvisorState.model_validate(state_data)
        if (
            state.phase not in {"review", "ready"}
            or (state.phase == "ready" and state.research_status != "complete")
            or state.research_status == "running"
            or state.turn_count >= self.max_turns
            or state.retry_available
            or state.service_error is not None
            or state.revision_mode
            or self.store.get_pending_advisor_turn(session_id) is not None
            or any(
                job.get("status") in {"queued", "running", "awaiting_approval"}
                for job in self.store.get_research_jobs(session_id)
            )
        ):
            raise AdvisorRequestError(
                "invalid_advisor_transition", "目前無法繼續補充訪談。", 409
            )
        reopened = state.model_copy(update={
            "intake_mode": (
                "structured_preferences" if "intake_mode" not in state_data
                else state.intake_mode
            ),
            "phase": "intake",
            "pending_question": (
                _PREFERENCE_SUPPLEMENT
                if state.intake_mode == "structured_preferences" or "intake_mode" not in state_data
                else _SUPPLEMENT_QUESTION
            ),
            "pending_field": "additional_info",
            "pending_confirmation": state.pending_confirmation or state.confirmed_at is not None,
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, reopened.model_dump(mode="json"),
                expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision,
                expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
        return self._response(reopened)

    def _state_with_opening_question(self) -> AdvisorState:
        return AdvisorState(
            intake_mode="structured_preferences",
            phase="intake",
            pending_question=_PREFERENCE_QUESTION,
            pending_field="preferences",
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
            "intake_mode": state.intake_mode,
            "revision_preference_key": state.revision_preference_key,
            "revision_preference_id": state.revision_preference_id,
            "known_fact_fields": [
                name for name, value in facts.items() if value not in (None, "", [])
            ],
            "missing_core_fields": (
                [] if state.phase == "follow_up" or state.intake_mode == "structured_preferences" else AdvisorService._missing_core_fields(
                    state.draft.facts, skipped_fields
                )
            ),
            "skipped_fields": sorted(skipped_fields),
            "preference_keys": sorted({
                factor.key for factor in state.draft.preference_draft.factors
            }),
            "pending_preferences": [
                item.model_dump(mode="json")
                for item in state.draft.preference_draft.pending_items
            ],
            "active_pending_id": state.draft.preference_draft.active_pending_id,
            "unresolved": state.unresolved,
            "pending_field": state.pending_field,
            "pending_prompts": [
                prompt.model_dump(mode="json") for prompt in state.pending_prompts
            ],
            "deferred_prompts": [
                prompt.model_dump(mode="json") for prompt in state.deferred_prompts
            ],
        }

    def _migrate_legacy_to_preferences(
        self, session_id: str, state: AdvisorState, expected_state: dict[str, Any]
    ) -> tuple[AdvisorState, dict[str, Any]]:
        if (
            "intake_mode" in expected_state
            or state.phase not in {"intake", "review"}
            or state.confirmed_at is not None
            or state.retry_available
            or state.revision_mode
            or state.pending_prompts
            or state.research_status == "running"
            or self.store.get_pending_advisor_turn(session_id) is not None
        ):
            return state, expected_state
        migrated = state.model_copy(update={
            "intake_mode": "structured_preferences",
            "phase": "intake",
            "pending_question": _PREFERENCE_QUESTION,
            "pending_field": "preferences",
            "unresolved": [],
        }, deep=True)
        data = migrated.model_dump(mode="json")
        try:
            self.store.save_advisor_state(
                session_id, data, expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision, expected_state=expected_state,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
        return migrated, data

    def _normalize_legacy_intake_question(
        self, session_id: str, state: AdvisorState, expected_state: dict[str, Any]
    ) -> tuple[AdvisorState, dict[str, Any]]:
        if (
            state.intake_mode != "legacy"
            or
            state.phase != "intake"
            or state.pending_field not in {"introduction", "home_institution", "year", "term"}
            or state.revision_mode
            or state.retry_available
            or state.confirmed_at is not None
            or state.pending_prompts
            or self.store.get_pending_advisor_turn(session_id) is not None
        ):
            return state, expected_state
        if state.pending_field == "introduction":
            next_question, next_field = _OPENING_QUESTION, "introduction"
        elif state.draft.facts.departure_year is None:
            next_question, next_field = _DEPARTURE_YEAR_QUESTION, "departure_year"
        else:
            next_question, next_field = _SUPPLEMENT_QUESTION, "additional_info"
        if state.pending_question == next_question and state.pending_field == next_field:
            return state, expected_state
        normalized = state.model_copy(update={
            "pending_question": next_question,
            "pending_field": next_field,
            "unresolved": [
                field for field in state.unresolved
                if field not in {"home_institution", "year", "term"}
            ],
        }, deep=True)
        data = normalized.model_dump(mode="json")
        try:
            self.store.save_advisor_state(
                session_id, data, expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision,
                expected_state=expected_state,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
        return normalized, data

    def _normalize_saved_preference_question(
        self, session_id: str, state: AdvisorState, expected_state: dict[str, Any]
    ) -> tuple[AdvisorState, dict[str, Any]]:
        """Upgrade old weather categories and remove a saved yes/no repeat on reload."""
        if (state.intake_mode != "structured_preferences"
                or state.phase not in {"intake", "review", "ready"}
                or state.revision_mode or state.retry_available
                or state.research_status == "running"
                or self.store.get_pending_advisor_turn(session_id) is not None):
            return state, expected_state
        old_factors = expected_state.get("draft", {}).get("preference_draft", {}).get("factors", [])
        old_confirmed = (expected_state.get("confirmed_preferences") or {}).get("factors", [])
        category_changed = (
            any(old.get("key") != factor.key for old, factor in zip(
                old_factors, state.draft.preference_draft.factors, strict=False
            ))
            or any(old.get("key") != factor.key for old, factor in zip(
                old_confirmed,
                state.confirmed_preferences.factors if state.confirmed_preferences else [],
                strict=False,
            ))
        )
        repeat_question = (
            state.phase == "intake" and state.pending_field == "preferences"
            and bool(state.draft.preference_draft.factors)
            and not state.draft.preference_draft.pending_items
            and redundant_preference_confirmation(state.pending_question)
        )
        if not category_changed and not repeat_question:
            return state, expected_state
        revision = state.summary_revision + 1
        research_status = "stale" if state.confirmed_at is not None and category_changed else state.research_status
        normalized = state.model_copy(update={
            "pending_question": _PREFERENCE_SUPPLEMENT if repeat_question else state.pending_question,
            "pending_field": "additional_info" if repeat_question else state.pending_field,
            "summary_revision": revision,
            "pending_confirmation": True,
            "research_status": research_status,
            "research_revision": None if research_status == "stale" else state.research_revision,
        }, deep=True)
        data = normalized.model_dump(mode="json")
        try:
            self.store.save_advisor_state(
                session_id, data, expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision, expected_state=expected_state,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
        if research_status == "stale":
            self.store.invalidate_research_jobs(session_id, revision)
        return normalized, data

    def _recover_legacy_preference_history(
        self, session_id: str, state: AdvisorState, state_data: dict[str, Any],
    ) -> tuple[AdvisorState, dict[str, Any]]:
        """Rebuild a missed clarification from already redacted old dialogue."""
        raw_preferences = state_data.get("draft", {}).get("preference_draft", {})
        if ("pending_items" in raw_preferences or not state.draft.preference_draft.pending_items
                or state.confirmed_at is not None or state.phase == "research"):
            return state, state_data
        draft = state.draft.model_copy(deep=True)
        original_texts = {item.original_text for item in draft.preference_draft.pending_items}
        first_original = min((index for index, turn in enumerate(state.history)
                             if turn.field == "preferences" and turn.redacted_answer
                             and any(text in turn.redacted_answer for text in original_texts)),
                             default=-1)
        if first_original < 0:
            return state, state_data
        for turn in state.history[first_original + 1:]:
            answer = turn.redacted_answer
            if turn.field != "preferences" or not answer or turn.skipped:
                continue
            for original_text in original_texts:
                answer = answer.replace(original_text, "")
            if not answer.strip(" ，,；;。\n"):
                continue
            saved_factors = [factor for factor in draft.preference_draft.factors
                             if factor.evidence and factor.evidence in answer]
            update_pending_preferences(
                draft.preference_draft,
                AdvisorAgentProposal(question=None, question_field=None, complete=True),
                answer, saved_factors,
            )
        if draft.preference_draft.pending_items == state.draft.preference_draft.pending_items:
            return state, state_data
        active = draft.preference_draft.pending_items[0] if draft.preference_draft.pending_items else None
        recovered = state.model_copy(update={
            "draft": draft,
            "pending_question": (
                f"你提到「{active.latest_text[:80]}」，想用什麼標準衡量這項偏好？"
                if active and state.pending_field == "preferences" else state.pending_question
            ),
            "summary_revision": state.summary_revision + 1,
            "pending_confirmation": True,
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, recovered.model_dump(mode="json"),
                expected_summary_revision=state.summary_revision,
                expected_turn_count=state.turn_count, expected_state=state_data,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError("stale_summary_revision", "資料已變更，請重新核對。", 409) from exc
        return recovered, recovered.model_dump(mode="json")

    def _recover_completed_core_from_history(
        self, session_id: str, state: AdvisorState, expected_state: dict[str, Any]
    ) -> AdvisorState:
        """Restore explicit core facts without closing an existing intake."""
        if (
            state.phase != "intake"
            or state.pending_field not in {*_INTRO_CORE_FIELDS, "home_institution", "year"}
            or state.revision_mode
            or state.retry_available
            or not self._uses_intro_flow(state)
        ):
            return state
        draft = state.draft.model_copy(deep=True)
        revised_fields = {
            turn.revised_field for turn in state.history if turn.revised_field is not None
        }
        for turn in state.history:
            if turn.skipped or not turn.redacted_answer:
                continue
            explicit = extract_explicit_core_facts(turn.redacted_answer, turn.field)
            if turn.field == "major":
                plain_major = self._plain_major_answer(turn.redacted_answer)
                if plain_major:
                    explicit["major"] = plain_major
            for name, value in explicit.items():
                if name not in revised_fields and getattr(draft.facts, name) in (None, ""):
                    setattr(draft.facts, name, value)
        if getattr(draft.facts, state.pending_field) in (None, ""):
            return state
        unresolved = sorted(set(state.unresolved) - {
            field for field in {*_INTRO_CORE_FIELDS, "home_institution", "year"}
            if getattr(draft.facts, field) not in (None, "")
        })
        changed = draft.facts != state.draft.facts
        research_status = "stale" if changed and state.confirmed_at else state.research_status
        recovered = state.model_copy(update={
            "phase": "intake",
            "pending_question": (
                _DEPARTURE_YEAR_QUESTION if draft.facts.departure_year is None
                else _SUPPLEMENT_QUESTION
            ),
            "pending_field": (
                "departure_year" if draft.facts.departure_year is None
                else "additional_info"
            ),
            "pending_confirmation": state.pending_confirmation or bool(changed and state.confirmed_at),
            "draft": draft,
            "unresolved": unresolved,
            "summary_revision": state.summary_revision + int(changed),
            "research_status": research_status,
            "research_revision": None if research_status == "stale" else state.research_revision,
        }, deep=True)
        try:
            self.store.save_advisor_state(
                session_id, recovered.model_dump(mode="json"),
                expected_turn_count=state.turn_count,
                expected_summary_revision=state.summary_revision,
                expected_state=expected_state,
            )
        except AdvisorConcurrencyError as exc:
            raise AdvisorRequestError(
                "concurrent_advisor_turn", "訪談已在另一個分頁變更，請重新載入。", 409
            ) from exc
        if research_status == "stale":
            self.store.invalidate_research_jobs(session_id, recovered.summary_revision)
        logger.info("Advisor intake restored from prior redacted answers: reason=known_pending_field")
        return recovered

    @staticmethod
    def _plain_major_answer(text: str | None) -> str | None:
        candidate = (text or "").strip().rstrip("。.!！?？").strip()
        if (
            0 < len(candidate) <= 40
            and candidate.endswith(("系", "學程", "組"))
            and not any(char.isspace() for char in candidate)
            and not candidate.startswith(("不知道", "沒有", "未定", "不是", "不確定", "我"))
            and "[" not in candidate
            and "]" not in candidate
        ):
            return candidate
        return None

    @staticmethod
    def _narrow_proposal_scope(
        state: AdvisorState,
        request: AdvisorTurnRequest,
        proposal: AdvisorAgentProposal,
    ) -> None:
        if state.intake_mode == "structured_preferences" and state.phase != "follow_up":
            ignored = sorted(proposal.fact_updates.model_dump(exclude_none=True))
            if ignored or proposal.clear_fields or proposal.remove_preference_keys:
                logger.warning(
                    "Advisor proposal narrowed: stage=scope reason=form_owned_facts fields=%s",
                    ignored,
                )
            proposal.fact_updates = type(proposal.fact_updates)()
            proposal.fact_evidence = {}
            proposal.clear_fields = []
            proposal.remove_preference_keys = []
            return
        target_field = request.revise_field or state.pending_field
        if target_field == "introduction" or request.skip or not request.revise_field:
            return
        allowed = {
            "language_tests": {"language_tests"},
            "preferences": set(),
        }.get(target_field, {target_field} if target_field else set())
        ignored = set()
        for name in type(proposal.fact_updates).model_fields:
            if name not in allowed and getattr(proposal.fact_updates, name) is not None:
                setattr(proposal.fact_updates, name, None)
                ignored.add(name)
        kept_clears = [name for name in proposal.clear_fields if name in allowed]
        ignored.update(set(proposal.clear_fields) - set(kept_clears))
        proposal.clear_fields = kept_clears
        if target_field != "preferences" and proposal.remove_preference_keys:
            proposal.remove_preference_keys = []
            ignored.add("preferences")
        if ignored:
            logger.warning(
                "Advisor proposal narrowed: stage=scope reason=out_of_scope_fact fields=%s",
                sorted(ignored),
            )

    def _validate_proposal_scope(
        self,
        state: AdvisorState,
        request: AdvisorTurnRequest,
        proposal: AdvisorAgentProposal,
    ) -> None:
        updates = proposal.fact_updates.model_dump(exclude_none=True)
        target_field = request.revise_field or state.pending_field
        allowed = {
            "language_tests": {"language_tests"},
            "preferences": set(),
        }.get(target_field, {target_field} if target_field else set())
        if target_field in {"introduction", "additional_info"} or not request.revise_field:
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
        return state.intake_mode == "legacy" and (state.pending_field == "introduction" or any(
            turn.field == "introduction" for turn in state.history
        ))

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
        is_follow_up: bool,
        *,
        preferences_only: bool = False,
    ) -> str | None:
        if proposal.complete:
            return "unresolved_fields_remaining" if remaining_follow_up else None
        field = proposal.question_field
        if field is None:
            return "question_field_missing"
        if preferences_only and field != "preferences":
            return "fact_question_not_allowed"
        if (
            field == "year"
            and proposal.question
            and "年級" not in proposal.question
            and any(word in proposal.question for word in ("學年", "哪一年", "年份", "西元", "民國"))
        ):
            return "ambiguous_year_question"
        if proposal.question and proposal.question.count("?") + proposal.question.count("？") > 1:
            return "multiple_questions"
        if proposal.question and previous_question and proposal.question.strip() == previous_question.strip():
            return "repeated_question"
        if not is_follow_up and field in {"home_institution", "year", "term"}:
            return "not_needed_in_intake"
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
            "departure_year": "預計出發年份",
            "major": "主修科系",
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
            if (factor.negated or not factor.evidence or not redacted_text
                    or factor.evidence not in redacted_text):
                discarded_count += 1
                continue
            factors.append(PreferenceFactor(
                key=factor.key, value=factor.value, evidence=factor.evidence,
                original_text=original_clause_for_quote(redacted_text, factor.evidence),
                confidence=factor.confidence, subjective=factor.subjective,
                negated=False, confirmed=False,
            ))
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
        expected_state: dict[str, Any],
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
                expected_state=expected_state,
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
        expected_state: dict[str, Any],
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
                expected_state=expected_state,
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
            "intake_mode": state.intake_mode,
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
            "language_references": [
                map_language_test(test).model_dump(mode="json")
                for test in state.draft.facts.language_tests
            ],
            "history": [turn.model_dump(mode="json") for turn in state.history],
            "unresolved": state.unresolved,
            "turn_count": state.turn_count,
            "can_continue_interview": (
                state.turn_count < self.max_turns
                and state.phase in {"intake", "review", "ready"}
                and state.research_status != "running"
                and not state.retry_available
                and state.service_error is None
            ),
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
