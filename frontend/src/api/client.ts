export const API_BASE = '/api'

export type ApiFailure =
  | { kind: 'network'; message: string }
  | { kind: 'http'; status: number; message: string }
  | { kind: 'invalid_response'; status: number; message: string }
  | { kind: 'storage'; message: string }

export interface SessionResponse {
  id: string
  expires_at?: string
}

export interface SpeechTokenResponse {
  token: string
  region: string
  expires_in: number
}

export type AdvisorPhase = 'intake' | 'review' | 'research' | 'follow_up' | 'ready'

export type AdvisorSlot =
  | 'home_institution'
  | 'degree'
  | 'year'
  | 'departure_year'
  | 'major'
  | 'language_tests'
  | 'language_levels'
  | 'nationality'
  | 'term'
  | 'preferences'

export type AdvisorQuestionField = AdvisorSlot | 'introduction' | 'additional_info'

export type PreferenceKey =
  | 'destination'
  | 'regional_travel'
  | 'budget'
  | 'course_interest'
  | 'lifestyle'
  | 'transport'
  | 'climate'
  | 'other'

export interface LanguageTest {
  exam: string
  score: number | null
  sections: Record<string, number>
  taken_at: string | null
  score_scale?: '0-120' | '1-6' | null
  reported_legacy_total?: number | null
}

export interface LanguageReference {
  status: 'mapped' | 'unknown'
  language: string | null
  level: string | null
  basis: string | null
  source_url: string | null
  source_version: string | null
  estimated: boolean
  reason: string | null
  section_levels: Record<string, string>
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
  departure_year: number | null
  major: string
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
  item_id?: string
  original_text?: string
  subjective?: boolean
}

export interface PendingPreference {
  id: string
  original_text: string
  latest_text: string
  follow_up_count: number
}

export interface PreferenceDraft {
  source_texts: string[]
  redacted_texts: string[]
  factors: PreferenceFactor[]
  entities: Array<{ text: string; category: string; offset: number; length: number }>
  unresolved: string[]
  pending_items?: PendingPreference[]
  active_pending_id?: string | null
}

export interface AdvisorHistoryEntry {
  question: string
  redacted_answer: string | null
  skipped: boolean
  field: AdvisorQuestionField
  revised_field: AdvisorSlot | null
  next_question: string | null
}

export interface AdvisorResponse {
  intake_mode?: 'legacy' | 'structured_preferences'
  phase: AdvisorPhase
  question: string | null
  question_field: AdvisorQuestionField | null
  pending_prompts: unknown[]
  deferred_prompts: unknown[]
  draft: { facts: ProfileFacts; preference_draft: PreferenceDraft }
  language_references?: LanguageReference[]
  history: AdvisorHistoryEntry[]
  unresolved: string[]
  turn_count: number
  can_continue_interview?: boolean
  summary_revision: number
  confirmed_revision?: number | null
  pending_confirmation?: boolean
  retry_available?: boolean
  confirmed_at: string | null
  confirmed_facts: ProfileFacts | null
  confirmed_preferences: { factors: PreferenceFactor[] } | null
  research_status: 'not_started' | 'stale' | 'running' | 'complete'
  agent_status: 'available' | 'unavailable'
  service_error: { code: string; message: string; stage?: string | null; reason?: string | null } | null
}

export interface AdvisorTurnRequest {
  answer?: string
  skip?: boolean
  revise_field?: AdvisorSlot
  revise_preference_key?: PreferenceKey
  revise_preference_id?: string
  retry?: boolean
}

export interface AdvisorSummaryRequest {
  expected_revision: number
  expected_turn_count: number
  facts: ProfileFacts
  preferences: { factors: PreferenceFactor[] }
}

export interface AdvisorFactsPatchRequest {
  expected_revision: number
  expected_turn_count: number
  changes: Partial<Pick<ProfileFacts,
    'major' | 'degree' | 'departure_year' |
    'language_tests' | 'language_levels' | 'nationality' | 'home_institution' | 'year' | 'term'
  >>
}

