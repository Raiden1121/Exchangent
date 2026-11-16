// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { DocumentReview } from '../src/components/DocumentReview'

type Candidate = {
  id: string
  name: string
  document_id: string
  source_page: number | null
  country: string
  program: string
  quota: string
  language_text: string
  notes_text: string
  raw_cells: Record<string, string>
  source_cells: Array<Record<string, unknown>>
  review_issues: string[]
  source_filename: string
  home_reviewed: boolean
  host_verified: boolean
  official_url: string | null
  requirements: unknown[]
}

function candidate(id: string, overrides: Partial<Candidate> = {}): Candidate {
  return {
    id,
    name: '北方大學',
    document_id: 'doc-1',
    source_page: 2,
    country: '日本',
    program: '交換計畫',
    quota: '2 名',
    language_text: 'IELTS 6.0',
    notes_text: '',
    raw_cells: { 學校: '北方大學', 計畫: '交換計畫', 名額: '2 名' },
    source_cells: [],
    review_issues: [],
    source_filename: 'partners.pdf',
    home_reviewed: false,
    host_verified: false,
    official_url: null,
    requirements: [],
    ...overrides,
  }
}

function documentResponse(candidates: Candidate[], overrides: Record<string, unknown> = {}) {
  return {
    document_id: 'doc-1',
    filename: 'partners.pdf',
    page_count: 4,
    status: 'review_required',
    candidates,
    review_issues: [],
    home_requirements: [],
    rule_drafting_status: 'disabled',
    review_revision: 0,
    ...overrides,
  }
}

function stubFetch(...bodies: unknown[]) {
  const queuedBodies = [...bodies]
  const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => {
    const body = queuedBodies.shift()
    return Promise.resolve(new Response(JSON.stringify(body), {
      status: 201,
      headers: { 'Content-Type': 'application/json' },
    }))
  })
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve(new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } }))
    }
    return fetchMock(input, init)
  })
  return fetchMock
}

function pdfFile(name = 'partners.pdf') {
  return new File(['%PDF-fixture'], name, { type: 'application/pdf' })
}

it('restores saved candidate rows from the session document list', async () => {
  const row = candidate('restored-row', { home_reviewed: true })
  const fetchMock = vi.fn().mockResolvedValueOnce(
    new Response(JSON.stringify([documentResponse([row], { status: 'reviewed' })]), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
  vi.stubGlobal('fetch', fetchMock)
  const onReviewedCandidatesChange = vi.fn()
  render(<DocumentReview sessionId="session-1" onReviewedCandidatesChange={onReviewedCandidatesChange} />)

  expect(await screen.findByRole('heading', { name: 'partners.pdf' })).toBeTruthy()
  await waitFor(() => expect(onReviewedCandidatesChange).toHaveBeenLastCalledWith([
    { id: 'restored-row', document_id: 'doc-1', name: '北方大學', country: '日本', program: '交換計畫' },
  ]))
  expect(String(fetchMock.mock.calls[0][0])).toContain('/sessions/session-1/documents')
})

it('uses one document workspace across separate upload and school review steps', async () => {
  const row = candidate('row-1', { home_reviewed: true })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
    new Response(JSON.stringify([documentResponse([row], { status: 'reviewed', review_revision: 2 })]), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }),
  ))
  const onDocumentsChange = vi.fn()
  const view = render(
    <DocumentReview sessionId="session-1" mode="upload" onDocumentsChange={onDocumentsChange} />,
  )

  expect(await screen.findByRole('heading', { name: '上傳交換校清單' })).toBeTruthy()
  expect(screen.getByLabelText('上傳學校清單 PDF')).toBeTruthy()
  expect(screen.queryByRole('group', { name: '候選學校 row-1' })).toBeNull()
  await waitFor(() => expect(onDocumentsChange).toHaveBeenLastCalledWith(
    [{ id: 'doc-1', filename: 'partners.pdf', status: 'reviewed', reviewRevision: 2, confirmedCount: 1, candidateCount: 1, saved: true }],
    true,
  ))

  view.rerender(<DocumentReview sessionId="session-1" mode="review" onDocumentsChange={onDocumentsChange} />)
  expect(screen.getByRole('group', { name: '候選學校 row-1' })).toBeTruthy()
  expect(screen.queryByLabelText('上傳學校清單 PDF')).toBeNull()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('rejects a PDF over 10 MiB before sending it to the API', async () => {
  const fetchMock = stubFetch()
  render(<DocumentReview sessionId="session-1" />)

  const oversized = new File(
    [new Uint8Array(10 * 1024 * 1024 + 1)],
    'large.pdf',
    { type: 'application/pdf' },
  )
  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), oversized)
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect((await screen.findByRole('alert')).textContent).toContain('10 MiB')
  expect(fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(0)
})

