import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import App from '../src/App'

it('renders the guided workflow and the Azure data notice', () => {
  const markup = renderToStaticMarkup(createElement(App))

  expect(markup).toContain('Azure Language')
  expect(markup).not.toContain('目前僅建立檔案架構')
  for (const heading of ['上傳資料', '選擇學校', '申請訪談', '查找官網', '推薦結果']) {
    expect(markup).toContain(heading)
  }
})
