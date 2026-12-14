// @vitest-environment jsdom
import { StrictMode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../src/App'
import { AdvisorInterview } from '../src/components/AdvisorInterview'
import type { AdvisorResponse } from '../src/api/client'

const facts = {
  home_institution: '', degree: '', year: null, departure_year: null,
  major: '', language_tests: [],
  language_levels: [], nationality: '', term: '',
}

function advisorState(overrides: Record<string, unknown> = {}) {
  return {
    intake_mode: 'structured_preferences', phase: 'intake',
    question: '選校時最在意什麼？', question_field: 'preferences',
    pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: {
      source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [],
    } },
    history: [], unresolved: [], turn_count: 0, summary_revision: 0,
    confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
    research_status: 'not_started', agent_status: 'available', service_error: null,
    ...overrides,
  }
}

function reviewedDocument() {
  return {
    document_id: 'document-1', filename: 'partner-schools.pdf', page_count: 1,
    status: 'reviewed', review_revision: 1, review_issues: [], home_requirements: [],
    rule_drafting_status: 'reviewed', candidates: [{
      id: 'candidate-1', document_id: 'document-1', name: 'Example University',
      country: 'Japan', program: 'Exchange', quota: '1', source_page: 1,
      language_text: '', notes_text: '', raw_cells: {}, source_cells: [],
      review_issues: [], source_filename: 'partner-schools.pdf', home_reviewed: true,
      host_verified: false, official_url: null, requirements: [],
    }],
  }
}

function stubJsonFetch(...bodies: unknown[]) {
  const requests = vi.fn()
  for (const body of bodies) requests.mockResolvedValueOnce({ ok: true, status: 200, json: async () => body })
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve({ ok: true, status: 200, json: async () => [reviewedDocument()] })
    }
    return requests(input, init)
  })
  return requests
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('shows the data notice and asks a ranking preference first', async () => {
  const next = advisorState({
    question: '還有其他選校考量嗎？', turn_count: 1, summary_revision: 1,
    history: [{ question: '選校時最在意什麼？', redacted_answer: '希望去日本',
      skipped: false, field: 'preferences', revised_field: null,
      next_question: '還有其他選校考量嗎？' }],
  })
  const requests = stubJsonFetch({ id: 'session-1' }, advisorState(), next)
  render(<StrictMode><App /></StrictMode>)
  expect(await screen.findByRole('heading', { name: '申請事實' })).toBeTruthy()
  expect(screen.getByText(/對話回答會傳送至 Azure Language/)).toBeTruthy()
  expect(screen.getByText('選校時最在意什麼？')).toBeTruthy()
  await userEvent.type(screen.getByRole('textbox', { name: '你的回答' }), '希望去日本')
  await userEvent.click(screen.getByRole('button', { name: '送出回答' }))
  expect(await screen.findByText('還有其他選校考量嗎？')).toBeTruthy()
  await waitFor(() => expect(JSON.parse(String((requests.mock.calls[2][1] as RequestInit).body))).toEqual({ answer: '希望去日本' }))
})

it('skips a preference question without inventing applicant facts', async () => {
  const skipped = advisorState({
    question: '還有其他選校考量嗎？', turn_count: 1,
    history: [{ question: '選校時最在意什麼？', redacted_answer: null,
      skipped: true, field: 'preferences', revised_field: null,
      next_question: '還有其他選校考量嗎？' }],
  })
  const requests = stubJsonFetch({ id: 'session-1' }, advisorState(), skipped)
  render(<App />)
  await userEvent.click(await screen.findByRole('button', { name: '略過此題' }))
  expect(await screen.findByText('還有其他選校考量嗎？')).toBeTruthy()
  expect(JSON.parse(String((requests.mock.calls[2][1] as RequestInit).body))).toEqual({ skip: true })
  expect(screen.queryByRole('spinbutton', { name: 'GPA' })).toBeNull()
})

it('sends an explicit category revision instead of a fact revision', async () => {
  const withPreference = advisorState({
    draft: { facts, preference_draft: {
      source_texts: [], redacted_texts: [], entities: [], unresolved: [],
      factors: [{ key: 'destination', value: '日本', evidence: '日本', negated: false, confidence: 1, confirmed: true }],
    } },
  })
  const requests = stubJsonFetch({ id: 'session-1' }, withPreference, withPreference)
  render(<App />)
  await screen.findByRole('button', { name: '修改目的地' })
  await userEvent.click(screen.getByRole('button', { name: '修改目的地' }))
  await userEvent.type(screen.getByRole('textbox', { name: '修正目的地' }), '德國')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))
  await waitFor(() => expect(JSON.parse(String((requests.mock.calls[2][1] as RequestInit).body))).toEqual({
    answer: '德國', revise_field: 'preferences', revise_preference_key: 'destination',
  }))
})

