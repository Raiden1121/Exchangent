import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import App from '../src/App'

it('renders the interview-first flow and the Azure data notice', () => {
  const markup = renderToStaticMarkup(createElement(App))

  expect(markup).toContain('原始回答會傳送至 Azure Language')
  expect(markup).not.toContain('目前僅建立檔案架構')
  for (const heading of ['交換目標訪談', '摘要核對', '交換文件', '推薦結果', '證據問答']) {
    expect(markup).toContain(heading)
  }
})
