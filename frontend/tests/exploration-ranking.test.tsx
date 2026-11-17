// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ExplorationRanking } from '../src/components/ExplorationRanking'

function school(index: number, overrides: Record<string, unknown> = {}) {
  return {
    school_id: `school-${index}`, school_key: `school-${index}`, school_name: `University ${index}`,
    country: 'France', city: 'Paris', rank: index, home_status: 'unknown', score: .8,
    coverage: .5, best_program_id: null, monthly_cost: null,
    cost_evidence: { status: 'missing', reason: '尚未找到可核對的生活費數字。', partial_facts: [] },
    preference_matches: [{ preference_id: 'destination', key: 'destination', value: 'France', status: 'matched', explanation: '位於已確認的目的地。', citations: [] }],
    mismatch_reasons: [], unknown_reasons: ['缺少可核對的本校公告資格規則。'],
    supplemental_prompts: [], administrative_todos: [], programs: [], facts: [], source_gaps: [], source_warnings: [],
    host_status: { status: 'not_checked', label: '交換校限制尚未核對', reasons: [], sources: [] },
    summary_status: 'ready', summary: { status: 'ready', fingerprint: 'one', sentences: [{ text: `University ${index} 的可核對學校簡介。`, fact_ids: [] }], missing_fields: [] },
    ...overrides,
  }
}
function ranking(overrides: Record<string, unknown> = {}) {
  const all = Array.from({ length: 12 }, (_, index) => school(index + 1))
  return {
    snapshot_id: 'snapshot-1', revision: 1, job_id: 'job-1', status: 'complete', provisional: false,
    selection_version: 'selection-1', ranking_mode: 'preference_exploration', home_rules_missing: true,
    score_enabled: true, weights: { destination: 3 },
    preferences: [{ id: 'destination', key: 'destination', value: 'France', default_weight: 3 }],
    top10: all.slice(0, 10), all, unknown: [], ineligible: [], selection: null, ...overrides,
  }
}
function job(overrides: Record<string, unknown> = {}) {
  return { job_id: 'job-1', status: 'complete', phase: 'complete', processed_schools: 12, total_schools: 12,
    batch_size: 20, batch_history: [12], ranking_revision: 1, outcomes: [], gaps: [],
    created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:01:00Z', ...overrides }
}
function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
function mockApi(rankingData = ranking(), jobData = job()) {
  const calls: Array<{ url: string; method: string; body: unknown }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    calls.push({ url, method, body })
    if (method === 'POST' && url.endsWith('/exploration')) return response({ job_id: 'job-1', status: 'complete', total_schools: 12, processed_schools: 12, batch_size: 20 }, 202)
    if (method === 'PUT' && url.endsWith('/selection')) return response({ selection_version: 'selection-1', revision: 1, school_ids: body.school_ids, researched_school_ids: [], remaining_slots: 5 })
    if (method === 'PUT' && url.endsWith('/weights')) return response({ ...rankingData, revision: 2, weights: body.weights })
    if (url.endsWith('/ranking')) return response(rankingData)
    if (url.endsWith('/job-1')) return response(jobData)
    throw new Error(`Unexpected ${method} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return calls
}
afterEach(() => { cleanup(); window.sessionStorage.clear(); vi.unstubAllGlobals() })

it('shows preference exploration rank while keeping home eligibility unknown', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(screen.getByText(/偏好探索排序 · 本校資格待核對/)).toBeTruthy()
  expect(card.textContent).toContain('第 1 名')
  expect(card.textContent).toContain('本校資格待核對')
  expect(card.textContent).toContain('偏好適配約 80 / 100')
  expect(screen.getByRole('button', { name: /補充本校資格公告/ })).toBeTruthy()
})

it('shows partial Toruń costs without treating them as a full monthly budget', async () => {
  const torun = school(1, { city: 'Toruń', country: 'Poland', cost_evidence: {
    status: 'partial', reason: '已找到部分價格，但不含房租，不能作為完整月生活費或參與預算排名。',
    partial_facts: [{ id: 'price-1', value: 'zł1,931.52 without rent' }],
  } })
  mockApi(ranking({ all: [torun], top10: [torun] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('不含房租')
  expect(card.textContent).toContain('zł1,931.52 without rent')
  expect(card.textContent).not.toContain('可比較月費')
})

it('separates an undated student total from a relative city index', async () => {
  const indexed = school(1, { monthly_cost: null, school_cost: {
    monthly_budget: { status: 'reference', lower: '12150', upper: '16150', currency: 'SEK', source_id: 'budget', document_year: null, reason: '找到完整總額，但年份未明，僅供參考。' },
    partial_prices: [], comparison_reason: '找到完整總額，但年份未明，僅供參考。',
    city_index: { city: 'Stockholm', country: 'Sweden', metric: 'cost_of_living_index', value: 62.1,
      baseline: 'New York City = 100', includes_rent: false, period: '2026-11',
      source_url: 'https://licensed.example.org/stockholm', observed_at: '2026-11-17', provider: 'fixture', licence_status: 'authorized_api' },
  } })
  mockApi(ranking({ all: [indexed], top10: [indexed] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('SEK 12150–16150／月（年份未明，僅供參考）')
  expect(card.textContent).toContain('相對消費指標 62.1')
  expect(card.textContent).toContain('New York City = 100')
})

it('shows the active school, stage, checked sources and expandable activity', async () => {
  const current = { stage: 'school_search', status: 'running', detail: '正在搜尋學校公開頁面。', created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:00:00Z' }
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }), job({ status: 'running', processed_schools: 0, total_schools: 1,
    outcomes: [{ school_id: 'school-1', school_name: 'University 1', research_status: 'searching', public_source_count: 2, current_activity: current, activity: [current] }] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const panel = await screen.findByLabelText('Agent 探索進度')
  expect(panel.textContent).toContain('目前處理：University 1')
  expect(panel.textContent).toContain('已核對 2 個公開頁面')
  expect(within(panel).getByText(/搜尋學校頁面 · 處理中/)).toBeTruthy()
  expect(within(panel).getByText('University 1 的即時階段')).toBeTruthy()
  const card = screen.getByRole('article', { name: /University 1，/ })
  await userEvent.click(within(card).getByText('查看資料與探索紀錄'))
  expect(card.textContent).toContain('正在搜尋學校公開頁面。')
})

it('keeps long summaries and activity details behind card disclosure while showing real stages', async () => {
  const longText = '可核對的學校介紹。'.repeat(80)
  const failed = { stage: 'source_review', status: 'failed', detail: '官方頁面讀取逾時', created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:00:00Z' }
  const reused = { stage: 'material', status: 'skipped', detail: '重用已保存資料', created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:00:00Z' }
  mockApi(ranking({ all: [school(1, { summary: { sentences: [{ text: longText }] } })], top10: [school(1, { summary: { sentences: [{ text: longText }] } })] }),
    job({ processed_schools: 1, total_schools: 1, status: 'partial', outcomes: [{ school_id: 'school-1', school_name: 'University 1', research_status: 'research_failed', public_source_count: 0, current_activity: failed, activity: [reused, failed] }] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.querySelector('.exploration-card-intro')!.textContent!.length).toBeLessThan(260)
  expect(screen.getByLabelText('Agent 探索進度').textContent).toContain('核對來源')
  await userEvent.click(within(card).getByText('查看資料與探索紀錄'))
  expect(card.textContent).toContain('重用結果')
  expect(card.textContent).toContain('失敗：官方頁面讀取逾時')
})

it('limits selection to five schools and saves the shortlist before Step 5', async () => {
  const calls = mockApi()
  const onSelect = vi.fn()
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={onSelect} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByRole('article', { name: /University 1，/ })
  for (let index = 1; index <= 5; index++) await userEvent.click(within(screen.getByRole('article', { name: new RegExp(`University ${index}，`) })).getByRole('checkbox'))
  expect(screen.getByText('已選 5／5')).toBeTruthy()
  expect(within(screen.getByRole('article', { name: /University 6，/ })).getByRole('checkbox').hasAttribute('disabled')).toBe(true)
  await userEvent.click(screen.getByRole('button', { name: '確認選校，進入 Step 5' }))
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-1', schoolName: 'University 1' })
  expect(calls.find((call) => call.method === 'PUT' && call.url.endsWith('/selection'))?.body).toMatchObject({ school_ids: ['school-1', 'school-2', 'school-3', 'school-4', 'school-5'] })
})

it('keeps started research slots occupied after a school is removed', async () => {
  const selected = ['school-1', 'school-2', 'school-3', 'school-4']
  mockApi(ranking({ selection: { selection_version: 'selection-1', revision: 2, school_ids: selected,
    researched_school_ids: ['school-1', 'school-2', 'school-3', 'school-4', 'school-5'], remaining_slots: 0 } }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByRole('article', { name: /University 6，/ })
  expect(within(screen.getByRole('article', { name: /University 6，/ })).getByRole('checkbox').hasAttribute('disabled')).toBe(true)
  expect(within(screen.getByRole('article', { name: /University 5，/ })).getByRole('checkbox').hasAttribute('disabled')).toBe(false)
})

it('shows a stable unscored list when there are no confirmed preferences', async () => {
  mockApi(ranking({ score_enabled: false, preferences: [], weights: {},
    all: [school(1, { rank: null, score: null })], top10: [school(1, { rank: null, score: null })] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).not.toContain('偏好適配')
  expect(card.textContent).not.toContain('第 1 名')
  expect(screen.getByText(/目前沒有已確認偏好/)).toBeTruthy()
})

it('explains an uploaded but unreviewed notice and avoids ranking without preference evidence', async () => {
  const unscored = school(1, { rank: null, score: null, coverage: 0 })
  mockApi(ranking({ home_rules_missing: false, score_enabled: false,
    all: [unscored], top10: [unscored] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(screen.getByText(/已記錄偏好，但目前沒有足夠資料可比較/)).toBeTruthy()
  expect(screen.getByText(/本校交換甄選公告已上傳，但資格條款尚未完成核對/)).toBeTruthy()
  expect(card.textContent).not.toContain('第 1 名')
  expect(card.textContent).not.toContain('偏好適配約 0')
})

it('keeps the top ten and reveals the full school list on request', async () => {
  mockApi()
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByRole('article', { name: /University 1，/ })
  expect(screen.getAllByRole('article')).toHaveLength(10)
  await userEvent.click(screen.getByRole('button', { name: '查看完整排名（12）' }))
  expect(screen.getAllByRole('article')).toHaveLength(12)
})
