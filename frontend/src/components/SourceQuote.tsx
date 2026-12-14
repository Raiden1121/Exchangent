import type { CityMonthlyTotal } from '../api/client'

export function SourceQuote({ excerpt, translation, title, url, relation = 'exact' }: {
  excerpt: string
  translation?: string | null
  title: string
  url?: string | null
  relation?: 'exact' | 'same_topic'
}) {
  if (!excerpt.trim()) return null
  return <div className="source-quote">
    {translation && <p>{translation}</p>}
    <details><summary>{relation === 'same_topic' ? '同主題來源英文原句' : '查看英文原句與來源'}</summary>
      <blockquote lang="en">{excerpt}</blockquote>
      {url ? <a href={url} target="_blank" rel="noreferrer">{title || '開啟來源'}</a> : <span>{title}</span>}
    </details>
  </div>
}

export function CityMonthlyCost({ total }: { total?: CityMonthlyTotal | null }) {
  if (!total || total.origin === 'unavailable' || !total.city || !total.currency || !total.lower) {
    return <p className="school-detail-unknown">{total?.note || '尚無可核對的城市每月總額。'}</p>
  }
  const amount = total.lower === total.upper ? total.lower : `${total.lower}–${total.upper}`
  return <div className="city-monthly-cost">
    <p>{total.city} · {total.currency} {amount}／月 · {total.origin === 'source' ? '來源資料' : 'AI 推估'}</p>
    {total.origin === 'source' && total.source_excerpt && <SourceQuote excerpt={total.source_excerpt}
      translation={total.source_excerpt_zh_hant} title={total.source_title || '生活費來源'} url={total.source_url} />}
  </div>
}
