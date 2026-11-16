import { useState, type FormEvent, type KeyboardEvent } from 'react'
import { Check, RotateCcw, Send, SkipForward } from 'lucide-react'

import type { AdvisorHistoryEntry, AdvisorPhase, AdvisorResponse, AdvisorSlot, AdvisorSummaryRequest, AdvisorTurnRequest } from '../api/client'
import { AdvisorSummaryMessage } from './AdvisorSummaryMessage'
import { AdvisorAgentMessage } from './AdvisorAgentMessage'

const phaseLabels: Record<AdvisorPhase, string> = {
  intake: '訪談中', review: '等待你確認', research: '研究中',
  follow_up: '資格補問', ready: '資料已整理',
}
const fieldLabels: Record<AdvisorSlot, string> = {
  home_institution: '就讀學校', degree: '學位類別', year: '出發時年級',
  major: '主修科系', grade: 'GPA', grade_scale: 'GPA 滿分制',
  language_tests: '語言檢定', language_levels: '語言級別',
  nationality: '國籍或護照身份', term: '預計交換學期', preferences: '交換偏好',
}

interface AdvisorInterviewProps {
  state: AdvisorResponse | null
  loading: boolean
  busy: boolean
  processing?: boolean
  error: string | null
  onTurn: (request: AdvisorTurnRequest) => Promise<boolean>
  onConfirm?: (request: AdvisorSummaryRequest) => Promise<boolean>
  title?: string
}

