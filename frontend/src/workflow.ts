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
  reviewedCount: number
  advisor: {
    confirmed_at: string | null
    confirmed_facts: unknown
    confirmed_preferences: unknown
    phase: string
    research_status: string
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
  const hasUpload = input.documents.length > 0
  const hasReviewedSchool = input.reviewedCount > 0
  const summaryConfirmed = Boolean(
    input.advisor?.confirmed_at &&
      input.advisor.confirmed_facts &&
      input.advisor.confirmed_preferences,
  )
  const researchComplete = Boolean(
    summaryConfirmed &&
      hasReviewedSchool &&
      input.advisor?.phase === 'ready' &&
      input.advisor.research_status === 'complete' &&
      input.researchDocumentsMatch !== false,
  )
  const completed = [hasUpload, hasReviewedSchool, summaryConfirmed, researchComplete, false]
  const reasons = [
    null,
    '請先上傳交換校或名額清單 PDF。',
    '請先核對並儲存至少一列學校資料。',
    '請先完成訪談並確認申請條件與偏好。',
    input.researchDocumentsMatch === false
      ? '學校資料已變更，請重新查找官方資訊。'
      : input.advisor?.research_status === 'stale'
        ? '已確認的申請資料已變更，請重新查找官網。'
        : '請先完成官方資料研究與必要的資格補問。',
  ]
  const currentReasons = [
    '請上傳交換校或名額清單 PDF。',
    '請核對並儲存至少一列學校資料。',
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
