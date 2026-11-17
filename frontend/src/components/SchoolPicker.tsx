import { useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, Search } from 'lucide-react'

import type { DocumentCandidate, DocumentUploadResponse } from '../api/client'
import { countryGroup, regions, type Region } from './countryRegions'

export type ReviewCandidate = DocumentCandidate & { confirmed: boolean }
export type ReviewDocument = Omit<DocumentUploadResponse, 'candidates'> & {
  candidates: ReviewCandidate[]
  saved: boolean
  saveMessage: string | null
}

type RegionFilter = Region | '全部' | '美洲'
type SchoolRow = {
  candidate: ReviewCandidate
  document: ReviewDocument
  region: Region
  country: string
}

const PAGE_SIZE = 24

function inRegion(row: SchoolRow, filter: RegionFilter): boolean {
  return filter === '全部' || row.region === filter ||
    (filter === '美洲' && (row.region === '北美洲' || row.region === '南美洲'))
}

function isSelectable(row: SchoolRow): boolean {
  const { candidate, document } = row
  return Boolean(candidate.name.trim()) && candidate.source_page !== null &&
    Number.isInteger(candidate.source_page) && candidate.source_page >= 1 &&
    candidate.source_page <= document.page_count
}

function duplicateKey(row: SchoolRow): string {
  return `${row.candidate.name}|${row.country}|${row.candidate.program}`
    .normalize('NFKC').replace(/\s+/g, '').toLocaleLowerCase()
}

function displayProgram(value: string): string | null {
  const cleaned = value.trim()
  if (!cleaned || ['未標明', '未提供', '未知', '—', '-'].includes(cleaned)) return null
  return cleaned
}

