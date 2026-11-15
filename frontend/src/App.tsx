import { useCallback, useEffect, useRef, useState } from 'react'

import {
  clearStoredSession,
  confirmAdvisorSummary,
  deleteSession,
  ensureSession,
  loadAdvisorState,
  submitAdvisorTurn,
  type AdvisorResponse,
  type AdvisorSummaryRequest,
  type AdvisorTurnRequest,
  type ApiFailure,
  type ReviewedCandidateSummary,
} from './api/client'
import { AdvisorInterview } from './components/AdvisorInterview'
import { AdvisorSummary } from './components/AdvisorSummary'
import { Chat } from './components/Chat'
import { DocumentReview } from './components/DocumentReview'
import { ResearchProgress } from './components/ResearchProgress'
import { Recommendations } from './components/Recommendations'

function readableError(error: ApiFailure): string {
  if (error.kind === 'network') {
    return '無法連線到本機 Exangent API，請確認後端服務已啟動。'
  }
  if (error.kind === 'storage') {
    return '瀏覽器無法保存本次工作階段，請允許此分頁使用 sessionStorage 後重新載入。'
  }
  if (error.kind === 'invalid_response') {
    return '本機服務回傳了無法讀取的資料，請重新載入或稍後再試。'
  }
  if (error.status === 404) {
    return '本次工作階段已不存在或已逾期，請重新載入頁面建立新工作階段。'
  }
  if (error.status === 409) {
    return '訪談狀態或摘要版本已更新，請重新載入本次工作階段後再試。'
  }
  if (error.status >= 500) {
    return '訪談服務目前無法使用；你仍可查看已載入的草稿，稍後再試。'
  }
  return `本機服務暫時無法完成操作（HTTP ${error.status}）。`
}