export interface AdvisorVersionRequest {
  expected_revision: number
  expected_turn_count: number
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
  home_rule_classification?: 'eligibility' | 'administrative' | 'unresolved'
  home_rule_classification_confirmed?: boolean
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
  material_url: string | null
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
  document_type?: 'home_rules' | 'school_catalog' | 'school_material' | 'other'
  classification_reason?: string
  table_roles?: Array<'school_catalog' | 'non_catalog' | 'uncertain'>
  candidate_count?: number
  home_notice_state?: 'missing' | 'uploaded_insufficient' | 'review_ready'
  school_links?: Array<{ school_id: string; first_page: number; last_page: number }>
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

export interface ReviewedCandidateSummary {
  id: string
  document_id: string
  name: string
  country: string
  program: string
}

export type ResearchStartResponse =
  | { status: 'queued'; job_id: string }
  | { status: 'narrowing_required'; limit: number; question: string }

export interface ResearchSource {
  page_id?: string
  canonical_url: string
  title: string
  fetched_at: string
  approval_status: 'pending' | 'approved' | 'rejected'
  freshness: 'fresh' | 'expired' | 'unknown'
  topic_class?: string
  readable?: boolean
}

export interface ResearchOutcome {
  candidate_id: string
  status: 'ready' | 'awaiting_approval' | 'failed' | 'stale'
  research_steps?: Array<'cache_hit' | 'refetch' | 'search' | 'official_url_read'>
  sources: ResearchSource[]
  errors: Array<{ code: string; message: string }>
}

export interface ResearchMissingField {
  field: AdvisorSlot
  candidate_id?: string | null
  question: string
  reason: string
  requirement?: EligibilityRequirement | null
}

export interface ResearchApprovalRequest {
  candidate_id: string
  canonical_url: string
  title: string
}

export interface ResearchJob {
  job_id: string
  status: 'queued' | 'running' | 'awaiting_approval' | 'complete' | 'refresh_required' | 'failed' | 'stale'
  phase: AdvisorPhase
  progress: number
  total: number
  message: string
  source_coverage: {
    ready: number
    awaiting_approval: number
    failed: number
    stale: number
  }
  outcomes: ResearchOutcome[]
  missing_fields: ResearchMissingField[]
  approval_requests: ResearchApprovalRequest[]
}

export interface EvidenceCitation {
  source_id?: string | null
  source_type?: string
  kind: 'home_pdf' | 'host_web' | 'geo_reference' | 'school_information'
  title: string
  excerpt: string
  excerpt_zh_hant?: string | null
  page?: number | null
  url?: string | null
  document_id?: string | null
  program_id?: string | null
  candidate_id?: string | null
  candidate_ids?: string[] | null
  retrieved_at?: string | null
  version_at?: string | null
  approximation_label?: string | null
  interpretation_scope?: string | null
  source_archive_url?: string | null
  dataset_name?: string | null
  dataset_version?: string | null
  observed_at?: string | null
  document_year?: string | null
}

export interface RecommendationSource extends EvidenceCitation {
  fetched_at?: string | null
  source_version?: string | null
  source_sha256?: string | null
}

export interface RecommendationMissingField {
  field: AdvisorSlot
  candidate_id?: string | null
  question: string
  reason: string
  citations: EvidenceCitation[]
}

export interface RecommendationCheck {
  requirement: EligibilityRequirement
  status: 'met' | 'unmet' | 'unknown'
  reason: string
  reference_url?: string | null
  reference_version?: string | null
  reference_estimated?: boolean
  subchecks: RecommendationCheck[]
}

export interface RecommendationNeededEvidence {
  side: 'home' | 'host'
  source_id: string
  status: 'not_covered' | 'not_reviewed' | 'missing' | 'unapproved' | 'stale' | 'version_changed' | 'unreadable'
  message: string
  page_id?: string | null
  url?: string | null
  topic_class?: string | null
  fetched_at?: string | null
}

export interface PreferenceMatch {
  preference_id?: string
  key: string
  value: string
  status: 'matched' | 'not_matched' | 'unknown' | 'not_scored'
  explanation: string
  citations: EvidenceCitation[]
  contribution?: number | null
  metric?: string | null
  raw_value?: number | null
  unit?: string | null
  comparison_group_size?: number | null
  comparison_basis?: string | null
  estimate_basis?: 'source_grounded' | 'mixed' | 'general_knowledge' | 'unknown' | null
  estimate_value?: string | null
  estimate_uncertainty?: string | null
  estimate_range?: { lower: number; upper: number; unit: string; period?: string | null;
    includes_housing?: boolean | null; approx_twd_lower?: number | null; approx_twd_upper?: number | null;
    conversion_note?: string | null } | null
}

export interface SchoolListFit {
  status: 'met' | 'unmet' | 'unknown'
  source_title: string
  source_page: number | null
  checks: Array<{ field: 'major' | 'degree' | 'language' | 'notes'; status: 'met' | 'unmet' | 'unknown'; reason: string }>
  warnings: string[]
}

export interface PreferenceResearchTopic {
  intent: { preference_id: string; text: string; topic: string; scope: string; metric: string; direction: string }
  status: 'usable' | 'partial' | 'missing' | 'conflict' | 'unavailable'
  reason: string
  evidence: Array<{ excerpt: string; excerpt_zh_hant?: string | null; source_id: string; source_title: string; source_url: string | null;
    observed_at: string | null; document_year: string | null; numeric_value: number | null; unit: string | null }>
}

export interface RecommendationCandidate {
  candidate_id: string
  school: string
  program: string
  country: string
  status: 'eligible' | 'unknown' | 'ineligible'
  rank: number | null
  score: number | null
  checks: RecommendationCheck[]
  missing_fields: RecommendationMissingField[]
  reasons: string[]
  sources: RecommendationSource[]
  needed_evidence: RecommendationNeededEvidence[]
  preference_matches: PreferenceMatch[]
}

export interface RecommendationResponse {
  eligible: RecommendationCandidate[]
  unknown: RecommendationCandidate[]
  ineligible: RecommendationCandidate[]
  evaluated_at: string
  summary_revision: number
  partial: boolean
  warnings: Array<{ code: string; message: string; candidate_ids: string[] }>
}

export interface ExplorationPreference {
  id: string
  key: string
  value: string
  default_weight: number
}

export interface ExplorationProgram {
  candidate: Pick<DocumentCandidate, 'id' | 'name' | 'country' | 'program' | 'source_page' | 'source_filename'>
  home_status: 'met' | 'unmet' | 'unknown'
  school_list_fit?: SchoolListFit | null
  score: number | null
  coverage: number | null
  preference_matches: PreferenceMatch[]
  home_checks: RecommendationCheck[]
  home_issues: string[]
  supplemental_prompts: string[]
  administrative_todos: Array<{ requirement: EligibilityRequirement; status: 'pending'; citation: EvidenceCitation }>
}

export interface ExplorationSchoolFact {
  id: string
  school_id: string
  field: string
  value: string
  excerpt: string
  excerpt_zh_hant?: string | null
  source_id: string
  source_type: 'school_material' | 'general_web' | 'city_web'
  source_title: string
  source_url: string | null
  source_page: number | null
  content_hash: string
  observed_at: string | null
  document_year: string | null
  valid_period: string | null
  status: 'usable' | 'stale' | 'conflict'
}

export interface ExplorationHostStatus {
  status: 'not_checked' | 'restriction_mismatch' | 'verified' | 'unknown' | 'error' | string
  label: string
  reasons: Array<{ reason?: string; field?: string | null; value?: unknown; source?: Record<string, unknown> } | string>
  sources: Array<{ title?: string; url?: string; observed_at?: string | null }>
}

export interface SchoolCostSummary {
  monthly_budget: {
    status: 'comparable' | 'reference'; lower: string; upper: string; currency: string
    source_id: string; document_year: string | null; reason: string
  } | null
  partial_prices: Array<{ fact_id: string; amount: string; currency: string; item: string; period: string | null; source_id: string }>
  city_index: {
    city: string; country: string; metric: string; value: number; baseline: string; includes_rent: boolean
    period: string; source_url: string; provider: string; observed_at: string; licence_status: string
  } | null
  comparison_reason: string
}

export interface CityMonthlyTotal {
  city: string | null
  origin: 'source' | 'ai_estimate' | 'unavailable'
  lower: string | null
  upper: string | null
  currency: string | null
  source_id: string | null
  source_title: string | null
  source_url: string | null
  source_excerpt: string | null
  source_excerpt_zh_hant: string | null
  document_year: string | null
  note: string
}

export interface RankedExplorationSchool {
  school_id: string
  school_key: string
  school_name: string
  country: string
  city?: string | null
  monthly_living_total?: CityMonthlyTotal | null
  monthly_cost?: {
    lower: string
    upper: string
    currency: string
    source_scope: 'school' | 'city_reference'
    citations: Array<{ title: string; url?: string | null; document_year?: string | null; observed_at?: string | null }>
  } | null
  cost_evidence?: { status: 'comparable' | 'partial' | 'missing'; reason: string; partial_facts: ExplorationSchoolFact[] }
  school_cost?: SchoolCostSummary
  rank: number | null
  rank_note?: string | null
  home_status: 'met' | 'unmet' | 'unknown'
  school_list_fit?: SchoolListFit | null
  score: number | null
  coverage: number | null
  best_program_id: string | null
  preference_matches: PreferenceMatch[]
  preference_topics?: PreferenceResearchTopic[]
  personalized_explanation?: { status: 'ready' | 'insufficient' | 'unavailable';
    sentences: Array<{ text: string; citation_ids: string[] }> } | null
  mismatch_reasons: string[]
  unknown_reasons: string[]
  supplemental_prompts: string[]
  administrative_todos: Array<{ requirement: EligibilityRequirement; status: 'pending'; citation: EvidenceCitation }>
  programs: ExplorationProgram[]
  facts: ExplorationSchoolFact[]
  source_gaps: string[]
  source_warnings: string[]
  host_status: ExplorationHostStatus
  summary_status?: 'pending' | 'summarizing' | 'ready' | 'insufficient' | 'failed'
  summary?: {
    status: 'ready' | 'insufficient' | 'failed'
    fingerprint: string
    sentences: Array<{ text: string; fact_ids: string[] }>
    missing_fields: string[]
  } | null
}

export interface ExplorationRankingResponse {
  ranking_mode: 'preference_exploration' | 'home_screened'
  selection?: SchoolSelectionResponse | null
  snapshot_id: string
  revision: number
  job_id: string
  status: 'queued' | 'running' | 'complete' | 'partial' | 'failed' | 'stale'
  provisional: boolean
  home_rules_missing?: boolean
  selection_version: string
  score_enabled: boolean
  estimated?: boolean
  weights: Record<string, number>
  preferences: ExplorationPreference[]
  top10: RankedExplorationSchool[]
  all: RankedExplorationSchool[]
  unknown: RankedExplorationSchool[]
  ineligible: RankedExplorationSchool[]
}

export interface ExplorationStartResponse {
  job_id: string
  status: 'queued' | 'running' | 'complete' | 'partial' | 'failed' | 'stale'
  total_schools: number
  processed_schools: number
  batch_size: number
  snapshot_id: string | null
  reused: boolean
}

export interface ExplorationJobResponse {
  job_id: string
  status: 'queued' | 'running' | 'complete' | 'partial' | 'failed' | 'stale'
  phase: string
  plan_status?: 'pending' | 'complete' | 'skipped' | 'unavailable'
  estimate_status?: 'pending' | 'complete' | 'partial' | 'failed' | 'skipped'
  research_intents?: Array<{ preference_id: string; text: string; topic: string }>
  processed_schools: number
  total_schools: number
  batch_size: number
  batch_history: unknown[]
  saved_public_sources?: number
  new_public_sources?: number
  ranking_revision?: number
  lease_until?: string | null
  attempt?: number
  attempt_history?: Array<{ attempt: number; status: string; finished_at: string | null }>
  outcomes: Array<{ school_id: string; school_name: string; country: string; status: string; research_status?: 'pending' | 'searching' | 'researched' | 'no_verified_facts' | 'research_failed' | 'skipped'; summary_status?: 'pending' | 'summarizing' | 'ready' | 'insufficient' | 'failed'; fact_count?: number; public_source_count?: number; new_public_source_count?: number; activity?: ExplorationActivity[]; current_activity?: ExplorationActivity | null }>
  gaps: Array<string | { school_id?: string; candidate_id?: string; detail: string }>
  created_at: string
  updated_at: string
}

export interface ExplorationActivity {
  stage: string
  status: 'running' | 'complete' | 'partial' | 'missing' | 'skipped' | 'failed'
  detail: string
  created_at: string
  updated_at: string
}

export interface ExplorationWeightRequest {
  snapshot_id: string
  expected_revision: number
  weights: Record<string, number>
}

export interface SchoolDetailProgram {
  candidate_id: string
  program: string
  quota: string
  language: string
  notes: string
  home_status: 'met' | 'unmet' | 'unknown'
  home_issues?: string[]
  home_checks: RecommendationCheck[]
  supplemental_prompts: Array<{ question?: string; reason?: string }>
  administrative_todos: Array<{ requirement: EligibilityRequirement; status: 'pending'; citation: EvidenceCitation }>
  source: { source_type: string; title: string; page: number | null; document_id: string | null; content_hash: string | null }
}

export interface SchoolDetailCostEstimate {
  status: 'known' | 'unknown'
  original_amount: number | string | null
  currency: string | null
  period: string | null
  approximate_twd: number | string | null
  is_approximate: boolean
  as_of: string
  rates_used: Array<{ source: 'ecb' | 'bank_of_taiwan'; currency: string; observed_at: string; source_url: string; rate: number | string }>
  unknown_reason: string | null
}

export interface SchoolDetailCostFact extends ExplorationSchoolFact {
  estimate: SchoolDetailCostEstimate | null
  monthly_range?: { lower: string; upper: string; currency: string; lower_twd: string | null; upper_twd: string | null; source_scope: 'school' | 'city_reference' } | null
  unknown_reason: string | null
}

export interface SchoolDetailResearchProgress {
  job_id?: string | null
  school_id?: string | null
  status: 'not_started' | 'queued' | 'running' | 'complete' | 'partial' | 'stale' | 'failed' | string
  phase?: string
  topic_status?: string
  processed_schools: number
  total_schools: number
  gaps: Array<string | Record<string, unknown>>
  reused?: boolean
  updated_at?: string | null
  activity?: SchoolResearchActivity[]
  current_activity?: SchoolResearchActivity | null
  topic_outcomes?: Record<string, { field: string; status: string; accepted_source_ids: string[]; usable_fact_ids: string[]; gap_reason?: string | null; updated_at: string }>
}

export interface SchoolResearchActivity {
  stage: string
  status: string
  detail: string
  created_at: string
  updated_at: string
}

export interface SchoolComparisonTopic {
  status: 'available' | 'reference' | 'missing'
  summary: string | null
  reason: string | null
  source_ids: string[]
  document_year?: string | null
  observed_at?: string | null
  monthly_living_total?: CityMonthlyTotal | null
  source_quotes?: Array<{ excerpt: string; excerpt_zh_hant?: string | null; title: string; url: string | null; relation: 'exact' | 'same_topic' }>
  monthly_budget?: SchoolCostSummary['monthly_budget']
  partial_prices?: SchoolCostSummary['partial_prices']
  city_index?: SchoolCostSummary['city_index']
}

export interface SchoolComparisonResponse {
  selection_version: string | null
  schools: Array<{
    school_id: string; school_name: string; country: string; city: string | null
    data_version: string; home_status: string; host_status: string
    source_index: Record<string, number>
    topics: Record<string, SchoolComparisonTopic>
    research_progress: SchoolDetailResearchProgress
  }>
}

export interface SchoolDetailResponse {
  school_id: string
  school_name: string
  country: string
  region: string | null
  city?: string | null
  monthly_living_total?: CityMonthlyTotal | null
  detail_summary?: {
    status: 'ready' | 'insufficient' | 'failed'
    fingerprint: string
    sections: Record<string, { text: string; fact_ids: string[] }>
    missing_fields: string[]
    failure_reason?: 'azure_unavailable' | 'generation_failed' | 'validation_failed' | 'no_summary' | null
    issues?: Record<string, 'not_generated' | 'validation_failed'>
  } | null
  programs: SchoolDetailProgram[]
  facts: ExplorationSchoolFact[]
  overview: ExplorationSchoolFact[]
  courses: ExplorationSchoolFact[]
  housing: ExplorationSchoolFact[]
  living_cost: SchoolDetailCostFact[]
  school_cost?: SchoolCostSummary
  transport: ExplorationSchoolFact[]
  student_life: ExplorationSchoolFact[]
  other_facts: Record<string, ExplorationSchoolFact[]>
  linked_materials?: Array<{ source_id: string; title: string; document_id: string; page_number: number; excerpt: string }>
  sources: Array<Record<string, unknown> & { title?: string; url?: string | null; page_number?: number | null; document_year?: string | null; observed_at?: string | null; source_type?: string; excerpt?: string }>
  gaps: string[]
  warnings: string[]
  research_progress: SchoolDetailResearchProgress
  host_status: ExplorationHostStatus
}

export interface SchoolDetailResearchStartResponse extends SchoolDetailResearchProgress {
  job_id: string
  school_id: string
  status: 'queued' | 'running' | 'complete' | 'partial' | 'stale' | 'failed'
}

export interface QuestionRequest {
  question: string
  candidate_id?: string
}

export interface QuestionCitation extends EvidenceCitation {
  label: number
  evidence_id: string
  source_id?: string | null
}

export interface QuestionResponse {
  answer: string
  citations: QuestionCitation[]
  insufficient_evidence: boolean
}

export interface SchoolSelectionResponse {
  selection_version: string | null
  revision: number
  school_ids: string[]
  schools?: Array<{ school_id: string; school_name: string }>
  researched_school_ids: string[]
  remaining_slots: number
}

export interface SchoolConversationMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  created_at: string
  citations?: QuestionCitation[]
  insufficient_evidence?: boolean
}