export function AdvisorInterview({ state, loading, busy, processing = false, error, onTurn, onConfirm, title = '交換目標訪談' }: AdvisorInterviewProps) {
  const [answer, setAnswer] = useState('')
  const [revisionField, setRevisionField] = useState<AdvisorSlot | null>(null)
  const [showRevisions, setShowRevisions] = useState(false)
  const isQuestionPhase = state?.phase === 'intake' || state?.phase === 'follow_up'
  const failedLegacyQuestion = state?.service_error && !state.confirmed_at && state.phase === 'review' && !state.question
    ? state.history.at(-1)?.question ?? null
    : null
  const history = state?.history ?? []
  const visibleHistory = failedLegacyQuestion ? history.slice(0, -1) : history
  const activeQuestion = revisionField
    ? `請告訴我${fieldLabels[revisionField]}需要如何修正。`
    : isQuestionPhase ? state?.question : failedLegacyQuestion
  const showSummary = Boolean(state && !state.service_error && (state.phase === 'review' || state.phase === 'ready' || (state.confirmed_at && state.phase === 'research')))
  const needsConfirmation = Boolean(state && !state.service_error && (state.pending_confirmation || (state.phase === 'review' && !state.confirmed_at)) && (state.phase === 'review' || state.phase === 'ready'))

  async function submitAnswer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!answer.trim() || !activeQuestion) return
    const request: AdvisorTurnRequest = { answer: answer.trim() }
    if (revisionField) request.revise_field = revisionField
    if (await onTurn(request)) {
      setAnswer('')
      setRevisionField(null)
      setShowRevisions(false)
    }
  }

  async function confirm() {
    if (!state || !onConfirm) return
    await onConfirm({
      expected_revision: state.summary_revision,
      facts: state.draft.facts,
      preferences: { factors: state.draft.preference_draft.factors.map((factor) => ({ ...factor, confirmed: true })) },
    })
  }

  function startRevision(field: AdvisorSlot) {
    setRevisionField(field)
    setAnswer('')
    setShowRevisions(false)
  }

  function reviseHistoryEntry(entry: AdvisorHistoryEntry) {
    const field = entry.revised_field ?? entry.field
    if (field === 'introduction') {
      setRevisionField(null)
      setAnswer('')
      setShowRevisions(true)
      return
    }
    startRevision(field)
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault()
      event.currentTarget.form?.requestSubmit()
    }
  }

  return (
    <section className="advisor-chat" aria-labelledby="advisor-interview-heading">
      <div className="advisor-chat-heading">
        <div><h2 id="advisor-interview-heading">{title}</h2><p>先介紹自己，再補充缺少的資料；最後一起確認需求。</p></div>
        {state && <span className="phase-badge">{state.service_error ? '等候重試' : phaseLabels[state.phase]}</span>}
      </div>
      {loading && <p role="status">正在載入本次訪談…</p>}
      {!loading && !state && <p role="status">目前沒有可顯示的訪談。</p>}
      {state && <>
        <div className="advisor-chat-log" role="log" aria-label="申請訪談對話" aria-live="polite">
          {visibleHistory.map((entry, index) => <div className="advisor-chat-exchange" key={`${entry.field}-${index}`}>
            <AdvisorAgentMessage><p>{entry.question}</p></AdvisorAgentMessage>
            <div className="advisor-message advisor-message-user">
              <p className="advisor-message-label">你</p><p>{entry.skipped ? '已略過這題' : entry.redacted_answer || '回答已遮蔽'}</p>
              <button type="button" className="text-button" disabled={busy} onClick={() => reviseHistoryEntry(entry)}>{entry.field === 'introduction' && !entry.revised_field ? '修改自介中的資料' : '修改這項回答'}</button>
            </div>
          </div>)}
          {showSummary && <AdvisorSummaryMessage state={state} />}
          {!showSummary && activeQuestion && <AdvisorAgentMessage className="advisor-current-question" working={busy || processing}><p>{activeQuestion}</p></AdvisorAgentMessage>}
        </div>

        {state.service_error && <div className="advisor-retry-notice" role="alert">
          <p>{state.service_error.message} 訪談仍停在原題，回答尚未算入完成回合。</p>
          {state.retry_available && <button type="button" className="secondary-button" disabled={busy} onClick={async () => { if (await onTurn({ retry: true })) { setAnswer(''); setRevisionField(null) } }}><RotateCcw size={16} aria-hidden="true" /> 重試上次回答</button>}
        </div>}

        {needsConfirmation && <div className="advisor-confirm-actions">
          <button type="button" disabled={busy || Boolean(state.service_error) || !onConfirm} onClick={confirm}><Check size={17} aria-hidden="true" /> 確認需求，繼續查官網</button>
          <button type="button" className="secondary-button" disabled={busy} onClick={() => setShowRevisions((current) => !current)}>我要修改</button>
        </div>}
        {showSummary && state.confirmed_at && !state.pending_confirmation && <button type="button" className="text-button advisor-edit-confirmed" disabled={busy} onClick={() => setShowRevisions((current) => !current)}>修改已確認的需求</button>}
        {showRevisions && <div className="advisor-revision-choices" aria-label="選擇要修改的資料">
          <p>想修改哪一項？選擇後直接在對話框告訴我。</p>
          <div className="advisor-revision-buttons">{(Object.keys(fieldLabels) as AdvisorSlot[]).map((field) => <button type="button" className="secondary-button" key={field} disabled={busy} onClick={() => startRevision(field)}>{fieldLabels[field]}</button>)}</div>
        </div>}

        {activeQuestion && <form className="advisor-composer" onSubmit={submitAnswer}>
          {revisionField && <p className="advisor-revision-prompt">{activeQuestion}</p>}
          <label htmlFor="advisor-answer">{revisionField ? `修正${fieldLabels[revisionField]}` : '你的回答'}</label>
          <textarea id="advisor-answer" name="answer" maxLength={4000} value={answer} onChange={(event) => setAnswer(event.target.value)} onKeyDown={handleKeyDown} placeholder="在這裡回答；可用 ⌘/Ctrl + Enter 送出" required />
          <div className="advisor-composer-actions">
            <button type="submit" disabled={busy || !answer.trim()}><Send size={16} aria-hidden="true" /> {revisionField ? '送出修正' : '送出回答'}</button>
            {revisionField ? <button type="button" className="secondary-button" disabled={busy} onClick={() => { setRevisionField(null); setAnswer('') }}>取消修正</button>
              : <button type="button" className="secondary-button" disabled={busy} onClick={async () => { if (await onTurn({ skip: true })) setAnswer('') }}><SkipForward size={16} aria-hidden="true" /> 略過此題</button>}
          </div>
          {processing && <p role="status">正在整理你的回答，請稍候…</p>}
        </form>}
        {error && <p role="alert">{error}</p>}
      </>}
    </section>
  )
}

export { fieldLabels as advisorFieldLabels }
