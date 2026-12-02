import { useEffect, useState } from 'react'
import {
  ApiError,
  fetchDiscoveryRuns,
  fetchJob,
  fetchJobs,
  importJobUrl,
  importJobsJson,
  runScrape,
  type DiscoveryRun,
  type JobRecord,
  type ScrapeResult,
} from './api'

type Filters = {
  q: string
  company: string
  location: string
  employment_type: string
  source: string
  remote: string
  status: string
  sort: string
}

const EMPTY_FILTERS: Filters = {
  q: '',
  company: '',
  location: '',
  employment_type: '',
  source: '',
  remote: '',
  status: 'open',
  sort: 'newest',
}

function formatDate(value: string | null): string {
  if (!value) return 'Unknown'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return String(error)
}

function JobCard({
  job,
  active,
  onSelect,
}: {
  job: JobRecord
  active: boolean
  onSelect: (id: number) => void
}) {
  return (
    <button
      type="button"
      className={`job-card ${active ? 'job-card--active' : ''}`}
      onClick={() => onSelect(job.id)}
    >
      <div className="job-card__top">
        <div>
          <div className="job-card__title">{job.title}</div>
          <div className="job-card__company">{job.company}</div>
        </div>
        {job.is_open ? null : <span className="badge badge--warn">closed</span>}
      </div>
      <div className="job-card__meta">
        {job.location ? <span>{job.location}</span> : <span className="muted">Location unknown</span>}
        {job.remote ? <span className="badge badge--ok">remote</span> : null}
        {job.employment_type ? <span className="badge">{job.employment_type}</span> : null}
        {job.source ? <span className="badge">{job.source}</span> : null}
      </div>
      <div className="job-card__foot">
        <span>
          {job.date_kind === 'updated' ? 'Updated' : 'Posted'} {formatDate(job.posted_at)}
        </span>
        <span className="muted">First seen {formatDate(job.first_seen_at)}</span>
      </div>
    </button>
  )
}

function JobDetail({ job }: { job: JobRecord }) {
  return (
    <article className="job-detail">
      <div className="job-detail__head">
        <div>
          <h2>{job.title}</h2>
          <div className="job-detail__company">{job.company}</div>
        </div>
        {job.url || job.apply_url ? (
          <a
            className="btn btn--small"
            href={job.url || job.apply_url}
            target="_blank"
            rel="noreferrer"
          >
            Open posting
          </a>
        ) : null}
      </div>

      <dl className="job-detail__facts">
        <div>
          <dt>Location</dt>
          <dd>{job.location || 'Not provided'}</dd>
        </div>
        <div>
          <dt>Workplace</dt>
          <dd>{job.workplace_type || (job.remote ? 'remote' : 'Not provided')}</dd>
        </div>
        <div>
          <dt>Employment</dt>
          <dd>{job.employment_type || 'Not provided'}</dd>
        </div>
        <div>
          <dt>Salary</dt>
          <dd>{job.salary || 'Not provided'}</dd>
        </div>
        <div>
          <dt>Department</dt>
          <dd>{job.department || 'Not provided'}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{job.source || job.ats || 'Unknown'}</dd>
        </div>
        <div>
          <dt>Posted</dt>
          <dd>
            {formatDate(job.posted_at)} ({job.date_kind || 'posted'})
          </dd>
        </div>
        <div>
          <dt>Last seen</dt>
          <dd>{formatDate(job.last_seen_at)}</dd>
        </div>
      </dl>

      <section className="job-detail__section">
        <h3>Description</h3>
        {job.description ? (
          <p className="job-detail__text">{job.description}</p>
        ) : (
          <p className="muted">The source did not provide a description.</p>
        )}
      </section>

      <section className="job-detail__section">
        <h3>Required qualifications</h3>
        {job.required_qualifications ? (
          <p className="job-detail__text">{job.required_qualifications}</p>
        ) : (
          <p className="muted">Not stated by the source.</p>
        )}
      </section>

      <section className="job-detail__section">
        <h3>Preferred qualifications</h3>
        {job.preferred_qualifications ? (
          <p className="job-detail__text">{job.preferred_qualifications}</p>
        ) : (
          <p className="muted">Not stated by the source.</p>
        )}
      </section>

      <p className="muted job-detail__id">
        Stable id <code>{job.ats_job_id || job.fingerprint}</code>
      </p>
    </article>
  )
}

