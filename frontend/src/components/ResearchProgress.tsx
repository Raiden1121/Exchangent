import { useEffect, useMemo, useRef, useState } from 'react'
import { ThinkingOrb } from 'thinking-orbs'

import {
  decideCandidateSource,
  getResearchJob,
  startResearch,
  type AdvisorResponse,
  type ResearchJob,
  type ReviewedCandidateSummary,
} from '../api/client'
import { advisorFieldLabels } from './AdvisorInterview'

interface ResearchProgressProps {
  sessionId: string | null
  advisorState: AdvisorResponse | null
  reviewedCandidates: ReviewedCandidateSummary[]
  onAdvisorStateRefresh: () => Promise<void>
  onResearchStart?: () => void
  documentsChanged?: boolean
}

const stepLabels: Record<string, string> = {
  cache_hit: '使用快取',
  refetch: '重新讀取過期來源',
  search: '搜尋官方來源',
  official_url_read: '讀取核對清單中的官方網址',
}

function fetchedDate(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return value
  }
  return new Intl.DateTimeFormat('zh-TW', {
    dateStyle: 'medium',
    timeZone: 'Asia/Taipei',
  }).format(date)
}

function isFinished(job: ResearchJob): boolean {
  return !['queued', 'running'].includes(job.status)
}

