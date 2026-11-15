export const API_BASE = import.meta.env.DEV
  ? 'http://127.0.0.1:8000/api'
  : '/api'

export type ApiFailure =
  | { kind: 'network'; message: string }
  | { kind: 'http'; status: number; message: string }
  | { kind: 'invalid_response'; status: number; message: string }
  | { kind: 'storage'; message: string }

export interface SessionResponse {
  id: string
  expires_at?: string
}

export type AdvisorPhase = 'intake' | 'review' | 'research' | 'follow_up' | 'ready'

export type AdvisorSlot =
  | 'home_institution'
  | 'degree'
  | 'year'
  | 'major'
  | 'grade'
  | 'grade_scale'
  | 'language_tests'
  | 'language_levels'
  | 'nationality'
  | 'term'
  | 'preferences'

export type PreferenceKey =
  | 'destination'
  | 'regional_travel'
  | 'budget'
  | 'course_interest'
  | 'lifestyle'
  | 'transport'

export interface LanguageTest {
  exam: string
  score: number
  sections: Record<string, number>
  taken_at: string | null
}

export interface LanguageLevel {
  framework: string
  language: string
  level: string
  assessed_at: string | null
}

export interface ProfileFacts {
  home_institution: string
  degree: string
  year: number | null
  major: string
  grade: number | null
  grade_scale: string
  language_tests: LanguageTest[]
  language_levels: LanguageLevel[]
  nationality: string
  term: string
}

export interface PreferenceFactor {
  key: PreferenceKey
  value: string
  evidence: string
  negated: boolean
  confidence: number | null
  confirmed: boolean
}

export interface PreferenceDraft {
  source_texts: string[]
  redacted_texts: string[]
  factors: PreferenceFactor[]
  entities: Array<{ text: string; category: string; offset: number; length: number }>
  unresolved: string[]
}

export interface AdvisorHistoryEntry {
  question: string
  redacted_answer: string | null
  skipped: boolean
  field: AdvisorSlot
  revised_field: AdvisorSlot | null
  next_question: string | null
}

export interface AdvisorResponse {
  phase: AdvisorPhase
  question: string | null
  question_field: AdvisorSlot | null
  pending_prompts: unknown[]
  deferred_prompts: unknown[]
  draft: { facts: ProfileFacts; preference_draft: PreferenceDraft }
  history: AdvisorHistoryEntry[]
  unresolved: string[]
  turn_count: number
  summary_revision: number
  confirmed_at: string | null
  confirmed_facts: ProfileFacts | null
  confirmed_preferences: { factors: PreferenceFactor[] } | null
  research_status: 'not_started' | 'stale' | 'running' | 'complete'
  agent_status: 'available' | 'unavailable'
  service_error: { code: string; message: string } | null
}

export interface AdvisorTurnRequest {
  answer?: string
  skip?: boolean
  revise_field?: AdvisorSlot
}

export interface AdvisorSummaryRequest {
  expected_revision: number
  facts: ProfileFacts
  preferences: { factors: PreferenceFactor[] }
}

export interface RequirementEvidence {
  kind: 'home_pdf' | 'host_web' | 'geo_reference'
  title: string
  excerpt: string
  page?: number | null
  url?: string | null
  observed_at?: string | null
  source_version?: string | null
  source_sha256?: string | null
}

export interface EligibilityRequirement {
  side: 'home' | 'host'
  field: string | null
  operator: string | null
  value: unknown
  evidence: RequirementEvidence
  mandatory: boolean
  source_id?: string | null
  all_of?: EligibilityRequirement[] | null
  any_of?: EligibilityRequirement[] | null
}

export interface DocumentCandidate {
  id: string
  name: string
  document_id: string
  source_page: number | null
  country: string
  program: string
  quota: string
  language_text: string
  notes_text: string
  raw_cells: Record<string, string>
  source_cells: Array<Record<string, unknown>>
  review_issues: string[]
  source_filename: string
  home_reviewed: boolean
  host_verified: boolean
  official_url: string | null
  requirements: EligibilityRequirement[]
}

