# Eligibility and Ranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Use the confirmed conversational summary and current home/host evidence to produce auditable three-state eligibility checks, request missing facts, and rank only fully supported eligible programs.

**Architecture:** Normalize reviewed home rules and session-approved, fresh host rules into typed conditions. A deterministic evaluator checks confirmed fixed facts and evidence coverage, returning missing fields to the plan 03 Agent for a second question round. A separate ranker scores confirmed soft preferences among eligible candidates. The LLM explains results with validated citations and cannot change them. A versioned geographic reference supplies an explicitly approximate neighboring-country factor.

**Tech Stack:** Python/Pydantic domain models, SQLite persistence, FastAPI, pytest; Azure chat model only for cited explanations.

**Spec:** `docs/superpowers/specs/2026-11-03-exchange-advisor-design.md`; Azure/NLP feature map: `docs/azure-nlp-map.md`.

## Global Constraints

- The existing `domain/eligibility.py` is a preliminary scaffold, not a validated decision engine. Tighten its rules before exposing a recommendation endpoint.
- A failed trusted mandatory rule is `ineligible`; missing, unparsed, conflicting, stale, or unverified required evidence is `unknown`. `eligible` requires reviewed home evidence and a fresh, session-approved, readable host source with explicit requirement coverage.
- Never infer language conversions or grade-scale conversions. A required sub-score is checked independently.
- Keep repeated school names with separate program IDs and quotas distinct. Dated quota and deadline information never implies a live seat.
- LLM output cannot supply an uncited rule or override deterministic status. No Git commits or paid-resource creation.
- The existing `Profile` scaffold mixes fixed facts with `budget`, `preferred_countries`, `interests`, and `free_text`. Consume plan 03's confirmed `ProfileFacts` and `ConfirmedPreference` snapshot; do not read draft factors or free text directly in the evaluator/ranker. Editing the summary invalidates results from the old revision.
- The evaluator returns `missing_fields` with cited host-rule context. The Agent asks relevant follow-up questions after research, one at a time; skipped answers leave affected checks `unknown`. The Agent cannot set eligibility or expand the reviewed candidate pool.
- A geographic adjacency proxy is only a preference explanation. It cannot establish actual transport, visa eligibility, or application eligibility.

## Review Focus

- `test_missing_language_score_is_unknown`
- `test_failed_major_restriction_is_ineligible`
- `test_conflicting_home_and_host_sources_are_unknown`
- `test_stale_quota_needs_confirmation`
- `test_ranker_never_includes_unknown_candidate`
- `test_regional_travel_uses_confirmed_preference_and_geo_source`
- `test_free_text_cannot_change_gpa_eligibility`
- `test_host_discovered_requirement_triggers_follow_up`
- `test_expired_host_page_never_yields_eligible`

---

### Task 1: Represent requirements without losing alternatives

**Files:** Extend `backend/src/exangent/domain/models.py` and `backend/src/exangent/domain/eligibility.py`; extend `backend/tests/test_eligibility.py`.

**Interfaces:** `Requirement` has side, field, operator, value, mandatory flag, source ID, and optional `all_of`/`any_of` groups. `ProfileFacts` comes from the latest confirmed advisor summary and supports home institution, degree, year, major, nationality if needed, GPA with stated scale, test type with overall/sub-scores and date, and intended term if needed. Budget/country/lifestyle/travel interests come from `ConfirmedPreference`, not `ProfileFacts`. Unknown clauses remain `unparsed`.

- [ ] Write failing tests for `B2 English or B2 French`, IELTS overall plus four sub-scores, distinct TOEFL/IELTS/TOEIC tests, incompatible GPA scales, notice-wide restrictions, and a free-text preference that must not change score facts.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement typed conditions and three-state group evaluation without guessing conversions.
- [ ] Rerun targeted tests and the backend suite.

### Task 2: Enforce complete home and host evidence

**Files:** Extend `backend/src/exangent/domain/eligibility.py`, `backend/src/exangent/services/web_research.py`, and `backend/src/exangent/adapters/store.py`; extend `backend/tests/test_eligibility.py` and `backend/tests/test_recommendations.py`.

**Interfaces:** `evaluate(confirmed_facts, candidate, home_rules, host_rules, evidence_state) -> Eligibility` returns overall `eligible|ineligible|unknown`, per-rule `met|unmet|unknown`, citations, `missing_fields`, and conflict/staleness reasons. Evidence state includes topic freshness, page version, and this session's host-source approval. Explicit coverage records that a confirmed source was read even when it states no extra restriction.

