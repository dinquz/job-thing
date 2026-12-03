import { useState } from 'react'
import DashboardPage from './DashboardPage'
import JobsPage from './JobsPage'
import MatchesPage from './MatchesPage'
import ProfilePage from './ProfilePage'

type View = 'overview' | 'profile' | 'jobs' | 'matches'

const TABS: { id: View; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'profile', label: 'Profile' },
  { id: 'jobs', label: 'Jobs' },
  { id: 'matches', label: 'Matches' },
]

export default function App() {
  const [view, setView] = useState<View>('overview')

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
        <nav className="tabs" aria-label="Sections">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className={`tab ${view === tab.id ? 'tab--active' : ''}`}
              aria-current={view === tab.id ? 'page' : undefined}
              onClick={() => setView(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </nav>
        <div className="topbar__right">
          <span className="pill pill--local">127.0.0.1 only</span>
          <a
            className="link"
            href="http://127.0.0.1:8000/docs"
            target="_blank"
            rel="noreferrer"
          >
            API docs
          </a>
        </div>
      </header>

      <main className="content">
        {view === 'overview' ? (
          <DashboardPage />
        ) : view === 'profile' ? (
          <ProfilePage />
        ) : view === 'jobs' ? (
          <JobsPage />
        ) : (
          <MatchesPage />
        )}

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
