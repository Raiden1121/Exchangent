import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { ThinkingOrb } from 'thinking-orbs'

import {
  documentFileUrl,
  listDocuments,
  MAX_DOCUMENTS_PER_SESSION,
  MAX_PAGES_PER_SESSION,
  MAX_PDF_SIZE_BYTES,
  reviewDocument,
  uploadDocument,
  type ApiFailure,
  type CandidateReviewEntry,
  type DocumentCandidate,
  type DocumentUploadResponse,
  type ReviewedCandidateSummary,
} from '../api/client'
import type { WorkflowDocument } from '../workflow'

type ReviewCandidate = DocumentCandidate & { confirmed: boolean }
type ReviewDocument = Omit<DocumentUploadResponse, 'candidates'> & {
  candidates: ReviewCandidate[]
  saved: boolean
  saveMessage: string | null
}

const editableFields = [
  ['name', '學校名稱'],
  ['country', '國家／地區'],
  ['program', '計畫／科系'],
  ['quota', '名額'],
  ['language_text', '語言要求'],
  ['notes_text', '其他備註'],
] as const

function toReviewDocument(
  response: DocumentUploadResponse,
  saveMessage: string | null = null,
): ReviewDocument {
  return {
    ...response,
    candidates: response.candidates.map((candidate) => ({
      ...candidate,
      confirmed: candidate.home_reviewed,
    })),
    saved: response.status === 'reviewed',
    saveMessage,
  }
}

function readableDocumentError(error: ApiFailure): string {
  if (error.kind === 'network') {
    return '暫時無法連線到文件服務，請稍後重試。'
  }
  if (error.kind === 'storage') {
    return '瀏覽器工作階段不可用，請重新載入頁面後再試。'
  }
  if (error.kind === 'invalid_response') {
    return '文件服務回傳了無法讀取的資料，請重新載入或稍後再試。'
  }
  if (error.status === 404) {
    return '工作階段或 PDF 已不存在，請重新載入頁面後再上傳。'
  }
  if (error.status === 409) {
    return '文件分析尚未完成，請稍後再儲存核對結果。'
  }
  if (error.status === 413) {
    return `PDF 超過上傳限制：每份最多 10 MiB、每個工作階段最多 ${MAX_DOCUMENTS_PER_SESSION} 份及 ${MAX_PAGES_PER_SESSION} 頁。`
  }
  if (error.status === 422) {
    return 'PDF 格式或核對資料不符合要求，請檢查檔案與列資料後再試。'
  }
  if (error.status === 503) {
    return '文件解析服務尚未完成設定；PDF 已無法取得解析結果，請稍後再試。'
  }
  if (error.status >= 500) {
    return '文件服務目前無法完成操作，請稍後再試。'
  }
  return `文件服務暫時無法完成操作（HTTP ${error.status}）。`
}

function statusLabel(status: string): string {
  switch (status) {
    case 'reviewed':
      return '已儲存核對結果'
    case 'needs_manual_review':
      return '擷取結果需要人工檢查'
    case 'review_required':
      return '請核對擷取的學校列'
    case 'analysis_failed':
      return '解析失敗，請檢查原始 PDF'
    case 'analysis_running':
      return '正在解析 PDF'
    case 'awaiting_analysis':
      return 'PDF 已接收，尚未取得擷取列'
    default:
      return '文件已接收，請檢查原始 PDF'
  }
}

function reviewStatusLabel(document: ReviewDocument): string {
  if (document.saved) {
    return '核對結果已儲存'
  }
  if (document.status === 'reviewed') {
    return '核對內容有未儲存修改'
  }
  return statusLabel(document.status)
}

function rowKeyPart(value: string): string {
  return value.normalize('NFKC').replace(/\s+/g, '').toLocaleLowerCase()
}

