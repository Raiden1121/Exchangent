import { useEffect, useRef, useState } from 'react'

import {
  getExplorationJob,
  getExplorationRanking,
  retryExploration,
  saveSchoolSelection,
  startExploration,
  updateExplorationWeights,
  type ExplorationJobResponse,
  type ExplorationRankingResponse,
  type ExplorationSchoolFact,
  type RankedExplorationSchool,
} from '../api/client'
import { CityMonthlyCost, SourceQuote } from './SourceQuote'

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
  climate: '天氣',
  other: '其他需求',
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

const activityLabels: Record<string, string> = {
  material: '已保存資料', school_search: '搜尋學校頁面', source_review: '核對來源',
  city: '確認校區城市', city_budget: '查找城市生活費', summary: '中文摘要',
  preference_estimate: '偏好預估', result: '探索結果',
}

function activityStatusLabel(status: string, detail: string): string {
  if (status === 'running') return '處理中'
  if (status === 'failed') return '失敗'
  if (status === 'partial') return '部分資料'
  if (status === 'missing') return '未找到'
  if (status === 'skipped') return /重用|快取|已保存/.test(detail) ? '重用結果' : '已略過'
  return '已完成'
}

function activityLabel(stage: string): string {
  return stage.startsWith('preference:') ? '偏好題目研究' : activityLabels[stage] ?? stage
}

const activeJobStatuses = new Set(['queued', 'running'])
const POLL_INTERVAL_MS = 3000
const pendingStarts = new Map<string, ReturnType<typeof startExploration>>()

function canShowSchoolResults(job: ExplorationJobResponse | null, ranking: ExplorationRankingResponse | null,
  activeJobId: string | null): boolean {
  return Boolean(activeJobId && job && ranking && job.job_id === activeJobId &&
    (job.status === 'complete' || job.status === 'partial') &&
    job.processed_schools >= job.total_schools && ranking.job_id === job.job_id &&
    ranking.revision >= (job.ranking_revision ?? 0))
}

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

function factSource(fact: ExplorationSchoolFact): string {
  const parts = [fact.source_title]
  if (fact.document_year) parts.push(`資料年份：${fact.document_year}`)
  else if (fact.observed_at) parts.push(`查閱日期：${fact.observed_at}`)
  if (fact.source_page !== null) parts.push(`第 ${fact.source_page} 頁`)
  return parts.join(' · ')
}

function displayPreferenceKey(key: string): string {
  return preferenceLabels[key] ?? key
}

function isCostPreference(match: RankedExplorationSchool['preference_matches'][number]): boolean {
  return match.key === 'budget' || match.metric === 'monthly_student_budget' || match.metric === 'city_price_index'
    || /生活費|物價|房租|租金|living cost|cost of living|rent/i.test(match.value)
}

