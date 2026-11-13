import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, it } from 'vitest'

import App from '../src/App'

it('labels the scaffold and renders the planned sections', () => {
  const markup = renderToStaticMarkup(createElement(App))

  expect(markup).toContain('目前僅建立檔案架構。上傳、推薦與問答尚未實作。')
  expect(markup).not.toContain('<button')
  for (const heading of ['個人條件', '交換文件', '推薦結果', '證據問答']) {
    expect(markup).toContain(`<h2>${heading}</h2>`)
  }
})