export default function JobsPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS)
  const [jobs, setJobs] = useState<JobRecord[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState<string | null>(null)

  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [selected, setSelected] = useState<JobRecord | null>(null)
  const [detailError, setDetailError] = useState<string | null>(null)

  const [url, setUrl] = useState('')
  const [jsonFile, setJsonFile] = useState<File | null>(null)
  const [importing, setImporting] = useState<'url' | 'json' | null>(null)
  const [importMessage, setImportMessage] = useState<string | null>(null)
  const [importError, setImportError] = useState<string | null>(null)

  const [scraping, setScraping] = useState(false)
  const [scrapeResult, setScrapeResult] = useState<ScrapeResult | null>(null)
  const [scrapeError, setScrapeError] = useState<string | null>(null)

  const [runs, setRuns] = useState<DiscoveryRun[]>([])

  function refreshRuns() {
    fetchDiscoveryRuns(10)
      .then(setRuns)
      .catch(() => undefined)
  }

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setListError(null)
    const timer = window.setTimeout(() => {
      fetchJobs({
        q: filters.q,
        company: filters.company,
        location: filters.location,
        employment_type: filters.employment_type,
        source: filters.source,
        remote: filters.remote,
        status: filters.status,
        sort: filters.sort,
        limit: 100,
      })
        .then((payload) => {
          if (cancelled) return
          setJobs(payload.jobs)
          setTotal(payload.total)
        })
        .catch((error: unknown) => {
          if (!cancelled) setListError(errorMessage(error))
        })
        .finally(() => {
          if (!cancelled) setLoading(false)
        })
    }, 200)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [filters])

  useEffect(() => {
    refreshRuns()
  }, [])

  useEffect(() => {
    if (selectedId === null) {
      setSelected(null)
      return
    }
    let cancelled = false
    setDetailError(null)
    fetchJob(selectedId)
      .then((job) => {
        if (!cancelled) setSelected(job)
      })
      .catch((error: unknown) => {
        if (!cancelled) setDetailError(errorMessage(error))
      })
    return () => {
      cancelled = true
    }
  }, [selectedId])

  function setFilter(key: keyof Filters, value: string) {
    setFilters((current) => ({ ...current, [key]: value }))
  }

  async function handleUrlImport(event: React.FormEvent) {
    event.preventDefault()
    if (!url.trim()) return
    setImporting('url')
    setImportError(null)
    setImportMessage(null)
    try {
      const result = await importJobUrl(url.trim())
      setImportMessage(
        `Imported ${result.run.stored_new} new and updated ${result.run.stored_updated} job(s).`,
      )
      setUrl('')
      if (result.jobs[0]) setSelectedId(result.jobs[0].id)
      setFilters((current) => ({ ...current }))
      refreshRuns()
    } catch (error) {
      setImportError(errorMessage(error))
      refreshRuns()
    } finally {
      setImporting(null)
    }
  }

  async function handleJsonImport(event: React.FormEvent) {
    event.preventDefault()
    if (!jsonFile) return
    setImporting('json')
    setImportError(null)
    setImportMessage(null)
    try {
      const result = await importJobsJson(jsonFile)
      setImportMessage(
        `Imported ${result.run.stored_new} new job(s) from ${jsonFile.name}.`,
      )
      setJsonFile(null)
      setFilters((current) => ({ ...current }))
      refreshRuns()
    } catch (error) {
      setImportError(errorMessage(error))
      refreshRuns()
    } finally {
      setImporting(null)
    }
  }

  async function handleScrape() {
    setScraping(true)
    setScrapeError(null)
    setScrapeResult(null)
    try {
      const result = await runScrape()
      setScrapeResult(result)
      setFilters((current) => ({ ...current }))
      refreshRuns()
    } catch (error) {
      setScrapeError(errorMessage(error))
      refreshRuns()
    } finally {
      setScraping(false)
    }
  }

  return (
    <>
      <section className="page-head">
        <div>
          <div className="eyebrow">Milestone 2 · Discovery</div>
          <h1>Jobs</h1>
          <p className="hero__copy">
            Import a public job URL or a local JSON file, then browse normalized postings. Duplicates are
            merged by stable source id or normalized URL; failures are logged instead of hidden.
          </p>
        </div>
        <div className="page-head__actions">
          <button type="button" className="btn btn--primary" onClick={handleScrape} disabled={scraping}>
            {scraping ? 'Running…' : 'Run feed scrape'}
          </button>
        </div>
      </section>

      {listError ? <div className="banner banner--error">{listError}</div> : null}
      {scrapeError ? <div className="banner banner--error">{scrapeError}</div> : null}
      {scrapeResult ? (
        <div className="banner banner--ok">
          <strong>Scrape finished.</strong> {scrapeResult.total_fetched} fetched,{' '}
          {scrapeResult.stored_new} new, {scrapeResult.stored_updated} updated,{' '}
          {scrapeResult.matched} matched, {scrapeResult.errors.length} source error(s).
        </div>
      ) : null}
      {importError ? <div className="banner banner--error">{importError}</div> : null}
      {importMessage ? <div className="banner banner--ok">{importMessage}</div> : null}

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Import jobs</h2>
            <p>Only public pages and structured data are used. No login or anti-bot bypass.</p>
          </div>
        </div>
        <div className="panel__body import-grid">
          <form className="import-form" onSubmit={handleUrlImport}>
            <label className="field">
              <span>Job URL</span>
              <input
                type="url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder="https://company.example/jobs/123"
                required
              />
            </label>
            <button type="submit" className="btn" disabled={importing !== null || !url.trim()}>
              {importing === 'url' ? 'Importing…' : 'Import URL'}
            </button>
          </form>

          <form className="import-form" onSubmit={handleJsonImport}>
            <label className="field">
              <span>Local JSON file</span>
              <input
                type="file"
                accept="application/json,.json"
                onChange={(event) => setJsonFile(event.target.files?.[0] ?? null)}
              />
            </label>
            <button type="submit" className="btn" disabled={importing !== null || !jsonFile}>
              {importing === 'json' ? 'Importing…' : 'Import JSON'}
            </button>
          </form>
        </div>
      </section>

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Search and filters</h2>
            <p>{total} stored posting(s) match.</p>
          </div>
          <div className="panel__actions">
            <button type="button" className="btn btn--ghost btn--small" onClick={() => setFilters(EMPTY_FILTERS)}>
              Reset
            </button>
          </div>
        </div>
        <div className="panel__body">
          <div className="filter-grid">
            <label className="field">
              <span>Search</span>
              <input
                type="text"
                value={filters.q}
                onChange={(event) => setFilter('q', event.target.value)}
                placeholder="Title, company, description"
              />
            </label>
            <label className="field">
              <span>Company</span>
              <input
                type="text"
                value={filters.company}
                onChange={(event) => setFilter('company', event.target.value)}
                placeholder="Any company"
              />
            </label>
            <label className="field">
              <span>Location</span>
              <input
                type="text"
                value={filters.location}
                onChange={(event) => setFilter('location', event.target.value)}
                placeholder="Any location"
              />
            </label>
            <label className="field">
              <span>Employment type</span>
              <input
                type="text"
                value={filters.employment_type}
                onChange={(event) => setFilter('employment_type', event.target.value)}
                placeholder="Full-time, Contract…"
              />
            </label>
            <label className="field">
              <span>Source</span>
              <input
                type="text"
                value={filters.source}
                onChange={(event) => setFilter('source', event.target.value)}
                placeholder="feed, local_json…"
              />
            </label>
            <label className="field">
              <span>Remote</span>
              <select value={filters.remote} onChange={(event) => setFilter('remote', event.target.value)}>
                <option value="">Any</option>
                <option value="true">Remote only</option>
                <option value="false">On-site / hybrid</option>
              </select>
            </label>
            <label className="field">
              <span>Status</span>
              <select value={filters.status} onChange={(event) => setFilter('status', event.target.value)}>
                <option value="open">Open</option>
                <option value="closed">Closed</option>
                <option value="all">All</option>
              </select>
            </label>
            <label className="field">
              <span>Sort</span>
              <select value={filters.sort} onChange={(event) => setFilter('sort', event.target.value)}>
                <option value="newest">Newest first</option>
                <option value="oldest">Oldest first</option>
                <option value="company">Company</option>
                <option value="title">Title</option>
              </select>
            </label>
          </div>
        </div>
      </section>

      <div className="two-col jobs-layout">
        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Stored jobs</h2>
              <p>{loading ? 'Loading…' : `${jobs.length} shown of ${total}`}</p>
            </div>
          </div>
          <div className="panel__body job-list">
            {!loading && jobs.length === 0 ? (
              <p className="muted">
                No jobs match. Import a URL or JSON file, or run a feed scrape to populate the store.
              </p>
            ) : null}
            {jobs.map((job) => (
              <JobCard
                key={job.id}
                job={job}
                active={job.id === selectedId}
                onSelect={setSelectedId}
              />
            ))}
          </div>
        </section>

        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Job detail</h2>
              <p>{selected ? selected.company : 'Select a job to inspect it.'}</p>
            </div>
          </div>
          <div className="panel__body">
            {detailError ? <div className="banner banner--error">{detailError}</div> : null}
            {selected ? (
              <JobDetail job={selected} />
            ) : (
              <p className="muted">
                Missing fields are shown as “Not provided” rather than guessed. Required and preferred
                qualifications appear only when the source states them.
              </p>
            )}
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Discovery log</h2>
            <p>Every import and scrape is recorded, including per-source errors.</p>
          </div>
          <div className="panel__actions">
            <button type="button" className="btn btn--ghost btn--small" onClick={refreshRuns}>
              Refresh
            </button>
          </div>
        </div>
        <div className="panel__body">
          {runs.length === 0 ? (
            <p className="muted">No discovery runs yet.</p>
          ) : (
            <ul className="run-list">
              {runs.map((run) => (
                <li key={run.id} className="run">
                  <div className="run__head">
                    <span className={`badge ${run.status === 'ok' ? 'badge--ok' : 'badge--warn'}`}>
                      {run.status}
                    </span>
                    <strong>{run.kind}</strong>
                    <span className="muted">{formatDate(run.started_at)}</span>
                    <span className="muted">
                      fetched {run.fetched} · new {run.stored_new} · updated {run.stored_updated} · dup{' '}
                      {run.duplicates} · errors {run.error_count}
                    </span>
                  </div>
                  {run.source ? <div className="run__source">{run.source}</div> : null}
                  {run.message ? <div className="run__message">{run.message}</div> : null}
                  {run.errors.length > 0 ? (
                    <ul className="run__errors">
                      {run.errors.map((issue, index) => (
                        <li key={`${run.id}-${index}`}>
                          <span className="run__error-type">{issue.error_type}</span>{' '}
                          {issue.message}
                          {issue.target ? <span className="muted"> ({issue.target})</span> : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </>
  )
}
