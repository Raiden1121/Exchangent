import { afterEach, expect, it, vi } from 'vitest'

import { API_BASE, requestJson } from '../src/api/client'

afterEach(() => {
  vi.unstubAllGlobals()
})

it('uses the loopback API only in a local Vite environment', () => {
  expect(API_BASE).toBe(
    import.meta.env.DEV ? 'http://127.0.0.1:8000/api' : '/api',
  )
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
      message: 'Could not reach the local Exangent API.',
    },
  })
})
