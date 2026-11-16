// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { StrictMode } from 'react'

import App from '../src/App'

const emptyFacts = {
  home_institution: '',
  degree: '',
  year: null,
  major: '',
  grade: null,
  grade_scale: '',
  language_tests: [],
  language_levels: [],
  nationality: '',
  term: '',
}

function advisorState(overrides: Record<string, unknown> = {}) {
  return {
    phase: 'intake',
    question: '你目前就讀哪一所大學？',
    question_field: 'home_institution',
    pending_prompts: [],
    deferred_prompts: [],
    draft: {
      facts: emptyFacts,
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

function session(id = 'session-1') {
  return { id, expires_at: '2026-11-16T00:00:00Z' }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('shows the Azure data notice before the first turn and asks one question at a time', async () => {
  const first = advisorState()
  const next = advisorState({
    question: '你目前就讀的學位類別是什麼？',
    question_field: 'degree',
    turn_count: 1,
    history: [
      {
        question: '你目前就讀哪一所大學？',
        redacted_answer: '中央大學',
        skipped: false,
        field: 'home_institution',
        revised_field: null,
        next_question: '你目前就讀的學位類別是什麼？',
      },
    ],
  })
  const fetchMock = stubJsonFetch(session(), first, next)

  render(
    <StrictMode>
      <App />
    </StrictMode>,
  )

  expect(
    await screen.findByText(/原始回答會傳送至 Azure Language/),
  ).toBeTruthy()
  expect(
    await screen.findByRole('heading', { name: '你目前就讀哪一所大學？' }),
  ).toBeTruthy()
  expect(window.sessionStorage.getItem('exangent.sessionId')).toBe('session-1')

  await userEvent.type(screen.getByRole('textbox', { name: '回答' }), '中央大學')
  await userEvent.click(screen.getByRole('button', { name: '送出回答' }))

  expect(
    await screen.findByRole('heading', { name: '你目前就讀的學位類別是什麼？' }),
  ).toBeTruthy()
  expect(
    screen.queryByRole('heading', { name: '你目前就讀哪一所大學？' }),
  ).toBeNull()
  await waitFor(() => {
    const turnCall = fetchMock.mock.calls[2]
    expect(String(turnCall[0])).toContain('/sessions/session-1/advisor/turns')
    expect(JSON.parse(String((turnCall[1] as RequestInit).body))).toEqual({
      answer: '中央大學',
    })
  })
})

it('submits a skipped question without inventing a fact', async () => {
  const skipped = advisorState({
    question: '你目前就讀的學位類別是什麼？',
    question_field: 'degree',
    turn_count: 1,
    unresolved: ['home_institution'],
    history: [
      {
        question: '你目前就讀哪一所大學？',
        redacted_answer: null,
        skipped: true,
        field: 'home_institution',
        revised_field: null,
        next_question: '你目前就讀的學位類別是什麼？',
      },
    ],
  })
  const fetchMock = stubJsonFetch(session(), advisorState(), skipped)

  render(<App />)
  await screen.findByRole('heading', { name: '你目前就讀哪一所大學？' })
  await userEvent.click(screen.getByRole('button', { name: '略過此題' }))

  expect(
    await screen.findByRole('heading', { name: '你目前就讀的學位類別是什麼？' }),
  ).toBeTruthy()
  expect(screen.getByText(/尚未提供：就讀學校/)).toBeTruthy()
  expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({
    skip: true,
  })
})

it('lets the applicant revise an earlier answer during the interview', async () => {
  const afterFirstAnswer = advisorState({
    question: '你的主修科系是什麼？',
    question_field: 'major',
    turn_count: 1,
    history: [
      {
        question: '你目前就讀哪一所大學？',
        redacted_answer: '國立[PERSON]',
        skipped: false,
        field: 'home_institution',
        revised_field: null,
        next_question: '你的主修科系是什麼？',
      },
    ],
  })
  const afterRevision = advisorState({
    question: '你的主修科系是什麼？',
    question_field: 'major',
    turn_count: 2,
    history: [
      ...afterFirstAnswer.history,
      {
        question: '你的主修科系是什麼？',
        redacted_answer: '國立清華大學',
        skipped: false,
        field: 'major',
        revised_field: 'home_institution',
        next_question: '你的主修科系是什麼？',
      },
    ],
    draft: {
      facts: { ...emptyFacts, home_institution: '國立清華大學' },
      preference_draft: advisorState().draft.preference_draft,
    },
  })
  const afterSecondRevision = advisorState({
    question: '你的主修科系是什麼？',
    question_field: 'major',
    turn_count: 3,
    history: [
      ...afterRevision.history,
      {
        question: '你的主修科系是什麼？',
        redacted_answer: '國立陽明交通大學',
        skipped: false,
        field: 'major',
        revised_field: 'home_institution',
        next_question: '你的主修科系是什麼？',
      },
    ],
    draft: {
      facts: { ...emptyFacts, home_institution: '國立陽明交通大學' },
      preference_draft: advisorState().draft.preference_draft,
    },
  })
  const fetchMock = stubJsonFetch(
    session(),
    advisorState(),
    afterFirstAnswer,
    afterRevision,
    afterSecondRevision,
  )

  render(<App />)
  await screen.findByRole('heading', { name: '你目前就讀哪一所大學？' })
  await userEvent.type(screen.getByRole('textbox', { name: '回答' }), '中央大學')
  await userEvent.click(screen.getByRole('button', { name: '送出回答' }))

  await screen.findByRole('heading', { name: '你的主修科系是什麼？' })
  await userEvent.click(screen.getByRole('button', { name: '修改就讀學校' }))
  expect(
    screen.getByRole('heading', { name: '修改：就讀學校' }),
  ).toBeTruthy()
  expect(screen.getByText('目前待回答：你的主修科系是什麼？')).toBeTruthy()
  const answer = screen.getByRole('textbox', { name: '修改就讀學校' })
  expect((answer as HTMLTextAreaElement).value).toBe('')
  await userEvent.clear(answer)
  await userEvent.type(answer, '國立清華大學')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))

  await waitFor(() => {
    expect(JSON.parse(String((fetchMock.mock.calls[3][1] as RequestInit).body))).toEqual({
      answer: '國立清華大學',
      revise_field: 'home_institution',
    })
  })

  expect(await screen.findByText('修正：就讀學校')).toBeTruthy()
  expect(screen.getByText('原題：你的主修科系是什麼？')).toBeTruthy()
  await userEvent.click(
    screen.getByRole('button', { name: '再次修改就讀學校' }),
  )
  expect(screen.getByRole('heading', { name: '修改：就讀學校' })).toBeTruthy()
  const revisedAnswer = screen.getByRole('textbox', { name: '修改就讀學校' })
  await userEvent.type(revisedAnswer, '國立陽明交通大學')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))

  await waitFor(() => {
    expect(JSON.parse(String((fetchMock.mock.calls[4][1] as RequestInit).body))).toEqual({
      answer: '國立陽明交通大學',
      revise_field: 'home_institution',
    })
  })
})

it('replaces an expired stored session once during initial load', async () => {
  window.sessionStorage.setItem('exangent.sessionId', 'expired-session')
  const fetchMock = vi.fn()
  fetchMock
    .mockResolvedValueOnce({ ok: false, status: 404 })
    .mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => session('fresh-session'),
    })
    .mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => advisorState(),
    })
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve({ ok: true, status: 200, json: async () => [reviewedDocument()] })
    }
    return fetchMock(input, init)
  })

  render(<App />)

  expect(
    await screen.findByRole('heading', { name: '你目前就讀哪一所大學？' }),
  ).toBeTruthy()
  expect(window.sessionStorage.getItem('exangent.sessionId')).toBe('fresh-session')
  expect(fetchMock).toHaveBeenCalledTimes(3)
  expect(String(fetchMock.mock.calls[0][0])).toContain(
    '/sessions/expired-session/advisor/turns',
  )
  expect(String(fetchMock.mock.calls[1][0])).toContain('/sessions')
  expect(String(fetchMock.mock.calls[2][0])).toContain(
    '/sessions/fresh-session/advisor/turns',
  )
})
