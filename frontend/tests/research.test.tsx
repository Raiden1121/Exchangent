// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import type { AdvisorResponse } from '../src/api/client'
import { AdvisorInterview } from '../src/components/AdvisorInterview'
import { ResearchProgress } from '../src/components/ResearchProgress'

function advisorState(overrides: Partial<AdvisorResponse> = {}): AdvisorResponse {
  return {
    phase: 'review',
    question: null,
    question_field: null,
    pending_prompts: [],
    deferred_prompts: [],
    draft: {
      facts: {
        home_institution: 'Home University',
        degree: 'Bachelor',
        year: 3,
        departure_year: 2027,
        major: 'Computer Science',
        grade: 3.8,
        grade_scale: '4.3',
        language_tests: [],
        language_levels: [],
        nationality: 'Taiwan',
        term: '2027 Fall',
      },
      preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] },
    },
    history: [],
    unresolved: [],
    turn_count: 8,
    summary_revision: 2,
    confirmed_revision: 2,
    pending_confirmation: false,
    confirmed_at: '2026-11-15T00:00:00Z',
    confirmed_facts: {
      home_institution: 'Home University',
      degree: 'Bachelor',
      year: 3,
      departure_year: 2027,
      major: 'Computer Science',
      grade: 3.8,
      grade_scale: '4.3',
      language_tests: [],
      language_levels: [],
      nationality: 'Taiwan',
      term: '2027 Fall',
    },
    confirmed_preferences: { factors: [] },
    research_status: 'not_started',
    agent_status: 'available',
    service_error: null,
    ...overrides,
  }
}

function candidates(count = 1) {
  return Array.from({ length: count }, (_, index) => ({
    id: `candidate-${index + 1}`,
    document_id: 'document-1',
    name: `University ${index + 1}`,
    country: 'Japan',
    program: 'Exchange',
  }))
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('gates research until the summary and at least one reviewed school row are ready', () => {
  const { rerender } = render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState({ confirmed_at: null, confirmed_facts: null, confirmed_preferences: null })} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} />,
  )

  expect((screen.getByRole('button', { name: '開始研究' }) as HTMLButtonElement).disabled).toBe(true)

  rerender(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={[]} onAdvisorStateRefresh={vi.fn()} />,
  )
  expect((screen.getByRole('button', { name: '開始研究' }) as HTMLButtonElement).disabled).toBe(true)

  rerender(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} />,
  )
  expect((screen.getByRole('button', { name: '開始研究' }) as HTMLButtonElement).disabled).toBe(false)
})

it('asks for a new research run after confirmed applicant or school data changes', () => {
  const { rerender } = render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState({ research_status: 'stale' })} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} />,
  )
  expect(screen.getByText(/已確認的申請資料已變更/)).toBeTruthy()

  rerender(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} documentsChanged />,
  )
  expect(screen.getByText(/核對後的學校資料已變更/)).toBeTruthy()
})

it('asks the applicant to narrow a selection above 20 without polling a job', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(
    jsonResponse({ status: 'narrowing_required', limit: 20, question: '請選 20 個以內。' }),
  )
  vi.stubGlobal('fetch', fetchMock)
  render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates(21)} onAdvisorStateRefresh={vi.fn()} />,
  )

  await userEvent.click(screen.getByRole('button', { name: '開始研究' }))

  expect(await screen.findByText('請選 20 個以內。')).toBeTruthy()
  expect(fetchMock).toHaveBeenCalledTimes(1)
  const request = JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))
  expect(request.candidate_ids).toHaveLength(21)
  expect(fetchMock.mock.calls[0][0]).toContain('/advisor/research')
})

it('shows research progress, source dates, cache/search status, and refreshable outcomes', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', status: 'queued' }, 202))
    .mockResolvedValueOnce(jsonResponse({
      job_id: 'job-1',
      status: 'complete',
      phase: 'ready',
      progress: 1,
      total: 1,
      message: '研究完成',
      source_coverage: { ready: 1, awaiting_approval: 0, failed: 0, stale: 0 },
      missing_fields: [],
      approval_requests: [],
      outcomes: [{
        candidate_id: 'candidate-1',
        status: 'ready',
        research_steps: ['search', 'cache_hit'],
        sources: [{
          title: 'Exchange requirements',
          canonical_url: 'https://example.edu/exchange',
          fetched_at: '2026-11-14T04:00:00Z',
          approval_status: 'approved',
          freshness: 'fresh',
        }],
        errors: [],
      }],
    }))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} />,
  )

  await userEvent.click(screen.getByRole('button', { name: '開始研究' }))

  const outcome = await screen.findByRole('article', { name: 'University 1' })
  expect(within(outcome).getByText('搜尋官方來源')).toBeTruthy()
  expect(within(outcome).getByText('使用快取')).toBeTruthy()
  expect(within(outcome).getByText(/2026年11月14日/)).toBeTruthy()
  expect(screen.getByText('1 / 1')).toBeTruthy()
  expect((screen.getByRole('button', { name: '重新研究' }) as HTMLButtonElement).disabled).toBe(false)
})

