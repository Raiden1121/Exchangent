export const workflowIds = ['upload', 'review', 'interview', 'research', 'results'] as const

export type WorkflowId = (typeof workflowIds)[number]
export type WorkflowState = 'complete' | 'current' | 'locked'

export interface WorkflowDocument {
  id: string
  filename: string
  status: string
  reviewRevision: number
  confirmedCount: number
  candidateCount: number
  saved: boolean
}

export interface WorkflowInput {
  documents: WorkflowDocument[]
  uploadRunning?: boolean
  reviewedCount: number
  advisor: {
    confirmed_at: string | null
    confirmed_facts: unknown
    confirmed_preferences: unknown
    phase: string
    research_status: string
    pending_confirmation?: boolean
    confirmed_revision?: number | null
    summary_revision?: number
  } | null
  researchDocumentsMatch?: boolean
  selectedSchoolId?: string | null
}

export interface WorkflowStep {
  id: WorkflowId
  state: WorkflowState
  reason: string | null
}

export function documentRevisionSignature(documents: WorkflowDocument[]): string {
  return documents
    .map((document) => `${document.id}:${document.reviewRevision}:${document.saved ? 'saved' : 'editing'}:${document.confirmedCount}`)
    .sort()
    .join('|')
}

export function deriveWorkflow(input: WorkflowInput): WorkflowStep[] {
  const hasUpload = !input.uploadRunning && input.documents.some((document) =>
    ['review_required', 'needs_manual_review', 'reviewed'].includes(document.status))
  const hasReviewedSchool = input.reviewedCount > 0
  const summaryConfirmed = Boolean(
    input.advisor?.confirmed_at &&
      input.advisor.confirmed_facts &&
      input.advisor.confirmed_preferences &&
      input.advisor.phase !== 'intake' &&
      !input.advisor.pending_confirmation &&
      typeof input.advisor.confirmed_revision === 'number' &&
      input.advisor.confirmed_revision === input.advisor.summary_revision,
  )
  const selectionIsCurrent = Boolean(
    input.selectedSchoolId &&
      summaryConfirmed &&
      hasReviewedSchool &&
      input.researchDocumentsMatch !== false,
  )
  const completed = [hasUpload, hasReviewedSchool, summaryConfirmed, selectionIsCurrent, false]
  const reasons = [
    null,
    '請先上傳並完成交換校或名額清單 PDF 的分析。',
    '請先選擇並儲存至少一間有興趣的學校。',
    '請先完成訪談並確認申請條件與偏好。',
    input.researchDocumentsMatch === false
      ? '已選學校或申請資料已變更，請先重新查看適配排名。'
      : '請先從適配排名選擇一所學校。',
  ]
  const currentReasons = [
    input.uploadRunning ? '請等待所有 PDF 完成分析。' : '請上傳並分析交換校或名額清單 PDF。',
    '請選擇並儲存至少一間有興趣的學校。',
    '請完成訪談並確認申請條件與偏好。',
    input.researchDocumentsMatch === false
      ? '學校或已確認資料已變更，排名正在重新整理。'
      : '請勾選最多五所學校，確認後進入 Step 5 深入探索。',
    null,
  ]

  let firstIncomplete = completed.findIndex((value) => !value)
  if (firstIncomplete < 0) firstIncomplete = completed.length - 1
  return workflowIds.map((id, index) => ({
    id,
    state: completed[index] ? 'complete' : index === firstIncomplete ? 'current' : 'locked',
    reason: completed[index] ? null : index === firstIncomplete ? currentReasons[index] : reasons[index],
  }))
}
