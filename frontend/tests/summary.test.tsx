// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../src/App'

const phrase = '我想交換的時候可以去附近國家'
const facts = {
  home_institution: '國立中央大學',
  degree: 'Bachelor',
  year: 3,
  major: '資訊工程',
  grade: 3.8,
  grade_scale: '4.3',
  language_tests: [
    {
      exam: 'IELTS',
      score: 6.5,
      sections: { Reading: 6.5, Listening: 7, Writing: 6, Speaking: 6 },
      taken_at: '2026-05-10',
    },
    {
      exam: 'TOEFL',
      score: 94,
      sections: { Reading: 24, Listening: 23, Speaking: 22, Writing: 25 },
      taken_at: '2026-04-01',
    },
    {
      exam: 'TOEIC',
      score: 880,
      sections: { Listening: 460, Reading: 420 },
      taken_at: '2026-03-01',
    },
  ],
  language_levels: [
    { framework: 'CEFR', language: 'English', level: 'B2', assessed_at: '2026-05-10' },
  ],
  nationality: 'Taiwan',
  term: '2027 Fall',
}

const factors = [
  {
    key: 'regional_travel',
    value: '附近國家',
    evidence: '去附近國家',
    negated: false,
    confidence: 0.35,
    confirmed: false,
  },
  {
    key: 'destination',
    value: '日本',
    evidence: '不想去日本',
    negated: true,
    confidence: 0.62,
    confirmed: false,
  },
]

function advisorState(overrides: Record<string, unknown> = {}) {
  return {
    phase: 'review',
    question: null,
    question_field: null,
    pending_prompts: [],
    deferred_prompts: [],
    draft: {
      facts,
      preference_draft: {
        source_texts: [phrase],
        redacted_texts: [phrase],
        factors,
        entities: [],
        unresolved: [],
      },
    },
    history: [],
    unresolved: [],
    turn_count: 8,
    summary_revision: 4,
    confirmed_at: null,
    confirmed_facts: null,
    confirmed_preferences: null,
    research_status: 'not_started',
    agent_status: 'available',
    service_error: null,
    ...overrides,
  }
}

function stubJsonFetch(...bodies: unknown[]) {
  const fetchMock = vi.fn()
  for (const body of bodies) {
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => body,
    })
  }
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve({ ok: true, status: 200, json: async () => [reviewedDocument()] })
    }
    return fetchMock(input, init)
  })
  return fetchMock
}

function reviewedDocument() {
  return {
    document_id: 'document-1', filename: 'partner-schools.pdf', page_count: 1,
    status: 'reviewed', review_revision: 1, review_issues: [], home_requirements: [],
    rule_drafting_status: 'complete', candidates: [{
      id: 'candidate-1', document_id: 'document-1', name: 'Example University',
      country: 'Japan', program: 'Exchange', quota: '1', source_page: 1,
      language_text: '', notes_text: '', raw_cells: {}, source_cells: [],
      review_issues: [], source_filename: 'partner-schools.pdf', home_reviewed: true,
      host_verified: false, official_url: null, requirements: [],
    }],
  }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('keeps fixed academic facts separate from preference phrases and uncertainty', async () => {
  stubJsonFetch({ id: 'summary-session', expires_at: '2026-11-16T00:00:00Z' }, advisorState())

  render(<App />)

  const fixedFacts = await screen.findByRole('group', { name: '固定事實' })
  const preferences = screen.getByRole('group', { name: '待確認偏好' })
  expect(within(fixedFacts).getByLabelText('GPA')).toBeTruthy()
  expect(within(fixedFacts).getByLabelText('GPA 滿分制')).toBeTruthy()
  expect(within(fixedFacts).getByLabelText('IELTS 總分')).toBeTruthy()
  expect(within(fixedFacts).getByLabelText('IELTS Writing 分數')).toBeTruthy()
  expect((within(fixedFacts).getByLabelText('IELTS 考試日期') as HTMLInputElement).value).toBe('2026-05-10')
  expect(within(fixedFacts).getByLabelText('TOEFL Listening 分數')).toBeTruthy()
  expect(within(fixedFacts).getByLabelText('TOEIC Reading 分數')).toBeTruthy()
  expect(within(fixedFacts).getByLabelText('CEFR 等級')).toBeTruthy()
  expect(within(preferences).getByText(phrase)).toBeTruthy()
  expect(within(preferences).getAllByText(/信心偏低/)).toHaveLength(2)
  expect(within(preferences).getByText(/辨識到否定語氣/)).toBeTruthy()
  expect(screen.getByText(/尚未確認的模型辨識不會作為申請事實或推薦條件/)).toBeTruthy()
})

it('allows editing uncertain preferences and confirms the edited facts and test sections', async () => {
  const state = advisorState()
  const editedFacts = {
    ...facts,
    language_tests: facts.language_tests.map((test, index) =>
      index === 0
        ? { ...test, sections: { ...test.sections, Writing: 6.5 } }
        : test,
    ),
  }
  const editedPreferences = [
    { ...factors[0], value: '可去鄰近國家短途旅行', confirmed: true },
  ]
  const confirmed = advisorState({
    phase: 'review',
    summary_revision: 5,
    confirmed_at: '2026-11-15T02:00:00Z',
    draft: { ...state.draft, facts: editedFacts },
    confirmed_facts: editedFacts,
    confirmed_preferences: { factors: editedPreferences },
  })
  const fetchMock = stubJsonFetch(
    { id: 'summary-session', expires_at: '2026-11-16T00:00:00Z' },
    state,
    confirmed,
    confirmed,
    confirmed,
  )

  render(<App />)
  const preferenceGroup = await screen.findByRole('group', { name: '待確認偏好' })
  const user = userEvent.setup()
  const nearbyValue = within(preferenceGroup).getByLabelText('偏好內容 1')
  await user.clear(nearbyValue)
  await user.type(nearbyValue, '可去鄰近國家短途旅行')
  await user.click(within(preferenceGroup).getByRole('button', { name: '刪除第 2 個偏好' }))

  const writingScore = screen.getByLabelText('IELTS Writing 分數')
  await user.clear(writingScore)
  await user.type(writingScore, '6.5')
  await user.click(screen.getByRole('button', { name: '確認摘要' }))

  expect(await screen.findByText(/摘要已確認，第 5 版/)).toBeTruthy()
  await waitFor(() => {
    const confirmCall = fetchMock.mock.calls[2]
    expect(String(confirmCall[0])).toContain('/sessions/summary-session/advisor/summary')
    const payload = JSON.parse(String((confirmCall[1] as RequestInit).body))
    expect(payload.expected_revision).toBe(4)
    expect(payload.facts.grade_scale).toBe('4.3')
    expect(payload.facts.language_tests[0].sections.Writing).toBe(6.5)
    expect(payload.preferences.factors).toHaveLength(1)
    expect(payload.preferences.factors[0].value).toBe('可去鄰近國家短途旅行')
    expect(payload.preferences.factors[0].confirmed).toBe(true)
  })
  expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/advisor/research'))).toBe(false)
  expect((within(preferenceGroup).getByLabelText('偏好內容 1') as HTMLInputElement).value).toBe(
    '可去鄰近國家短途旅行',
  )
  expect(within(preferenceGroup).queryByLabelText('偏好內容 2')).toBeNull()

  cleanup()
  render(<App />)
  await screen.findByRole('heading', { name: '查找官網', level: 1 })
  await user.click(await screen.findByRole('button', { name: /03 · 申請訪談/ }))
  const reloadedPreferences = await screen.findByRole('group', { name: '待確認偏好' })
  expect(
    (within(reloadedPreferences).getByLabelText('偏好內容 1') as HTMLInputElement).value,
  ).toBe('可去鄰近國家短途旅行')
  await user.clear(screen.getByLabelText('GPA'))
  await user.type(screen.getByLabelText('GPA'), '3.9')
  await user.click(screen.getByRole('button', { name: '重新確認摘要' }))

  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(5))
  const secondConfirmation = JSON.parse(
    String((fetchMock.mock.calls[4][1] as RequestInit).body),
  )
  expect(secondConfirmation.facts.grade).toBe(3.9)
  expect(secondConfirmation.preferences.factors).toEqual(editedPreferences)
})

