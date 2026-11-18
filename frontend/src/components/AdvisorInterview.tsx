import { useState, type FormEvent, type KeyboardEvent } from 'react'
import { Check, RotateCcw, Send, SkipForward } from 'lucide-react'

import type { AdvisorHistoryEntry, AdvisorPhase, AdvisorResponse, AdvisorSlot, AdvisorSummaryRequest, AdvisorTurnRequest, PreferenceKey } from '../api/client'
import { AdvisorSummaryMessage } from './AdvisorSummaryMessage'
import { AdvisorAgentMessage } from './AdvisorAgentMessage'

const phaseLabels: Record<AdvisorPhase, string> = {
  intake: '訪談中', review: '等待你確認', research: '研究中',
  follow_up: '資格補問', ready: '資料已整理',
}
const fieldLabels: Record<AdvisorSlot, string> = {
  home_institution: '就讀學校', degree: '學位類別', year: '出發時年級',
  departure_year: '預計出發年份',
  major: '主修科系', grade: 'GPA', grade_scale: 'GPA 滿分制',
  language_tests: '語言檢定', language_levels: '語言級別',
  nationality: '國籍或護照身份', term: '預計交換學期', preferences: '交換偏好',
}
const preferenceLabels: Record<PreferenceKey, string> = {
  destination: '目的地', regional_travel: '鄰近國家', budget: '預算',
  course_interest: '課程興趣', lifestyle: '生活方式', transport: '交通方式',
  other: '其他需求',
}

interface AdvisorInterviewProps {
  state: AdvisorResponse | null
  loading: boolean
  busy: boolean
  processing?: boolean
  error: string | null
  onTurn: (request: AdvisorTurnRequest) => Promise<boolean>
  onConfirm?: (request: AdvisorSummaryRequest) => Promise<boolean>
  onContinue?: () => Promise<boolean>
  onRemovePreference?: (key: PreferenceKey) => Promise<boolean>
  onAbandon?: () => Promise<boolean>
  factsDirty?: boolean
  title?: string
}

