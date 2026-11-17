import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { ThinkingOrb } from 'thinking-orbs'

import {
  classifyDocument,
  linkSchoolMaterial,
  listDocuments,
  MAX_DOCUMENTS_PER_SESSION,
  MAX_PAGES_PER_SESSION,
  MAX_PDF_SIZE_BYTES,
  reprocessDocument,
  reviewDocument,
  uploadDocument,
  type ApiFailure,
  type CandidateReviewEntry,
  type DocumentUploadResponse,
  type ReviewedCandidateSummary,
} from '../api/client'
import type { WorkflowDocument } from '../workflow'
import { SchoolPicker, type ReviewDocument } from './SchoolPicker'

type QueueItem = { id: number; file: File; status: 'queued' | 'running' | 'success' | 'error'; error?: string }
type BatchProgress = { total: number; completed: number; succeeded: number; failed: number; startedAt: number; activeStartedAt: number; successfulDurations: number[] }

const documentRoles = {
  home_rules: '甄選規則',
  school_catalog: '學校清單',
  school_material: '學校資料',
  other: '其他',
} as const

type DocumentRole = keyof typeof documentRoles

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
    return '文件版本已更新，或舊文件缺少版面快照，需要可用的 Azure 文件解析服務；請重新載入後再試。'
  }
  if (error.status === 413) {
    return `PDF 超過上傳限制：每份最多 10 MiB、每個工作階段最多 ${MAX_DOCUMENTS_PER_SESSION} 份及 ${MAX_PAGES_PER_SESSION} 頁。`
  }
  if (error.status === 422) {
    return 'PDF 格式或學校資料不符合要求，請檢查檔案後再試。'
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
      return '學校資料已擷取，可開始選擇'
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

function formatDuration(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000))
  if (seconds < 60) return `${seconds} 秒`
  return `${Math.floor(seconds / 60)} 分 ${String(seconds % 60).padStart(2, '0')} 秒`
}