it('keeps summary confirmation unavailable while the interview is incomplete', async () => {
  const incomplete = advisorState({ phase: 'intake', question: '你的 GPA 是多少？' })
  stubJsonFetch(
    { id: 'summary-session', expires_at: '2026-11-16T00:00:00Z' },
    incomplete,
  )

  render(<App />)

  expect(await screen.findByRole('heading', { name: '你的 GPA 是多少？' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: '確認摘要' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /04 · 查找官網/ }))
  expect(screen.getByText('請先完成訪談並確認申請條件與偏好。')).toBeTruthy()
})

it('requires a GPA scale when GPA is provided, but allows an unknown GPA', async () => {
  const ambiguousGpa = advisorState({
    draft: {
      ...advisorState().draft,
      facts: { ...facts, grade_scale: '' },
    },
  })
  const confirmed = advisorState({
    summary_revision: 5,
    confirmed_at: '2026-11-15T02:00:00Z',
    confirmed_facts: { ...facts, grade: null, grade_scale: '' },
  })
  const fetchMock = stubJsonFetch(
    { id: 'summary-session', expires_at: '2026-11-16T00:00:00Z' },
    ambiguousGpa,
    confirmed,
  )
  const user = userEvent.setup()

  render(<App />)
  await user.click(await screen.findByRole('button', { name: '確認摘要' }))

  expect((await screen.findByRole('alert')).textContent).toContain(
    '請提供 GPA 滿分制，或先清除 GPA 數值。',
  )
  expect(fetchMock).toHaveBeenCalledTimes(2)

  await user.clear(screen.getByLabelText('GPA'))
  await user.click(screen.getByRole('button', { name: '確認摘要' }))

  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
  const payload = JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))
  expect(payload.facts.grade).toBeNull()
  expect(payload.facts.grade_scale).toBe('')
})

it('shows a summary conflict once and does not expose the server response body', async () => {
  const fetchMock = stubJsonFetch(
    { id: 'summary-session', expires_at: '2026-11-16T00:00:00Z' },
    advisorState(),
  )
  fetchMock.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({ detail: 'private server detail' }),
  })

  render(<App />)
  await userEvent.click(await screen.findByRole('button', { name: '確認摘要' }))

  const alerts = await screen.findAllByRole('alert')
  expect(alerts).toHaveLength(1)
  const [alert] = alerts
  expect(alert.textContent).toContain('摘要版本已更新')
  expect(document.body.textContent).not.toContain('private server detail')
})
