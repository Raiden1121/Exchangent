import { useEffect, useRef, useState, type FormEvent } from 'react'

import {
  askSchoolQuestion,
  documentFileUrl,
  getSchoolDetail,
  startSchoolDetailResearch,
  type QuestionResponse,
  type SchoolDetailCostFact,
  type SchoolDetailResearchProgress,
  type SchoolDetailResponse,
  type ExplorationSchoolFact,
} from '../api/client'

interface SchoolDetailProps {
  sessionId: string | null
  schoolId: string | null
  onBackToRanking: () => void
}

const fieldLabels: Record<string, string> = {
  overview: '學校介紹',
  programs: '交換方案',
  courses: '課程',
  housing: '住宿',
  living_cost: '生活費',
  transport: '交通',
  student_life: '學生生活',
  facilities: '校園設施',
  academic_calendar: '學年行事曆',
  support_services: '學生支援',
}

function formattedSourceDate(fact: ExplorationSchoolFact): string | null {
  if (fact.document_year) return `資料年份：${fact.document_year}`
  return fact.observed_at ? `查閱日期：${fact.observed_at}` : null
}

function sourcePage(fact: ExplorationSchoolFact): string | null {
  return fact.source_page === null ? null : `第 ${fact.source_page} 頁`
}

function factCitationLabel(fact: ExplorationSchoolFact): string {
  return [fact.source_title, formattedSourceDate(fact), sourcePage(fact)].filter(Boolean).join(' · ')
}

function FactCard({ fact }: { fact: ExplorationSchoolFact }) {
  return (
    <article className={`school-detail-fact school-detail-fact-${fact.status}`}>
      {fact.status !== 'usable' && <p className="school-detail-fact-warning" role="note">
        {fact.status === 'stale' ? '資料可能過期，請核對最新版本。' : '資料互相衝突，這項內容不參與排名。'}
      </p>}
      <p className="school-detail-fact-value">{fact.value}</p>
      <blockquote>{fact.excerpt}</blockquote>
      <small>{fact.source_url
        ? <a href={fact.source_url} target="_blank" rel="noreferrer">{factCitationLabel(fact)}</a>
        : factCitationLabel(fact)}</small>
    </article>
  )
}

function FactSection({ title, facts }: { title: string; facts: ExplorationSchoolFact[] }) {
  return (
    <section className="school-detail-section" aria-label={title}>
      <h3>{title}</h3>
      {facts.length > 0
        ? <div className="school-detail-fact-list">{facts.map((fact) => <FactCard key={fact.id} fact={fact} />)}</div>
        : <p className="school-detail-unknown">目前沒有可引用的{title}資料。</p>}
    </section>
  )
}

function CostFactCard({ fact }: { fact: SchoolDetailCostFact }) {
  const estimate = fact.estimate
  return (
    <article className={`school-detail-fact school-detail-fact-${fact.status}`}>
      <p className="school-detail-fact-value">{fact.value}</p>
      {estimate?.status === 'known' && estimate.approximate_twd !== null
        ? <p className="school-detail-cost-estimate">約 NT${Number(estimate.approximate_twd).toLocaleString('zh-TW')} / {estimate.period ?? '期間未明'}</p>
        : <p className="school-detail-unknown">臺幣估算維持未知：{estimate?.unknown_reason ?? fact.unknown_reason ?? '近期匯率、幣別或費用期間無法確認。'}</p>}
      {estimate?.rates_used?.length ? <ul className="school-detail-rates">
        {estimate.rates_used.map((rate, index) => <li key={`${rate.source}-${rate.currency}-${index}`}>
          {rate.source === 'ecb' ? 'ECB 參考匯率' : '臺灣銀行即期賣出'} · {rate.currency} · {rate.observed_at} · <a href={rate.source_url} target="_blank" rel="noreferrer">來源</a>
        </li>)}
      </ul> : null}
      <blockquote>{fact.excerpt}</blockquote>
      <small>{fact.source_url
        ? <a href={fact.source_url} target="_blank" rel="noreferrer">{factCitationLabel(fact)}</a>
        : factCitationLabel(fact)}</small>
    </article>
  )
}

