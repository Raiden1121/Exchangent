// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { SchoolDetail } from '../src/components/SchoolDetail'

function detail(schoolId: string, overrides: Record<string, unknown> = {}) {
  const fact = (field: string, value: string, page: number) => ({
    id: `${schoolId}-${field}`, school_id: schoolId, field, value, excerpt: `原文：${value}`,
    source_id: `${schoolId}-source-${field}`, source_type: 'school_material', source_title: `${schoolId} 校方資料`,
    source_url: null, source_page: page, content_hash: 'a'.repeat(64), observed_at: null,
    document_year: '2026-2027', valid_period: null, status: 'usable',
  })
  return {
    school_id: schoolId,
    school_name: schoolId === 'school-1' ? 'Université de Paris' : 'Université de Lyon',
    country: 'France', region: schoolId === 'school-1' ? 'Paris' : 'Lyon',
    programs: [{
      candidate_id: `${schoolId}-program`, program: '秋季交換方案', quota: '2', language: '法語 B1', notes: '須完成學分',
      home_status: 'met', home_checks: [], supplemental_prompts: [], administrative_todos: [],
      source: { source_type: 'home_pdf', title: '合作學校清單.pdf', page: 4, document_id: 'home-document', content_hash: 'b'.repeat(64) },
    }],
    facts: [fact('overview', `${schoolId} 的校園簡介。`, 5), fact('courses', '提供資料科學與設計課程。', 6), fact('housing', '可申請校內宿舍。', 9), fact('living_cost', '每月生活費約 €900。', 12), fact('transport', '學生可購買月票搭乘大眾運輸。', 14)],
    overview: [fact('overview', `${schoolId} 的校園簡介。`, 5)],
    courses: [fact('courses', '提供資料科學與設計課程。', 6)],
    housing: [fact('housing', '可申請校內宿舍。', 9)],
    living_cost: [{ ...fact('living_cost', '每月生活費約 €900。', 12), estimate: { status: 'known', approximate_twd: '31500', currency: 'EUR', period: 'month', is_approximate: true, as_of: '2026-11-17', rates_used: [{ source: 'ecb', observed_at: '2026-11-16', source_url: 'https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html' }] }, unknown_reason: null }],
    transport: [fact('transport', '學生可購買月票搭乘大眾運輸。', 14)],
    student_life: [], other_facts: {},
    sources: [{ source_id: `${schoolId}-source-overview`, source_type: 'school_material', school_id: schoolId, school_name: 'Université', country: 'France', title: '2026 法國校方資料', content_hash: 'a'.repeat(64), relative_path: 'France/Université/information.pdf', page_number: 5, document_year: '2026-2027' }],
    gaps: [], warnings: [],
    research_progress: { job_id: 'detail-job-1', status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: ['住宿資料只找到校內申請方式，費用仍待查。'] },
    host_status: { status: 'restriction_mismatch', label: '交換校官方條件不符', reasons: [{ reason: '交換校要求法語 B2，目前確認程度為 B1。' }], sources: [{ title: '交換校資格要求', url: 'https://host.example.edu/eligibility', observed_at: '2026-11-16T00:00:00Z' }] },
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('loads one school detail, shows sourced programme and living information, warns on host mismatch, and asks only that school', async () => {
  const requests: Array<{ url: string; method: string; body: unknown }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    requests.push({ url, method, body })
    if (url.endsWith('/exploration/schools/school-1') && method === 'GET') return jsonResponse(detail('school-1'))
    if (url.endsWith('/exploration/schools/school-1/research') && method === 'POST') return jsonResponse({ job_id: 'detail-job-1', school_id: 'school-1', status: 'queued', phase: 'queued', processed_schools: 0, total_schools: 1, gaps: [], reused: false }, 202)
    if (url.endsWith('/exploration/schools/school-1/questions')) return jsonResponse({ answer: '課程資料列有資料科學與設計課程。[1]', insufficient_evidence: false, citations: [{ label: 1, evidence_id: 'course-evidence', kind: 'school_information', title: '校方課程資料', excerpt: '提供資料科學與設計課程。', page: 6 }] })
    throw new Error(`Unexpected request: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: 'Université de Paris', level: 2 })).toBeTruthy()
  expect(screen.getByText('秋季交換方案')).toBeTruthy()
  expect(screen.getByText('提供資料科學與設計課程。')).toBeTruthy()
  expect(screen.getByText('可申請校內宿舍。')).toBeTruthy()
  expect(screen.getByText('學生可購買月票搭乘大眾運輸。')).toBeTruthy()
  expect(screen.getByText(/約 NT\$31,500/)).toBeTruthy()
  expect(screen.getAllByText(/資料年份：2026-2027/).length).toBeGreaterThan(0)
  expect(screen.getByRole('region', { name: '資料來源' }).textContent).toContain('2026 法國校方資料')
  expect(screen.getByRole('region', { name: '資料來源' }).textContent).not.toContain('校方提供資料')
  expect(screen.getByRole('alert', { name: '交換校限制不符' })).toBeTruthy()
  expect(screen.getByText(/原排名保留/)).toBeTruthy()
  expect(screen.queryByText(/可申請$/)).toBeNull()

  const question = screen.getByLabelText('問題')
  await userEvent.type(question, '有哪些課程？')
  await userEvent.tab()
  const sendButton = screen.getByRole('button', { name: '送出問題' })
  expect(document.activeElement).toBe(sendButton)
  await userEvent.keyboard('{Enter}')
  expect(await screen.findByText(/課程資料列有資料科學與設計課程/)).toBeTruthy()
  const questionRequest = requests.find((request) => request.url.endsWith('/questions'))
  expect(questionRequest?.url).toContain('/exploration/schools/school-1/questions')
  expect(questionRequest?.body).toEqual({ question: '有哪些課程？' })
})

it('clears the previous school immediately when the selected school changes', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/exploration/schools/school-1')) {
      return new Promise<Response>((resolve) => window.setTimeout(() => resolve(jsonResponse(detail('school-1'))), 50))
    }
    if (url.endsWith('/exploration/schools/school-2') && init?.method !== 'POST') return jsonResponse(detail('school-2'))
    if (url.endsWith('/exploration/schools/school-2/research')) return jsonResponse({ job_id: 'detail-job-2', school_id: 'school-2', status: 'complete', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [], reused: true }, 202)
    throw new Error(`Unexpected request: ${init?.method ?? 'GET'} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const view = render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)
  view.rerender(<SchoolDetail sessionId="session-1" schoolId="school-2" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: 'Université de Lyon', level: 2 })).toBeTruthy()
  await waitFor(() => expect(screen.queryByText('Université de Paris 的校園簡介。')).toBeNull())
})