export function AdvisorInterview({ state, loading, busy, processing = false, error, onTurn, onConfirm, onContinue, onRemovePreference, onAbandon, factsDirty = false, title = '選校排名考量' }: AdvisorInterviewProps) {
  const [answer, setAnswer] = useState('')
  const [confirmNotice, setConfirmNotice] = useState<string | null>(null)
  const [revisionField, setRevisionField] = useState<AdvisorSlot | null>(null)
  const [revisionPreferenceKey, setRevisionPreferenceKey] = useState<PreferenceKey | null>(null)
  const [showRevisions, setShowRevisions] = useState(false)
  const structured = state?.intake_mode === 'structured_preferences' && title !== '補充資格資料'
  const isQuestionPhase = state?.phase === 'intake' || state?.phase === 'follow_up'
  const failedLegacyQuestion = state?.service_error && !state.confirmed_at && state.phase === 'review' && !state.question
    ? state.history.at(-1)?.question ?? null
    : null
  const history = state?.history ?? []
  const visibleHistory = failedLegacyQuestion ? history.slice(0, -1) : history
  const activeQuestion = revisionPreferenceKey
    ? `請說明新的${preferenceLabels[revisionPreferenceKey]}偏好；這會取代這一類目前全部的項目。`
    : revisionField ? `請告訴我${fieldLabels[revisionField]}需要如何修正。`
    : isQuestionPhase ? state?.question : failedLegacyQuestion
  const showSummary = Boolean(state && (
    state.phase === 'intake' ||
    state.phase === 'review' || state.phase === 'ready' ||
    (state.confirmed_at && state.phase === 'research')
  ))
  const needsConfirmation = Boolean(state && !state.service_error && !state.retry_available && (
    state.phase === 'intake' ||
    (state.phase === 'review' && (!state.confirmed_at || state.pending_confirmation)) ||
    (state.phase === 'ready' && state.pending_confirmation)
  ))
  const canContinue = Boolean(state?.can_continue_interview && onContinue && (
    state.phase === 'review' || (state.phase === 'ready' && state.research_status === 'complete')
  ))
  const canRevise = state?.phase !== 'research' && !(title === '補充資格資料' && state?.phase !== 'follow_up')

  async function submitAnswer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!answer.trim() || !activeQuestion) return
    const request: AdvisorTurnRequest = { answer: answer.trim() }
    if (revisionField) request.revise_field = revisionField
    if (revisionPreferenceKey) {
      request.revise_field = 'preferences'
      request.revise_preference_key = revisionPreferenceKey
    }
    if (await onTurn(request)) {
      setAnswer('')
      setRevisionField(null)
      setRevisionPreferenceKey(null)
      setShowRevisions(false)
    }
  }

  async function confirm() {
    if (!state || !onConfirm) return
    if (revisionField || revisionPreferenceKey) {
      setConfirmNotice('請先完成或取消修正，再確認目前資料。')
      return
    }
    if (factsDirty) {
      setConfirmNotice('申請事實尚未儲存，請先儲存或還原。')
      return
    }
    if (structured && state.draft.facts.language_tests.length === 0) {
      setConfirmNotice('語言檢定為必填，請先在上方表格新增並儲存至少一筆檢定。')
      return
    }
    if (answer.trim()) {
      setConfirmNotice('輸入框還有未送出的文字，請先送出或清空，再確認目前資料。')
      return
    }
    setConfirmNotice(null)
    await onConfirm({
      expected_revision: state.summary_revision,
      expected_turn_count: state.turn_count,
      facts: state.draft.facts,
      preferences: { factors: state.draft.preference_draft.factors.map((factor) => ({ ...factor, confirmed: true })) },
    })
  }

  function startRevision(field: AdvisorSlot) {
    setRevisionField(field)
    setAnswer('')
    setShowRevisions(false)
  }

  function startPreferenceRevision(key: PreferenceKey) {
    setRevisionPreferenceKey(key)
    setRevisionField(null)
    setAnswer('')
    setShowRevisions(false)
  }

  function reviseHistoryEntry(entry: AdvisorHistoryEntry) {
    if (structured) return
    const field = entry.revised_field ?? entry.field
    if (field === 'introduction' || field === 'additional_info') {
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
        <div><h2 id="advisor-interview-heading">{title}</h2><p>{title === '補充資格資料' ? '依已審查的官方條件補充仍缺少的資格資料。' : structured ? '只談選校時在意的排名考量；GPA、檢定與出發年份請在上方表格修改。' : '先說明主修、學位與預計出發的西元年份，再自由補充申請資料與偏好。'}</p></div>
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
              {canRevise && !structured && <button type="button" className="text-button" disabled={busy} onClick={() => reviseHistoryEntry(entry)}>{entry.field === 'introduction' && !entry.revised_field ? '修改自介中的資料' : entry.field === 'additional_info' && !entry.revised_field ? '修改補充的資料' : '修改這項回答'}</button>}
            </div>
          </div>)}
          {showSummary && <AdvisorSummaryMessage state={state} />}
          {activeQuestion && <AdvisorAgentMessage className="advisor-current-question" working={busy || processing}><p>{activeQuestion}</p></AdvisorAgentMessage>}
        </div>

        {structured && state.draft.preference_draft.factors.length > 0 && <div className="advisor-preference-summary" role="group" aria-label="已整理的排名偏好">
          <h3>已整理的排名偏好</h3>
          {([...new Set(state.draft.preference_draft.factors.map((factor) => factor.key))] as PreferenceKey[]).map((key) => <div className="advisor-preference-category" key={key}>
            <div><strong>{preferenceLabels[key]}</strong><p>{state.draft.preference_draft.factors.filter((factor) => factor.key === key).map((factor) => factor.value).join('、')}</p>
              {(key === 'lifestyle' || key === 'transport') && <small>具體設施或服務有有效官方證據時才計分；模糊需求會標示不計分。</small>}
            </div>
            <div className="advisor-preference-actions"><button type="button" className="secondary-button" disabled={busy} onClick={() => startPreferenceRevision(key)}>修改{preferenceLabels[key]}</button>
              {onRemovePreference && <button type="button" className="text-button" disabled={busy} onClick={() => void onRemovePreference(key)}>移除{preferenceLabels[key]}</button>}</div>
          </div>)}
        </div>}
        {structured && state.draft.preference_draft.unresolved.length > 0 && (
          <div className="advisor-preference-summary" role="status">
            {state.draft.preference_draft.unresolved.map((item, index) => (
              <p key={`${item}-${index}`}>待釐清的偏好：{item}。Agent 會接著詢問衡量方式；目前未納入 Step 4 計分。</p>
            ))}
          </div>
        )}

        {state.service_error && <div className="advisor-retry-notice" role="alert">
          <p>{state.service_error.message} 訪談仍停在原題，回答尚未算入完成回合。</p>
          {state.retry_available && <button type="button" className="secondary-button" disabled={busy} onClick={async () => { if (await onTurn({ retry: true })) { setAnswer(''); setRevisionField(null) } }}><RotateCcw size={16} aria-hidden="true" /> 重試上次回答</button>}
          {state.retry_available && onAbandon && <button type="button" className="secondary-button" disabled={busy} onClick={() => void onAbandon()}>放棄未處理的回答</button>}
        </div>}

        {needsConfirmation && <div className="advisor-confirm-actions">
          <button type="button" disabled={busy || Boolean(state.service_error) || !onConfirm} onClick={confirm}><Check size={17} aria-hidden="true" /> 確認目前資料，前往 Step 4</button>
          {!structured && <button type="button" className="secondary-button" disabled={busy} onClick={() => setShowRevisions((current) => !current)}>我要修改</button>}
        </div>}
        {confirmNotice && <p className="advisor-confirm-notice" role="alert">{confirmNotice}</p>}
        {canContinue && <button type="button" className="secondary-button advisor-continue" disabled={busy} onClick={() => void onContinue?.()}>繼續補充</button>}
        {state.can_continue_interview === false && state.phase === 'review' && <p className="advisor-limit-note">已達訪談回合上限。請確認目前整理，或逐欄修正需要更改的資料。</p>}
        {state.can_continue_interview === false && state.phase === 'ready' && <p className="advisor-limit-note">已達訪談回合上限。如需更改資料，仍可逐欄修正。</p>}
        {showSummary && canRevise && state.confirmed_at && !state.pending_confirmation && !structured && <button type="button" className="text-button advisor-edit-confirmed" disabled={busy} onClick={() => setShowRevisions((current) => !current)}>修改已確認的需求</button>}
        {showRevisions && canRevise && !structured && <div className="advisor-revision-choices" role="group" aria-label="選擇要修改的資料">
          <p>想修改哪一項？選擇後直接在對話框告訴我。</p>
          <div className="advisor-revision-buttons">{(Object.keys(fieldLabels) as AdvisorSlot[]).map((field) => <button type="button" className="secondary-button" key={field} disabled={busy} onClick={() => startRevision(field)}>{fieldLabels[field]}</button>)}</div>
        </div>}

        {activeQuestion && <form className="advisor-composer" onSubmit={submitAnswer}>
          {(revisionField || revisionPreferenceKey) && <p className="advisor-revision-prompt">{activeQuestion}</p>}
          <label htmlFor="advisor-answer">{revisionPreferenceKey ? `修正${preferenceLabels[revisionPreferenceKey]}` : revisionField ? `修正${fieldLabels[revisionField]}` : '你的回答'}</label>
          <textarea id="advisor-answer" name="answer" maxLength={4000} value={answer} onChange={(event) => { setAnswer(event.target.value); setConfirmNotice(null) }} onKeyDown={handleKeyDown} placeholder="在這裡回答；可用 ⌘/Ctrl + Enter 送出" required />
          <div className="advisor-composer-actions">
            <button type="submit" disabled={busy || !answer.trim()}><Send size={16} aria-hidden="true" /> {revisionField || revisionPreferenceKey ? '送出修正' : '送出回答'}</button>
            {revisionField || revisionPreferenceKey ? <button type="button" className="secondary-button" disabled={busy} onClick={() => { setRevisionField(null); setRevisionPreferenceKey(null); setAnswer('') }}>取消修正</button>
              : state.question_field !== 'additional_info' && <button type="button" className="secondary-button" disabled={busy} onClick={async () => { if (await onTurn({ skip: true })) setAnswer('') }}><SkipForward size={16} aria-hidden="true" /> 略過此題</button>}
          </div>
          {processing && <p role="status">正在整理你的回答，請稍候…</p>}
        </form>}
        {error && <p role="alert">{error}</p>}
      </>}
    </section>
  )
}

export { fieldLabels as advisorFieldLabels }