it('rejects a non-PDF file before sending it to the API', async () => {
  const fetchMock = stubFetch()
  const user = userEvent.setup({ applyAccept: false })
  render(<DocumentReview sessionId="session-1" />)

  await user.upload(
    screen.getByLabelText('上傳學校清單 PDF'),
    new File(['not a pdf'], 'partners.txt', { type: 'text/plain' }),
  )
  await user.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect((await screen.findByRole('alert')).textContent).toContain('PDF 格式')
  expect(fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(0)
})

it('limits a session to five uploaded PDFs in the review screen', async () => {
  const responses = Array.from({ length: 5 }, (_, index) =>
    documentResponse([], {
      document_id: `doc-${index + 1}`,
      filename: `partners-${index + 1}.pdf`,
    }),
  )
  const fetchMock = stubFetch(...responses)
  render(<DocumentReview sessionId="session-1" />)

  for (let index = 1; index <= 5; index += 1) {
    await userEvent.upload(
      screen.getByLabelText('上傳學校清單 PDF'),
      pdfFile(`partners-${index}.pdf`),
    )
    await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))
    expect(await screen.findByRole('heading', { name: `partners-${index}.pdf` })).toBeTruthy()
  }
  await userEvent.upload(
    screen.getByLabelText('上傳學校清單 PDF'),
    pdfFile('partners-6.pdf'),
  )
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect((await screen.findByRole('alert')).textContent).toContain('最多上傳 5 份')
  expect(fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(5)
})

it('shows a typed upload limit error returned by the API', async () => {
  const fetchMock = vi.fn((_input: RequestInfo | URL, _init?: RequestInit) => {
    return Promise.resolve(new Response('private server detail', { status: 413 }))
  })
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    if (!init?.method && String(input).endsWith('/documents')) {
      return Promise.resolve(new Response('[]', { status: 200, headers: { 'Content-Type': 'application/json' } }))
    }
    return fetchMock(input, init)
  })
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect((await screen.findByRole('alert')).textContent).toContain('50 頁')
  expect(document.body.textContent).not.toContain('private server detail')
})

it('shows ambiguous extracted cells and keeps them unconfirmed until the applicant confirms the row', async () => {
  const row = candidate('row-1', {
    name: '',
    source_page: null,
    review_issues: ['學校名稱無法從合併儲存格判定'],
  })
  const fetchMock = stubFetch(documentResponse([row]))
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect(await screen.findByText('學校名稱無法從合併儲存格判定')).toBeTruthy()
  const rowReview = screen.getByRole('group', { name: '候選學校 row-1' })
  expect(
    (within(rowReview).getByLabelText('確認此校列 row-1') as HTMLInputElement)
      .checked,
  ).toBe(false)
  expect(rowReview.textContent).toContain('partners.pdf')
  expect(rowReview.textContent).toContain('來源頁碼尚未確認')
})