export default function App() {
  const sessionEpoch = useRef(0)
  const [advisorState, setAdvisorState] = useState<AdvisorResponse | null>(null)
  const [reviewedCandidates, setReviewedCandidates] = useState<ReviewedCandidateSummary[]>([])
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [resetNotice, setResetNotice] = useState<string | null>(null)
  const [pageError, setPageError] = useState<string | null>(null)
  const [turnError, setTurnError] = useState<string | null>(null)
  const [summaryError, setSummaryError] = useState<string | null>(null)

  useEffect(() => {
    let active = true

    async function initialize() {
      setLoading(true)
      setPageError(null)
      const session = await ensureSession()
      if (!active) {
        return
      }
      if (!session.ok) {
        setPageError(readableError(session.error))
        setLoading(false)
        return
      }

      let activeSessionId = session.data.id
      setSessionId(activeSessionId)
      let advisor = await loadAdvisorState(activeSessionId)
      if (!active) {
        return
      }
      if (
        !advisor.ok &&
        advisor.error.kind === 'http' &&
        advisor.error.status === 404
      ) {
        clearStoredSession()
        const replacementSession = await ensureSession()
        if (!active) {
          return
        }
        if (!replacementSession.ok) {
          setPageError(readableError(replacementSession.error))
          setLoading(false)
          return
        }
        activeSessionId = replacementSession.data.id
        setSessionId(activeSessionId)
        advisor = await loadAdvisorState(activeSessionId)
        if (!active) {
          return
        }
      }
      if (!advisor.ok) {
        setPageError(readableError(advisor.error))
        setLoading(false)
        return
      }

      setAdvisorState(advisor.data)
      setLoading(false)
    }

    void initialize().catch(() => {
      if (active) {
        setPageError('載入本次工作階段時發生錯誤，請重新載入後再試。')
        setLoading(false)
      }
    })

    return () => {
      active = false
    }
  }, [])

  async function sendTurn(request: AdvisorTurnRequest): Promise<boolean> {
    if (!sessionId) {
      setTurnError('尚未建立工作階段，請先重新載入頁面。')
      return false
    }
    const requestEpoch = sessionEpoch.current
    setBusy(true)
    setTurnError(null)
    const result = await submitAdvisorTurn(sessionId, request)
    if (sessionEpoch.current !== requestEpoch) {
      return false
    }
    setBusy(false)
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return true
  }

  async function confirmSummary(request: AdvisorSummaryRequest): Promise<boolean> {
    if (!sessionId) {
      setSummaryError('尚未建立工作階段，請先重新載入頁面。')
      return false
    }
    const requestEpoch = sessionEpoch.current
    setBusy(true)
    setSummaryError(null)
    const result = await confirmAdvisorSummary(sessionId, request)
    if (sessionEpoch.current !== requestEpoch) {
      return false
    }
    setBusy(false)
    if (!result.ok) {
      setSummaryError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return true
  }

  const refreshEpoch = sessionEpoch.current
  const refreshAdvisorState = useCallback(async () => {
    if (!sessionId || sessionEpoch.current !== refreshEpoch) {
      return
    }
    const result = await loadAdvisorState(sessionId)
    if (sessionEpoch.current !== refreshEpoch) {
      return
    }
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return
    }
    setTurnError(null)
    setAdvisorState(result.data)
  }, [refreshEpoch, sessionId])

  async function deleteAndResetSession() {
    if (!sessionId || resetting) {
      return
    }
    const currentSessionId = sessionId
    if (
      !window.confirm(
        '刪除本次工作階段的對話、摘要、上傳 PDF、研究資料與來源核准？公開官方頁面快取會保留。',
      )
    ) {
      return
    }

    const resetEpoch = ++sessionEpoch.current
    setResetting(true)
    setBusy(false)
    setResetNotice(null)
    setPageError(null)
    setTurnError(null)
    setSummaryError(null)
    setLoading(true)
    setSessionId(null)
    setAdvisorState(null)
    setReviewedCandidates([])
    const deletion = await deleteSession(currentSessionId)
    if (sessionEpoch.current !== resetEpoch) {
      return
    }
    if (
      !deletion.ok &&
      !(deletion.error.kind === 'http' && deletion.error.status === 404)
    ) {
      const previousAdvisor = await loadAdvisorState(currentSessionId)
      if (sessionEpoch.current !== resetEpoch) {
        return
      }
      if (previousAdvisor.ok) {
        setSessionId(currentSessionId)
        setAdvisorState(previousAdvisor.data)
      } else if (
        previousAdvisor.error.kind === 'http' &&
        previousAdvisor.error.status === 404
      ) {
        clearStoredSession()
        const replacementSession = await ensureSession()
        if (!replacementSession.ok) {
          setPageError(readableError(replacementSession.error))
          setLoading(false)
          setResetting(false)
          return
        }
        const replacementAdvisor = await loadAdvisorState(replacementSession.data.id)
        if (!replacementAdvisor.ok) {
          setSessionId(replacementSession.data.id)
          setPageError(readableError(replacementAdvisor.error))
          setLoading(false)
          setResetting(false)
          return
        }
        setSessionId(replacementSession.data.id)
        setAdvisorState(replacementAdvisor.data)
        setResetNotice('原工作階段已不存在，已建立新工作階段。公開官方頁面快取會保留。')
      } else {
        setSessionId(currentSessionId)
      }
      setPageError(readableError(deletion.error))
      setLoading(false)
      setResetting(false)
      return
    }

    clearStoredSession()

    const newSession = await ensureSession()
    if (sessionEpoch.current !== resetEpoch) {
      return
    }
    if (!newSession.ok) {
      setPageError(readableError(newSession.error))
      setLoading(false)
      setResetting(false)
      return
    }
    setSessionId(newSession.data.id)

    const advisor = await loadAdvisorState(newSession.data.id)
    if (sessionEpoch.current !== resetEpoch) {
      return
    }
    if (!advisor.ok) {
      setPageError(readableError(advisor.error))
      setLoading(false)
      setResetting(false)
      return
    }

    setAdvisorState(advisor.data)
    setPageError(null)
    setResetNotice('本次私人資料已刪除並建立新工作階段。公開官方頁面快取會保留。')
    setLoading(false)
    setResetting(false)
  }

  return (
    <main className="shell">
      <header>
        <p className="eyebrow">交換學校規劃 · 本機展示</p>
        <h1>Exangent</h1>
        <p>以確認過的申請資料和文件證據整理交換選項</p>
        <p className="notice">
          資格結果依上傳文件與已確認的校方頁面整理，不代表錄取結果或即時名額保證。
        </p>
        <aside className="privacy-notice" role="note" aria-label="Azure 資料使用說明">
          <strong>開始前請先了解資料使用方式：</strong>
          原始回答會傳送至 Azure Language 執行 PII／NER；遮蔽後文字會傳送至 Foundry
          Agent，當中仍可能包含 GPA 與檢定分數。只有你確認的摘要才可作為後續研究資料。
        </aside>
        <div className="session-actions">
          <p>本次私人資料會在建立後 24 小時到期清除。</p>
          <button
            className="secondary-button"
            type="button"
            disabled={!sessionId || loading || busy || resetting}
            onClick={() => void deleteAndResetSession()}
          >
            {resetting ? '正在刪除…' : '刪除本次資料'}
          </button>
        </div>
        {resetNotice && (
          <p role="status" aria-label="工作階段已重設">{resetNotice}</p>
        )}
      </header>

      {pageError && <p className="page-error" role="alert">{pageError}</p>}

      <div className="grid" key={sessionId ?? 'no-session'}>
        <AdvisorInterview
          state={advisorState}
          loading={loading}
          busy={busy}
          error={turnError}
          onTurn={sendTurn}
        />
        <AdvisorSummary
          state={advisorState}
          busy={busy}
          error={summaryError}
          onConfirm={confirmSummary}
        />
        <DocumentReview
          sessionId={sessionId}
          onReviewedCandidatesChange={setReviewedCandidates}
        />
        <ResearchProgress
          sessionId={sessionId}
          advisorState={advisorState}
          reviewedCandidates={reviewedCandidates}
          onAdvisorStateRefresh={refreshAdvisorState}
        />
        <Recommendations
          sessionId={sessionId}
          advisorState={advisorState}
          reviewedCandidates={reviewedCandidates}
        />
        <Chat sessionId={sessionId} reviewedCandidates={reviewedCandidates} />
      </div>
    </main>
  )
}
