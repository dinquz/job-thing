import { useEffect, useMemo, useRef, useState } from 'react'
import {
  ApiError,
  createFact,
  deleteFact,
  fetchFacts,
  fetchProfile,
  saveProfile,
  updateFact,
  uploadResume,
  type Fact,
  type Ingestion,
  type ProfilePayload,
  type ProfileRow,
  type ScreeningAnswer,
} from './api'

type FormState = {
  first_name: string
  last_name: string
  full_name: string
  email: string
  phone: string
  address_line1: string
  address_line2: string
  city: string
  state: string
  postal_code: string
  country: string
  linkedin_url: string
  github_url: string
  portfolio_url: string
  current_title: string
  current_company: string
  years_experience: string
  highest_degree: string
  field_of_study: string
  university: string
  graduation_year: string
  skills: string
  professional_summary: string
  desired_salary: string
  work_preference: string
  available_start_date: string
  willing_to_relocate: boolean
}

type TextFieldKey = Exclude<keyof FormState, 'willing_to_relocate'>

type FieldDef = {
  key: TextFieldKey
  label: string
  type?: 'text' | 'email' | 'tel' | 'url' | 'number' | 'textarea'
  placeholder?: string
  wide?: boolean
}

const FIELD_GROUPS: { title: string; fields: FieldDef[] }[] = [
  {
    title: 'Identity and contact',
    fields: [
      { key: 'first_name', label: 'First name' },
      { key: 'last_name', label: 'Last name' },
      { key: 'full_name', label: 'Full name' },
      { key: 'email', label: 'Email', type: 'email', placeholder: 'you@example.com' },
      { key: 'phone', label: 'Phone', type: 'tel', placeholder: '(555) 010-0000' },
    ],
  },
  {
    title: 'Location',
    fields: [
      { key: 'address_line1', label: 'Address line 1' },
      { key: 'address_line2', label: 'Address line 2' },
      { key: 'city', label: 'City' },
      { key: 'state', label: 'State / region' },
      { key: 'postal_code', label: 'Postal code' },
      { key: 'country', label: 'Country' },
    ],
  },
  {
    title: 'Links',
    fields: [
      { key: 'linkedin_url', label: 'LinkedIn', type: 'url' },
      { key: 'github_url', label: 'GitHub', type: 'url' },
      { key: 'portfolio_url', label: 'Portfolio', type: 'url' },
    ],
  },
  {
    title: 'Professional',
    fields: [
      { key: 'current_title', label: 'Current title' },
      { key: 'current_company', label: 'Current company' },
      { key: 'years_experience', label: 'Years of experience', type: 'number' },
      { key: 'skills', label: 'Skills', type: 'textarea', wide: true },
      {
        key: 'professional_summary',
        label: 'Professional summary',
        type: 'textarea',
        wide: true,
      },
    ],
  },
  {
    title: 'Education',
    fields: [
      { key: 'highest_degree', label: 'Highest degree' },
      { key: 'field_of_study', label: 'Field of study' },
      { key: 'university', label: 'University' },
      { key: 'graduation_year', label: 'Graduation year', type: 'number' },
    ],
  },
  {
    title: 'Preferences',
    fields: [
      { key: 'desired_salary', label: 'Desired salary' },
      { key: 'work_preference', label: 'Work preference', placeholder: 'Remote, hybrid, on-site' },
      { key: 'available_start_date', label: 'Available start date' },
    ],
  },
]

const EMPTY_FORM: FormState = {
  first_name: '',
  last_name: '',
  full_name: '',
  email: '',
  phone: '',
  address_line1: '',
  address_line2: '',
  city: '',
  state: '',
  postal_code: '',
  country: '',
  linkedin_url: '',
  github_url: '',
  portfolio_url: '',
  current_title: '',
  current_company: '',
  years_experience: '',
  highest_degree: '',
  field_of_study: '',
  university: '',
  graduation_year: '',
  skills: '',
  professional_summary: '',
  desired_salary: '',
  work_preference: '',
  available_start_date: '',
  willing_to_relocate: false,
}

const TEXT_FIELDS: TextFieldKey[] = Object.keys(EMPTY_FORM).filter(
  (key): key is TextFieldKey => key !== 'willing_to_relocate',
)

function profileToForm(profile: ProfileRow): FormState {
  const form = { ...EMPTY_FORM }
  for (const key of TEXT_FIELDS) {
    const value = profile[key]
    form[key] = value === null || value === undefined ? '' : String(value)
  }
  form.willing_to_relocate = Boolean(profile.willing_to_relocate)
  return form
}

