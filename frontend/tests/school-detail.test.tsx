// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SchoolDetail } from '../src/components/SchoolDetail'

const source = { source_id: 'source-overview', source_type: 'general_web', title: 'University official page',
  url: 'https://university.example.edu/about', page_number: null, observed_at: '2026-11-17', document_year: '2026' }
function fact(field: string, value: string, overrides: Record<string, unknown> = {}) {
  return { id: `fact-${field}`, school_id: 'school-1', field, value, excerpt: `Original: ${value}`,
    source_id: 'source-overview', source_type: 'general_web', source_title: source.title,
    source_url: source.url, source_page: null, content_hash: 'a'.repeat(64), observed_at: '2026-11-17',
    document_year: '2026', valid_period: null, status: 'usable', ...overrides }
}
function detail(schoolId = 'school-1', overrides: Record<string, unknown> = {}) {
  const overview = fact('overview', `${schoolId} 官方學校介紹。`)
  return {
    school_id: schoolId, school_name: schoolId === 'school-1' ? '哥白尼大學' : '第二所大學',
    country: 'Poland', city: 'Toruń', region: null,
    detail_summary: { status: 'ready', fingerprint: 'summary-1', sections: { overview: { text: '哥白尼大學位於托倫。', fact_ids: [overview.id] } }, missing_fields: [] },
    programs: [{ candidate_id: 'program-1', program: '秋季交換', quota: '2', language: 'English B2', notes: '',
      home_status: 'unknown', home_issues: ['home_rules_missing'], home_checks: [], supplemental_prompts: [], administrative_todos: [],
      source: { source_type: 'home_pdf', title: '合作學校清單.pdf', page: 4, document_id: 'document-1', content_hash: 'b'.repeat(64) } }],
    facts: [overview], overview: [overview], courses: [], housing: [], living_cost: [], transport: [], student_life: [], other_facts: {},
    sources: [source], gaps: [], warnings: [],
    research_progress: { job_id: 'detail-job', status: 'complete', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [] },
    host_status: { status: 'not_checked', label: '交換校限制尚未核對', reasons: [], sources: [] },
    ...overrides,
  }
}
function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
function mockApi(details: Record<string, ReturnType<typeof detail>>, histories: Record<string, unknown[]> = {}) {
  const calls: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    calls.push({ url, method, body })
    if (url.endsWith('/selection')) return response({ selection_version: 'selection-1', revision: 1,
      school_ids: Object.keys(details), schools: Object.entries(details).map(([school_id, item]) => ({ school_id, school_name: item.school_name })),
      researched_school_ids: Object.keys(details), remaining_slots: 5 - Object.keys(details).length })
    if (url.endsWith('/research-batch')) return response({ selection: {}, jobs: Object.keys(details).map((id) => ({ job_id: `job-${id}`, school_id: id, status: 'complete' })), max_concurrency: 2 }, 202)
    if (url.endsWith('/comparison')) return response({ selection_version: 'selection-1', schools: Object.entries(details).map(([school_id, item]) => ({
      school_id, school_name: item.school_name, country: item.country, city: item.city, data_version: `version-${school_id}`,
      home_status: 'unknown', host_status: 'not_checked', research_progress: item.research_progress,
      source_index: Object.fromEntries(item.sources.map((entry, index) => [entry.source_id, index + 1])),
      topics: { programs: { status: 'available', summary: '秋季交換', reason: null, source_ids: [] },
        courses: { status: 'missing', summary: null, reason: '尚無可核對的課程資料。', source_ids: [] },
        housing: { status: 'missing', summary: null, reason: '尚無可核對的住宿資料。', source_ids: [] },
        living_cost: { status: 'reference', summary: '部分價格', reason: '尚無完整月費', source_ids: item.sources.length ? [item.sources[0].source_id] : [],
          partial_prices: item.sources.length ? [{ fact_id: 'price', item: '餐飲', currency: 'PLN', amount: '100', period: '月', source_id: item.sources[0].source_id }] : [] },
        transport: { status: 'missing', summary: null, reason: '尚無可核對的交通資料。', source_ids: [] },
        support_services: { status: 'missing', summary: null, reason: '尚無可核對的學生支援資料。', source_ids: [] } },
    })) })
    const id = Object.keys(details).find((item) => url.includes(`/schools/${item}`))
    if (!id) throw new Error(`Unexpected ${method} ${url}`)
    if (url.endsWith('/messages') && method === 'GET') return response({ school_id: id, data_version: 'version-1', messages: histories[id] ?? [] })
    if (url.endsWith('/messages') && method === 'POST') return response({ school_id: id, data_version: 'version-1', messages: [
      { id: `${id}-q`, role: 'user', text: body.question, created_at: '2026-11-17T00:00:00Z' },
      { id: `${id}-a`, role: 'assistant', text: '已核對該校資料。[1]', citations: [{ evidence_id: 'evidence-1', label: 1, source_id: 'source-overview', title: source.title, excerpt: 'Original', kind: 'school_information' }], created_at: '2026-11-17T00:00:01Z' },
    ] })
    if (method === 'GET') return response(details[id])
    throw new Error(`Unexpected ${method} ${url}`)
  }))
  return calls
}
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('batch starts selected schools, shows a single home notice and a footer source index', async () => {
  const calls = mockApi({ 'school-1': detail() })
  const supplement = vi.fn()
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSupplementHomeRules={supplement} />)
  expect(await screen.findByRole('heading', { name: '哥白尼大學', level: 2 })).toBeTruthy()
  expect(screen.getAllByText(/本校資格待核對：缺少本校甄選公告/)).toHaveLength(1)
  expect(screen.getByText(/申請者所屬大學/)).toBeTruthy()
  expect(screen.getByRole('region', { name: '交換方案' }).textContent).not.toContain('待補本校甄選公告')
  expect(screen.getByRole('region', { name: '學校介紹' }).querySelector('a')?.getAttribute('href')).toBe('#school-source-school-1-source-overview')
  expect(screen.getByRole('region', { name: '資料來源' }).textContent).toContain('University official page')
  expect(screen.getByRole('region', { name: /研究 Agent 對話/ }).compareDocumentPosition(screen.getByRole('region', { name: '資料來源' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(calls.filter((call) => call.url.endsWith('/research-batch'))).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: '補充本校甄選公告' }))
  expect(supplement).toHaveBeenCalledOnce()
})

