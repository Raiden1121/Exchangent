// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
    if (method === 'POST' && url.endsWith('/job-1/retry')) return response({ job_id: 'job-1', status: 'queued', attempt: 2, total_schools: 12, processed_schools: 11, batch_size: 20 }, 202)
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

it('revalidates exploration on returning to Step 4 instead of trusting the cached job', async () => {
  window.sessionStorage.setItem('exangent.explorationJob.session-1', 'old-job')
  const oldRanking = ranking({ job_id: 'old-job', all: [school(1)], top10: [school(1)] })
  const refreshedRanking = ranking({ job_id: 'new-job', all: [school(2)], top10: [school(2)] })
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    calls.push(`${init?.method ?? 'GET'} ${url}`)
    if (init?.method === 'POST' && url.endsWith('/exploration')) {
      return response({ job_id: 'new-job', status: 'complete', total_schools: 1, processed_schools: 1, batch_size: 20 }, 202)
    }
    if (url.endsWith('/old-job')) return response(job({ job_id: 'old-job', processed_schools: 1, total_schools: 1 }))
    if (url.endsWith('/new-job')) return response(job({ job_id: 'new-job', processed_schools: 1, total_schools: 1 }))
    if (url.endsWith('/ranking')) return response(calls.some((call) => call.startsWith('POST ')) ? refreshedRanking : oldRanking)
    throw new Error(`Unexpected ${url}`)
  }))

  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  expect(await screen.findByRole('article', { name: /University 2，/ })).toBeTruthy()
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(calls.filter((call) => call.endsWith('/exploration') && call.startsWith('POST '))).toHaveLength(1)
})

it('shows preference exploration rank while keeping home eligibility unknown', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(screen.getByText(/偏好探索排序 · 本校資格待核對/)).toBeTruthy()
  expect(card.textContent).toContain('第 1 名')
  expect(card.textContent).toContain('本校資格待核對')
  expect(card.textContent).toContain('偏好適配約 80 / 100')
  expect(card.textContent).not.toContain('尚未找到可核對的生活費數字')
  expect(screen.getByRole('button', { name: /補充本校資格公告/ })).toBeTruthy()
})

