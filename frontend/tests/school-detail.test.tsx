// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { SchoolDetail } from '../src/components/SchoolDetail'
import { SchoolComparison } from '../src/components/SchoolComparison'
import { SchoolResearchProgress } from '../src/components/SchoolResearchProgress'
import type { SchoolComparisonResponse, SchoolDetailResearchProgress } from '../src/api/client'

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
    monthly_living_total: { city: 'Toruń', origin: 'unavailable', lower: null, upper: null,
      currency: null, source_id: null, source_title: null, source_url: null,
      source_excerpt: null, source_excerpt_zh_hant: null, document_year: null, note: '尚無可核對的城市每月總額。' },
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
function mockApi(details: Record<string, ReturnType<typeof detail>>, histories: Record<string, unknown[]> = {}, options: { batchFailures?: number; selectionFailures?: number; delayedMessageSchoolId?: string; delayedMessageResponse?: Promise<Response>; rankingSchools?: unknown[]; rankingVersion?: string; comparisonHomeStatus?: 'pass' | 'fail' | 'unknown' } = {}) {
  const calls: Array<{ url: string; method: string; body: unknown }> = []
  let remainingBatchFailures = options.batchFailures ?? 0
  let remainingSelectionFailures = options.selectionFailures ?? 0
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    calls.push({ url, method, body })
    if (url.endsWith('/ranking')) return response({ selection_version: options.rankingVersion ?? 'selection-1', status: 'complete',
      all: options.rankingSchools ?? [], unknown: [], ineligible: [] })
    if (url.endsWith('/selection')) {
      if (remainingSelectionFailures > 0) { remainingSelectionFailures--; return response({ detail: 'temporarily unavailable' }, 503) }
      return response({ selection_version: 'selection-1', revision: 1,
      school_ids: Object.keys(details), schools: Object.entries(details).map(([school_id, item]) => ({ school_id, school_name: item.school_name })),
      researched_school_ids: Object.keys(details), remaining_slots: 5 - Object.keys(details).length })
    }
    if (url.endsWith('/research-batch')) {
      if (remainingBatchFailures > 0) { remainingBatchFailures--; return response({ detail: 'temporarily unavailable' }, 503) }
      return response({ selection: {}, jobs: Object.keys(details).map((id) => ({ job_id: `job-${id}`, school_id: id, status: 'complete' })), max_concurrency: 2 }, 202)
    }
    if (url.endsWith('/comparison')) return response({ selection_version: 'selection-1', schools: Object.entries(details).map(([school_id, item]) => ({
      school_id, school_name: item.school_name, country: item.country, city: item.city, data_version: `version-${school_id}`,
      home_status: options.comparisonHomeStatus ?? 'unknown', host_status: 'not_checked', research_progress: item.research_progress,
      source_index: Object.fromEntries(item.sources.map((entry, index) => [entry.source_id, index + 1])),
      topics: { programs: { status: 'available', summary: '秋季交換', reason: null, source_ids: [] },
        courses: { status: 'missing', summary: null, reason: '尚無可核對的課程資料。', source_ids: [] },
        housing: { status: 'missing', summary: null, reason: '尚無可核對的住宿資料。', source_ids: [] },
        living_cost: { status: 'missing', summary: null, reason: '尚無完整月費', source_ids: [],
          monthly_living_total: item.monthly_living_total },
        transport: { status: 'missing', summary: null, reason: '尚無可核對的交通資料。', source_ids: [] },
        support_services: { status: 'missing', summary: null, reason: '尚無可核對的學生支援資料。', source_ids: [] } },
    })) })
    const id = Object.keys(details).find((item) => url.includes(`/schools/${item}`))
    if (!id) throw new Error(`Unexpected ${method} ${url}`)
    if (url.endsWith('/messages') && method === 'GET') return response({ school_id: id, data_version: 'version-1', messages: histories[id] ?? [] })
    if (url.endsWith('/messages') && method === 'POST' && id === options.delayedMessageSchoolId) return options.delayedMessageResponse!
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

function comparisonRow(schoolId: string, status: SchoolDetailResearchProgress['status']): SchoolComparisonResponse['schools'][number] {
  return {
    school_id: schoolId, school_name: schoolId, country: 'France', city: 'Lille',
    data_version: 'version-1', home_status: 'pass', host_status: 'not_checked',
    source_index: { 'private-source': 1 },
    research_progress: { status, phase: 'courses', processed_schools: 0, total_schools: 1, gaps: [] },
    topics: {
      courses: { status: 'available', summary: 'Private course detail', reason: null, source_ids: ['private-source'] },
      housing: { status: 'missing', summary: null, reason: '尚無住宿資料', source_ids: [] },
      living_cost: { status: 'available', summary: 'EUR 900–1200／月', reason: null, source_ids: ['private-source'],
        monthly_living_total: { city: 'Lille', origin: 'source', lower: '900', upper: '1200', currency: 'EUR',
          source_id: 'private-source', source_title: 'City budget', source_url: 'https://example.edu/city',
          source_excerpt: 'Lille students spend EUR 900–1200 per month including rent.', source_excerpt_zh_hant: null,
          document_year: '2026', note: '已核對城市月總額。' } },
    },
  }
}

it('opens the active school and shows actual research events in order', () => {
  const row = comparisonRow('school-1', 'running')
  row.research_progress = {
    ...row.research_progress, job_id: 'job-current', updated_at: '2026-11-18T02:00:00Z',
    activity: [
      { stage: 'topic:courses:search', status: 'complete', detail: '課程搜尋回傳 3 個候選頁面。', created_at: '2026-11-18T01:00:00Z', updated_at: '2026-11-18T01:00:01Z' },
      { stage: 'topic:courses:review', status: 'running', detail: '正在核對課程候選來源。', created_at: '2026-11-18T01:00:02Z', updated_at: '2026-11-18T01:00:02Z' },
    ],
    current_activity: { stage: 'topic:courses:review', status: 'running', detail: '正在核對課程候選來源。', created_at: '2026-11-18T01:00:02Z', updated_at: '2026-11-18T01:00:02Z' },
  }
  render(<SchoolResearchProgress selectedSchools={[{ school_id: 'school-1', school_name: '哥白尼大學' }]}
    comparison={{ selection_version: 'selection-1', schools: [row] }} selectedSchoolId="school-1"
    selectedProgress={null} onRetry={vi.fn()} />)
  const card = screen.getByText(/哥白尼大學：/).closest('details')!
  expect(card.open).toBe(true)
  expect(screen.getByText('正在核對課程候選來源。')).toBeTruthy()
  const steps = within(card).getAllByRole('listitem')
  expect(steps[0].textContent).toContain('課程搜尋回傳 3 個候選頁面')
  expect(steps[1].textContent).toContain('正在核對課程候選來源')
})

it('labels skipped research activity as skipped', () => {
  const row = comparisonRow('school-1', 'running')
  row.research_progress.activity = [{ stage: 'topic:courses:search', status: 'skipped', detail: '沿用先前找到的課程來源。',
    created_at: '2026-11-18T01:00:00Z', updated_at: '2026-11-18T01:00:01Z' }]
  render(<SchoolResearchProgress selectedSchools={[{ school_id: 'school-1', school_name: '哥白尼大學' }]}
    comparison={{ selection_version: 'selection-1', schools: [row] }} selectedSchoolId="school-1"
    selectedProgress={null} onRetry={vi.fn()} />)

  expect(screen.getByText('略過')).toBeTruthy()
  expect(screen.queryByText('重用或略過')).toBeNull()
})

it('uses current comparison activity instead of an older selected detail poll', () => {
  const row = comparisonRow('school-1', 'running')
  row.research_progress = { ...row.research_progress, job_id: 'job-new', updated_at: '2026-11-18T02:00:00Z',
    current_activity: { stage: 'summary', status: 'running', detail: '正在整理中文摘要。', created_at: '2026-11-18T02:00:00Z', updated_at: '2026-11-18T02:00:00Z' } }
  render(<SchoolResearchProgress selectedSchools={[{ school_id: 'school-1', school_name: '哥白尼大學' }]}
    comparison={{ selection_version: 'selection-1', schools: [row] }} selectedSchoolId="school-1"
    selectedProgress={{ status: 'running', phase: 'courses', processed_schools: 0, total_schools: 1, gaps: [],
      job_id: 'job-old', updated_at: '2026-11-18T01:00:00Z',
      current_activity: { stage: 'topic:courses:search', status: 'running', detail: '舊校搜尋。', created_at: '2026-11-18T01:00:00Z', updated_at: '2026-11-18T01:00:00Z' } }}
    onRetry={vi.fn()} />)
  expect(screen.getByText(/正在整理中文摘要。/)).toBeTruthy()
  expect(screen.queryByText('舊校搜尋。')).toBeNull()
})

it('keeps completed activity collapsed and old jobs readable from topic outcomes', async () => {
  const completed = comparisonRow('school-1', 'complete')
  completed.research_progress = { ...completed.research_progress, activity: [{
    stage: 'result', status: 'complete', detail: '已完成學校資料整理。', created_at: '2026-11-18T01:00:00Z', updated_at: '2026-11-18T01:00:00Z',
  }] }
  const legacy = comparisonRow('school-2', 'running')
  legacy.research_progress = { ...legacy.research_progress, topic_outcomes: { courses: {
    field: 'courses', status: 'usable', accepted_source_ids: ['source-1'], usable_fact_ids: ['fact-1'], updated_at: '2026-11-18',
  } } }
  render(<SchoolResearchProgress selectedSchools={[{ school_id: 'school-1', school_name: '哥白尼大學' },
    { school_id: 'school-2', school_name: '第二所大學' }]}
    comparison={{ selection_version: 'selection-1', schools: [completed, legacy] }} selectedSchoolId="school-1"
    selectedProgress={null} onRetry={vi.fn()} />)
  const cards = screen.getAllByText(/大學：/).map((item) => item.closest('details')!)
  expect(cards[0].open).toBe(false)
  expect(cards[1].open).toBe(true)
  expect(within(cards[1]).getByText(/1 個來源/)).toBeTruthy()
  await userEvent.click(within(cards[0]).getByText(/哥白尼大學：/))
  expect(within(cards[0]).getByText('已完成學校資料整理。')).toBeTruthy()
})

it('keeps unfinished comparison rows as status only, including rows not yet returned by the API', () => {
  const comparison: SchoolComparisonResponse = { selection_version: 'selection-1', schools: [
    comparisonRow('finished-school', 'complete'), comparisonRow('running-school', 'running'),
    comparisonRow('stale-school', 'stale'), comparisonRow('failed-school', 'failed'),
  ] }
  const selectedSchools = ['finished-school', 'running-school', 'stale-school', 'failed-school', 'waiting-school']
    .map((school_id) => ({ school_id, school_name: school_id }))
  render(<SchoolComparison comparison={comparison} selectedSchools={selectedSchools}
    selectedSchoolId="running-school" onSelect={vi.fn()} />)

  const table = screen.getByRole('table')
  expect(within(table).getAllByRole('columnheader').map((item) => item.textContent)).toEqual([
    '學校', '資格摘要', '課程', '住宿', '城市月生活費總額', '交通', '學生支援',
  ])
  expect(within(table).getAllByRole('row')).toHaveLength(6)
  expect(within(table).getByRole('row', { name: /finished-school/ }).textContent).toContain('Private course detail')
  for (const schoolId of ['running-school', 'stale-school', 'failed-school', 'waiting-school']) {
    const row = within(table).getByRole('row', { name: new RegExp(schoolId) })
    expect(row.querySelectorAll('td')).toHaveLength(1)
    expect(row.textContent).not.toContain('Private course detail')
    expect(row.textContent).not.toContain('EUR 900')
    expect(row.textContent).not.toContain('本校條件初步符合')
    expect(within(row).queryByRole('link')).toBeNull()
  }
})

it('shows the completed parts of a partial comparison row', () => {
  const comparison: SchoolComparisonResponse = { selection_version: 'selection-1', schools: [comparisonRow('partial-school', 'partial')] }
  render(<SchoolComparison comparison={comparison} selectedSchools={[{ school_id: 'partial-school', school_name: 'partial-school' }]}
    selectedSchoolId="partial-school" onSelect={vi.fn()} />)

  const row = screen.getByRole('row', { name: /partial-school/ })
  expect(row.textContent).toContain('Private course detail')
  expect(row.textContent).toContain('尚無摘要')
  expect(row.querySelectorAll('th, td')).toHaveLength(7)
  expect(within(row).getByRole('link', { name: 'City budget' })).toBeTruthy()
  expect(row.textContent).not.toContain('已有資料')
  expect(row.textContent).not.toContain('部分價格')
  expect(row.textContent).not.toContain('相對指標')
  expect(row.textContent).not.toContain('研究與資料新舊')
})

it('shows PDF language and major checks as one concise qualification summary', async () => {
  mockApi({ 'school-1': detail() }, {}, { rankingSchools: [{
    school_id: 'school-1', home_status: 'unknown', preference_matches: [],
    school_list_fit: { status: 'met', source_title: '合作學校清單.pdf', source_page: 4, warnings: [], checks: [
      { field: 'language', status: 'met', reason: 'PDF 列出 TOEIC 855；已確認 TOEIC 900，依 PDF 初步符合。' },
      { field: 'major', status: 'met', reason: '科系不限。' },
    ] },
  }] })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  const row = await screen.findByRole('row', { name: /哥白尼大學/ })
  await waitFor(() => expect(row.querySelectorAll('th, td')[1]?.textContent).toContain('語言符合'))
  const qualification = row.querySelectorAll('th, td')[1]?.textContent ?? ''
  expect(qualification).toBe('語言符合・科系不限')
  expect(qualification).toContain('科系不限')
  expect(qualification).not.toContain('本校資格初步符合')
  expect(qualification).not.toContain('已有資料')
  expect(qualification).not.toContain('TOEIC 855')
})

it('uses concise qualification labels for an unknown language check and an unrestricted major', async () => {
  mockApi({ 'school-1': detail() }, {}, { comparisonHomeStatus: 'pass', rankingSchools: [{
    school_id: 'school-1', home_status: 'unknown', preference_matches: [],
    school_list_fit: { status: 'unknown', source_title: '合作學校清單.pdf', source_page: 4, warnings: [], checks: [
      { field: 'language', status: 'unknown', reason: 'PDF 列出的語言限制無法可靠解析，需要人工檢查完整申請頁面。' },
      { field: 'major', status: 'met', reason: '科系不限。' },
    ] },
  }] })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  const row = await screen.findByRole('row', { name: /哥白尼大學/ })
  await waitFor(() => expect(row.querySelectorAll('th, td')[1]?.textContent).toContain('語言待核對'))
  const qualification = row.querySelectorAll('th, td')[1]?.textContent ?? ''
  expect(qualification).toContain('語言待核對・科系不限')
  expect(qualification).toContain('科系不限')
  expect(qualification).not.toContain('本校資格待核對')
  expect(qualification).not.toContain('本校條件初步符合')
  expect(qualification).not.toContain('需要人工檢查完整申請頁面')
})

it('shows a short placeholder when qualification checks are unavailable', () => {
  const comparison: SchoolComparisonResponse = { selection_version: 'selection-1', schools: [comparisonRow('fallback-school', 'complete')] }
  render(<SchoolComparison comparison={comparison} selectedSchools={[{ school_id: 'fallback-school', school_name: 'fallback-school' }]}
    selectedSchoolId="fallback-school" onSelect={vi.fn()} />)

  const row = screen.getByRole('row', { name: /fallback-school/ })
  expect(row.querySelectorAll('th, td')[1]?.textContent).toBe('尚無資格摘要')
})

it('replaces the duplicate home notice when a school-list result is available', async () => {
  mockApi({ 'school-1': detail() }, {}, { rankingSchools: [{
    school_id: 'school-1', home_status: 'unknown', preference_matches: [],
    school_list_fit: { status: 'met', source_title: '合作學校清單.pdf', source_page: 4, warnings: [], checks: [
      { field: 'language', status: 'met', reason: '已符合。' },
      { field: 'major', status: 'met', reason: '科系不限。' },
    ] },
  }] })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  await screen.findByRole('region', { name: '學校介紹' })
  expect(screen.queryByText(/本校資格待核對：缺少本校甄選公告/)).toBeNull()
})

it('shows real per-school progress while keeping an unfinished school locked', async () => {
  const running = detail('school-1', { research_progress: {
    status: 'running', phase: 'housing', topic_status: 'running', processed_schools: 0, total_schools: 1, gaps: [],
    topic_outcomes: { courses: { field: 'courses', status: 'usable', accepted_source_ids: ['source-overview'],
      usable_fact_ids: ['fact-courses'], updated_at: '2026-11-18T00:00:00Z' } },
  } })
  mockApi({ 'school-1': running, 'school-2': detail('school-2') })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByText(/已整理 1／2 校/)).toBeTruthy()
  expect(screen.getByText(/哥白尼大學.*住宿/)).toBeTruthy()
  expect(screen.getByText(/1 個來源/)).toBeTruthy()
  expect(screen.getByRole('heading', { name: '哥白尼大學', level: 2 })).toBeTruthy()
  expect(screen.queryByRole('region', { name: '學校介紹' })).toBeNull()
  expect(screen.queryByRole('region', { name: '資料來源' })).toBeNull()
  expect(screen.queryByRole('region', { name: /研究 Agent 對話/ })).toBeNull()
  expect(screen.queryByText(/本校資格待核對：缺少本校甄選公告/)).toBeNull()
})