function errorMessage(cause: unknown): string {
  if (cause instanceof ApiError) {
    return cause.message
  }
  return cause instanceof Error ? cause.message : String(cause)
}

function formatDate(value: string | null): string {
  if (!value) return 'unknown date'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

export default function ProfilePage() {
  const [data, setData] = useState<ProfilePayload | null>(null)
  const [facts, setFacts] = useState<Fact[]>([])
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  const [screening, setScreening] = useState<Record<string, ScreeningAnswer>>({})
  const [baseline, setBaseline] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<Date | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [ingestion, setIngestion] = useState<Ingestion | null>(null)
  const [factError, setFactError] = useState<string | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)

  const applyPayload = (payload: ProfilePayload) => {
    setData(payload)
    const nextForm = profileToForm(payload.profile)
    setForm(nextForm)
    setScreening(payload.screening_answers)
    setBaseline(snapshot(nextForm, payload.screening_answers))
  }

  useEffect(() => {
    let cancelled = false
    async function load() {
      setLoading(true)
      setLoadError(null)
      try {
        const [payload, loadedFacts] = await Promise.all([fetchProfile(), fetchFacts()])
        if (!cancelled) {
          applyPayload(payload)
          setFacts(loadedFacts)
        }
      } catch (cause) {
        if (!cancelled) {
          setLoadError(errorMessage(cause))
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [])

  const dirty = useMemo(
    () => snapshot(form, screening) !== baseline,
    [form, screening, baseline],
  )

  const suggestions = useMemo(() => {
    if (!ingestion) return []
    const seen = new Set<string>()
    return ingestion.fields.filter((item) => {
      const key = `${item.field}:${item.value}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
  }, [ingestion])

  function updateField(key: TextFieldKey, value: string) {
    setForm((current) => ({ ...current, [key]: value }))
  }

  function applyValue(field: string, value: string) {
    if (field === 'skill') {
      setForm((current) => {
        const existing = current.skills
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean)
        if (existing.some((item) => item.toLowerCase() === value.toLowerCase())) {
          return current
        }
        return { ...current, skills: [...existing, value].join(', ') }
      })
      return
    }
    if (field in EMPTY_FORM && field !== 'willing_to_relocate') {
      updateField(field as TextFieldKey, value)
    }
  }

  function applyAllSuggestions() {
    for (const item of suggestions) {
      applyValue(item.field, item.value)
    }
  }

  function dismissConflict(field: string) {
    setIngestion((current) =>
      current
        ? { ...current, conflicts: current.conflicts.filter((item) => item.field !== field) }
        : current,
    )
  }

  async function handleSave() {
    setSaveError(null)
    const years = form.years_experience.trim()
    const graduation = form.graduation_year.trim()
    if (years && Number.isNaN(Number(years))) {
      setSaveError('Years of experience must be a number.')
      return
    }
    if (graduation && !Number.isInteger(Number(graduation))) {
      setSaveError('Graduation year must be a whole number.')
      return
    }

    const payload: Record<string, unknown> = { ...form }
    delete payload.willing_to_relocate
    payload.willing_to_relocate = form.willing_to_relocate
    payload.years_experience = years ? Number(years) : null
    payload.graduation_year = graduation ? Number(graduation) : null
    payload.screening_answers = screening

    setSaving(true)
    try {
      const updated = await saveProfile(payload)
      applyPayload(updated)
      setSavedAt(new Date())
    } catch (cause) {
      setSaveError(errorMessage(cause))
    } finally {
      setSaving(false)
    }
  }

  async function handleUpload(file: File | null) {
    if (!file) return
    setUploading(true)
    setUploadError(null)
    try {
      const result = await uploadResume(file)
      applyPayload(result)
      setIngestion(result.ingestion)
      setFacts(await fetchFacts())
    } catch (cause) {
      setUploadError(errorMessage(cause))
    } finally {
      setUploading(false)
      if (fileInput.current) {
        fileInput.current.value = ''
      }
    }
  }

  async function handleFactUpdate(id: number, patch: { fact_value?: string; verified?: boolean }) {
    setFactError(null)
    try {
      const updated = await updateFact(id, patch)
      setFacts((current) => current.map((fact) => (fact.id === id ? updated : fact)))
    } catch (cause) {
      setFactError(errorMessage(cause))
    }
  }

  async function handleFactDelete(id: number) {
    setFactError(null)
    try {
      await deleteFact(id)
      setFacts((current) => current.filter((fact) => fact.id !== id))
    } catch (cause) {
      setFactError(errorMessage(cause))
    }
  }

  if (loading) {
    return (
      <section className="panel">
        <div className="panel__body">
          <p className="muted">Loading your profile…</p>
        </div>
      </section>
    )
  }

  if (loadError) {
    return (
      <div className="banner banner--error" role="alert">
        <strong>Could not load the profile.</strong> {loadError}
        <span>
          Make sure the backend is running (<code>.\scripts\dev-backend.ps1</code>) and reload.
        </span>
      </div>
    )
  }

  if (!data) {
    return null
  }

  const resume = data.resume
  const missing = data.missing_for_apply

  return (
    <>
      <section className="page-head">
        <div>
          <div className="eyebrow eyebrow--ok">
            <span className="dot" /> Milestone 1
          </div>
          <h1>Applicant profile</h1>
          <p className="hero__copy">
            Everything here stays in local SQLite. Extracted values are suggestions until you
            review and save them, and screening answers are only used once you approve them.
          </p>
        </div>
        <div className="page-head__actions">
          {savedAt ? (
            <span className="muted">Saved {savedAt.toLocaleTimeString()}</span>
          ) : null}
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => void handleSave()}
            disabled={saving || !dirty}
          >
            {saving ? 'Saving…' : dirty ? 'Save and verify' : 'Saved'}
          </button>
        </div>
      </section>

      {saveError ? (
        <div className="banner banner--error" role="alert">
          <strong>Profile was not saved.</strong> {saveError}
        </div>
      ) : null}

      {missing.length === 0 ? (
        <div className="banner banner--ok">
          <strong>Profile ready.</strong> Name, email, phone, and a resume file are on record.
        </div>
      ) : (
        <div className="banner banner--warn">
          <strong>Still missing for form filling:</strong>{' '}
          {missing.map((item) => (
            <span className="chip" key={item}>
              {item}
            </span>
          ))}
        </div>
      )}

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Resume</h2>
            <p>
              {resume
                ? `${resume.filename} · uploaded ${formatDate(resume.uploaded_at)}`
                : 'Upload a PDF, DOCX, TXT, or MD file to extract your details.'}
            </p>
          </div>
          <div className="panel__actions">
            {resume ? (
              <span className={`badge ${resume.exists ? 'badge--ok' : 'badge--warn'}`}>
                {resume.exists ? 'File on disk' : 'File missing'}
              </span>
            ) : (
              <span className="badge badge--warn">No resume yet</span>
            )}
            {data.available_resumes.length > 1 ? (
              <span className="muted">{data.available_resumes.length} versions kept</span>
            ) : null}
          </div>
        </div>
        <div className="panel__body">
          <label className={`upload ${uploading ? 'upload--busy' : ''}`}>
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,.docx,.txt,.md"
              disabled={uploading}
              onChange={(event) => void handleUpload(event.target.files?.[0] ?? null)}
            />
            <span className="upload__title">
              {uploading ? 'Uploading and parsing…' : 'Choose a resume file'}
            </span>
            <span className="upload__hint">
              A new upload becomes a new version; nothing is overwritten and duplicates are
              rejected.
            </span>
          </label>

          {uploadError ? (
            <div className="banner banner--error" role="alert">
              {uploadError}
            </div>
          ) : null}
        </div>
      </section>

      {ingestion ? (
        <section className="panel">
          <div className="panel__head">
            <div>
              <h2>Extracted from the resume</h2>
              <p>
                {ingestion.status === 'parse_failed'
                  ? 'No text could be read from this file.'
                  : `${suggestions.length} suggestion(s); nothing is saved until you apply and save.`}
                {ingestion.llm_used ? ' Local model used.' : ''}
              </p>
            </div>
            {suggestions.length > 0 ? (
              <button type="button" className="btn" onClick={applyAllSuggestions}>
                Apply all
              </button>
            ) : null}
          </div>
          <div className="panel__body">
            {ingestion.warnings.length > 0 ? (
              <ul className="notes">
                {ingestion.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            ) : null}

            {ingestion.conflicts.length > 0 ? (
              <div className="conflicts">
                <h3>Your profile already has different values</h3>
                {ingestion.conflicts.map((conflict) => (
                  <div className="conflict" key={conflict.field}>
                    <div>
                      <strong>{humanField(conflict.field)}</strong>
                      <div className="muted">
                        profile: {conflict.existing} · resume: {conflict.extracted}
                      </div>
                    </div>
                    <div className="conflict__actions">
                      <button
                        type="button"
                        className="btn btn--small"
                        onClick={() => {
                          applyValue(conflict.field, conflict.extracted)
                          dismissConflict(conflict.field)
                        }}
                      >
                        Use resume value
                      </button>
                      <button
                        type="button"
                        className="btn btn--small btn--ghost"
                        onClick={() => dismissConflict(conflict.field)}
                      >
                        Keep mine
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            ) : null}

            {suggestions.length > 0 ? (
              <table className="suggestions">
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Value</th>
                    <th>Source</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {suggestions.map((item) => (
                    <tr key={`${item.field}:${item.value}`}>
                      <td>{humanField(item.field)}</td>
                      <td>{item.value}</td>
                      <td>
                        <span className="badge">{item.source === 'local_llm' ? 'model' : 'resume'}</span>
                      </td>
                      <td className="align-right">
                        <button
                          type="button"
                          className="btn btn--small btn--ghost"
                          onClick={() => applyValue(item.field, item.value)}
                        >
                          Apply
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </div>
        </section>
      ) : null}

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Profile details</h2>
            <p>Only verified values are used when filling an application form.</p>
          </div>
          {dirty ? <span className="badge badge--warn">Unsaved changes</span> : null}
        </div>
        <div className="panel__body">
          {FIELD_GROUPS.map((group) => (
            <fieldset className="field-group" key={group.title}>
              <legend>{group.title}</legend>
              <div className="form-grid">
                {group.fields.map((definition) => (
                  <label
                    className={`field ${definition.wide ? 'field--wide' : ''}`}
                    key={definition.key}
                  >
                    <span>{definition.label}</span>
                    {definition.type === 'textarea' ? (
                      <textarea
                        rows={definition.key === 'skills' ? 2 : 4}
                        value={form[definition.key]}
                        onChange={(event) => updateField(definition.key, event.target.value)}
                      />
                    ) : (
                      <input
                        type={definition.type ?? 'text'}
                        value={form[definition.key]}
                        placeholder={definition.placeholder}
                        onChange={(event) => updateField(definition.key, event.target.value)}
                      />
                    )}
                  </label>
                ))}
                {group.title === 'Preferences' ? (
                  <label className="field field--checkbox">
                    <input
                      type="checkbox"
                      checked={form.willing_to_relocate}
                      onChange={(event) =>
                        setForm((current) => ({
                          ...current,
                          willing_to_relocate: event.target.checked,
                        }))
                      }
                    />
                    <span>Willing to relocate</span>
                  </label>
                ) : null}
              </div>
            </fieldset>
          ))}
        </div>
      </section>

      <FactsPanel
        facts={facts}
        error={factError}
        onUpdate={handleFactUpdate}
        onDelete={handleFactDelete}
        onAdd={async (type, value) => {
          setFactError(null)
          try {
            const created = await createFact(type, value)
            setFacts((current) => [created, ...current])
            return true
          } catch (cause) {
            setFactError(errorMessage(cause))
            return false
          }
        }}
      />

      <section className="panel">
        <div className="panel__head">
          <div>
            <h2>Screening answers</h2>
            <p>
              Sensitive questions are never guessed. An answer is only usable when you tick
              “approved”.
            </p>
          </div>
        </div>
        <div className="panel__body">
          <div className="screening-list">
            {data.screening_questions.map((question) => {
              const answer = screening[question.key] ?? {
                question: question.question,
                answer: '',
                approved: false,
                hint: question.hint,
              }
              return (
                <div className="screening-row" key={question.key}>
                  <div className="screening-row__main">
                    <label className="field field--wide">
                      <span>{answer.question || question.question}</span>
                      <input
                        type="text"
                        value={answer.answer}
                        placeholder={question.hint}
                        onChange={(event) =>
                          setScreening((current) => ({
                            ...current,
                            [question.key]: {
                              ...answer,
                              question: question.question,
                              answer: event.target.value,
                              approved: event.target.value.trim()
                                ? answer.approved
                                : false,
                            },
                          }))
                        }
                      />
                    </label>
                    <span className="muted">{question.hint}</span>
                  </div>
                  <label className="field--checkbox">
                    <input
                      type="checkbox"
                      checked={answer.approved}
                      disabled={!answer.answer.trim()}
                      onChange={(event) =>
                        setScreening((current) => ({
                          ...current,
                          [question.key]: { ...answer, approved: event.target.checked },
                        }))
                      }
                    />
                    <span>approved</span>
                  </label>
                </div>
              )
            })}
          </div>
        </div>
      </section>
    </>
  )
}

function FactsPanel({
  facts,
  error,
  onUpdate,
  onDelete,
  onAdd,
}: {
  facts: Fact[]
  error: string | null
  onUpdate: (id: number, patch: { fact_value?: string; verified?: boolean }) => void
  onDelete: (id: number) => void
  onAdd: (type: string, value: string) => Promise<boolean>
}) {
  const [newType, setNewType] = useState('')
  const [newValue, setNewValue] = useState('')
  const [adding, setAdding] = useState(false)

  const verifiedCount = facts.filter((fact) => fact.verified).length

  return (
    <section className="panel">
      <div className="panel__head">
        <div>
          <h2>Verified facts</h2>
          <p>
            {facts.length === 0
              ? 'Facts appear here after you upload a resume, or add them by hand.'
              : `${verifiedCount} of ${facts.length} confirmed by you.`}
          </p>
        </div>
        {facts.length > 0 ? (
          <span className={`badge ${verifiedCount === facts.length ? 'badge--ok' : 'badge--warn'}`}>
            {verifiedCount === facts.length ? 'All verified' : 'Needs review'}
          </span>
        ) : null}
      </div>
      <div className="panel__body">
        {error ? (
          <div className="banner banner--error" role="alert">
            {error}
          </div>
        ) : null}

        {facts.length === 0 ? (
          <p className="muted">
            No facts yet. Upload a resume above, or add a fact manually below.
          </p>
        ) : (
          <ul className="fact-list">
            {facts.map((fact) => (
              <FactRow
                key={fact.id}
                fact={fact}
                onUpdate={onUpdate}
                onDelete={onDelete}
              />
            ))}
          </ul>
        )}

        <form
          className="fact-add"
          onSubmit={(event) => {
            event.preventDefault()
            if (!newType.trim() || !newValue.trim()) return
            setAdding(true)
            void onAdd(newType.trim(), newValue.trim()).then((ok) => {
              setAdding(false)
              if (ok) {
                setNewType('')
                setNewValue('')
              }
            })
          }}
        >
          <input
            type="text"
            placeholder="Type (e.g. certification)"
            value={newType}
            onChange={(event) => setNewType(event.target.value)}
          />
          <input
            type="text"
            placeholder="Value (e.g. OSCP, 2024)"
            value={newValue}
            onChange={(event) => setNewValue(event.target.value)}
          />
          <button
            type="submit"
            className="btn btn--small"
            disabled={adding || !newType.trim() || !newValue.trim()}
          >
            {adding ? 'Adding…' : 'Add fact'}
          </button>
        </form>
      </div>
    </section>
  )
}

function FactRow({
  fact,
  onUpdate,
  onDelete,
}: {
  fact: Fact
  onUpdate: (id: number, patch: { fact_value?: string; verified?: boolean }) => void
  onDelete: (id: number) => void
}) {
  const [value, setValue] = useState(fact.fact_value)

  useEffect(() => {
    setValue(fact.fact_value)
  }, [fact.fact_value])

  const commit = () => {
    const next = value.trim()
    if (!next) {
      setValue(fact.fact_value)
      return
    }
    if (next !== fact.fact_value) {
      onUpdate(fact.id, { fact_value: next })
    }
  }

  return (
    <li className={`fact ${fact.verified ? 'fact--verified' : ''}`}>
      <label className="fact__check">
        <input
          type="checkbox"
          checked={fact.verified}
          onChange={(event) => onUpdate(fact.id, { verified: event.target.checked })}
        />
        <span className="sr-only">Verified</span>
      </label>
      <span className="fact__type">{fact.fact_type.replaceAll('_', ' ')}</span>
      <input
        className="fact__value"
        type="text"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            commit()
          }
        }}
      />
      <span className="badge">{fact.source === 'local_llm' ? 'model' : fact.source}</span>
      <button
        type="button"
        className="btn btn--small btn--ghost"
        onClick={() => onDelete(fact.id)}
      >
        Delete
      </button>
    </li>
  )
}

function snapshot(form: FormState, screening: Record<string, ScreeningAnswer>): string {
  return JSON.stringify({ form, screening })
}

function humanField(field: string): string {
  const labels: Record<string, string> = {
    first_name: 'First name',
    last_name: 'Last name',
    full_name: 'Full name',
    email: 'Email',
    phone: 'Phone',
    city: 'City',
    state: 'State',
    country: 'Country',
    linkedin_url: 'LinkedIn',
    github_url: 'GitHub',
    current_title: 'Current title',
    current_company: 'Current company',
    years_experience: 'Years of experience',
    highest_degree: 'Highest degree',
    field_of_study: 'Field of study',
    university: 'University',
    graduation_year: 'Graduation year',
    professional_summary: 'Professional summary',
    skills: 'Skills',
    skill: 'Skill',
  }
  return labels[field] ?? field.replaceAll('_', ' ')
}