it('shows a climate preference under 天氣 in Step 4 weights', async () => {
  mockApi(ranking({
    preferences: [{ id: 'climate-1', key: 'climate', value: '天氣約20-30度 不要長年下雨', default_weight: 3 }],
    weights: { 'climate-1': 3 }, all: [school(1)], top10: [school(1)],
  }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  expect(await screen.findByRole('slider', { name: '天氣 天氣約20-30度 不要長年下雨 權重' })).toBeTruthy()
})

it('shows a sourced descriptive fact when the model summary is unavailable', async () => {
  const descriptive = school(1, {
    summary_status: 'failed', summary: null,
    facts: [{ id: 'life-1', school_id: 'school-1', field: 'student_life',
      value: '校園提供學生社團與活動。', excerpt: 'Student clubs and activities are available.',
      source_id: 'official-1', source_type: 'general_web', source_title: 'Student life',
      source_url: 'https://example.edu/student-life', source_page: null,
      content_hash: 'a'.repeat(64), observed_at: '2026-11-18', document_year: null,
      valid_period: null, status: 'usable' }],
  })
  mockApi(ranking({ all: [descriptive], top10: [descriptive] }),
    job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.querySelector('.exploration-card-intro')?.textContent).toContain('校園提供學生社團與活動。')
  expect(card.textContent).not.toContain('目前尚無可核對的中文學校簡介。')
})

it('shows PDF preliminary checks and preference estimates without promoting a partial price', async () => {
  const estimated = school(1, {
    home_status: 'met', score: .75, coverage: 1,
    school_list_fit: { status: 'met', source_title: '116exchangeschoollist-1022.pdf', source_page: 4,
      checks: [{ field: 'language', status: 'met', reason: 'TOEIC 855 參照約 B2，依 PDF 初步符合。' },
        { field: 'major', status: 'met', reason: 'PDF 未列科系限制。' }],
      warnings: ['PDF 初判不代表姊妹校已接受此檢定。'] },
    preference_matches: [{ preference_id: 'cost', key: 'other', value: '生活費低一點',
      status: 'matched', explanation: '約 EUR 500–750。推估含住宿與日常費用。',
      contribution: .75, estimate_basis: 'general_knowledge', estimate_value: '約 EUR 500–750／月',
      estimate_uncertainty: '住宿價格可能變動', estimate_range: { lower: 500, upper: 750,
        unit: 'EUR', period: 'month', includes_housing: true }, citations: [] }],
    school_cost: { monthly_budget: null, partial_prices: [{ fact_id: 'f1', amount: '800',
      currency: 'CZK', item: '未明確分類的價格', period: null, source_id: 'src' }],
      city_index: null, comparison_reason: '不足以確認整月預算' },
    monthly_living_total: { city: 'Paris', origin: 'ai_estimate', lower: '500', upper: '750',
      currency: 'EUR', note: 'AI 推估，缺少可核對的城市每月總額來源。' },
  })
  mockApi(ranking({ ranking_mode: 'home_screened', home_rules_missing: false, estimated: true,
    all: [estimated], top10: [estimated], preferences: [{ id: 'cost', key: 'other', value: '生活費低一點', default_weight: 3 }],
    weights: { cost: 3 } }), job({ processed_schools: 1, total_schools: 1, estimate_status: 'complete' }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('預估第 1 名')
  expect(card.textContent).toContain('依學校清單 PDF 初判符合')
  expect(card.textContent).toContain('語言：符合')
  expect(card.textContent).toContain('科系不限')
  expect(card.textContent).not.toContain('TOEIC 855 參照約 B2')
  expect(card.textContent).toContain('Paris · EUR 500–750／月 · AI 推估')
  expect(card.textContent).not.toContain('CZK 800')
  expect(card.querySelector('.exploration-partial-cost')).toBeNull()
  expect(card.textContent).not.toContain('PDF 初判不代表姊妹校已接受此檢定')
})

it('shows six provisional ranks and model reasons even when one school has no source facts', async () => {
  const all = Array.from({ length: 6 }, (_, index) => school(index + 1, {
    rank: index + 1, score: .8 - index * .1, coverage: 1,
    summary_status: index === 5 ? 'insufficient' : 'ready',
    summary: index === 5 ? null : school(index + 1).summary,
    facts: [],
    preference_matches: [{
      preference_id: 'airport', key: 'transport', value: '離機場近一點',
      status: 'matched', explanation: `依一般知識估計交通便利程度 ${6 - index}。`,
      contribution: .8 - index * .1, estimate_basis: 'general_knowledge',
      estimate_value: '可能有大眾運輸可抵達機場', estimate_uncertainty: '未核對實際校區路線', citations: [],
    }],
  }))
  mockApi(ranking({ all, top10: all, estimated: true,
    preferences: [{ id: 'airport', key: 'transport', value: '離機場近一點', default_weight: 3 }],
    weights: { airport: 3 } }), job({ processed_schools: 6, total_schools: 6,
      estimate_status: 'complete' }))

  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)

  const cards = await screen.findAllByRole('article', { name: /University \d，/ })
  expect(cards).toHaveLength(6)
  const noSource = cards[5]
  expect(noSource.textContent).toContain('預估第 6 名')
  expect(noSource.querySelector('.exploration-card-intro')?.textContent).toContain('依一般知識推估')
  expect(noSource.textContent).toContain('依一般知識估計交通便利程度 1。')
  expect(noSource.textContent).toContain('未核對實際校區路線')
})

it('shows the PDF reason and page for an initially ineligible school', async () => {
  const ineligible = school(1, {
    home_status: 'unmet', rank: null, score: null,
    school_list_fit: { status: 'unmet', source_title: '116exchangeschoollist-1022.pdf',
      source_page: 3, checks: [{ field: 'degree', status: 'unmet',
        reason: 'PDF 限大學部學生；目前學位碩士，依 PDF 初步不符。' }], warnings: [] },
  })
  mockApi(ranking({ all: [], top10: [], ineligible: [ineligible] }),
    job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const section = await screen.findByRole('region', { name: '本校條件明確不符（不列入排名）' })
  expect(section.textContent).toContain('第 3 頁')
  expect(section.textContent).toContain('PDF 限大學部學生')
})

it('shows the planned topic, relative cohort and cited personal explanation', async () => {
  const citation = { source_id: 'official:courses', source_type: 'general_web', title: 'Course catalogue',
    excerpt: 'Exchange students can take courses in English.', url: 'https://lille.example.edu/courses' }
  const intent = { preference_id: 'courses', text: '英文課程多一點', topic: '英文交換課程',
    scope: 'school', metric: 'course_count', direction: 'higher', query_templates: ['{school} English courses'] }
  const compared = school(1, {
    preference_matches: [{ preference_id: 'courses', key: 'course_interest', value: '英文課程多一點',
      status: 'matched', explanation: '本次 2 所同口徑已選學校中，英文課程數 45 門。',
      contribution: 1, metric: 'course_count', raw_value: 45, unit: '門',
      comparison_group_size: 2, comparison_basis: '2026-11 課程目錄', citations: [citation] }],
    preference_topics: [{ intent, status: 'usable', reason: '已取得可核對來源。', evidence: [] }],
    personalized_explanation: { status: 'ready', sentences: [
      { text: '英文交換課程符合你的偏好。', citation_ids: ['official:courses'] },
    ] },
  })
  mockApi(ranking({ all: [compared], top10: [compared], preferences: [
    { id: 'courses', key: 'course_interest', value: '英文課程多一點', default_weight: 3 },
  ], weights: { courses: 3 } }), job({ processed_schools: 1, total_schools: 1,
    plan_status: 'complete', research_intents: [intent] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('英文交換課程符合你的偏好')
  expect(card.textContent).toContain('本次 2 所')
  expect(within(card).getByText('同主題來源英文原句')).toBeTruthy()
  await userEvent.click(within(card).getByText('查看資料與探索紀錄'))
  expect(card.textContent).toContain('英文交換課程')
  expect(within(card).getAllByRole('link', { name: /Course catalogue/ })[0].getAttribute('href'))
    .toBe('https://lille.example.edu/courses')
})

it('offers explicit retry for an incomplete job', async () => {
  const calls = mockApi(ranking(), job({ status: 'partial', attempt: 1, outcomes: [
    { school_id: 'school-1', school_name: 'University 1', research_status: 'research_failed' },
  ] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await userEvent.click(await screen.findByRole('button', { name: '重試未完成的研究' }))
  expect(calls.some((call) => call.method === 'POST' && call.url.endsWith('/job-1/retry'))).toBe(true)
})

it('identifies previously saved public sources while no schools have finished', async () => {
  mockApi(ranking(), job({ status: 'running', processed_schools: 0, total_schools: 5,
    outcomes: [{ school_id: 'school-1', school_name: 'University 1', country: 'France',
      status: 'searching', research_status: 'searching', public_source_count: 67,
      activity: [], current_activity: null }] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const panel = await screen.findByLabelText('Agent 探索進度')
  expect(panel.textContent).toContain('目前保存的公開來源 67 個 · 本輪新取得 0 個')
  expect(panel.textContent).not.toContain('已讀取 67 個公開學校頁面')
})

it('hides partial Toruń costs and leaves the city total unavailable', async () => {
  const torun = school(1, { city: 'Toruń', country: 'Poland', cost_evidence: {
    status: 'partial', reason: '已找到部分價格，但不含房租，不能作為完整月生活費或參與預算排名。',
    partial_facts: [{ id: 'price-1', value: 'zł1,931.52 without rent' }],
  }, monthly_living_total: { city: 'Toruń', origin: 'unavailable', note: '尚無可核對的城市每月總額。' },
    preference_matches: [{ preference_id: 'budget', key: 'budget', value: '生活費低一點', status: 'unknown',
      explanation: '已找到部分價格，但不含房租。', citations: [] }] })
  mockApi(ranking({ all: [torun], top10: [torun], preferences: [
    { id: 'budget', key: 'budget', value: '生活費低一點', default_weight: 3 },
  ] }), job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('尚無可核對的城市每月總額')
  expect(card.textContent).not.toContain('不含房租')
  expect(card.textContent).not.toContain('zł1,931.52')
})

it('shows only a sourced city total with its original sentence and link', async () => {
  const indexed = school(1, { city: 'Stockholm', country: 'Sweden', monthly_cost: null, school_cost: {
    monthly_budget: { status: 'reference', lower: '12150', upper: '16150', currency: 'SEK', source_id: 'budget', document_year: null, reason: '找到完整總額，但年份未明，僅供參考。' },
    partial_prices: [], comparison_reason: '找到完整總額，但年份未明，僅供參考。',
    city_index: { city: 'Stockholm', country: 'Sweden', metric: 'cost_of_living_index', value: 62.1,
      baseline: 'New York City = 100', includes_rent: false, period: '2026-11',
      source_url: 'https://licensed.example.org/stockholm', observed_at: '2026-11-17', provider: 'fixture', licence_status: 'authorized_api' },
  }, monthly_living_total: { city: 'Stockholm', origin: 'source', lower: '12150', upper: '16150',
    currency: 'SEK', source_id: 'budget', source_title: 'Student budget',
    source_url: 'https://licensed.example.org/stockholm-budget',
    source_excerpt: 'Students need SEK 12,150 to 16,150 per month including rent.',
    note: '找到完整總額，但年份未明，僅供參考。' },
    preference_matches: [{ preference_id: 'budget', key: 'budget', value: '生活費低一點', status: 'unknown',
      explanation: '相對指標 62.1', citations: [] }] })
  const withBudget = ranking({ all: [indexed], top10: [indexed], preferences: [
    { id: 'budget', key: 'budget', value: '生活費低一點', default_weight: 3 },
  ] })
  mockApi(withBudget, job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const card = await screen.findByRole('article', { name: /University 1，/ })
  expect(card.textContent).toContain('Stockholm · SEK 12150–16150／月 · 來源資料')
  expect(card.textContent).not.toContain('相對消費指標 62.1')
  expect(card.textContent).not.toContain('New York City = 100')
  expect(within(card).getByRole('link', { name: 'Student budget' }).getAttribute('href'))
    .toBe('https://licensed.example.org/stockholm-budget')
})

it('shows the active school, stage, checked sources and expandable activity', async () => {
  const current = { stage: 'school_search', status: 'running', detail: '正在搜尋學校公開頁面。', created_at: '2026-11-17T00:00:00Z', updated_at: '2026-11-17T00:00:00Z' }
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }), job({ status: 'running', processed_schools: 0, total_schools: 1,
    outcomes: [{ school_id: 'school-1', school_name: 'University 1', research_status: 'searching', public_source_count: 2, current_activity: current, activity: [current] }] }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  const panel = await screen.findByLabelText('Agent 探索進度')
  expect(panel.textContent).toContain('目前處理：University 1')
  expect(panel.textContent).toContain('目前保存的公開來源 2 個 · 本輪新取得 0 個')
  expect(within(panel).getByText(/搜尋學校頁面 · 處理中/)).toBeTruthy()
  expect(within(panel).getByText('University 1 的即時階段')).toBeTruthy()
  expect(screen.getByText('全部學校研究結束後，會一起顯示排名與學校介紹。')).toBeTruthy()
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.queryByRole('group', { name: '調整已確認偏好的重要程度' })).toBeNull()
  expect(screen.queryByLabelText('已選學校')).toBeNull()
})

it('keeps a queued job hidden even when an earlier ranking snapshot is available', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }),
    job({ status: 'queued', processed_schools: 0, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByLabelText('Agent 探索進度')
  expect(screen.getByText('全部學校研究結束後，會一起顯示排名與學校介紹。')).toBeTruthy()
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.queryByLabelText('已選學校')).toBeNull()
})

it('waits for every school before showing a completed ranking', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }),
    job({ status: 'complete', processed_schools: 1, total_schools: 2 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByLabelText('Agent 探索進度')
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.getByText('正在整理最終排名，完成後會一起顯示學校介紹。')).toBeTruthy()
})

it('waits for the final ranking revision after every school has been processed', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)], revision: 1 }),
    job({ status: 'complete', processed_schools: 2, total_schools: 2, ranking_revision: 2 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByLabelText('Agent 探索進度')
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.getByText('正在整理最終排名，完成後會一起顯示學校介紹。')).toBeTruthy()
})

it('keeps polling until the final ranking revision becomes available', async () => {
  let rankingRequests = 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'POST' && url.endsWith('/exploration')) return response({ job_id: 'job-1', status: 'complete' }, 202)
    if (url.endsWith('/job-1')) return response(job({ processed_schools: 1, total_schools: 1, ranking_revision: 2 }))
    if (url.endsWith('/ranking')) {
      rankingRequests += 1
      return response(ranking({ revision: rankingRequests === 1 ? 1 : 2,
        all: [school(1)], top10: [school(1)] }))
    }
    throw new Error(`Unexpected ${url}`)
  }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  expect(await screen.findByText('正在整理最終排名，完成後會一起顯示學校介紹。')).toBeTruthy()
  await waitFor(() => expect(screen.getByRole('article', { name: /University 1，/ })).toBeTruthy(),
    { timeout: 4500 })
  expect(rankingRequests).toBeGreaterThanOrEqual(2)
})

it('does not show an older job ranking after the current job has completed', async () => {
  mockApi(ranking({ job_id: 'older-job', all: [school(1)], top10: [school(1)] }),
    job({ processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByLabelText('Agent 探索進度')
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
})

it('hides the previous job cards as soon as a new job starts in the same session', async () => {
  let starts = 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'POST' && url.endsWith('/exploration')) {
      starts += 1
      return response({ job_id: starts === 1 ? 'job-1' : 'job-2', status: starts === 1 ? 'complete' : 'queued' }, 202)
    }
    if (url.endsWith('/job-1')) return response(job({ processed_schools: 1, total_schools: 1 }))
    if (url.endsWith('/job-2')) return new Promise<Response>(() => {})
    if (url.endsWith('/ranking')) return response(ranking({ all: [school(1)], top10: [school(1)] }))
    if (init?.method === 'PUT' && url.endsWith('/weights')) return response({ detail: '暫時失敗' }, 500)
    throw new Error(`Unexpected ${url}`)
  }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  expect(await screen.findByRole('article', { name: /University 1，/ })).toBeTruthy()
  fireEvent.change(screen.getByRole('slider'), { target: { value: '4' } })
  await userEvent.click(await screen.findByRole('button', { name: '重新嘗試探索' }))
  await waitFor(() => expect(window.sessionStorage.getItem('exangent.explorationJob.session-1')).toBe('job-2'))
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.queryByLabelText('Agent 探索進度')).toBeNull()
  expect(screen.queryByText(/偏好探索排序 · 本校資格待核對/)).toBeNull()
  expect(screen.getByText('正在載入新一輪探索進度…')).toBeTruthy()
})

it('reveals partial results together and hides them again when retry starts', async () => {
  let currentJob = job({ status: 'partial', attempt: 1, processed_schools: 1, total_schools: 1,
    outcomes: [{ school_id: 'school-1', school_name: 'University 1', research_status: 'research_failed' }] })
  let finishRetry: (() => void) | undefined
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method === 'POST' && url.endsWith('/exploration')) return response({ job_id: 'job-1', status: 'partial' }, 202)
    if (init?.method === 'POST' && url.endsWith('/job-1/retry')) return new Promise<Response>((resolve) => {
      finishRetry = () => {
        currentJob = job({ status: 'queued', attempt: 2, processed_schools: 0, total_schools: 1 })
        resolve(response({ job_id: 'job-1', status: 'queued', attempt: 2 }, 202))
      }
    })
    if (url.endsWith('/job-1')) return response(currentJob)
    if (url.endsWith('/ranking')) return response(ranking({ all: [school(1)], top10: [school(1)] }))
    throw new Error(`Unexpected ${url}`)
  }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  expect(await screen.findByRole('article', { name: /University 1，/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: '重試未完成的研究' })).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '重試未完成的研究' }))
  expect(finishRetry).toBeTypeOf('function')
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  finishRetry!()
  await waitFor(() => expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull())
  expect(screen.queryByLabelText('已選學校')).toBeNull()
})

it('does not reveal an old ranking when the research job fails', async () => {
  mockApi(ranking({ all: [school(1)], top10: [school(1)] }),
    job({ status: 'failed', processed_schools: 1, total_schools: 1 }))
  render(<ExplorationRanking sessionId="session-1" onSelectSchool={vi.fn()} onSupplementHomeFacts={vi.fn()} />)
  await screen.findByLabelText('Agent 探索進度')
  expect(screen.queryByRole('article', { name: /University 1，/ })).toBeNull()
  expect(screen.queryByLabelText('已選學校')).toBeNull()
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
