import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Check, ClipboardCheck, GraduationCap, Lock, MessageCircle, Search, ShieldCheck, Upload } from 'lucide-react'

import {
  clearStoredSession,
  abandonAdvisorTurn,
  continueAdvisorInterview,
  confirmAdvisorSummary,
  deleteSession,
  ensureSession,
  loadAdvisorState,
  patchAdvisorFacts,
  previewLanguageTest,
  changeAdvisorPreferenceItem,
  removeAdvisorPreference,
  submitAdvisorTurn,
  type AdvisorResponse,
  type AdvisorFactsPatchRequest,
  type LanguageTest,
  type AdvisorSummaryRequest,
  type AdvisorTurnRequest,
  type PreferenceKey,
  type ApiFailure,
  type LanguageReference,
  type ReviewedCandidateSummary,
} from './api/client'
import { AdvisorInterview } from './components/AdvisorInterview'
import { AdvisorFactsForm } from './components/AdvisorFactsForm'
import { DocumentReview } from './components/DocumentReview'
import { ExplorationRanking } from './components/ExplorationRanking'
import { SchoolDetail } from './components/SchoolDetail'
import { deriveWorkflow, documentRevisionSignature, workflowIds, type WorkflowDocument, type WorkflowId } from './workflow'

const stepDetails = [
  { id: 'upload', label: '上傳資料', detail: '提供交換校與名額清單', icon: Upload },
  { id: 'review', label: '選擇學校', detail: '篩選並選擇有興趣的學校', icon: ClipboardCheck },
  { id: 'interview', label: '申請訪談', detail: '整理條件與偏好', icon: MessageCircle },
  { id: 'research', label: '學校比較', detail: '簡介、偏好排序與最多五校選擇', icon: Search },
  { id: 'results', label: '深入探索', detail: '分主題研究、來源與單校對話', icon: GraduationCap },
] as const

