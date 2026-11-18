import type { SchoolDetailResearchProgress } from '../api/client'

export function isSchoolResearchReady(status: SchoolDetailResearchProgress['status']): boolean {
  return status === 'complete' || status === 'partial'
}

export function schoolResearchStatusLabel(status: SchoolDetailResearchProgress['status']): string {
  switch (status) {
    case 'complete': return '已整理完成'
    case 'partial': return '已整理，部分資料待補'
    case 'queued': return '等待研究'
    case 'running': return '正在整理'
    case 'stale': return '資料已更新，待重新研究'
    case 'failed': return '研究失敗'
    default: return '等待啟動'
  }
}
