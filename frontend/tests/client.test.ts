import { afterEach, expect, it, vi } from 'vitest'

import { API_BASE, requestJson } from '../src/api/client'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('uses a same-origin API path so the local Vite proxy can forward requests without CORS', () => {
  expect(API_BASE).toBe('/api')
})

it('returns typed HTTP failures without exposing the response body', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(
      new Response('private server detail', { status: 503 }),
    ),
  )

  const result = await requestJson('/sessions')

  expect(result).toEqual({
    ok: false,
    error: {
      kind: 'http',
      status: 503,
      message: 'API returned HTTP 503.',
    },
  })
  expect(JSON.stringify(result)).not.toContain('private server detail')
})

it('returns a typed network failure instead of throwing', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('private detail')))

  const result = await requestJson('/sessions')

  expect(result).toEqual({
    ok: false,
    error: {
      kind: 'network',
      message: 'Could not reach the local Exchangent API.',
    },
  })
})
