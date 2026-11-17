import { useEffect, useState, type FormEvent } from 'react'

import type {
  AdvisorFactsPatchRequest, AdvisorResponse, LanguageLevel, LanguageReference, LanguageTest, ProfileFacts,
} from '../api/client'

const EXAMS = [
  ['TOEIC', '多益 TOEIC 聽讀'], ['IELTS', 'IELTS 雅思'],
  ['TOEFL iBT', 'TOEFL iBT'], ['TOEFL ITP', 'TOEFL ITP'],
  ['TFI', 'TFI 法語'], ['TOEFL Junior', 'TOEFL Junior'],
  ['TOEIC Bridge', 'TOEIC Bridge'],
  ['TOEIC Speaking and Writing', 'TOEIC 口說與寫作'],
] as const
const EXAM_NAMES = new Set<string>(EXAMS.map(([name]) => name))
const EXAM_ALIASES: Record<string, string> = {
  多益: 'TOEIC', 多益英語測驗: 'TOEIC', 'toeic listening and reading': 'TOEIC',
  雅思: 'IELTS', 托福網路測驗: 'TOEFL iBT', 托福紙筆測驗: 'TOEFL ITP',
  國際法語測驗: 'TFI', 中學托福測驗: 'TOEFL Junior',
  多益普及英語測驗: 'TOEIC Bridge', 多益口說與寫作測驗: 'TOEIC Speaking and Writing',
}
function examChoice(exam: string): string {
  return EXAM_NAMES.has(exam) ? exam : EXAM_ALIASES[exam.trim().toLocaleLowerCase()] ?? 'other'
}
const DEGREE_OPTIONS = ['學士', '碩士', '博士']
const IELTS_BANDS = Array.from({ length: 19 }, (_, index) => String(index / 2))
const IBT_BANDS = Array.from({ length: 11 }, (_, index) => String(1 + index / 2))
const SECTION_NAMES: Record<string, string[]> = {
  TOEIC: ['Listening', 'Reading'], TFI: ['Listening', 'Reading'],
  IELTS: ['Listening', 'Reading', 'Speaking', 'Writing'],
  'TOEFL iBT': ['Listening', 'Reading', 'Speaking', 'Writing'],
  'TOEFL Junior': ['Listening', 'Language', 'Reading'],
  'TOEIC Bridge': ['Listening', 'Reading'],
  'TOEIC Speaking and Writing': ['Speaking', 'Writing'],
}
const SCORE_RANGE: Record<string, [number, number, number]> = {
  TOEIC: [10, 990, 5], TFI: [10, 990, 5],
  'TOEFL ITP': [310, 677, 1], 'TOEFL Junior': [600, 900, 1],
  'TOEIC Bridge': [20, 180, 1],
}
const IBT_COMPATIBLE_OLD: Record<string, [number, number]> = {
  '1': [0, 11], '1.5': [12, 23], '2': [24, 33], '2.5': [34, 43],
  '3': [44, 57], '3.5': [58, 71], '4': [72, 85], '4.5': [86, 94],
  '5': [95, 106], '5.5': [107, 113], '6': [114, 120],
}

type TestRow = { choice: string; exam: string; score: string; sections: string; taken_at: string; score_scale: string; reported_legacy_total: string }
type LevelRow = { language: string; framework: string; level: string; assessed_at: string }
type FormValues = {
  major: string; degree: string; degree_choice: string; departure_year: string; grade: string; grade_scale: string
  nationality: string; language_tests: TestRow[]; language_levels: LevelRow[]
  home_institution: string; year: string; term: string
}

function fromFacts(facts: ProfileFacts): FormValues {
  return {
    major: facts.major, degree: facts.degree,
    degree_choice: DEGREE_OPTIONS.includes(facts.degree) ? facts.degree : facts.degree ? 'other' : '',
    departure_year: facts.departure_year?.toString() ?? '',
    grade: facts.grade?.toString() ?? '', grade_scale: facts.grade_scale === '4' ? '4.0' : facts.grade_scale,
    nationality: facts.nationality,
    language_tests: facts.language_tests.map((test) => ({
      choice: examChoice(test.exam),
      exam: test.exam, score: test.score?.toString() ?? '',
      sections: Object.entries(test.sections).map(([key, value]) => `${key}: ${value}`).join(', '),
      taken_at: test.taken_at ?? '',
      score_scale: test.score_scale ?? '',
      reported_legacy_total: test.reported_legacy_total?.toString() ?? '',
    })),
    language_levels: facts.language_levels.map((level) => ({
      language: level.language, framework: level.framework,
      level: level.level, assessed_at: level.assessed_at ?? '',
    })),
    home_institution: facts.home_institution,
    year: facts.year?.toString() ?? '', term: facts.term,
  }
}

