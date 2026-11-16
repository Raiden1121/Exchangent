// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import App from '../src/App'
import { SESSION_STORAGE_KEY } from '../src/api/client'

const advisor = {
  phase: 'intake', question: '你目前就讀哪一所大學？', question_field: 'home_institution',
  pending_prompts: [], deferred_prompts: [],
  draft: { facts: { home_institution: '', degree: '', year: null, departure_year: null, major: '', grade: null, grade_scale: '', language_tests: [], language_levels: [], nationality: '', term: '' }, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
  history: [], unresolved: [], turn_count: 0, summary_revision: 0,
  confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
  research_status: 'not_started', agent_status: 'available', service_error: null,
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.unstubAllGlobals()
})

it('opens with document upload and explains locked future stages', async () => {
  window.sessionStorage.setItem(SESSION_STORAGE_KEY, 'session-1')
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    return new Response(JSON.stringify(url.endsWith('/documents') ? [] : advisor), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    })
  }))
  render(<App />)

  expect(await screen.findByRole('heading', { name: '上傳交換校清單' })).toBeTruthy()
  const navigation = screen.getByRole('navigation', { name: '申請流程' })
  expect(navigation.querySelectorAll('button')).toHaveLength(5)
  await userEvent.click(screen.getByRole('button', { name: /申請訪談/ }))
  expect(await screen.findByText('請先選擇並儲存至少一間有興趣的學校。')).toBeTruthy()
  expect(screen.queryByRole('textbox', { name: '回答' })).toBeNull()
})