function ProgressSummary({ job, homeRulesMissing = false }: { job: ExplorationJobResponse | null; homeRulesMissing?: boolean }) {
  if (!job) return <p role="status">正在啟動自動探索，候選學校取自 Step 2 已保存清單。</p>
  const total = job.total_schools
  const processed = Math.min(job.processed_schools, total)
  const active = activeJobStatuses.has(job.status)
  const hasGaps = job.status === 'partial' || job.status === 'failed' || job.outcomes.some(
    (outcome) => outcome.research_status === 'no_verified_facts' || outcome.research_status === 'research_failed',
  )
  const outcomeCounts = { researched: 0, no_verified_facts: 0, research_failed: 0 }
  const searching = job.outcomes.filter((outcome) => outcome.research_status === 'searching')
  const savedPublicSources = job.saved_public_sources ?? job.outcomes.reduce((sum, outcome) => sum + (outcome.public_source_count ?? 0), 0)
  const newPublicSources = job.new_public_sources ?? job.outcomes.reduce((sum, outcome) => sum + (outcome.new_public_source_count ?? 0), 0)
  const current = searching[0]
    ?? job.outcomes.find((outcome) => outcome.current_activity?.status === 'running')
    ?? job.outcomes.find((outcome) => outcome.current_activity?.status === 'failed')
    ?? job.outcomes.find((outcome) => outcome.current_activity)
  const currentStage = current?.current_activity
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
    <div className="exploration-progress exploration-live-panel" aria-label="Agent 探索進度" aria-live="polite">
      <div className="exploration-progress-heading">
        <strong>{active ? 'Agent 正在整理學校資訊' : hasGaps ? '學校資訊已整理，部分資料仍有缺口' : homeRulesMissing ? '偏好探索排序已就緒；本校資格待核對' : '已完成已選學校探索'}</strong>
        <span>{processed} / {total} 所學校</span>
      </div>
      <progress aria-label="學校探索進度" value={processed} max={Math.max(total, 1)} />
      <p className="exploration-live-current"><strong>{active ? '目前處理' : '最後處理'}：</strong>{current?.school_name ?? (active ? '正在準備下一所學校' : '全部已處理')}
        {currentStage && <> · <strong>{activityLabel(currentStage.stage)}</strong> · {activityStatusLabel(currentStage.status, currentStage.detail)}：{currentStage.detail}</>}
      </p>
      <p>目前保存的公開來源 {savedPublicSources} 個 · 本輪新取得 {newPublicSources} 個 · 已處理 {processed} / {total} 所</p>
      {(job.research_intents ?? []).length > 0 && <p>本輪偏好研究：{job.research_intents!.map((item) => item.topic).join('、')}</p>}
      {job.estimate_status === 'failed' && <p role="status">偏好預估暫時失敗；已找到的學校資料仍可查看。</p>}
      {active && searching.length > 0 && <p role="status">
        {searching.length} 所學校正在搜尋；目前可重用 {savedPublicSources} 個已核對公開來源。上方進度只計算已完成的學校。
      </p>}
      {active && searching.length > 0 && <ul className="exploration-active-schools" aria-live="polite">
        {searching.map((outcome) => <li key={outcome.school_id}>
          <details open>
            <summary><strong>{outcome.school_name} 的即時階段</strong>：{outcome.current_activity?.detail ?? '正在準備這所學校的資料。'}</summary>
            <ol className="exploration-stage-track">
              {(outcome.activity ?? []).filter((item) => item.stage !== 'result').slice(-5).map((item) => (
                <li key={item.stage} className={item.status === 'running' ? 'exploration-stage-running' : ''}>
                  <span>{activityLabel(item.stage)} · {activityStatusLabel(item.status, item.detail)}</span>
                  <small>{item.detail}</small>
                </li>
              ))}
            </ol>
          </details>
        </li>)}
      </ul>}
      <p>每批最多 {job.batch_size} 所；Step 2 的完整選校清單會自動處理。</p>
      {hasGaps && <p className="exploration-research-summary" role="status">
        {outcomeSummary || '部分研究題目尚無可核對資料；已找到的內容仍可查看。'}
      </p>}
      {job.plan_status === 'unavailable' && <p role="status">偏好研究題目暫時無法規劃；已保存的學校介紹仍可查看，偏好資料不足時不計分。</p>}
    </div>
  )
}

function SchoolFactView({ fact }: { fact: ExplorationSchoolFact }) {
  return (
    <li className={`exploration-fact exploration-fact-${fact.status}`}>
      <strong>{factLabels[fact.field] ?? fact.field}</strong>
      {fact.status === 'conflict' && <span className="fact-warning">資料互相衝突</span>}
      <p>{fact.excerpt_zh_hant || fact.value}</p>
      <SourceQuote excerpt={fact.excerpt} title={fact.source_title} url={fact.source_url} />
      <small>
        {fact.source_url
          ? <a href={fact.source_url} target="_blank" rel="noreferrer">{factSource(fact)}</a>
          : factSource(fact)}
      </small>
    </li>
  )
}

