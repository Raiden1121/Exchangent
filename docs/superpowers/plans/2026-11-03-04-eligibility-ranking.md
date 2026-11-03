# Eligibility and Ranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce auditable three-state eligibility checks and rank only schools whose home and host requirements are fully supported and met.

**Architecture:** Normalize reviewed home rules and verified host rules into typed conditions. A deterministic evaluator checks profile facts and evidence coverage; the LLM may explain its result but cannot change it. A separate ranker scores cited preference matches among eligible candidates.

**Tech Stack:** Python/Pydantic domain models, SQLite persistence, FastAPI, pytest; Azure chat model only for cited explanations.

**Spec:** `docs/superpowers/specs/2026-11-03-exchange-advisor-design.md`

## Global Constraints

- The existing `domain/eligibility.py` is a preliminary scaffold, not a validated decision engine. Tighten its rules before exposing a recommendation endpoint.
- A failed mandatory rule is `ineligible`; missing, unparsed, conflicting, stale, or unverified required evidence is `unknown`. `eligible` requires reviewed home evidence and verified readable host evidence with explicit requirement coverage.
- Never infer language conversions or grade-scale conversions. A required sub-score is checked independently.
- Keep repeated school names with separate program IDs and quotas distinct. Dated quota and deadline information never implies a live seat.
- LLM output cannot supply an uncited rule or override deterministic status. No Git commits or paid-resource creation.

## Review Focus

- `test_missing_language_score_is_unknown`
- `test_failed_major_restriction_is_ineligible`
- `test_conflicting_home_and_host_sources_are_unknown`
- `test_stale_quota_needs_confirmation`
- `test_ranker_never_includes_unknown_candidate`

---

### Task 1: Represent requirements without losing alternatives

**Files:** Extend `backend/src/exangent/domain/models.py` and `backend/src/exangent/domain/eligibility.py`; extend `backend/tests/test_eligibility.py`.

**Interfaces:** `Requirement` has side, field, operator, value, mandatory flag, source ID, and optional `all_of`/`any_of` groups. Supported profile fields include degree, year, major, nationality, GPA with stated scale, test type with overall/sub-scores and date, and intended term. Unknown clauses remain `unparsed`.

- [ ] Write failing tests for `B2 English or B2 French`, IELTS overall plus four sub-scores, distinct TOEFL/IELTS/TOEIC tests, incompatible GPA scales, and notice-wide restrictions.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement typed conditions and three-state group evaluation without guessing conversions.
- [ ] Rerun targeted tests and the backend suite.

### Task 2: Enforce complete home and host evidence

**Files:** Extend `backend/src/exangent/domain/eligibility.py`, `backend/src/exangent/services/web_research.py`, and `backend/src/exangent/adapters/store.py`; extend `backend/tests/test_eligibility.py` and `backend/tests/test_recommendations.py`.

**Interfaces:** `evaluate(profile, candidate, home_rules, host_rules, evidence_state) -> Eligibility` returns overall `eligible|ineligible|unknown`, per-rule `met|unmet|unknown`, citations, and missing/conflict reasons. Explicit coverage records that a confirmed source was read even when it states no extra restriction.

- [ ] Write failing tests for unreviewed rows, missing host page, unparsed rule, failed major/degree/year rule, conflict between sources, and stale quota or deadline.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement precedence and coverage checks. A conflict becomes `unknown` with both citations. A clearly failed trusted mandatory condition remains `ineligible` even when other fields are missing.
- [ ] Rerun targeted tests and the backend suite.

### Task 3: Rank eligible schools by supported preferences

**Files:** Implement `backend/src/exangent/domain/ranking.py`; extend `backend/tests/test_recommendations.py`.

**Interfaces:** `rank_eligible(profile, candidates, evidence) -> list[RankedCandidate]` returns at most five candidates ordered by normalized matches for selected country, budget, term, language, and stated interests, with cited match reasons. Equal weights are the default for factors the applicant selected; unknown facts receive zero and an explicit missing-data note.

- [ ] Write failing tests for eligible-only input, stable tie ordering, missing preference facts, budget currency ambiguity, and separately identified same-school programs.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement minimal scoring and evidence-backed explanations; do not score unselected factors.
- [ ] Rerun targeted tests and the backend suite.

### Task 4: Expose the recommendation contract

**Files:** Implement `backend/src/exangent/api/routes/recommendations.py`; extend `backend/tests/test_api.py` and `backend/tests/test_recommendations.py`.

**Interfaces:** `POST /api/sessions/{id}/recommendations` returns `{eligible, unknown, ineligible, evaluated_at}` with each candidate's school/program, checks, reasons, source references, and preference matches. Missing profile or unreviewed list is a typed 4xx error; unavailable Azure/web evidence is a typed 503/partial `unknown`, never fabricated eligibility.

- [ ] Write failing API tests for prerequisites, grouping, citation shape, cross-session isolation, and an empty eligible set with needed next evidence.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement route orchestration and response models while keeping rule decisions in the domain layer.
- [ ] Rerun targeted and full backend tests.

**Completion evidence:** Fixed-data tests cover three statuses, source conflicts, language sub-scores, and ranked-only eligible results. Live-service evidence is handled in plan 05.
