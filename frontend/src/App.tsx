import { useEffect, useState } from 'react'
import { fetchHealth, type HealthResponse } from './api'

type Milestone = {
  id: string
  title: string
  state: 'done' | 'active' | 'queued'
  detail: string
}

const MILESTONES: Milestone[] = [
  {
    id: 'M0',
    title: 'Scaffold and health checks',
    state: 'done',
    detail: 'FastAPI, SQLite initialization, React shell, smoke tests.',
  },
  {
    id: 'M1',
    title: 'Resume ingestion and verified profile',
    state: 'active',
    detail: 'PDF/DOCX extraction, editable facts, approved screening answers.',
  },
  {
    id: 'M2',
    title: 'Job discovery and deduplication',
    state: 'queued',
    detail: 'Provider interface, manual URL import, normalized job schema.',
  },
  {
    id: 'M3',
    title: 'Explainable matching engine',
    state: 'queued',
    detail: 'Hard filters plus local LLM scoring with visible explanations.',
  },
  {
    id: 'M4',
    title: 'Application preparation',
    state: 'queued',
    detail: 'Tailored resume, cover letter, and screening answers from verified facts.',
  },
  {
    id: 'M5',
    title: 'Browser form assistance',
    state: 'queued',
    detail: 'Playwright adapters that stop before submission.',
  },
  {
    id: 'M6',
    title: 'Application tracking',
    state: 'queued',
    detail: 'Status transitions, review queue, history, and follow-ups.',
  },
  {
    id: 'M7',
    title: 'Persistent worker and morning report',
    state: 'queued',
    detail: 'Durable queue, restart recovery, pause/stop, run summaries.',
  },
]

function StatusCard({
  label,
  value,
  detail,
  tone,
}: {
  label: string
  value: string
  detail?: string
  tone: 'ok' | 'warn' | 'neutral'
}) {
  return (
    <article className={`status-card tone-${tone}`}>
      <div className="status-card__label">{label}</div>
      <div className="status-card__value">{value}</div>
      {detail ? <div className="status-card__detail">{detail}</div> : null}
    </article>
  )
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [lastChecked, setLastChecked] = useState<Date | null>(null)

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const payload = await fetchHealth()
        if (!cancelled) {
          setHealth(payload)
          setError(null)
          setLastChecked(new Date())
        }
      } catch (cause) {
        if (!cancelled) {
          setHealth(null)
          setError(cause instanceof Error ? cause.message : String(cause))
          setLastChecked(new Date())
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    void load()
    const timer = window.setInterval(load, 10_000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [])

  const databaseOk = health?.database.ok ?? false
  const llmConfigured = health?.llm.configured ?? false
  const overallOk = Boolean(health && health.status === 'ok' && databaseOk)

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand__mark" aria-hidden="true" />
          <div>
            <div className="brand__name">Local Job Agent</div>
            <div className="brand__sub">Local-first job search workspace</div>
          </div>
        </div>
        <div className="topbar__right">
          <span className="pill pill--local">127.0.0.1 only</span>
          <a className="link" href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">
            API docs
          </a>
        </div>
      </header>

      <main className="content">
        <section className="hero">
          <div>
            <div className={`eyebrow ${overallOk ? 'eyebrow--ok' : 'eyebrow--warn'}`}>
              <span className="dot" />
              {loading ? 'Checking services' : overallOk ? 'System ready' : 'Attention needed'}
            </div>
            <h1>Your job search, running on your machine.</h1>
            <p className="hero__copy">
              Candidate data, job records, generated documents, and application history stay in
              local SQLite. No resumes leave this computer.
            </p>
          </div>
          <div className="hero__meta">
            <div>
              <span>Version</span>
              <strong>{health?.version ?? '—'}</strong>
            </div>
            <div>
              <span>Environment</span>
              <strong>{health?.environment ?? '—'}</strong>
            </div>
            <div>
              <span>Last check</span>
              <strong>{lastChecked ? lastChecked.toLocaleTimeString() : '—'}</strong>
            </div>
          </div>
        </section>

        {error ? (
          <div className="banner banner--error" role="alert">
            <strong>Backend unreachable.</strong> {error}. Start it with{' '}
            <code>.\scripts\dev-backend.ps1</code>.
          </div>
        ) : null}

        {!llmConfigured && health ? (
          <div className="banner banner--warn">
            <strong>No local model configured.</strong> Set <code>LJA_LLM_MODEL</code> in{' '}
            <code>.env</code> before starting Milestone 1 extraction work.
          </div>
        ) : null}

        <section className="grid" aria-label="Service status">
          <StatusCard
            label="Backend"
            value={health ? 'Online' : loading ? 'Checking…' : 'Offline'}
            detail={health ? `v${health.version} · ${health.environment}` : 'http://127.0.0.1:8000'}
            tone={health ? 'ok' : 'warn'}
          />
          <StatusCard
            label="SQLite"
            value={databaseOk ? 'Connected' : health ? 'Degraded' : 'Unknown'}
            detail={health?.database.path ?? 'Waiting for backend'}
            tone={databaseOk ? 'ok' : 'warn'}
          />
          <StatusCard
            label="Local LLM"
            value={llmConfigured ? health?.llm.model ?? 'Configured' : 'Not configured'}
            detail={health?.llm.base_url ?? 'http://127.0.0.1:1234/v1'}
            tone={llmConfigured ? 'ok' : 'neutral'}
          />
          <StatusCard
            label="Data directory"
            value="Local"
            detail={health?.data_dir ?? '—'}
            tone="neutral"
          />
        </section>

        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Next milestone</h2>
              <p>{health?.next_milestone ?? 'M1 — Resume ingestion and verified candidate profile'}</p>
            </div>
            <span className="pill pill--active">In progress</span>
          </div>
          <div className="panel__body two-col">
            <p>
              Milestone 1 adds PDF/DOCX resume upload, deterministic text extraction, structured
              candidate facts, and a profile editor that requires explicit verification before
              anything is used in an application.
            </p>
            <ul className="checks">
              <li>Verified facts stored separately from generated text</li>
              <li>Synthetic resumes and malformed files in tests</li>
              <li>No external model calls for candidate data</li>
            </ul>
          </div>
        </section>

        <section className="panel">
          <div className="panel__head">
            <h2>Roadmap</h2>
            <span className="muted">Milestone 0 complete</span>
          </div>
          <ol className="roadmap">
            {MILESTONES.map((milestone) => (
              <li key={milestone.id} className={`roadmap__item roadmap__item--${milestone.state}`}>
                <div className="roadmap__id">{milestone.id}</div>
                <div className="roadmap__text">
                  <div className="roadmap__title">{milestone.title}</div>
                  <div className="roadmap__detail">{milestone.detail}</div>
                </div>
                <div className="roadmap__state">
                  {milestone.state === 'done'
                    ? 'Done'
                    : milestone.state === 'active'
                      ? 'Next'
                      : 'Queued'}
                </div>
              </li>
            ))}
          </ol>
        </section>

        <footer className="footer">
          <span>Local-only by design. No automatic application submission.</span>
          <span>
            <a className="link" href="/api/v1/health" target="_blank" rel="noreferrer">
              Raw health JSON
            </a>
          </span>
        </footer>
      </main>
    </div>
  )
}
