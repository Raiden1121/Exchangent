// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { AdvisorInterview } from '../src/components/AdvisorInterview'
import type { AdvisorResponse } from '../src/api/client'

const facts = {
  home_institution: '中央大學', degree: '', year: null, departure_year: null, major: '資訊管理系',
  grade: null, grade_scale: '', language_tests: [], language_levels: [],
  nationality: '', term: '',
}

function interviewState(field: 'introduction' | 'home_institution'): AdvisorResponse {
  return {
    phase: 'intake', question: '你目前就讀的學位類別是什麼？', question_field: 'degree',
    pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
    history: [{
      question: field === 'introduction' ? '可以介紹一下你自己嗎？' : '你目前就讀哪一所大學？',
      redacted_answer: '我讀中央大學資訊管理系', skipped: false,
      field, revised_field: null, next_question: '你目前就讀的學位類別是什麼？',
    }],
    unresolved: ['degree'], turn_count: 1, summary_revision: 0,
    confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
    research_status: 'not_started', agent_status: 'available', service_error: null,
  }
}

afterEach(cleanup)

it('opens a field picker for an introductory answer and revises only the selected field', async () => {
  const onTurn = vi.fn(async () => true)
  render(<AdvisorInterview state={interviewState('introduction')} loading={false} busy={false} error={null} onTurn={onTurn} />)

  await userEvent.click(screen.getByRole('button', { name: '修改自介中的資料' }))
  await userEvent.click(screen.getByRole('button', { name: '主修科系' }))
  await userEvent.type(screen.getByRole('textbox', { name: '修正主修科系' }), '資訊工程系')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))

  expect(onTurn).toHaveBeenCalledWith({ answer: '資訊工程系', revise_field: 'major' })
})

it('keeps direct revision for an older single-field answer', async () => {
  const onTurn = vi.fn(async () => true)
  render(<AdvisorInterview state={interviewState('home_institution')} loading={false} busy={false} error={null} onTurn={onTurn} />)

  await userEvent.click(screen.getByRole('button', { name: '修改這項回答' }))
  await userEvent.type(screen.getByRole('textbox', { name: '修正就讀學校' }), '清華大學')
  await userEvent.click(screen.getByRole('button', { name: '送出修正' }))

  expect(onTurn).toHaveBeenCalledWith({ answer: '清華大學', revise_field: 'home_institution' })
})