it('shows missing data without asking applicants to inspect page-level failures', async () => {
  const noData = detail('school-1', {
    facts: [], overview: [], courses: [], housing: [], living_cost: [], transport: [], student_life: [],
    sources: [], gaps: ['沒有可引用的學校介紹資料。'],
    research_progress: { job_id: 'detail-job-1', status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: ['公開網頁搜尋失敗。'] },
    host_status: { status: 'not_checked', label: '交換校限制尚未核對', reasons: [], sources: [] },
  })
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/exploration/schools/school-1') && init?.method !== 'POST') return jsonResponse(noData)
    if (url.endsWith('/exploration/schools/school-1/research')) return jsonResponse({ job_id: 'detail-job-1', school_id: 'school-1', status: 'partial', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: ['公開網頁搜尋失敗。'], reused: true }, 202)
    throw new Error(`Unexpected request: ${init?.method ?? 'GET'} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: 'Université de Paris', level: 2 })).toBeTruthy()
  expect(screen.getAllByText(/目前沒有可引用的/).length).toBeGreaterThan(0)
  expect(screen.getAllByText(/沒有可引用的學校介紹資料/).length).toBeGreaterThan(0)
  expect(screen.queryByText(/公開網頁搜尋失敗/)).toBeNull()
  expect(screen.getByText('交換校限制尚未核對')).toBeTruthy()
})

it('hides stale notices but retains source dates and conflict warnings', async () => {
  const base = detail('school-1')
  const stale = { ...base.overview[0], status: 'stale' }
  const conflict = { ...base.courses[0], status: 'conflict' }
  const response = detail('school-1', {
    overview: [stale], courses: [conflict],
    warnings: ['overview 資料年份不明或已過期，請先查看來源。', '同一學年課程是否開設的來源互相矛盾，請比較引用原文。'],
    gaps: ['來源目前無法安全讀取：unsupported_content_type'],
    research_progress: { ...base.research_progress, gaps: ['web page does not identify the selected school'] },
  })
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/exploration/schools/school-1') && init?.method !== 'POST') return jsonResponse(response)
    if (url.endsWith('/exploration/schools/school-1/research')) return jsonResponse({ ...base.research_progress, reused: true }, 202)
    throw new Error(`Unexpected request: ${init?.method ?? 'GET'} ${url}`)
  }))
  render(<SchoolDetail sessionId="session-1" schoolId="school-1" onBackToRanking={vi.fn()} />)

  expect(await screen.findByRole('heading', { name: 'Université de Paris', level: 2 })).toBeTruthy()
  expect(screen.queryByText(/資料可能過期|資料年份不明或已過期|unsupported_content_type|web page does not identify/)).toBeNull()
  expect(screen.getByText(/同一學年課程是否開設的來源互相矛盾/)).toBeTruthy()
  expect(screen.getAllByText(/資料年份：2026-2027/).length).toBeGreaterThan(0)
})

it('returns to the ranking when the selected school is no longer valid for this session', async () => {
  const onBackToRanking = vi.fn()
  const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ detail: 'school no longer selected' }, 404))
  vi.stubGlobal('fetch', fetchMock)
  render(<SchoolDetail sessionId="session-1" schoolId="stale-school" onBackToRanking={onBackToRanking} />)

  await waitFor(() => expect(onBackToRanking).toHaveBeenCalledOnce())
  expect(screen.getByRole('alert')).toBeTruthy()
})