function score(value: string): number | null {
  if (!value.trim()) return null
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

function sections(value: string): Record<string, number> | null {
  if (!value.trim()) return {}
  const result: Record<string, number> = {}
  for (const part of value.split(/[,，;；\n]+/)) {
    const match = part.trim().match(/^([^:：]+)[:：]\s*(.+)$/)
    if (!match) return null
    const name = match[1].trim()
    const value = score(match[2])
    if (!name || value === null || name in result) return null
    result[name] = value
  }
  return result
}

function formatSections(value: Record<string, number>): string {
  return Object.entries(value).map(([name, result]) => `${name}: ${result}`).join(', ')
}

function testPayload(row: TestRow): LanguageTest | null {
  const total = score(row.score)
  if (!row.exam.trim() || (total === null && row.choice !== 'TOEIC Speaking and Writing')) return null
  const parts = sections(row.sections)
  if (parts === null) return null
  const reportTotal = row.reported_legacy_total ? score(row.reported_legacy_total) : null
  if (row.reported_legacy_total && reportTotal === null) return null
  return {
    exam: row.exam.trim(), score: total, sections: parts, taken_at: row.taken_at || null,
    score_scale: row.score_scale === '0-120' || row.score_scale === '1-6' ? row.score_scale : null,
    reported_legacy_total: reportTotal,
  }
}

function scoreProblem(row: TestRow, index: number, test: LanguageTest, unchangedLegacy: boolean): string | null {
  const label = `檢定 ${index + 1}`
  const range = row.choice === 'IELTS' ? [0, 9, 0.5]
    : row.choice === 'TOEFL iBT' ? row.score_scale === '1-6' ? [1, 6, 0.5] : [0, 120, 1]
    : SCORE_RANGE[row.choice]
  if (row.choice === 'TOEFL iBT' && !row.score_scale && !unchangedLegacy) return `${label} 請先選擇分制。`
  if (row.choice === 'TOEFL iBT' && row.taken_at && (
    row.score_scale === '1-6' && row.taken_at < '2026-01-21' ||
    (row.score_scale === '0-120' || !row.score_scale && (test.score ?? 0) > 6) && row.taken_at >= '2026-01-21'
  )) return `${label} 分制與考試日期不符，請核對成績單。`
  if (range && test.score !== null) {
    const [min, max, step] = range
    if (test.score < min || test.score > max || !Number.isInteger((test.score - min) / step)) {
      return `${label} 總分不在此檢定的有效範圍或刻度。`
    }
  }
  if (row.reported_legacy_total && (row.score_scale !== '1-6' || test.reported_legacy_total == null ||
      test.reported_legacy_total > 120 || !Number.isInteger(test.reported_legacy_total))) {
    return `${label} 成績單可比舊制總分須為 0–120 整數。`
  }
  if (row.reported_legacy_total && test.reported_legacy_total != null) {
    const compatible = IBT_COMPATIBLE_OLD[row.score]
    if (!compatible || test.reported_legacy_total < compatible[0] || test.reported_legacy_total > compatible[1]) {
      return `${label} 成績單可比舊制總分與新版分數不相容。`
    }
  }
  const parts = test.sections
  if (row.choice === 'TOEIC' || row.choice === 'TFI') {
    if (Object.keys(parts).length && (parts.Listening === undefined || parts.Reading === undefined ||
      parts.Listening + parts.Reading !== test.score ||
      [parts.Listening, parts.Reading].some((value) => value < 5 || value > 495 || value % 5 !== 0))) {
      return `${label} 聽力與閱讀須完整填寫，且加總等於總分。`
    }
  }
  if (row.choice === 'TOEIC Speaking and Writing' && !Object.keys(parts).length) {
    return `${label} 請填寫口說或寫作成績。`
  }
  return null
}

interface Props {
  state: AdvisorResponse
  busy: boolean
  onSave: (request: AdvisorFactsPatchRequest) => Promise<boolean>
  onPreview?: (test: LanguageTest) => Promise<LanguageReference | null>
  onDirtyChange: (dirty: boolean) => void
}

export function AdvisorFactsForm({ state, busy, onSave, onPreview, onDirtyChange }: Props) {
  const [values, setValues] = useState<FormValues>(() => fromFacts(state.draft.facts))
  const [baseline, setBaseline] = useState<FormValues>(() => fromFacts(state.draft.facts))
  const [errors, setErrors] = useState<string[]>([])
  const [notice, setNotice] = useState<string | null>(null)
  const [previews, setPreviews] = useState<Record<string, LanguageReference | null>>({})
  const dirty = JSON.stringify(values) !== JSON.stringify(baseline)

  useEffect(() => {
    if (!dirty) {
      const next = fromFacts(state.draft.facts)
      setValues(next)
      setBaseline(next)
    }
    // A fresh server revision must not overwrite unsaved applicant input.
  }, [dirty, state.draft.facts, state.summary_revision])
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange])
  useEffect(() => {
    let active = true
    if (!onPreview) return () => { active = false }
    const rows = values.language_tests
    const timer = setTimeout(() => {
      void Promise.all(rows.map(async (row, index) => {
        const test = testPayload(row)
        if (!test) return null
        const unchangedLegacy = row.choice === 'TOEFL iBT' && !row.score_scale && baseline.language_tests.some(
          (previous) => JSON.stringify(previous) === JSON.stringify(row)
        )
        if (scoreProblem(row, index, test, unchangedLegacy)) return null
        try { return await onPreview(test) } catch { return null }
      })).then((results) => {
        if (active) setPreviews(Object.fromEntries(rows.map((row, index) => [JSON.stringify(row), results[index]])))
      })
    }, 250)
    return () => { active = false; clearTimeout(timer) }
  }, [onPreview, values.language_tests, baseline.language_tests])

  function update<K extends keyof FormValues>(field: K, value: FormValues[K]) {
    setValues((previous) => ({ ...previous, [field]: value }))
    setErrors([])
    setNotice(null)
  }

  function updateTest(index: number, field: keyof TestRow, value: string) {
    update('language_tests', values.language_tests.map((row, i) => i === index ? { ...row, [field]: value } : row))
  }

  function chooseTest(index: number, choice: string) {
    update('language_tests', values.language_tests.map((row, i) => i === index ? {
      ...row, choice, exam: choice === 'other' ? '' : choice,
      score: '', sections: '', score_scale: '', reported_legacy_total: '',
    } : row))
  }

  function chooseScale(index: number, scaleChoice: string) {
    update('language_tests', values.language_tests.map((row, i) => {
      if (i !== index || scaleChoice === row.score_scale) return row
      const range = scaleChoice === '1-6' ? [1, 6, 0.5] : [0, 120, 1]
      const total = score(row.score)
      const parts = sections(row.sections)
      const valid = (value: number) => value >= range[0] && value <= range[1] && Number.isInteger((value - range[0]) / range[2])
      const sectionRange = scaleChoice === '1-6' ? [1, 6, 0.5] : [0, 30, 1]
      const validSection = (value: number) => value >= sectionRange[0] && value <= sectionRange[1] &&
        Number.isInteger((value - sectionRange[0]) / sectionRange[2])
      return { ...row, score_scale: scaleChoice, score: total !== null && valid(total) ? row.score : '',
        sections: parts && Object.values(parts).every(validSection) ? row.sections : '',
        reported_legacy_total: scaleChoice === '1-6' && row.score_scale === '1-6' ? row.reported_legacy_total : '' }
    }))
  }

  function updateSection(index: number, name: string, value: string) {
    const row = values.language_tests[index]
    const current = sections(row.sections) ?? {}
    if (value === '') delete current[name]
    else if (score(value) !== null) current[name] = Number(value)
    updateTest(index, 'sections', formatSections(current))
  }

  function updateLevel(index: number, field: keyof LevelRow, value: string) {
    update('language_levels', values.language_levels.map((row, i) => i === index ? { ...row, [field]: value } : row))
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const problems: string[] = []
    const changes: AdvisorFactsPatchRequest['changes'] = {}
    for (const key of ['major', 'degree', 'nationality', 'home_institution', 'term'] as const) {
      if (values[key] !== baseline[key]) changes[key] = values[key].trim()
    }
    if (values.degree_choice === 'other' && !values.degree.trim()) problems.push('請填寫其他學位類別。')
    if (values.departure_year !== baseline.departure_year) {
      const year = Number(values.departure_year)
      if (values.departure_year && (!/^\d{4}$/.test(values.departure_year) || year < 1000)) {
        problems.push('預計出發年份請填四位西元年。')
      } else changes.departure_year = values.departure_year ? year : null
    }
    if (values.year !== baseline.year) {
      const year = Number(values.year)
      if (values.year && (!Number.isInteger(year) || year < 1)) problems.push('出發時年級請填正整數。')
      else changes.year = values.year ? year : null
    }
    if (values.grade !== baseline.grade || values.grade_scale !== baseline.grade_scale) {
      if (Boolean(values.grade) !== Boolean(values.grade_scale)) {
        problems.push('GPA 與滿分制必須一起填寫或一起清除。')
      } else if (values.grade) {
        const grade = score(values.grade)
        const scale = Number(values.grade_scale)
        if (grade === null || !['4.0', '4.3'].includes(values.grade_scale) || grade > scale) {
          problems.push('GPA 及滿分制請填有效數值，GPA 不得高於滿分制。')
        } else {
          changes.grade = grade
          changes.grade_scale = values.grade_scale.trim()
        }
      } else {
        changes.grade = null
        changes.grade_scale = ''
      }
    }
    if (JSON.stringify(values.language_tests) !== JSON.stringify(baseline.language_tests)) {
      const tests: LanguageTest[] = []
      values.language_tests.forEach((row, index) => {
        if (!row.exam.trim() || (!row.score && row.choice !== 'TOEIC Speaking and Writing')) {
          problems.push('請填寫考試名稱與總分，或移除此筆檢定。')
          return
        }
        const test = testPayload(row)
        if (!test) {
          problems.push('分項分數請使用「項目: 分數」，以逗號分隔。')
          return
        }
        const unchangedLegacy = row.choice === 'TOEFL iBT' && !row.score_scale && baseline.language_tests.some(
          (previous) => JSON.stringify(previous) === JSON.stringify(row)
        )
        const problem = scoreProblem(row, index, test, unchangedLegacy)
        if (problem) {
          problems.push(problem)
          return
        }
        tests.push(test)
      })
      changes.language_tests = tests
    }
    if (JSON.stringify(values.language_levels) !== JSON.stringify(baseline.language_levels)) {
      const levels: LanguageLevel[] = []
      values.language_levels.forEach((row) => {
        if (!row.language.trim() || !row.framework.trim() || !row.level.trim()) {
          problems.push('語言級別請填語言、標準及級別，或移除此筆。')
          return
        }
        levels.push({ language: row.language.trim(), framework: row.framework.trim(),
          level: row.level.trim(), assessed_at: row.assessed_at || null })
      })
      changes.language_levels = levels
    }
    if (problems.length) {
      setErrors([...new Set(problems)])
      return
    }
    if (!Object.keys(changes).length) {
      setNotice('申請資料沒有變更。')
      return
    }
    void onSave({ expected_revision: state.summary_revision, expected_turn_count: state.turn_count, changes })
      .then((saved) => {
        if (saved) {
          setBaseline(values)
          setNotice('申請資料已儲存。')
        }
      })
  }

  return <section className="advisor-facts-form" aria-labelledby="advisor-facts-heading">
    <h2 id="advisor-facts-heading">申請事實</h2>
    <p>先填可核對的資料。GPA 與檢定可留空；只在按下儲存後更新草稿。</p>
    <form onSubmit={save} noValidate>
      <div className="advisor-facts-grid">
        <label>主修科系<input value={values.major} onChange={(event) => update('major', event.target.value)} /></label>
        <label>學位類別<select value={values.degree_choice} onChange={(event) => {
          const choice = event.target.value
          setValues((previous) => ({ ...previous, degree_choice: choice, degree: choice === 'other' ? '' : choice }))
          setErrors([])
        }}>
          <option value="">未填</option>
          {DEGREE_OPTIONS.map((degree) => <option value={degree} key={degree}>{degree}</option>)}
          <option value="other">其他</option>
        </select></label>
        {values.degree_choice === 'other' && <label>其他學位類別<input value={values.degree} onChange={(event) => update('degree', event.target.value)} /></label>}
        <label>預計出發西元年份<input type="number" min="1000" max="9999" step="1" value={values.departure_year} onChange={(event) => update('departure_year', event.target.value)} placeholder="例如：2027" /></label>
        <label>GPA<input type="number" min="0" step="any" value={values.grade} onChange={(event) => update('grade', event.target.value)} /></label>
        <label>GPA 滿分制<select value={values.grade_scale} onChange={(event) => update('grade_scale', event.target.value)}>
          <option value="">未填</option><option value="4.0">4.0</option><option value="4.3">4.3</option>
          {values.grade_scale && !['4.0', '4.3'].includes(values.grade_scale) && <option value={values.grade_scale}>目前資料：{values.grade_scale}</option>}
        </select></label>
        <label>國籍或護照身份（選填）<input value={values.nationality} onChange={(event) => update('nationality', event.target.value)} /></label>
      </div>
      <div className="advisor-facts-list">
        <h3>語言檢定（必填）</h3>
        {values.language_tests.map((row, index) => {
          const sectionNames = SECTION_NAMES[row.choice] ?? []
          const sectionValues = sections(row.sections) ?? {}
          const preview = previews[JSON.stringify(row)]
          const bandOptions = row.choice === 'IELTS' ? IELTS_BANDS : row.choice === 'TOEFL iBT' && row.score_scale === '1-6' ? IBT_BANDS : null
          const [min, max, step] = SCORE_RANGE[row.choice] ?? (row.choice === 'TOEFL iBT' ? [0, 120, 1] : [0, 9999, 1])
          return <fieldset key={index}>
          <legend>檢定 {index + 1}</legend>
          <div className="advisor-facts-grid">
            <label>檢定 {index + 1} 考試名稱<select value={row.choice} onChange={(event) => chooseTest(index, event.target.value)}>
              <option value="">請選擇檢定</option>
              {EXAMS.map(([name, label]) => <option value={name} key={name}>{label}</option>)}
              <option value="other">其他檢定</option>
            </select></label>
            {row.choice === 'other' && <label>檢定 {index + 1} 其他考試名稱<input value={row.exam} onChange={(event) => updateTest(index, 'exam', event.target.value)} /></label>}
            {row.choice === 'TOEFL iBT' && <label>檢定 {index + 1} 分制<select value={row.score_scale} onChange={(event) => chooseScale(index, event.target.value)}>
              <option value="">請確認分制</option><option value="0-120">舊制 0–120</option><option value="1-6">新版 1–6</option>
            </select></label>}
            {row.choice !== 'TOEIC Speaking and Writing' && <label>檢定 {index + 1} 總分{bandOptions ?
              <select value={row.score} onChange={(event) => updateTest(index, 'score', event.target.value)}>
                <option value="">未填</option>{bandOptions.map((band) => <option value={band} key={band}>{band}</option>)}
              </select> :
              <input type="number" min={min} max={max} step={step} value={row.score} onChange={(event) => updateTest(index, 'score', event.target.value)} />
            }</label>}
            {row.choice === 'TOEFL iBT' && row.score_scale === '1-6' && <label>檢定 {index + 1} 成績單可比舊制總分<input type="number" min="0" max="120" step="1" value={row.reported_legacy_total} onChange={(event) => updateTest(index, 'reported_legacy_total', event.target.value)} /></label>}
            <label>檢定 {index + 1} 日期<input type="date" value={row.taken_at} onChange={(event) => updateTest(index, 'taken_at', event.target.value)} /></label>
          </div>
          <details open={row.choice === 'TOEIC Speaking and Writing' ? true : undefined}><summary>各科分數（選填）</summary>
            {sectionNames.length ? <div className="advisor-facts-grid">
              {sectionNames.map((name) => <label key={name}>檢定 {index + 1} {name}
                <input type="number" min="0" step={row.choice === 'IELTS' || row.choice === 'TOEFL iBT' && row.score_scale === '1-6' ? '0.5' : row.choice === 'TOEIC' || row.choice === 'TFI' ? '5' : '1'}
                  value={sectionValues[name] ?? ''} onChange={(event) => updateSection(index, name, event.target.value)} />
              </label>)}
            </div> : <label>檢定 {index + 1} 分項分數<input value={row.sections} onChange={(event) => updateTest(index, 'sections', event.target.value)} placeholder="Reading: 25, Writing: 24" /></label>}
          </details>
          {preview && <div className="language-reference" role="status">
            {preview.status === 'mapped' ? <span>CEFR 參考級別：{preview.level}{preview.estimated ? '（估計）' : ''}</span> : <span>{preview.reason}</span>}
            {Object.keys(preview.section_levels ?? {}).length > 0 && <span>各科參考：{Object.entries(preview.section_levels ?? {}).map(([name, level]) => `${name} ${level}`).join('、')}</span>}
            {preview.source_version && <small>來源：{preview.source_version}</small>}
            {preview.source_url && <a href={preview.source_url} target="_blank" rel="noreferrer">查看對照來源</a>}
          </div>}
          <button type="button" className="secondary-button" onClick={() => update('language_tests', values.language_tests.filter((_, i) => i !== index))}>移除檢定 {index + 1}</button>
        </fieldset>
        })}
        <button type="button" className="secondary-button" onClick={() => update('language_tests', [...values.language_tests, { choice: '', exam: '', score: '', sections: '', taken_at: '', score_scale: '', reported_legacy_total: '' }])}>新增語言檢定</button>
      </div>
      <details className="advisor-facts-list advisor-levels">
        <summary>其他獨立語言級別證明（選填）</summary>
        {values.language_levels.map((row, index) => <fieldset key={index}>
          <legend>語言級別 {index + 1}</legend>
          <div className="advisor-facts-grid">
            <label>語言 {index + 1}<input value={row.language} onChange={(event) => updateLevel(index, 'language', event.target.value)} placeholder="英文" /></label>
            <label>標準 {index + 1}<input value={row.framework} onChange={(event) => updateLevel(index, 'framework', event.target.value)} placeholder="CEFR" /></label>
            <label>級別 {index + 1}<input value={row.level} onChange={(event) => updateLevel(index, 'level', event.target.value)} placeholder="B2" /></label>
            <label>評估日期 {index + 1}<input type="date" value={row.assessed_at} onChange={(event) => updateLevel(index, 'assessed_at', event.target.value)} /></label>
          </div>
          <button type="button" className="secondary-button" onClick={() => update('language_levels', values.language_levels.filter((_, i) => i !== index))}>移除語言級別 {index + 1}</button>
        </fieldset>)}
        <button type="button" className="secondary-button" onClick={() => update('language_levels', [...values.language_levels, { language: '', framework: 'CEFR', level: '', assessed_at: '' }])}>新增語言級別</button>
      </details>
      {(baseline.home_institution || baseline.year || baseline.term) && <details className="advisor-legacy-facts">
        <summary>其他已提供資料（僅舊訪談）</summary>
        <div className="advisor-facts-grid">
          {baseline.home_institution && <label>就讀學校<input value={values.home_institution} onChange={(event) => update('home_institution', event.target.value)} /></label>}
          {baseline.year && <label>出發時年級<input type="number" min="1" step="1" value={values.year} onChange={(event) => update('year', event.target.value)} /></label>}
          {baseline.term && <label>完整交換學期<input value={values.term} onChange={(event) => update('term', event.target.value)} /></label>}
        </div>
      </details>}
      {errors.map((error) => <p role="alert" key={error}>{error}</p>)}
      {dirty && <p className="advisor-unsaved" role="status">申請事實尚未儲存。</p>}
      {notice && <p role="status">{notice}</p>}
      <div className="advisor-facts-actions">
        <button type="submit" disabled={busy || !dirty}>儲存申請資料</button>
        {dirty && <button type="button" className="secondary-button" disabled={busy} onClick={() => { setValues(baseline); setErrors([]); setNotice(null) }}>還原未儲存修改</button>}
      </div>
    </form>
  </section>
}
