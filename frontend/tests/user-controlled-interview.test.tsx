// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AdvisorInterview } from '../src/components/AdvisorInterview'
import App from '../src/App'
import { SESSION_STORAGE_KEY } from '../src/api/client'
import type { AdvisorResponse } from '../src/api/client'

const facts = {
  home_institution: '國立中央大學', degree: '學士', year: 3, departure_year: null, major: '資訊工程系',
  grade: null, grade_scale: '', language_tests: [], language_levels: [],
  nationality: '', term: '',
}

function state(overrides: Partial<AdvisorResponse> = {}): AdvisorResponse {
  return {
    phase: 'intake', question: '你的 GPA 是多少？', question_field: 'grade',
    pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
    history: [{
      question: '請自我介紹', redacted_answer: '我就讀國立中央大學資訊工程系學士，交換時大三',
      skipped: false, field: 'introduction', revised_field: null, next_question: '你的 GPA 是多少？',
    }],
    unresolved: ['grade'], turn_count: 1, summary_revision: 1, confirmed_revision: null,
    pending_confirmation: false, can_continue_interview: true,
    confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
    research_status: 'not_started', agent_status: 'available', service_error: null,
    ...overrides,
  }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('shows the draft beside the next question and prevents confirmation from dropping unsent text', async () => {
  const onConfirm = vi.fn(async () => true)
  render(<AdvisorInterview state={state()} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} onConfirm={onConfirm} />)
  expect(screen.getByText(/我目前理解你的交換需求是/)).toBeTruthy()
  expect(screen.getByText('你的 GPA 是多少？')).toBeTruthy()
  expect(screen.getByText(/可補充；若官網資格需要/)).toBeTruthy()

  const user = userEvent.setup()
  await user.type(screen.getByRole('textbox', { name: '你的回答' }), '我還想去交通方便的城市')
  await user.click(screen.getByRole('button', { name: /確認目前資料，前往 Step 4/ }))
  expect(screen.getByRole('alert').textContent).toMatch(/先送出或清空/)
  expect(onConfirm).not.toHaveBeenCalled()

  await user.clear(screen.getByRole('textbox', { name: '你的回答' }))
  await user.click(screen.getByRole('button', { name: /確認目前資料，前往 Step 4/ }))
  expect(onConfirm).toHaveBeenCalledOnce()
})

it('shows the current empty draft before allowing an initial confirmation', () => {
  render(<AdvisorInterview state={state({ history: [], turn_count: 0 })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} onConfirm={vi.fn(async () => true)} />)
  expect(screen.getByText(/我目前理解你的交換需求是/)).toBeTruthy()
  expect(screen.getByRole('button', { name: /確認目前資料，前往 Step 4/ })).toBeTruthy()
})

