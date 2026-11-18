import type { AdvisorResponse, PreferenceKey, ProfileFacts } from '../api/client'
import { AdvisorAgentMessage } from './AdvisorAgentMessage'

const preferenceLabels: Record<PreferenceKey, string> = {
  destination: '目的地',
  regional_travel: '鄰近國家',
  budget: '預算',
  course_interest: '課程興趣',
  lifestyle: '生活方式',
  transport: '交通方式',
  other: '其他需求',
}

const factLabels: Record<string, string> = {
  home_institution: '就讀學校',
  degree: '學位類別',
  year: '出發時年級',
  departure_year: '預計出發年份',
  major: '主修科系',
  grade: 'GPA',
  grade_scale: 'GPA 滿分制',
  language_tests: '語言檢定',
  language_levels: '語言級別',
  nationality: '國籍或護照身份',
  term: '預計交換學期',
  preferences: '交換偏好',
}

function factLines(facts: ProfileFacts): string[] {
  const lines = [
    facts.home_institution && `就讀 ${facts.home_institution}`,
    facts.degree && `學位：${facts.degree}`,
    facts.year !== null && `出發時年級：${facts.year} 年級`,
    facts.departure_year != null && `預計出發年份：${facts.departure_year} 年`,
    facts.major && `主修：${facts.major}`,
    facts.grade !== null && `GPA：${facts.grade}${facts.grade_scale ? `／${facts.grade_scale} 分制` : '（滿分制待補充）'}`,
    facts.nationality && `國籍或護照身份：${facts.nationality}`,
    facts.term && `預計交換學期：${facts.term}`,
    ...facts.language_tests.map((test) =>
      `${test.exam}：${test.score}${Object.keys(test.sections).length ? `（${Object.entries(test.sections).map(([name, score]) => `${name} ${score}`).join('、')}）` : ''}`,
    ),
    ...facts.language_levels.map((level) => `${level.language} ${level.framework} ${level.level}`),
  ]
  return lines.filter((line): line is string => Boolean(line))
}

export function AdvisorSummaryMessage({ state }: { state: AdvisorResponse }) {
  const confirmed = Boolean(
    state.confirmed_at && !state.pending_confirmation &&
    typeof state.confirmed_revision === 'number' &&
    state.confirmed_revision === state.summary_revision,
  )
  const facts = confirmed && state.confirmed_facts ? state.confirmed_facts : state.draft.facts
  const factors = confirmed && state.confirmed_preferences
    ? state.confirmed_preferences.factors
    : state.draft.preference_draft.factors
  const lines = factLines(facts)
  const references = state.language_references ?? []
  const hasMappedReference = references.some((reference) => reference.status === 'mapped' && reference.level)
  const optionalUntilSource = new Set(['home_institution', 'year', 'term'])
  const sourcePromptFields = new Set([...state.pending_prompts, ...state.deferred_prompts].flatMap((prompt) => {
    if (typeof prompt !== 'object' || prompt === null || !('requirement' in prompt) || !prompt.requirement) return []
    return 'field' in prompt && typeof prompt.field === 'string' ? [prompt.field] : []
  }))
  const missingFields = new Set(state.unresolved.filter((field) => {
    if (optionalUntilSource.has(field) && !sourcePromptFields.has(field)) return false
    if (!(field in facts)) return field === 'preferences'
    const value = facts[field as keyof ProfileFacts]
    return value === null || value === '' || (Array.isArray(value) && value.length === 0)
  }))
  for (const field of ['degree', 'departure_year', 'major', 'grade', 'grade_scale', 'language_tests', 'language_levels', 'nationality'] as const) {
    if (field === 'language_levels' && hasMappedReference) continue
    const value = facts[field]
    if (value === null || value === '' || (Array.isArray(value) && value.length === 0)) {
      missingFields.add(field)
    }
  }
  const missing = [...missingFields].map((field) => factLabels[field] ?? field)

  return (
    <AdvisorAgentMessage className="advisor-summary-message">
      <p><strong>{confirmed ? '這是你已確認的交換需求：' : '我目前理解你的交換需求是：'}</strong></p>
      {lines.length > 0 ? (
        <ul>{lines.map((line) => <li key={line}>{line}</li>)}</ul>
      ) : <p>目前尚未整理到可用的申請條件。</p>}
      {references.filter((reference) => reference.status === 'mapped' && reference.level).map((reference, index) => (
        <p key={`${reference.language}-${reference.level}-${index}`}>
          {reference.language === 'English' ? '英文' : reference.language === 'French' ? '法文' : reference.language} CEFR 參考級別：{reference.level}{reference.estimated ? '（估計）' : ''}。
          此為檢定分數對照，不是獨立語言級別證明。
        </p>
      ))}
      {factors.length > 0 && (
        <p>你在意的方向：{factors.map((factor) => `${preferenceLabels[factor.key]}：${factor.value}`).join('；')}。</p>
      )}
      {missing.length > 0 && <p>還沒提供：{missing.join('、')}。{state.intake_mode === 'structured_preferences' ? '申請事實可在上方表格補充；若官網資格需要，之後可能再問。' : '可補充；若官網資格需要，之後可能再問。'}未提供的資料保持未知。</p>}
      {!confirmed && <p>{state.intake_mode === 'structured_preferences' ? '請核對上方表格與目前排名偏好，再確認前往下一步。' : '請確認以上理解是否正確；需要修改的地方可以直接在下方對話修正。'}</p>}
    </AdvisorAgentMessage>
  )
}