it('keeps long English source text in the footer when no Chinese topic summary is available', async () => {
  const longOriginal = 'This university offers a broad range of study opportunities for international students. '.repeat(12)
  const overview = fact('overview', longOriginal)
  mockApi({ 'school-1': detail('school-1', {
    detail_summary: { status: 'pending', fingerprint: 'summary-2', sections: {}, missing_fields: ['overview'] },
    facts: [overview], overview: [overview],
  }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const topic = await screen.findByRole('region', { name: '學校介紹' })
  expect(topic.textContent).toContain('已找到可核對的原文')
  expect(topic.textContent).not.toContain(longOriginal)
  expect(within(screen.getByRole('region', { name: '資料來源' })).getByText(/This university offers a broad range/)).toBeTruthy()
})

it('shows incomplete Toruń price and explains why it cannot be compared', async () => {
  const price = fact('living_cost', 'zł1,931.52 without rent', { id: 'price-1', source_id: 'city-source', source_type: 'city_web', source_title: 'Toruń prices', source_url: 'https://prices.example.org/torun', school_id: 'city:POL:torun', status: 'stale' })
  const costs = [{ ...price, monthly_range: null, estimate: null, unknown_reason: '不含房租，不能合計為完整月生活費。' }]
  mockApi({ 'school-1': detail('school-1', { facts: [fact('overview', '哥白尼大學。'), price], living_cost: costs,
    sources: [source, { source_id: 'city-source', source_type: 'city_web', title: 'Toruń prices', url: 'https://prices.example.org/torun', observed_at: '2026-11-17' }] }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const living = await screen.findByRole('region', { name: '生活費' })
  expect(living.textContent).toContain('尚無可比較的完整月生活費')
  expect(living.textContent).toContain('zł1,931.52 without rent')
  expect(living.textContent).toContain('不含房租')
  expect(living.textContent).toContain('資料年度未明')
  expect(living.textContent).toContain('不參與預算排名')
})

it('shows structured prices and a relative index without dumping long prose into cost section', async () => {
  const prose = fact('living_cost', 'Insurance and gym activities are arranged by the student. '.repeat(20), { id: 'prose' })
  mockApi({ 'school-1': detail('school-1', { facts: [prose], living_cost: [{ ...prose, monthly_range: null, unknown_reason: '資料不足' }],
    school_cost: { monthly_budget: null, partial_prices: [{ fact_id: 'price', item: '不含房租的生活費', currency: 'PLN', amount: '1931.52', period: '月', source_id: 'city-source' }],
      comparison_reason: '已找到部分價格，但不含房租，不能作為完整月生活費。',
      city_index: { city: 'Toruń', country: 'Poland', metric: 'cost_of_living_index', value: 42.5,
        baseline: 'New York City = 100', includes_rent: false, period: '2026-11',
        source_url: 'https://licensed.example.org/torun', observed_at: '2026-11-17', provider: 'fixture', licence_status: 'authorized_api' } },
  }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const living = await screen.findByRole('region', { name: '生活費' })
  expect(living.textContent).toContain('PLN 1931.52')
  expect(living.textContent).toContain('相對消費指標 42.5')
  expect(living.textContent).not.toContain('Insurance and gym activities')
})

it('keeps cross-currency budget comparison unknown when the exchange rate is missing', async () => {
  const price = fact('living_cost', 'PLN 2500 per month')
  const cost = { ...price, monthly_range: { currency: 'PLN', lower: '2500', upper: '2500',
    lower_twd: null, upper_twd: null, source_scope: 'school' },
  estimate: { status: 'unknown', unknown_reason: '匯率日期不明。' }, unknown_reason: null }
  mockApi({ 'school-1': detail('school-1', { facts: [price], living_cost: [cost] }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const living = await screen.findByRole('region', { name: '生活費' })
  expect(living.textContent).toContain('完整月費（原幣）：PLN 2500–2500／月')
  expect(living.textContent).toContain('跨幣別預算比較仍未知：匯率日期不明')
})

it('keeps school conversation history separate when switching schools', async () => {
  const histories = { 'school-1': [{ id: 'old', role: 'user', text: '哥白尼大學住宿？', created_at: '2026-11-17T00:00:00Z' }] }
  const calls = mockApi({ 'school-1': detail(), 'school-2': detail('school-2') }, histories)
  const onSelect = vi.fn()
  const view = render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSelectSchool={onSelect} />)
  expect(await screen.findByText('哥白尼大學住宿？')).toBeTruthy()
  await userEvent.click(within(screen.getByRole('navigation', { name: '深入研究學校切換' })).getByRole('button', { name: '第二所大學' }))
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-2', schoolName: '第二所大學' })
  view.rerender(<SchoolDetail sessionId="session-1" schoolId="school-2" onBackToRanking={vi.fn()} onSelectSchool={onSelect} />)
  expect(await screen.findByRole('heading', { name: '第二所大學', level: 2 })).toBeTruthy()
  expect(screen.queryByText('哥白尼大學住宿？')).toBeNull()
  const question = screen.getByLabelText('訊息')
  await userEvent.type(question, '課程呢？')
  await userEvent.click(screen.getByRole('button', { name: '傳送訊息' }))
  expect(await screen.findByText('已核對該校資料。[1]')).toBeTruthy()
  const sent = calls.find((call) => call.method === 'POST' && call.url.endsWith('/schools/school-2/messages'))
  expect(sent?.body).toEqual({ question: '課程呢？' })
  expect(within(screen.getByRole('log')).getByRole('link', { name: '來源 [1]' }).getAttribute('href')).toBe('#school-source-school-2-source-overview')
})

it('puts a five-school comparison before details with school-scoped source anchors', async () => {
  const onSelect = vi.fn()
  mockApi({ 'school-1': detail(), 'school-2': detail('school-2') })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSelectSchool={onSelect} />)
  const table = await screen.findByRole('table')
  expect(within(table).getAllByRole('row')).toHaveLength(3)
  expect(within(table).getByRole('columnheader', { name: '住宿' })).toBeTruthy()
  expect(within(table).getByRole('columnheader', { name: '研究與資料新舊' })).toBeTruthy()
  expect(screen.getByRole('region', { name: '已選學校比較表，手機可左右捲動' }).getAttribute('tabindex')).toBe('0')
  expect(table.compareDocumentPosition(screen.getByRole('heading', { name: '哥白尼大學', level: 2 })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  const secondRow = within(table).getByRole('row', { name: /第二所大學/ })
  const secondButton = within(secondRow).getByRole('button', { name: '第二所大學' })
  secondButton.focus()
  await userEvent.keyboard('{Enter}')
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-2', schoolName: '第二所大學' })
  await userEvent.keyboard(' ')
  expect(onSelect).toHaveBeenCalledTimes(2)
  const link = within(secondRow).getByRole('link', { name: '來源 [1]' })
  expect(link.getAttribute('href')).toBe('#school-source-school-2-source-overview')
  await userEvent.click(link)
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-2', schoolName: '第二所大學' })
})

it('shows each missing topic plainly without exposing internal source errors', async () => {
  mockApi({ 'school-1': detail('school-1', { facts: [], overview: [], courses: [], housing: [], living_cost: [],
    sources: [], gaps: ['unsupported_content_type'], research_progress: { status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [] } }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  expect(await screen.findByRole('heading', { name: '哥白尼大學', level: 2 })).toBeTruthy()
  expect(screen.getByRole('region', { name: '課程' }).textContent).toContain('尚無可核對的課程資料')
  expect(screen.getByRole('region', { name: '住宿' }).textContent).toContain('尚無可核對的住宿資料')
  expect(document.body.textContent).not.toContain('unsupported_content_type')
})
