import { useEffect, useState, type FormEvent } from 'react'

import type {
  AdvisorResponse,
  AdvisorSummaryRequest,
  LanguageLevel,
  LanguageTest,
  PreferenceFactor,
  PreferenceKey,
  ProfileFacts,
} from '../api/client'

type LanguageTestDraft = {
  exam: string
  score: string
  sections: Array<{ name: string; score: string }>
  taken_at: string
}

type LanguageLevelDraft = {
  framework: string
  language: string
  level: string
  assessed_at: string
}

type EditableFacts = Omit<ProfileFacts, 'language_tests' | 'language_levels'> & {
  language_tests: LanguageTestDraft[]
  language_levels: LanguageLevelDraft[]
}

interface AdvisorSummaryProps {
  state: AdvisorResponse | null
  busy: boolean
  saving: boolean
  error: string | null
  onConfirm: (request: AdvisorSummaryRequest) => Promise<boolean>
}

const preferenceLabels: Record<PreferenceKey, string> = {
  destination: '目的地',
  regional_travel: '鄰近國家',
  budget: '預算',
  course_interest: '課程興趣',
  lifestyle: '生活型態',
  transport: '交通方式',
}

function editableFacts(facts: ProfileFacts): EditableFacts {
  return {
    home_institution: facts.home_institution ?? '',
    degree: facts.degree ?? '',
    year: facts.year ?? null,
    major: facts.major ?? '',
    grade: facts.grade ?? null,
    grade_scale: facts.grade_scale ?? '',
    nationality: facts.nationality ?? '',
    term: facts.term ?? '',
    language_tests: (facts.language_tests ?? []).map((test) => ({
      exam: test.exam,
      score: String(test.score),
      sections: Object.entries(test.sections ?? {}).map(([name, score]) => ({
        name,
        score: String(score),
      })),
      taken_at: test.taken_at?.slice(0, 10) ?? '',
    })),
    language_levels: (facts.language_levels ?? []).map((level) => ({
      framework: level.framework,
      language: level.language,
      level: level.level,
      assessed_at: level.assessed_at?.slice(0, 10) ?? '',
    })),
  }
}

function optionalNumber(value: string, label: string): number | null {
  if (!value.trim()) {
    return null
  }
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) {
    throw new Error(`${label} 必須是數字。`)
  }
  return parsed
}

function buildFacts(draft: EditableFacts): ProfileFacts {
  const grade = optionalNumber(draft.grade === null ? '' : String(draft.grade), 'GPA')
  const gradeScale = draft.grade_scale.trim()
  if (grade !== null && !gradeScale) {
    throw new Error('請提供 GPA 滿分制，或先清除 GPA 數值。')
  }

  const language_tests: LanguageTest[] = draft.language_tests.flatMap((test) => {
    const hasContent =
      test.exam.trim() ||
      test.score.trim() ||
      test.sections.some((section) => section.name.trim() || section.score.trim()) ||
      test.taken_at.trim()
    if (!hasContent) {
      return []
    }
    if (!test.exam.trim() || !test.score.trim()) {
      throw new Error('每筆語言檢定都需要考試名稱與總分，或移除空白項目。')
    }

    const score = optionalNumber(test.score, `${test.exam} 總分`)
    if (score === null) {
      throw new Error(`${test.exam} 總分不可空白。`)
    }
    const entries = test.sections.flatMap((section) => {
      if (!section.name.trim() && !section.score.trim()) {
        return []
      }
      if (!section.name.trim() || !section.score.trim()) {
        throw new Error(`${test.exam} 的分項需要名稱與分數。`)
      }
      const sectionScore = optionalNumber(section.score, `${test.exam} ${section.name}`)
      if (sectionScore === null) {
        throw new Error(`${test.exam} ${section.name} 分數不可空白。`)
      }
      return [[section.name.trim(), sectionScore] as const]
    })
    const sections = Object.fromEntries(entries)
    if (Object.keys(sections).length !== entries.length) {
      throw new Error(`${test.exam} 的分項名稱不可重複。`)
    }
    return [
      {
        exam: test.exam.trim(),
        score,
        sections,
        taken_at: test.taken_at || null,
      },
    ]
  })

  const language_levels: LanguageLevel[] = draft.language_levels.flatMap((level) => {
    const hasContent = level.framework.trim() || level.language.trim() || level.level.trim()
    if (!hasContent) {
      return []
    }
    if (!level.framework.trim() || !level.language.trim() || !level.level.trim()) {
      throw new Error('語言級別需要評量架構、語言與級別。')
    }
    return [
      {
        framework: level.framework.trim(),
        language: level.language.trim(),
        level: level.level.trim(),
        assessed_at: level.assessed_at || null,
      },
    ]
  })

  return {
    home_institution: draft.home_institution.trim(),
    degree: draft.degree.trim(),
    year: optionalNumber(draft.year === null ? '' : String(draft.year), '出發時年級'),
    major: draft.major.trim(),
    grade,
    grade_scale: gradeScale,
    language_tests,
    language_levels,
    nationality: draft.nationality.trim(),
    term: draft.term.trim(),
  }
}