function researchStatusText(progress: SchoolDetailResearchProgress): string {
  if (progress.status === 'queued' || progress.status === 'running') return '正在補充這所學校的課程、住宿與生活資訊。'
  if (progress.status === 'partial' || progress.status === 'failed') return '深入研究完成一部分，以下列出尚未找到的資料。'
  if (progress.status === 'stale') return '已確認資料版本變更，請回到排名重新選擇學校。'
  if (progress.status === 'not_started') return '正在安排這所學校的深入資料整理。'
  return '學校資料已整理。'
}

function isResearchActive(status: string): boolean {
  return status === 'queued' || status === 'running'
}

function sourceName(kind: string): string {
  if (kind === 'home_pdf') return '本校提供 PDF'
  if (kind === 'school_material') return '校方提供資料'
  if (kind === 'school_information') return '學校介紹資料'
  if (kind === 'host_web') return '交換校網頁'
  if (kind === 'general_web') return '學校相關公開網頁'
  if (kind === 'ecb') return 'ECB 參考匯率'
  if (kind === 'bank_of_taiwan') return '臺灣銀行牌告匯率'
  return kind
}

export function SchoolDetail({ sessionId, schoolId, onBackToRanking }: SchoolDetailProps) {
  const [detail, setDetail] = useState<SchoolDetailResponse | null>(null)
  const [progress, setProgress] = useState<SchoolDetailResearchProgress | null>(null)
  const [loading, setLoading] = useState(true)
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<QuestionResponse | null>(null)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const requestEpoch = useRef(0)

  useEffect(() => {
    if (!sessionId || !schoolId) {
      setDetail(null)
      setProgress(null)
      setLoading(false)
      onBackToRanking()
      return
    }
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setDetail(null)
    setProgress(null)
    setQuestion('')
    setAnswer(null)
    setAsking(false)
    setError(null)
    setLoading(true)
    const activeSessionId = sessionId
    const activeSchoolId = schoolId

    function invalidSelection(message: string) {
      if (!active) return
      setError(message)
      onBackToRanking()
    }

    async function refreshDetail() {
      const result = await getSchoolDetail(activeSessionId, activeSchoolId)
      if (!active) return
      if (!result.ok) {
        if (result.error.kind === 'http' && (result.error.status === 404 || result.error.status === 409)) {
          invalidSelection('本次工作階段或選校資料已逾期或更新，請回到 Step 4 重新選校。')
        } else {
          setError('暫時無法讀取這所學校的資料，請稍後重試。')
        }
        return
      }
      if (result.data.school_id !== activeSchoolId) {
        invalidSelection('服務回傳的學校與本次選擇不符，請回到 Step 4 重新選校。')
        return
      }
      setDetail(result.data)
      setProgress(result.data.research_progress)
      setLoading(false)
      setError(null)
      if (result.data.research_progress.status === 'stale') {
        invalidSelection('本次選校或 Step 3 資料已更新，請回到 Step 4 重新選校。')
        return
      }
      if (isResearchActive(result.data.research_progress.status)) {
        timer = setTimeout(() => void refreshDetail(), 1000)
      }
    }

    async function load() {
      const result = await getSchoolDetail(activeSessionId, activeSchoolId)
      if (!active) return
      if (!result.ok) {
        setLoading(false)
        if (result.error.kind === 'http' && (result.error.status === 404 || result.error.status === 409)) {
          invalidSelection('本次工作階段或選校資料已逾期或更新，請回到 Step 4 重新選校。')
        } else {
          setError('暫時無法讀取這所學校的資料，請稍後重試。')
        }
        return
      }
      if (result.data.school_id !== activeSchoolId) {
        setLoading(false)
        invalidSelection('服務回傳的學校與本次選擇不符，請回到 Step 4 重新選校。')
        return
      }
      setDetail(result.data)
      setProgress(result.data.research_progress)
      setLoading(false)
      const started = await startSchoolDetailResearch(activeSessionId, activeSchoolId)
      if (!active) return
      if (!started.ok) {
        if (started.error.kind === 'http' && (started.error.status === 404 || started.error.status === 409)) {
          invalidSelection('本次工作階段或選校資料已更新，請回到 Step 4 重新選校。')
        } else {
          setError('深入研究暫時無法啟動，仍可查看目前已載入的來源資料。')
        }
        return
      }
      setProgress(started.data)
      if (isResearchActive(started.data.status)) {
        timer = setTimeout(() => void refreshDetail(), 1000)
      } else {
        await refreshDetail()
      }
    }

    void load()
    return () => {
      active = false
      if (timer !== undefined) clearTimeout(timer)
    }
  }, [sessionId, schoolId, onBackToRanking])

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!sessionId || !schoolId || !question.trim() || asking) return
    const epoch = ++requestEpoch.current
    const activeSessionId = sessionId
    const activeSchoolId = schoolId
    setAsking(true)
    setError(null)
    setAnswer(null)
    const result = await askSchoolQuestion(activeSessionId, activeSchoolId, question.trim())
    if (requestEpoch.current !== epoch) return
    setAsking(false)
    if (!result.ok) {
      if (result.error.kind === 'http' && (result.error.status === 404 || result.error.status === 409)) {
        setError('本次選校或 Step 3 資料已更新，請回到 Step 4 重新選校。')
        onBackToRanking()
      } else {
        setError('學校問答暫時無法完成，請稍後重試。')
      }
      return
    }
    setAnswer(result.data)
  }

  useEffect(() => {
    requestEpoch.current += 1
  }, [schoolId])

  const hostMismatch = detail?.host_status.status === 'restriction_mismatch'
  const researchGaps = progress?.gaps ?? []
  return (
    <section className="school-detail-panel" aria-labelledby="school-detail-heading">
      {loading && <p role="status">正在讀取所選學校資料…</p>}
      {error && <p role="alert">{error}</p>}
      {detail && <>
        <header className="school-detail-heading">
          <p>{detail.region ? `${detail.region} · ` : ''}{detail.country || '地區資料待補'}</p>
          <h2 id="school-detail-heading">{detail.school_name}</h2>
          <p>依本校條件完成初步篩選；交換校限制仍須以來源核對。</p>
        </header>

        {hostMismatch
          ? <section className="school-host-mismatch" role="alert" aria-label="交換校限制不符">
            <strong>{detail.host_status.label || '交換校官方限制不符'}</strong>
            <p>Step 4 原排名保留。此警示表示目前已核對的交換校限制不符，不能視為可申請。</p>
            <ul>{detail.host_status.reasons.map((reason, index) => <li key={`${index}-${typeof reason === 'string' ? reason : reason.reason}`}>
              {typeof reason === 'string' ? reason : reason.reason ?? '交換校限制不符。'}
            </li>)}</ul>
            {detail.host_status.sources.map((source) => source.url && <p key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title || '交換校條件來源'}</a>{source.observed_at ? ` · ${source.observed_at}` : ''}</p>)}
          </section>
          : <p className="school-host-status" role="status">{detail.host_status.label}</p>}

        {progress && <div className={`school-research-progress school-research-${progress.status}`} aria-live="polite">
          <strong>{researchStatusText(progress)}</strong>
          {isResearchActive(progress.status) && <progress aria-label="單校深入研究進度" value={progress.processed_schools} max={Math.max(progress.total_schools, 1)} />}
          {researchGaps.length > 0 && <ul>{researchGaps.map((gap, index) => <li key={`${index}-${typeof gap === 'string' ? gap : JSON.stringify(gap)}`}>{typeof gap === 'string' ? gap : JSON.stringify(gap)}</li>)}</ul>}
        </div>}

        {detail.warnings.map((warning, index) => <p className="school-detail-warning" key={`${index}-${warning}`}>{warning}</p>)}

        <div className="school-detail-grid">
          <FactSection title="學校介紹" facts={detail.overview} />
          <section className="school-detail-section" aria-label="交換方案">
            <h3>交換方案</h3>
            {detail.programs.length > 0 ? <div className="school-detail-program-list">{detail.programs.map((program) => <article className="school-detail-program" key={program.candidate_id}>
              <h4>{program.program || '方案名稱待補'}</h4>
              <dl>
                <div><dt>名額</dt><dd>{program.quota || '尚無資料'}</dd></div>
                <div><dt>語言條件</dt><dd>{program.language || '尚無資料'}</dd></div>
                <div><dt>備註</dt><dd>{program.notes || '尚無資料'}</dd></div>
                <div><dt>本校條件狀態</dt><dd>{program.home_status === 'met' ? '初步符合' : program.home_status === 'unmet' ? '明確不符' : '資料不足'}</dd></div>
              </dl>
              <small>{program.source.title}{program.source.page ? ` · 第 ${program.source.page} 頁` : ''}</small>
            </article>)}</div> : <p className="school-detail-unknown">目前沒有方案資料。</p>}
          </section>
          <FactSection title="課程" facts={detail.courses} />
          <FactSection title="住宿" facts={detail.housing} />
          <section className="school-detail-section" aria-label="生活費">
            <h3>生活費</h3>
            {detail.living_cost.length > 0 ? <div className="school-detail-fact-list">{detail.living_cost.map((fact) => <CostFactCard key={fact.id} fact={fact} />)}</div> : <p className="school-detail-unknown">目前沒有可確認的費用與期間；生活費維持未知。</p>}
          </section>
          <FactSection title="交通" facts={detail.transport} />
          <FactSection title="學生生活" facts={detail.student_life} />
        </div>

        <section className="school-detail-section school-source-list" aria-label="資料來源">
          <h3>資料來源</h3>
          {detail.sources.length > 0 ? <ul>{detail.sources.map((source, index) => <li key={String(source.source_id ?? index)}>
            <span>{sourceName(String(source.source_type ?? 'school_information'))}</span> · {String(source.title ?? '來源名稱待補')}
            {source.document_year ? ` · 資料年份：${source.document_year}` : ''}
            {source.page_number ? ` · 第 ${source.page_number} 頁` : ''}
            {source.observed_at ? ` · ${source.observed_at}` : ''}
            {typeof source.url === 'string' && <a href={source.url} target="_blank" rel="noreferrer"> 開啟來源</a>}
          </li>)}</ul> : <p className="school-detail-unknown">目前沒有可引用的來源索引。</p>}
          {detail.gaps.length > 0 && <div className="school-detail-gaps"><strong>待補資料</strong><ul>{detail.gaps.map((gap, index) => <li key={`${index}-${gap}`}>{gap}</li>)}</ul></div>}
        </section>

        <section className="school-questions" aria-labelledby="school-question-heading">
          <h3 id="school-question-heading">只根據這所學校資料提問</h3>
          <p>回答只會檢索 {detail.school_name} 的本校清單列與已引用學校資料；資料不足時會明確說明。</p>
          <form onSubmit={(event) => void submitQuestion(event)}>
            <label htmlFor="school-question">問題</label>
            <textarea id="school-question" value={question} maxLength={2000} onChange={(event) => setQuestion(event.currentTarget.value)} placeholder="例如：住宿有哪些選擇？" />
            <button type="submit" disabled={!question.trim() || asking || loading}>{asking ? '整理回答中…' : '送出問題'}</button>
          </form>
          {answer && <article className="school-answer" aria-label="問答回覆">
            {answer.insufficient_evidence && <p className="school-answer-insufficient" role="status">證據不足</p>}
            <p className="school-answer-text">{answer.answer}</p>
            {answer.citations.length > 0 && <ol className="school-answer-citations">
              {answer.citations.map((citation) => {
                const href = citation.url ?? (citation.kind === 'home_pdf' && citation.document_id && sessionId
                  ? documentFileUrl(sessionId, citation.document_id, citation.page)
                  : null)
                const label = `${sourceName(citation.kind)}：${citation.title}${citation.page ? `，第 ${citation.page} 頁` : ''}`
                return <li key={citation.evidence_id}>
                  {href ? <a href={href} target={citation.url ? '_blank' : undefined} rel={citation.url ? 'noreferrer' : undefined}>{label}</a> : <strong>{label}</strong>}
                  <blockquote>{citation.excerpt}</blockquote>
                </li>
              })}
            </ol>}
          </article>}
        </section>
      </>}
    </section>
  )
}
