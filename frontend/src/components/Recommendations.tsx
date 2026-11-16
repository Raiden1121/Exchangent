import { useCallback, useEffect, useRef, useState } from 'react'

import {
  documentFileUrl,
  getRecommendations,
  type AdvisorResponse,
  type EvidenceCitation,
  type RecommendationCandidate,
  type RecommendationCheck,
  type RecommendationResponse,
  type ReviewedCandidateSummary,
} from '../api/client'

interface RecommendationsProps {
  sessionId: string | null
  advisorState: AdvisorResponse | null
  reviewedCandidates?: ReviewedCandidateSummary[]
  blockedByDocumentChange?: boolean
}

function citationLink(
  sessionId: string,
  citation: EvidenceCitation,
  fallbackDocumentId?: string,
): { href: string; label: string; external: boolean } | null {
  if (citation.kind === 'home_pdf') {
    const documentId = citation.document_id ?? fallbackDocumentId
    if (!documentId) {
      return null
    }
    return {
      href: documentFileUrl(sessionId, documentId, citation.page),
      label: citation.page ? `${citation.title}，第 ${citation.page} 頁` : citation.title,
      external: true,
    }
  }
  const url = citation.url ?? (citation.kind === 'geo_reference' ? citation.source_archive_url : null)
  if (!url) {
    return null
  }
  return { href: url, label: citation.title, external: true }
}

function checkRows(checks: RecommendationCheck[], prefix = ''): Array<{ id: string; check: RecommendationCheck }> {
  return checks.flatMap((check, index) => {
    const id = `${prefix}${index}`
    return [{ id, check }, ...checkRows(check.subchecks, `${id}.`)]
  })
}