it('preserves distinct programs and flags exact duplicate school/program rows for review', async () => {
  const rows = [
    candidate('row-1', { name: '北方大學', program: '交換計畫' }),
    candidate('row-2', { name: '北方大學', program: '雙聯學位', quota: '1 名' }),
    candidate('row-3', { name: '北方大學', program: '交換計畫' }),
  ]
  stubFetch(documentResponse(rows))
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  expect(await screen.findByLabelText('學校名稱 (row-1)')).toBeTruthy()
  expect(screen.getByLabelText('學校名稱 (row-2)')).toBeTruthy()
  expect(screen.getByLabelText('學校名稱 (row-3)')).toBeTruthy()
  expect(
    screen.getAllByText('疑似重複：學校與計畫名稱相同，請對照原始 PDF。'),
  ).toHaveLength(2)
})

it('links each extracted row to its source PDF page and embeds the original PDF', async () => {
  stubFetch(documentResponse([candidate('row-1', { source_page: 3 })]))
  render(<DocumentReview sessionId="session/one" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))

  const pageLink = await screen.findByRole('link', { name: 'partners.pdf，第 3 頁' })
  expect(pageLink.getAttribute('href')).toContain(
    '/sessions/session%2Fone/documents/doc-1/file#page=3',
  )
  expect(screen.getByTitle('原始 PDF：partners.pdf').getAttribute('src')).toContain(
    '/sessions/session%2Fone/documents/doc-1/file',
  )
})

it('sends corrected values with true only for rows the applicant explicitly confirmed', async () => {
  const original = candidate('row-1')
  const unconfirmed = candidate('row-2', { name: '南方大學' })
  const uploaded = documentResponse([original, unconfirmed])
  const reviewed = documentResponse(
    [
      {
        ...original,
        name: '更正後北方大學',
        home_reviewed: true,
      },
      unconfirmed,
    ],
    { status: 'reviewed', review_revision: 1 },
  )
  const fetchMock = stubFetch(uploaded, reviewed)
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))
  await userEvent.clear(screen.getByLabelText('學校名稱 (row-1)'))
  await userEvent.type(screen.getByLabelText('學校名稱 (row-1)'), '更正後北方大學')
  await userEvent.click(screen.getByLabelText('確認此校列 row-1'))
  await userEvent.click(screen.getByRole('button', { name: '儲存核對結果' }))

  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
  const reviewCall = fetchMock.mock.calls[1]
  expect(String(reviewCall[0])).toContain(
    '/sessions/session-1/documents/doc-1/review',
  )
  const request = JSON.parse(String((reviewCall[1] as RequestInit).body))
  expect(request.candidates).toEqual([
    expect.objectContaining({
      id: 'row-1',
      name: '更正後北方大學',
      confirmed: true,
    }),
    expect.objectContaining({ id: 'row-2', confirmed: false }),
  ])
  expect(await screen.findByText('核對結果已儲存。')).toBeTruthy()
})

it('clears an earlier confirmation when the applicant edits a saved row', async () => {
  const row = candidate('row-1', { home_reviewed: true })
  stubFetch(documentResponse([row], { status: 'reviewed', review_revision: 1 }))
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))
  const confirmation = await screen.findByLabelText('確認此校列 row-1')
  expect((confirmation as HTMLInputElement).checked).toBe(true)

  await userEvent.type(screen.getByLabelText('計畫／科系 (row-1)'), ' 修訂')

  expect((confirmation as HTMLInputElement).checked).toBe(false)
  expect(screen.getByText(/核對內容有未儲存修改/)).toBeTruthy()
})

it('lets the applicant remove an extracted row before saving the reviewed list', async () => {
  const rows = [candidate('row-1'), candidate('row-2', { name: '南方大學' })]
  const fetchMock = stubFetch(documentResponse(rows), documentResponse([rows[1]]))
  render(<DocumentReview sessionId="session-1" />)

  await userEvent.upload(screen.getByLabelText('上傳學校清單 PDF'), pdfFile())
  await userEvent.click(screen.getByRole('button', { name: '上傳 PDF' }))
  await userEvent.click(screen.getByRole('button', { name: '移除 row-1' }))
  await userEvent.click(screen.getByRole('button', { name: '儲存核對結果' }))

  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
  const request = JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))
  expect(request.candidates.map((item: { id: string }) => item.id)).toEqual(['row-2'])
})
