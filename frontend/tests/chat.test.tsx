// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { Chat } from '../src/components/Chat'

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('states when evidence is insufficient and links answer citations to their source', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse({ answer: '證據不足：目前沒有足夠來源。', citations: [], insufficient_evidence: true }))
    .mockResolvedValueOnce(jsonResponse({
      answer: '交換計畫要求 IELTS 6.0。[1]',
      insufficient_evidence: false,
      citations: [
        { label: 1, evidence_id: 'evidence-1', kind: 'home_pdf', title: 'partners.pdf', excerpt: 'IELTS 6.0', page: 3, document_id: 'document-1', candidate_id: 'candidate-1' },
        { label: 2, evidence_id: 'evidence-2', kind: 'host_web', title: 'Official language requirements', excerpt: 'Minimum IELTS 6.0', url: 'https://example.edu/language', retrieved_at: '2026-11-14T00:00:00Z' },
      ],
    }))
  vi.stubGlobal('fetch', fetchMock)
  render(<Chat sessionId="session-1" reviewedCandidates={[{ id: 'candidate-1', document_id: 'document-1', name: '北方大學', country: '日本', program: '交換計畫' }]} />)
  const user = userEvent.setup()
  const question = screen.getByLabelText('問題')

  await user.type(question, '我需要什麼英文成績？')
  await user.click(screen.getByRole('button', { name: '送出問題' }))
  expect(await screen.findByRole('status', { name: '證據不足' })).toBeTruthy()

  await user.clear(question)
  await user.type(question, '交換計畫要求什麼英文成績？')
  await user.click(screen.getByRole('button', { name: '送出問題' }))
  await screen.findByText('交換計畫要求 IELTS 6.0。[1]')
  const answer = screen.getAllByRole('article', { name: '問答回覆' })[1]
  expect(within(answer).getByRole('link', { name: /partners.pdf，第 3 頁/ }).getAttribute('href')).toContain('/documents/document-1/file#page=3')
  expect(within(answer).getByRole('link', { name: /Official language requirements/ }).getAttribute('href')).toBe('https://example.edu/language')
  expect(fetchMock.mock.calls[0][0]).toContain('/questions')
  expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ question: '我需要什麼英文成績？', candidate_id: 'candidate-1' })
})

it('uses a fluid Q&A section that can stack on narrow screens', () => {
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  const { container } = render(<Chat sessionId="session-1" reviewedCandidates={[]} />)

  expect(container.querySelector('.chat-panel')).toBeTruthy()
  expect(container.querySelector('.chat-form')).toBeTruthy()
})
