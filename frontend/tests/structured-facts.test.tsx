// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { AdvisorFactsPatchRequest, AdvisorResponse, LanguageTest } from '../src/api/client'
import { AdvisorFactsForm } from '../src/components/AdvisorFactsForm'
import { AdvisorInterview } from '../src/components/AdvisorInterview'

const facts = {
  home_institution: '', degree: '', year: null, departure_year: null, major: '',
  grade: null, grade_scale: '', language_tests: [], language_levels: [],
  nationality: '', term: '',
}

afterEach(cleanup)

function state(overrides: Partial<AdvisorResponse> = {}): AdvisorResponse {
  return {
    intake_mode: 'structured_preferences', phase: 'intake', question: '選校時在意什麼？',
    question_field: 'preferences', pending_prompts: [], deferred_prompts: [],
    draft: { facts, preference_draft: { source_texts: [], redacted_texts: [], factors: [], entities: [], unresolved: [] } },
    history: [], unresolved: [], turn_count: 0, summary_revision: 0,
    confirmed_at: null, confirmed_facts: null, confirmed_preferences: null,
    research_status: 'not_started', agent_status: 'available', service_error: null,
    ...overrides,
  }
}

describe('structured Step 3', () => {
  it('keeps an unclear preference visible while the agent asks for clarification', () => {
    const current = state({ draft: { facts, preference_draft: {
      source_texts: [], redacted_texts: ['排名可以好一點'], factors: [], entities: [],
      unresolved: ['排名可以好一點'],
    } } })
    render(<AdvisorInterview state={current} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} />)
    expect(screen.getByText(/待釐清的偏好：排名可以好一點/)).toBeTruthy()
  })
  it('saves multiple tests and leaves an empty GPA unknown', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.type(screen.getByRole('textbox', { name: '主修科系' }), '資管系')
    await user.type(screen.getByRole('spinbutton', { name: '預計出發西元年份' }), '2027')
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'IELTS')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 總分' }), '7')
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 2 考試名稱' }), 'TOEFL iBT')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 2 分制' }), '0-120')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 2 總分' }), '100')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({
      expected_revision: 0, expected_turn_count: 0,
      changes: expect.objectContaining({ major: '資管系', departure_year: 2027,
        language_tests: [
          expect.objectContaining({ exam: 'IELTS', score: 7 }),
          expect.objectContaining({ exam: 'TOEFL iBT', score: 100 }),
        ],
      }),
    }))
    expect(onSave.mock.calls[0]?.[0].changes.grade).toBeUndefined()
  })

  it('shows row errors instead of sending partial tests or unpaired GPA', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.type(screen.getByRole('spinbutton', { name: 'GPA' }), '3.8')
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'IELTS')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(screen.getByText('GPA 與滿分制必須一起填寫或一起清除。')).toBeTruthy()
    expect(screen.getByText('請填寫考試名稱與總分，或移除此筆檢定。')).toBeTruthy()
    expect(onSave).not.toHaveBeenCalled()
  })

  it('chooses degree and GPA scale and previews an unsaved TOEIC reference', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    const onPreview = vi.fn(async () => ({
      status: 'mapped' as const, language: 'English', level: 'B2', basis: 'total_estimate',
      source_url: 'https://www.ets.org/toeic', source_version: 'ETS 2025',
      estimated: true, reason: null, section_levels: {},
    }))
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onPreview={onPreview} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: '學位類別' }), '學士')
    await user.type(screen.getByRole('spinbutton', { name: 'GPA' }), '3.8')
    await user.selectOptions(screen.getByRole('combobox', { name: 'GPA 滿分制' }), '4.3')
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEIC')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 總分' }), '855')
    await waitFor(() => expect(screen.getByText(/CEFR 參考級別：B2/)).toBeTruthy())
    expect(screen.getByRole('link', { name: '查看對照來源' }).getAttribute('href')).toBe('https://www.ets.org/toeic')
    expect(onSave).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      degree: '學士', grade: 3.8, grade_scale: '4.3',
      language_tests: [expect.objectContaining({ exam: 'TOEIC', score: 855 })],
    }) }))
  })

  it('does not request a language preview for incomplete or invalid TOEIC scores', async () => {
    const onPreview = vi.fn(async (_test: LanguageTest) => ({
      status: 'mapped' as const, language: 'English', level: 'B2', basis: 'total_estimate',
      source_url: 'https://www.ets.org/toeic', source_version: 'ETS 2025',
      estimated: true, reason: null, section_levels: {},
    }))
    render(<AdvisorFactsForm state={state()} busy={false} onSave={vi.fn(async () => true)} onPreview={onPreview} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEIC')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 總分' }), '855')

    await waitFor(() => expect(onPreview).toHaveBeenCalledWith(expect.objectContaining({ exam: 'TOEIC', score: 855 })))
    expect(onPreview.mock.calls.map(([test]) => test.score)).toEqual([855])
  })

  it('offers the new TOEFL scale and report total as separate fields', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEFL iBT')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 分制' }), '1-6')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 總分' }), '4.5')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 成績單可比舊制總分' }), '90')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      language_tests: [expect.objectContaining({ score: 4.5, score_scale: '1-6', reported_legacy_total: 90 })],
    }) }))
  })

  it('keeps decimal IELTS section input while typing and saves the exact band', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'IELTS')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 總分' }), '7')
    await user.click(screen.getByText('各科分數（選填）'))
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 Reading' }), '6.5')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      language_tests: [expect.objectContaining({ sections: { Reading: 6.5 } })],
    }) }))
  })

  it('blocks a known exam score outside its published range before saving', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEIC')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 總分' }), '1000')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(screen.getByRole('alert').textContent).toContain('檢定 1 總分')
    expect(onSave).not.toHaveBeenCalled()
  })

  it('shows a saved 多益 alias as TOEIC and keeps its original score editable', async () => {
    const prior = state({ draft: { ...state().draft, facts: {
      ...facts, language_tests: [{ exam: '多益', score: 855, sections: {}, taken_at: null }],
    } } })
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={prior} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    expect((screen.getByRole('combobox', { name: '檢定 1 考試名稱' }) as HTMLSelectElement).value).toBe('TOEIC')
    const total = screen.getByRole('spinbutton', { name: '檢定 1 總分' })
    await user.clear(total)
    await user.type(total, '900')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      language_tests: [expect.objectContaining({ exam: '多益', score: 900 })],
    }) }))
  })

  it('keeps an old unsupported GPA scale visible until it is cleared or changed', async () => {
    const prior = state({ draft: { ...state().draft, facts: { ...facts, grade: 85, grade_scale: '100' } } })
    render(<AdvisorFactsForm state={prior} busy={false} onSave={vi.fn(async () => true)} onDirtyChange={vi.fn()} />)
    const scale = screen.getByRole('combobox', { name: 'GPA 滿分制' }) as HTMLSelectElement
    expect(scale.value).toBe('100')
    expect(screen.getByRole('option', { name: '目前資料：100' })).toBeTruthy()
  })

  it('keeps an unchanged legacy iBT score when another test is removed', async () => {
    const prior = state({ draft: { ...state().draft, facts: { ...facts, language_tests: [
      { exam: 'TOEFL iBT', score: 90, sections: { Reading: 22 }, taken_at: null, score_scale: null },
      { exam: 'IELTS', score: 7, sections: {}, taken_at: null },
    ] } } })
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={prior} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    await userEvent.setup().click(screen.getByRole('button', { name: '移除檢定 2' }))
    await userEvent.setup().click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      language_tests: [expect.objectContaining({ exam: 'TOEFL iBT', score: 90, sections: { Reading: 22 }, score_scale: null })],
    }) }))
  })

  it('keeps a legacy iBT score and sections when its matching scale is confirmed', async () => {
    const prior = state({ draft: { ...state().draft, facts: { ...facts, language_tests: [
      { exam: 'TOEFL iBT', score: 90, sections: { Reading: 22 }, taken_at: null, score_scale: null },
    ] } } })
    render(<AdvisorFactsForm state={prior} busy={false} onSave={vi.fn(async () => true)} onDirtyChange={vi.fn()} />)
    await userEvent.setup().selectOptions(screen.getByRole('combobox', { name: '檢定 1 分制' }), '0-120')
    expect((screen.getByRole('spinbutton', { name: '檢定 1 總分' }) as HTMLInputElement).value).toBe('90')
    await userEvent.setup().click(screen.getByText('各科分數（選填）'))
    expect((screen.getByRole('spinbutton', { name: '檢定 1 Reading' }) as HTMLInputElement).value).toBe('22')
  })

  it('hides an outdated score preview while a changed score is still being checked', async () => {
    const prior = state({ draft: { ...state().draft, facts: { ...facts, language_tests: [
      { exam: 'TOEIC', score: 855, sections: {}, taken_at: null },
    ] } } })
    const onPreview = vi.fn(async (test: { score?: number | null }) => test.score === 855 ? {
      status: 'mapped' as const, language: 'English', level: 'B2', basis: 'total_estimate',
      source_url: null, source_version: null, estimated: true, reason: null, section_levels: {},
    } : new Promise<null>(() => {}))
    render(<AdvisorFactsForm state={prior} busy={false} onSave={vi.fn(async () => true)} onPreview={onPreview} onDirtyChange={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/CEFR 參考級別：B2/)).toBeTruthy())
    fireEvent.change(screen.getByRole('spinbutton', { name: '檢定 1 總分' }), { target: { value: '900' } })
    expect(screen.queryByText(/CEFR 參考級別：B2/)).toBeNull()
  })

  it('keeps each score preview with its row after removing the preceding test', async () => {
    const prior = state({ draft: { ...state().draft, facts: { ...facts, language_tests: [
      { exam: 'TOEIC', score: 855, sections: {}, taken_at: null },
      { exam: 'TOEIC', score: 650, sections: {}, taken_at: null },
    ] } } })
    const onPreview = vi.fn(async (test: { score?: number | null }) => ({
      status: 'mapped' as const, language: 'English', level: test.score === 855 ? 'B2' : 'B1', basis: 'total_estimate',
      source_url: null, source_version: null, estimated: true, reason: null, section_levels: {},
    }))
    render(<AdvisorFactsForm state={prior} busy={false} onSave={vi.fn(async () => true)} onPreview={onPreview} onDirtyChange={vi.fn()} />)
    await waitFor(() => expect(screen.getByText(/CEFR 參考級別：B1/)).toBeTruthy())
    await userEvent.setup().click(screen.getByRole('button', { name: '移除檢定 1' }))
    expect(screen.queryByText(/CEFR 參考級別：B2/)).toBeNull()
    expect(screen.getByText(/CEFR 參考級別：B1/)).toBeTruthy()
  })

  it('flags an iBT comparable total that conflicts with the entered new band', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEFL iBT')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 分制' }), '1-6')
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 總分' }), '4.5')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 成績單可比舊制總分' }), '120')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(screen.getByRole('alert').textContent).toContain('與新版分數不相容')
    expect(onSave).not.toHaveBeenCalled()
  })

  it('saves TOEIC listening and reading fields with their total', async () => {
    const onSave = vi.fn(async (_request: AdvisorFactsPatchRequest) => true)
    render(<AdvisorFactsForm state={state()} busy={false} onSave={onSave} onDirtyChange={vi.fn()} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '新增語言檢定' }))
    await user.selectOptions(screen.getByRole('combobox', { name: '檢定 1 考試名稱' }), 'TOEIC')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 總分' }), '855')
    await user.click(screen.getByText('各科分數（選填）'))
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 Listening' }), '490')
    await user.type(screen.getByRole('spinbutton', { name: '檢定 1 Reading' }), '365')
    await user.click(screen.getByRole('button', { name: '儲存申請資料' }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ changes: expect.objectContaining({
      language_tests: [expect.objectContaining({ sections: { Listening: 490, Reading: 365 } })],
    }) }))
  })

  it('keeps independent language level evidence in a collapsed optional section', () => {
    render(<AdvisorFactsForm state={state()} busy={false} onSave={vi.fn(async () => true)} onDirtyChange={vi.fn()} />)
    const summary = screen.getByText('其他獨立語言級別證明（選填）')
    expect(summary.closest('details')?.open).toBe(false)
  })

  it('confirms with turn count and blocks while the form is dirty', async () => {
    const onConfirm = vi.fn(async () => true)
    const user = userEvent.setup()
    const current = state({ turn_count: 2, summary_revision: 3, draft: { ...state().draft,
      facts: { ...facts, language_tests: [{ exam: 'TOEIC', score: 855, sections: {}, taken_at: null }] },
    } })
    const { rerender } = render(<AdvisorInterview state={current} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} onConfirm={onConfirm} factsDirty />)
    await user.click(screen.getByRole('button', { name: '確認目前資料，前往 Step 4' }))
    expect(onConfirm).not.toHaveBeenCalled()
    expect(screen.getByText('申請事實尚未儲存，請先儲存或還原。')).toBeTruthy()
    rerender(<AdvisorInterview state={current} loading={false} busy={false} error={null} onTurn={vi.fn(async () => true)} onConfirm={onConfirm} factsDirty={false} />)
    await user.click(screen.getByRole('button', { name: '確認目前資料，前往 Step 4' }))
    expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({ expected_revision: 3, expected_turn_count: 2 }))
  })

  it('requires a saved language exam before confirming Step 3', async () => {
    const onConfirm = vi.fn(async () => true)
    render(<AdvisorInterview state={state()} loading={false} busy={false} error={null}
      onTurn={vi.fn(async () => true)} onConfirm={onConfirm} />)
    await userEvent.click(screen.getByRole('button', { name: '確認目前資料，前往 Step 4' }))
    expect(onConfirm).not.toHaveBeenCalled()
    expect(screen.getByText(/語言檢定為必填/)).toBeTruthy()
  })

  it('lets the applicant revise or remove one preference category', async () => {
    const onTurn = vi.fn(async () => true)
    const onRemove = vi.fn(async () => true)
    const current = state({ draft: { facts, preference_draft: {
      source_texts: [], redacted_texts: [], entities: [], unresolved: [], factors: [
        { key: 'lifestyle', value: '校內住宿', evidence: '校內住宿', negated: false, confidence: 1, confirmed: true },
      ],
    } } })
    render(<AdvisorInterview state={current} loading={false} busy={false} error={null} onTurn={onTurn} onRemovePreference={onRemove} />)
    const user = userEvent.setup()
    const summary = screen.getByRole('group', { name: '已整理的排名偏好' })
    await user.click(within(summary).getByRole('button', { name: '修改生活方式' }))
    await user.type(screen.getByRole('textbox', { name: '修正生活方式' }), '學生社團')
    await user.click(screen.getByRole('button', { name: '送出修正' }))
    expect(onTurn).toHaveBeenCalledWith(expect.objectContaining({ revise_field: 'preferences', revise_preference_key: 'lifestyle', answer: '學生社團' }))
    await user.click(within(summary).getByRole('button', { name: '移除生活方式' }))
    expect(onRemove).toHaveBeenCalledWith('lifestyle')
  })
})