export interface SchoolConversationResponse {
  school_id: string
  data_version: string
  messages: SchoolConversationMessage[]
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

/** Delete every private record owned by this browser-tab session. */
export function deleteSession(sessionId: string) {
  return requestJson<void>(`sessions/${encodeURIComponent(sessionId)}`, {
    method: 'DELETE',
  })
}

/** Obtain a short-lived Azure Speech token without exposing the resource key. */
export function getSpeechToken(sessionId: string, signal?: AbortSignal): Promise<ApiResult<SpeechTokenResponse>> {
  return requestJson<SpeechTokenResponse>(`sessions/${encodeURIComponent(sessionId)}/speech/token`, {
    method: 'POST',
    signal,
  })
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

export function continueAdvisorInterview(sessionId: string) {
  return jsonRequest<AdvisorResponse>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/continue`,
    'POST',
    {},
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

export function patchAdvisorFacts(sessionId: string, request: AdvisorFactsPatchRequest) {
  return requestJson<AdvisorResponse>(`sessions/${encodeURIComponent(sessionId)}/advisor/facts`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request),
  })
}

export function previewLanguageTest(sessionId: string, test: LanguageTest) {
  return jsonRequest<LanguageReference>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/language-preview`, 'POST', test,
  )
}

export function removeAdvisorPreference(sessionId: string, key: PreferenceKey, request: AdvisorVersionRequest) {
  return requestJson<AdvisorResponse>(`sessions/${encodeURIComponent(sessionId)}/advisor/preferences/${encodeURIComponent(key)}`, {
    method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request),
  })
}