function RankedSchoolCard({ school, researchOutcome, selected, disabled, onToggle }: {
  school: RankedExplorationSchool
  researchOutcome?: ExplorationJobResponse['outcomes'][number]
  selected: boolean
  disabled: boolean
  onToggle: (schoolId: string) => void
}) {
  const hasGeneralKnowledgeWithoutFacts = school.facts.length === 0 && school.preference_matches.some(
    (match) => match.estimate_basis === 'general_knowledge' && match.status !== 'unknown')
  const intro = school.summary?.sentences.slice(0, 3).map((sentence) => sentence.text.trim()).join('')
    || school.facts.find((fact) => fact.field === 'overview' && fact.status === 'usable')?.value
    || school.facts.find((fact) => fact.status === 'usable' && [
      'programs', 'courses', 'student_life', 'facilities', 'housing', 'transport',
      'support_services', 'academic_calendar',
    ].includes(fact.field))?.value
    || (hasGeneralKnowledgeWithoutFacts
      ? '目前尚無可核對的學校簡介；下方偏好比較包含依一般知識推估的內容，實際校區資訊仍待核對。'
      : '目前尚無可核對的中文學校簡介。')
  const introSentence = school.summary?.sentences[0]
  const exactIntroFact = school.facts.find((fact) => introSentence?.fact_ids.includes(fact.id)
    && fact.field !== 'living_cost' && fact.status === 'usable')
  const introFact = exactIntroFact ?? school.facts.find((fact) => fact.field === 'overview' && fact.status === 'usable')
    ?? school.facts.find((fact) => fact.field !== 'living_cost' && fact.status === 'usable')
  const reasons = school.preference_matches.filter((match) => !isCostPreference(match) &&
    (match.estimate_basis && match.status !== 'unknown' || match.status === 'matched')).slice(0, 2)
  const hasEstimates = school.preference_matches.some((match) => match.estimate_basis)
  const compared = school.preference_matches.filter((match) => !isCostPreference(match) && match.comparison_group_size && match.raw_value !== null)
  const personalized = school.personalized_explanation
  const costSourceIds = new Set([
    ...school.facts.filter((fact) => fact.field === 'living_cost').map((fact) => fact.source_id),
    ...school.preference_matches.filter(isCostPreference).flatMap((match) => match.citations.map((citation) => citation.source_id)),
  ])
  const personalizedSentences = personalized?.sentences.filter((sentence) =>
    !sentence.citation_ids.some((id) => costSourceIds.has(id))
    && !/生活費|物價|房租|租金|living cost|cost of living|rent/i.test(sentence.text)) ?? []
  const citations = new Map(school.preference_matches.flatMap((match) => match.citations
    .filter((citation) => citation.source_id).map((citation) => [citation.source_id!, citation])))
  const explanationQuotes = (personalizedSentences.length
    ? personalizedSentences.flatMap((sentence) => sentence.citation_ids.map((id) => citations.get(id)).filter(Boolean))
    : reasons.flatMap((reason) => reason.citations)).filter((citation, index, all) =>
    citation && all.findIndex((item) => item?.source_id === citation.source_id) === index).slice(0, 2)
  const schoolListChecks = school.school_list_fit?.checks.map((check) => {
    let text = check.reason
    if (check.field === 'language' && check.status === 'met') {
      text = check.reason.includes('未列語言限制') ? '語言不限' : '語言：符合'
    }
    if (check.field === 'major' && check.status === 'met'
      && (check.reason.includes('未列科系限制') || check.reason.includes('科系不限'))) {
      text = '科系不限'
    }
    return { field: check.field, text }
  })
  const schoolListWarnings = school.school_list_fit?.warnings.filter((warning) =>
    !warning.startsWith('語言級別來自檢定參照表估計')
    && !warning.startsWith('PDF 初判不代表姊妹校已接受此檢定')
    && !warning.startsWith('未提供檢定日期'))
  const hasCostPreference = school.preference_topics?.some((topic) =>
    topic.intent.metric === 'city_price_index' || topic.intent.metric === 'monthly_student_budget')
    || school.preference_matches.some(isCostPreference)
  return <article className="exploration-card exploration-compare-card" aria-label={`${school.school_name}，${school.country}${school.rank ? `，第 ${school.rank} 名` : ''}`}>
    <div className="exploration-card-heading">
      <div><p className="exploration-area">{school.city ? `${school.city} · ` : ''}{school.country}</p><h3>{school.school_name}</h3></div>
      {school.rank !== null && <span className="exploration-rank">{hasEstimates ? '預估' : ''}第 {school.rank} 名</span>}
    </div>
    <div className="exploration-compare-meta">
      <span>{school.school_list_fit
        ? `依學校清單 PDF 初判${school.home_status === 'met' ? '符合' : school.home_status === 'unmet' ? '不符' : '待查'}`
        : school.home_status === 'met' ? '本校條件初步符合' : school.home_status === 'unknown' ? '本校資格待核對' : '本校條件不符'}</span>
      {school.score !== null && <span>偏好適配約 {Math.round(school.score * 100)} / 100</span>}
      {hasEstimates && school.coverage !== null && <span>有估計的偏好權重 {Math.round(school.coverage * 100)}%</span>}
    </div>
    {school.rank_note && <p className="exploration-rank-note">{school.rank_note}</p>}
    <p className="exploration-card-intro">{intro.slice(0, 210)}{intro.length > 210 ? '…' : ''}</p>
    {introFact && <SourceQuote excerpt={introFact.excerpt} translation={introFact.excerpt_zh_hant}
      title={introFact.source_title} url={introFact.source_url} relation={exactIntroFact ? 'exact' : 'same_topic'} />}
    <p><strong>主要適配原因：</strong>{personalized?.status === 'ready' && personalizedSentences.length
      ? personalizedSentences.map((sentence) => sentence.text).join(' ')
      : reasons.length ? reasons.map((reason) => reason.explanation).join('；') : '目前沒有可核對的適配原因。'}</p>
    {explanationQuotes.map((citation, index) => citation && <SourceQuote key={`${citation.source_id}-${index}`}
      excerpt={citation.excerpt} translation={citation.excerpt_zh_hant} title={citation.title}
      url={citation.url} relation="same_topic" />)}
    {compared.length > 0 && <p className="exploration-relative-comparison"><strong>相對比較：</strong>{compared.map((match) =>
      `本次 ${match.comparison_group_size} 所 · ${match.raw_value} ${match.unit ?? ''} · ${match.comparison_basis ?? ''}`).join('；')}</p>}
    {school.school_list_fit && <div className="exploration-list-fit">
      <strong>依學校清單 PDF 初判</strong> · {school.school_list_fit.source_title}{school.school_list_fit.source_page ? ` 第 ${school.school_list_fit.source_page} 頁` : ''}
      <ul>{schoolListChecks?.map((check, index) => <li key={`${check.field}-${index}`}>{check.text}</li>)}</ul>
      {schoolListWarnings?.map((warning, index) => <p key={index}>{warning}</p>)}
    </div>}
    {hasEstimates && <div className="exploration-preference-estimates"><strong>偏好預估</strong>
      <ul>{school.preference_matches.filter((match) => !isCostPreference(match)).map((match) => <li key={match.preference_id ?? `${match.key}-${match.value}`}>
        <strong>{match.value}</strong>：{match.estimate_value || match.explanation}
        {match.contribution !== null && match.contribution !== undefined && ` · 符合程度約 ${Math.round(match.contribution * 100)} / 100`}
        {match.metric !== 'monthly_student_budget' && match.metric !== 'city_price_index' && match.estimate_range &&
          ` · 約 ${match.estimate_range.unit} ${match.estimate_range.lower}–${match.estimate_range.upper}${match.estimate_range.period ? `／${match.estimate_range.period}` : ''}`}
        <p>{match.explanation}</p>
        <small>{match.estimate_basis === 'source_grounded' ? '依公開來源' : match.estimate_basis === 'mixed' ? '來源與一般知識推估' : match.estimate_basis === 'general_knowledge' ? '依一般知識推估' : '暫無合理估計'}{match.estimate_uncertainty ? ` · ${match.estimate_uncertainty}` : ''}</small>
        {match.metric !== 'monthly_student_budget' && match.metric !== 'city_price_index' && match.citations.map((citation, index) =>
          <SourceQuote key={`${citation.source_id}-${index}`} excerpt={citation.excerpt} translation={citation.excerpt_zh_hant}
            title={citation.title} url={citation.url} />)}
      </li>)}</ul>
    </div>}
    {hasCostPreference && <div className="exploration-card-cost"><strong>城市每月生活費總額</strong><CityMonthlyCost total={school.monthly_living_total} /></div>}
    <details className="exploration-activity" tabIndex={0}><summary>查看資料與探索紀錄</summary>
      {intro.length > 210 && <p>{intro}</p>}
      {school.facts.length > 0 && <ul>{school.facts.filter((fact) => fact.status !== 'stale' && fact.field !== 'living_cost').map((fact) => <SchoolFactView key={fact.id} fact={fact} />)}</ul>}
      {(school.preference_topics ?? []).length > 0 && <div className="exploration-preference-topics">
        <h4>依你的偏好研究</h4>
        <ul>{school.preference_topics!.filter((topic) => topic.intent.metric !== 'monthly_student_budget'
          && topic.intent.metric !== 'city_price_index').map((topic) => <li key={topic.intent.preference_id}>
          <strong>{topic.intent.topic}</strong> · {topic.status === 'usable' ? '已核對' : topic.status === 'partial' ? '部分資料' : topic.status === 'missing' ? '無法比較' : topic.status === 'unavailable' ? '暫時失敗' : '資料衝突'}
          <p>{topic.reason}</p>
          {topic.intent.metric !== 'monthly_student_budget' && topic.intent.metric !== 'city_price_index' && topic.evidence.map((item) =>
            <SourceQuote key={`${item.source_id}-${item.excerpt}`} excerpt={item.excerpt} translation={item.excerpt_zh_hant}
              title={item.source_title} url={item.source_url} />)}
        </li>)}</ul>
      </div>}
      {compared.length > 0 && personalized?.status !== 'ready' && <ul>{compared.flatMap((match) => match.citations).map((citation, index) =>
        <li key={`${citation.source_id ?? citation.title}-${index}`}>
          {citation.url ? <a href={citation.url} target="_blank" rel="noreferrer">{citation.title}</a> : citation.title}
          {citation.observed_at && ` · 查閱 ${citation.observed_at}`}
        </li>)}</ul>}
      {personalized?.status === 'ready' && personalizedSentences.map((sentence, index) => <p key={index}>
        {sentence.text} {sentence.citation_ids.map((id) => citations.get(id)).filter(Boolean).map((citation) =>
          citation?.url ? <a key={citation.source_id} href={citation.url} target="_blank" rel="noreferrer">{citation.title}</a> : null)}
      </p>)}
      {researchOutcome?.activity?.length ? <ol>{researchOutcome.activity.map((item) => <li key={item.stage}>
        <strong>{activityLabel(item.stage)}</strong> · {activityStatusLabel(item.status, item.detail)}：{item.detail}
      </li>)}</ol> : <p>尚無探索紀錄。</p>}
    </details>
    <label className="exploration-select-label">
      <input type="checkbox" checked={selected} disabled={disabled && !selected} onChange={() => onToggle(school.school_id)} />
      {selected ? '已選擇深入研究' : '選入 Step 5 深入研究'}
    </label>
  </article>
}

