import { useEffect, useState, type FormEvent } from 'react'

import {
  askQuestion,
  documentFileUrl,
  type QuestionResponse,
  type ReviewedCandidateSummary,
} from '../api/client'

interface ChatProps {
  sessionId: string | null
  reviewedCandidates: ReviewedCandidateSummary[]
}

interface AnswerTurn {
  question: string
  response: QuestionResponse
}

function citationHref(
  sessionId: string,
  citation: QuestionResponse['citations'][number],
  candidatesById: Map<string, ReviewedCandidateSummary>,
): { href: string; label: string } | null {
  if (citation.kind === 'home_pdf') {
    const documentId = citation.document_id ??
      (citation.candidate_id ? candidatesById.get(citation.candidate_id)?.document_id : undefined)
    if (!documentId) {
      return null
    }
    return {
      href: documentFileUrl(sessionId, documentId, citation.page),
      label: citation.page ? `${citation.title}，第 ${citation.page} 頁` : citation.title,
    }
  }
  const url = citation.url ?? (citation.kind === 'geo_reference' ? citation.source_archive_url : null)
  return url ? { href: url, label: citation.title } : null
}

export function Chat({ sessionId, reviewedCandidates }: ChatProps) {
  const [question, setQuestion] = useState('')
  const [candidateId, setCandidateId] = useState('')
  const [turns, setTurns] = useState<AnswerTurn[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const candidatesById = new Map(reviewedCandidates.map((candidate) => [candidate.id, candidate]))
  const candidateSignature = reviewedCandidates.map((candidate) => candidate.id).join('\u0000')

  useEffect(() => {
    if (!reviewedCandidates.some((candidate) => candidate.id === candidateId)) {
      setCandidateId(reviewedCandidates.length === 1 ? reviewedCandidates[0].id : '')
    }
  }, [candidateSignature])

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!sessionId || !question.trim() || busy) {
      return
    }
    setBusy(true)
    setError(null)
    const payload = candidateId
      ? { question: question.trim(), candidate_id: candidateId }
      : { question: question.trim() }
    const result = await askQuestion(sessionId, payload)
    setBusy(false)
    if (!result.ok) {
      setError(result.error.kind === 'http' && result.error.status === 503
        ? '目前無法使用問答服務，請稍後重試。'
        : '問題未能送出，請確認工作階段仍有效後再試。')
      return
    }
    setTurns((current) => [...current, { question: payload.question, response: result.data }])
    setQuestion('')
  }

  return (
    <section className="chat-panel" aria-labelledby="chat-heading">
      <h2 id="chat-heading">證據問答</h2>
      <p>回答只呈現可由本次工作階段核准來源支持的內容；每個引用都可開啟來源。</p>
      <form className="chat-form" onSubmit={(event) => void submitQuestion(event)}>
        <label htmlFor="chat-candidate">詢問範圍</label>
        <select
          id="chat-candidate"
          aria-label="詢問範圍"
          value={candidateId}
          onChange={(event) => setCandidateId(event.currentTarget.value)}
        >
          <option value="">所有已核准來源</option>
          {reviewedCandidates.map((candidate) => (
            <option key={candidate.id} value={candidate.id}>
              {candidate.name}（{candidate.country} · {candidate.program}）
            </option>
          ))}
        </select>
        <label htmlFor="chat-question">問題</label>
        <textarea
          id="chat-question"
          maxLength={2000}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          placeholder="例如：這個計畫的語言門檻是什麼？"
          required
        />
        <div className="button-row">
          <button type="submit" disabled={!sessionId || busy || !question.trim()}>
            {busy ? '查詢中…' : '送出問題'}
          </button>
        </div>
      </form>
      {error && <p role="alert">{error}</p>}

      {turns.map(({ question: asked, response }, index) => (
        <article className="chat-answer" aria-label="問答回覆" key={`${index}-${asked}`}>
          <h3>問題：{asked}</h3>
          {response.insufficient_evidence ? (
            <div className="insufficient-answer" role="status" aria-label="證據不足">
              <strong>證據不足</strong>
              <p>{response.answer}</p>
              <p>目前核准的資料無法支持這個回答；請改問有來源涵蓋的內容，或先補充官方證據。</p>
            </div>
          ) : (
            <p className="chat-answer-text">{response.answer}</p>
          )}
          {response.citations.length > 0 && (
            <div className="chat-citations">
              <h4>引用來源</h4>
              <ol>
                {response.citations.map((citation) => {
                  const link = sessionId ? citationHref(sessionId, citation, candidatesById) : null
                  return (
                    <li key={citation.evidence_id}>
                      <strong>[{citation.label}] {citation.kind === 'home_pdf' ? '本校 PDF' : citation.kind === 'host_web' ? '主辦校網頁' : '地理參考資料'}</strong>
                      {link ? <a href={link.href} target="_blank" rel="noreferrer">{link.label}</a> : <span>{citation.title}</span>}
                      <blockquote>{citation.excerpt}</blockquote>
                      {citation.kind === 'geo_reference' && citation.approximation_label && (
                        <p className="proxy-disclaimer">{citation.approximation_label}；{citation.interpretation_scope ?? '只供地理鄰接參考，不代表實際路線。'}</p>
                      )}
                    </li>
                  )
                })}
              </ol>
            </div>
          )}
        </article>
      ))}
    </section>
  )
}
