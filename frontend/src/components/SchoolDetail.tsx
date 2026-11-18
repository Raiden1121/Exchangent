import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  documentFileUrl, getExplorationRanking, getSchoolComparison, getSchoolConversation, getSchoolDetail, getSchoolSelection,
  sendSchoolConversationMessage, startSchoolResearchBatch,
  type ExplorationSchoolFact, type SchoolConversationMessage, type SchoolDetailCostFact,
  type ExplorationRankingResponse, type SchoolComparisonResponse, type SchoolDetailResponse,
} from '../api/client'
import { SchoolComparison, schoolSourceAnchor } from './SchoolComparison'
import { SchoolResearchProgress } from './SchoolResearchProgress'
import { isSchoolResearchReady } from './schoolResearchStatus'

interface SchoolDetailProps {
  sessionId: string | null
  schoolId: string | null
  onBackToRanking: () => void
  onSelectSchool?: (school: { schoolId: string; schoolName: string }) => void
  onSupplementHomeRules?: () => void
  onSupplementHomeFacts?: () => void
}

const topics: Array<{ field: string; title: string; facts: (detail: SchoolDetailResponse) => ExplorationSchoolFact[] }> = [
  { field: 'overview', title: '學校介紹', facts: (detail) => detail.overview },
  { field: 'courses', title: '課程', facts: (detail) => detail.courses },
  { field: 'housing', title: '住宿', facts: (detail) => detail.housing },
  { field: 'transport', title: '交通', facts: (detail) => detail.transport },
  { field: 'student_life', title: '學生生活', facts: (detail) => detail.student_life },
  { field: 'support_services', title: '學生支援', facts: (detail) => detail.other_facts.support_services ?? [] },
]
const topicNames: Record<string, string> = Object.fromEntries(topics.map((topic) => [topic.field, topic.title]))
topicNames.programs = '交換方案'
topicNames.living_cost = '生活費'
topicNames.campus_city = '校區城市'

function sourceNumber(detail: SchoolDetailResponse, sourceId: string): number {
  return detail.sources.findIndex((source) => source.source_id === sourceId) + 1
}

function sourceLink(detail: SchoolDetailResponse, fact: ExplorationSchoolFact) {
  const number = sourceNumber(detail, fact.source_id)
  return number > 0 ? <a href={`#${schoolSourceAnchor(detail.school_id, fact.source_id)}`} aria-label={`查看來源 ${number}`}>[{number}]</a> : null
}

function conciseChineseSummary(value: string): boolean {
  const chinese = (value.match(/[\u3400-\u9fff]/gu) ?? []).length
  const latin = (value.match(/[A-Za-z]/g) ?? []).length
  return chinese >= 4 && chinese * 5 >= latin && value.length <= 240
}

const summaryIssueMessages: Record<string, string> = {
  azure_unavailable: 'Azure LLM 尚未設定或暫時無法使用，因此沒有產生中文說明。',
  generation_failed: 'LLM 摘要生成失敗，尚未產生可引用的中文說明。',
  validation_failed: 'LLM 已回覆，但內容未通過來源核對，所以暫不顯示。',
  no_summary: 'LLM 沒有產生可用的中文摘要。',
  not_generated: 'LLM 未產生這個主題的中文摘要。',
}

function summaryIssueMessage(detail: SchoolDetailResponse, field: string): string {
  const issue = detail.detail_summary?.issues?.[field] ?? detail.detail_summary?.failure_reason
  if (issue && summaryIssueMessages[issue]) return summaryIssueMessages[issue]
  const activity = [...(detail.research_progress.activity ?? [])]
    .reverse()
    .find((item) => item.stage === 'summary')
  if (activity && ['failed', 'missing'].includes(activity.status)) return activity.detail
  return 'LLM 尚未產生可引用的繁體中文說明；可展開查看來源原文。'
}