export interface DocumentUploadResponse {
  document_id: string
  filename: string
  page_count: number
  status: string
  candidates: DocumentCandidate[]
  review_issues: string[]
  home_requirements: EligibilityRequirement[]
  rule_drafting_status: string
  review_revision: number
}

export interface CandidateReviewEntry {
  id: string
  name: string
  source_page: number | null
  country: string
  program: string
  quota: string
  language_text: string
  notes_text: string
  confirmed: boolean
  requirements: EligibilityRequirement[]
}

export interface DocumentReviewRequest {
  candidates: CandidateReviewEntry[]
  home_requirements: EligibilityRequirement[]
}

export const MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024
export const MAX_DOCUMENTS_PER_SESSION = 5
export const MAX_PAGES_PER_SESSION = 50

export const SESSION_STORAGE_KEY = 'exangent.sessionId'

let pendingSessionRequest: Promise<ApiResult<SessionResponse>> | null = null

function browserSessionStorage(): Storage | null {
  if (typeof window === 'undefined') {
    return null
  }
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

/** Reuse the browser-tab session or create and persist one for this tab. */
export function ensureSession(): Promise<ApiResult<SessionResponse>> {
  const storage = browserSessionStorage()
  if (!storage) {
    return Promise.resolve({
      ok: false,
      error: {
        kind: 'storage',
        message: 'Browser session storage is unavailable.',
      },
    })
  }

  const existingId = storage.getItem(SESSION_STORAGE_KEY)
  if (existingId) {
    return Promise.resolve({ ok: true, data: { id: existingId } })
  }
  if (pendingSessionRequest) {
    return pendingSessionRequest
  }

  pendingSessionRequest = requestJson<SessionResponse>('sessions', {
    method: 'POST',
  })
    .then((result) => {
      if (!result.ok) {
        return result
      }
      try {
        storage.setItem(SESSION_STORAGE_KEY, result.data.id)
        return result
      } catch {
        return {
          ok: false as const,
          error: {
            kind: 'storage' as const,
            message: 'Could not save the session in this browser tab.',
          },
        }
      }
    })
    .finally(() => {
      pendingSessionRequest = null
    })

  return pendingSessionRequest
}

/** Remove this tab's stored session so initialization can start a fresh one. */
export function clearStoredSession(): void {
  browserSessionStorage()?.removeItem(SESSION_STORAGE_KEY)
}

function jsonRequest<T>(path: string, method: 'POST' | 'PUT', body: unknown) {
  return requestJson<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function loadAdvisorState(sessionId: string) {
  return jsonRequest<AdvisorResponse>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/turns`,
    'POST',
    {},
  )
}

export function submitAdvisorTurn(sessionId: string, request: AdvisorTurnRequest) {
  return jsonRequest<AdvisorResponse>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/turns`,
    'POST',
    request,
  )
}

export function confirmAdvisorSummary(
  sessionId: string,
  request: AdvisorSummaryRequest,
) {
  return jsonRequest<AdvisorResponse>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/summary`,
    'PUT',
    request,
  )
}

/** Upload one PDF and return the extracted rows that still need human review. */
export function uploadDocument(sessionId: string, file: File) {
  const body = new FormData()
  body.append('file', file)
  return requestJson<DocumentUploadResponse>(
    `sessions/${encodeURIComponent(sessionId)}/documents`,
    { method: 'POST', body },
  )
}

/** Save the edited row set; only entries with confirmed=true become reviewed. */
export function reviewDocument(
  sessionId: string,
  documentId: string,
  request: DocumentReviewRequest,
) {
  return jsonRequest<DocumentUploadResponse>(
    `sessions/${encodeURIComponent(sessionId)}/documents/${encodeURIComponent(documentId)}/review`,
    'PUT',
    request,
  )
}

/** Local API URL for the session-owned source PDF, optionally opened at a page. */
export function documentFileUrl(
  sessionId: string,
  documentId: string,
  page?: number | null,
): string {
  const path = `${API_BASE}/sessions/${encodeURIComponent(sessionId)}/documents/${encodeURIComponent(documentId)}/file`
  return page === undefined || page === null ? path : `${path}#page=${page}`
}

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