it('keeps pending preferences visible and sends item-level actions', async () => {
  const preferenceDraft = {
    source_texts: [], redacted_texts: [], entities: [], unresolved: ['世界排名 500 名內'],
    active_pending_id: 'pending-rank',
    pending_items: [{ id: 'pending-rank', original_text: '學校排名好一點',
      latest_text: '世界排名 500 名內', follow_up_count: 1 }],
    factors: [
      { item_id: 'rank-1', key: 'other', value: '社團活躍', evidence: '社團活躍',
        original_text: '社團活躍', subjective: true, negated: false, confidence: null, confirmed: false },
      { item_id: 'rank-2', key: 'other', value: '校園綠地多', evidence: '校園綠地多',
        original_text: '校園綠地多', subjective: true, negated: false, confidence: null, confirmed: false },
    ],
  }
  const state = advisorState({ draft: { facts, preference_draft: preferenceDraft } }) as AdvisorResponse
  const onTurn = vi.fn().mockResolvedValue(true)
  const onConfirm = vi.fn().mockResolvedValue(true)
  const onPreferenceItem = vi.fn().mockResolvedValue(true)
  const onPendingAction = vi.fn().mockResolvedValue(true)
  render(<AdvisorInterview state={state} loading={false} busy={false} error={null}
    onTurn={onTurn} onConfirm={onConfirm} onPreferenceItem={onPreferenceItem}
    onPendingAction={onPendingAction} />)

  expect(screen.getByText('學校排名好一點')).toBeTruthy()
  expect(screen.getByText('世界排名 500 名內')).toBeTruthy()
  expect(screen.getByText('這裡只整理偏好；逐校資料將在 Step 4 查證。')).toBeTruthy()
  expect(screen.queryByText(/AI 推估/)).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '以目前描述納入 Step 4' }))
  expect(onPendingAction).toHaveBeenCalledWith('pending-rank', 'accept')
  await userEvent.click(screen.getByRole('button', { name: '移除其他需求：社團活躍' }))
  expect(onPreferenceItem).toHaveBeenCalledWith('rank-1')
  await userEvent.click(screen.getByRole('button', { name: '修改其他需求：社團活躍' }))
  await userEvent.type(screen.getByRole('textbox', { name: '修正其他需求' }), '社團活動多')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))
  expect(onTurn).toHaveBeenCalledWith({ answer: '社團活動多', revise_field: 'preferences', revise_preference_id: 'rank-1' })
  await userEvent.click(screen.getByRole('button', { name: /確認目前資料/ }))
  expect(onConfirm).not.toHaveBeenCalled()
})

it('labels a weather preference as 天氣 in the saved preference list', () => {
  const preferenceDraft = {
    source_texts: [], redacted_texts: [], entities: [], unresolved: [],
    factors: [{ item_id: 'climate-1', key: 'climate', value: '天氣約20-30度 不要長年下雨',
      evidence: '天氣約20-30度 不要長年下雨', original_text: '天氣約20-30度 不要長年下雨',
      subjective: true, negated: false, confidence: null, confirmed: false }],
  }
  const state = advisorState({ draft: { facts, preference_draft: preferenceDraft } }) as AdvisorResponse
  render(<AdvisorInterview state={state} loading={false} busy={false} error={null}
    onTurn={vi.fn().mockResolvedValue(true)} />)

  expect(screen.getByText('天氣', { selector: 'strong' })).toBeTruthy()
  expect(screen.getByRole('button', { name: '修改天氣' })).toBeTruthy()
  expect(screen.getByText('天氣約20-30度 不要長年下雨')).toBeTruthy()
  expect(screen.queryByText(/AI 推估/)).toBeNull()
})

it('replaces an expired session once during initial load', async () => {
  window.sessionStorage.setItem('exangent.sessionId', 'expired-session')
  const requests = vi.fn()
    .mockResolvedValueOnce({ ok: false, status: 404 })
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ id: 'fresh-session' }) })
    .mockResolvedValueOnce({ ok: true, status: 200, json: async () => advisorState() })
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve({ ok: true, status: 200, json: async () => [reviewedDocument()] })
    }
    return requests(input, init)
  })
  render(<App />)
  expect(await screen.findByText('選校時最在意什麼？')).toBeTruthy()
  expect(window.sessionStorage.getItem('exangent.sessionId')).toBe('fresh-session')
  expect(requests).toHaveBeenCalledTimes(3)
})
