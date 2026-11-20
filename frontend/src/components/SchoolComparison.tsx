import type { RankedExplorationSchool, SchoolComparisonResponse } from '../api/client'
import { isSchoolResearchReady, schoolResearchStatusLabel } from './schoolResearchStatus'

export function schoolSourceAnchor(schoolId: string, sourceId: string): string {
  return `school-source-${encodeURIComponent(schoolId)}-${encodeURIComponent(sourceId)}`
}

const columns = [
  ['programs', '交換方案'], ['courses', '課程'], ['housing', '住宿'],
  ['transport', '交通'], ['support_services', '學生支援'],
] as const

function statusLabel(status: string): string {
  return status === 'available' ? '已有資料' : status === 'reference' ? '僅供參考' : '待查證'
}

function schoolListQualificationLabel(status: string): string {
  return status === 'met' ? '本校資格初步符合' : status === 'unmet' ? '本校資格初步不符' : '本校資格待核對'
}

function schoolListCheckLabel(check: { field: string; status: string; reason: string }): string | null {
  if (check.field === 'language') {
    if (check.status === 'met' && /未列語言限制|語言不限/.test(check.reason)) return '語言不限'
    return check.status === 'met' ? '語言：符合' : check.status === 'unmet' ? '語言：不符' : '語言：待核對'
  }
  if (check.field === 'major') {
    if (check.status === 'met' && /未列科系限制|科系不限/.test(check.reason)) return '科系不限'
    return check.status === 'met' ? '科系：符合' : check.status === 'unmet' ? '科系：不符' : '科系：待核對'
  }
  return null
}

