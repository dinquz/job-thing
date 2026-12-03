export type HealthResponse = {
  status: 'ok' | 'degraded' | string
  service: string
  version: string
  environment: string
  database: {
    ok: boolean
    engine: string
    path: string | null
    error: string | null
  }
  llm: {
    configured: boolean
    base_url: string
    model: string | null
  }
  data_dir: string
  next_milestone: string
}

export type ScreeningAnswer = {
  question: string
  answer: string
  approved: boolean
  hint: string
}

export type ResumeSummary = {
  id: number
  filename: string
  uploaded_at: string | null
  exists: boolean
}

export type ResumeListItem = {
  id: number
  filename: string
  uploaded_at: string | null
  size_bytes: number
  mime_type: string | null
}

export type ProfileFields = {
  first_name: string | null
  last_name: string | null
  full_name: string | null
  email: string | null
  phone: string | null
  address_line1: string | null
  address_line2: string | null
  city: string | null
  state: string | null
  postal_code: string | null
  country: string | null
  linkedin_url: string | null
  github_url: string | null
  portfolio_url: string | null
  current_title: string | null
  current_company: string | null
  years_experience: number | null
  highest_degree: string | null
  field_of_study: string | null
  university: string | null
  graduation_year: number | null
  skills: string | null
  professional_summary: string | null
  cover_letter: string | null
  desired_salary: string | null
  work_preference: string | null
  available_start_date: string | null
  willing_to_relocate: boolean
}

export type ProfileRow = ProfileFields & {
  id: number
  resume_id: number | null
  seeded_from_resume: boolean
  created_at: string | null
  updated_at: string | null
}

export type ProfilePayload = {
  profile: ProfileRow
  screening_answers: Record<string, ScreeningAnswer>
  screening_questions: { key: string; question: string; hint: string }[]
  available_resumes: ResumeListItem[]
  resume: ResumeSummary | null
  missing_for_apply: string[]
}

export type IngestField = {
  field: string
  value: string
  source: string
}

export type IngestConflict = {
  field: string
  existing: string
  extracted: string
}

export type Ingestion = {
  resume: {
    id: number
    filename: string
    size_bytes: number
    content_hash: string | null
    uploaded_at: string | null
  }
  candidate_id: number | null
  status: 'parsed' | 'partial' | 'parse_failed' | string
  fields: IngestField[]
  conflicts: IngestConflict[]
  warnings: string[]
  llm_used: boolean
}

export type UploadResult = ProfilePayload & {
  resume: ProfilePayload['resume']
  ingestion: Ingestion
}

export type Fact = {
  id: number
  fact_type: string
  fact_value: string
  confidence_score: number
  verified: boolean
  source: string
  verified_by_llm: boolean
  created_at: string | null
}

export type JobRecord = {
  id: number
  fingerprint: string
  company: string
  company_slug: string
  title: string
  location: string
  remote: boolean
  workplace_type: string
  department: string
  employment_type: string
  salary: string
  description: string
  required_qualifications: string
  preferred_qualifications: string
  url: string
  apply_url: string
  source: string
  ats: string
  ats_job_id: string
  date_kind: string
  posted_at: string | null
  first_seen_at: string | null
  last_seen_at: string | null
  closed_at: string | null
  is_open: boolean
  raw: Record<string, unknown>
}

export type JobListResponse = {
  jobs: JobRecord[]
  total: number
  limit: number
  offset: number
}

export type ImportIssue = {
  source: string
  target: string
  error_type: string
  message: string
}

export type DiscoveryRun = {
  id: number
  kind: string
  source: string
  status: string
  started_at: string | null
  finished_at: string | null
  fetched: number
  stored_new: number
  stored_updated: number
  duplicates: number
  error_count: number
  message: string
  errors: ImportIssue[]
}

export type JobImportResponse = {
  run: DiscoveryRun
  issues: ImportIssue[]
  jobs: JobRecord[]
}

export type MatchPreferences = {
  min_score: number
  remote_only: boolean
  workplace_types: string[]
  locations: string[]
  employment_types: string[]
  required_keywords: string[]
  excluded_keywords: string[]
  included_companies: string[]
  excluded_companies: string[]
  min_salary: number | null
  max_seniority: string
}

export type MatchReason = {
  code: string
  label: string
  severity: 'reject' | 'downrank' | 'info' | string
  detail: string
}

export type QualificationMatch = {
  qualification: string
  status: string
  evidence: string
}

export type MatchJobSummary = {
  id: number
  title: string
  company: string
  location: string
  remote: boolean
  workplace_type: string
  employment_type: string
  salary: string
  url: string
  source: string
  posted_at: string | null
  is_open: boolean
}

export type JobMatch = {
  job_id: number
  job: MatchJobSummary
  status: 'eligible' | 'below_threshold' | 'ineligible' | 'error' | 'unmatched' | string
  eligibility: string
  recommended: boolean
  score: number | null
  rule_score: number | null
  model_score: number | null
  min_score: number | null
  explanation: string
  reasons: MatchReason[]
  required_qualifications: string[]
  preferred_qualifications: string[]
  confirmed: QualificationMatch[]
  missing_required: QualificationMatch[]
  missing_preferred: QualificationMatch[]
  unknown: QualificationMatch[]
  concerns: string[]
  relevant_experience: string[]
  skill_matches: string[]
  seniority: {
    job_level?: string
    job_level_label?: string
    candidate_level?: string
    candidate_level_label?: string
    years_required?: number | null
    years_experience?: number | null
  }
  model_used: boolean
  model_error: string
  engine_version: string
  created_at: string | null
  updated_at: string | null
}

