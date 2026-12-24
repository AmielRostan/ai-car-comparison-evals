import { useEffect, useState } from 'react'
import { fetchVehicleCandidates, type VehicleCandidate } from './api'

function formatYears({ candidate_year_from: from, candidate_year_to: to }: VehicleCandidate) {
  if (to === null) return `${from}+`
  return from === to ? `${from}` : `${from}–${to}`
}

export function App() {
  const [candidates, setCandidates] = useState<VehicleCandidate[] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    fetchVehicleCandidates(controller.signal)
      .then(setCandidates)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true)
      })
    return () => controller.abort()
  }, [])

  return (
    <main>
      <h1>AI Car Comparison &amp; Evals</h1>
      <p>
        Used-car candidates for Argentina. Year ranges are search scope only: specifications,
        availability and prices have not been checked.
      </p>
      {failed && <p role="alert">Could not load candidates. Is the backend running on port 8000?</p>}
      {!failed && candidates === null && <p>Loading candidates…</p>}
      {candidates && (
        <table>
          <thead>
            <tr>
              <th scope="col">Make</th>
              <th scope="col">Model</th>
              <th scope="col">Candidate years</th>
              <th scope="col">Review status</th>
            </tr>
          </thead>
          <tbody>
            {candidates.map((candidate) => (
              <tr key={candidate.id}>
                <td>{candidate.make}</td>
                <td>{candidate.name}</td>
                <td>{formatYears(candidate)}</td>
                <td>{candidate.review_status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  )
}