export function AdvisorSummary({
  state,
  busy,
  saving,
  error,
  onConfirm,
}: AdvisorSummaryProps) {
  const [facts, setFacts] = useState<EditableFacts | null>(null)
  const [factors, setFactors] = useState<PreferenceFactor[]>([])
  const [dirty, setDirty] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)

  useEffect(() => {
    if (!state) {
      setFacts(null)
      setFactors([])
      setDirty(false)
      return
    }
    const factsToEdit =
      state.phase !== 'follow_up' && state.confirmed_at && state.confirmed_facts
        ? state.confirmed_facts
        : state.draft.facts
    const factorsToEdit =
      state.confirmed_at && state.confirmed_preferences
        ? state.confirmed_preferences.factors
        : state.draft.preference_draft.factors
    setFacts(editableFacts(factsToEdit))
    setFactors(factorsToEdit.map((factor) => ({ ...factor })))
    setDirty(false)
    setFormError(null)
  }, [state])

  function updateFact<K extends keyof Omit<EditableFacts, 'language_tests' | 'language_levels'>>(
    key: K,
    value: EditableFacts[K],
  ) {
    setFacts((current) => (current ? { ...current, [key]: value } : current))
    setDirty(true)
  }

  function updateTest(index: number, updater: (test: LanguageTestDraft) => LanguageTestDraft) {
    setFacts((current) =>
      current
        ? {
            ...current,
            language_tests: current.language_tests.map((test, currentIndex) =>
              currentIndex === index ? updater(test) : test,
            ),
          }
        : current,
    )
    setDirty(true)
  }

  function updateLevel(
    index: number,
    updater: (level: LanguageLevelDraft) => LanguageLevelDraft,
  ) {
    setFacts((current) =>
      current
        ? {
            ...current,
            language_levels: current.language_levels.map((level, currentIndex) =>
              currentIndex === index ? updater(level) : level,
            ),
          }
        : current,
    )
    setDirty(true)
  }

  function updateFactor(index: number, update: Partial<PreferenceFactor>) {
    setFactors((current) =>
      current.map((factor, currentIndex) =>
        currentIndex === index ? { ...factor, ...update, confirmed: false } : factor,
      ),
    )
    setDirty(true)
  }

  async function submitSummary(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!state || !facts) {
      return
    }

    try {
      setFormError(null)
      const request: AdvisorSummaryRequest = {
        expected_revision: state.summary_revision,
        facts: buildFacts(facts),
        preferences: {
          factors: factors
            .filter((factor) => factor.value.trim())
            .map((factor) => ({ ...factor, value: factor.value.trim(), confirmed: true })),
        },
      }
      await onConfirm(request)
    } catch (submitError) {
      setFormError(
        submitError instanceof Error ? submitError.message : '摘要資料格式不正確。',
      )
    }
  }

  const canConfirm =
    state !== null &&
    (state.phase === 'review' ||
      (state.confirmed_at !== null &&
        (state.phase === 'research' || state.phase === 'follow_up' || state.phase === 'ready')))
  const canEdit =
    state !== null &&
    (state.phase === 'review' ||
      (state.confirmed_at !== null &&
        (state.phase === 'research' || state.phase === 'ready')))
  const confirmedAndCurrent = Boolean(state?.confirmed_at && !dirty)
  const originalPhrases = state?.draft.preference_draft.source_texts ?? []

  return (
    <section aria-labelledby="advisor-summary-heading">
      <h2 id="advisor-summary-heading">摘要核對</h2>
      {!state || !facts ? (
        <p role="status">訪談載入後會在此顯示可編輯摘要。</p>
      ) : (
        <>
          <p>
            以下欄位是待核對的草稿；尚未確認的模型辨識不會作為申請事實或推薦條件。
          </p>
          {!canEdit && (
            <p className="inline-notice" role="status">
              {state.phase === 'follow_up'
                ? '完成必要補問後即可編輯摘要。'
                : '完成訪談後即可編輯摘要。'}
            </p>
          )}
          {saving && <p role="status">正在儲存摘要，請稍候。</p>}
          <form onSubmit={submitSummary}>
            <fieldset disabled={!canEdit || busy}>
              <legend>固定事實</legend>
              <div className="form-grid">
                <label>
                  就讀學校
                  <input
                    value={facts.home_institution}
                    onChange={(event) => updateFact('home_institution', event.target.value)}
                  />
                </label>
                <label>
                  學位類別
                  <input
                    value={facts.degree}
                    onChange={(event) => updateFact('degree', event.target.value)}
                  />
                </label>
                <label>
                  出發時年級
                  <input
                    type="number"
                    step="1"
                    value={facts.year ?? ''}
                    onChange={(event) =>
                      updateFact('year', event.target.value ? Number(event.target.value) : null)
                    }
                  />
                </label>
                <label>
                  主修科系
                  <input
                    value={facts.major}
                    onChange={(event) => updateFact('major', event.target.value)}
                  />
                </label>
                <label>
                  GPA
                  <input
                    type="number"
                    step="any"
                    value={facts.grade ?? ''}
                    onChange={(event) =>
                      updateFact('grade', event.target.value ? Number(event.target.value) : null)
                    }
                  />
                </label>
                <label>
                  GPA 滿分制
                  <input
                    value={facts.grade_scale}
                    onChange={(event) => updateFact('grade_scale', event.target.value)}
                    placeholder="例如 4.3 或 100 分制"
                  />
                </label>
                <label>
                  國籍或護照身份
                  <input
                    value={facts.nationality}
                    onChange={(event) => updateFact('nationality', event.target.value)}
                  />
                </label>
                <label>
                  預計交換學期
                  <input
                    value={facts.term}
                    onChange={(event) => updateFact('term', event.target.value)}
                    placeholder="例如 2027 Fall"
                  />
                </label>
              </div>

              <div className="summary-subsection">
                <h3>語言檢定</h3>
                {facts.language_tests.map((test, testIndex) => (
                  <fieldset className="nested-fieldset" key={`test-${testIndex}`}>
                    <legend>{test.exam || `新檢定 ${testIndex + 1}`}</legend>
                    <div className="form-grid">
                      <label>
                        考試名稱
                        <input
                          aria-label={`考試名稱 ${testIndex + 1}`}
                          value={test.exam}
                          onChange={(event) =>
                            updateTest(testIndex, (current) => ({
                              ...current,
                              exam: event.target.value,
                            }))
                          }
                        />
                      </label>
                      <label>
                        {test.exam || '檢定'} 總分
                        <input
                          aria-label={`${test.exam || '檢定'} 總分`}
                          type="number"
                          step="any"
                          value={test.score}
                          onChange={(event) =>
                            updateTest(testIndex, (current) => ({
                              ...current,
                              score: event.target.value,
                            }))
                          }
                        />
                      </label>
                      <label>
                        考試日期
                        <input
                          aria-label={`${test.exam || '檢定'} 考試日期`}
                          type="date"
                          value={test.taken_at}
                          onChange={(event) =>
                            updateTest(testIndex, (current) => ({
                              ...current,
                              taken_at: event.target.value,
                            }))
                          }
                        />
                      </label>
                    </div>
                    <div className="section-scores">
                      {test.sections.map((section, sectionIndex) => (
                        <div className="section-score-row" key={`section-${sectionIndex}`}>
                          <label>
                            分項名稱
                            <input
                              aria-label={`${test.exam || '檢定'} 分項名稱 ${sectionIndex + 1}`}
                              value={section.name}
                              onChange={(event) =>
                                updateTest(testIndex, (current) => ({
                                  ...current,
                                  sections: current.sections.map((item, itemIndex) =>
                                    itemIndex === sectionIndex
                                      ? { ...item, name: event.target.value }
                                      : item,
                                  ),
                                }))
                              }
                            />
                          </label>
                          <label>
                            {test.exam} {section.name || `分項 ${sectionIndex + 1}`} 分數
                            <input
                              aria-label={`${test.exam} ${section.name || `分項 ${sectionIndex + 1}`} 分數`}
                              type="number"
                              step="any"
                              value={section.score}
                              onChange={(event) =>
                                updateTest(testIndex, (current) => ({
                                  ...current,
                                  sections: current.sections.map((item, itemIndex) =>
                                    itemIndex === sectionIndex
                                      ? { ...item, score: event.target.value }
                                      : item,
                                  ),
                                }))
                              }
                            />
                          </label>
                          <button
                            type="button"
                            className="text-button"
                            onClick={() =>
                              updateTest(testIndex, (current) => ({
                                ...current,
                                sections: current.sections.filter(
                                  (_item, itemIndex) => itemIndex !== sectionIndex,
                                ),
                              }))
                            }
                          >
                            移除分項
                          </button>
                        </div>
                      ))}
                    </div>
                    <div className="button-row">
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() =>
                          updateTest(testIndex, (current) => ({
                            ...current,
                            sections: [...current.sections, { name: '', score: '' }],
                          }))
                        }
                      >
                        新增分項
                      </button>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => {
                          setFacts((current) =>
                            current
                              ? {
                                  ...current,
                                  language_tests: current.language_tests.filter(
                                    (_item, itemIndex) => itemIndex !== testIndex,
                                  ),
                                }
                              : current,
                          )
                          setDirty(true)
                        }}
                      >
                        刪除 {test.exam || '這筆語言檢定'}
                      </button>
                    </div>
                  </fieldset>
                ))}
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setFacts((current) =>
                      current
                        ? {
                            ...current,
                            language_tests: [
                              ...current.language_tests,
                              { exam: '', score: '', sections: [], taken_at: '' },
                            ],
                          }
                        : current,
                    )
                    setDirty(true)
                  }}
                >
                  新增語言檢定
                </button>
              </div>

              <div className="summary-subsection">
                <h3>直接確認的語言級別</h3>
                {facts.language_levels.map((level, index) => (
                  <div className="form-grid language-level-row" key={`level-${index}`}>
                    <label>
                      評量架構
                      <input
                        value={level.framework}
                        onChange={(event) =>
                          updateLevel(index, (current) => ({
                            ...current,
                            framework: event.target.value,
                          }))
                        }
                      />
                    </label>
                    <label>
                      語言
                      <input
                        value={level.language}
                        onChange={(event) =>
                          updateLevel(index, (current) => ({
                            ...current,
                            language: event.target.value,
                          }))
                        }
                      />
                    </label>
                    <label>
                      {level.framework} 等級
                      <input
                        aria-label={`${level.framework} 等級`}
                        value={level.level}
                        onChange={(event) =>
                          updateLevel(index, (current) => ({
                            ...current,
                            level: event.target.value,
                          }))
                        }
                      />
                    </label>
                    <label>
                      評量日期
                      <input
                        type="date"
                        value={level.assessed_at}
                        onChange={(event) =>
                          updateLevel(index, (current) => ({
                            ...current,
                            assessed_at: event.target.value,
                          }))
                        }
                      />
                    </label>
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => {
                        setFacts((current) =>
                          current
                            ? {
                                ...current,
                                language_levels: current.language_levels.filter(
                                  (_item, itemIndex) => itemIndex !== index,
                                ),
                              }
                            : current,
                        )
                        setDirty(true)
                      }}
                    >
                      移除語言級別
                    </button>
                  </div>
                ))}
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    setFacts((current) =>
                      current
                        ? {
                            ...current,
                            language_levels: [
                              ...current.language_levels,
                              { framework: 'CEFR', language: '', level: '', assessed_at: '' },
                            ],
                          }
                        : current,
                    )
                    setDirty(true)
                  }}
                >
                  新增語言級別
                </button>
              </div>
            </fieldset>

            <fieldset aria-label="待確認偏好" disabled={!canEdit || busy}>
              <legend>待確認偏好</legend>
              <p>以下是從自然語言辨識出的軟性偏好；請保留、修改或刪除，不會用來改寫 GPA 或檢定分數。</p>
              {originalPhrases.length > 0 && (
                <div className="source-phrases">
                  <p>原始偏好句</p>
                  <ul>
                    {originalPhrases.map((phrase, index) => (
                      <li key={`${index}-${phrase}`}>{phrase}</li>
                    ))}
                  </ul>
                </div>
              )}
              {factors.map((factor, index) => (
                <div className="preference-row" key={`preference-${index}`}>
                  <label>
                    偏好類別
                    <select
                      aria-label={`偏好類別 ${index + 1}`}
                      value={factor.key}
                      onChange={(event) =>
                        updateFactor(index, { key: event.target.value as PreferenceKey })
                      }
                    >
                      {Object.entries(preferenceLabels).map(([key, label]) => (
                        <option key={key} value={key}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    偏好內容 {index + 1}
                    <input
                      aria-label={`偏好內容 ${index + 1}`}
                      value={factor.value}
                      onChange={(event) => updateFactor(index, { value: event.target.value })}
                    />
                  </label>
                  <div className="preference-evidence">
                    {factor.evidence && <p>辨識依據：{factor.evidence}</p>}
                    {factor.confidence === null || factor.confidence === undefined ? (
                      <p className="uncertainty">信心未提供，請核對。</p>
                    ) : factor.confidence < 0.7 ? (
                      <p className="uncertainty">
                        信心偏低（{Math.round(factor.confidence * 100)}%），請確認。
                      </p>
                    ) : null}
                    {factor.negated && (
                      <p className="uncertainty">辨識到否定語氣，請確認這不是你的偏好。</p>
                    )}
                    {!factor.confirmed && <p>尚未確認</p>}
                    <label className="checkbox-label">
                      <input
                        type="checkbox"
                        checked={factor.negated}
                        aria-label={`偏好為否定或排除 ${index + 1}`}
                        onChange={(event) =>
                          updateFactor(index, { negated: event.target.checked })
                        }
                      />
                      這項內容表示我不希望或要排除的選項
                    </label>
                  </div>
                  <button
                    type="button"
                    className="text-button"
                    aria-label={`刪除第 ${index + 1} 個偏好`}
                    onClick={() => {
                      setFactors((current) => current.filter((_item, itemIndex) => itemIndex !== index))
                      setDirty(true)
                    }}
                  >
                    刪除此偏好
                  </button>
                </div>
              ))}
              <button
                type="button"
                className="secondary-button"
                onClick={() => {
                  setFactors((current) => [
                    ...current,
                    {
                      key: 'lifestyle',
                      value: '',
                      evidence: '',
                      negated: false,
                      confidence: null,
                      confirmed: false,
                    },
                  ])
                  setDirty(true)
                }}
              >
                新增偏好
              </button>
            </fieldset>

            {formError && <p role="alert">{formError}</p>}
            {error && <p role="alert">{error}</p>}
            {confirmedAndCurrent ? (
              <p role="status">摘要已確認，第 {state.summary_revision} 版。</p>
            ) : dirty && state.confirmed_at ? (
              <p role="status">此摘要有尚未確認的修改，重新確認後才能開始研究。</p>
            ) : null}
            <p role="status">
              {confirmedAndCurrent
                ? '學校清單也完成審核後，才能開始研究。'
                : '完成訪談並確認摘要後才能開始研究；學校清單也需要先審核。'}
            </p>
            <button type="submit" disabled={!canConfirm || busy}>
              {state.confirmed_at ? '重新確認摘要' : '確認摘要'}
            </button>
          </form>
        </>
      )}
    </section>
  )
}