- [x] Write failing tests for unreviewed rows, missing/unapproved/expired host page, unparsed rule, failed major/degree/year rule, conflict between sources, stale quota or deadline, and a newly found requirement needing one follow-up fact.
- [x] Run targeted tests and confirm failure.
- [x] Implement precedence, freshness, and coverage checks. A conflict becomes `unknown` with both citations. A clearly failed trusted mandatory condition remains `ineligible` even when other fields are missing. Return typed missing-field prompts to the plan 03 advisor service; a skipped answer keeps `unknown`.
- [x] Rerun targeted tests and the backend suite.

### Task 3: Provide a bounded neighboring-country signal

**Files:** Add a pinned source record under `backend/src/exangent/data/` and implement `backend/src/exangent/domain/geography.py`; extend `backend/tests/test_recommendations.py` and `samples/README.md` with dataset source/version.

**Interfaces:** `neighboring_countries(host_country_code) -> GeoSignal` returns distinct unambiguous land-adjacent country codes plus dataset name/version/URL. Generate the reference from the [Natural Earth Admin 0 countries dataset](https://www.naturalearthdata.com/downloads/50m-cultural-vectors/) at a pinned version and checksum; do not call a geocoding or travel service at recommendation time. If country identity, border classification, or source version is unresolved, return `unknown`. The signal says only that countries share a land border, not that travel is possible.

- [x] Write failing fixture tests for a multi-border country, an island/no-land-border country, an unresolved country code, duplicate polygons, disputed-border ambiguity, and source metadata.
- [x] Run targeted tests and confirm the missing geography behavior fails.
- [x] Generate and review the small country-adjacency reference, implement the lookup and `geo_reference` evidence, and label it a rough proxy in responses. Add candidate-scoped geography evidence to retrieval for travel questions, never to eligibility rules.
- [x] Rerun targeted tests and the backend suite; manually inspect representative results before using them in ranking.

### Task 4: Rank eligible schools by supported preferences

**Files:** Implement `backend/src/exangent/domain/ranking.py`; extend `backend/tests/test_recommendations.py`.

**Interfaces:** `rank_eligible(facts, confirmed_preferences, candidates, evidence) -> list[RankedCandidate]` returns at most five eligible candidates ordered by normalized matches for confirmed destination, budget, term, interests, and `regional_travel`. Inputs share the latest confirmed summary revision and fresh evidence versions. Equal weights are the default for confirmed factors; unknown facts receive no match and a missing-data note. `regional_travel` uses Task 3's adjacency signal only when the host country is verified, names adjacent countries, and cites the dataset version. Unconfirmed or negated draft factors are ignored.

- [x] Write failing tests for eligible-only input, stale source/revision exclusion, stable tie ordering, missing preference facts, budget currency ambiguity, unconfirmed/negated text, named versus generic nearby-country intent, and separately identified same-school programs.
- [x] Run targeted tests and confirm failure.
- [x] Implement minimal scoring and evidence-backed explanations; do not score unselected factors.
- [x] Rerun targeted tests and the backend suite.

### Task 5: Expose the recommendation contract

**Files:** Implement `backend/src/exangent/api/routes/recommendations.py`; extend `backend/tests/test_api.py` and `backend/tests/test_recommendations.py`.

**Interfaces:** `POST /api/sessions/{id}/recommendations` requires the plan 03 confirmed summary, reviewed list, and completed research/follow-up state. It returns `{eligible, unknown, ineligible, evaluated_at, summary_revision}` with each candidate's school/program, checks, missing fields, reasons, source URL/page and fetched date, and preference matches. Pending follow-up returns typed missing-field guidance; unavailable Azure/web evidence is a typed 503/partial `unknown`, never fabricated eligibility.

- [ ] Write failing API tests for unconfirmed or revised summary, pending follow-up, grouping, citation/source-date shape, cross-session isolation, and an empty eligible set with needed next evidence.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement route orchestration and response models while keeping rule decisions in the domain layer.
- [ ] Rerun targeted and full backend tests.

**Completion evidence:** Fixed-data tests cover three statuses, source conflicts, language sub-scores, fixed-fact versus free-text separation, geographic source limits, and ranked-only eligible results. Live-service evidence is handled in plan 05.