it('reveals one school after it finishes without waiting for another school', async () => {
  const details = {
    'school-1': detail('school-1', { research_progress: { status: 'running', phase: 'overview', processed_schools: 0, total_schools: 1, gaps: [] } }),
    'school-2': detail('school-2', { research_progress: { status: 'queued', phase: 'queued', processed_schools: 0, total_schools: 1, gaps: [] } }),
  }
  mockApi(details)
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByText(/已整理 0／2 校/)).toBeTruthy()
  expect(screen.queryByRole('region', { name: '學校介紹' })).toBeNull()
  details['school-1'] = detail('school-1')

  await waitFor(() => expect(screen.getByRole('region', { name: '學校介紹' })).toBeTruthy(), { timeout: 5000 })
  expect(screen.getByText(/已整理 1／2 校/)).toBeTruthy()
  const waitingRow = within(screen.getByRole('table')).getByRole('row', { name: /第二所大學/ })
  expect(waitingRow.textContent).not.toContain('秋季交換')
  expect(within(waitingRow).queryByRole('link')).toBeNull()
})

it('offers a working retry after the batch cannot start', async () => {
  const calls = mockApi({ 'school-1': detail('school-1', { research_progress: {
    status: 'not_started', phase: 'queued', processed_schools: 0, total_schools: 1, gaps: [],
  } }) }, {}, { batchFailures: 1 })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('alert')).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: '重試研究' }))
  await waitFor(() => expect(calls.filter((call) => call.url.endsWith('/research-batch'))).toHaveLength(2))
  expect(screen.queryByRole('alert')).toBeNull()
})

