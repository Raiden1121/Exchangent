import { useEffect, useRef, useState } from 'react'

import {
  getExplorationJob,
  getExplorationRanking,
  startExploration,
  updateExplorationWeights,
  type ExplorationJobResponse,
  type ExplorationRankingResponse,
  type ExplorationSchoolFact,
  type RankedExplorationSchool,
} from '../api/client'

interface ExplorationRankingProps {
  sessionId: string | null
  onSelectSchool: (school: { schoolId: string; schoolName: string }) => void
  onSupplementHomeFacts: () => void
  onSupplementHomeRules?: () => void
  onExplorationStart?: () => void
}

const preferenceLabels: Record<string, string> = {
  destination: '目的地',
  regional_travel: '區域旅行',
  budget: '生活費預算',
  course_interest: '課程興趣',
  lifestyle: '生活方式',
  transport: '交通偏好',
}

const factLabels: Record<string, string> = {
  overview: '學校簡介',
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

const activeJobStatuses = new Set(['queued', 'running'])
const POLL_INTERVAL_MS = 3000
const pendingStarts = new Map<string, ReturnType<typeof startExploration>>()

function startExplorationOnce(sessionId: string): ReturnType<typeof startExploration> {
  const pending = pendingStarts.get(sessionId)
  if (pending) return pending
  const request = startExploration(sessionId).finally(() => {
    if (pendingStarts.get(sessionId) === request) pendingStarts.delete(sessionId)
  })
  pendingStarts.set(sessionId, request)
  return request
}

function jobStorageKey(sessionId: string): string {
  return `exangent.explorationJob.${sessionId}`
}

function safeSessionStorage(): Storage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null
  }
}

function responseError(status: number | null): string {
  if (status === 404) return '本次工作階段或已選學校資料已逾期，請回到排名重新探索。'
  if (status === 409) return '排名服務目前無法核對已確認資料。請稍後重新載入排名；若持續出現，請通知管理者。'
  return '目前無法讀取探索結果，請稍後重試。'
}

function percent(value: number | null): string {
  return value === null ? '未知' : `${Math.round(value * 100)}%`
}

function factSource(fact: ExplorationSchoolFact): string {
  const parts = [fact.source_title]
  if (fact.document_year) parts.push(`資料年份：${fact.document_year}`)
  else if (fact.observed_at) parts.push(`查閱日期：${fact.observed_at}`)
  if (fact.source_page !== null) parts.push(`第 ${fact.source_page} 頁`)
  return parts.join(' · ')
}

function hostWarning(school: RankedExplorationSchool): string[] {
  if (school.host_status.status !== 'restriction_mismatch') return []
  return school.host_status.reasons.map((item) =>
    typeof item === 'string' ? item : item.reason ?? school.host_status.label,
  )
}

function displayPreferenceKey(key: string): string {
  return preferenceLabels[key] ?? key
}

function ProgressSummary({ job }: { job: ExplorationJobResponse | null }) {
  if (!job) return <p role="status">正在啟動自動探索，候選學校取自 Step 2 已保存清單。</p>
  const total = job.total_schools
  const processed = Math.min(job.processed_schools, total)
  const active = activeJobStatuses.has(job.status)
  const hasGaps = job.gaps.length > 0 || job.status === 'partial' || job.status === 'failed'
  const outcomeCounts = { researched: 0, no_verified_facts: 0, research_failed: 0 }
  job.outcomes.forEach(({ research_status }) => {
    if (research_status === 'researched') outcomeCounts.researched += 1
    if (research_status === 'no_verified_facts') outcomeCounts.no_verified_facts += 1
    if (research_status === 'research_failed') outcomeCounts.research_failed += 1
  })
  const outcomeSummary = [
    outcomeCounts.researched > 0 ? `${outcomeCounts.researched} 所已有介紹` : null,
    outcomeCounts.no_verified_facts > 0 ? `${outcomeCounts.no_verified_facts} 所沒有可核對資料` : null,
    outcomeCounts.research_failed > 0 ? `${outcomeCounts.research_failed} 所搜尋失敗` : null,
  ].filter(Boolean).join('、')
  return (
    <div className="exploration-progress" aria-label="探索進度">
      <div className="exploration-progress-heading">
        <strong>{active ? '正在自動整理已選學校' : hasGaps ? '探索完成，部分資料仍有缺口' : '已完成已選學校探索'}</strong>
        <span>{processed} / {total} 所學校</span>
      </div>
      <progress aria-label="學校探索進度" value={processed} max={Math.max(total, 1)} />
      <p>每批最多 {job.batch_size} 所；Step 2 的完整選校清單會自動處理。</p>
      {hasGaps && <p className="exploration-research-summary" role="status">
        {outcomeSummary || '部分學校的介紹資料尚未取得；已找到的內容仍可查看。'}
      </p>}
    </div>
  )
}