function TopicSection({ detail, field, title, facts, supplementalSummary }: { detail: SchoolDetailResponse; field: string; title: string; facts: ExplorationSchoolFact[]; supplementalSummary?: { text: string; fact_ids: string[] } | null }) {
  const summary = detail.detail_summary?.sections[field] ?? supplementalSummary
  const cited = summary?.fact_ids.map((id) => detail.facts.find((fact) => fact.id === id)).filter((fact): fact is ExplorationSchoolFact => Boolean(fact)) ?? []
  const hasChineseSummary = Boolean(summary?.text && cited.length && conciseChineseSummary(summary.text))
  const originalFacts = facts.filter((fact) => fact.excerpt || fact.value)
  return <section className="school-detail-section school-detail-topic" aria-label={title}>
    <h3>{title}</h3>
    {hasChineseSummary ? <p>{summary?.text} {cited.map((fact) => <span key={fact.id}>{sourceLink(detail, fact)} </span>)}</p>
      : originalFacts.length ? <p className="school-detail-summary-status"><strong>中文說明尚未完成</strong>：{summaryIssueMessage(detail, field)}</p>
        : <p className="school-detail-unknown">尚無可核對的{title}資料。</p>}
    {facts.some((fact) => fact.status === 'stale') && <p className="school-detail-fact-warning">部分來源年份未明或較早，僅供參考；實際資訊請以來源頁面為準。</p>}
    {facts.some((fact) => fact.status === 'conflict') && <p className="school-detail-fact-warning">來源有衝突，請查看頁尾原文。</p>}
    {originalFacts.length > 0 && <details className="school-topic-originals">
      <summary>查看{title}來源原文（{originalFacts.length}）</summary>
      <ul>{originalFacts.map((fact) => <li key={fact.id}>
        <strong>{sourceLink(detail, fact)}</strong>
        <blockquote>{fact.excerpt || fact.value}</blockquote>
      </li>)}</ul>
    </details>}
  </section>
}

function costRange(facts: SchoolDetailCostFact[]): SchoolDetailCostFact | null {
  const usable = facts.filter((fact) => fact.status === 'usable' && fact.monthly_range)
  return usable.find((fact) => fact.monthly_range?.source_scope === 'school') ?? usable[0] ?? null
}

function referenceForCitation(detail: SchoolDetailResponse, citation: NonNullable<SchoolConversationMessage['citations']>[number]): number {
  const sourceId = citation.source_id
  if (sourceId) return sourceNumber(detail, sourceId)
  return detail.sources.findIndex((source) =>
    (citation.url && source.url === citation.url) ||
    (citation.document_id && source.document_id === citation.document_id &&
      (citation.page == null || source.page_number === citation.page)),
  ) + 1
}