it('does not reveal a completed detail before confirming the current school selection', async () => {
  mockApi({ 'school-1': detail() }, {}, { selectionFailures: 1 })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(screen.queryByRole('region', { name: '學校介紹' })).toBeNull()
  expect(screen.queryByRole('region', { name: '資料來源' })).toBeNull()
  expect(screen.queryByRole('region', { name: /研究 Agent 對話/ })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '重試研究' }))
  expect(await screen.findByRole('region', { name: '學校介紹' })).toBeTruthy()
})

it('selects another researched school from the comparison without inline source links', async () => {
  const onSelect = vi.fn()
  mockApi({ 'school-1': detail(), 'school-2': detail('school-2') })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSelectSchool={onSelect} />)
  const row = within(await screen.findByRole('table')).getByRole('row', { name: /第二所大學/ })
  expect(within(row).queryByRole('link')).toBeNull()
  await userEvent.click(within(row).getByRole('button', { name: '第二所大學' }))
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-2', schoolName: '第二所大學' })
})

it('lets a new school ask while an old school response is still pending', async () => {
  let resolveOld!: (value: Response) => void
  const delayed = new Promise<Response>((resolve) => { resolveOld = resolve })
  mockApi({ 'school-1': detail(), 'school-2': detail('school-2') }, {}, {
    delayedMessageSchoolId: 'school-1', delayedMessageResponse: delayed,
  })
  const view = render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  await screen.findByRole('region', { name: /研究 Agent 對話/ })
  await userEvent.type(screen.getByLabelText('訊息'), '舊校問題')
  await userEvent.click(screen.getByRole('button', { name: '傳送訊息' }))
  expect(screen.getByRole('button', { name: '正在核對來源…' })).toBeTruthy()
  view.rerender(<SchoolDetail sessionId="session-1" schoolId="school-2" onBackToRanking={vi.fn()} />)
  await screen.findByRole('heading', { name: '第二所大學', level: 2 })
  await userEvent.type(screen.getByLabelText('訊息'), '新校問題')
  expect(screen.getByRole('button', { name: '傳送訊息' }).hasAttribute('disabled')).toBe(false)
  await userEvent.click(screen.getByRole('button', { name: '傳送訊息' }))
  expect(await screen.findByText('新校問題')).toBeTruthy()
  resolveOld(response({ school_id: 'school-1', data_version: 'version-1', messages: [] }))
  expect(screen.queryByText('舊校問題')).toBeNull()
})