function SchoolFactView({ fact }: { fact: ExplorationSchoolFact }) {
  return (
    <li className={`exploration-fact exploration-fact-${fact.status}`}>
      <strong>{factLabels[fact.field] ?? fact.field}</strong>
      {fact.status === 'conflict' && <span className="fact-warning">資料互相衝突</span>}
      <p>{fact.value}</p>
      <blockquote>{fact.excerpt}</blockquote>
      <small>
        {fact.source_url
          ? <a href={fact.source_url} target="_blank" rel="noreferrer">{factSource(fact)}</a>
          : factSource(fact)}
      </small>
    </li>
  )
}

function RankedSchoolCard({
  school,
  onSelectSchool,
  researchStatus,
  homeRulesMissing = false,
}: {
  school: RankedExplorationSchool
  onSelectSchool: ExplorationRankingProps['onSelectSchool']
  researchStatus?: ExplorationJobResponse['outcomes'][number]['research_status']
  homeRulesMissing?: boolean
}) {
  const [introOpen, setIntroOpen] = useState(false)
  const warnings = hostWarning(school)
  const matches = school.preference_matches
  const facts = school.facts
  const usableFacts = facts.filter((fact) => fact.status === 'usable')
  const summaryFacts = [
    ...['overview', 'living_cost', 'student_life']
      .map((field) => usableFacts.find((fact) => fact.field === field) ?? facts.find((fact) => fact.field === field))
      .filter((fact): fact is ExplorationSchoolFact => Boolean(fact)),
    ...facts.filter((fact) => !['overview', 'living_cost', 'student_life'].includes(fact.field)),
  ].slice(0, 3)
  const allReasons = [...school.mismatch_reasons, ...school.unknown_reasons]
  const homeUnknown = school.home_status === 'unknown'
  const sourceWarnings = school.source_warnings.filter((warning) => !warning.includes('資料年份不明或已過期'))
  return (
    <article
      className={`exploration-card${warnings.length ? ' exploration-card-host-warning' : ''}`}
      aria-label={`${school.school_name}，${school.country}${school.rank ? `，第 ${school.rank} 名` : ''}`}
    >
      <div className="exploration-card-heading">
        <div>
          <p className="exploration-area">地區：{school.country || '尚無資料'}</p>
          <h3>{school.school_name}</h3>
        </div>
        {school.rank !== null && <span className="exploration-rank">第 {school.rank} 名</span>}
      </div>
      {researchStatus === 'pending' && <p className="exploration-research-status">學校介紹：待搜尋</p>}
      {researchStatus === 'searching' && <p className="exploration-research-status" role="status">學校介紹：搜尋中</p>}
      {researchStatus === 'researched' && <p className="exploration-research-status">學校介紹：已有可核對資料</p>}
      {researchStatus === 'no_verified_facts' && <p className="exploration-research-status">學校介紹：沒有可核對資料</p>}
      {researchStatus === 'research_failed' && <p className="exploration-research-status">學校介紹：搜尋失敗</p>}

      {homeUnknown && !homeRulesMissing && <div className="exploration-home-unknown" role="status">
        <strong>本校資格尚待核對，暫不列入排名</strong>
        <p>{school.supplemental_prompts[0] ?? school.unknown_reasons.find((reason) => reason.includes('本校')) ?? '缺少可核對的本校資格資料。'}</p>
      </div>}

      {warnings.length > 0 && (
        <div className="host-restriction-warning" role="alert" aria-label="交換校限制不符">
          <strong>交換校官方限制不符；此警示不改變本校初排名次</strong>
          <ul>{warnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}</ul>
        </div>
      )}

      {!homeUnknown && <div className="exploration-card-metrics">
        <span>資料覆蓋度：{percent(school.coverage)}</span>
        <span>{school.score === null ? '適配分數：未知' : `適配分數：約 ${Math.round(school.score * 100)} / 100`}</span>
      </div>}
      {school.programs.length > 0 && (
        <p className="exploration-programs"><strong>{homeUnknown ? '已選方案：' : '符合方案：'}</strong>{school.programs.map((program) => program.candidate.program || '方案資料待補').join('、')}</p>
      )}

      {!homeUnknown && <div className="exploration-reasons">
        <strong>適配原因與資料狀態</strong>
        {matches.length > 0 ? (
          <ul>
            {matches.map((match) => <li key={match.preference_id ?? `${match.key}-${match.value}`} className={`preference-${match.status}`}>
              <span>{match.status === 'matched' ? '符合' : match.status === 'not_matched' ? '明確不吻合' : '尚無資料'}：</span> {match.explanation || `${displayPreferenceKey(match.key)} · ${match.value}`}
            </li>)}
          </ul>
        ) : <p>目前沒有已確認偏好可供比較。</p>}
        {allReasons.length > 0 && <ul>{allReasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul>}
      </div>}

      {school.administrative_todos.length > 0 && <div className="administrative-todos">
        <strong>行政待辦（不阻擋初排）</strong>
        <ul>{school.administrative_todos.map((todo, index) => <li key={`${todo.requirement.field ?? 'todo'}-${index}`}>
          {todo.citation.excerpt || todo.requirement.field || '待辦事項'}
        </li>)}</ul>
      </div>}

      {summaryFacts.length > 0 && <ul className="exploration-intro-facts">
        {summaryFacts.map((fact) => <li key={fact.id}>
          <strong>{factLabels[fact.field] ?? fact.field}</strong>
          {fact.status === 'conflict' && <span className="fact-warning">資料互相衝突</span>}
          <p>{fact.value}</p>
          <small>{fact.source_url
            ? <a href={fact.source_url} target="_blank" rel="noreferrer">{factSource(fact)}</a>
            : factSource(fact)}</small>
        </li>)}
      </ul>}
      {!usableFacts.some((fact) => fact.field === 'living_cost') && <p className="exploration-cost-unknown">生活費概況：目前沒有可確認的費用資料。</p>}
      {facts.length === 0 && (researchStatus === 'no_verified_facts' || !researchStatus) && <p className="exploration-no-facts">目前沒有可引用的學校介紹資料；系統不會用推測補內容。</p>}
      {sourceWarnings.map((warning, index) => <p className="exploration-warning" key={`${index}-${warning}`}>{warning}</p>)}

      <div className="exploration-card-actions">
        <button className="secondary-button" type="button" aria-expanded={introOpen} onClick={() => setIntroOpen((value) => !value)}>
          {introOpen ? '收合學校介紹' : '查看學校介紹'}
        </button>
        <button type="button" onClick={() => onSelectSchool({ schoolId: school.school_id, schoolName: school.school_name })}>
          查看學校詳情
        </button>
      </div>
      {introOpen && <section className="exploration-full-intro" aria-label={`${school.school_name}完整介紹`}>
        <h4>學校介紹與來源</h4>
        {facts.length > 0
          ? <ul>{facts.map((fact) => <SchoolFactView key={fact.id} fact={fact} />)}</ul>
          : <p>目前沒有可引用的學校介紹資料；請稍後補查公開資料。</p>}
        {sourceWarnings.length > 0 && <div><strong>資料提醒</strong><ul>{sourceWarnings.map((warning, index) => <li key={`${index}-${warning}`}>{warning}</li>)}</ul></div>}
      </section>}
    </article>
  )
}

export function ExplorationRanking({ sessionId, onSelectSchool, onSupplementHomeFacts, onSupplementHomeRules, onExplorationStart }: ExplorationRankingProps) {
  const [jobId, setJobId] = useState<string | null>(null)
  const [job, setJob] = useState<ExplorationJobResponse | null>(null)
  const [ranking, setRanking] = useState<ExplorationRankingResponse | null>(null)
  const [weights, setWeights] = useState<Record<string, number>>({})
  const [showAll, setShowAll] = useState(false)
  const [showAllUnknown, setShowAllUnknown] = useState(false)
  const [starting, setStarting] = useState(false)
  const [savingWeights, setSavingWeights] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [startConflict, setStartConflict] = useState(false)
  const rankingRef = useRef<ExplorationRankingResponse | null>(null)
  const pendingWeightsRef = useRef<Record<string, number>>({})
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const saveQueueRef = useRef<Promise<void>>(Promise.resolve())
  const resumeRequestedRef = useRef<string | null>(null)

  useEffect(() => {
    rankingRef.current = ranking
  }, [ranking])

  useEffect(() => {
    if (!sessionId) return
    let active = true
    setJob(null)
    setRanking(null)
    setWeights({})
    setError(null)
    setStartConflict(false)
    const storage = safeSessionStorage()
    const savedJobId = storage?.getItem(jobStorageKey(sessionId)) ?? null
    if (savedJobId) {
      setJobId(savedJobId)
    } else {
      setJobId(null)
      setStarting(true)
      void startExplorationOnce(sessionId).then((result) => {
        if (!active) return
        setStarting(false)
        if (!result.ok) {
          setStartConflict(result.error.kind === 'http' && result.error.status === 409)
          setError(responseError(result.error.kind === 'http' ? result.error.status : null))
          return
        }
        setStartConflict(false)
        storage?.setItem(jobStorageKey(sessionId), result.data.job_id)
        onExplorationStart?.()
        setJobId(result.data.job_id)
      })
    }
    return () => {
      active = false
    }
  }, [sessionId])

  useEffect(() => {
    if (!sessionId || !jobId) return
    const activeSessionId = sessionId
    const activeJobId = jobId
    let active = true
    let timeout: ReturnType<typeof setTimeout> | undefined

    async function restartStaleJob() {
      safeSessionStorage()?.removeItem(jobStorageKey(activeSessionId))
      setJobId(null)
      setJob(null)
      setRanking(null)
      setStarting(true)
      const result = await startExplorationOnce(activeSessionId)
      if (!active) return
      setStarting(false)
      if (!result.ok) {
        setStartConflict(result.error.kind === 'http' && result.error.status === 409)
        setError(responseError(result.error.kind === 'http' ? result.error.status : null))
        return
      }
      setStartConflict(false)
      safeSessionStorage()?.setItem(jobStorageKey(activeSessionId), result.data.job_id)
      onExplorationStart?.()
      setJobId(result.data.job_id)
    }

    async function poll() {
      const progress = await getExplorationJob(activeSessionId, activeJobId)
      if (!active) return
      if (!progress.ok) {
        setError(responseError(progress.error.kind === 'http' ? progress.error.status : null))
        return
      }
      if (progress.data.status === 'stale') {
        await restartStaleJob()
        return
      }
      setJob(progress.data)
      if (progress.data.status === 'running' && progress.data.lease_until &&
        Date.parse(progress.data.lease_until) <= Date.now() &&
        resumeRequestedRef.current !== `${activeJobId}:${progress.data.lease_until}`) {
        resumeRequestedRef.current = `${activeJobId}:${progress.data.lease_until}`
        void startExplorationOnce(activeSessionId).then((result) => {
          if (!active) return
          if (result.ok && result.data.job_id !== activeJobId) setJobId(result.data.job_id)
          if (!result.ok) resumeRequestedRef.current = null
        })
      }
      if (!rankingRef.current || rankingRef.current.job_id !== activeJobId ||
        rankingRef.current.revision !== progress.data.ranking_revision) {
        const result = await getExplorationRanking(activeSessionId)
        if (!active) return
        if (result.ok) {
          setRanking(result.data)
          rankingRef.current = result.data
          setWeights(result.data.weights)
          pendingWeightsRef.current = result.data.weights
          setError(null)
        } else if (!(result.error.kind === 'http' && result.error.status === 404)) {
          setError(responseError(result.error.kind === 'http' ? result.error.status : null))
        }
      }
      if (activeJobStatuses.has(progress.data.status)) {
        timeout = setTimeout(() => void poll(), POLL_INTERVAL_MS)
      }
    }

    void poll()
    return () => {
      active = false
      if (timeout !== undefined) clearTimeout(timeout)
    }
  }, [jobId, sessionId])

  useEffect(() => () => {
    if (saveTimerRef.current !== null) clearTimeout(saveTimerRef.current)
  }, [])

  function changeWeight(preferenceId: string, weight: number) {
    const next = { ...pendingWeightsRef.current, [preferenceId]: weight }
    pendingWeightsRef.current = next
    setWeights(next)
    if (!sessionId || !rankingRef.current) return
    if (saveTimerRef.current !== null) clearTimeout(saveTimerRef.current)
    saveTimerRef.current = setTimeout(() => {
      saveQueueRef.current = saveQueueRef.current.then(async () => {
        const current = rankingRef.current
        if (!current || !sessionId) return
        setSavingWeights(true)
        const saved = await updateExplorationWeights(sessionId, {
          snapshot_id: current.snapshot_id,
          expected_revision: current.revision,
          weights: next,
        })
        setSavingWeights(false)
        if (!saved.ok) {
          setError(responseError(saved.error.kind === 'http' ? saved.error.status : null))
          if (saved.error.kind === 'http' && saved.error.status === 409) {
            const fresh = await getExplorationRanking(sessionId)
            if (fresh.ok) {
              rankingRef.current = fresh.data
              setRanking(fresh.data)
              setWeights(fresh.data.weights)
              pendingWeightsRef.current = fresh.data.weights
              setError(null)
            }
          }
          return
        }
        rankingRef.current = saved.data
        setRanking(saved.data)
        if (JSON.stringify(pendingWeightsRef.current) === JSON.stringify(next)) {
          setWeights(saved.data.weights)
          pendingWeightsRef.current = saved.data.weights
        }
        setError(null)
      })
    }, 150)
  }

  const rankedSchools = ranking ? (showAll ? ranking.all : ranking.top10) : []
  const unknownSchools = ranking ? (showAllUnknown ? ranking.unknown : ranking.unknown.slice(0, 10)) : []
  const hasAdditionalSchools = Boolean(ranking && ranking.all.length > ranking.top10.length)
  const isProvisional = Boolean(ranking?.provisional || (job && activeJobStatuses.has(job.status)))
  const homeRulesMissing = Boolean(ranking?.home_rules_missing)
  const outcomesBySchool = new Map(job?.outcomes.map((outcome) => [outcome.school_id, outcome.research_status]) ?? [])

  return (
    <section className="exploration-ranking-panel" aria-labelledby="exploration-ranking-heading">
      <h2 id="exploration-ranking-heading">初步符合本校條件的適配排名</h2>
      <p className="exploration-disclaimer">此排名依已核對的本校條件與已確認偏好初步整理，尚不代表交換校已核准或正式可申請。</p>
      {isProvisional && !homeRulesMissing && <p className="provisional-ranking" role="status">暫時排名：研究仍在進行，未知資料暫以 0 分計；完成後會更新。</p>}
      {homeRulesMissing && <div className="exploration-home-rules-callout" role="status">
        <strong>尚缺本校資格公告，暫不產生排名</strong>
        <p>學校介紹會隨搜尋結果逐校出現。提供本校資格公告後，系統才能依可核對的規則產生前 10 名。</p>
        <button type="button" onClick={onSupplementHomeRules ?? onSupplementHomeFacts}>補充本校資格公告</button>
      </div>}
      {job && <ProgressSummary job={job} />}
      {starting && <p role="status">正在啟動自動探索，候選學校取自 Step 2 已保存清單。</p>}
      {error && <p className="exploration-error" role="alert">{error}</p>}
      {error && <button type="button" onClick={() => {
        if (!sessionId) return
        setError(null)
        setStarting(true)
        void startExplorationOnce(sessionId).then((result) => {
          setStarting(false)
          if (!result.ok) {
            setStartConflict(result.error.kind === 'http' && result.error.status === 409)
            setError(responseError(result.error.kind === 'http' ? result.error.status : null))
            return
          }
          setStartConflict(false)
          safeSessionStorage()?.setItem(jobStorageKey(sessionId), result.data.job_id)
          onExplorationStart?.()
          setJobId(result.data.job_id)
        })
      }}>{startConflict ? '重新載入排名' : '重新嘗試探索'}</button>}

      {ranking && !homeRulesMissing && ranking.preferences.length > 0 && <fieldset className="exploration-weights">
        <legend>調整已確認偏好的重要程度</legend>
        <p>使用鍵盤方向鍵或滑桿設定 0–5；調整只重算此排名，不會重新搜尋資料。</p>
        {ranking.preferences.map((preference) => <label key={preference.id}>
          <span>{displayPreferenceKey(preference.key)} · {preference.value}</span>
          <output htmlFor={`weight-${preference.id}`}>{weights[preference.id] ?? preference.default_weight} / 5</output>
          <input
            id={`weight-${preference.id}`}
            type="range"
            min="0"
            max="5"
            step="1"
            aria-label={`${displayPreferenceKey(preference.key)} ${preference.value} 權重`}
            value={weights[preference.id] ?? preference.default_weight}
            onChange={(event) => changeWeight(preference.id, Number(event.currentTarget.value))}
          />
        </label>)}
        <span className="weight-save-status" role="status">{savingWeights ? '正在保存偏好權重…' : '偏好權重已保存於本次工作階段。'}</span>
      </fieldset>}

      {ranking && <div className="exploration-results">
        {!homeRulesMissing && <div className="exploration-list-heading">
          <h3>{showAll ? `完整排名（${ranking.all.length} 所）` : `前 10 名（${ranking.top10.length} 所）`}</h3>
          {hasAdditionalSchools && <button className="secondary-button" type="button" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
            {showAll ? '收合完整排名' : `查看完整排名（${ranking.all.length}）`}
          </button>}
        </div>}
        {!homeRulesMissing && (rankedSchools.length > 0
          ? <div className="exploration-school-list">{rankedSchools.map((school) => <RankedSchoolCard key={school.school_id} school={school} researchStatus={outcomesBySchool.get(school.school_id)} onSelectSchool={onSelectSchool} />)}</div>
          : <p>目前沒有初步符合本校條件的學校。</p>)}

        {ranking.unknown.length > 0 && <section className="exploration-unknown" aria-labelledby="exploration-unknown-heading">
          <h3 id="exploration-unknown-heading">{homeRulesMissing ? `已選學校介紹（共 ${ranking.unknown.length} 所）` : `已選學校介紹（本校資格待核對，共 ${ranking.unknown.length} 所）`}</h3>
          <p>仍可先查看已找到的學校資訊；本校資格尚未核對完成，這些學校不列入適配排名。</p>
          <div className="exploration-school-list">{unknownSchools.map((school) => <RankedSchoolCard key={school.school_id} school={school} researchStatus={outcomesBySchool.get(school.school_id)} homeRulesMissing={homeRulesMissing} onSelectSchool={onSelectSchool} />)}</div>
          {ranking.unknown.length > 10 && <button type="button" className="secondary-button" aria-expanded={showAllUnknown} onClick={() => setShowAllUnknown((value) => !value)}>
            {showAllUnknown ? '收合學校介紹' : `查看全部待核對學校（${ranking.unknown.length}）`}
          </button>}
          {!homeRulesMissing && ranking.unknown.some((school) => school.supplemental_prompts.length > 0) &&
            <button type="button" className="secondary-button" onClick={onSupplementHomeFacts}>補充本校資格資料</button>}
        </section>}

        {ranking.ineligible.length > 0 && <section className="exploration-ineligible" aria-labelledby="exploration-ineligible-heading">
          <h3 id="exploration-ineligible-heading">本校條件明確不符（不列入排名）</h3>
          <ul>{ranking.ineligible.map((school) => <li key={school.school_id}>
            <strong>{school.school_name}（{school.country}）</strong>
            <ul>{school.mismatch_reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}</ul>
          </li>)}</ul>
        </section>}
      </div>}
    </section>
  )
}