export function SchoolDetail({ sessionId, schoolId, onBackToRanking, onSelectSchool, onSupplementHomeRules, onSupplementHomeFacts }: SchoolDetailProps) {
  const [detail, setDetail] = useState<SchoolDetailResponse | null>(null)
  const [detailContext, setDetailContext] = useState<{ sessionId: string; schoolId: string; selectionVersion: string } | null>(null)
  const [comparison, setComparison] = useState<SchoolComparisonResponse | null>(null)
  const [ranking, setRanking] = useState<ExplorationRankingResponse | null>(null)
  const [pendingSource, setPendingSource] = useState<{ schoolId: string; sourceId: string } | null>(null)
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [schoolNames, setSchoolNames] = useState<Record<string, string>>({})
  const [selectionVersion, setSelectionVersion] = useState<string | null>(null)
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null)
  const [selectionAttempt, setSelectionAttempt] = useState(0)
  const [refreshRevision, setRefreshRevision] = useState(0)
  const [messages, setMessages] = useState<SchoolConversationMessage[]>([])
  const [question, setQuestion] = useState('')
  const [asking, setAsking] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [batchError, setBatchError] = useState<string | null>(null)
  const [comparisonError, setComparisonError] = useState<string | null>(null)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [batchStarting, setBatchStarting] = useState(false)
  const requestEpoch = useRef(0)

  useEffect(() => {
    if (!sessionId) return
    let active = true
    setSelectedIds([])
    setSelectedSessionId(null)
    setSelectionVersion(null)
    setComparison(null)
    setRanking(null)
    setDetail(null)
    setDetailContext(null)
    setBatchError(null)
    void getSchoolSelection(sessionId).then(async (selection) => {
      if (!active) return
      if (!selection.ok || !selection.data.school_ids.length || !selection.data.selection_version) {
        setBatchError(selection.ok ? '請先在 Step 4 選擇學校。' : '無法讀取選校清單，請重試或返回 Step 4。')
        return
      }
      setSelectedIds(selection.data.school_ids)
      setSelectedSessionId(sessionId)
      setSchoolNames(Object.fromEntries((selection.data.schools ?? []).map((item) => [item.school_id, item.school_name])))
      setSelectionVersion(selection.data.selection_version)
      void getExplorationRanking(sessionId).then((result) => {
        if (active && result.ok && result.data.selection_version === selection.data.selection_version &&
          ['complete', 'partial'].includes(result.data.status)) setRanking(result.data)
      })
      setBatchStarting(true)
      const batch = await startSchoolResearchBatch(sessionId, selection.data.selection_version)
      if (!active) return
      setBatchStarting(false)
      if (!batch.ok) setBatchError('深入研究暫時無法啟動，請重試。')
      setRefreshRevision((current) => current + 1)
    })
    return () => { active = false }
  }, [sessionId, selectionAttempt])

  async function retryBatch() {
    if (!sessionId) return
    if (!selectionVersion) { setSelectionAttempt((current) => current + 1); return }
    setBatchStarting(true)
    setBatchError(null)
    const result = await startSchoolResearchBatch(sessionId, selectionVersion)
    setBatchStarting(false)
    if (!result.ok) setBatchError('深入研究暫時無法啟動，請重試。')
    setRefreshRevision((current) => current + 1)
  }

  useEffect(() => {
    if (!sessionId || !selectedIds.length) return
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    async function refreshComparison() {
      const response = await getSchoolComparison(sessionId!)
      if (!active) return
      if (response.ok && selectionVersion && response.data.selection_version !== selectionVersion) {
        setComparison(null)
        setComparisonError('選校資料已更新，請返回 Step 4 重新確認。')
        return
      }
      setComparisonError(response.ok ? null : '比較表暫時無法更新，正在重試。')
      if (response.ok) setComparison(response.data)
      if (!response.ok || selectedIds.some((id) => {
        const school = response.data.schools.find((item) => item.school_id === id)
        return !school || ['not_started', 'queued', 'running', 'stale'].includes(school.research_progress.status)
      })) {
        timer = setTimeout(() => void refreshComparison(), 3000)
      }
    }
    void refreshComparison()
    return () => { active = false; if (timer) clearTimeout(timer) }
  }, [sessionId, selectedIds, selectionVersion, refreshRevision])

  useEffect(() => {
    if (!pendingSource || !detail || !detailContext || detailContext.sessionId !== sessionId ||
      detailContext.selectionVersion !== selectionVersion || pendingSource.schoolId !== schoolId ||
      pendingSource.schoolId !== detail.school_id || !selectedIds.includes(schoolId) ||
      !isSchoolResearchReady(detail.research_progress.status)) return
    const anchor = schoolSourceAnchor(pendingSource.schoolId, pendingSource.sourceId)
    const target = document.getElementById(anchor)
    if (!target) return
    target.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    setPendingSource(null)
  }, [detail, detailContext, pendingSource, schoolId, selectedIds, selectionVersion, sessionId])

  useEffect(() => {
    if (!sessionId || !schoolId || !selectionVersion || selectedSessionId !== sessionId ||
      !selectedIds.includes(schoolId)) { setLoading(false); return }
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const epoch = ++requestEpoch.current
    setDetail(null)
    setDetailContext(null)
    setMessages([])
    setQuestion('')
    setAsking(false)
    setPendingSource((current) => current?.schoolId === schoolId ? current : null)
    setError(null)
    setDetailError(null)
    setLoading(true)
    async function refresh() {
      const result = await getSchoolDetail(sessionId!, schoolId!)
      if (!active || requestEpoch.current !== epoch) return
      if (!result.ok || result.data.school_id !== schoolId) {
        setLoading(false)
        setDetailError('無法讀取這所學校的資料，請重試或回到 Step 4 檢查選校。')
        return
      }
      setDetail(result.data)
      setDetailContext({ sessionId: sessionId!, schoolId: schoolId!, selectionVersion: selectionVersion! })
      setSchoolNames((current) => ({ ...current, [schoolId!]: result.data.school_name }))
      setLoading(false)
      if (isSchoolResearchReady(result.data.research_progress.status)) {
        const conversation = await getSchoolConversation(sessionId!, schoolId!)
        if (active && requestEpoch.current === epoch && conversation.ok) setMessages(conversation.data.messages)
      } else {
        setMessages([])
      }
      if (['queued', 'running', 'not_started', 'stale'].includes(result.data.research_progress.status)) {
        timer = setTimeout(() => void refresh(), 2500)
      }
    }
    void refresh()
    return () => { active = false; if (timer) clearTimeout(timer) }
  }, [sessionId, schoolId, selectionVersion, selectedSessionId, selectedIds, refreshRevision])

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!sessionId || !schoolId || !selectedIds.includes(schoolId) || !detail || detail.school_id !== schoolId ||
      detailContext?.sessionId !== sessionId || detailContext?.schoolId !== schoolId ||
      detailContext?.selectionVersion !== selectionVersion ||
      !isSchoolResearchReady(detail.research_progress.status) || !question.trim() || asking) return
    const epoch = requestEpoch.current
    const submitted = question.trim()
    setAsking(true)
    setError(null)
    const result = await sendSchoolConversationMessage(sessionId, schoolId, submitted)
    if (requestEpoch.current !== epoch) return
    setAsking(false)
    if (!result.ok) { setError('學校對話暫時無法完成，請稍後重試。'); return }
    setMessages((current) => [...current, ...result.data.messages])
    setQuestion('')
  }

  const homeRulesMissing = detail?.programs.some((program) => program.home_issues?.includes('home_rules_missing')) ?? false
  const homeFactsMissing = !homeRulesMissing && (detail?.programs.some((program) => program.home_status === 'unknown') ?? false)
  const selectedCost = costRange(detail?.living_cost ?? [])
  const partialCosts = detail?.living_cost.filter((fact) => fact.status !== 'conflict' && !fact.monthly_range) ?? []
  const programFacts = detail?.facts.filter((fact) => fact.field === 'programs' && fact.status === 'usable') ?? []
  const programSummary = detail?.detail_summary?.sections.programs
  const programSummaryFacts = programSummary?.fact_ids
    .map((id) => detail?.facts.find((fact) => fact.id === id))
    .filter((fact): fact is ExplorationSchoolFact => Boolean(fact)) ?? []
  const hasChineseProgramSummary = Boolean(
    programSummary?.text && conciseChineseSummary(programSummary.text) && programSummaryFacts.length,
  )
  const cityFact = detail?.other_facts.campus_city?.find((fact) => fact.status === 'usable')
  const groupedSources = detail ? Object.entries(detail.sources.reduce<Record<string, SchoolDetailResponse['sources']>>((groups, source) => {
    const matching = detail.facts.filter((item) => item.source_id === source.source_id)
    const fact = matching.find((item) => topicNames[item.field]) ?? matching[0]
    const topic = topicNames[fact?.field ?? ''] ?? (source.source_type === 'home_pdf' ? '交換方案' : '其他資料')
    ;(groups[topic] ??= []).push(source)
    return groups
  }, {})) : []
  const selectedSchools = selectedSessionId === sessionId ? selectedIds.map((id) => ({ school_id: id, school_name: schoolNames[id] ?? id })) : []
  const currentComparison = selectedSessionId === sessionId && comparison?.selection_version === selectionVersion ? comparison : null
  const currentRanking = selectedSessionId === sessionId && ranking?.selection_version === selectionVersion ? ranking : null
  const rankedSchool = currentRanking && schoolId ? [...currentRanking.all, ...currentRanking.unknown, ...currentRanking.ineligible]
    .find((school) => school.school_id === schoolId) : null
  const overviewSummary = rankedSchool?.summary?.status === 'ready' ? rankedSchool.summary.sentences.find((sentence) =>
    sentence.fact_ids.length > 0 && sentence.fact_ids.every((id) => detail?.facts.some((fact) =>
      fact.id === id && fact.status === 'usable' && fact.field === 'overview'))) : null
  const estimatedCost = rankedSchool?.preference_matches.find((match) =>
    match.status !== 'unknown' && match.estimate_range?.includes_housing === true &&
    match.estimate_range.lower >= 0 && match.estimate_range.upper >= match.estimate_range.lower) ?? null
  const currentDetail = Boolean(detail && detailContext?.sessionId === sessionId &&
    detailContext?.schoolId === schoolId && detailContext?.selectionVersion === selectionVersion)
  const detailReady = Boolean(currentDetail && detail && schoolId && detail.school_id === schoolId &&
    selectedIds.includes(schoolId) && isSchoolResearchReady(detail.research_progress.status))

  return <section className="school-detail-panel" aria-labelledby="school-detail-heading">
    {selectedSchools.length > 0 && <SchoolResearchProgress selectedSchools={selectedSchools} comparison={currentComparison}
      selectedSchoolId={schoolId} selectedProgress={currentDetail && detail ? detail.research_progress : null}
      onRetry={() => void retryBatch()} />}
    {comparisonError && <p role="alert">{comparisonError}</p>}
    {currentComparison && <SchoolComparison comparison={currentComparison} selectedSchools={selectedSchools}
      rankedSchools={currentRanking ? [...currentRanking.all, ...currentRanking.unknown, ...currentRanking.ineligible] : []} selectedSchoolId={schoolId}
      onSelect={(school) => onSelectSchool?.(school)}
      onSourceSelect={(selectedSchoolId, sourceId) => {
        setPendingSource({ schoolId: selectedSchoolId, sourceId })
        if (selectedSchoolId !== schoolId) {
          const school = currentComparison.schools.find((item) => item.school_id === selectedSchoolId)
          if (school) onSelectSchool?.({ schoolId: selectedSchoolId, schoolName: school.school_name })
        }
      }} />}
    <div className="school-detail-navigation">
      <button type="button" className="secondary-button" onClick={onBackToRanking}>← 返回 Step 4 選校</button>
      {selectedIds.length > 0 && <nav aria-label="深入研究學校切換">{selectedIds.map((id, index) => <button
        key={id} type="button" className={id === schoolId ? 'active' : 'secondary-button'}
        aria-current={id === schoolId ? 'page' : undefined}
        onClick={() => onSelectSchool?.({ schoolId: id, schoolName: schoolNames[id] ?? `學校 ${index + 1}` })}
      >{schoolNames[id] ?? `學校 ${index + 1}`}</button>)}</nav>}
    </div>
    {loading && <p role="status">正在讀取所選學校資料…</p>}
    {error && <p role="alert">{error}</p>}
    {batchError && <div className="school-research-error" role="alert"><p>{batchError}</p>
      <button type="button" className="secondary-button" disabled={batchStarting} onClick={() => void retryBatch()}>重試研究</button></div>}
    {detailError && <div className="school-research-error" role="alert"><p>{detailError}</p>
      <button type="button" className="secondary-button" disabled={batchStarting} onClick={() => void retryBatch()}>重試研究</button></div>}
    {!loading && !detailReady && schoolId && !detailError && <header className="school-detail-heading">
      <h2 id="school-detail-heading">{(selectedSessionId === sessionId ? schoolNames[schoolId] : null) ??
        (currentDetail && detail ? detail.school_name : null) ?? '所選學校'}</h2>
      <p>{currentDetail && detail?.research_progress.status === 'failed' ? '這所學校的研究未完成，請展開上方紀錄重試。'
        : currentDetail && detail?.research_progress.status === 'stale' ? '選校或資料版本已更新，完成本輪研究後會顯示資料。'
          : '正在整理這所學校；完成後會自動顯示介紹、交換方案與來源。'}</p>
    </header>}
    {detailReady && detail && <>
      <header className="school-detail-heading">
        <p>{detail.city ? `${detail.city} · ` : detail.region ? `${detail.region} · ` : ''}{detail.country} {cityFact && sourceLink(detail, cityFact)}</p>
        <h2 id="school-detail-heading">{detail.school_name}</h2>
        <p>依主題深入整理；每一項資訊可用編號跳到頁尾來源。</p>
      </header>
      {(detail.linked_materials?.length ?? 0) > 0 && <section className="school-linked-materials" aria-label="已對應的上傳學校資料">
        <h3>已對應的上傳學校資料</h3><p>以下 PDF 頁面只供這所學校的詳情與對話檢索，回答仍須核對引用原文。</p>
        <ul>{detail.linked_materials?.map((page) => <li key={page.source_id}>
          <a href={`#${schoolSourceAnchor(detail.school_id, page.source_id)}`}>{page.title} · 第 {page.page_number} 頁</a>
        </li>)}</ul>
      </section>}
      {homeRulesMissing && <section className="school-home-action" role="status">
        <strong>本校資格待核對：缺少本校甄選公告</strong>
        <p>「本校」是申請者所屬大學；需要該校的交換申請簡章才能核對申請資格。目前的偏好排序不代表符合資格。</p>
        {onSupplementHomeRules && <button type="button" onClick={onSupplementHomeRules}>補充本校甄選公告</button>}
      </section>}
      {homeFactsMissing && <section className="school-home-action" role="status">
        <strong>本校資格仍有待補的個人條件</strong>
        {onSupplementHomeFacts && <button type="button" onClick={onSupplementHomeFacts}>返回 Step 3 補充</button>}
      </section>}
      {detail.host_status.status === 'restriction_mismatch' && <section className="school-host-mismatch" role="alert">
        <strong>{detail.host_status.label}</strong>
        <ul>{detail.host_status.reasons.map((reason, index) => <li key={index}>{typeof reason === 'string' ? reason : reason.reason}</li>)}</ul>
      </section>}
      {rankedSchool?.preference_matches.length ? <section className="school-detail-section school-detail-preferences" aria-label="偏好預估">
        <h3>Step 4 偏好預估</h3>
        <ul>{rankedSchool.preference_matches.map((match) => <li key={match.preference_id ?? `${match.key}-${match.value}`}>
          <strong>{match.value}</strong>：{match.estimate_value || match.explanation || '尚無可用預估'}
          {match.estimate_range && match.status !== 'unknown' && <span> · 約 {match.estimate_range.unit} {match.estimate_range.lower}–{match.estimate_range.upper}
            {match.estimate_range.includes_housing && '／月（含住宿）'}</span>}
          {match.estimate_basis && match.estimate_basis !== 'unknown' && <small>依據：{match.estimate_basis === 'general_knowledge' ? '模型一般知識推估' : match.estimate_basis === 'mixed' ? '來源與模型推估' : '公開來源'}</small>}
          {match.estimate_uncertainty && <small>不確定性：{match.estimate_uncertainty}</small>}
        </li>)}</ul>
      </section> : null}
      <div className="school-detail-grid">
        <TopicSection detail={detail} {...topics[0]} facts={topics[0].facts(detail)} supplementalSummary={overviewSummary} />
        <section className="school-detail-section" aria-label="交換方案">
          <h3>交換方案</h3>
          {hasChineseProgramSummary ? <p>{programSummary?.text} {programSummaryFacts.map((fact) =>
            <span key={fact.id}>{sourceLink(detail, fact)} </span>,
          )}</p> : programFacts.length ? <p className="school-detail-summary-status"><strong>中文說明尚未完成</strong>：{summaryIssueMessage(detail, 'programs')}</p> : <p className="school-detail-unknown">尚無可核對的交換方案資料。</p>}
          {detail.programs.length ? <div className="school-detail-program-list">{detail.programs.map((program) => <article className="school-detail-program" key={program.candidate_id}>
            <h4>{program.program || '交換方案'}</h4>
            <dl><div><dt>名額</dt><dd>{program.quota || '尚無資料'}</dd></div>
              <div><dt>語言條件</dt><dd>{program.language ? (
                programSummary?.fact_ids.some((id) => detail.facts.some((fact) => fact.id === id && fact.source_id === `home-row:${program.source.document_id}:${program.source.page || 0}`))
                  ? '詳見上方中文說明。' : '已找到 PDF 語言條件，中文說明暫時未完成。'
              ) : '尚無資料'}
                {program.language && <details><summary>查看 PDF 原文語言條件</summary><p>{program.language}</p></details>}
              </dd></div></dl>
            {program.notes && <details><summary>查看 PDF 原文備註</summary><p>{program.notes}</p></details>}
            {program.source.page && <small>{program.source.title} · 第 {program.source.page} 頁 {(() => {
              const number = detail.sources.findIndex((item) => item.document_id === program.source.document_id && item.page_number === program.source.page) + 1
              return number > 0 ? <a href={`#${schoolSourceAnchor(detail.school_id, detail.sources[number - 1].source_id as string)}`}>[{number}]</a> : null
            })()}</small>}
          </article>)}</div> : <p className="school-detail-unknown">目前沒有方案資料。</p>}
          {programFacts.length > 0 && <details className="school-topic-originals">
            <summary>查看交換方案來源原文（{programFacts.length}）</summary>
            <ul>{programFacts.map((fact) => <li key={fact.id}>
              <strong>{sourceLink(detail, fact)}</strong>
              <blockquote>{fact.excerpt || fact.value}</blockquote>
            </li>)}</ul>
          </details>}
        </section>
        {topics.slice(1, 3).map((topic) => <TopicSection key={topic.field} detail={detail} {...topic} facts={topic.facts(detail)} />)}
        <section className="school-detail-section" aria-label="生活費"><h3>生活費</h3>
          {detail.school_cost ? <>
            {detail.school_cost.monthly_budget ? <p>{detail.school_cost.monthly_budget.status === 'comparable' ? '學生完整月預算' : '完整月預算參考'}：
              {detail.school_cost.monthly_budget.currency} {detail.school_cost.monthly_budget.lower}–{detail.school_cost.monthly_budget.upper}／月。
              {detail.school_cost.monthly_budget.reason} {(() => {
                const linked = detail.facts.find((fact) => fact.source_id === detail.school_cost?.monthly_budget?.source_id)
                return linked ? sourceLink(detail, linked) : null
              })()}</p> : estimatedCost?.estimate_range ? <p>Step 4 模型預估（含住宿，非核對月費）：
                {estimatedCost.estimate_range.unit} {estimatedCost.estimate_range.lower}–{estimatedCost.estimate_range.upper}／月。
                {estimatedCost.estimate_uncertainty}</p>
                : <p className="school-detail-unknown">尚無可比較的完整月生活費。{detail.school_cost.comparison_reason}</p>}
            {detail.school_cost.partial_prices.length > 0 && <><h4>已找到但不能合計的部分價格</h4>
              <ul>{detail.school_cost.partial_prices.map((price) => <li key={price.fact_id}>
                {price.item}：{price.currency} {price.amount}{price.period ? `／${price.period}` : ''}
                {(() => { const linked = detail.facts.find((fact) => fact.id === price.fact_id); return linked ? sourceLink(detail, linked) : null })()}
              </li>)}</ul><p>部分價格不換算成完整月費，也不參與預算排名。</p></>}
            {detail.school_cost.city_index && <p>相對消費指標 {detail.school_cost.city_index.value}（{detail.school_cost.city_index.baseline}，
              {detail.school_cost.city_index.includes_rent ? '含房租' : '不含房租'}；{detail.school_cost.city_index.period}）。
              此指標不是學生月花費。<a href={detail.school_cost.city_index.source_url} target="_blank" rel="noreferrer">指標來源</a></p>}
          </> : <>
            {selectedCost?.monthly_range ? <><p>完整月費（原幣）：{selectedCost.monthly_range.currency} {selectedCost.monthly_range.lower}–{selectedCost.monthly_range.upper}／月 {sourceLink(detail, selectedCost)}</p>
              {selectedCost.monthly_range.lower_twd === null && <p>跨幣別預算比較仍未知：{selectedCost.estimate?.unknown_reason ?? '缺少可核對的匯率或日期。'}</p>}</>
              : estimatedCost?.estimate_range ? <p>Step 4 模型預估（含住宿，非核對月費）：
                {estimatedCost.estimate_range.unit} {estimatedCost.estimate_range.lower}–{estimatedCost.estimate_range.upper}／月。
                {estimatedCost.estimate_uncertainty}</p>
              : <p className="school-detail-unknown">尚無可比較的完整月生活費。</p>}
            {partialCosts.length > 0 && <><h4>已找到但不能合計的部分價格</h4><ul>{partialCosts.map((fact) => <li key={fact.id}>
              {fact.value} {sourceLink(detail, fact)}<p>{fact.unknown_reason}{fact.status === 'stale' ? ' 資料年度未明或已過期，僅供參考。' : ''}</p>
            </li>)}</ul><p>上述數字不會換算成完整月費，也不參與預算排名。</p></>}
          </>}
        </section>
        {topics.slice(3).map((topic) => <TopicSection key={topic.field} detail={detail} {...topic} facts={topic.facts(detail)} />)}
      </div>
      {detail.research_progress.status === 'partial' && <p className="school-detail-missing">部分主題仍缺少可核對資料；各主題已逐項標示。</p>}
      <section className="school-questions" aria-labelledby="school-question-heading">
        <h3 id="school-question-heading">和 {detail.school_name} 的研究 Agent 對話</h3>
        <p>每次回答都重新檢索這所學校的來源；無法核對時會標示「證據不足」。</p>
        <div className="school-chat-log" role="log" aria-live="polite">{messages.length ? messages.map((message) => <article key={message.id} className={`school-chat-message school-chat-${message.role}`}>
          <strong>{message.role === 'user' ? '你' : '研究 Agent'}</strong><p>{message.text}</p>
          {message.insufficient_evidence && <span>證據不足</span>}
          {message.citations?.length ? <ul>{message.citations.map((citation) => {
            const number = referenceForCitation(detail, citation)
            return <li key={citation.evidence_id}>{number > 0 ? <a href={'#' + schoolSourceAnchor(detail.school_id, detail.sources[number - 1].source_id as string)}>來源 [{citation.label}] · {citation.title}</a>
              : citation.url ? <a href={citation.url} target="_blank" rel="noreferrer">來源 [{citation.label}] · {citation.title}</a> : <span>來源 [{citation.label}] · {citation.title}</span>}</li>
          })}</ul> : null}
        </article>) : <p>可先問課程、住宿、生活費或交換方案。</p>}</div>
        <form onSubmit={(event) => void submitQuestion(event)}><label htmlFor="school-question">訊息</label>
          <textarea id="school-question" value={question} maxLength={2000} onChange={(event) => setQuestion(event.currentTarget.value)} placeholder="例如：住宿有哪些選擇？" />
          <button type="submit" disabled={!question.trim() || asking}>{asking ? '正在核對來源…' : '傳送訊息'}</button>
        </form>
      </section>
      <section className="school-source-list" aria-label="資料來源" id="school-sources"><h3>資料來源與原文</h3>
        {groupedSources.length ? groupedSources.map(([topic, sources]) => <section key={topic} aria-label={`${topic}來源`}>
          <h4>{topic}</h4><ol>{sources?.map((source) => {
            const number = detail.sources.indexOf(source) + 1
            const facts = detail.facts.filter((fact) => fact.source_id === source.source_id)
            return <li key={String(source.source_id ?? number)} id={schoolSourceAnchor(detail.school_id, String(source.source_id ?? number))} value={number}>
              <strong>[{number}] {String(source.title ?? '來源名稱待補')}</strong>
              {source.document_year ? ` · 資料年份：${source.document_year}` : ''}
              {source.observed_at ? ` · 查閱日期：${source.observed_at}` : ''}
              {source.page_number ? ` · 第 ${source.page_number} 頁` : ''}
              {typeof source.url === 'string' && <a href={source.url} target="_blank" rel="noreferrer"> 開啟來源</a>}
              {typeof source.document_id === 'string' && sessionId && <a href={documentFileUrl(sessionId, source.document_id, source.page_number ?? undefined)}> 開啟 PDF</a>}
              {facts.length > 0 && <details><summary>查看引用原文（{facts.length}）</summary><ul>{facts.map((fact) => <li key={fact.id}><strong>{topicNames[fact.field] ?? fact.field}</strong><blockquote>{fact.excerpt}</blockquote></li>)}</ul></details>}
              {source.source_type === 'private_school_pdf' && source.excerpt && <details><summary>查看 PDF 原文</summary><blockquote>{source.excerpt}</blockquote></details>}
            </li>
          })}</ol>
        </section>) : <p>目前沒有可引用的來源索引。</p>}
      </section>
    </>}
  </section>
}
