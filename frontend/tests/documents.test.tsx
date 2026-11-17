// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { DocumentReview } from '../src/components/DocumentReview'

type Candidate = {
  id: string; name: string; document_id: string; source_page: number | null
  country: string; program: string; quota: string; language_text: string
  notes_text: string; raw_cells: Record<string, string>; source_cells: unknown[]
  review_issues: string[]; source_filename: string; home_reviewed: boolean
  host_verified: boolean; official_url: string | null; material_url: string | null; requirements: unknown[]
}

function candidate(id: string, overrides: Partial<Candidate> = {}): Candidate {
  return {
    id, name: '北方大學', document_id: 'doc-1', source_page: 2, country: '日本',
    program: '交換計畫', quota: '2 名', language_text: 'IELTS 6.0', notes_text: '',
    raw_cells: { 學校: '北方大學' }, source_cells: [], review_issues: [],
    source_filename: 'partners.pdf', home_reviewed: false, host_verified: false,
    official_url: null, material_url: null, requirements: [], ...overrides,
  }
}

function documentResponse(rows: Candidate[], overrides: Record<string, unknown> = {}) {
  return {
    document_id: 'doc-1', filename: 'partners.pdf', page_count: 4,
    status: 'review_required', candidates: rows, review_issues: [],
    home_requirements: [], rule_drafting_status: 'reviewed', review_revision: 0,
    ...overrides,
  }
}

function stubFetch(initialDocuments: unknown[] = [], writes: unknown[] = []) {
  const queued = [...writes]
  const requests = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve(new Response(JSON.stringify(initialDocuments), { status: 200 }))
    }
    return Promise.resolve(new Response(JSON.stringify(queued.shift() ?? {}), { status: 200 }))
  })
  vi.stubGlobal('fetch', requests)
  return requests
}

function pdfFile(name = 'partners.pdf') {
  return new File(['%PDF-fixture'], name, { type: 'application/pdf' })
}