export function ExplorationRanking({ sessionId, onSelectSchool, onSupplementHomeFacts, onSupplementHomeRules, onExplorationStart }: ExplorationRankingProps) {
  const [jobId, setJobId] = useState<string | null>(null)
  const [job, setJob] = useState<ExplorationJobResponse | null>(null)
  const [ranking, setRanking] = useState<ExplorationRankingResponse | null>(null)
  const [weights, setWeights] = useState<Record<string, number>>({})
  const [showAll, setShowAll] = useState(false)
  const [showAllUnknown, setShowAllUnknown] = useState(false)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [selectionRevision, setSelectionRevision] = useState(0)
  const [researchedIds, setResearchedIds] = useState<string[]>([])
  const [savingSelection, setSavingSelection] = useState(false)
  const [starting, setStarting] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [pollGeneration, setPollGeneration] = useState(0)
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
          if (result.data.selection?.selection_version === result.data.selection_version) {
            setSelectedIds(result.data.selection.school_ids)
            setSelectionRevision(result.data.selection.revision)
            setResearchedIds(result.data.selection.researched_school_ids)
          } else {
            setSelectedIds([])
            setSelectionRevision(0)
            setResearchedIds(result.data.selection?.researched_school_ids ?? [])
          }
          setWeights(result.data.weights)
          pendingWeightsRef.current = result.data.weights
          setError(null)
        } else if (!(result.error.kind === 'http' && result.error.status === 404)) {
          setError(responseError(result.error.kind === 'http' ? result.error.status : null))
        }
      }
      if (activeJobStatuses.has(progress.data.status) ||
        ((progress.data.status === 'complete' || progress.data.status === 'partial') &&
          !canShowSchoolResults(progress.data, rankingRef.current, activeJobId))) {
        timeout = setTimeout(() => void poll(), POLL_INTERVAL_MS)
      }
    }

    void poll()
    return () => {
      active = false
      if (timeout !== undefined) clearTimeout(timeout)
    }
  }, [jobId, sessionId, pollGeneration])

  async function retryIncomplete() {
    if (!sessionId || !jobId || retrying) return
    setRetrying(true)
    const result = await retryExploration(sessionId, jobId)
    setRetrying(false)
    if (!result.ok) {
      setError(responseError(result.error.kind === 'http' ? result.error.status : null))
      return
    }
    setError(null)
    setJob((current) => current ? { ...current, status: 'queued', attempt: result.data.attempt } : current)
    setPollGeneration((value) => value + 1)
  }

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

  function toggleSchool(schoolId: string) {
    setSelectedIds((current) => current.includes(schoolId)
      ? current.filter((id) => id !== schoolId)
      : current.length < 5 && new Set([...researchedIds, ...current, schoolId]).size <= 5
        ? [...current, schoolId] : current)
  }

  async function confirmSelection() {
    if (!sessionId || retrying || !canShowSchoolResults(job, ranking, jobId) || !ranking || !selectedIds.length || savingSelection) return
    setSavingSelection(true)
    const result = await saveSchoolSelection(sessionId, ranking.selection_version, selectionRevision, selectedIds)
    setSavingSelection(false)
    if (!result.ok) {
      setError('選校版本或五校名額已更新，請重新載入 Step 4 後再試。')
      return
    }
    setSelectionRevision(result.data.revision)
    setResearchedIds(result.data.researched_school_ids)
    const first = ranking.all.find((school) => school.school_id === selectedIds[0])
      ?? ranking.unknown.find((school) => school.school_id === selectedIds[0])
    if (first) onSelectSchool({ schoolId: first.school_id, schoolName: first.school_name })
  }

  const rankedSchools = ranking ? (showAll ? ranking.all : ranking.top10) : []
  const unknownSchools = ranking ? (showAllUnknown ? ranking.unknown : ranking.unknown.slice(0, 10)) : []
  const hasAdditionalSchools = Boolean(ranking && ranking.all.length > ranking.top10.length)
  const currentJob = job?.job_id === jobId ? job : null
  const currentRanking = ranking?.job_id === jobId ? ranking : null
  const showSchoolResults = !retrying && canShowSchoolResults(job, ranking, jobId)
  const isResearching = retrying || Boolean(currentJob && activeJobStatuses.has(currentJob.status))
  const waitingForFinalRanking = Boolean(!retrying && currentJob &&
    (currentJob.status === 'complete' || currentJob.status === 'partial') && !showSchoolResults)
  const homeRulesMissing = currentRanking?.ranking_mode === 'preference_exploration' || Boolean(currentRanking?.home_rules_missing)
  const outcomesBySchool = new Map(currentJob?.outcomes.map((outcome) => [outcome.school_id, outcome]) ?? [])

  return (
    <section className="exploration-ranking-panel" aria-labelledby="exploration-ranking-heading">
      <h2 id="exploration-ranking-heading">學校簡介與選校比較</h2>
      <p className="exploration-disclaimer">{!currentRanking
        ? '正在整理學校資料，完成後會顯示比較結果。'
        : homeRulesMissing
        ? currentRanking.score_enabled
          ? '依 Step 3 已確認偏好整理探索順序；每所學校的本校申請資格仍待公告核對。'
          : currentRanking.preferences.length
            ? '已記錄偏好，但目前沒有足夠資料可比較；先依穩定順序列出學校，本校申請資格仍待核對。'
            : '目前沒有已確認偏好，先依穩定順序列出學校；本校申請資格仍待公告核對。'
        : currentRanking.estimated
          ? '依學校清單 PDF 初判申請條件，再以 Step 3 已確認偏好估計相對適配程度；估計名次仍需核對實際申請條件。'
          : '先依本校條件初篩，再依已確認偏好比較；仍須核對交換校限制。'}</p>
      {isResearching && <p className="provisional-ranking" role="status">全部學校研究結束後，會一起顯示排名與學校介紹。</p>}
      {waitingForFinalRanking && <p className="provisional-ranking" role="status">正在整理最終排名，完成後會一起顯示學校介紹。</p>}
      {homeRulesMissing && <div className="exploration-home-rules-callout" role="status">
        <strong>{currentRanking?.score_enabled ? '偏好探索排序' : '學校清單'} · 本校資格待核對</strong>
        <p>{currentRanking?.home_rules_missing
          ? '缺少申請者所屬大學的交換甄選公告。此順序只比較偏好，不能視為符合申請資格；補充公告後會改為本校條件初排。'
          : '本校交換甄選公告已上傳，但資格條款尚未完成核對。此順序只比較偏好，不能視為符合申請資格；確認條款後會改為本校條件初排。'}</p>
        <button type="button" onClick={onSupplementHomeRules ?? onSupplementHomeFacts}>補充本校資格公告</button>
      </div>}
      {currentJob && <ProgressSummary job={currentJob} homeRulesMissing={homeRulesMissing} />}
      {jobId && !currentJob && !starting && <p role="status">正在載入新一輪探索進度…</p>}
      {(currentJob?.status === 'partial' || currentJob?.status === 'failed') &&
        (currentJob.attempt ?? 1) < 5 && <button type="button" className="secondary-button" disabled={retrying}
          onClick={() => void retryIncomplete()}>{retrying ? '正在重試…' : '重試未完成的研究'}</button>}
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

      {showSchoolResults && ranking && ranking.preferences.length > 0 && <fieldset className="exploration-weights">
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

      {showSchoolResults && ranking && <div className="exploration-results">
        <div className="exploration-list-heading">
          <h3>{showAll ? `完整清單（${ranking.all.length} 所）` : ranking.score_enabled ? `${ranking.estimated ? '預估' : ''}前 10 名（${ranking.top10.length} 所）` : `學校清單（${ranking.top10.length} 所）`}</h3>
          {hasAdditionalSchools && <button className="secondary-button" type="button" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
            {showAll ? `收合完整${ranking.score_enabled ? '排名' : '清單'}` : `查看完整${ranking.score_enabled ? '排名' : '清單'}（${ranking.all.length}）`}
          </button>}
        </div>
        {rankedSchools.length > 0
          ? <div className="exploration-school-list">{rankedSchools.map((school) => <RankedSchoolCard key={school.school_id} school={school} researchOutcome={outcomesBySchool.get(school.school_id)} selected={selectedIds.includes(school.school_id)} disabled={selectedIds.length >= 5 || new Set([...researchedIds, ...selectedIds, school.school_id]).size > 5} onToggle={toggleSchool} />)}</div>
          : <p>目前沒有可列出的學校。</p>}

        {ranking.unknown.length > 0 && <section className="exploration-unknown" aria-labelledby="exploration-unknown-heading">
          <h3 id="exploration-unknown-heading">本校資格待核對（共 {ranking.unknown.length} 所）</h3>
          <p>這些學校目前沒有足夠本校資格證據，可先閱讀學校簡介。</p>
          <div className="exploration-school-list">{unknownSchools.map((school) => <RankedSchoolCard key={school.school_id} school={school} researchOutcome={outcomesBySchool.get(school.school_id)} selected={selectedIds.includes(school.school_id)} disabled={selectedIds.length >= 5 || new Set([...researchedIds, ...selectedIds, school.school_id]).size > 5} onToggle={toggleSchool} />)}</div>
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
            {school.school_list_fit && <p>依學校清單 PDF 初判：{school.school_list_fit.source_title}{school.school_list_fit.source_page ? ` 第 ${school.school_list_fit.source_page} 頁` : ''}</p>}
            <ul>
              {school.school_list_fit?.checks.filter((check) => check.status === 'unmet').map((check, index) =>
                <li key={`pdf-${check.field}-${index}`}>{check.reason}</li>)}
              {school.mismatch_reasons.map((reason, index) => <li key={`${index}-${reason}`}>{reason}</li>)}
            </ul>
          </li>)}</ul>
        </section>}
      </div>}
      {showSchoolResults && ranking && <aside className="exploration-selection-tray" aria-label="已選學校">
        <strong>已選 {selectedIds.length}／5</strong>
        <div className="exploration-selected-pills">{selectedIds.map((id) => {
          const school = [...ranking.all, ...ranking.unknown].find((item) => item.school_id === id)
          return <button key={id} type="button" onClick={() => toggleSchool(id)} aria-label={`移除 ${school?.school_name ?? id}`}>{school?.school_name ?? id} ×</button>
        })}</div>
        <button type="button" disabled={!selectedIds.length || savingSelection} onClick={() => void confirmSelection()}>{savingSelection ? '正在保存選校…' : '確認選校，進入 Step 5'}</button>
      </aside>}
    </section>
  )
}