export function DocumentReview({
  sessionId,
  onReviewedCandidatesChange,
  onDocumentsChange,
  onUploadStateChange,
  mode = 'all',
}: {
  sessionId: string | null
  onReviewedCandidatesChange?: (candidates: ReviewedCandidateSummary[]) => void
  onDocumentsChange?: (documents: WorkflowDocument[], loaded: boolean) => void
  onUploadStateChange?: (running: boolean) => void
  mode?: 'upload' | 'review' | 'all'
}) {
  const [documents, setDocuments] = useState<ReviewDocument[]>([])
  const [queue, setQueue] = useState<QueueItem[]>([])
  const [batch, setBatch] = useState<BatchProgress | null>(null)
  const [now, setNow] = useState(Date.now())
  const [busy, setBusy] = useState(false)
  const [loadingDocuments, setLoadingDocuments] = useState(false)
  const [documentsLoaded, setDocumentsLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const queueId = useRef(0)
  const currentSession = useRef(sessionId)
  currentSession.current = sessionId

  useEffect(() => {
    onUploadStateChange?.(queue.some((item) => item.status === 'queued' || item.status === 'running') ||
      (busy && batch !== null && batch.completed < batch.total))
  }, [busy, batch, queue, onUploadStateChange])

  useEffect(() => {
    if (!busy || !batch || batch.completed >= batch.total) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [busy, batch])

  useEffect(() => {
    let active = true
    setDocuments([])
    setQueue([])
    setBatch(null)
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
    const files = [...(event.currentTarget.files ?? [])]
    if (inputRef.current) inputRef.current.value = ''
    if (files.length === 0) return
    const existingKeys = new Set(queue.filter((item) => item.status !== 'success')
      .map((item) => `${item.file.name}:${item.file.size}:${item.file.lastModified}`))
    const additions: QueueItem[] = []
    for (const file of files) {
      if (!file.name.toLocaleLowerCase().endsWith('.pdf') || (file.type && file.type !== 'application/pdf')) {
        setError(`${file.name} 不是 PDF，請選擇 PDF 檔案。`)
        continue
      }
      if (file.size > MAX_PDF_SIZE_BYTES) {
        setError(`${file.name} 超過單份 10 MiB 限制。`)
        continue
      }
      const key = `${file.name}:${file.size}:${file.lastModified}`
      if (existingKeys.has(key)) continue
      const existingRetry = documents.some((document) => document.filename === file.name && document.status === 'analysis_failed')
      const pendingNew = queue.filter((item) => item.status !== 'success' &&
        !documents.some((document) => document.filename === item.file.name && document.status === 'analysis_failed')).length +
        additions.filter((item) => !documents.some((document) => document.filename === item.file.name && document.status === 'analysis_failed')).length
      if (!existingRetry && documents.length + pendingNew >= MAX_DOCUMENTS_PER_SESSION) {
        setError(`本次工作階段最多 ${MAX_DOCUMENTS_PER_SESSION} 份 PDF。請移除佇列中的檔案後再加入。`)
        break
      }
      additions.push({ id: ++queueId.current, file, status: 'queued' })
      existingKeys.add(key)
    }
    if (additions.length > 0) setBatch(null)
    setQueue((current) => [...current, ...additions])
  }

  async function uploadQueuedFiles() {
    setError(null)
    if (!sessionId) {
      setError('工作階段載入後即可上傳 PDF。')
      return
    }
    const pending = queue.filter((item) => item.status === 'queued' || item.status === 'error')
    if (pending.length === 0) return
    setBusy(true)
    const startedAt = Date.now()
    setNow(startedAt)
    setBatch({ total: pending.length, completed: 0, succeeded: 0, failed: 0, startedAt, activeStartedAt: startedAt, successfulDurations: [] })
    let completed = 0
    let succeeded = 0
    let failed = 0
    const successfulDurations: number[] = []
    for (const item of pending) {
      if (currentSession.current !== sessionId) break
      const activeStartedAt = Date.now()
      setQueue((current) => current.map((row) => row.id === item.id ? { ...row, status: 'running', error: undefined } : row))
      setBatch({ total: pending.length, completed, succeeded, failed, startedAt, activeStartedAt, successfulDurations: [...successfulDurations] })
      const result = await uploadDocument(sessionId, item.file)
      if (currentSession.current !== sessionId) break
      completed += 1
      if (result.ok) {
        succeeded += 1
        successfulDurations.push(Date.now() - activeStartedAt)
        const uploaded = toReviewDocument(result.data)
        setDocuments((current) => current.some((document) => document.document_id === uploaded.document_id)
          ? current.map((document) => document.document_id === uploaded.document_id ? uploaded : document)
          : [...current, uploaded])
        setQueue((current) => current.map((row) => row.id === item.id ? { ...row, status: 'success' } : row))
      } else {
        failed += 1
        setQueue((current) => current.map((row) => row.id === item.id ? { ...row, status: 'error', error: readableDocumentError(result.error) } : row))
        const refreshed = await listDocuments(sessionId)
        if (currentSession.current === sessionId && refreshed.ok) setDocuments(refreshed.data.map((document) => toReviewDocument(document)))
      }
      setBatch({ total: pending.length, completed, succeeded, failed, startedAt, activeStartedAt: Date.now(), successfulDurations: [...successfulDurations] })
    }
    setNow(Date.now())
    setBusy(false)
  }

  function toggleCandidates(ids: Set<string>, selected: boolean) {
    setDocuments((current) =>
      current.map((document) => {
        const changed = document.candidates.some((candidate) => ids.has(candidate.id) && candidate.confirmed !== selected)
        if (!changed) return document
        return { ...document, saved: false, saveMessage: null,
          candidates: document.candidates.map((candidate) => ids.has(candidate.id) ? { ...candidate, confirmed: selected } : candidate) }
      }),
    )
  }

  async function saveSelections() {
    setError(null)
    if (!sessionId) {
      setError('工作階段已失效，請重新載入頁面後再試。')
      return
    }
    setBusy(true)
    for (const document of documents.filter((item) => !item.saved &&
      ['review_required', 'needs_manual_review', 'reviewed'].includes(item.status))) {
      const invalidPage = document.candidates.find((candidate) => candidate.source_page !== null &&
        (!Number.isInteger(candidate.source_page) || candidate.source_page < 1 || candidate.source_page > document.page_count))
      if (invalidPage) {
        setError(`${document.filename} 的來源頁碼必須在 1 到 ${document.page_count} 頁之間。`)
        break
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
      const result = await reviewDocument(sessionId, document.document_id, request)
      if (!result.ok) {
        setError(`${document.filename}：${readableDocumentError(result.error)}`)
        break
      }
      const saved = toReviewDocument(result.data, '選擇已儲存。')
      setDocuments((current) => current.map((item) => item.document_id === document.document_id ? saved : item))
    }
    setBusy(false)
  }

  async function changeDocumentRole(document: ReviewDocument, role: DocumentRole) {
    if (!sessionId) return
    setBusy(true)
    setError(null)
    const result = await classifyDocument(sessionId, document.document_id, role, document.review_revision)
    if (result.ok) {
      setDocuments((current) => current.map((item) => item.document_id === document.document_id
        ? toReviewDocument(result.data) : item))
    } else {
      setError(`${document.filename}：${readableDocumentError(result.error)}`)
    }
    setBusy(false)
  }

  async function reparseDocument(document: ReviewDocument) {
    if (!sessionId) return
    setBusy(true)
    setError(null)
    const result = await reprocessDocument(sessionId, document.document_id, document.review_revision)
    if (!result.ok) {
      setError(`${document.filename}：${readableDocumentError(result.error)}`)
    } else {
      const refreshed = await listDocuments(sessionId)
      if (refreshed.ok) setDocuments(refreshed.data.map((item) => toReviewDocument(item)))
      else setError(readableDocumentError(refreshed.error))
    }
    setBusy(false)
  }

  async function bindSchoolMaterial(document: ReviewDocument, schoolId: string) {
    if (!sessionId || !schoolId) return
    setBusy(true)
    setError(null)
    const result = await linkSchoolMaterial(
      sessionId, document.document_id, schoolId, document.page_count, document.review_revision,
    )
    if (!result.ok) {
      setError(`${document.filename}：${readableDocumentError(result.error)}`)
    } else {
      const refreshed = await listDocuments(sessionId)
      if (refreshed.ok) setDocuments(refreshed.data.map((item) => toReviewDocument(item)))
    }
    setBusy(false)
  }

  const progressPercent = batch ? Math.round(batch.completed / batch.total * 100) : 0
  const averageMs = batch?.successfulDurations.length
    ? batch.successfulDurations.reduce((sum, value) => sum + value, 0) / batch.successfulDurations.length
    : null
  const activeElapsed = batch ? now - batch.activeStartedAt : 0
  const remainingMs = batch && averageMs !== null && batch.completed < batch.total && activeElapsed < averageMs
    ? (averageMs - activeElapsed) + Math.max(0, batch.total - batch.completed - 1) * averageMs
    : null

  return (
    <section className="document-review">
      <h2>{mode === 'upload' ? '上傳交換文件' : mode === 'review' ? '選擇交換學校' : '交換文件'}</h2>
      <p>{mode === 'upload'
        ? '可同時加入本校甄選簡章、交換校名額表及學校資料 PDF；系統會逐份建議用途，您可修正。'
        : '依洲別與國家篩選，直接從學校資訊表選擇有興趣的交換學校。'}</p>

      {(mode === 'upload' || mode === 'all') && <>
        <div className="document-upload">
          <label>加入交換文件 PDF
            <input ref={inputRef} aria-label="加入交換文件 PDF" type="file" multiple accept=".pdf,application/pdf"
              disabled={!sessionId || busy || loadingDocuments} onChange={onFileChange} />
          </label>
          <p className="upload-limits">每個工作階段最多 {MAX_DOCUMENTS_PER_SESSION} 份 PDF，每份不超過 10 MiB，總頁數上限為 {MAX_PAGES_PER_SESSION} 頁。</p>
        </div>
        {queue.length > 0 && <div className="upload-queue" aria-label="待分析檔案">
          <h3>分析清單</h3>
          <ul>{queue.map((item) => <li key={item.id}>
            <div><strong>{item.file.name}</strong><span>{(item.file.size / 1024 / 1024).toFixed(1)} MiB · {{ queued: '等待開始', running: '分析中', success: '完成', error: '失敗' }[item.status]}</span>
              {item.error && <small className="upload-file-error">{item.error}</small>}
            </div>
            {(item.status === 'queued' || item.status === 'error') && !busy && <button type="button" className="text-button" aria-label={`移除 ${item.file.name}`} onClick={() => setQueue((current) => current.filter((row) => row.id !== item.id))}>移除</button>}
          </li>)}</ul>
          <button type="button" disabled={!sessionId || busy || !queue.some((item) => item.status === 'queued' || item.status === 'error')}
            onClick={() => void uploadQueuedFiles()}>{queue.some((item) => item.status === 'error') ? '開始分析／重試失敗檔案' : '開始分析'}</button>
        </div>}
        {batch && <div className="batch-progress" role="status" aria-live="polite">
          <div className="batch-progress-heading">
            {busy && <ThinkingOrb state="working" size={32} aria-hidden="true" />}
            <strong>{batch.failed ? '已處理' : '已完成'} {batch.completed}／{batch.total} 份（{progressPercent}%）</strong>
          </div>
          <progress value={batch.completed} max={batch.total} aria-label="PDF 分析總進度" />
          <p>已等待 {formatDuration(now - batch.startedAt)} · 成功 {batch.succeeded} 份{batch.failed ? ` · 失敗 ${batch.failed} 份` : ''}</p>
          {busy && <p>{remainingMs !== null
            ? `預估剩餘約 ${formatDuration(remainingMs)}（依已完成檔案的耗時推估）`
            : averageMs === null
              ? '第一份成功完成後顯示預估剩餘時間。'
              : '目前這份檔案已超過平均耗時，暫無可靠的剩餘時間估算。'}</p>}
          {!busy && batch.failed > 0 && <p>有檔案未完成分析，可按上方按鈕重試失敗項目。</p>}
        </div>}
        {documents.length > 0 && <div className="uploaded-documents" aria-label="已上傳文件"><h3>已上傳文件</h3>
          {documents.map((document) => <article key={document.document_id} className="uploaded-document">
            <strong>{document.filename}</strong>
            <span>{document.page_count} 頁 · {statusLabel(document.status)} · {document.candidates.length} 列學校資料</span>
            <label>文件用途
              <select aria-label={`${document.filename} 文件用途`} value={document.document_type ?? 'school_catalog'}
                disabled={busy} onChange={(event) => void changeDocumentRole(document, event.currentTarget.value as DocumentRole)}>
                {Object.entries(documentRoles).map(([role, label]) => <option key={role} value={role}>{label}</option>)}
              </select>
            </label>
            {document.classification_reason && <small>{document.classification_reason}</small>}
            {document.document_type === 'home_rules' && <p>{document.home_notice_state === 'review_ready'
              ? '資格規則已核對' : '已上傳，資格條款待核對'} · {document.home_requirements.length} 條條款
              {document.home_requirements.some((rule) => rule.evidence?.page) &&
                `（含第 ${[...new Set(document.home_requirements.map((rule) => rule.evidence?.page).filter(Boolean))].join('、')} 頁）`}
            </p>}
            {document.document_type === 'school_material' && <label>對應已確認學校
              <select aria-label={`${document.filename} 對應學校`} disabled={busy}
                onChange={(event) => void bindSchoolMaterial(document, event.currentTarget.value)}
                value={document.school_links?.[0]?.school_id ?? ''}>
                <option value="">請選擇</option>
                {documents.flatMap((item) => item.candidates.filter((candidate) => candidate.home_reviewed))
                  .map((candidate) => <option value={candidate.id} key={candidate.id}>{candidate.name}</option>)}
              </select>
            </label>}
            <button type="button" className="secondary-button" disabled={busy}
              onClick={() => void reparseDocument(document)}>重新解析</button>
            {document.status === 'analysis_failed' && <p>解析未完成。請重新選取同一份 PDF，再按「開始分析」。</p>}
          </article>)}
        </div>}
      </>}

      {!sessionId && <p role="status">工作階段載入後即可上傳與選擇學校。</p>}
      {loadingDocuments && <p role="status">正在載入已上傳的文件…</p>}
      {error && <p className="page-error" role="alert">{error}</p>}
      {(mode === 'review' || mode === 'all') && <SchoolPicker documents={documents} busy={busy}
        onToggle={toggleCandidates} onSave={() => void saveSelections()} />}
    </section>
  )
}
