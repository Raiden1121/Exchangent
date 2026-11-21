import type { RankedExplorationSchool, SchoolComparisonResponse } from '../api/client'
import { isSchoolResearchReady, schoolResearchStatusLabel } from './schoolResearchStatus'

export function schoolSourceAnchor(schoolId: string, sourceId: string): string {
  return `school-source-${encodeURIComponent(schoolId)}-${encodeURIComponent(sourceId)}`
}

const summaryColumns = [
  ['courses', '課程'], ['housing', '住宿'], ['transport', '交通'], ['support_services', '學生支援'],
] as const

function schoolListCheckLabel(check: { field: string; status: string; reason: string }): string | null {
  if (check.field === 'language') {
    if (check.status === 'met' && /未列語言限制|語言不限/.test(check.reason)) return '語言不限'
    return check.status === 'met' ? '語言符合' : check.status === 'unmet' ? '語言不符' : '語言待核對'
  }
  if (check.field === 'major') {
    if (check.status === 'met' && /未列科系限制|科系不限/.test(check.reason)) return '科系不限'
    return check.status === 'met' ? '科系符合' : check.status === 'unmet' ? '科系不符' : '科系待核對'
  }
  return null
}

function qualificationSummary(school: RankedExplorationSchool | undefined): string {
  const checks = school?.school_list_fit?.checks ?? []
  const labels = checks.map(schoolListCheckLabel).filter((label): label is string => Boolean(label))
  return labels.length ? labels.join('・') : '尚無資格摘要'
}

function monthlyBudgetSummary(school: SchoolComparisonResponse['schools'][number], rankedSchools: RankedExplorationSchool[]): string {
  const budget = school.topics.living_cost?.monthly_budget
  if (budget) return `${budget.currency} ${budget.lower}–${budget.upper}／月`

  const estimate = rankedSchools.find((item) => item.school_id === school.school_id)?.preference_matches.find((match) =>
    match.status !== 'unknown' && match.estimate_range?.includes_housing === true &&
    match.estimate_range.lower >= 0 && match.estimate_range.upper >= match.estimate_range.lower)?.estimate_range
  return estimate ? `預估 ${estimate.unit} ${estimate.lower}–${estimate.upper}／月` : '尚無完整月預算'
}

export function SchoolComparison({ comparison, selectedSchools, rankedSchools = [], selectedSchoolId, onSelect }: {
  comparison: SchoolComparisonResponse
  selectedSchools: Array<{ school_id: string; school_name: string }>
  rankedSchools?: RankedExplorationSchool[]
  selectedSchoolId: string | null
  onSelect: (school: { schoolId: string; schoolName: string }) => void
}) {
  return <section className="school-comparison" aria-labelledby="school-comparison-heading">
    <div className="school-comparison-heading"><div>
      <h2 id="school-comparison-heading">已選學校比較</h2>
      <p>先看各校資格條件與課程、住宿、交通、學生支援和完整月預算摘要，再開啟學校詳細資料。</p>
    </div><span>{selectedSchools.length}／5 校</span></div>
    <p className="school-comparison-scroll-hint">表格可左右捲動，查看各校摘要。</p>
    <div className="school-comparison-scroll" role="region" aria-label="已選學校比較表，手機可左右捲動" tabIndex={0}>
      <table><thead><tr>
        <th scope="col">學校</th><th scope="col">資格摘要</th>
        {summaryColumns.slice(0, 2).map(([, label]) => <th scope="col" key={label}>{label}</th>)}
        <th scope="col">完整月預算</th>
        {summaryColumns.slice(2).map(([, label]) => <th scope="col" key={label}>{label}</th>)}
      </tr></thead><tbody>{selectedSchools.map((selected) => {
        const school = comparison.schools.find((item) => item.school_id === selected.school_id)
        if (!school || !isSchoolResearchReady(school.research_progress.status)) {
          const label = schoolResearchStatusLabel(school?.research_progress.status ?? 'not_started')
          return <tr key={selected.school_id}>
            <th scope="row"><button type="button" aria-current={selected.school_id === selectedSchoolId ? 'true' : undefined}
              className={selected.school_id === selectedSchoolId ? 'comparison-school-selected' : ''}
              onClick={() => onSelect({ schoolId: selected.school_id, schoolName: selected.school_name })}>{selected.school_name}</button>
              {school && <small>{school.city ? `${school.city} · ` : ''}{school.country}</small>}</th>
            <td colSpan={6} className="school-comparison-pending">{label}</td>
          </tr>
        }

        const rankedSchool = rankedSchools.find((item) => item.school_id === school.school_id)
        return <tr key={school.school_id} data-version={school.data_version}>
          <th scope="row"><button type="button" aria-current={school.school_id === selectedSchoolId ? 'true' : undefined}
            className={school.school_id === selectedSchoolId ? 'comparison-school-selected' : ''}
            onClick={() => onSelect({ schoolId: school.school_id, schoolName: school.school_name })}>{school.school_name}</button>
            <small>{school.city ? `${school.city} · ` : ''}{school.country}</small></th>
          <td>{qualificationSummary(rankedSchool)}</td>
          {summaryColumns.slice(0, 2).map(([field]) => <td key={field}>
            <span>{school.topics[field]?.summary || '尚無摘要'}</span>
          </td>)}
          <td><span>{monthlyBudgetSummary(school, rankedSchools)}</span></td>
          {summaryColumns.slice(2).map(([field]) => <td key={field}>
            <span>{school.topics[field]?.summary || '尚無摘要'}</span>
          </td>)}
        </tr>
      })}</tbody></table>
    </div>
  </section>
}