it('shows official-source approval actions and refreshes the job after a decision', async () => {
  const pending = {
    job_id: 'job-approval', status: 'awaiting_approval', phase: 'research', progress: 1, total: 1,
    message: '請先確認待核准的來源。', source_coverage: { ready: 0, awaiting_approval: 1, failed: 0, stale: 0 },
    missing_fields: [],
    approval_requests: [{ candidate_id: 'candidate-1', canonical_url: 'https://example.edu/exchange', title: '交換計畫' }],
    outcomes: [{ candidate_id: 'candidate-1', status: 'awaiting_approval', research_steps: ['search'], sources: [{
      title: '交換計畫', canonical_url: 'https://example.edu/exchange', fetched_at: '2026-11-14T04:00:00Z', approval_status: 'pending', freshness: 'fresh',
    }], errors: [] }],
  }
  const ready = { ...pending, status: 'complete', phase: 'ready', message: '來源確認完成。', approval_requests: [], outcomes: [{ ...pending.outcomes[0], status: 'ready', sources: [{ ...pending.outcomes[0].sources[0], approval_status: 'approved' }] }] }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-approval', status: 'queued' }, 202))
    .mockResolvedValueOnce(jsonResponse(pending))
    .mockResolvedValueOnce(jsonResponse({ status: 'approved' }))
    .mockResolvedValueOnce(jsonResponse(ready))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates()} onAdvisorStateRefresh={vi.fn()} />,
  )

  await userEvent.click(screen.getByRole('button', { name: '開始研究' }))
  await userEvent.click(await screen.findByRole('button', { name: '核准此來源：交換計畫' }))

  expect(await screen.findByText('來源確認完成。')).toBeTruthy()
  expect(fetchMock.mock.calls[2][0]).toContain('/advisor/sources/candidate-1')
  expect((fetchMock.mock.calls[2][1] as RequestInit).method).toBe('PUT')
})

it('surfaces a single follow-up and returns control to the interview so it can be answered or skipped', async () => {
  const refresh = vi.fn().mockResolvedValue(undefined)
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-follow-up', status: 'queued' }, 202))
    .mockResolvedValueOnce(jsonResponse({
      job_id: 'job-follow-up', status: 'complete', phase: 'follow_up', progress: 1, total: 1,
      message: '研究完成，需補問一項資料。', source_coverage: { ready: 1, awaiting_approval: 0, failed: 0, stale: 0 },
      missing_fields: [{ field: 'grade', candidate_id: 'candidate-1', question: '主辦校要求的最低 GPA 是多少？', reason: 'host_requirement' }],
      approval_requests: [], outcomes: [],
    }))
  vi.stubGlobal('fetch', fetchMock)
  render(
    <ResearchProgress sessionId="session-1" advisorState={advisorState()} reviewedCandidates={candidates()} onAdvisorStateRefresh={refresh} />,
  )

  await userEvent.click(screen.getByRole('button', { name: '開始研究' }))

  expect(await screen.findByText('主辦校要求的最低 GPA 是多少？')).toBeTruthy()
  expect(screen.getByText(/回答這一題，或選擇/)).toBeTruthy()
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1))
})

it('keeps skip and correction controls available for the follow-up phase', async () => {
  const followUp = advisorState({
    phase: 'follow_up',
    question: '主辦校要求的最低 GPA 是多少？',
    question_field: 'grade',
  })
  const onTurn = vi.fn().mockResolvedValue(true)
  render(
    <AdvisorInterview
      state={followUp}
      loading={false}
      busy={false}
      error={null}
      onTurn={onTurn}
    />,
  )

  expect(screen.getByText('主辦校要求的最低 GPA 是多少？')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '略過此題' }))
  expect(onTurn).toHaveBeenCalledWith({ skip: true })
})