export function SchoolPicker({ documents, busy, onToggle, onSave }: {
  documents: ReviewDocument[]
  busy: boolean
  onToggle: (ids: Set<string>, selected: boolean) => void
  onSave: () => void
}) {
  const [region, setRegion] = useState<RegionFilter>('全部')
  const [country, setCountry] = useState('全部')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)

  const rows = useMemo<SchoolRow[]>(() => documents.flatMap((document) =>
    (document.document_type === 'other' || document.document_type === 'school_material' ? [] : document.candidates)
      .filter((candidate) => candidate.name.trim() && candidate.source_page !== null)
      .map((candidate) => ({ candidate, document, ...countryGroup(candidate.country) })),
  ), [documents])
  const duplicateKeys = useMemo(() => {
    const counts = new Map<string, number>()
    for (const row of rows) {
      if (row.candidate.name.trim()) {
        const key = duplicateKey(row)
        counts.set(key, (counts.get(key) ?? 0) + 1)
      }
    }
    return new Set([...counts].filter(([, count]) => count > 1).map(([key]) => key))
  }, [rows])
  const countries = useMemo(() => [...new Set(rows.filter((row) => inRegion(row, region))
    .map((row) => row.country))].sort((a, b) => a.localeCompare(b, 'zh-Hant')), [rows, region])
  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    return rows.filter((row) =>
      inRegion(row, region) &&
      (country === '全部' || row.country === country) &&
      (!needle || [row.candidate.name, row.candidate.program, row.candidate.country, row.document.filename]
        .some((value) => value.toLocaleLowerCase().includes(needle))),
    )
  }, [rows, region, country, query])
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const currentPage = Math.min(page, pageCount - 1)
  const visible = filtered.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)
  const selectedCount = rows.filter((row) => row.candidate.confirmed && row.document.saved).length
  const pendingCount = rows.filter((row) => row.candidate.confirmed && !row.document.saved).length
  const dirtyCount = documents.filter((document) => !document.saved &&
    ['review_required', 'needs_manual_review', 'reviewed'].includes(document.status)).length
  const filteredSelectable = filtered.filter(isSelectable)
  const selectedFiltered = filteredSelectable.filter((row) => row.candidate.confirmed).length
  const hasProgram = rows.some((row) => displayProgram(row.candidate.program) !== null)
  const quickGroups: Array<{ label: string; includes: (row: SchoolRow) => boolean }> = [
    { label: '全部', includes: () => true },
    { label: '美洲', includes: (row) => row.region === '北美洲' || row.region === '南美洲' },
    ...regions.map((item) => ({ label: item, includes: (row: SchoolRow) => row.region === item })),
  ]

  return (
    <div className="school-picker">
      <div className="school-picker-heading">
        <div>
          <h3>選擇有興趣的交換學校</h3>
          <p>勾選想研究的學校，儲存後系統會查找各校官方資訊。</p>
        </div>
        <div className="selection-summary" role="status">
          <strong>{selectedCount} 間已儲存</strong>
          {pendingCount > 0 && <span> · {pendingCount} 間待儲存</span>}
        </div>
      </div>

      {documents.filter((document) => document.status === 'analysis_failed').map((document) => (
        <p key={document.document_id} className="page-error">{document.filename} 解析失敗。請回到「上傳資料」重新選取原檔並重試。</p>
      ))}
      {rows.length === 0 ? (
        <p className="school-empty">目前沒有可選擇的學校。請回到上傳步驟，確認 PDF 已解析完成。</p>
      ) : (
        <>
          <div className="school-quick-select" aria-label="依地區快速選取學校">
            <strong>快速選取</strong>
            <div>
              {quickGroups.map((group) => {
                const available = rows.filter((row) => isSelectable(row) && group.includes(row))
                const allSelected = available.length > 0 && available.every((row) => row.candidate.confirmed)
                return <button type="button" key={group.label} className="secondary-button"
                  aria-pressed={allSelected}
                  disabled={busy || available.length === 0}
                  onClick={() => onToggle(new Set(available.map((row) => row.candidate.id)), !allSelected)}>
                  {group.label} <span>{available.length}</span>
                </button>
              })}
              <button type="button" className="text-button" disabled={busy || !rows.some((row) => row.candidate.confirmed)}
                onClick={() => onToggle(new Set(rows.map((row) => row.candidate.id)), false)}>取消全部選擇</button>
            </div>
          </div>

          <div className="school-filters" aria-label="篩選交換學校">
            <label className="school-search"><Search size={17} aria-hidden="true" /><span className="sr-only">搜尋學校或計畫</span>
              <input type="search" placeholder="搜尋學校、計畫或文件" value={query} onChange={(event) => { setQuery(event.currentTarget.value); setPage(0) }} />
            </label>
            <label>洲別
              <select value={region} onChange={(event) => { setRegion(event.currentTarget.value as RegionFilter); setCountry('全部'); setPage(0) }}>
                <option value="全部">全部洲別</option>
                <option value="美洲">美洲</option>
                {regions.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
            <label>國家／地區
              <select value={country} onChange={(event) => { setCountry(event.currentTarget.value); setPage(0) }}>
                <option value="全部">全部國家</option>
                {countries.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
          </div>

          <div className="school-bulk-actions">
            <span>找到 {filtered.length} 列 · 此範圍已選 {selectedFiltered}/{filteredSelectable.length} 間</span>
            <button type="button" className="text-button" disabled={busy || selectedFiltered === 0}
              onClick={() => onToggle(new Set(filteredSelectable.map((row) => row.candidate.id)), false)}>清除目前篩選的選擇</button>
          </div>

          <div className="school-table-scroll">
            <table className="school-table">
              <caption className="sr-only">交換學校清單，勾選要研究的學校</caption>
              <thead><tr><th scope="col">選取</th><th scope="col">學校</th><th scope="col">洲別／國家</th><th scope="col">{hasProgram ? '科系／其他說明' : '其他說明'}</th><th scope="col">名額</th><th scope="col">語言要求</th></tr></thead>
              <tbody>
                {visible.map((row) => {
                  const { candidate, document } = row
                  const selectable = isSelectable(row)
                  const label = candidate.name.trim() || '未辨識學校名稱'
                  return <tr key={`${document.document_id}:${candidate.id}`} className={candidate.confirmed ? 'is-selected' : ''}>
                    <td data-label="選取"><input type="checkbox" checked={candidate.confirmed} disabled={busy || !selectable}
                      onChange={(event) => onToggle(new Set([candidate.id]), event.currentTarget.checked)}
                      aria-label={`選擇 ${label}${candidate.program ? `，${candidate.program}` : ''}`} /></td>
                    <td data-label="學校"><strong>{label}</strong>
                      {!selectable && <small className="school-issue">資料不足，無法選取</small>}
                      {duplicateKeys.has(duplicateKey(row)) && <small className="school-issue">疑似重複列</small>}
                      {candidate.review_issues.length > 0 && <small className="school-issue">擷取結果有疑慮</small>}
                    </td>
                    <td data-label="洲別／國家">{row.region}<small>{row.country}</small></td>
                    <td data-label={hasProgram ? '科系／其他說明' : '其他說明'}>{displayProgram(candidate.program)}{candidate.notes_text && <small>{candidate.notes_text}</small>}</td>
                    <td data-label="名額">{candidate.quota || '—'}</td>
                    <td data-label="語言要求">{candidate.language_text || '—'}</td>
                  </tr>
                })}
              </tbody>
            </table>
            {visible.length === 0 && <p className="school-empty">沒有符合篩選條件的學校，請調整洲別、國家或搜尋詞。</p>}
          </div>
          {pageCount > 1 && <nav className="school-pages" aria-label="學校清單分頁">
            <button type="button" className="secondary-button" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}><ChevronLeft size={16} aria-hidden="true" /> 上一頁</button>
            <span>第 {currentPage + 1}／{pageCount} 頁</span>
            <button type="button" className="secondary-button" disabled={currentPage >= pageCount - 1} onClick={() => setPage(currentPage + 1)}>下一頁 <ChevronRight size={16} aria-hidden="true" /></button>
          </nav>}

          <div className="school-save-bar">
            <div><strong>已儲存 {selectedCount} 間學校</strong><p>選擇後請儲存，下一步才能開始訪談。修改選擇後需要重新查找官網。</p></div>
            <button type="button" disabled={busy || dirtyCount === 0} onClick={onSave}>{busy ? '正在儲存…' : '儲存所選學校'}</button>
          </div>
          {documents.map((document) => document.saveMessage && <p key={document.document_id} className="success-message" role="status">{document.filename}：{document.saveMessage}</p>)}
        </>
      )}
    </div>
  )
}
