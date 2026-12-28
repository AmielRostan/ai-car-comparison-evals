import { useState } from 'react'
import { CandidatesView } from './CandidatesView'
import { ChatView } from './ChatView'
import { DiagnosticsView } from './DiagnosticsView'
import { ErrorBoundary } from './ErrorBoundary'
import { ListingsView } from './ListingsView'
import { ReviewView } from './ReviewView'

export function App() {
  const [view, setView] = useState<'chat' | 'listings' | 'review' | 'candidates' | 'diagnostics'>('chat')
  return (
    <main>
      <h1>AI Car Comparison &amp; Evals</h1>
      <nav aria-label="Views">
        <button aria-pressed={view === 'chat'} onClick={() => setView('chat')}>
          Assistant
        </button>
        <button aria-pressed={view === 'listings'} onClick={() => setView('listings')}>
          Listings
        </button>
        <button aria-pressed={view === 'review'} onClick={() => setView('review')}>
          Evidence review
        </button>
        <button aria-pressed={view === 'candidates'} onClick={() => setView('candidates')}>
          Vehicle candidates
        </button>
        <button aria-pressed={view === 'diagnostics'} onClick={() => setView('diagnostics')}>
          Diagnostics
        </button>
      </nav>
      {/* Stays mounted so the conversation survives switching views. */}
      <div hidden={view !== 'chat'}>
        <ChatView active={view === 'chat'} />
      </div>
      <ErrorBoundary message="This view could not be shown." resetKey={view}>
        {view === 'listings' && <ListingsView />}
        {view === 'review' && <ReviewView />}
        {view === 'candidates' && <CandidatesView />}
        {view === 'diagnostics' && <DiagnosticsView />}
      </ErrorBoundary>
    </main>
  )
}
