// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../src/App'
import { SESSION_STORAGE_KEY, type AdvisorResponse } from '../src/api/client'
import { AdvisorSummaryMessage } from '../src/components/AdvisorSummaryMessage'

const facts = {
  home_institution: '', degree: 'Bachelor', year: null, departure_year: 2027,
  major: '資訊工程', grade: null, grade_scale: '', language_tests: [{ exam: 'TOEIC', score: 855, sections: {}, taken_at: null }],
  language_levels: [], nationality: '', term: '',
}

function advisor(overrides: Partial<AdvisorResponse> = {}): AdvisorResponse {
  return {
    intake_mode: 'structured_preferences', phase: 'intake', question: '選校時在意什麼？',
    question_field: 'preferences', pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: { source_texts: [], redacted_texts: [], factors: [],
      entities: [], unresolved: [] } },
    history: [], unresolved: [], turn_count: 2, summary_revision: 4,
    confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
    research_status: 'not_started', agent_status: 'available', service_error: null,
    ...overrides,
  }
}

function reviewedDocument() {
  return [{
    document_id: 'doc-1', filename: 'partners.pdf', page_count: 1, status: 'reviewed',
    review_revision: 1, review_issues: [], home_requirements: [], rule_drafting_status: 'reviewed',
    candidates: [{ id: 'school-1', document_id: 'doc-1', name: 'Host University',
      country: 'Germany', program: 'Exchange', quota: '', source_page: 1,
      language_text: '', notes_text: '', raw_cells: {}, source_cells: [], review_issues: [],
      source_filename: 'partners.pdf', home_reviewed: true, host_verified: false,
      official_url: null, requirements: [] }],
  }]
}

function stubApi(initial: AdvisorResponse, options: {
  patch?: AdvisorResponse; confirm?: AdvisorResponse; confirmStatus?: number
} = {}) {
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'summary-session')
  const requests = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (!init?.method && url.endsWith('/documents')) return new Response(JSON.stringify(reviewedDocument()), { status: 200 })
    if (url.endsWith('/advisor/facts')) return new Response(JSON.stringify(options.patch ?? initial), { status: 200 })
    if (url.endsWith('/advisor/summary')) return options.confirmStatus
      ? new Response(JSON.stringify({ detail: 'private server detail' }), { status: options.confirmStatus })
      : new Response(JSON.stringify(options.confirm ?? initial), { status: 200 })
    if (url.endsWith('/advisor/turns')) return new Response(JSON.stringify(initial), { status: 200 })
    if (url.endsWith('/recommendations')) return new Response(JSON.stringify({
      eligible: [], unknown: [], ineligible: [], evaluated_at: '2026-11-16T12:00:00Z',
      summary_revision: initial.summary_revision, partial: false, warnings: [],
    }), { status: 200 })
    return new Response('{}', { status: 200 })
  })
  vi.stubGlobal('fetch', requests)
  return requests
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('shows confirmed facts and preferences as separate parts of the draft', () => {
  const current = advisor({ draft: {
    facts, preference_draft: { source_texts: [], redacted_texts: [], entities: [], unresolved: [],
      factors: [{ key: 'regional_travel', value: '附近國家', evidence: '附近國家',
        negated: false, confidence: 1, confirmed: true }] },
  } })
  render(<AdvisorSummaryMessage state={current} />)
  expect(screen.getByText('主修：資訊工程')).toBeTruthy()
  expect(screen.getByText('預計出發年份：2027 年')).toBeTruthy()
  expect(screen.getByText(/鄰近國家：附近國家/)).toBeTruthy()
  expect(screen.getByText(/申請事實可在上方表格補充/)).toBeTruthy()
})

it('shows a derived language reference from a saved TOEIC score without claiming an independent certificate', () => {
  const current = advisor({ draft: { ...advisor().draft, facts: { ...facts,
    language_tests: [{ exam: 'TOEIC', score: 855, sections: {}, taken_at: null }],
  } }, language_references: [{ status: 'mapped', language: 'English', level: 'B2', basis: 'total_estimate',
    source_url: 'https://www.ets.org/toeic', source_version: 'ETS 2025', estimated: true, reason: null,
    section_levels: {} }] })
  render(<AdvisorSummaryMessage state={current} />)
  expect(screen.getByText(/TOEIC：855/)).toBeTruthy()
  expect(screen.getByText(/英文 CEFR 參考級別：B2（估計）/)).toBeTruthy()
  expect(screen.getByText(/^還沒提供：/).textContent).not.toContain('語言級別')
})

