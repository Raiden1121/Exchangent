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
  const researchComplete = Boolean(
    summaryConfirmed &&
      !input.advisor?.pending_confirmation &&
      typeof input.advisor?.confirmed_revision === 'number' &&
      input.advisor.confirmed_revision === input.advisor.summary_revision &&
      hasReviewedSchool &&
      input.advisor?.phase === 'ready' &&
      input.advisor.research_status === 'complete' &&
      input.researchDocumentsMatch !== false,
  )
  const completed = [hasUpload, hasReviewedSchool, summaryConfirmed, researchComplete, false]
  const reasons = [
    null,
    '請先上傳並完成交換校或名額清單 PDF 的分析。',
    '請先選擇並儲存至少一間有興趣的學校。',
    '請先完成訪談並確認申請條件與偏好。',
    input.researchDocumentsMatch === false
      ? '學校資料已變更，請重新查找官方資訊。'
      : input.advisor?.research_status === 'stale'
        ? '已確認的申請資料已變更，請重新查找官網。'
        : '請先完成官方資料研究與必要的資格補問。',
  ]
  const currentReasons = [
    input.uploadRunning ? '請等待所有 PDF 完成分析。' : '請上傳並分析交換校或名額清單 PDF。',
    '請選擇並儲存至少一間有興趣的學校。',
    '請完成訪談並確認申請條件與偏好。',
    input.researchDocumentsMatch === false
      ? '學校資料已變更，請重新查找官方資訊。'
      : input.advisor?.research_status === 'stale'
        ? '已確認的申請資料已變更，請重新查找官網。'
        : '請完成官方資料研究與必要的資格補問。',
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