function duplicateCandidateIds(candidates: ReviewCandidate[]): Set<string> {
  const idsByKey = new Map<string, string[]>()
  for (const candidate of candidates) {
    const name = rowKeyPart(candidate.name)
    const program = rowKeyPart(candidate.program)
    const quota = rowKeyPart(candidate.quota)
    if (!name || !program) {
      continue
    }
    const key = `${name}\u0000${program}\u0000${quota}`
    idsByKey.set(key, [...(idsByKey.get(key) ?? []), candidate.id])
  }
  return new Set(
    [...idsByKey.values()].filter((ids) => ids.length > 1).flat(),
  )
}

export function DocumentReview({
  sessionId,
  onReviewedCandidatesChange,
  onDocumentsChange,
  mode = 'all',
}: {
  sessionId: string | null
  onReviewedCandidatesChange?: (candidates: ReviewedCandidateSummary[]) => void
  onDocumentsChange?: (documents: WorkflowDocument[], loaded: boolean) => void
  mode?: 'upload' | 'review' | 'all'
}) {
  const [documents, setDocuments] = useState<ReviewDocument[]>([])
  const [selectedFile, setSelectedFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadingDocuments, setLoadingDocuments] = useState(false)
  const [documentsLoaded, setDocumentsLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [mobilePreview, setMobilePreview] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let active = true
    setDocuments([])
    setError(null)
    setDocumentsLoaded(false)
    if (!sessionId) {
      setLoadingDocuments(false)
      return () => {
        active = false
      }
    }
    setLoadingDocuments(true)
    void listDocuments(sessionId).then((result) => {
      if (!active) {
        return
      }
      if (!result.ok) {
        setError(readableDocumentError(result.error))
      } else if (!Array.isArray(result.data)) {
        setError('文件服務回傳了無法讀取的資料，請重新載入或稍後再試。')
      } else {
        setDocuments(result.data.map((document) => toReviewDocument(document)))
      }
      setLoadingDocuments(false)
      setDocumentsLoaded(true)
    })
    return () => {
      active = false
    }
  }, [sessionId])

  useEffect(() => {
    if (!onReviewedCandidatesChange) {
      return
    }
    const reviewed = documents.flatMap((document) =>
      document.saved
        ? document.candidates
            .filter((candidate) => candidate.confirmed)
            .map(({ id, document_id, name, country, program }) => ({
              id,
              document_id,
              name,
              country,
              program,
            }))
        : [],
    )
    onReviewedCandidatesChange(reviewed)
  }, [documents, onReviewedCandidatesChange])

  useEffect(() => {
    onDocumentsChange?.(
      documents.map((document) => ({
        id: document.document_id,
        filename: document.filename,
        status: document.status,
        reviewRevision: document.review_revision,
        confirmedCount: document.candidates.filter((candidate) => candidate.confirmed).length,
        candidateCount: document.candidates.length,
        saved: document.saved,
      })),
      documentsLoaded,
    )
  }, [documents, documentsLoaded, onDocumentsChange])

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    setError(null)
    setSelectedFile(event.currentTarget.files?.[0] ?? null)
  }

  async function uploadSelectedFile() {
    setError(null)
    if (!sessionId) {
      setError('工作階段載入後即可上傳 PDF。')
      return
    }
    if (!selectedFile) {
      setError('請先選擇學校清單 PDF。')
      return
    }
    if (!selectedFile.name.toLocaleLowerCase().endsWith('.pdf')) {
      setError('檔案必須是 PDF 格式。')
      return
    }
    if (selectedFile.size > MAX_PDF_SIZE_BYTES) {
      setError('單一 PDF 不可超過 10 MiB。')
      return
    }
    if (documents.length >= MAX_DOCUMENTS_PER_SESSION) {
      setError('每個工作階段最多上傳 5 份 PDF。')
      return
    }

    setBusy(true)
    const result = await uploadDocument(sessionId, selectedFile)
    setBusy(false)
    if (!result.ok) {
      setError(readableDocumentError(result.error))
      return
    }

    const uploaded = toReviewDocument(result.data)
    setDocuments((current) => {
      const existingIndex = current.findIndex(
        (document) => document.document_id === uploaded.document_id,
      )
      if (existingIndex < 0) {
        return [...current, uploaded]
      }
      return current.map((document, index) =>
        index === existingIndex ? uploaded : document,
      )
    })
    setSelectedFile(null)
    if (inputRef.current) {
      inputRef.current.value = ''
    }
  }

  function updateCandidate(
    documentId: string,
    candidateId: string,
    update: Partial<ReviewCandidate>,
  ) {
    const editedRow = !Object.hasOwn(update, 'confirmed')
    setDocuments((current) =>
      current.map((document) => {
        if (document.document_id !== documentId) {
          return document
        }
        return {
          ...document,
          saved: false,
          saveMessage: null,
          candidates: document.candidates.map((candidate) => {
            if (candidate.id !== candidateId) {
              return candidate
            }
            return {
              ...candidate,
              ...update,
              ...(editedRow && candidate.confirmed ? { confirmed: false } : {}),
            }
          }),
        }
      }),
    )
  }

  function removeCandidate(documentId: string, candidateId: string) {
    setDocuments((current) =>
      current.map((document) =>
        document.document_id === documentId
          ? {
              ...document,
              candidates: document.candidates.filter(
                (candidate) => candidate.id !== candidateId,
              ),
              saved: false,
              saveMessage: null,
            }
          : document,
      ),
    )
  }

  async function saveReview(document: ReviewDocument) {
    setError(null)
    if (!sessionId) {
      setError('工作階段已失效，請重新載入頁面後再試。')
      return
    }
    const invalidPage = document.candidates.find(
      (candidate) =>
        candidate.source_page !== null &&
        (!Number.isInteger(candidate.source_page) ||
          candidate.source_page < 1 ||
          candidate.source_page > document.page_count),
    )
    if (invalidPage) {
      setError(`列 ${invalidPage.id} 的來源頁碼必須在 1 到 ${document.page_count} 頁之間。`)
      return
    }

    const request: { candidates: CandidateReviewEntry[]; home_requirements: typeof document.home_requirements } = {
      candidates: document.candidates.map((candidate) => ({
        id: candidate.id,
        name: candidate.name,
        source_page: candidate.source_page,
        country: candidate.country,
        program: candidate.program,
        quota: candidate.quota,
        language_text: candidate.language_text,
        notes_text: candidate.notes_text,
        confirmed: candidate.confirmed,
        requirements: candidate.requirements,
      })),
      home_requirements: document.home_requirements,
    }

    setBusy(true)
    const result = await reviewDocument(sessionId, document.document_id, request)
    setBusy(false)
    if (!result.ok) {
      setError(readableDocumentError(result.error))
      return
    }

    const saved = toReviewDocument(result.data, '核對結果已儲存。')
    setDocuments((current) =>
      current.map((item) =>
        item.document_id === document.document_id ? saved : item,
      ),
    )
  }

  return (
    <section className="document-review">
      <h2>{mode === 'upload' ? '上傳交換校清單' : mode === 'review' ? '核對學校資料' : '交換文件'}</h2>
      <p>
        {mode === 'upload'
          ? '請上傳母校提供的交換校或名額清單 PDF。系統會擷取可核對的學校列。'
          : '逐列對照原始 PDF。只有你確認並儲存的學校列會列入後續研究。'}
      </p>

      {(mode === 'upload' || mode === 'all') && (
      <div className="document-upload">
        <label>
          上傳學校清單 PDF
          <input
            ref={inputRef}
            aria-label="上傳學校清單 PDF"
            type="file"
            accept=".pdf,application/pdf"
            onChange={onFileChange}
          />
        </label>
        <div className="button-row">
          <button
            type="button"
            disabled={!sessionId || !selectedFile || busy || loadingDocuments}
            onClick={() => void uploadSelectedFile()}
          >
            {busy ? '處理中…' : '上傳 PDF'}
          </button>
          {selectedFile && <span>{selectedFile.name}</span>}
        </div>
        <p className="upload-limits">
          每個工作階段最多 {MAX_DOCUMENTS_PER_SESSION} 份 PDF，每份不超過 10 MiB，總頁數上限為 {MAX_PAGES_PER_SESSION} 頁。
        </p>
      </div>
      )}

      {!sessionId && <p role="status">工作階段載入後即可上傳與核對文件。</p>}
      {loadingDocuments && <p role="status">正在載入此工作階段已上傳的文件…</p>}
      {busy && <div className="ai-progress" role="status"><ThinkingOrb state="working" size={32} aria-hidden="true" /><span>正在分析 PDF 並整理可核對的學校列…</span></div>}
      {error && <p className="page-error" role="alert">{error}</p>}

      {mode === 'upload' && documents.length > 0 && (
        <div className="uploaded-documents" aria-label="已上傳文件">
          <h3>已上傳文件</h3>
          {documents.map((document) => (
            <article key={document.document_id} className="uploaded-document">
              <strong>{document.filename}</strong>
              <span>{document.page_count} 頁 · {statusLabel(document.status)} · {document.candidates.length} 列可核對資料</span>
              {document.status === 'analysis_failed' && <p>解析未完成。請檢查 PDF 後重新上傳，或開啟原檔確認內容。</p>}
            </article>
          ))}
        </div>
      )}

      {(mode === 'review' || mode === 'all') && (
      <div className="document-list">
        {documents.map((document) => {
          const fileUrl = documentFileUrl(sessionId ?? '', document.document_id)
          const reviewReady = [
            'review_required',
            'needs_manual_review',
            'reviewed',
          ].includes(document.status)
          const duplicateIds = duplicateCandidateIds(document.candidates)
          const confirmedCount = document.candidates.filter(
            (candidate) => candidate.confirmed,
          ).length

          return (
            <article className="document-review-panel" key={document.document_id}>
              <div className="document-heading">
                <div>
                  <h3>{document.filename}</h3>
                  <p>
                    {document.page_count} 頁 · {reviewStatusLabel(document)} · 已確認 {confirmedCount}/
                    {document.candidates.length} 列
                  </p>
                </div>
                <a href={fileUrl} target="_blank" rel="noreferrer">
                  在新分頁開啟原始 PDF
                </a>
              </div>

              {document.review_issues.length > 0 && (
                <div className="document-issues" aria-label="文件擷取提醒">
                  <strong>文件擷取提醒</strong>
                  <ul>
                    {document.review_issues.map((issue, index) => (
                      <li key={`${index}-${issue}`}>{issue}</li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="mobile-pdf-switch" aria-label={`查看 ${document.filename}`}>
                <button type="button" className={mobilePreview === document.document_id ? 'secondary-button' : ''} onClick={() => setMobilePreview(null)}>學校列</button>
                <button type="button" className={mobilePreview === document.document_id ? '' : 'secondary-button'} onClick={() => setMobilePreview(document.document_id)}>原始 PDF</button>
              </div>
              <div className="document-review-layout" data-mobile-view={mobilePreview === document.document_id ? 'pdf' : 'rows'}>
                <div className="candidate-list">
                  <h4>擷取的學校列</h4>
                  {document.candidates.length === 0 ? (
                    <p>目前沒有可核對的學校列。請查看右側原始 PDF；系統不會自行補出未擷取的資料。</p>
                  ) : (
                    document.candidates.map((candidate) => {
                      const rowLabelId = `candidate-${candidate.id}-label`
                      const canConfirm =
                        candidate.name.trim().length > 0 &&
                        candidate.source_page !== null &&
                        Number.isInteger(candidate.source_page) &&
                        candidate.source_page >= 1 &&
                        candidate.source_page <= document.page_count

                      return (
                        <fieldset
                          className="candidate-review-row"
                          key={candidate.id}
                          aria-labelledby={rowLabelId}
                        >
                          <legend id={rowLabelId}>候選學校 {candidate.id}</legend>
                          <p className="candidate-source">
                            {candidate.source_page === null ? (
                              <span>來源頁碼尚未確認 · {document.filename}</span>
                            ) : (
                              <a
                                href={documentFileUrl(
                                  sessionId ?? '',
                                  document.document_id,
                                  candidate.source_page,
                                )}
                                target="_blank"
                                rel="noreferrer"
                              >
                                {document.filename}，第 {candidate.source_page} 頁
                              </a>
                            )}
                          </p>

                          {candidate.review_issues.length > 0 && (
                            <div className="candidate-issues" aria-label="此列擷取疑慮">
                              <strong>需要人工核對</strong>
                              <ul>
                                {candidate.review_issues.map((issue, index) => (
                                  <li key={`${index}-${issue}`}>{issue}</li>
                                ))}
                              </ul>
                            </div>
                          )}
                          {duplicateIds.has(candidate.id) && (
                            <p className="uncertainty duplicate-warning">
                              疑似重複：學校與計畫名稱相同，請對照原始 PDF。
                            </p>
                          )}

                          <div className="form-grid">
                            {editableFields.map(([field, label]) => (
                              <label key={field}>
                                {label} ({candidate.id})
                                <input
                                  aria-label={`${label} (${candidate.id})`}
                                  value={candidate[field]}
                                  onChange={(event) =>
                                    updateCandidate(document.document_id, candidate.id, {
                                      [field]: event.currentTarget.value,
                                    })
                                  }
                                />
                              </label>
                            ))}
                            <label>
                              來源頁碼 ({candidate.id})
                              <input
                                aria-label={`來源頁碼 (${candidate.id})`}
                                type="number"
                                min={1}
                                max={document.page_count}
                                step={1}
                                value={candidate.source_page ?? ''}
                                onChange={(event) =>
                                  updateCandidate(document.document_id, candidate.id, {
                                    source_page: event.currentTarget.value
                                      ? Number(event.currentTarget.value)
                                      : null,
                                  })
                                }
                              />
                            </label>
                          </div>

                          {Object.keys(candidate.raw_cells).length > 0 && (
                            <details className="raw-cell-details">
                              <summary>查看原始擷取欄位</summary>
                              <dl>
                                {Object.entries(candidate.raw_cells).map(([name, value]) => (
                                  <div key={name}>
                                    <dt>{name}</dt>
                                    <dd>{value || '（空白）'}</dd>
                                  </div>
                                ))}
                              </dl>
                            </details>
                          )}

                          <div className="candidate-actions">
                            <label className="checkbox-label">
                              <input
                                type="checkbox"
                                aria-label={`確認此校列 ${candidate.id}`}
                                checked={candidate.confirmed}
                                disabled={!canConfirm || busy}
                                onChange={(event) =>
                                  updateCandidate(document.document_id, candidate.id, {
                                    confirmed: event.currentTarget.checked,
                                  })
                                }
                              />
                              我已對照原始 PDF 並確認此列
                            </label>
                            <button
                              type="button"
                              className="text-button"
                              disabled={busy}
                              aria-label={`移除 ${candidate.id}`}
                              onClick={() => removeCandidate(document.document_id, candidate.id)}
                            >
                              移除這一列
                            </button>
                          </div>
                        </fieldset>
                      )
                    })
                  )}
                </div>

                <aside className="document-preview">
                  <h4>原始 PDF</h4>
                  <iframe
                    title={`原始 PDF：${document.filename}`}
                    src={fileUrl}
                    loading="lazy"
                  />
                  <p>若瀏覽器無法顯示內嵌 PDF，請使用上方的新分頁連結。</p>
                </aside>
              </div>

              <div className="button-row document-save-row">
                <button
                  type="button"
                  disabled={!sessionId || busy || !reviewReady}
                  onClick={() => void saveReview(document)}
                >
                  儲存核對結果
                </button>
                <span>未勾選的列會保留為未確認；移除的列不會納入核對清單。</span>
              </div>
              {document.saveMessage && (
                <p className="success-message" role="status">{document.saveMessage}</p>
              )}
            </article>
          )
        })}
      </div>
      )}
    </section>
  )
}