async function upload(file = pdfFile()) {
  await userEvent.upload(screen.getByLabelText('加入交換文件 PDF'), file)
  await userEvent.click(screen.getByRole('button', { name: '開始分析' }))
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('restores saved candidate rows from the session document list', async () => {
  const row = candidate('restored-row', { home_reviewed: true })
  const requests = stubFetch([documentResponse([row], { status: 'reviewed' })])
  const onReviewedCandidatesChange = vi.fn()
  render(<DocumentReview sessionId="session-1" mode="review" onReviewedCandidatesChange={onReviewedCandidatesChange} />)
  expect(await screen.findByRole('checkbox', { name: '選擇 北方大學，交換計畫' })).toHaveProperty('checked', true)
  await waitFor(() => expect(onReviewedCandidatesChange).toHaveBeenLastCalledWith([
    { id: 'restored-row', document_id: 'doc-1', name: '北方大學', country: '日本', program: '交換計畫' },
  ]))
  expect(String(requests.mock.calls[0][0])).toContain('/sessions/session-1/documents')
})

it('shows mixed PDF roles and keeps notice tables out of school selection', async () => {
  stubFetch([
    documentResponse([], {
      document_id: 'notice', filename: '116exchangenotice.pdf', document_type: 'home_rules',
      classification_reason: '辨識為簡章', candidate_count: 0, home_notice_state: 'uploaded_insufficient',
      home_requirements: [{ evidence: { page: 6, excerpt: '申請資格' }, home_rule_classification: 'unresolved' }],
    }),
    documentResponse([candidate('copernicus')], {
      document_id: 'catalog', filename: '116exchangeschoollist-1022.pdf', document_type: 'school_catalog',
      candidate_count: 1, classification_reason: '辨識到學校表格',
    }),
  ])
  render(<DocumentReview sessionId="session-1" mode="all" />)
  expect(await screen.findByText('116exchangenotice.pdf')).toBeTruthy()
  expect(screen.getByRole('combobox', { name: '116exchangenotice.pdf 文件用途' })).toHaveProperty('value', 'home_rules')
  expect(screen.getByText(/已上傳，資格條款待核對/)).toBeTruthy()
  expect(screen.getByRole('checkbox', { name: '選擇 北方大學，交換計畫' })).toBeTruthy()
  expect(screen.queryByText('未辨識學校名稱')).toBeNull()
})

it('restores a school material link after reloading the document list', async () => {
  stubFetch([
    documentResponse([candidate('copernicus', { home_reviewed: true })], { status: 'reviewed' }),
    documentResponse([], {
      document_id: 'factsheet', filename: 'factsheet.pdf', document_type: 'school_material',
      school_links: [{ school_id: 'copernicus', first_page: 1, last_page: 4 }],
    }),
  ])
  render(<DocumentReview sessionId="session-1" mode="upload" />)
  expect(await screen.findByRole('combobox', { name: 'factsheet.pdf 對應學校' })).toHaveProperty('value', 'copernicus')
})

it('keeps repeated Drive material links out of the school selection table', async () => {
  const driveUrl = 'https://drive.google.com/drive/folders/school-materials'
  const row = candidate('drive-row', { material_url: driveUrl, home_reviewed: true })
  stubFetch([documentResponse([row], { status: 'reviewed' })])
  render(<DocumentReview sessionId="session-1" mode="review" />)

  expect(await screen.findByText('北方大學')).toBeTruthy()
  expect(screen.queryByRole('link', { name: '校方提供資料' })).toBeNull()
})

it('uses one document workspace across upload and school selection views', async () => {
  stubFetch([documentResponse([candidate('row-1', { home_reviewed: true })], { status: 'reviewed', review_revision: 2 })])
  const onDocumentsChange = vi.fn()
  const view = render(<DocumentReview sessionId="session-1" mode="upload" onDocumentsChange={onDocumentsChange} />)
  expect(await screen.findByRole('heading', { name: '上傳交換文件' })).toBeTruthy()
  expect(screen.getByLabelText('加入交換文件 PDF')).toBeTruthy()
  expect(screen.queryByRole('checkbox', { name: '選擇 北方大學，交換計畫' })).toBeNull()
  await waitFor(() => expect(onDocumentsChange).toHaveBeenLastCalledWith(
    [{ id: 'doc-1', filename: 'partners.pdf', status: 'reviewed', reviewRevision: 2,
      confirmedCount: 1, candidateCount: 1, saved: true }], true,
  ))
  view.rerender(<DocumentReview sessionId="session-1" mode="review" onDocumentsChange={onDocumentsChange} />)
  expect(screen.getByRole('checkbox', { name: '選擇 北方大學，交換計畫' })).toBeTruthy()
  expect(screen.queryByLabelText('加入交換文件 PDF')).toBeNull()
})

it('rejects an oversized PDF before any upload request', async () => {
  const requests = stubFetch()
  render(<DocumentReview sessionId="session-1" mode="upload" />)
  await userEvent.upload(await screen.findByLabelText('加入交換文件 PDF'),
    new File([new Uint8Array(10 * 1024 * 1024 + 1)], 'large.pdf', { type: 'application/pdf' }))
  expect((await screen.findByRole('alert')).textContent).toContain('10 MiB')
  expect(requests.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(0)
})

it('rejects a non-PDF file before any upload request', async () => {
  const requests = stubFetch()
  const user = userEvent.setup({ applyAccept: false })
  render(<DocumentReview sessionId="session-1" mode="upload" />)
  await user.upload(await screen.findByLabelText('加入交換文件 PDF'),
    new File(['text'], 'partners.txt', { type: 'text/plain' }))
  expect((await screen.findByRole('alert')).textContent).toContain('不是 PDF')
  expect(requests.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(0)
})

it('stops the queue at five uploaded PDFs', async () => {
  const writes = Array.from({ length: 5 }, (_, index) => documentResponse([], {
    document_id: `doc-${index + 1}`, filename: `partners-${index + 1}.pdf`,
  }))
  const requests = stubFetch([], writes)
  render(<DocumentReview sessionId="session-1" mode="upload" />)
  await screen.findByLabelText('加入交換文件 PDF')
  for (let index = 1; index <= 5; index += 1) {
    await upload(pdfFile(`partners-${index}.pdf`))
    expect(await screen.findByText(`partners-${index}.pdf`, { selector: '.uploaded-document strong' })).toBeTruthy()
  }
  await userEvent.upload(screen.getByLabelText('加入交換文件 PDF'), pdfFile('partners-6.pdf'))
  expect((await screen.findByRole('alert')).textContent).toContain('最多 5 份 PDF')
  expect(requests.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(5)
})

it('shows an upload limit error without exposing the server response', async () => {
  const requests = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) return Promise.resolve(new Response('[]', { status: 200 }))
    return Promise.resolve(new Response('private server detail', { status: 413 }))
  })
  vi.stubGlobal('fetch', requests)
  render(<DocumentReview sessionId="session-1" mode="upload" />)
  await screen.findByLabelText('加入交換文件 PDF')
  await upload()
  expect((await screen.findAllByText(/50 頁/)).length).toBeGreaterThan(1)
  expect(document.body.textContent).not.toContain('private server detail')
})

it('does not render a blank school name as a selectable row', async () => {
  stubFetch([documentResponse([candidate('row-1', {
    name: '', source_page: null, review_issues: ['學校名稱無法判定'],
  })])])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  expect(await screen.findByText('目前沒有可選擇的學校。請回到上傳步驟，確認 PDF 已解析完成。')).toBeTruthy()
  expect(screen.queryByText('未辨識學校名稱')).toBeNull()
})

it('keeps distinct programs and flags exact duplicate school/program rows', async () => {
  stubFetch([documentResponse([
    candidate('row-1'), candidate('row-2', { program: '雙聯學位' }), candidate('row-3'),
  ])])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  await screen.findByRole('table', { name: '交換學校清單，勾選要研究的學校' })
  expect(screen.getAllByText('疑似重複列')).toHaveLength(2)
  expect(screen.getByRole('checkbox', { name: '選擇 北方大學，雙聯學位' })).toBeTruthy()
})

it('filters schools without changing the saved candidate pool', async () => {
  stubFetch([documentResponse([
    candidate('north'), candidate('south', { name: '南方大學', country: '德國' }),
  ])])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  const table = await screen.findByRole('table', { name: '交換學校清單，勾選要研究的學校' })
  await userEvent.type(screen.getByRole('searchbox', { name: '搜尋學校或計畫' }), '南方')
  expect(within(table).getByText('南方大學')).toBeTruthy()
  expect(within(table).queryByText('北方大學')).toBeNull()
  await userEvent.clear(screen.getByRole('searchbox', { name: '搜尋學校或計畫' }))
  expect(within(table).getByText('北方大學')).toBeTruthy()
})

it('saves true only for schools selected by the applicant', async () => {
  const rows = [candidate('north'), candidate('south', { name: '南方大學' })]
  const reviewed = documentResponse([{ ...rows[0], home_reviewed: true }, rows[1]], {
    status: 'reviewed', review_revision: 1,
  })
  const requests = stubFetch([documentResponse(rows)], [reviewed])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  await userEvent.click(await screen.findByRole('checkbox', { name: '選擇 北方大學，交換計畫' }))
  await userEvent.click(screen.getByRole('button', { name: '儲存所選學校' }))
  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith('/documents/doc-1/review'))).toBe(true))
  const saveCall = requests.mock.calls.find(([url]) => String(url).endsWith('/documents/doc-1/review'))!
  const body = JSON.parse(String((saveCall[1] as RequestInit).body))
  expect(body.candidates.map((row: { id: string; confirmed: boolean }) => [row.id, row.confirmed]))
    .toEqual([['north', true], ['south', false]])
  expect(await screen.findByText('partners.pdf：選擇已儲存。')).toBeTruthy()
})

