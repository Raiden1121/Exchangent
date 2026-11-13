export const API_BASE = import.meta.env.DEV
  ? 'http://127.0.0.1:8000/api'
  : '/api'

export type ApiFailure =
  | { kind: 'network'; message: string }
  | { kind: 'http'; status: number; message: string }
  | { kind: 'invalid_response'; status: number; message: string }

export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; error: ApiFailure }

/** Request JSON from the local API and return failures as typed values. */
export async function requestJson<T>(
  path: string,
  init?: RequestInit,
): Promise<ApiResult<T>> {
  const normalizedPath = path.replace(/^\/+/, '')
  let response: Response

  try {
    response = await fetch(`${API_BASE}/${normalizedPath}`, init)
  } catch {
    return {
      ok: false,
      error: {
        kind: 'network',
        message: 'Could not reach the local Exangent API.',
      },
    }
  }

  if (!response.ok) {
    return {
      ok: false,
      error: {
        kind: 'http',
        status: response.status,
        message: `API returned HTTP ${response.status}.`,
      },
    }
  }

  if (response.status === 204) {
    return { ok: true, data: undefined as T }
  }

  try {
    return { ok: true, data: (await response.json()) as T }
  } catch {
    return {
      ok: false,
      error: {
        kind: 'invalid_response',
        status: response.status,
        message: 'API returned invalid JSON.',
      },
    }
  }
}