export function ResearchProgress({
  sessionId,
  advisorState,
  reviewedCandidates,
  onAdvisorStateRefresh,
  onResearchStart,
  documentsChanged = false,
}: ResearchProgressProps) {
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set())
  const [job, setJob] = useState<ResearchJob | null>(null)
  const [jobId, setJobId] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [decidingSource, setDecidingSource] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const refreshCallback = useRef(onAdvisorStateRefresh)
  const candidatesById = useMemo(
    () => new Map(reviewedCandidates.map((candidate) => [candidate.id, candidate])),
    [reviewedCandidates],
  )
  const candidateSignature = reviewedCandidates.map((candidate) => candidate.id).join('\u0000')

  useEffect(() => {
    setJob(null)
    setJobId(sessionId ? window.sessionStorage.getItem(`exangent.researchJob.${sessionId}`) : null)
  }, [sessionId])

  useEffect(() => {
    if (advisorState?.research_status !== 'stale') return
    setJob(null)
    setJobId(null)
    if (sessionId) window.sessionStorage.removeItem(`exangent.researchJob.${sessionId}`)
  }, [advisorState?.research_status, sessionId])

  useEffect(() => {
    refreshCallback.current = onAdvisorStateRefresh
  }, [onAdvisorStateRefresh])

  useEffect(() => {
    setSelectedIds(new Set(reviewedCandidates.map((candidate) => candidate.id)))
  }, [candidateSignature])

  useEffect(() => {
    if (!sessionId || !jobId) {
      return
    }
    const activeSessionId = sessionId
    const activeJobId = jobId
    let active = true
    let timeout: ReturnType<typeof setTimeout> | undefined

    async function poll() {
      const result = await getResearchJob(activeSessionId, activeJobId)
      if (!active) {
        return
      }
      if (!result.ok) {
        setError('無法讀取研究進度，請稍後重試。')
        setJobId(null)
        return
      }
      setJob(result.data)
      setError(null)
      if (!isFinished(result.data)) {
        timeout = setTimeout(() => void poll(), 1200)
        return
      }
      setJobId(null)
      if (result.data.status !== 'awaiting_approval') {
        await refreshCallback.current()
      }
    }

    void poll()
    return () => {
      active = false
      if (timeout !== undefined) {
        clearTimeout(timeout)
      }
    }
  }, [sessionId, jobId])

  const summaryConfirmed = Boolean(
    advisorState?.confirmed_at &&
      advisorState.confirmed_facts &&
      advisorState.confirmed_preferences &&
      !advisorState.pending_confirmation &&
      typeof advisorState.confirmed_revision === 'number' &&
      advisorState.confirmed_revision === advisorState.summary_revision,
  )
  const followUpPending = advisorState?.phase === 'follow_up' || advisorState?.phase === 'intake'
  const researchRunning =
    advisorState?.phase === 'research' && advisorState.research_status === 'running'
  const canStart = Boolean(
    sessionId &&
      summaryConfirmed &&
      reviewedCandidates.length > 0 &&
      !followUpPending &&
      !researchRunning &&
      !starting &&
      !jobId,
  )
  const showFollowUp = Boolean(
    job?.phase === 'follow_up' && advisorState?.phase !== 'ready',
  )
  const followUpField = job?.missing_fields[0]

  function toggleCandidate(candidateId: string, checked: boolean) {
    setSelectedIds((current) => {
      const next = new Set(current)
      if (checked) {
        next.add(candidateId)
      } else {
        next.delete(candidateId)
      }
      return next
    })
  }

  async function beginResearch() {
    if (!sessionId || !canStart || selectedIds.size === 0) {
      return
    }
    setStarting(true)
    setError(null)
    setNotice(null)
    setJob(null)
    const result = await startResearch(sessionId, [...selectedIds])
    setStarting(false)
    if (!result.ok) {
      setError('研究無法啟動。請確認摘要與已核對清單仍是目前版本。')
      return
    }
    if (result.data.status === 'narrowing_required') {
      setNotice(result.data.question)
      return
    }
    setJobId(result.data.job_id)
    window.sessionStorage.setItem(`exangent.researchJob.${sessionId}`, result.data.job_id)
    onResearchStart?.()
    setNotice('研究工作已排入佇列，正在讀取進度。')
  }

  async function decideSource(
    candidateId: string,
    canonicalUrl: string,
    decision: 'approve' | 'reject',
  ) {
    if (!sessionId || !job) {
      return
    }
    const requestKey = `${candidateId}:${canonicalUrl}`
    setDecidingSource(requestKey)
    setError(null)
    const decisionResult = await decideCandidateSource(
      sessionId,
      candidateId,
      canonicalUrl,
      decision,
    )
    if (!decisionResult.ok) {
      setError('來源決定未能儲存，請重新載入研究進度後再試。')
      setDecidingSource(null)
      return
    }
    const refreshed = await getResearchJob(sessionId, job.job_id)
    setDecidingSource(null)
    if (!refreshed.ok) {
      setError('來源決定已送出，但無法重新讀取研究進度。')
      return
    }
    setJob(refreshed.data)
    if (refreshed.data.status !== 'awaiting_approval') {
      await refreshCallback.current()
    }
  }

  return (
    <section className="research-panel" aria-labelledby="research-heading">
      <h2 id="research-heading">官方資料研究</h2>
      {!summaryConfirmed && (
        <p role="status">請先確認申請者摘要，才可開始主辦校研究。</p>
      )}
      {summaryConfirmed && reviewedCandidates.length === 0 && (
        <p role="status">請先核對並儲存至少一列合作校清單。</p>
      )}
      {followUpPending && (
        <p role="status">請先在訪談區回答或略過目前的一題資格補問，再查看推薦。</p>
      )}
      {(advisorState?.research_status === 'stale' || documentsChanged) && (
        <p className="research-gap" role="status">{documentsChanged ? '核對後的學校資料已變更。請重新研究，更新官網來源與推薦。' : '已確認的申請資料已變更。請重新研究，更新資格判斷。'}</p>
      )}
      {reviewedCandidates.length > 0 && (
        <fieldset className="research-candidate-list" disabled={starting || Boolean(jobId)}>
          <legend>選擇要研究的已核對學校／方案</legend>
          {reviewedCandidates.map((candidate) => (
            <label className="checkbox-label" key={candidate.id}>
              <input
                type="checkbox"
                checked={selectedIds.has(candidate.id)}
                onChange={(event) => toggleCandidate(candidate.id, event.currentTarget.checked)}
              />
              <span>{candidate.name}（{candidate.country} · {candidate.program}）</span>
            </label>
          ))}
        </fieldset>
      )}
      <div className="button-row">
        <button
          type="button"
          disabled={!canStart || selectedIds.size === 0}
          onClick={() => void beginResearch()}
        >
          {starting ? '啟動研究中…' : job || advisorState?.research_status === 'complete' ? '重新研究' : '開始研究'}
        </button>
        <span>{selectedIds.size} 個方案已選取</span>
      </div>
      {notice && <p className="inline-notice" role="status">{notice}</p>}
      {(starting || jobId) && <div className="ai-progress" role="status"><ThinkingOrb state="searching" size={32} aria-hidden="true" /><span>{starting ? '正在啟動官方資料研究…' : '正在查找與整理官方資料，進度會持續更新。'}</span></div>}
      {error && <p className="page-error" role="alert">{error}</p>}

      {job && !documentsChanged && (
        <div className="research-results" aria-live="polite">
          <div className="research-job-heading">
            <strong>{job.message}</strong>
            <span>{job.progress} / {job.total}</span>
          </div>
          <progress aria-label="研究進度" max={Math.max(job.total, 1)} value={job.progress} />
          <dl className="source-coverage">
            <div><dt>可用來源</dt><dd>{job.source_coverage.ready}</dd></div>
            <div><dt>待確認來源</dt><dd>{job.source_coverage.awaiting_approval}</dd></div>
            <div><dt>失敗</dt><dd>{job.source_coverage.failed}</dd></div>
            <div><dt>過期</dt><dd>{job.source_coverage.stale}</dd></div>
          </dl>

          {showFollowUp && (advisorState?.phase === 'follow_up' ? advisorState.question : followUpField?.question) && (
            <p className="follow-up-prompt">
              {advisorState?.phase === 'follow_up' ? advisorState.question : followUpField?.question}
              {advisorState?.phase === 'follow_up' && advisorState.question_field && advisorState.question_field !== 'introduction' && advisorState.question_field !== 'additional_info' && (
                <span>（補充{advisorFieldLabels[advisorState.question_field]}）</span>
              )}
              {followUpField?.candidate_id && candidatesById.has(followUpField.candidate_id) && (
                <span>（{candidatesById.get(followUpField.candidate_id)?.name}）</span>
              )}
            </p>
          )}
          {showFollowUp && (
            <p role="status">請在上方訪談區回答這一題，或選擇「略過此題」；更新後系統才會列出推薦。</p>
          )}

          <div className="research-outcomes">
            {job.outcomes.map((outcome) => {
              const candidate = candidatesById.get(outcome.candidate_id)
              const title = candidate?.name ?? outcome.candidate_id
              return (
                <article className="research-outcome" key={outcome.candidate_id} aria-label={title}>
                  <h3>{title}</h3>
                  <p className={`research-status research-status-${outcome.status}`}>
                    {outcome.status === 'ready' ? '來源可供判斷' :
                      outcome.status === 'awaiting_approval' ? '等待來源核准' :
                        outcome.status === 'stale' ? '來源已過期' : '研究失敗'}
                  </p>
                  {outcome.research_steps && outcome.research_steps.length > 0 && (
                    <ul className="research-steps" aria-label="研究步驟">
                      {outcome.research_steps.map((step, index) => (
                        <li key={`${step}-${index}`}>{stepLabels[step] ?? step}</li>
                      ))}
                    </ul>
                  )}
                  {outcome.sources.map((source) => (
                    <div className="research-source" key={`${source.canonical_url}-${source.page_id ?? ''}`}>
                      <a href={source.canonical_url} target="_blank" rel="noreferrer">
                        {source.title}
                      </a>
                      <p>擷取日期：{fetchedDate(source.fetched_at)} · {source.freshness === 'fresh' ? '目前有效' : source.freshness === 'expired' ? '已過期' : '新鮮度未知'}</p>
                      {source.approval_status === 'pending' && (
                        <div className="button-row">
                          <button
                            type="button"
                            disabled={Boolean(decidingSource)}
                            onClick={() => void decideSource(outcome.candidate_id, source.canonical_url, 'approve')}
                          >
                            {decidingSource === `${outcome.candidate_id}:${source.canonical_url}` ? '儲存中…' : `核准此來源：${source.title}`}
                          </button>
                          <button
                            type="button"
                            className="secondary-button"
                            disabled={Boolean(decidingSource)}
                            onClick={() => void decideSource(outcome.candidate_id, source.canonical_url, 'reject')}
                          >
                            拒絕此來源：{source.title}
                          </button>
                        </div>
                      )}
                      {source.approval_status === 'approved' && <p className="success-message">此 session 已核准來源。</p>}
                      {source.approval_status === 'rejected' && <p className="uncertainty">此來源已拒絕，內容不會用於資格判斷。</p>}
                    </div>
                  ))}
                  {outcome.errors.map((item, index) => (
                    <p className="research-gap" key={`${item.code}-${index}`}>{item.message}</p>
                  ))}
                  {outcome.sources.some((source) => source.freshness === 'expired') && (
                    <p className="research-gap">來源過期，需要重新讀取官方資訊。</p>
                  )}
                </article>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