it('does not make applicants classify extracted home rules one by one', async () => {
  const rule = {
    side: 'home', field: 'unparsed', operator: 'unparsed', value: '需取得導師同意',
    evidence: { kind: 'home_pdf', title: 'home rules.pdf', page: 2, excerpt: '需取得導師同意' },
    mandatory: true, home_rule_classification: 'unresolved', home_rule_classification_confirmed: false,
  }
  const initial = documentResponse([candidate('row-1')], { home_requirements: [rule] })
  const saved = documentResponse([candidate('row-1')], {
    status: 'reviewed', review_revision: 1, home_requirements: [rule],
  })
  const requests = stubFetch([initial], [saved])
  render(<DocumentReview sessionId="session-1" mode="all" />)

  await screen.findByText('選擇有興趣的交換學校')
  expect(screen.queryByText('本校規則分類核對')).toBeNull()
  expect(screen.queryByLabelText('需取得導師同意 的規則類型')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: '儲存所選學校' }))

  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith('/documents/doc-1/review'))).toBe(true))
  const saveCall = requests.mock.calls.find(([url]) => String(url).endsWith('/documents/doc-1/review'))!
  const body = JSON.parse(String((saveCall[1] as RequestInit).body))
  expect(body.home_requirements[0].home_rule_classification).toBe('unresolved')
  expect(body.home_requirements[0].home_rule_classification_confirmed).toBe(false)
})

it('requires resaving when a saved school selection changes', async () => {
  const original = candidate('north', { home_reviewed: true })
  const requests = stubFetch([documentResponse([original], { status: 'reviewed', review_revision: 1 })],
    [documentResponse([{ ...original, home_reviewed: false }], { status: 'reviewed', review_revision: 2 })])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  const checkbox = await screen.findByRole('checkbox', { name: '選擇 北方大學，交換計畫' })
  expect(checkbox).toHaveProperty('checked', true)
  await userEvent.click(checkbox)
  expect(screen.getByRole('button', { name: '儲存所選學校' })).toHaveProperty('disabled', false)
  await userEvent.click(screen.getByRole('button', { name: '儲存所選學校' }))
  await waitFor(() => expect(requests.mock.calls.some(([url]) => String(url).endsWith('/documents/doc-1/review'))).toBe(true))
  const saveCall = requests.mock.calls.find(([url]) => String(url).endsWith('/documents/doc-1/review'))!
  expect(JSON.parse(String((saveCall[1] as RequestInit).body)).candidates[0].confirmed).toBe(false)
})

it('can select all eligible schools in a region', async () => {
  stubFetch([documentResponse([
    candidate('japan'), candidate('germany', { name: '歐洲大學', country: '德國' }),
  ])])
  render(<DocumentReview sessionId="session-1" mode="review" />)
  await screen.findByRole('checkbox', { name: '選擇 北方大學，交換計畫' })
  await userEvent.click(screen.getByRole('button', { name: /亞洲 1/ }))
  expect(screen.getByRole('checkbox', { name: '選擇 北方大學，交換計畫' })).toHaveProperty('checked', true)
  expect(screen.getByRole('checkbox', { name: '選擇 歐洲大學，交換計畫' })).toHaveProperty('checked', false)
})
