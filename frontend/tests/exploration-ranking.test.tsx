// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ExplorationRanking } from '../src/components/ExplorationRanking'

function rankedSchool(index: number, overrides: Record<string, unknown> = {}) {
  return {
    school_id: `school-${index}`,
    school_key: `school-key-${index}`,
    school_name: `University ${index}`,
    country: 'France',
    rank: index,
    home_status: 'met',
    score: 0.7,
    coverage: 0.5,
    best_program_id: `candidate-${index}`,
    preference_matches: [{
      preference_id: 'pref-destination', key: 'destination', value: 'France', status: 'matched',
      explanation: '位於已確認的目的地。', citations: [],
    }],
    mismatch_reasons: [],
    unknown_reasons: [],
    supplemental_prompts: [],
    administrative_todos: [{ requirement: { field: 'advisor_approval', value: true }, status: 'pending', citation: { excerpt: '須取得導師同意。' } }],
    programs: [{
      candidate: { id: `candidate-${index}`, name: `University ${index}`, country: 'France', program: 'Exchange' },
      home_status: 'met', score: 0.7, coverage: 0.5, preference_matches: [], home_checks: [], home_issues: [], supplemental_prompts: [], administrative_todos: [],
    }],
    facts: [{
      id: `fact-${index}`, school_id: `school-key-${index}`, field: 'overview', value: `University ${index} 位於法國。`,
      excerpt: `University ${index} 位於法國巴黎。`, source_id: `source-${index}`, source_type: 'school_material',
      source_title: '法國交換學校資料 2026', source_url: null, source_page: 12, content_hash: 'a'.repeat(64),
      observed_at: null, document_year: '2026-2027', valid_period: null, status: 'usable',
    }],
    source_gaps: [],
    source_warnings: [],
    host_status: { status: 'not_checked', label: '交換校限制尚未核對', reasons: [], sources: [] },
    ...overrides,
  }
}

function rankingResponse(overrides: Record<string, unknown> = {}) {
  const all = Array.from({ length: 12 }, (_, index) => rankedSchool(index + 1))
  return {
    snapshot_id: 'snapshot-1', revision: 1, job_id: 'job-1', status: 'running', provisional: true,
    selection_version: 'selection-1', score_enabled: true, weights: { 'pref-destination': 3 },
    preferences: [{ id: 'pref-destination', key: 'destination', value: 'France', default_weight: 3 }],
    top10: all.slice(0, 10), all, unknown: [], ineligible: [],
    ...overrides,
  }
}

function jobResponse(overrides: Record<string, unknown> = {}) {
  return {
    job_id: 'job-1', status: 'running', phase: 'research', processed_schools: 8, total_schools: 25,
    batch_size: 20, batch_history: [], outcomes: [], gaps: ['University 9: 公開資料搜尋暫時失敗。'],
    created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:01:00Z',
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('starts exploration automatically, shows provisional progress, source year and page, and all ranked schools', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', status: 'queued', total_schools: 25, processed_schools: 0, batch_size: 20 }, 202))
    .mockResolvedValueOnce(jsonResponse(jobResponse()))
    .mockResolvedValueOnce(jsonResponse(rankingResponse()))
  vi.stubGlobal('fetch', fetchMock)
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  expect(await screen.findByText('初步符合本校條件的適配排名')).toBeTruthy()
  expect(await screen.findByText(/暫時排名/)).toBeTruthy()
  expect(await screen.findByText('8 / 25 所學校')).toBeTruthy()
  expect(screen.getByText(/公開資料搜尋暫時失敗/)).toBeTruthy()
  expect(screen.getAllByText(/資料年份：2026-2027/)).toHaveLength(10)
  expect(screen.getAllByText(/第 12 頁/)).toHaveLength(10)
  expect(screen.getAllByRole('article')).toHaveLength(10)

  const startCall = fetchMock.mock.calls[0]
  expect(String(startCall[0])).toContain('/exploration')
  expect((startCall[1] as RequestInit).method).toBe('POST')
  expect((startCall[1] as RequestInit).body).toBeUndefined()

  await userEvent.click(screen.getByRole('button', { name: '查看完整排名（12）' }))
  expect(screen.getAllByRole('article')).toHaveLength(12)
})

it('expands a school introduction, sends the selected school to Step 5, and distinguishes host warnings', async () => {
  const mismatch = rankedSchool(1, {
    host_status: { status: 'restriction_mismatch', label: '交換校限制不符', reasons: ['交換校要求法語 B2，目前資料不符。'], sources: [] },
  })
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', status: 'queued', total_schools: 1, processed_schools: 0, batch_size: 20 }, 202))
    .mockResolvedValueOnce(jsonResponse(jobResponse({ status: 'complete', processed_schools: 1, total_schools: 1, gaps: [] })))
    .mockResolvedValueOnce(jsonResponse(rankingResponse({ status: 'complete', provisional: false, all: [mismatch], top10: [mismatch] })))
  vi.stubGlobal('fetch', fetchMock)
  const onSelectSchool = vi.fn()
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={onSelectSchool} onSupplementHomeFacts={vi.fn()} />)

  const card = await screen.findByRole('article', { name: /University 1/ })
  expect(within(card).getByText(/交換校官方限制不符/)).toBeTruthy()
  await userEvent.click(within(card).getByRole('button', { name: '查看學校介紹' }))
  expect(within(card).getByText(/位於法國巴黎/)).toBeTruthy()
  await userEvent.click(within(card).getByRole('button', { name: '查看學校詳情' }))
  expect(onSelectSchool).toHaveBeenCalledWith({ schoolId: 'school-1', schoolName: 'University 1' })
})

