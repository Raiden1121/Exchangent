// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../src/App'
import { SESSION_STORAGE_KEY } from '../src/api/client'

const facts = {
  home_institution: '',
  degree: '',
  year: null,
  departure_year: null,
  major: '',
  grade: null,
  grade_scale: '',
  language_tests: [],
  language_levels: [],
  nationality: '',
  term: '',
}

function advisorState() {
  return {
    phase: 'intake',
    question: '你目前就讀哪一所大學？',
    question_field: 'home_institution',
    pending_prompts: [],
    deferred_prompts: [],
    draft: {
      facts,
      preference_draft: {
        source_texts: [],
        redacted_texts: [],
        factors: [],
        entities: [],
        unresolved: [],
      },
    },
    history: [],
    unresolved: [],
    turn_count: 0,
    summary_revision: 0,
    confirmed_at: null,
    confirmed_facts: null,
    confirmed_preferences: null,
    research_status: 'not_started',
    agent_status: 'available',
    service_error: null,
  }
}

function jsonResponse(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function privateAnswer(answer: string) {
  return {
    answer,
    insufficient_evidence: false,
    citations: [
      {
        label: 1,
        evidence_id: 'private-evidence',
        kind: 'home_pdf',
        title: '私人校務.pdf',
        excerpt: '僅舊工作階段可見的 PDF 片段',
        page: 2,
        document_id: 'private-document',
      },
    ],
  }
}

function privateExchange(answer: string, question: string) {
  return { school_id: 'school-old', data_version: 'version-old', messages: [
    { id: `question-${question}`, role: 'user', text: question, created_at: '2026-11-17T00:00:00Z' },
    { id: `answer-${question}`, role: 'assistant', text: answer,
      citations: privateAnswer(answer).citations, created_at: '2026-11-17T00:00:01Z' },
  ] }
}

function researchReadyAdvisorState() {
  return {
    ...advisorState(),
    phase: 'ready',
    question: null,
    question_field: null,
    confirmed_at: '2026-11-15T00:00:00Z',
    summary_revision: 1,
    confirmed_revision: 1,
    pending_confirmation: false,
    confirmed_facts: facts,
    confirmed_preferences: { factors: [] },
    research_status: 'complete',
  }
}

function reviewedDocument() {
  return {
    document_id: 'document-old',
    filename: 'partner-schools.pdf',
    page_count: 1,
    status: 'reviewed',
    candidates: [
      {
        id: 'candidate-old',
        name: 'Example University',
        document_id: 'document-old',
        source_page: 1,
        country: 'Canada',
        program: 'Exchange',
        quota: '2',
        language_text: '',
        notes_text: '',
        raw_cells: {},
        source_cells: [],
        review_issues: [],
        source_filename: 'partner-schools.pdf',
        home_reviewed: true,
        host_verified: true,
        official_url: null,
        requirements: [],
      },
    ],
    review_issues: [],
    home_requirements: [],
    rule_drafting_status: 'complete',
    review_revision: 1,
  }
}

function selectedSchoolDetail() {
  return {
    school_id: 'school-old', school_name: 'Example University', country: 'Canada', region: 'Toronto',
    programs: [{ candidate_id: 'candidate-old', program: 'Exchange', quota: '2', language: '', notes: '', home_status: 'met', home_checks: [], supplemental_prompts: [], administrative_todos: [], source: { source_type: 'home_pdf', title: 'partner-schools.pdf', page: 1, document_id: 'document-old', content_hash: 'a'.repeat(64) } }],
    facts: [], overview: [], courses: [], housing: [], living_cost: [], transport: [], student_life: [], other_facts: {},
    sources: [{ source_id: 'home-row:document-old:2', source_type: 'home_pdf', title: '私人校務.pdf', document_id: 'private-document', page_number: 2 }], gaps: ['目前沒有可引用的學校介紹資料。'], warnings: [],
    research_progress: { job_id: 'detail-job-old', school_id: 'school-old', status: 'complete', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [] },
    host_status: { status: 'not_checked', label: '交換校限制尚未核對', reasons: [], sources: [] },
  }
}

function mockSessionApi(options: { deleteStatus?: number } = {}) {
  const requests: Array<{ url: string; method: string }> = []
  let questionCount = 0
  let resolveDelayedQuestion: ((response: Response) => void) | null = null
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    requests.push({ url, method })

    if (method === 'DELETE' && url === '/api/sessions/session-old') {
      if (options.deleteStatus) return jsonResponse({ detail: 'delete failed' }, options.deleteStatus)
      return new Response(null, { status: 204 })
    }
    if (method === 'POST' && url === '/api/sessions/session-old/exploration/schools/school-old/messages') {
      questionCount += 1
      if (questionCount === 2) {
        return new Promise<Response>((resolve) => {
          resolveDelayedQuestion = resolve
        })
      }
      return jsonResponse(privateExchange('舊工作階段的私人回答', '舊工作階段的私人問題'))
    }
    if (url === '/api/sessions/session-old/exploration/schools/school-old/messages') {
      return jsonResponse({ school_id: 'school-old', data_version: 'version-old', messages: [] })
    }
    if (url === '/api/sessions/session-old/exploration/selection') {
      return jsonResponse({ selection_version: 'selection-old', revision: 1, school_ids: ['school-old'], researched_school_ids: ['school-old'], remaining_slots: 4 })
    }
    if (method === 'POST' && url === '/api/sessions/session-old/exploration/research-batch') {
      return jsonResponse({ selection: {}, jobs: [], max_concurrency: 2 }, 202)
    }
    if (method === 'POST' && url === '/api/sessions') {
      return jsonResponse({ id: 'session-new', expires_at: '2027-01-01T00:00:00Z' }, 201)
    }
    if (url.endsWith('/advisor/turns')) {
      return jsonResponse(url.includes('session-old') ? researchReadyAdvisorState() : advisorState())
    }
    if (url.endsWith('/documents')) {
      return jsonResponse(url.includes('session-old') ? [reviewedDocument()] : [])
    }
    if (url === '/api/sessions/session-old/exploration/schools/school-old') {
      return jsonResponse(selectedSchoolDetail())
    }
    if (method === 'POST' && url === '/api/sessions/session-old/exploration/schools/school-old/research') {
      return jsonResponse({ job_id: 'detail-job-old', school_id: 'school-old', status: 'complete', phase: 'complete', processed_schools: 1, total_schools: 1, gaps: [], reused: true }, 202)
    }
    if (method === 'POST' && url === '/api/sessions/session-old/exploration') {
      return jsonResponse({ job_id: 'exploration-old', status: 'queued', total_schools: 1, processed_schools: 0, batch_size: 20 }, 202)
    }
    if (url === '/api/sessions/session-old/exploration/exploration-old') {
      return jsonResponse({ job_id: 'exploration-old', status: 'complete', phase: 'complete', processed_schools: 1, total_schools: 1, batch_size: 20, batch_history: [], outcomes: [], gaps: [], created_at: '', updated_at: '' })
    }
    if (url === '/api/sessions/session-old/exploration/ranking') {
      return jsonResponse({ snapshot_id: 'exploration-snapshot', revision: 1, job_id: 'exploration-old', status: 'complete', provisional: false, selection_version: 'selection-old', score_enabled: false, weights: {}, preferences: [], top10: [], all: [], unknown: [], ineligible: [] })
    }
    throw new Error(`Unexpected request: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return {
    fetchMock,
    requests,
    resolveDelayedQuestion() {
      if (!resolveDelayedQuestion) {
        throw new Error('The second question request has not started.')
      }
      resolveDelayedQuestion(jsonResponse(privateExchange('不應顯示的延遲舊回答', '尚未完成的第二個私人問題')))
    },
  }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('deletes private server data and starts a fresh browser-tab session', async () => {
  const user = userEvent.setup()
  const { requests } = mockSessionApi()
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-old')

  render(<App />)

  const deleteButton = await screen.findByRole('button', { name: '刪除本次資料' })
  await waitFor(() => expect((deleteButton as HTMLButtonElement).disabled).toBe(false))
  await user.click(deleteButton)
  expect(screen.getByRole('dialog', { name: '刪除本次資料？' })).toBeTruthy()
  expect(requests.some(({ method }) => method === 'DELETE')).toBe(false)
  await user.click(screen.getByRole('button', { name: '確認刪除' }))

  await waitFor(() => {
    expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBe('session-new')
  })
  expect(requests).toContainEqual({ url: '/api/sessions/session-old', method: 'DELETE' })
  expect(requests).toContainEqual({ url: '/api/sessions', method: 'POST' })
  expect(await screen.findByRole('status', { name: '工作階段已重設' })).toBeTruthy()
  expect(screen.getByText(/公開官方頁面快取會保留/)).toBeTruthy()
})

it('keeps the session when the applicant cancels deletion', async () => {
  const user = userEvent.setup()
  const { requests } = mockSessionApi()
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-old')

  render(<App />)

  const deleteButton = await screen.findByRole('button', { name: '刪除本次資料' })
  await waitFor(() => expect((deleteButton as HTMLButtonElement).disabled).toBe(false))
  await user.click(deleteButton)
  await user.click(screen.getByRole('button', { name: '取消刪除' }))

  expect(requests.some(({ method }) => method === 'DELETE')).toBe(false)
  expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBe('session-old')
})

it('shows a visible error and keeps the current page when deletion fails', async () => {
  const user = userEvent.setup()
  const { requests } = mockSessionApi({ deleteStatus: 500 })
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-old')
  window.sessionStorage.setItem('exangent.step.session-old', 'results')
  window.sessionStorage.setItem('exangent.explorationSchool.session-old', 'school-old')

  render(<App />)
  await screen.findByRole('heading', { name: '深入探索', level: 1 })
  await user.click(screen.getByRole('button', { name: '刪除本次資料' }))
  await user.click(screen.getByRole('button', { name: '確認刪除' }))

  await screen.findByRole('alert', { name: '刪除失敗' })
  expect(screen.getByRole('heading', { name: '深入探索', level: 1 })).toBeTruthy()
  expect(window.sessionStorage.getItem(SESSION_STORAGE_KEY)).toBe('session-old')
  expect(requests).toContainEqual({ url: '/api/sessions/session-old', method: 'DELETE' })
  expect(requests.some(({ url, method }) => url === '/api/sessions' && method === 'POST')).toBe(false)
})

it('clears prior-session Q&A drafts and ignores an in-flight private response after reset', async () => {
  const user = userEvent.setup()
  const { requests, resolveDelayedQuestion } = mockSessionApi()
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-old')
  window.sessionStorage.setItem('exangent.step.session-old', 'results')
  window.sessionStorage.setItem('exangent.explorationSchool.session-old', 'school-old')

  render(<App />)

  await screen.findByRole('heading', { name: 'Example University', level: 2 })
  const question = screen.getByLabelText('訊息') as HTMLTextAreaElement
  await user.type(question, '舊工作階段的私人問題')
  await user.click(screen.getByRole('button', { name: '傳送訊息' }))

  const oldCitation = await screen.findByRole('link', { name: '來源 [1]' })
  expect(oldCitation.getAttribute('href')).toBe('#school-source-school-old-home-row%3Adocument-old%3A2')

  await user.clear(question)
  await user.type(question, '尚未完成的第二個私人問題')
  await user.click(screen.getByRole('button', { name: '傳送訊息' }))
  await waitFor(() => {
    expect(requests.filter(({ url, method }) => url.endsWith('/messages') && method === 'POST')).toHaveLength(2)
  })

  const deleteButton = screen.getByRole('button', { name: '刪除本次資料' })
  await user.click(deleteButton)
  await user.click(screen.getByRole('button', { name: '確認刪除' }))
  await screen.findByRole('status', { name: '工作階段已重設' })

  expect(screen.queryByText('舊工作階段的私人回答')).toBeNull()
  expect(screen.queryByRole('link', { name: '來源 [1]' })).toBeNull()
  expect(screen.queryByLabelText('回答')).toBeNull()
  expect(screen.queryByLabelText('訊息')).toBeNull()

  await act(async () => {
    resolveDelayedQuestion()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
  expect(screen.queryByText('不應顯示的延遲舊回答')).toBeNull()
  expect(screen.getByText(/公開官方頁面快取會保留/)).toBeTruthy()
})

it('clears saved school selection, exploration job, and weight state when deleting the session', async () => {
  const user = userEvent.setup()
  const { requests } = mockSessionApi()
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-old')
  window.sessionStorage.setItem('exangent.step.session-old', 'results')
  window.sessionStorage.setItem('exangent.explorationSchool.session-old', 'school-old')
  window.sessionStorage.setItem('exangent.explorationJob.session-old', 'exploration-old')
  window.sessionStorage.setItem('exangent.explorationWeights.session-old', '{"pref-old":4}')

  render(<App />)
  await screen.findByRole('heading', { name: 'Example University', level: 2 })
  await user.click(screen.getByRole('button', { name: '刪除本次資料' }))
  await user.click(screen.getByRole('button', { name: '確認刪除' }))
  await screen.findByRole('status', { name: '工作階段已重設' })
  expect(window.sessionStorage.getItem('exangent.explorationSchool.session-old')).toBeNull()
  expect(window.sessionStorage.getItem('exangent.explorationJob.session-old')).toBeNull()
  expect(window.sessionStorage.getItem('exangent.explorationWeights.session-old')).toBeNull()
  expect(requests).toContainEqual({ url: '/api/sessions/session-old', method: 'DELETE' })
  expect(screen.getByText(/公開官方頁面快取會保留/)).toBeTruthy()
})
