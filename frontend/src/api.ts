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

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetch('/api/v1/health', {
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) {
    throw new Error(`Health check failed (HTTP ${response.status})`)
  }
  return (await response.json()) as HealthResponse
}
