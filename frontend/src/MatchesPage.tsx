import { useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  computeMatch,
  fetchMatchPreferences,
  fetchMatches,
  runMatches,
  saveMatchPreferences,
  type JobMatch,
  type MatchPreferences,
  type MatchReason,
  type MatchRunResult,
  type QualificationMatch,
} from './api'

type PrefsForm = {
  min_score: string
  remote_only: boolean
  workplace_types: string
  locations: string
  employment_types: string
  required_keywords: string
  excluded_keywords: string
  included_companies: string
  excluded_companies: string
  min_salary: string
  max_seniority: string
}

const SENIORITY_OPTIONS = [
  { value: '', label: 'No ceiling' },
  { value: 'intern', label: 'Intern' },
  { value: 'junior', label: 'Junior' },
  { value: 'mid', label: 'Mid-level' },
  { value: 'senior', label: 'Senior' },
  { value: 'staff', label: 'Staff' },
  { value: 'principal', label: 'Principal' },
  { value: 'manager', label: 'Manager' },
  { value: 'director', label: 'Director' },
  { value: 'executive', label: 'Executive' },
]

function splitList(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)
}

function toForm(prefs: MatchPreferences): PrefsForm {
  return {
    min_score: String(prefs.min_score),
    remote_only: prefs.remote_only,
    workplace_types: prefs.workplace_types.join(', '),
    locations: prefs.locations.join(', '),
    employment_types: prefs.employment_types.join(', '),
    required_keywords: prefs.required_keywords.join(', '),
    excluded_keywords: prefs.excluded_keywords.join(', '),
    included_companies: prefs.included_companies.join(', '),
    excluded_companies: prefs.excluded_companies.join(', '),
    min_salary: prefs.min_salary === null ? '' : String(prefs.min_salary),
    max_seniority: prefs.max_seniority,
  }
}

function fromForm(form: PrefsForm): MatchPreferences {
  const minScore = Number.parseInt(form.min_score, 10)
  const minSalary = Number.parseInt(form.min_salary, 10)
  return {
    min_score: Number.isFinite(minScore) ? minScore : 60,
    remote_only: form.remote_only,
    workplace_types: splitList(form.workplace_types),
    locations: splitList(form.locations),
    employment_types: splitList(form.employment_types),
    required_keywords: splitList(form.required_keywords),
    excluded_keywords: splitList(form.excluded_keywords),
    included_companies: splitList(form.included_companies),
    excluded_companies: splitList(form.excluded_companies),
    min_salary: Number.isFinite(minSalary) ? minSalary : null,
    max_seniority: form.max_seniority,
  }
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return String(error)
}

function statusLabel(status: string): string {
  switch (status) {
    case 'eligible':
      return 'eligible'
    case 'below_threshold':
      return 'below threshold'
    case 'ineligible':
      return 'ineligible'
    case 'error':
      return 'model error'
    case 'unmatched':
      return 'not matched'
    default:
      return status
  }
}

function statusTone(status: string): string {
  if (status === 'eligible') return 'badge--ok'
  if (status === 'below_threshold') return 'badge--warn'
  if (status === 'ineligible' || status === 'error') return 'badge--error'
  return ''
}

function scoreTone(match: JobMatch): string {
  if (match.status === 'ineligible' || match.status === 'error') return 'match-score--bad'
  if (match.status === 'below_threshold') return 'match-score--warn'
  if (match.recommended) return 'match-score--good'
  return ''
}

