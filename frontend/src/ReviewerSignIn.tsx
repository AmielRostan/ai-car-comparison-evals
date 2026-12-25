import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, fetchReviewerName } from './api'

export interface Reviewer {
  name: string
  token: string
}

// Session storage: the token is forgotten when the tab closes.
const STORAGE_KEY = 'reviewer-token'

interface Props {
  reviewer: Reviewer | null
  onChange: (reviewer: Reviewer | null) => void
}

export function ReviewerSignIn({ reviewer, onChange }: Props) {
  const [token, setToken] = useState('')
  const [error, setError] = useState<string | null>(null)

  async function signIn(candidate: string) {
    setError(null)
    try {
      const name = await fetchReviewerName(candidate)
      sessionStorage.setItem(STORAGE_KEY, candidate)
      setToken('')
      onChange({ name, token: candidate })
    } catch (reason) {
      const invalid = reason instanceof ApiError && reason.status === 401
      if (invalid) sessionStorage.removeItem(STORAGE_KEY)
      setError(invalid ? 'This access token is not valid.' : 'Could not check the access token.')
    }
  }

  useEffect(() => {
    const stored = sessionStorage.getItem(STORAGE_KEY)
    if (stored) void signIn(stored)
    // Only restores a saved session, once.
  }, [])

  if (reviewer) {
    return (
      <p className="reviewer">
        Reviewing as <strong>{reviewer.name}</strong>{' '}
        <button
          onClick={() => {
            sessionStorage.removeItem(STORAGE_KEY)
            onChange(null)
          }}
        >
          Sign out
        </button>
      </p>
    )
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void signIn(token.trim())
  }

  return (
    <form className="reviewer" onSubmit={submit}>
      <label>
        Reviewer access token{' '}
        <input
          type="password"
          autoComplete="off"
          required
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
      </label>{' '}
      <button>Sign in to review</button>
      {error && <p role="alert">{error}</p>}
    </form>
  )
}