it('saves the form first, then confirms the current revision and turn count', async () => {
  const initial = advisor()
  const patched = advisor({ summary_revision: 5, draft: { ...initial.draft,
    facts: { ...facts, grade: 3.8, grade_scale: '4.3' } } })
  const confirmed = advisor({ ...patched, phase: 'research', confirmed_at: '2026-11-16T12:00:00Z',
    confirmed_revision: 5, confirmed_facts: patched.draft.facts, confirmed_preferences: { factors: [] } })
  const requests = stubApi(initial, { patch: patched, confirm: confirmed })
  render(<App />)
  const user = userEvent.setup()
  await user.type(await screen.findByRole('spinbutton', { name: 'GPA' }), '3.8')
  await user.selectOptions(screen.getByRole('combobox', { name: 'GPA 滿分制' }), '4.3')
  await user.click(screen.getByRole('button', { name: '確認目前資料，前往 Step 4' }))
  expect(screen.getByText('申請事實尚未儲存，請先儲存或還原。')).toBeTruthy()
  expect(requests.mock.calls.some(([url]) => String(url).endsWith('/advisor/summary'))).toBe(false)
  await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
  await screen.findByText('申請資料已儲存。')
  await user.click(screen.getByRole('button', { name: '確認目前資料，前往 Step 4' }))
  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith('/advisor/summary'))).toBe(true))
  const patchCall = requests.mock.calls.find(([url]) => String(url).endsWith('/advisor/facts'))!
  const patchBody = JSON.parse(String((patchCall[1] as RequestInit).body))
  expect(patchBody).toEqual({ expected_revision: 4, expected_turn_count: 2,
    changes: { grade: 3.8, grade_scale: '4.3' } })
  const confirmCall = requests.mock.calls.find(([url]) => String(url).endsWith('/advisor/summary'))!
  const confirmBody = JSON.parse(String((confirmCall[1] as RequestInit).body))
  expect(confirmBody.expected_revision).toBe(5)
  expect(confirmBody.expected_turn_count).toBe(2)
  expect(confirmBody.facts.grade).toBe(3.8)
})

it('keeps GPA optional and clears it with an explicit patch', async () => {
  const initial = advisor({ draft: { ...advisor().draft, facts: { ...facts, grade: 3.7, grade_scale: '4.3' } } })
  const requests = stubApi(initial)
  render(<App />)
  const user = userEvent.setup()
  const grade = await screen.findByRole('spinbutton', { name: 'GPA' })
  await user.clear(grade)
  await user.selectOptions(screen.getByRole('combobox', { name: 'GPA 滿分制' }), '')
  await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith('/advisor/facts'))).toBe(true))
  const patchCall = requests.mock.calls.find(([url]) => String(url).endsWith('/advisor/facts'))!
  expect(JSON.parse(String((patchCall[1] as RequestInit).body)).changes).toEqual({ grade: null, grade_scale: '' })
})

it('shows a generic conflict and keeps the server detail private', async () => {
  stubApi(advisor(), { confirmStatus: 409 })
  render(<App />)
  await userEvent.click(await screen.findByRole('button', { name: '確認目前資料，前往 Step 4' }))
  expect((await screen.findByRole('alert')).textContent).toContain('版本已更新')
  expect(document.body.textContent).not.toContain('private server detail')
})

it('does not leave Step 3 with unsaved form edits after an earlier confirmation', async () => {
  const confirmed = advisor({ phase: 'ready', research_status: 'complete',
    confirmed_at: '2026-11-16T12:00:00Z', confirmed_revision: 4,
    confirmed_facts: facts, confirmed_preferences: { factors: [] } })
  stubApi(confirmed)
  render(<App />)
  await screen.findByRole('heading', { name: '學校比較', level: 1 })
  await userEvent.click(screen.getByRole('button', { name: /03 · 申請訪談/ }))
  await userEvent.type(await screen.findByRole('textbox', { name: '主修科系' }), '修訂')
  await userEvent.click(screen.getByRole('button', { name: /04 · 學校比較/ }))
  expect(screen.getByRole('heading', { name: '申請訪談', level: 1 })).toBeTruthy()
  expect(screen.getByText('申請事實尚未儲存，請先儲存或還原。')).toBeTruthy()
})