function readableError(error: ApiFailure): string {
  if (error.kind === 'network') {
    return '暫時無法連線到服務，請稍後重試。'
  }
  if (error.kind === 'storage') {
    return '瀏覽器無法保存本次工作階段，請允許此分頁使用 sessionStorage 後重新載入。'
  }
  if (error.kind === 'invalid_response') {
    return '服務回傳了無法讀取的資料，請重新載入或稍後再試。'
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
  return `服務暫時無法完成操作（HTTP ${error.status}）。`
}

export default function App() {
  const sessionEpoch = useRef(0)
  const deleteButtonRef = useRef<HTMLButtonElement>(null)
  const deleteCancelRef = useRef<HTMLButtonElement>(null)
  const [advisorState, setAdvisorState] = useState<AdvisorResponse | null>(null)
  const [reviewedCandidates, setReviewedCandidates] = useState<ReviewedCandidateSummary[]>([])
  const [documents, setDocuments] = useState<WorkflowDocument[]>([])
  const [documentsLoaded, setDocumentsLoaded] = useState(false)
  const [uploadRunning, setUploadRunning] = useState(false)
  const [activeStep, setActiveStep] = useState<WorkflowId>('upload')
  const [stepInitialized, setStepInitialized] = useState(false)
  const [researchDocumentKey, setResearchDocumentKey] = useState<string | null>(null)
  const [selectedSchoolId, setSelectedSchoolId] = useState<string | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busyAction, setBusyAction] = useState<'turn' | 'summary' | 'continue' | 'facts' | 'preference' | 'abandon' | null>(null)
  const [factsDirty, setFactsDirty] = useState(false)
  const [factsError, setFactsError] = useState<string | null>(null)
  const busy = busyAction !== null
  const previewTest = useCallback(async (test: LanguageTest): Promise<LanguageReference | null> => {
    if (!sessionId) return null
    const result = await previewLanguageTest(sessionId, test)
    return result.ok ? result.data : null
  }, [sessionId])
  const [resetting, setResetting] = useState(false)
  const [deleteConfirmationOpen, setDeleteConfirmationOpen] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [resetNotice, setResetNotice] = useState<string | null>(null)
  const [pageError, setPageError] = useState<string | null>(null)
  const [turnError, setTurnError] = useState<string | null>(null)
  const [summaryError, setSummaryError] = useState<string | null>(null)
  const currentDocumentKey = documentRevisionSignature(documents)
  const researchDocumentsMatch = researchDocumentKey === null || researchDocumentKey === currentDocumentKey
  const steps = deriveWorkflow({
    documents,
    uploadRunning,
    reviewedCount: reviewedCandidates.length,
    advisor: advisorState,
    researchDocumentsMatch,
    selectedSchoolId,
  })
  const activeStepStatus = steps.find((step) => step.id === activeStep) ?? steps[0]
  const firstPending = steps.find((step) => step.state === 'current') ?? steps[0]

  useEffect(() => {
    if (deleteConfirmationOpen) deleteCancelRef.current?.focus()
  }, [deleteConfirmationOpen])

  function closeDeleteConfirmation() {
    setDeleteConfirmationOpen(false)
    deleteButtonRef.current?.focus()
  }

  function clearSessionView(oldSessionId: string) {
    setLoading(true)
    setSessionId(null)
    setAdvisorState(null)
    setFactsDirty(false)
    setFactsError(null)
    setReviewedCandidates([])
    setDocuments([])
    setDocumentsLoaded(false)
    setUploadRunning(false)
    setActiveStep('upload')
    setStepInitialized(false)
    setResearchDocumentKey(null)
    window.sessionStorage.removeItem(`exangent.step.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.researchDocuments.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.researchJob.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.explorationDocuments.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.explorationJob.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.explorationWeights.${oldSessionId}`)
    window.sessionStorage.removeItem(`exangent.explorationSchool.${oldSessionId}`)
    setSelectedSchoolId(null)
  }

  const handleDocumentsChange = useCallback((items: WorkflowDocument[], loaded: boolean) => {
    setDocuments(items)
    setDocumentsLoaded(loaded)
  }, [])

  useEffect(() => {
    if (!sessionId || !documentsLoaded || !advisorState || stepInitialized) return
    const stored = window.sessionStorage.getItem(`exangent.step.${sessionId}`)
    const restoredStep = workflowIds.find((id) => id === stored)
    setSelectedSchoolId(window.sessionStorage.getItem(`exangent.explorationSchool.${sessionId}`))
    setResearchDocumentKey(window.sessionStorage.getItem(`exangent.explorationDocuments.${sessionId}`))
    setActiveStep(restoredStep ?? firstPending.id)
    setStepInitialized(true)
  }, [advisorState, documentsLoaded, firstPending.id, sessionId, stepInitialized])

  function openStep(step: WorkflowId) {
    if (activeStep === 'interview' && step !== 'interview' && factsDirty) {
      setFactsError('申請事實尚未儲存，請先儲存或還原。')
      return
    }
    setActiveStep(step)
    if (sessionId) window.sessionStorage.setItem(`exangent.step.${sessionId}`, step)
    document.getElementById('workflow-content')?.focus()
  }

  function rememberResearchDocuments() {
    setResearchDocumentKey(currentDocumentKey)
    if (sessionId) window.sessionStorage.setItem(`exangent.explorationDocuments.${sessionId}`, currentDocumentKey)
  }

  const selectExplorationSchool = useCallback((school: { schoolId: string; schoolName: string }) => {
    setSelectedSchoolId(school.schoolId)
    if (sessionId) window.sessionStorage.setItem(`exangent.explorationSchool.${sessionId}`, school.schoolId)
    setActiveStep('results')
    if (sessionId) window.sessionStorage.setItem(`exangent.step.${sessionId}`, 'results')
    document.getElementById('workflow-content')?.focus()
  }, [sessionId])

  const returnToExplorationRanking = useCallback(() => {
    setSelectedSchoolId(null)
    if (sessionId) {
      window.sessionStorage.removeItem(`exangent.explorationSchool.${sessionId}`)
      window.sessionStorage.setItem(`exangent.step.${sessionId}`, 'research')
    }
    setActiveStep('research')
    document.getElementById('workflow-content')?.focus()
  }, [sessionId])

  const openHomeSupplement = useCallback(() => openStep('interview'), [activeStep, factsDirty, sessionId])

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
    setBusyAction('turn')
    setTurnError(null)
    const result = await submitAdvisorTurn(sessionId, request)
    if (sessionEpoch.current !== requestEpoch) {
      return false
    }
    setBusyAction(null)
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return !result.data.service_error
  }

  async function saveFacts(request: AdvisorFactsPatchRequest): Promise<boolean> {
    if (!sessionId) return false
    const requestEpoch = sessionEpoch.current
    setBusyAction('facts')
    setFactsError(null)
    const result = await patchAdvisorFacts(sessionId, request)
    if (sessionEpoch.current !== requestEpoch) return false
    setBusyAction(null)
    if (!result.ok) {
      setFactsError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return true
  }

  async function removePreference(key: PreferenceKey): Promise<boolean> {
    if (!sessionId || !advisorState) return false
    const requestEpoch = sessionEpoch.current
    setBusyAction('preference')
    setTurnError(null)
    const result = await removeAdvisorPreference(sessionId, key, {
      expected_revision: advisorState.summary_revision, expected_turn_count: advisorState.turn_count,
    })
    if (sessionEpoch.current !== requestEpoch) return false
    setBusyAction(null)
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return true
  }

  async function changePreferenceItem(
    itemId: string, action: 'remove_factor' | 'remove_pending' | 'accept_pending' | 'focus_pending',
  ): Promise<boolean> {
    if (!sessionId || !advisorState) return false
    const requestEpoch = sessionEpoch.current
    setBusyAction('preference')
    setTurnError(null)
    const result = await changeAdvisorPreferenceItem(sessionId, itemId, action, {
      expected_revision: advisorState.summary_revision, expected_turn_count: advisorState.turn_count,
    })
    if (sessionEpoch.current !== requestEpoch) return false
    setBusyAction(null)
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    return true
  }

  async function abandonPendingTurn(): Promise<boolean> {
    if (!sessionId || !advisorState) return false
    const requestEpoch = sessionEpoch.current
    setBusyAction('abandon')
    setTurnError(null)
    const result = await abandonAdvisorTurn(sessionId, {
      expected_revision: advisorState.summary_revision, expected_turn_count: advisorState.turn_count,
    })
    if (sessionEpoch.current !== requestEpoch) return false
    setBusyAction(null)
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
    setBusyAction('summary')
    setSummaryError(null)
    const result = await confirmAdvisorSummary(sessionId, request)
    if (sessionEpoch.current !== requestEpoch) {
      return false
    }
    setBusyAction(null)
    if (!result.ok) {
      setSummaryError(readableError(result.error))
      return false
    }
    setFactsDirty(false)
    setAdvisorState(result.data)
    openStep('research')
    return true
  }

  async function continueInterview(): Promise<boolean> {
    if (!sessionId) {
      setTurnError('尚未建立工作階段，請先重新載入頁面。')
      return false
    }
    const requestEpoch = sessionEpoch.current
    setBusyAction('continue')
    setTurnError(null)
    const result = await continueAdvisorInterview(sessionId)
    if (sessionEpoch.current !== requestEpoch) return false
    setBusyAction(null)
    if (!result.ok) {
      setTurnError(readableError(result.error))
      return false
    }
    setAdvisorState(result.data)
    openStep('interview')
    return true
  }

  const refreshEpoch = sessionEpoch.current
  const refreshAdvisorState = useCallback(async () => {
    if (resetting || !sessionId || sessionEpoch.current !== refreshEpoch) {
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
  }, [refreshEpoch, resetting, sessionId])

  async function deleteAndResetSession() {
    if (!sessionId || resetting) {
      return
    }
    const currentSessionId = sessionId
    setDeleteConfirmationOpen(false)
    setDeleteError(null)
    const resetEpoch = ++sessionEpoch.current
    setResetting(true)
    setBusyAction(null)
    setResetNotice(null)
    setPageError(null)
    setTurnError(null)
    setSummaryError(null)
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
        clearSessionView(currentSessionId)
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
        setLoading(false)
        setResetting(false)
        return
      } else {
        setSessionId(currentSessionId)
      }
      setDeleteError(readableError(deletion.error))
      setLoading(false)
      setResetting(false)
      return
    }

    clearSessionView(currentSessionId)
    clearStoredSession()

    const newSession = await ensureSession()
    if (sessionEpoch.current !== resetEpoch) {
      return
    }
    if (!newSession.ok) {
      setDeleteError(readableError(newSession.error))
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
      setDeleteError(readableError(advisor.error))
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
    <main className="product-shell">
      <header className="product-header">
        <div className="brand-lockup">
          <img src="/exchangent-logo.svg" alt="" width="54" height="54" />
          <div><span className="brand-name">Exchangent</span><span className="brand-tagline">交換學校規劃</span></div>
        </div>
        <div className="header-actions">
          <span className="session-lifetime"><ShieldCheck size={17} aria-hidden="true" /> 本次資料 24 小時後清除</span>
          <button ref={deleteButtonRef} className="secondary-button" type="button" disabled={!sessionId || loading || resetting} aria-expanded={deleteConfirmationOpen} onClick={() => { setDeleteError(null); setDeleteConfirmationOpen(true) }}>
            {resetting ? '正在刪除…' : '刪除本次資料'}
          </button>
          {deleteConfirmationOpen && <div className="delete-confirmation" role="dialog" aria-labelledby="delete-confirmation-title" onKeyDown={(event) => { if (event.key === 'Escape') closeDeleteConfirmation() }}>
            <h2 id="delete-confirmation-title">刪除本次資料？</h2>
            <p>將刪除本次對話、摘要、上傳 PDF、研究資料與來源核准。公開官方頁面快取會保留。</p>
            <div className="delete-confirmation-actions">
              <button ref={deleteCancelRef} className="secondary-button" type="button" onClick={closeDeleteConfirmation}>取消刪除</button>
              <button type="button" onClick={() => void deleteAndResetSession()}>確認刪除</button>
            </div>
          </div>}
          {deleteError && <p className="delete-error" role="alert" aria-label="刪除失敗">{deleteError}</p>}
        </div>
      </header>

      <div className="product-layout" key={sessionId ?? 'no-session'}>
        <aside className="workflow-sidebar">
          <div className="sidebar-heading"><span>你的申請流程</span><strong>{steps.filter((step) => step.state === 'complete').length} / 4 前置步驟完成</strong></div>
          <nav aria-label="申請流程" className="workflow-nav">
            {stepDetails.map((detail, index) => {
              const step = steps[index]
              const Icon = detail.icon
              return <button key={detail.id} type="button" className={`step-link step-${step.state} ${activeStep === detail.id ? 'selected' : ''}`} aria-label={`${String(index + 1).padStart(2, '0')} · ${detail.label}${step.state === 'locked' ? '，尚未解鎖' : ''}`} aria-current={activeStep === detail.id ? 'step' : undefined} onClick={() => openStep(detail.id)}>
                <span className="step-icon">{step.state === 'complete' ? <Check size={19} aria-hidden="true" /> : step.state === 'locked' ? <Lock size={17} aria-hidden="true" /> : <Icon size={19} aria-hidden="true" />}</span>
                <span className="step-copy"><strong>{String(index + 1).padStart(2, '0')} · {detail.label}</strong><small>{detail.detail}</small></span>
              </button>
            })}
          </nav>
          <p className="sidebar-help">每一步都可以返回修改。選校或申請資料變動後，請重新查看適配排名。</p>
        </aside>

        <div className="workflow-main">
          <div className="mobile-progress" aria-label="目前進度">第 {workflowIds.indexOf(activeStep) + 1} 步，共 5 步</div>
          <div className="workflow-intro">
            <span className="eyebrow">STEP {String(workflowIds.indexOf(activeStep) + 1).padStart(2, '0')} / 05</span>
            <h1>{stepDetails.find((step) => step.id === activeStep)?.label}</h1>
            <p>{stepDetails.find((step) => step.id === activeStep)?.detail}</p>
          </div>
          {pageError && <p className="page-error" role="alert">{pageError}</p>}
          {resetNotice && <p role="status" aria-label="工作階段已重設">{resetNotice}</p>}

          {activeStep === 'interview' && activeStepStatus.state !== 'locked' && (
            <aside className="privacy-notice interview-privacy" role="note" aria-label="Azure 資料使用說明">
              <strong>作答前請先了解資料如何使用</strong>
              <p>表格中的申請事實直接儲存為本次草稿。對話回答會傳送至 Azure Language 執行 PII／NER；姓名、電話、證件號碼、聯絡方式等直接識別資訊會遮蔽，處理後的偏好文字會傳送至 Foundry Agent。若在對話中提及 GPA 或檢定分數，文字仍可能送至服務；GPA 不會保存為申請事實，也不會用於資格判斷。自動辨識可能漏掉個資。</p>
            </aside>
          )}

          <div id="workflow-content" tabIndex={-1}>
            {activeStepStatus.state === 'locked' && (
              <section className="locked-preview" aria-labelledby="locked-title">
                <div className="locked-icon"><Lock size={24} aria-hidden="true" /></div>
                <h2 id="locked-title">完成前面的步驟後即可開始</h2>
                <p>{activeStepStatus.reason}</p>
                <button type="button" onClick={() => openStep(firstPending.id)}>前往「{stepDetails.find((step) => step.id === firstPending.id)?.label}」<ArrowRight size={17} aria-hidden="true" /></button>
              </section>
            )}

            <div hidden={!(activeStep === 'upload' || activeStep === 'review') || activeStepStatus.state === 'locked'}>
              <DocumentReview sessionId={sessionId} mode={activeStep === 'review' ? 'review' : 'upload'} onReviewedCandidatesChange={setReviewedCandidates} onDocumentsChange={handleDocumentsChange} onUploadStateChange={setUploadRunning} />
            </div>
            <div className="interview-step" hidden={activeStep !== 'interview' || activeStepStatus.state === 'locked'}>
              {advisorState?.intake_mode === 'structured_preferences' && <>
                <AdvisorFactsForm state={advisorState} busy={busy} onSave={saveFacts} onPreview={previewTest} onDirtyChange={setFactsDirty} />
                {factsError && <p role="alert">{factsError}</p>}
              </>}
              <AdvisorInterview sessionId={sessionId} state={advisorState} loading={loading} busy={busy} processing={busyAction === 'turn'} error={turnError || summaryError} onTurn={sendTurn} onConfirm={confirmSummary} onContinue={continueInterview} onRemovePreference={removePreference} onPreferenceItem={(id) => changePreferenceItem(id, 'remove_factor')} onPendingAction={(id, action) => changePreferenceItem(id, action === 'accept' ? 'accept_pending' : action === 'remove' ? 'remove_pending' : 'focus_pending')} onAbandon={abandonPendingTurn} factsDirty={factsDirty} />
            </div>
            {activeStep === 'research' && activeStepStatus.state !== 'locked' && <div className="research-step">
              <ExplorationRanking
                sessionId={sessionId}
                onSelectSchool={selectExplorationSchool}
                onSupplementHomeFacts={openHomeSupplement}
                onSupplementHomeRules={() => openStep('upload')}
                onExplorationStart={rememberResearchDocuments}
              />
            </div>}
            <div className="results-step" hidden={activeStep !== 'results' || activeStepStatus.state === 'locked'}>
              {activeStep === 'results' && activeStepStatus.state !== 'locked' && <SchoolDetail
                sessionId={sessionId}
                schoolId={selectedSchoolId}
                onBackToRanking={returnToExplorationRanking}
                onSelectSchool={selectExplorationSchool}
                onSupplementHomeRules={() => openStep('upload')}
                onSupplementHomeFacts={openHomeSupplement}
              />}
            </div>
          </div>

          {activeStepStatus.state !== 'locked' && (
            <div className="workflow-footer">
              {activeStep !== 'upload' && <button type="button" className="secondary-button" onClick={() => openStep(workflowIds[workflowIds.indexOf(activeStep) - 1])}><ArrowLeft size={17} aria-hidden="true" /> 上一步</button>}
              {activeStep !== 'results' && activeStep !== 'research' && <button type="button" disabled={activeStepStatus.state !== 'complete'} onClick={() => openStep(workflowIds[workflowIds.indexOf(activeStep) + 1])}>下一步 <ArrowRight size={17} aria-hidden="true" /></button>}
              {activeStep === 'research' && <span className="footer-hint">{activeStepStatus.reason ?? '可勾選最多五所學校，確認後進入 Step 5 深入探索。'}</span>}
              {activeStep !== 'research' && activeStepStatus.state === 'current' && <span className="footer-hint">{activeStepStatus.reason}</span>}
            </div>
          )}

          {activeStep !== 'interview' && <aside className="privacy-notice" role="note" aria-label="Azure 資料使用說明">
            <strong>資料如何使用</strong>
            <p>原始回答會傳送至 Azure Language 執行 PII／NER；姓名、電話、證件號碼、聯絡方式等直接識別資訊會遮蔽，學校、科系、學位與一般日期可保留供訪談整理。處理後文字會傳送至 Foundry Agent，當中仍可能包含 GPA 與檢定分數；GPA 不會保存為申請事實，也不會用於資格判斷。自動辨識可能漏掉個資；只有你確認的摘要才可作為後續研究資料。</p>
            <p>資格結果依上傳文件與已確認的校方頁面整理，不代表錄取結果或即時名額保證。</p>
          </aside>}
        </div>
      </div>
    </main>
  )
}
