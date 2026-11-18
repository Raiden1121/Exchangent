# Step 4 Reveal Schools After Research Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Step 4 shows Agent progress during research and reveals the full school comparison only after every selected school has been processed and the current job's final ranking is loaded.

**Architecture:** Keep backend progressive snapshots and polling intact. Derive one front-end display gate from the current job's terminal status, processed count, job ID, and ranking revision; use it for preference controls, all school lists, and the selection tray.

**Tech Stack:** React, TypeScript, Vitest, Testing Library.

**Spec:** `docs/superpowers/specs/2026-11-18-step4-reveal-schools-after-research-design.md`

## Global Constraints

- Keep backend research and progressive persistence unchanged.
- Preserve sourced facts, failure gaps, ranking calculations, and the five-school selection limit.
- Do not start or restart the user's backend; do not stage or commit changes.

## Review Focus

- A running job with an already cached ranking must show progress but no school cards, weights, or selection tray.
- A completed job whose ranking belongs to an older job must keep the school lists hidden.
- A completed job whose ranking revision lags the job must keep the lists hidden until the current snapshot arrives.
- A completed job with a lagging snapshot must continue polling and reveal the cards once the final snapshot arrives.
- A newly started job must not briefly show the previous job's cards while its first progress request is pending.
- A newly started job must not show the previous job's completed progress or qualification callout.
- A partial final job must reveal the school lists and retain the retry action; retry must hide them again.
- A failed job with an old ranking must not reveal the school lists.

---

### Task 1: Gate Step 4 comparison on final job and ranking

**Files:**
- Modify: `frontend/src/components/ExplorationRanking.tsx`
- Test: `frontend/tests/exploration-ranking.test.tsx`

**Interfaces:**
- Consumes: `ExplorationJobResponse`, `ExplorationRankingResponse`, and existing polling state.
- Produces: local `canShowSchoolResults(job: ExplorationJobResponse | null, ranking: ExplorationRankingResponse | null, activeJobId: string | null): boolean` in `ExplorationRanking.tsx`.

- [x] **Step 1: Write failing UI tests**

  Add tests for each Review Focus condition. Check the active progress panel and waiting text while `queued`/`running`; check that weights, school article, and selection tray are absent. Check full reveal for `complete` and `partial` with matching job and revision. After clicking retry, check the previous cards disappear immediately. Return an old ranking first and the final revision on the next poll; assert the card eventually appears. Start a second job while its first progress request is pending; assert the old card and progress disappear.

- [x] **Step 2: Run targeted tests and confirm expected failures**

  Run: `npm test -- tests/exploration-ranking.test.tsx` in `frontend`.
  Expected: New concealment tests fail against provisional rendering.

- [x] **Step 3: Implement the display gate**

  Implement `canShowSchoolResults(job, ranking, activeJobId)` with terminal statuses `complete` and `partial`, `processed_schools >= total_schools`, matching the active `job_id`, and `ranking.revision >= (job.ranking_revision ?? 0)`. Use it to render preference controls, results, and selection tray. Hide them immediately while a retry request is pending. Show progress and qualification copy only for the active job. During active research show `全部學校研究結束後，會一起顯示排名與學校介紹。`; after terminal status without a current ranking show final-ranking loading text and keep polling. Preserve retry controls.

- [x] **Step 4: Run targeted tests and confirm all pass**

  Run: `npm test -- tests/exploration-ranking.test.tsx` in `frontend`.
  Expected: All tests in the file pass.

- [x] **Step 5: Run complete frontend verification**

  Run: `npm test` and `npm run build` in `frontend`, then `git diff --check` in the repository.
  Expected: Tests, TypeScript/Vite build, and whitespace check pass.
