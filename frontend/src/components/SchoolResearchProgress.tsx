import type { SchoolComparisonResponse, SchoolDetailResearchProgress } from '../api/client'
import { isSchoolResearchReady, schoolResearchStatusLabel } from './schoolResearchStatus'

interface SchoolResearchProgressProps {
  selectedSchools: Array<{ school_id: string; school_name: string }>
  comparison: SchoolComparisonResponse | null
  selectedSchoolId: string | null
  selectedProgress: SchoolDetailResearchProgress | null
  onRetry: () => void
}

const topicLabels: Record<string, string> = {
  overview: '學校介紹', programs: '交換方案', courses: '課程', housing: '住宿',
  living_cost: '生活費', transport: '交通', student_life: '學生生活',
  support_services: '學生支援', campus_city: '校區城市',
}

const outcomeLabels: Record<string, string> = {
  usable: '已核對', partial: '部分資料', missing: '未找到', failed: '查找失敗', reused: '重用資料',
}

export function SchoolResearchProgress({ selectedSchools, comparison, selectedSchoolId, selectedProgress, onRetry }: SchoolResearchProgressProps) {
  const entries = selectedSchools.map((school) => {
    const row = comparison?.schools.find((item) => item.school_id === school.school_id)
    return { ...school, progress: school.school_id === selectedSchoolId && selectedProgress
      ? selectedProgress : row?.research_progress ?? null }
  })
  const completed = entries.filter((entry) => isSchoolResearchReady(entry.progress?.status ?? 'not_started')).length

  return <section className="school-research-progress school-research-overview exploration-live-panel" aria-label="深入研究進度">
    <div className="school-research-overview-heading">
      <h2>Agent 正在整理學校資訊</h2>
      <strong aria-live="polite">已整理 {completed}／{selectedSchools.length} 校</strong>
    </div>
    <progress max={Math.max(selectedSchools.length, 1)} value={completed} aria-label={`已整理 ${completed}／${selectedSchools.length} 校`} />
    <div className="school-research-schools">{entries.map((entry) => {
      const status = entry.progress?.status ?? 'not_started'
      const phase = status === 'running' ? topicLabels[entry.progress?.phase ?? ''] ?? '準備資料' : null
      const outcomes = Object.values(entry.progress?.topic_outcomes ?? {})
      const gaps = [...new Set((entry.progress?.gaps ?? []).map((gap) =>
        typeof gap === 'string' ? gap : typeof gap.detail === 'string' ? gap.detail : '',
      ).filter(Boolean))]
      return <details key={entry.school_id} className="school-research-school">
        <summary><span>{entry.school_name}：{phase ? `${phase} · ${schoolResearchStatusLabel(status)}` : schoolResearchStatusLabel(status)}</span>
          <span className="school-research-stage-count">{outcomes.length ? `${outcomes.length} 個主題已處理` : '準備資料'}</span></summary>
        {outcomes.length ? <ol className="school-topic-outcomes">{outcomes.map((outcome) => <li key={outcome.field}>
          <strong>{topicLabels[outcome.field] ?? outcome.field}</strong>：{outcomeLabels[outcome.status] ?? '處理中'}
          {outcome.accepted_source_ids.length > 0 && ` · ${outcome.accepted_source_ids.length} 個來源`}
        </li>)}</ol> : <p>目前尚無完成的主題紀錄。</p>}
        {status === 'partial' && (gaps.length ? <div><p>仍待補的資料：</p><ul>{gaps.map((gap) => <li key={gap}>{gap}</li>)}</ul></div>
          : <p>部分主題仍缺少資料；已整理的內容可先閱讀。</p>)}
        {(status === 'failed' || status === 'stale') && <button type="button" className="secondary-button" onClick={onRetry}>重試研究</button>}
      </details>
    })}</div>
  </section>
}