function QualificationList({
  title,
  items,
  tone,
}: {
  title: string
  items: QualificationMatch[]
  tone: 'confirmed' | 'unknown' | 'concern'
}) {
  if (items.length === 0) return null
  return (
    <div className={`match-group match-group--${tone}`}>
      <h4>{title}</h4>
      <ul>
        {items.map((item, index) => (
          <li key={`${item.qualification}-${index}`}>
            <strong>{item.qualification}</strong>
            {item.evidence ? <span className="muted"> — {item.evidence}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

function ReasonList({
  title,
  reasons,
  tone,
}: {
  title: string
  reasons: MatchReason[]
  tone: 'reject' | 'downrank' | 'info'
}) {
  if (reasons.length === 0) return null
  return (
    <div className={`match-group match-group--${tone === 'reject' ? 'concern' : tone === 'downrank' ? 'unknown' : 'info'}`}>
      <h4>{title}</h4>
      <ul>
        {reasons.map((reason, index) => (
          <li key={`${reason.code}-${index}`}>
            <strong>{reason.label}</strong>
            {reason.detail ? <span className="muted"> — {reason.detail}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  )
}

function MatchCard({
  match,
  active,
  onSelect,
}: {
  match: JobMatch
  active: boolean
  onSelect: (match: JobMatch) => void
}) {
  return (
    <button
      type="button"
      className={`job-card match-card ${active ? 'job-card--active' : ''}`}
      onClick={() => onSelect(match)}
    >
      <div className="job-card__top">
        <div>
          <div className="job-card__title">{match.job.title}</div>
          <div className="job-card__company">{match.job.company}</div>
        </div>
        <span className={`match-score ${scoreTone(match)}`}>
          {match.score === null ? '—' : match.score}
        </span>
      </div>
      <div className="job-card__meta">
        <span className={`badge ${statusTone(match.status)}`}>{statusLabel(match.status)}</span>
        {match.recommended ? <span className="badge badge--ok">recommended</span> : null}
        {match.job.remote ? <span className="badge badge--ok">remote</span> : null}
        {match.job.employment_type ? <span className="badge">{match.job.employment_type}</span> : null}
        {match.job.location ? <span>{match.job.location}</span> : <span className="muted">Location unknown</span>}
      </div>
      <div className="job-card__foot">
        <span className="match-card__explanation">{match.explanation}</span>
      </div>
    </button>
  )
}

function MatchDetail({
  match,
  onRecompute,
  busy,
}: {
  match: JobMatch
  onRecompute: () => void
  busy: boolean
}) {
  const rejects = match.reasons.filter((reason) => reason.severity === 'reject')
  const downranks = match.reasons.filter((reason) => reason.severity === 'downrank')
  const infos = match.reasons.filter((reason) => reason.severity === 'info')

  return (
    <article className="job-detail match-detail">
      <div className="job-detail__head">
        <div>
          <h2>{match.job.title}</h2>
          <div className="job-detail__company">{match.job.company}</div>
        </div>
        <div className="match-detail__actions">
          {match.job.url ? (
            <a className="btn btn--small" href={match.job.url} target="_blank" rel="noreferrer">
              Open posting
            </a>
          ) : null}
          <button type="button" className="btn btn--ghost btn--small" onClick={onRecompute} disabled={busy}>
            {busy ? 'Working…' : match.status === 'unmatched' ? 'Compute match' : 'Recompute'}
          </button>
        </div>
      </div>

      <div className="match-detail__scorebar">
        <span className={`match-score match-score--large ${scoreTone(match)}`}>
          {match.score === null ? '—' : match.score}
        </span>
        <div>
          <span className={`badge ${statusTone(match.status)}`}>{statusLabel(match.status)}</span>
          {match.recommended ? <span className="badge badge--ok">recommended</span> : null}
          <div className="muted match-detail__scores">
            Rule {match.rule_score ?? '—'} · Model {match.model_score ?? '—'} · Threshold{' '}
            {match.min_score ?? '—'}
            {match.model_used ? ' · local model used' : ' · rules only'}
          </div>
        </div>
      </div>

      {match.model_error ? (
        <div className="banner banner--error">
          <strong>Model error:</strong> {match.model_error}
        </div>
      ) : null}

      <p className="match-detail__explanation">{match.explanation}</p>

      <section className="job-detail__section">
        <h3>Why this decision</h3>
        <div className="match-groups">
          <ReasonList title="Hard rejections" reasons={rejects} tone="reject" />
          <ReasonList title="Downrank reasons" reasons={downranks} tone="downrank" />
          <ReasonList title="Notes" reasons={infos} tone="info" />
          {rejects.length + downranks.length + infos.length === 0 ? (
            <p className="muted">No eligibility or ranking issues were found.</p>
          ) : null}
        </div>
      </section>

      <section className="job-detail__section">
        <h3>Qualification evidence</h3>
        <div className="match-groups">
          <QualificationList title="Confirmed" items={match.confirmed} tone="confirmed" />
          <QualificationList title="Missing required" items={match.missing_required} tone="concern" />
          <QualificationList title="Unknown" items={match.unknown} tone="unknown" />
          <QualificationList title="Preferred not found" items={match.missing_preferred} tone="unknown" />
          {match.confirmed.length +
            match.missing_required.length +
            match.unknown.length +
            match.missing_preferred.length ===
          0 ? (
            <p className="muted">
              The source did not state required or preferred qualifications clearly enough to evaluate.
            </p>
          ) : null}
        </div>
      </section>

      {match.concerns.length > 0 ? (
        <section className="job-detail__section">
          <h3>Concerns</h3>
          <ul className="notes">
            {match.concerns.map((concern, index) => (
              <li key={`${concern}-${index}`}>{concern}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {match.relevant_experience.length > 0 ? (
        <section className="job-detail__section">
          <h3>Relevant experience</h3>
          <ul className="notes notes--neutral">
            {match.relevant_experience.map((item, index) => (
              <li key={`${item}-${index}`}>{item}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="job-detail__section">
        <h3>Seniority and skills</h3>
        <dl className="job-detail__facts">
          <div>
            <dt>Job level</dt>
            <dd>{match.seniority.job_level_label || 'Unknown'}</dd>
          </div>
          <div>
            <dt>Profile level</dt>
            <dd>{match.seniority.candidate_level_label || 'Unknown'}</dd>
          </div>
          <div>
            <dt>Years required</dt>
            <dd>{match.seniority.years_required ?? 'Not stated'}</dd>
          </div>
          <div>
            <dt>Profile years</dt>
            <dd>{match.seniority.years_experience ?? 'Not set'}</dd>
          </div>
          <div>
            <dt>Skill matches</dt>
            <dd>{match.skill_matches.length > 0 ? match.skill_matches.join(', ') : 'None found'}</dd>
          </div>
          <div>
            <dt>Engine</dt>
            <dd>{match.engine_version || 'Not recorded'}</dd>
          </div>
        </dl>
      </section>
    </article>
  )
}

export default function MatchesPage() {
  const [form, setForm] = useState<PrefsForm>(() => toForm({
    min_score: 60,
    remote_only: false,
    workplace_types: [],
    locations: [],
    employment_types: [],
    required_keywords: [],
    excluded_keywords: [],
    included_companies: [],
    excluded_companies: [],
    min_salary: null,
    max_seniority: '',
  }))
  const [prefsLoading, setPrefsLoading] = useState(true)
  const [prefsSaving, setPrefsSaving] = useState(false)
  const [prefsMessage, setPrefsMessage] = useState<string | null>(null)
  const [prefsError, setPrefsError] = useState<string | null>(null)

  const [matches, setMatches] = useState<JobMatch[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState<string | null>(null)
  const [statusFilter, setStatusFilter] = useState('all')
  const [includeUnmatched, setIncludeUnmatched] = useState(false)

  const [selected, setSelected] = useState<JobMatch | null>(null)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailBusy, setDetailBusy] = useState(false)

  const [running, setRunning] = useState(false)
  const [runResult, setRunResult] = useState<MatchRunResult | null>(null)
  const [runError, setRunError] = useState<string | null>(null)

  const refreshMatches = useCallback(() => {
    setLoading(true)
    setListError(null)
    fetchMatches({
      status: statusFilter,
      include_unmatched: includeUnmatched,
      limit: 100,
    })
      .then((payload) => {
        setMatches(payload.matches)
        setTotal(payload.total)
      })
      .catch((error: unknown) => setListError(errorMessage(error)))
      .finally(() => setLoading(false))
  }, [statusFilter, includeUnmatched])

  useEffect(() => {
    let cancelled = false
    setPrefsLoading(true)
    fetchMatchPreferences()
      .then((prefs) => {
        if (!cancelled) setForm(toForm(prefs))
      })
      .catch((error: unknown) => {
        if (!cancelled) setPrefsError(errorMessage(error))
      })
      .finally(() => {
        if (!cancelled) setPrefsLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    refreshMatches()
  }, [refreshMatches])

  function setField<K extends keyof PrefsForm>(key: K, value: PrefsForm[K]) {
    setForm((current) => ({ ...current, [key]: value }))
  }

  async function handleSavePreferences(event: React.FormEvent) {
    event.preventDefault()
    setPrefsSaving(true)
    setPrefsError(null)
    setPrefsMessage(null)
    try {
      const saved = await saveMatchPreferences(fromForm(form))
      setForm(toForm(saved))
      setPrefsMessage('Preferences saved. Matches will be recomputed with the new rules.')
      refreshMatches()
    } catch (error) {
      setPrefsError(errorMessage(error))
    } finally {
      setPrefsSaving(false)
    }
  }

  async function handleRun() {
    setRunning(true)
    setRunError(null)
    setRunResult(null)
    try {
      const result = await runMatches({ limit: 25, use_model: true })
      setRunResult(result)
      refreshMatches()
    } catch (error) {
      setRunError(errorMessage(error))
    } finally {
      setRunning(false)
    }
  }

  async function handleRecompute() {
    if (!selected) return
    setDetailBusy(true)
    setDetailError(null)
    try {
      const updated = await computeMatch(selected.job_id, true)
      setSelected(updated)
      refreshMatches()
    } catch (error) {
      setDetailError(errorMessage(error))
    } finally {
      setDetailBusy(false)
    }
  }

  return (
    <>
      <section className="page-head">
        <div>
          <div className="eyebrow">Milestone 3 · Matching</div>
          <h1>Matches</h1>
          <p className="hero__copy">
            Deterministic eligibility rules decide whether a job is admissible. The local model only
            interprets relevance, and its output is validated. Hard failures cannot be rescued by a high
            model score.
          </p>
        </div>
        <div className="page-head__actions">
          <button type="button" className="btn btn--primary" onClick={handleRun} disabled={running}>
            {running ? 'Computing…' : 'Compute matches'}
          </button>
        </div>
      </section>

      {listError ? <div className="banner banner--error">{listError}</div> : null}
      {runError ? <div className="banner banner--error">{runError}</div> : null}
      {runResult ? (
        <div className={`banner ${runResult.error_count > 0 ? 'banner--warn' : 'banner--ok'}`}>
          <strong>Match run finished.</strong> {runResult.computed} computed of {runResult.requested}{' '}
          requested, {runResult.error_count} error(s).
          {runResult.errors.length > 0 ? (
            <ul className="notes">
              {runResult.errors.map((item) => (
                <li key={item.job_id}>
                  {item.company} — {item.title}: {item.error}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {prefsError ? <div className="banner banner--error">{prefsError}</div> : null}
      {prefsMessage ? <div className="banner banner--ok">{prefsMessage}</div> : null}

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Matching preferences</h2>
            <p>
              These are hard filters. A conflict rejects the job even when the model likes it; a minimum
              score only downranks.
            </p>
          </div>
        </div>
        <form className="panel__body" onSubmit={handleSavePreferences}>
          <div className="filter-grid">
            <label className="field">
              <span>Minimum score</span>
              <input
                type="number"
                min={0}
                max={100}
                value={form.min_score}
                onChange={(event) => setField('min_score', event.target.value)}
              />
            </label>
            <label className="field">
              <span>Minimum salary (annual)</span>
              <input
                type="number"
                min={0}
                step={1000}
                value={form.min_salary}
                onChange={(event) => setField('min_salary', event.target.value)}
                placeholder="No minimum"
              />
            </label>
            <label className="field">
              <span>Max seniority</span>
              <select
                value={form.max_seniority}
                onChange={(event) => setField('max_seniority', event.target.value)}
              >
                {SENIORITY_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field field--checkbox">
              <input
                type="checkbox"
                checked={form.remote_only}
                onChange={(event) => setField('remote_only', event.target.checked)}
              />
              <span>Remote only</span>
            </label>
            <label className="field">
              <span>Workplace types</span>
              <input
                type="text"
                value={form.workplace_types}
                onChange={(event) => setField('workplace_types', event.target.value)}
                placeholder="remote, hybrid, onsite"
              />
            </label>
            <label className="field">
              <span>Locations</span>
              <input
                type="text"
                value={form.locations}
                onChange={(event) => setField('locations', event.target.value)}
                placeholder="New York, Austin, US"
              />
            </label>
            <label className="field">
              <span>Employment types</span>
              <input
                type="text"
                value={form.employment_types}
                onChange={(event) => setField('employment_types', event.target.value)}
                placeholder="Full-time, Contract"
              />
            </label>
            <label className="field">
              <span>Required keywords</span>
              <input
                type="text"
                value={form.required_keywords}
                onChange={(event) => setField('required_keywords', event.target.value)}
                placeholder="security, cloud"
              />
            </label>
            <label className="field">
              <span>Excluded keywords</span>
              <input
                type="text"
                value={form.excluded_keywords}
                onChange={(event) => setField('excluded_keywords', event.target.value)}
                placeholder="sales, commission"
              />
            </label>
            <label className="field">
              <span>Included companies</span>
              <input
                type="text"
                value={form.included_companies}
                onChange={(event) => setField('included_companies', event.target.value)}
                placeholder="Acme, Globex (blank = any)"
              />
            </label>
            <label className="field">
              <span>Excluded companies</span>
              <input
                type="text"
                value={form.excluded_companies}
                onChange={(event) => setField('excluded_companies', event.target.value)}
                placeholder="Initech"
              />
            </label>
          </div>
          <div className="panel__actions match-prefs__actions">
            <button type="submit" className="btn" disabled={prefsSaving || prefsLoading}>
              {prefsSaving ? 'Saving…' : 'Save preferences'}
            </button>
          </div>
        </form>
      </section>

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Ranked matches</h2>
            <p>
              {loading ? 'Loading…' : `${matches.length} shown of ${total}`} · sorted by match quality
            </p>
          </div>
          <div className="panel__actions match-filters">
            <label className="field field--inline">
              <span>Status</span>
              <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
                <option value="all">All matches</option>
                <option value="eligible">Eligible</option>
                <option value="below_threshold">Below threshold</option>
                <option value="ineligible">Ineligible</option>
                <option value="error">Model error</option>
                <option value="unmatched">Not matched</option>
              </select>
            </label>
            <label className="field field--inline field--checkbox">
              <input
                type="checkbox"
                checked={includeUnmatched}
                onChange={(event) => setIncludeUnmatched(event.target.checked)}
              />
              <span>Include unmatched jobs</span>
            </label>
            <button type="button" className="btn btn--ghost btn--small" onClick={refreshMatches}>
              Refresh
            </button>
          </div>
        </div>
      </section>

      <div className="two-col jobs-layout">
        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Jobs by match</h2>
              <p>Rejections stay visible with their reasons.</p>
            </div>
          </div>
          <div className="panel__body job-list">
            {!loading && matches.length === 0 ? (
              <p className="muted">
                No matches yet. Run <strong>Compute matches</strong> after importing jobs and saving a
                profile.
              </p>
            ) : null}
            {matches.map((match) => (
              <MatchCard
                key={match.job_id}
                match={match}
                active={selected?.job_id === match.job_id}
                onSelect={(next) => {
                  setSelected(next)
                  setDetailError(null)
                }}
              />
            ))}
          </div>
        </section>

        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Match explanation</h2>
              <p>{selected ? selected.job.company : 'Select a match to inspect the reasoning.'}</p>
            </div>
          </div>
          <div className="panel__body">
            {detailError ? <div className="banner banner--error">{detailError}</div> : null}
            {selected ? (
              <MatchDetail match={selected} onRecompute={handleRecompute} busy={detailBusy} />
            ) : (
              <p className="muted">
                Every match separates confirmed facts, unknown information, and concerns. A failed hard
                constraint is always shown as a rejection, even if the model score is high.
              </p>
            )}
          </div>
        </section>
      </div>
    </>
  )
}