function CandidateCard({
  sessionId,
  candidate,
  documentId,
}: {
  sessionId: string
  candidate: RecommendationCandidate
  documentId?: string
}) {
  const checkItems = checkRows(candidate.checks)
  return (
    <article className={`recommendation-card recommendation-${candidate.status}`} aria-label={`${candidate.school}：${candidate.program}`}>
      <header className="recommendation-card-heading">
        <div>
          <h4>{candidate.school}</h4>
          <p>{candidate.program} · {candidate.country}</p>
        </div>
        {candidate.rank !== null && <span className="rank-badge">第 {candidate.rank} 名</span>}
      </header>

      {candidate.score !== null && <p>偏好符合度：{Math.round(candidate.score * 100)}%</p>}
      {candidate.reasons.length > 0 && (
        <div className="recommendation-reasons">
          <h5>判斷說明</h5>
          <ul>{candidate.reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul>
        </div>
      )}

      {checkItems.length > 0 && (
        <details className="recommendation-details">
          <summary>查看資格規則核對（{checkItems.length}）</summary>
          <ul className="requirement-checks">
            {checkItems.map(({ id, check }) => (
              <li key={id}>
                <strong>{check.requirement.field ?? '條件群組'}：{check.status === 'met' ? '符合' : check.status === 'unmet' ? '未符合' : '未知'}</strong>
                <span>{check.reason}</span>
                {check.reference_url && <a href={check.reference_url} target="_blank" rel="noreferrer">
                  CEFR 對照來源（{check.reference_version ?? '參考資料'}）
                </a>}
                <span>{check.requirement.evidence.title}{check.requirement.evidence.page ? `，第 ${check.requirement.evidence.page} 頁` : ''}</span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {candidate.missing_fields.length > 0 && (
        <div className="missing-fields">
          <h5>需要補充的資料</h5>
          <ul>{candidate.missing_fields.map((field, index) => <li key={`${field.field}-${index}`}>{field.question}</li>)}</ul>
        </div>
      )}

      {candidate.needed_evidence.length > 0 && (
        <div className="needed-evidence">
          <h5>尚缺來源證據</h5>
          <ul>
            {candidate.needed_evidence.map((item) => (
              <li key={`${item.source_id}-${item.status}`}>
                <strong>{item.side === 'home' ? '本校' : '主辦校'}：{item.message}</strong>
                {item.url && <a href={item.url} target="_blank" rel="noreferrer">查看來源</a>}
                {item.fetched_at && <span>擷取日期：{item.fetched_at.slice(0, 10)}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}

      {candidate.preference_matches.length > 0 && (
        <div className="preference-matches">
          <h5>已確認偏好</h5>
          <ul>
            {candidate.preference_matches.map((match, index) => (
              <li key={`${match.key}-${index}`}>
                <strong>{match.key === 'regional_travel' ? '鄰近國家' : match.key}：{match.status === 'matched' ? '符合' : match.status === 'not_matched' ? '未符合' : match.status === 'unknown' ? '未知' : '未計分'}</strong>
                {match.key === 'regional_travel' && <span className="proxy-label">鄰接近似訊號</span>}
                <p>{match.explanation}</p>
                {match.key === 'regional_travel' && <p className="proxy-disclaimer">依公開的陸地鄰接資料估算；不代表交通時間、航線或入境可行性。</p>}
                {match.citations.map((citation, citationIndex) => {
                  const link = citationLink(sessionId, citation, documentId)
                  return link ? (
                    <a key={`${citation.title}-${citationIndex}`} href={link.href} target="_blank" rel="noreferrer">{link.label}</a>
                  ) : null
                })}
              </li>
            ))}
          </ul>
        </div>
      )}

      {candidate.sources.length > 0 && (
        <details className="recommendation-details">
          <summary>查看引用來源（{candidate.sources.length}）</summary>
          <ul className="recommendation-sources">
            {candidate.sources.map((source, index) => {
              const link = citationLink(sessionId, source, source.document_id ?? documentId)
              return (
                <li key={`${source.kind}-${source.title}-${index}`}>
                  <strong>{source.kind === 'home_pdf' ? '本校 PDF' : source.kind === 'host_web' ? '主辦校網頁' : '地理參考資料'}</strong>
                  {link ? <a href={link.href} target="_blank" rel="noreferrer">{link.label}</a> : <span>{source.title}</span>}
                  {source.fetched_at && <span>擷取日期：{source.fetched_at.slice(0, 10)}</span>}
                  <blockquote>{source.excerpt}</blockquote>
                </li>
              )
            })}
          </ul>
        </details>
      )}
    </article>
  )
}

function CandidateGroup({
  title,
  candidates,
  sessionId,
  documentsByCandidate,
}: {
  title: string
  candidates: RecommendationCandidate[]
  sessionId: string
  documentsByCandidate: Map<string, string>
}) {
  return (
    <section className="recommendation-group" aria-label={title}>
      <h3>{title}</h3>
      {candidates.length === 0 ? <p>目前沒有學校列在此分類。</p> : (
        <div className="recommendation-list">
          {candidates.map((candidate) => (
            <CandidateCard
              key={candidate.candidate_id}
              sessionId={sessionId}
              candidate={candidate}
              documentId={documentsByCandidate.get(candidate.candidate_id)}
            />
          ))}
        </div>
      )}
    </section>
  )
}

export function Recommendations({
  sessionId,
  advisorState,
  reviewedCandidates = [],
  blockedByDocumentChange = false,
}: RecommendationsProps) {
  const [response, setResponse] = useState<RecommendationResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [refreshNumber, setRefreshNumber] = useState(0)
  const requestEpoch = useRef(0)
  const confirmed = Boolean(
    advisorState?.confirmed_at &&
      advisorState.confirmed_facts &&
      advisorState.confirmed_preferences &&
      typeof advisorState.confirmed_revision === 'number' &&
      advisorState.confirmed_revision === advisorState.summary_revision &&
      !advisorState.pending_confirmation,
  )
  const ready = Boolean(
    sessionId &&
      confirmed &&
      advisorState?.phase === 'ready' &&
      advisorState.research_status === 'complete' &&
      !blockedByDocumentChange,
  )
  const documentsByCandidate = new Map(
    reviewedCandidates.map((candidate) => [candidate.id, candidate.document_id]),
  )

  const load = useCallback(async () => {
    if (!sessionId || !ready) {
      return
    }
    const epoch = ++requestEpoch.current
    setLoading(true)
    setError(null)
    const result = await getRecommendations(sessionId)
    if (epoch !== requestEpoch.current) {
      return
    }
    setLoading(false)
    if (!result.ok) {
      setError(result.error.kind === 'http' && result.error.status === 409
        ? '摘要、補問或研究版本已更新，請完成目前步驟後再取得推薦。'
        : '目前無法取得推薦結果，請稍後重試。')
      return
    }
    setResponse(result.data)
  }, [ready, sessionId])

  useEffect(() => {
    setResponse(null)
    setError(null)
    if (!ready) {
      requestEpoch.current += 1
      setLoading(false)
      return
    }
    void load()
    return () => {
      requestEpoch.current += 1
    }
  }, [advisorState?.summary_revision, advisorState?.phase, advisorState?.research_status, ready, refreshNumber, load])

  return (
    <section className="recommendations-panel" aria-labelledby="recommendations-heading">
      <h2 id="recommendations-heading">推薦結果</h2>
      {blockedByDocumentChange && <p className="research-gap" role="status">學校核對資料已變更，請重新查找官方資訊後再查看推薦。</p>}
      {!ready && <p role="status">完成摘要確認、官方資料研究與資格補問後，這裡會列出分組推薦。</p>}
      {loading && <p role="status">正在依據目前摘要與已核准來源計算推薦…</p>}
      {error && <p role="alert">{error}</p>}
      {ready && (
        <button type="button" className="secondary-button" disabled={loading} onClick={() => setRefreshNumber((value) => value + 1)}>
          重新取得推薦
        </button>
      )}
      {response && sessionId && (
        <div className="recommendation-results" aria-live="polite">
          {response.partial && <p className="inline-notice" role="status">結果包含未知條件或來源提醒，請查看各校缺少的資料。</p>}
          {response.warnings.map((warning) => <p className="research-gap" key={warning.code}>{warning.message}</p>)}
          <CandidateGroup title="符合資格" candidates={[...response.eligible].sort((a, b) => (a.rank ?? Number.MAX_SAFE_INTEGER) - (b.rank ?? Number.MAX_SAFE_INTEGER))} sessionId={sessionId} documentsByCandidate={documentsByCandidate} />
          <CandidateGroup title="資料不足，尚無法判定" candidates={response.unknown} sessionId={sessionId} documentsByCandidate={documentsByCandidate} />
          <CandidateGroup title="不符合資格" candidates={response.ineligible} sessionId={sessionId} documentsByCandidate={documentsByCandidate} />
          <p className="evaluated-at">評估時間：{response.evaluated_at}</p>
        </div>
      )}
    </section>
  )
}
