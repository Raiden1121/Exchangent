// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'

import type { AdvisorResponse } from '../src/api/client'
import { Recommendations } from '../src/components/Recommendations'

function readyState(): AdvisorResponse {
  const facts = {
    home_institution: 'Home University', degree: 'Bachelor', year: 3, departure_year: 2027, major: 'Computer Science',
    language_tests: [], language_levels: [], nationality: 'Taiwan', term: '2027 Fall',
  }
  return {
    phase: 'ready', question: null, question_field: null, pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
    history: [], unresolved: [], turn_count: 8, summary_revision: 2,
    confirmed_revision: 2, pending_confirmation: false,
    confirmed_at: '2026-11-15T00:00:00Z',
    confirmed_facts: facts, confirmed_preferences: { factors: [] }, research_status: 'complete', agent_status: 'available', service_error: null,
  }
}

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('groups all eligibility outcomes and explains missing evidence and supported preference signals', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse({
    evaluated_at: '2026-11-15T04:00:00Z', summary_revision: 2, partial: true, warnings: [],
    eligible: [{
      candidate_id: 'candidate-1', school: '北方大學', program: '交換計畫', country: '日本', status: 'eligible', rank: 1, score: 0.82,
      checks: [{ requirement: { side: 'home', field: 'major', operator: 'in', value: ['Engineering'], evidence: { kind: 'home_pdf', title: 'partners.pdf', excerpt: 'Engineering majors', page: 2 } }, status: 'met', reason: '已符合此項條件', subchecks: [] }],
      missing_fields: [], reasons: [], needed_evidence: [],
      sources: [{ kind: 'home_pdf', title: 'partners.pdf', excerpt: '交換計畫', page: 2, document_id: 'document-1' }],
      preference_matches: [{ key: 'regional_travel', value: '附近國家', status: 'matched', explanation: '日本有陸地鄰國；這只是鄰接近似訊號，不代表實際路線或入境可行。', citations: [{ kind: 'geo_reference', title: 'Natural Earth v5.1', excerpt: '陸地鄰接', url: 'https://example.org/geo' }] }],
    }],
    unknown: [{
      candidate_id: 'candidate-2', school: '中部大學', program: '春季交換', country: '韓國', status: 'unknown', rank: null, score: null,
      checks: [
        { requirement: { side: 'host', field: 'language', operator: 'gte', value: 'B2', evidence: { kind: 'host_web', title: '語言要求', excerpt: '尚未核准', url: 'https://example.edu/lang' } }, status: 'unknown', reason: '來源尚未核准。', subchecks: [] },
        { requirement: { side: 'host', field: 'grade', operator: 'gte', value: { minimum: 3, scale: '4.0' }, evidence: { kind: 'host_web', title: 'GPA 條件', excerpt: 'GPA >= 3.0/4.0', url: 'https://example.edu/gpa' } }, status: 'unknown', reason: '此 GPA 條件未納入系統資格判定。', subchecks: [] },
      ],
      missing_fields: [{ field: 'language_levels', question: '請補充你的 CEFR 英文級別。', reason: 'missing_applicant_fact', citations: [] }],
      reasons: ['語言：主辦校頁面尚未核准。'], needed_evidence: [{ side: 'host', source_id: 'host_web:https://example.edu/lang', status: 'unapproved', message: '此來源尚未由本 session 核准。', url: 'https://example.edu/lang' }], sources: [], preference_matches: [],
    }],
    ineligible: [{
      candidate_id: 'candidate-3', school: '南方大學', program: '雙聯計畫', country: '新加坡', status: 'ineligible', rank: null, score: null,
      checks: [{ requirement: { side: 'home', field: 'major', operator: 'in', value: ['Law'], evidence: { kind: 'home_pdf', title: 'partners.pdf', excerpt: '法學院限定', page: 5 } }, status: 'unmet', reason: '未符合科系要求。', subchecks: [] }],
      missing_fields: [], reasons: ['major: 未符合科系要求。'], needed_evidence: [], sources: [], preference_matches: [],
    }],
  }))
  vi.stubGlobal('fetch', fetchMock)
  render(<Recommendations sessionId="session-1" advisorState={readyState()} />)

  expect(await screen.findByRole('heading', { name: '符合資格' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: '資料不足，尚無法判定' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: '不符合資格' })).toBeTruthy()
  const eligible = screen.getByRole('article', { name: '北方大學：交換計畫' })
  expect(within(eligible).getByRole('link', { name: 'CEFR 對照來源（ETS 2025）' }).getAttribute('href')).toBe('https://www.ets.org/toeic')
  expect(within(eligible).getByText('鄰接近似訊號')).toBeTruthy()
  expect(within(eligible).getByRole('link', { name: /partners.pdf，第 2 頁/ }).getAttribute('href')).toContain('/documents/document-1/file#page=2')
  const unknown = screen.getByRole('article', { name: '中部大學：春季交換' })
  expect(within(unknown).getByText('請補充你的 CEFR 英文級別。')).toBeTruthy()
  expect(within(unknown).getByText('此 GPA 條件未納入系統資格判定。')).toBeTruthy()
  expect(within(unknown).getByText(/此來源尚未由本 session 核准/)).toBeTruthy()
  expect(fetchMock.mock.calls[0][0]).toContain('/recommendations')
})

it('does not request recommendations while follow-up or research is incomplete', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  render(<Recommendations sessionId="session-1" advisorState={{ ...readyState(), phase: 'follow_up', research_status: 'running' }} />)

  expect(screen.getByText(/完成摘要確認、官方資料研究與資格補問後/)).toBeTruthy()
  expect(fetchMock).not.toHaveBeenCalled()
})

it('does not request recommendations for a stale confirmation', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  render(<Recommendations sessionId="session-1" advisorState={{ ...readyState(), confirmed_revision: null }} />)

  expect(screen.getByText(/完成摘要確認、官方資料研究與資格補問後/)).toBeTruthy()
  expect(fetchMock).not.toHaveBeenCalled()
})