it('supports keyboard weight adjustment, persists the revision, reloads saved weights, and links unknown home facts to Step 3', async () => {
  const unknown = rankedSchool(2, {
    rank: null, home_status: 'unknown', score: null, coverage: 0,
    unknown_reasons: ['尚缺最低 GPA 資料。'], supplemental_prompts: ['請補充最低 GPA。'],
    programs: [{ candidate: { id: 'candidate-2', name: 'University 2', country: 'France', program: 'Exchange' }, home_status: 'unknown', score: null, coverage: 0, preference_matches: [], home_checks: [], home_issues: [], supplemental_prompts: ['請補充最低 GPA。'], administrative_todos: [] }],
  })
  const initialRanking = rankingResponse({ all: [unknown], top10: [], unknown: [unknown], preferences: [{ id: 'pref-destination', key: 'destination', value: 'France', default_weight: 3 }] })
  const updatedRanking = { ...initialRanking, revision: 2, weights: { 'pref-destination': 4 } }
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', status: 'queued', total_schools: 1, processed_schools: 0, batch_size: 20 }, 202))
    .mockResolvedValueOnce(jsonResponse(jobResponse({ status: 'complete', processed_schools: 1, total_schools: 1, gaps: [] })))
    .mockResolvedValueOnce(jsonResponse(initialRanking))
    .mockResolvedValueOnce(jsonResponse(updatedRanking))
  vi.stubGlobal('fetch', fetchMock)
  const onSupplementHomeFacts = vi.fn()
  const view = render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={onSupplementHomeFacts} />)

  expect(await screen.findByText(/最低 GPA/)).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '補充本校資格資料' }))
  expect(onSupplementHomeFacts).toHaveBeenCalledOnce()
  const slider = screen.getByRole('slider', { name: /目的地.*France/ })
  slider.focus()
  await userEvent.keyboard('{ArrowRight}')
  // jsdom does not apply a range input's native keyboard default value change.
  fireEvent.change(slider, { target: { value: '4' } })
  await waitFor(() => expect((slider as HTMLInputElement).value).toBe('4'))
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
  const saveRequest = fetchMock.mock.calls[3]
  expect(String(saveRequest[0])).toContain('/exploration/weights')
  expect(JSON.parse(String((saveRequest[1] as RequestInit).body))).toMatchObject({ expected_revision: 1, weights: { 'pref-destination': 4 } })

  view.unmount()
  const reloadFetch = vi.fn()
    .mockResolvedValueOnce(jsonResponse(jobResponse({ status: 'complete', processed_schools: 1, total_schools: 1, gaps: [] })))
    .mockResolvedValueOnce(jsonResponse(updatedRanking))
  vi.stubGlobal('fetch', reloadFetch)
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  expect(await screen.findByRole('slider', { name: /目的地.*France/ })).toHaveProperty('value', '4')
  expect(String(reloadFetch.mock.calls[0][0])).toContain('/exploration/job-1')
})

it('keeps host warnings separate from home eligibility and lists known ineligible schools outside the ranking', async () => {
  const ineligible = rankedSchool(3, { rank: null, home_status: 'unmet', mismatch_reasons: ['本校最低 GPA 為 3.0。'] })
  const response = rankingResponse({
    all: [], top10: [], ineligible: [ineligible],
    status: 'complete', provisional: false,
  })
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1', status: 'queued', total_schools: 1, processed_schools: 0, batch_size: 20 }, 202))
    .mockResolvedValueOnce(jsonResponse(jobResponse({ status: 'complete', processed_schools: 1, total_schools: 1, gaps: [] })))
    .mockResolvedValueOnce(jsonResponse(response))
  vi.stubGlobal('fetch', fetchMock)
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: /本校條件明確不符/ })).toBeTruthy()
  expect(screen.getByText(/本校最低 GPA 為 3.0/)).toBeTruthy()
  expect(screen.queryByRole('article', { name: /University 3/ })).toBeNull()
})