export function changeAdvisorPreferenceItem(
  sessionId: string, itemId: string, action: 'remove_factor' | 'remove_pending' | 'accept_pending' | 'focus_pending',
  request: AdvisorVersionRequest,
) {
  const path = `sessions/${encodeURIComponent(sessionId)}/advisor/preferences/${
    action === 'remove_factor' ? 'items' : 'pending'}/${encodeURIComponent(itemId)}${
    action === 'accept_pending' ? '/accept' : action === 'focus_pending' ? '/clarify' : ''}`
  return requestJson<AdvisorResponse>(path, {
    method: action.startsWith('remove') ? 'DELETE' : 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request),
  })
}

export function abandonAdvisorTurn(sessionId: string, request: AdvisorVersionRequest) {
  return jsonRequest<AdvisorResponse>(`sessions/${encodeURIComponent(sessionId)}/advisor/turns/abandon`, 'POST', request)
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

/** Restore session-owned uploads and reviewed rows when the browser reloads. */
export function listDocuments(sessionId: string) {
  return requestJson<DocumentUploadResponse[]>(
    `sessions/${encodeURIComponent(sessionId)}/documents`,
  )
}

export function classifyDocument(sessionId: string, documentId: string, documentType: NonNullable<DocumentUploadResponse['document_type']>, expectedReviewRevision: number) {
  return jsonRequest<DocumentUploadResponse>(
    `sessions/${encodeURIComponent(sessionId)}/documents/${encodeURIComponent(documentId)}/classification`,
    'PUT', { document_type: documentType, expected_review_revision: expectedReviewRevision },
  )
}

export function reprocessDocument(sessionId: string, documentId: string, expectedReviewRevision: number) {
  return jsonRequest<{ review_revision: number; candidate_count: number; preserved_selection_count: number; pending_review_count: number }>(
    `sessions/${encodeURIComponent(sessionId)}/documents/${encodeURIComponent(documentId)}/reprocess`,
    'POST', { expected_review_revision: expectedReviewRevision },
  )
}

export function linkSchoolMaterial(sessionId: string, documentId: string, schoolId: string, lastPage: number, expectedReviewRevision: number) {
  return jsonRequest<{ review_revision: number }>(
    `sessions/${encodeURIComponent(sessionId)}/documents/${encodeURIComponent(documentId)}/school-links`,
    'PUT', { expected_review_revision: expectedReviewRevision, links: [{ school_id: schoolId, first_page: 1, last_page: lastPage }] },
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

export function startResearch(sessionId: string, candidateIds: string[]) {
  return jsonRequest<ResearchStartResponse>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/research`,
    'POST',
    { candidate_ids: candidateIds },
  )
}

export function getResearchJob(sessionId: string, jobId: string) {
  return requestJson<ResearchJob>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/research/${encodeURIComponent(jobId)}`,
  )
}

export function decideCandidateSource(
  sessionId: string,
  candidateId: string,
  canonicalUrl: string,
  decision: 'approve' | 'reject',
) {
  return jsonRequest<{ status: string }>(
    `sessions/${encodeURIComponent(sessionId)}/advisor/sources/${encodeURIComponent(candidateId)}`,
    'PUT',
    { canonical_url: canonicalUrl, decision },
  )
}

export function getRecommendations(sessionId: string) {
  return jsonRequest<RecommendationResponse>(
    `sessions/${encodeURIComponent(sessionId)}/recommendations`,
    'POST',
    {},
  )
}

/** Start session-scoped discovery from the saved Step 2 school list. */
export function startExploration(sessionId: string) {
  return requestJson<ExplorationStartResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration`,
    { method: 'POST' },
  )
}

export function getExplorationJob(sessionId: string, jobId: string) {
  return requestJson<ExplorationJobResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/${encodeURIComponent(jobId)}`,
  )
}

export function retryExploration(sessionId: string, jobId: string) {
  return requestJson<ExplorationStartResponse & { attempt: number }>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/${encodeURIComponent(jobId)}/retry`,
    { method: 'POST' },
  )
}

export function getExplorationRanking(sessionId: string) {
  return requestJson<ExplorationRankingResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/ranking`,
  )
}

