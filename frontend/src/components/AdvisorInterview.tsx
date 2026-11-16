import { useState, type FormEvent } from 'react'

import type {
  AdvisorPhase,
  AdvisorResponse,
  AdvisorSlot,
  AdvisorTurnRequest,
} from '../api/client'

const phaseLabels: Record<AdvisorPhase, string> = {
  intake: '訪談中',
  review: '待確認摘要',
  research: '研究中',
  follow_up: '資格補問',
  ready: '已完成訪談',
}

const fieldLabels: Record<AdvisorSlot, string> = {
  home_institution: '就讀學校',
  degree: '學位類別',
  year: '出發時年級',
  major: '主修科系',
  grade: 'GPA',
  grade_scale: 'GPA 滿分制',
  language_tests: '語言檢定',
  language_levels: 'CEFR 語言級別',
  nationality: '國籍或護照身份',
  term: '預計交換學期',
  preferences: '偏好',
}

interface AdvisorInterviewProps {
  state: AdvisorResponse | null
  loading: boolean
  busy: boolean
  processing?: boolean
  error: string | null
  onTurn: (request: AdvisorTurnRequest) => Promise<boolean>
  title?: string
}

export function AdvisorInterview({
  state,
  loading,
  busy,
  processing = false,
  error,
  onTurn,
  title = '交換目標訪談',
}: AdvisorInterviewProps) {
  const [answer, setAnswer] = useState('')
  const [revisionField, setRevisionField] = useState<AdvisorSlot | null>(null)

  async function submitAnswer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!answer.trim() || !state?.question) {
      return
    }

    const request: AdvisorTurnRequest = { answer: answer.trim() }
    if (revisionField) {
      request.revise_field = revisionField
    }
    if (await onTurn(request)) {
      setAnswer('')
      setRevisionField(null)
    }
  }

  async function skipQuestion() {
    if (await onTurn({ skip: true })) {
      setAnswer('')
      setRevisionField(null)
    }
  }

  function chooseRevision(entry: AdvisorResponse['history'][number]) {
    setRevisionField(entry.revised_field ?? entry.field)
    setAnswer('')
  }

  const canAnswer =
    state !== null &&
    (state.phase === 'intake' || state.phase === 'follow_up') &&
    Boolean(state.question)

  return (
    <section aria-labelledby="advisor-interview-heading">
      <h2 id="advisor-interview-heading">{title}</h2>
      {loading && <p role="status">正在載入本次訪談…</p>}
      {!loading && !state && <p role="status">目前沒有可顯示的訪談。</p>}
      {state && (
        <>
          <p className="phase-badge">狀態：{phaseLabels[state.phase]}</p>
          {state.service_error && (
            <p className="inline-notice" role="status">
              {state.service_error.message} 已保留可編輯的摘要草稿。
            </p>
          )}
          {state.unresolved.length > 0 && (
            <p className="unresolved" role="status">
              尚未提供：
              {state.unresolved
                .map((field) => fieldLabels[field as AdvisorSlot] ?? field)
                .join('、')}
            </p>
          )}

          {canAnswer && state.question ? (
            <>
              <h3>
                {revisionField
                  ? `修改：${fieldLabels[revisionField]}`
                  : state.question}
              </h3>
              {revisionField && (
                <p className="inline-notice" role="status">
                  目前待回答：{state.question}
                </p>
              )}
              {processing && <p role="status">正在處理回答，請稍候…</p>}
              <form onSubmit={submitAnswer}>
                <label htmlFor="advisor-answer">
                  {revisionField
                    ? `修改${fieldLabels[revisionField]}`
                    : '回答'}
                </label>
                <textarea
                  id="advisor-answer"
                  name="answer"
                  maxLength={4000}
                  value={answer}
                  onChange={(event) => setAnswer(event.target.value)}
                  placeholder={
                    revisionField ? '請重新輸入完整修正內容' : '輸入你的回答'
                  }
                  required
                />
                <div className="button-row">
                  <button type="submit" disabled={busy || !answer.trim()}>
                    {revisionField ? '送出修正' : '送出回答'}
                  </button>
                  {revisionField ? (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      onClick={() => {
                        setRevisionField(null)
                        setAnswer('')
                      }}
                    >
                      取消修正
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={busy}
                      onClick={skipQuestion}
                    >
                      略過此題
                    </button>
                  )}
                </div>
              </form>
              {state.history.length > 0 && (
                <details className="interview-history">
                  <summary>查看已回答問題</summary>
                  <ol>
                    {state.history.map((entry, index) => (
                      <li key={`${entry.field}-${index}`}>
                        <p>
                          {entry.revised_field
                            ? `修正：${fieldLabels[entry.revised_field]}`
                            : entry.question}
                        </p>
                        {entry.revised_field && <p>原題：{entry.question}</p>}
                        <p>
                          {entry.skipped
                            ? '已略過'
                            : entry.redacted_answer
                              ? `回答內容（已遮蔽）：${entry.redacted_answer}`
                              : '回答已遮蔽'}
                        </p>
                        <button
                          type="button"
                          className="text-button"
                          disabled={busy}
                          onClick={() => chooseRevision(entry)}
                        >
                          {entry.revised_field ? '再次修改' : '修改'}
                          {fieldLabels[entry.revised_field ?? entry.field]}
                        </button>
                      </li>
                    ))}
                  </ol>
                </details>
              )}
            </>
          ) : (
            <p role="status">
              {state.phase === 'review'
                ? '訪談完成。請檢查並確認下方摘要。'
                : state.phase === 'ready'
                  ? '必要補問已結束，請檢查下方摘要。'
                  : '目前沒有待回答的問題。'}
            </p>
          )}
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}

export { fieldLabels as advisorFieldLabels }
