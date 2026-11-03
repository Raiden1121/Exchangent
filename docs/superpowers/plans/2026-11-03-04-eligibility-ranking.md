# Eligibility and Ranking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce auditable three-state eligibility checks and rank only schools whose home and host requirements are fully supported and met.

**Architecture:** Normalize reviewed home rules and verified host rules into typed conditions. A deterministic evaluator checks only fixed profile facts and evidence coverage; the LLM may explain its result but cannot change it. A separate ranker scores only user-confirmed, cited soft preferences among eligible candidates. A versioned geographic reference supplies an explicitly approximate neighboring-country factor.

**Tech Stack:** Python/Pydantic domain models, SQLite persistence, FastAPI, pytest; Azure chat model only for cited explanations.

**Spec:** `docs/superpowers/specs/2026-11-03-exchange-advisor-design.md`; Azure/NLP feature map: `docs/azure-nlp-map.md`.

## Global Constraints

- The existing `domain/eligibility.py` is a preliminary scaffold, not a validated decision engine. Tighten its rules before exposing a recommendation endpoint.
- A failed mandatory rule is `ineligible`; missing, unparsed, conflicting, stale, or unverified required evidence is `unknown`. `eligible` requires reviewed home evidence and verified readable host evidence with explicit requirement coverage.
- Never infer language conversions or grade-scale conversions. A required sub-score is checked independently.
- Keep repeated school names with separate program IDs and quotas distinct. Dated quota and deadline information never implies a live seat.
- LLM output cannot supply an uncited rule or override deterministic status. No Git commits or paid-resource creation.
- The existing `Profile` scaffold mixes fixed facts with `budget`, `preferred_countries`, `interests`, and `free_text`. Migrate these to confirmed free-text preferences per the spec; do not read unconfirmed draft factors or free text directly in the ranker.
- A geographic adjacency proxy is only a preference explanation. It cannot establish actual transport, visa eligibility, or application eligibility.

## Review Focus

- `test_missing_language_score_is_unknown`
- `test_failed_major_restriction_is_ineligible`
- `test_conflicting_home_and_host_sources_are_unknown`
- `test_stale_quota_needs_confirmation`
- `test_ranker_never_includes_unknown_candidate`
- `test_regional_travel_uses_confirmed_preference_and_geo_source`
- `test_free_text_cannot_change_gpa_eligibility`

---

### Task 1: Represent requirements without losing alternatives

**Files:** Extend `backend/src/exangent/domain/models.py` and `backend/src/exangent/domain/eligibility.py`; extend `backend/tests/test_eligibility.py`.

**Interfaces:** `Requirement` has side, field, operator, value, mandatory flag, source ID, and optional `all_of`/`any_of` groups. `ProfileFacts` supports home institution, degree, year, major, nationality if needed, GPA with stated scale, test type with overall/sub-scores and date, and intended term if needed. Budget/country/lifestyle/travel interests come from confirmed `PreferenceDraft`, not `ProfileFacts`. Unknown clauses remain `unparsed`.

- [ ] Write failing tests for `B2 English or B2 French`, IELTS overall plus four sub-scores, distinct TOEFL/IELTS/TOEIC tests, incompatible GPA scales, notice-wide restrictions, and a free-text preference that must not change score facts.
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

### Task 3: Provide a bounded neighboring-country signal

**Files:** Add a pinned source record under `backend/src/exangent/data/` and implement `backend/src/exangent/domain/geography.py`; extend `backend/tests/test_recommendations.py` and `samples/README.md` with dataset source/version.

**Interfaces:** `neighboring_countries(host_country_code) -> GeoSignal` returns distinct unambiguous land-adjacent country codes plus dataset name/version/URL. Generate the reference from the [Natural Earth Admin 0 countries dataset](https://www.naturalearthdata.com/downloads/50m-cultural-vectors/) at a pinned version and checksum; do not call a geocoding or travel service at recommendation time. If country identity, border classification, or source version is unresolved, return `unknown`. The signal says only that countries share a land border, not that travel is possible.

- [ ] Write failing fixture tests for a multi-border country, an island/no-land-border country, an unresolved country code, duplicate polygons, disputed-border ambiguity, and source metadata.
- [ ] Run targeted tests and confirm the missing geography behavior fails.
- [ ] Generate and review the small country-adjacency reference, implement the lookup and `geo_reference` evidence, and label it a rough proxy in responses. Add candidate-scoped geography evidence to retrieval for travel questions, never to eligibility rules.
- [ ] Rerun targeted tests and the backend suite; manually inspect representative results before using them in ranking.

### Task 4: Rank eligible schools by supported preferences

**Files:** Implement `backend/src/exangent/domain/ranking.py`; extend `backend/tests/test_recommendations.py`.

**Interfaces:** `rank_eligible(facts, confirmed_preferences, candidates, evidence) -> list[RankedCandidate]` returns at most five eligible candidates ordered by normalized matches for confirmed destination, budget, term, interests, and `regional_travel`. Equal weights are the default for factors the applicant confirmed; unknown facts receive no match and an explicit missing-data note. `regional_travel` uses Task 3's adjacency signal only when the host country is verified, names the adjacent countries, and cites the dataset version. Unconfirmed or negated draft factors are ignored.

- [ ] Write failing tests for eligible-only input, stable tie ordering, missing preference facts, budget currency ambiguity, unconfirmed/negated text, named versus generic nearby-country intent, and separately identified same-school programs.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement minimal scoring and evidence-backed explanations; do not score unselected factors.
- [ ] Rerun targeted tests and the backend suite.

### Task 5: Expose the recommendation contract

**Files:** Implement `backend/src/exangent/api/routes/recommendations.py`; extend `backend/tests/test_api.py` and `backend/tests/test_recommendations.py`.

**Interfaces:** `POST /api/sessions/{id}/recommendations` returns `{eligible, unknown, ineligible, evaluated_at}` with each candidate's school/program, checks, reasons, source references, and preference matches. Missing profile or unreviewed list is a typed 4xx error; unavailable Azure/web evidence is a typed 503/partial `unknown`, never fabricated eligibility.

- [ ] Write failing API tests for prerequisites, grouping, citation shape, cross-session isolation, and an empty eligible set with needed next evidence.
- [ ] Run targeted tests and confirm failure.
- [ ] Implement route orchestration and response models while keeping rule decisions in the domain layer.
- [ ] Rerun targeted and full backend tests.

**Completion evidence:** Fixed-data tests cover three statuses, source conflicts, language sub-scores, fixed-fact versus free-text separation, geographic source limits, and ranked-only eligible results. Live-service evidence is handled in plan 05.