export function updateExplorationWeights(sessionId: string, request: ExplorationWeightRequest) {
  return jsonRequest<ExplorationRankingResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/weights`,
    'PUT',
    request,
  )
}

export function getSchoolDetail(sessionId: string, schoolId: string) {
  return requestJson<SchoolDetailResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/schools/${encodeURIComponent(schoolId)}`,
  )
}

export function getSchoolComparison(sessionId: string) {
  return requestJson<SchoolComparisonResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/comparison`,
  )
}

export function getSchoolSelection(sessionId: string) {
  return requestJson<SchoolSelectionResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/selection`,
  )
}

export function saveSchoolSelection(sessionId: string, selectionVersion: string, expectedRevision: number, schoolIds: string[]) {
  return jsonRequest<SchoolSelectionResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/selection`, 'PUT',
    { selection_version: selectionVersion, expected_revision: expectedRevision, school_ids: schoolIds },
  )
}

export function startSchoolResearchBatch(sessionId: string, selectionVersion: string) {
  return jsonRequest<{ selection: SchoolSelectionResponse; jobs: SchoolDetailResearchStartResponse[]; max_concurrency: number }>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/research-batch`, 'POST',
    { selection_version: selectionVersion },
  )
}

export function getSchoolConversation(sessionId: string, schoolId: string) {
  return requestJson<SchoolConversationResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/schools/${encodeURIComponent(schoolId)}/messages`,
  )
}

export function sendSchoolConversationMessage(sessionId: string, schoolId: string, question: string) {
  return jsonRequest<SchoolConversationResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/schools/${encodeURIComponent(schoolId)}/messages`,
    'POST', { question },
  )
}

export function startSchoolDetailResearch(sessionId: string, schoolId: string) {
  return jsonRequest<SchoolDetailResearchStartResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/schools/${encodeURIComponent(schoolId)}/research`,
    'POST',
    {},
  )
}

export function askSchoolQuestion(sessionId: string, schoolId: string, question: string) {
  return jsonRequest<QuestionResponse>(
    `sessions/${encodeURIComponent(sessionId)}/exploration/schools/${encodeURIComponent(schoolId)}/questions`,
    'POST',
    { question },
  )
}

export function askQuestion(sessionId: string, request: QuestionRequest) {
  return jsonRequest<QuestionResponse>(
    `sessions/${encodeURIComponent(sessionId)}/questions`,
    'POST',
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
        message: 'Could not reach the local Exchangent API.',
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