it('hides old school details during the first render after switching schools', async () => {
  mockApi({ 'school-1': detail(), 'school-2': detail('school-2', { research_progress: {
    status: 'running', phase: 'overview', processed_schools: 0, total_schools: 1, gaps: [],
  } }) })
  const view = render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  expect(await screen.findByRole('region', { name: '學校介紹' })).toBeTruthy()
  view.rerender(<SchoolDetail sessionId="session-1" schoolId="school-2" onBackToRanking={vi.fn()} />)
  expect(screen.queryByRole('region', { name: '學校介紹' })).toBeNull()
  expect(screen.queryByRole('region', { name: '資料來源' })).toBeNull()
  expect(screen.queryByRole('region', { name: /研究 Agent 對話/ })).toBeNull()
})

it('lists actual missing research topics for a partially completed school', async () => {
  mockApi({ 'school-1': detail('school-1', { research_progress: {
    status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1,
    gaps: ['課程資料仍缺少官方來源。', '住宿資料仍缺少官方來源。'], topic_outcomes: {},
  } }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  expect(await screen.findByRole('region', { name: '學校介紹' })).toBeTruthy()
  const progress = screen.getByRole('region', { name: '深入研究進度' })
  await userEvent.click(within(progress).getByText(/哥白尼大學：/))
  expect(within(progress).getByText('課程資料仍缺少官方來源。')).toBeTruthy()
  expect(within(progress).getByText('住宿資料仍缺少官方來源。')).toBeTruthy()
})

it('reuses the current Step 4 Chinese introduction and monthly estimate in Step 5', async () => {
  const overview = fact('overview', 'The university is an international research institution.')
  const monthly_living_total = { ...detail().monthly_living_total, origin: 'ai_estimate', lower: '1800', upper: '2800', currency: 'CAD', note: 'AI 推估。' }
  mockApi({ 'school-1': detail('school-1', { facts: [overview], overview: [overview], detail_summary: null, monthly_living_total }) }, {}, {
    rankingSchools: [{ school_id: 'school-1', summary: { status: 'ready', sentences: [
      { text: '這所大學重視國際研究合作。', fact_ids: [overview.id] },
    ] }, preference_matches: [{ preference_id: 'cost', key: 'lifestyle', value: '生活費低一點',
      status: 'matched', estimate_basis: 'general_knowledge', estimate_value: '含住宿的學生月費約 1,800–2,800 加幣',
      estimate_range: { lower: 1800, upper: 2800, unit: 'CAD', period: '每月', includes_housing: true },
      estimate_uncertainty: '依一般知識推估，實際租金可能不同', explanation: '相對本次已選學校估計。', citations: [] }] }],
  })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  expect((await screen.findByRole('region', { name: '學校介紹' })).textContent).toContain('這所大學重視國際研究合作')
  expect(screen.getByRole('region', { name: '生活費' }).textContent).toContain('CAD 1800–2800')
  expect(screen.getByRole('region', { name: '生活費' }).textContent).toContain('AI 推估')
  expect(screen.getByRole('region', { name: '已選學校比較表，手機可左右捲動' }).textContent).toContain('CAD 1800–2800')
  expect(screen.queryByRole('region', { name: '偏好預估' })).toBeNull()
})

it('removes the stale-source warning and keeps source text in the footer', async () => {
  const course = fact('courses', 'Exchange students can choose courses from the faculty catalogue.', { id: 'course', status: 'stale' })
  const housing = fact('housing', 'The university provides a residence office for incoming students.', { id: 'housing', status: 'stale' })
  mockApi({ 'school-1': detail('school-1', { facts: [course, housing], courses: [course], housing: [housing], detail_summary: null }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const courses = await screen.findByRole('region', { name: '課程' })
  expect(courses.textContent).toContain('已找到課程來源，中文說明暫時未完成')
  expect(courses.textContent).not.toContain('部分來源年份未明或較早，僅供參考；實際資訊請以來源頁面為準。')
  expect(courses.querySelector('.school-topic-originals')).toBeNull()
  expect(within(screen.getByRole('region', { name: '資料來源' })).getByText(/Original: Exchange students can choose courses/)).toBeTruthy()
  expect(screen.getByRole('region', { name: '住宿' }).textContent).toContain('已找到住宿來源，中文說明暫時未完成')
})

it('does not treat a Chinese label attached to English source text as a Chinese explanation', async () => {
  const course = fact('courses', '課程來源摘錄：Exchange students may browse the English faculty catalogue.', { status: 'stale' })
  mockApi({ 'school-1': detail('school-1', { facts: [course], courses: [course], detail_summary: null }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const topic = await screen.findByRole('region', { name: '課程' })
  expect(topic.textContent).toContain('已找到課程來源，中文說明暫時未完成')
  expect(topic.textContent).toContain('English faculty catalogue')
  expect(topic.textContent).toContain('同主題來源英文原句')
})

it('does not reuse a Step 4 estimate from a different selection version', async () => {
  mockApi({ 'school-1': detail() }, {}, { rankingVersion: 'older-selection', rankingSchools: [{
    school_id: 'school-1', preference_matches: [{ preference_id: 'cost', value: '生活費低一點',
      estimate_basis: 'general_knowledge', estimate_range: { lower: 1800, upper: 2800, unit: 'CAD', includes_housing: true } }],
  }] })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  await screen.findByRole('region', { name: '生活費' })
  expect(screen.queryByRole('region', { name: '偏好預估' })).toBeNull()
  expect(screen.getByRole('region', { name: '生活費' }).textContent).not.toContain('CAD 1800')
})

it('batch starts selected schools, shows a single home notice and a footer source index', async () => {
  const calls = mockApi({ 'school-1': detail() })
  const supplement = vi.fn()
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSupplementHomeRules={supplement} />)
  expect(await screen.findByRole('region', { name: '學校介紹' })).toBeTruthy()
  expect(screen.getAllByText(/本校資格待核對：缺少本校甄選公告/)).toHaveLength(1)
  expect(screen.getByText(/申請者所屬大學/)).toBeTruthy()
  expect(screen.getByRole('region', { name: '交換方案' }).textContent).not.toContain('待補本校甄選公告')
  expect(screen.getByRole('region', { name: '學校介紹' }).querySelector('a')?.getAttribute('href')).toBe(source.url)
  expect(screen.getByRole('region', { name: '資料來源' }).textContent).toContain('University official page')
  expect(screen.getByRole('region', { name: /研究 Agent 對話/ }).compareDocumentPosition(screen.getByRole('region', { name: '資料來源' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(calls.filter((call) => call.url.endsWith('/research-batch'))).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: '補充本校甄選公告' }))
  expect(supplement).toHaveBeenCalledOnce()
})

it('keeps source text in the footer and shows Chinese status when no topic summary is available', async () => {
  const longOriginal = 'This university offers a broad range of study opportunities for international students. '.repeat(12)
  const overview = fact('overview', longOriginal)
  mockApi({ 'school-1': detail('school-1', {
    detail_summary: { status: 'pending', fingerprint: 'summary-2', sections: {}, missing_fields: ['overview'] },
    facts: [overview], overview: [overview],
  }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const topic = await screen.findByRole('region', { name: '學校介紹' })
  expect(topic.textContent).toContain('已找到學校介紹來源，中文說明暫時未完成')
  expect(topic.textContent).toContain('This university offers')
  expect(within(screen.getByRole('region', { name: '資料來源' })).getByText(/This university offers a broad range/)).toBeTruthy()
})

it('shows the program summary with its expandable source', async () => {
  const programs = fact('programs', 'Minimum B1 French, B2 recommended.', { id: 'program-fact', source_id: 'home-row:document-1:4', source_type: 'school_material' })
  const current = detail('school-1', {
    facts: [fact('overview', '哥白尼大學。'), programs],
    detail_summary: { status: 'ready', fingerprint: 'summary-program', sections: {
      programs: { text: '交換方案的法語條件至少為 B1，建議達 B2。', fact_ids: [programs.id] },
    }, missing_fields: [] },
    programs: [{ ...detail().programs[0], language: 'Minimum of B1 level of French, B2 and above recommended.' }],
    sources: [source, { source_id: 'home-row:document-1:4', source_type: 'home_pdf', title: '合作學校清單.pdf', document_id: 'document-1', page_number: 4 }],
  })
  mockApi({ 'school-1': current })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const section = await screen.findByRole('region', { name: '交換方案' })
  expect(section.textContent).toContain('交換方案的法語條件至少為 B1')
  expect(section.textContent).toContain('Minimum B1 French')
  expect(section.textContent).toContain('查看英文原句與來源')
  expect(section.querySelector('.school-topic-originals')).toBeNull()
  expect(screen.getByRole('region', { name: '資料來源' }).textContent).toContain('Minimum of B1 level of French, B2 and above recommended.')
})

it('shows LLM summaries based on topic facts even when citation IDs do not map', async () => {
  const text = 'IELTS、TOEFL iBT、TOEIC、Cambridge English Advanced、Duolingo English Test 均是英語檢定選項。'
  const overview = fact('overview', 'The university provides guidance about language tests.', { id: 'overview-fact' })
  const programs = fact('programs', 'IELTS, TOEFL iBT, TOEIC, Cambridge English Advanced and Duolingo English Test.', { id: 'program-fact' })
  mockApi({ 'school-1': detail('school-1', {
    facts: [overview, programs], overview: [overview],
    detail_summary: { status: 'ready', fingerprint: 'summary-english-names', sections: {
      overview: { text, fact_ids: ['stale-overview-id'] },
      programs: { text, fact_ids: ['stale-program-id'] },
    }, missing_fields: [] },
  }) })

  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect((await screen.findByRole('region', { name: '學校介紹' })).textContent).toContain(text)
  expect(screen.getByRole('region', { name: '交換方案' }).textContent).toContain(text)
  expect(screen.getByRole('region', { name: '學校介紹' }).textContent).toContain('同主題來源英文原句')
  expect(screen.getByRole('region', { name: '交換方案' }).textContent).toContain('同主題來源英文原句')
})

it('collects linked uploads and deduplicated conversation citations in the footer', async () => {
  const chatCitation = { evidence_id: 'chat-evidence-1', label: 7, source_id: 'chat-source', title: 'Chat source title',
    excerpt: 'The university welcomes exchange students in autumn.', kind: 'school_information' }
  const orphanCitation = { evidence_id: 'chat-evidence-orphan', label: 9, title: 'Citation without source ID',
    excerpt: 'This citation still belongs in the footer.', kind: 'school_information' }
  const histories = { 'school-1': [{ id: 'answer-1', role: 'assistant', text: '秋季有交換學生名額。',
    citations: [chatCitation, { ...chatCitation, evidence_id: 'chat-evidence-2', label: 8 }, orphanCitation], created_at: '2026-11-17T00:00:00Z' }] }
  const current = detail('school-1', {
    linked_materials: [{ source_id: 'upload-page-2', title: '已上傳交換清單.pdf', document_id: 'upload-doc', page_number: 2,
      excerpt: 'TOEIC 800 以上可申請。' }],
    programs: [{ ...detail().programs[0], notes: 'Students must apply through the home university.' }],
  })
  mockApi({ 'school-1': current }, histories)
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  const log = await screen.findByRole('log')
  expect(within(log).queryByRole('link')).toBeNull()
  expect(log.textContent).not.toMatch(/\[\d+\]/)
  expect(log.textContent).toContain('Chat source title')
  expect(log.textContent).toContain('Citation without source ID')

  expect(screen.queryByRole('region', { name: '已對應的上傳學校資料' })).toBeNull()
  expect(screen.getByText(/來源資料與原文集中在頁尾/)).toBeTruthy()
  const footer = screen.getByRole('region', { name: '資料來源' })
  expect(footer.textContent).toContain('已上傳交換清單.pdf')
  expect(footer.textContent).toContain('TOEIC 800 以上可申請。')
  expect(footer.textContent).toContain('Students must apply through the home university.')
  expect(footer.textContent?.match(/Chat source title/g)).toHaveLength(1)
  expect(footer.textContent).toContain('The university welcomes exchange students in autumn.')
  expect(footer.textContent).toContain('Citation without source ID')
  expect(footer.textContent).toContain('This citation still belongs in the footer.')
})

it('preserves bracketed numbers in user messages while hiding assistant citation markers', async () => {
  const histories = { 'school-1': [
    { id: 'question', role: 'user', text: '請解釋表格 [2026] 的條件。', created_at: '2026-11-17T00:00:00Z' },
    { id: 'answer', role: 'assistant', text: '英語門檻為 B2 [1]。', created_at: '2026-11-17T00:00:01Z' },
  ] }
  mockApi({ 'school-1': detail() }, histories)
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  const log = await screen.findByRole('log')
  expect(log.textContent).toContain('請解釋表格 [2026] 的條件。')
  expect(log.textContent).toContain('英語門檻為 B2。')
  expect(log.textContent).not.toContain('B2 [1]')
})

it('does not show an incomplete city price as a monthly total', async () => {
  const price = fact('living_cost', 'zł1,931.52 without rent', { id: 'price-1', source_id: 'city-source', source_type: 'city_web', source_title: 'Toruń prices', source_url: 'https://prices.example.org/torun', school_id: 'city:POL:torun', status: 'stale' })
  const costs = [{ ...price, monthly_range: null, estimate: null, unknown_reason: '不含房租，不能合計為完整月生活費。' }]
  mockApi({ 'school-1': detail('school-1', { facts: [fact('overview', '哥白尼大學。'), price], living_cost: costs,
    sources: [source, { source_id: 'city-source', source_type: 'city_web', title: 'Toruń prices', url: 'https://prices.example.org/torun', observed_at: '2026-11-17' }] }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const living = await screen.findByRole('region', { name: '生活費' })
  expect(living.textContent).toContain('尚無可核對的城市每月總額')
  expect(living.textContent).not.toContain('1,931.52')
  expect(living.textContent).not.toContain('不含房租')
})

it('hides price items and relative index when no city monthly total exists', async () => {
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
  expect(living.textContent).toContain('尚無可核對的城市每月總額')
  expect(living.textContent).not.toContain('PLN 1931.52')
  expect(living.textContent).not.toContain('相對消費指標 42.5')
  expect(living.textContent).not.toContain('Insurance and gym activities')
  expect(living.querySelector('a')).toBeNull()

  const footer = screen.getByRole('region', { name: '資料來源' })
  expect(footer.textContent).not.toContain('fixture 生活成本指標')
  expect(footer.textContent).not.toContain('Insurance and gym activities')
  expect([...footer.querySelectorAll('a')].some((link) => link.href === 'https://licensed.example.org/torun')).toBe(false)
})

it('shows a sourced city monthly total in its original currency without an exchange rate', async () => {
  const price = fact('living_cost', 'PLN 2500 per month')
  const cost = { ...price, monthly_range: { currency: 'PLN', lower: '2500', upper: '2500',
    lower_twd: null, upper_twd: null, source_scope: 'school' },
  estimate: { status: 'unknown', unknown_reason: '匯率日期不明。' }, unknown_reason: null }
  const total = { ...detail().monthly_living_total, origin: 'source', lower: '2500', upper: '2500', currency: 'PLN',
    source_id: 'city-source', source_title: 'Student budget', source_url: 'https://city.example.org/budget',
    source_excerpt: 'Toruń student living costs including rent are PLN 2500 per month.' }
  mockApi({ 'school-1': detail('school-1', { facts: [price], living_cost: [cost], monthly_living_total: total }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  const living = await screen.findByRole('region', { name: '生活費' })
  expect(living.textContent).toContain('PLN 2500／月')
  expect(living.textContent).toContain('來源資料')
  expect(living.textContent).not.toContain('匯率')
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
  expect(await screen.findByText('已核對該校資料。')).toBeTruthy()
  const sent = calls.find((call) => call.method === 'POST' && call.url.endsWith('/schools/school-2/messages'))
  expect(sent?.body).toEqual({ question: '課程呢？' })
  expect(within(screen.getByRole('log')).queryByRole('link')).toBeNull()
})

it('puts a concise seven-column comparison before details without inline source anchors', async () => {
  const onSelect = vi.fn()
  mockApi({ 'school-1': detail(), 'school-2': detail('school-2') })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} onSelectSchool={onSelect} />)
  const table = await screen.findByRole('table')
  expect(within(table).getAllByRole('row')).toHaveLength(3)
  expect(within(table).getByRole('columnheader', { name: '住宿' })).toBeTruthy()
  expect(within(table).getAllByRole('columnheader').map((item) => item.textContent)).toEqual([
    '學校', '資格摘要', '課程', '住宿', '城市月生活費總額', '交通', '學生支援',
  ])
  expect(screen.getByRole('region', { name: '已選學校比較表，手機可左右捲動' }).getAttribute('tabindex')).toBe('0')
  expect(table.compareDocumentPosition(screen.getByRole('heading', { name: '哥白尼大學', level: 2 })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  const secondRow = within(table).getByRole('row', { name: /第二所大學/ })
  const secondButton = within(secondRow).getByRole('button', { name: '第二所大學' })
  secondButton.focus()
  await userEvent.keyboard('{Enter}')
  expect(onSelect).toHaveBeenCalledWith({ schoolId: 'school-2', schoolName: '第二所大學' })
  await userEvent.keyboard(' ')
  expect(onSelect).toHaveBeenCalledTimes(2)
  expect(within(secondRow).queryByRole('link')).toBeNull()
  expect(screen.getByText('依主題整理學校資訊；中文說明旁可展開英文原句與來源。')).toBeTruthy()
})

it('shows each missing topic plainly without exposing internal source errors', async () => {
  mockApi({ 'school-1': detail('school-1', { facts: [], overview: [], courses: [], housing: [], living_cost: [],
    sources: [], gaps: ['unsupported_content_type'], research_progress: { status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [] } }) })
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  expect(await screen.findByRole('region', { name: '學校介紹' })).toBeTruthy()
  expect(screen.getByRole('region', { name: '課程' }).textContent).toContain('尚無可核對的課程資料')
  expect(screen.getByRole('region', { name: '住宿' }).textContent).toContain('尚無可核對的住宿資料')
  expect(document.body.textContent).not.toContain('unsupported_content_type')
})
