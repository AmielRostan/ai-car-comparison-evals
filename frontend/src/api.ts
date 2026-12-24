export interface VehicleCandidate {
  id: number
  slug: string
  make: string
  name: string
  candidate_year_from: number
  candidate_year_to: number | null
  review_status: 'unreviewed' | 'verified' | 'rejected'
}

export async function fetchVehicleCandidates(signal: AbortSignal): Promise<VehicleCandidate[]> {
  const response = await fetch('/api/v1/vehicle-candidates', { signal })
  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`)
  }
  return response.json()
}