export type MatchListResponse = {
  matches: JobMatch[]
  total: number
  limit: number
  offset: number
}

export type MatchRunError = {
  job_id: number
  title: string
  company: string
  error: string
}

export type MatchRunResult = {
  matches: JobMatch[]
  errors: MatchRunError[]
  requested: number
  computed: number
  error_count: number
}

export type ScrapeResult = {
  csv_path: string
  total_fetched: number
  matched: number
  skipped_no_date: number
  too_young: number
  too_old: number
  duplicates: number
  already_seen: number
  not_remote: number
  not_us: number
  seniority_excluded: number
  below_match: number
  per_source: Record<string, number>
  errors: string[]
  ran_at: string
  stored_new: number
  stored_updated: number
  run_id: number | null
}

export type JobQuery = {
  q?: string
  company?: string
  location?: string
  employment_type?: string
  source?: string
  remote?: string
  status?: string
  sort?: string
  limit?: number
  offset?: number
}

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') {
      return body.detail
    }
    if (Array.isArray(body.detail)) {
      return body.detail
        .map((item) => {
          if (item && typeof item === 'object' && 'msg' in item) {
            const record = item as { msg?: string; loc?: unknown[] }
            const where = Array.isArray(record.loc) ? record.loc.slice(1).join('.') : ''
            return where ? `${where}: ${record.msg}` : String(record.msg)
          }
          return String(item)
        })
        .join('; ')
    }
    return `HTTP ${response.status}`
  } catch {
    return `HTTP ${response.status}`
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers ?? {}),
    },
  })
  if (!response.ok) {
    throw new ApiError(response.status, await readError(response))
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export function fetchHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/health')
}

export function fetchProfile(): Promise<ProfilePayload> {
  return request<ProfilePayload>('/profile')
}

export function saveProfile(payload: Record<string, unknown>): Promise<ProfilePayload> {
  return request<ProfilePayload>('/profile', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function uploadResume(file: File): Promise<UploadResult> {
  const body = new FormData()
  body.append('file', file)
  return request<UploadResult>('/profile/resume', {
    method: 'POST',
    body,
  })
}

export async function fetchFacts(): Promise<Fact[]> {
  const payload = await request<{ facts: Fact[] }>('/profile/facts')
  return payload.facts
}

export async function createFact(factType: string, factValue: string): Promise<Fact> {
  const payload = await request<{ fact: Fact }>('/profile/facts', {
    method: 'POST',
    body: JSON.stringify({ fact_type: factType, fact_value: factValue }),
  })
  return payload.fact
}

export async function updateFact(
  id: number,
  patch: { fact_type?: string; fact_value?: string; verified?: boolean },
): Promise<Fact> {
  const payload = await request<{ fact: Fact }>(`/profile/facts/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
  return payload.fact
}

export function deleteFact(id: number): Promise<void> {
  return request<void>(`/profile/facts/${id}`, { method: 'DELETE' })
}

function queryString(params: JobQuery): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === '') continue
    search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export function fetchJobs(params: JobQuery = {}): Promise<JobListResponse> {
  return request<JobListResponse>(`/jobs${queryString(params)}`)
}

export async function fetchJob(id: number): Promise<JobRecord> {
  const payload = await request<{ job: JobRecord }>(`/jobs/${id}`)
  return payload.job
}

export function importJobUrl(url: string): Promise<JobImportResponse> {
  return request<JobImportResponse>('/jobs/import/url', {
    method: 'POST',
    body: JSON.stringify({ url }),
  })
}

export function importJobsJson(file: File): Promise<JobImportResponse> {
  const body = new FormData()
  body.append('file', file)
  return request<JobImportResponse>('/jobs/import/json', {
    method: 'POST',
    body,
  })
}

export async function fetchDiscoveryRuns(limit = 10): Promise<DiscoveryRun[]> {
  const payload = await request<{ runs: DiscoveryRun[] }>(
    `/jobs/discovery/runs?limit=${limit}`,
  )
  return payload.runs
}

export function runScrape(payload: Record<string, unknown> = {}): Promise<ScrapeResult> {
  return request<ScrapeResult>('/jobs/scrape', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function fetchMatchPreferences(): Promise<MatchPreferences> {
  const payload = await request<{ preferences: MatchPreferences }>('/matches/preferences')
  return payload.preferences
}

export async function saveMatchPreferences(
  preferences: MatchPreferences,
): Promise<MatchPreferences> {
  const payload = await request<{ preferences: MatchPreferences }>('/matches/preferences', {
    method: 'PUT',
    body: JSON.stringify(preferences),
  })
  return payload.preferences
}

export function fetchMatches(
  params: {
    status?: string
    min_score?: number
    include_unmatched?: boolean
    limit?: number
    offset?: number
  } = {},
): Promise<MatchListResponse> {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === '') continue
    search.set(key, String(value))
  }
  const text = search.toString()
  return request<MatchListResponse>(`/matches${text ? `?${text}` : ''}`)
}

export function runMatches(
  payload: { limit?: number; force?: boolean; use_model?: boolean } = {},
): Promise<MatchRunResult> {
  return request<MatchRunResult>('/matches/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchMatch(jobId: number): Promise<JobMatch> {
  return request<JobMatch>(`/matches/${jobId}`)
}

export function computeMatch(jobId: number, force = false): Promise<JobMatch> {
  return request<JobMatch>(`/matches/${jobId}?force=${force ? 'true' : 'false'}`, {
    method: 'POST',
  })
}
