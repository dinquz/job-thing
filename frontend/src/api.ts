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