export function SchoolComparison({ comparison, selectedSchools, rankedSchools = [], selectedSchoolId, onSelect, onSourceSelect }: {
  comparison: SchoolComparisonResponse
  selectedSchools: Array<{ school_id: string; school_name: string }>
  rankedSchools?: RankedExplorationSchool[]
  selectedSchoolId: string | null
  onSelect: (school: { schoolId: string; schoolName: string }) => void
  onSourceSelect: (schoolId: string, sourceId: string) => void
}) {
  return <section className="school-comparison" aria-labelledby="school-comparison-heading">
    <div className="school-comparison-heading"><div>
      <h2 id="school-comparison-heading">已選學校比較</h2>
      <p>先看最多五校的資料狀態，再選學校閱讀完整來源。各校資格狀態與偏好分數分開判斷。</p>
    </div><span>{selectedSchools.length}／5 校</span></div>
    <p className="school-comparison-scroll-hint">表格可左右捲動，查看生活費、交通與學生支援等欄位。</p>
    <div className="school-comparison-scroll" role="region" aria-label="已選學校比較表，手機可左右捲動" tabIndex={0}>
      <table><thead><tr><th scope="col">學校</th><th scope="col">本校資格</th>
        {columns.slice(0, 3).map(([, label]) => <th scope="col" key={label}>{label}</th>)}
        <th scope="col">學生完整月預算</th><th scope="col">部分價格</th><th scope="col">城市相對指標</th>
        {columns.slice(3).map(([, label]) => <th scope="col" key={label}>{label}</th>)}<th scope="col">研究與資料新舊</th>
      </tr></thead><tbody>{selectedSchools.map((selected) => {
        const school = comparison.schools.find((item) => item.school_id === selected.school_id)
        if (!school || !isSchoolResearchReady(school.research_progress.status)) {
          const status = school?.research_progress.status ?? 'not_started'
          const label = schoolResearchStatusLabel(status)
          return <tr key={selected.school_id}>
            <th scope="row"><button type="button" aria-current={selected.school_id === selectedSchoolId ? 'true' : undefined}
              className={selected.school_id === selectedSchoolId ? 'comparison-school-selected' : ''}
              onClick={() => onSelect({ schoolId: selected.school_id, schoolName: selected.school_name })}>{selected.school_name}</button>
              {school && <small>{school.city ? `${school.city} · ` : ''}{school.country}</small>}</th>
            {Array.from({ length: 9 }, (_, index) => <td key={index} className="school-comparison-pending">{label}</td>)}
            <td><strong>{label}</strong></td>
          </tr>
        }
        const schoolListFit = rankedSchools.find((item) => item.school_id === school.school_id)?.school_list_fit
        return <tr key={school.school_id} data-version={school.data_version}>
        <th scope="row"><button type="button" aria-current={school.school_id === selectedSchoolId ? 'true' : undefined} className={school.school_id === selectedSchoolId ? 'comparison-school-selected' : ''}
          onClick={() => onSelect({ schoolId: school.school_id, schoolName: school.school_name })}>{school.school_name}</button>
          <small>{school.city ? `${school.city} · ` : ''}{school.country}</small></th>
        <td><strong>{schoolListFit ? schoolListQualificationLabel(schoolListFit.status)
          : school.home_status === 'pass' ? '本校條件初步符合' : school.home_status === 'fail' ? '本校條件不符' : '本校資格待核對'}</strong>
          {schoolListFit?.checks.map((check, index) => {
            const label = schoolListCheckLabel(check)
            return label ? <small key={`${check.field}-${index}`}>{label}</small> : null
          })}
        </td>
        {columns.slice(0, 3).map(([field]) => {
          const topic = school.topics[field]
          return <td key={field}>
            <strong>{statusLabel(topic?.status ?? 'missing')}</strong>
            <span>{topic?.summary ?? topic?.reason ?? '尚無可核對資料。'}</span>
            {topic?.summary && topic.reason && topic.status !== 'available' && <small>{topic.reason}</small>}
            {topic?.document_year && <small>資料年份：{topic.document_year}</small>}
            {topic?.source_ids.map((sourceId) => {
              const number = school.source_index[sourceId]
              return number ? <a key={sourceId} href={`#${schoolSourceAnchor(school.school_id, sourceId)}`}
                onClick={(event) => { event.preventDefault(); onSourceSelect(school.school_id, sourceId) }}>來源 [{number}]</a> : null
            })}
            {topic?.city_index && <a href={topic.city_index.source_url} target="_blank" rel="noreferrer">指標來源</a>}
          </td>
        })}
        {(() => {
          const cost = school.topics.living_cost
          const budget = cost?.monthly_budget
          const partial = cost?.partial_prices ?? []
          const index = cost?.city_index
          const estimate = rankedSchools.find((item) => item.school_id === school.school_id)?.preference_matches.find((match) =>
            match.status !== 'unknown' && match.estimate_range?.includes_housing === true &&
            match.estimate_range.lower >= 0 && match.estimate_range.upper >= match.estimate_range.lower)?.estimate_range
          const budgetNumber = budget ? school.source_index[budget.source_id] : null
          const partialNumber = partial[0] ? school.source_index[partial[0].source_id] : null
          return <>
            <td><strong>{budget ? budget.status === 'comparable' ? '可比較' : '僅供參考' : estimate ? '模型預估' : '尚無完整月費'}</strong>
              {budget && <span>{budget.currency} {budget.lower}–{budget.upper}／月</span>}
              {!budget && estimate && <span>{estimate.unit} {estimate.lower}–{estimate.upper}／月（含住宿）</span>}
              <small>{estimate && !budget ? 'Step 4 偏好預估；公開來源尚無可比較的完整月費。' : budget?.reason ?? cost?.reason ?? '尚無可核對資料。'}</small>
              {budgetNumber && budget && <a href={`#${schoolSourceAnchor(school.school_id, budget.source_id)}`}
                onClick={(event) => { event.preventDefault(); onSourceSelect(school.school_id, budget.source_id) }}>來源 [{budgetNumber}]</a>}
            </td>
            <td><strong>{partial.length ? '僅供參考' : '尚無部分價格'}</strong>
              {partial.slice(0, 2).map((price) => <span key={price.fact_id}>{price.item}：{price.currency} {price.amount}{price.period ? `／${price.period}` : ''}</span>)}
              {partialNumber && partial[0] && <a href={`#${schoolSourceAnchor(school.school_id, partial[0].source_id)}`}
                onClick={(event) => { event.preventDefault(); onSourceSelect(school.school_id, partial[0].source_id) }}>來源 [{partialNumber}]</a>}
            </td>
            <td><strong>{index ? '相對指標' : '尚無指標'}</strong>
              {index && <><span>{index.value}（{index.baseline}）</span><small>{index.includes_rent ? '含房租' : '不含房租'} · {index.period}</small>
                <a href={index.source_url} target="_blank" rel="noreferrer">指標來源</a></>}
            </td>
          </>
        })()}
        {columns.slice(3).map(([field]) => {
          const topic = school.topics[field]
          return <td key={field}>
            <strong>{statusLabel(topic?.status ?? 'missing')}</strong>
            <span>{topic?.summary ?? topic?.reason ?? '尚無可核對資料。'}</span>
            {topic?.summary && topic.reason && topic.status !== 'available' && <small>{topic.reason}</small>}
            {topic?.document_year && <small>資料年份：{topic.document_year}</small>}
            {topic?.source_ids.map((sourceId) => {
              const number = school.source_index[sourceId]
              return number ? <a key={sourceId} href={`#${schoolSourceAnchor(school.school_id, sourceId)}`}
                onClick={(event) => { event.preventDefault(); onSourceSelect(school.school_id, sourceId) }}>來源 [{number}]</a> : null
            })}
          </td>
        })}
        <td><strong>{school.research_progress.status === 'running' || school.research_progress.status === 'queued' ? '研究中'
          : school.research_progress.status === 'partial' ? '部分資料待補' : school.research_progress.status === 'complete' ? '已更新' : '尚待研究'}</strong>
          <small>資料年份：{Object.values(school.topics).map((topic) => topic.document_year).filter(Boolean).sort().pop() ?? '未明'}</small>
          <small>查閱日期：{Object.values(school.topics).map((topic) => topic.observed_at).filter(Boolean).sort().pop() ?? '未明'}</small>
        </td>
      </tr>})}</tbody></table>
    </div>
  </section>
}