it('does not list an already verified fact as missing when unresolved metadata is stale', () => {
  const knownGrade = { ...facts, grade: 3.8, grade_scale: '4.3' }
  render(<AdvisorInterview state={state({
    draft: { facts: knownGrade, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
    unresolved: ['grade', 'grade_scale'],
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)
  const missing = screen.getByText(/^還沒提供：/).textContent ?? ''
  expect(missing).not.toContain('GPA')
})

it('shows the departure calendar year and keeps optional school, grade year, and term out of general missing facts', async () => {
  const yearFacts = {
    ...facts,
    home_institution: '',
    year: null,
    term: '',
    departure_year: 2027,
  }
  render(<AdvisorInterview state={state({
    draft: {
      facts: yearFacts,
      preference_draft: state().draft.preference_draft,
    },
    unresolved: ['home_institution', 'year', 'term', 'grade'],
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)

  expect(screen.getByText('預計出發年份：2027 年')).toBeTruthy()
  const missing = screen.getByText(/^還沒提供：/).textContent ?? ''
  expect(missing).not.toContain('就讀學校')
  expect(missing).not.toContain('出發時年級')
  expect(missing).not.toContain('預計交換學期')
  await userEvent.click(screen.getByRole('button', { name: '我要修改' }))
  await userEvent.click(screen.getByRole('button', { name: '預計出發年份' }))
  expect(screen.getByRole('textbox', { name: '修正預計出發年份' })).toBeTruthy()
})

it('keeps voluntarily supplied school, study year, and term visible for review', () => {
  render(<AdvisorInterview state={state({
    draft: {
      facts: { ...facts, term: '2027 秋季' },
      preference_draft: state().draft.preference_draft,
    },
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)

  expect(screen.getByText('就讀 國立中央大學')).toBeTruthy()
  expect(screen.getByText('出發時年級：3 年級')).toBeTruthy()
  expect(screen.getByText('預計交換學期：2027 秋季')).toBeTruthy()
})

it('shows an optional fact as missing when a structured official rule requested it', () => {
  render(<AdvisorInterview state={state({
    phase: 'ready', question: null, question_field: null,
    draft: {
      facts: { ...facts, year: null },
      preference_draft: state().draft.preference_draft,
    },
    deferred_prompts: [{ field: 'year', requirement: { field: 'year', side: 'host' } }],
    unresolved: ['year'],
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)

  expect(screen.getByText(/^還沒提供：/).textContent).toContain('出發時年級')
})

it('does not confirm while a field correction has been opened but not submitted', async () => {
  const onConfirm = vi.fn(async () => true)
  render(<AdvisorInterview state={state()} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} onConfirm={onConfirm} />)
  await userEvent.click(screen.getByRole('button', { name: '我要修改' }))
  await userEvent.click(screen.getByRole('button', { name: '主修科系' }))
  await userEvent.click(screen.getByRole('button', { name: /確認目前資料，前往 Step 4/ }))
  expect(screen.getByRole('alert').textContent).toMatch(/先完成或取消修正/)
  expect(onConfirm).not.toHaveBeenCalled()
})

it('keeps confirmed interview read only while research is running', () => {
  const researching = state({
    phase: 'research', question: null, question_field: null,
    confirmed_at: '2026-11-16T00:00:00Z', confirmed_revision: 1,
    confirmed_facts: facts, confirmed_preferences: { factors: [] },
    research_status: 'running',
  })
  render(<AdvisorInterview state={researching} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)
  expect(screen.getByText(/這是你已確認的交換需求/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '修改已確認的需求' })).toBeNull()
  expect(screen.queryByRole('button', { name: '修改自介中的資料' })).toBeNull()
})

it('reopens a legacy review and treats open supplement history as a field choice', async () => {
  const onContinue = vi.fn(async () => true)
  const onTurn = vi.fn(async () => true)
  const review = state({
    phase: 'review', question: null, question_field: null,
    history: [{
      question: '還想補充什麼？', redacted_answer: 'GPA 3.8／4.3', skipped: false,
      field: 'additional_info', revised_field: null, next_question: null,
    }],
  })
  const { rerender } = render(<AdvisorInterview state={review} loading={false} busy={false} error={null} onTurn={onTurn} onContinue={onContinue} />)
  await userEvent.click(screen.getByRole('button', { name: '繼續補充' }))
  expect(onContinue).toHaveBeenCalledOnce()

  rerender(<AdvisorInterview state={state({
    question: '還想補充什麼？', question_field: 'additional_info', history: review.history,
  })} loading={false} busy={false} error={null} onTurn={onTurn} onContinue={onContinue} />)
  expect(screen.queryByRole('button', { name: '略過此題' })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '修改補充的資料' }))
  expect(screen.getByRole('group', { name: '選擇要修改的資料' })).toBeTruthy()
})

it('explains the turn limit and does not offer more agent questions', () => {
  render(<AdvisorInterview state={state({
    phase: 'review', question: null, question_field: null,
    can_continue_interview: false, turn_count: 20,
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)
  expect(screen.getByText(/已達訪談回合上限/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '繼續補充' })).toBeNull()
  expect(screen.getByText(/我目前理解你的交換需求是/)).toBeTruthy()
})

it('explains the turn limit on a completed research session', () => {
  render(<AdvisorInterview state={state({
    phase: 'ready', question: null, question_field: null,
    confirmed_at: '2026-11-16T00:00:00Z', confirmed_revision: 1,
    confirmed_facts: facts, confirmed_preferences: { factors: [] },
    research_status: 'complete', can_continue_interview: false, turn_count: 20,
  })} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)
  expect(screen.getByText(/已達訪談回合上限/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: '繼續補充' })).toBeNull()
})

it('opens Step 4 and saves the current step immediately after confirming the intake draft', async () => {
  const intake = state()
  const confirmed = {
    ...intake, phase: 'review', question: null, question_field: null,
    summary_revision: 1, confirmed_revision: 1, confirmed_at: '2026-11-16T00:00:00Z',
    confirmed_facts: facts, confirmed_preferences: { factors: [] },
  }
  const reopened = {
    ...confirmed, phase: 'intake', question: '還想補充什麼？',
    question_field: 'additional_info', pending_confirmation: true,
  }
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'interview-session')
  window.sessionStorage.setItem('exangent.step.interview-session', 'interview')
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/documents')) return new Response(JSON.stringify([{
      document_id: 'doc-1', filename: 'schools.pdf', page_count: 1, status: 'reviewed',
      review_revision: 1, rule_drafting_status: 'complete', home_requirements: [], review_issues: [],
      candidates: [{
        id: 'school-1', document_id: 'doc-1', name: 'Example University', source_page: 1,
        country: 'Japan', program: 'Exchange', quota: '1', language_text: '', notes_text: '',
        raw_cells: {}, source_cells: [], review_issues: [], source_filename: 'schools.pdf',
        home_reviewed: true, host_verified: false, official_url: null, requirements: [],
      }],
    }]), { status: 200, headers: { 'Content-Type': 'application/json' } })
    return new Response(JSON.stringify(
      url.endsWith('/advisor/summary') && init?.method === 'PUT' ? confirmed
        : url.endsWith('/advisor/continue') ? reopened : intake,
    ), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fetchMock)
  render(<App />)
  await screen.findByRole('heading', { name: '申請訪談', level: 1 })
  await userEvent.click(screen.getByRole('button', { name: /確認目前資料，前往 Step 4/ }))
  await waitFor(() => expect(screen.getByRole('heading', { name: '學校比較', level: 1 })).toBeTruthy())
  expect(window.sessionStorage.getItem('exangent.step.interview-session')).toBe('research')
  expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith('/advisor/summary') && (init as RequestInit).method === 'PUT')).toBe(true)

  await userEvent.click(screen.getByRole('button', { name: /03 · 申請訪談/ }))
  await userEvent.click(screen.getByRole('button', { name: '繼續補充' }))
  await waitFor(() => expect(screen.getByRole('log', { name: '申請訪談對話' }).textContent).toContain('還想補充什麼？'))
  expect(window.sessionStorage.getItem('exangent.step.interview-session')).toBe('interview')
  expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith('/advisor/continue') && (init as RequestInit).method === 'POST')).toBe(true)
})
