import { describe, expect, it } from 'vitest'

import { deriveWorkflow, type WorkflowDocument } from '../src/workflow'

const reviewedDocument: WorkflowDocument = {
  id: 'document-1',
  filename: 'schools.pdf',
  status: 'reviewed',
  reviewRevision: 1,
  confirmedCount: 1,
  candidateCount: 2,
  saved: true,
}

describe('guided workflow', () => {
  it('starts with upload and unlocks review only after a document exists', () => {
    const initial = deriveWorkflow({ documents: [], reviewedCount: 0, advisor: null })
    expect(initial.map((step) => step.state)).toEqual(['current', 'locked', 'locked', 'locked', 'locked'])
    expect(initial[1].reason).toMatch(/上傳/)

    const uploaded = deriveWorkflow({ documents: [reviewedDocument], reviewedCount: 0, advisor: null })
    expect(uploaded.map((step) => step.state)).toEqual(['complete', 'current', 'locked', 'locked', 'locked'])
  })

  it('requires a saved school row, confirmed summary, and current research in order', () => {
    const base = {
      documents: [reviewedDocument],
      reviewedCount: 1,
      advisor: { confirmed_at: null, confirmed_facts: null, confirmed_preferences: null, phase: 'intake', research_status: 'not_started' },
    }
    expect(deriveWorkflow(base).map((step) => step.state)).toEqual(['complete', 'complete', 'current', 'locked', 'locked'])

    const confirmed = {
      ...base,
      advisor: { confirmed_at: '2026-11-16', confirmed_facts: {}, confirmed_preferences: {}, confirmed_revision: 1, summary_revision: 1, phase: 'review', research_status: 'not_started' },
    }
    expect(deriveWorkflow(confirmed).map((step) => step.state)).toEqual(['complete', 'complete', 'complete', 'current', 'locked'])
    expect(deriveWorkflow(confirmed)[3].reason).toMatch(/勾選最多五所學校.*Step 5/)
    expect(deriveWorkflow(confirmed)[3].reason).not.toMatch(/Step 3/)
    expect(deriveWorkflow({ ...confirmed, advisor: { ...confirmed.advisor, confirmed_revision: null } })[2].state).toBe('current')
    expect(deriveWorkflow({ ...confirmed, advisor: { ...confirmed.advisor, pending_confirmation: true } })[2].state).toBe('current')
    expect(deriveWorkflow({ ...confirmed, advisor: { confirmed_at: '2026-11-16', confirmed_facts: {}, confirmed_preferences: {}, phase: 'review', research_status: 'not_started' } })[2].state).toBe('current')

    const ready = { ...confirmed, advisor: { ...confirmed.advisor, phase: 'ready', research_status: 'complete' } }
    expect(deriveWorkflow(ready).map((step) => step.state)).toEqual(['complete', 'complete', 'complete', 'current', 'locked'])
    expect(deriveWorkflow({ ...ready, selectedSchoolId: 'school-1' }).map((step) => step.state)).toEqual(['complete', 'complete', 'complete', 'complete', 'current'])
    expect(deriveWorkflow({ ...ready, selectedSchoolId: 'school-1', researchDocumentsMatch: false })[4].state).toBe('locked')
    expect(deriveWorkflow({ ...ready, researchDocumentsMatch: false })[3].reason).toMatch(/學校或已確認資料已變更/)
    expect(deriveWorkflow({ ...ready, advisor: { ...ready.advisor, phase: 'review', research_status: 'stale' } })[3].state).toBe('current')
  })
})
