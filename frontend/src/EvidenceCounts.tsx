import type { MappingOverview, ModelCounts } from './api'

const COLUMNS = ['imported', 'pending', 'verified', 'rejected', 'quarantined'] as const

export function EvidenceCounts({ overview }: { overview: MappingOverview }) {
  const total = (column: (typeof COLUMNS)[number]) =>
    overview.counts.reduce((sum, model) => sum + model[column], 0)
  const cells = (row: Pick<ModelCounts, (typeof COLUMNS)[number]>) =>
    COLUMNS.map((column) => <td key={column}>{row[column]}</td>)
  return (
    <details className="counts">
      <summary>
        {total('imported')} values imported: {total('pending')} pending, {total('verified')}{' '}
        verified, {total('rejected')} rejected. {total('quarantined')} quarantined.
      </summary>
      {!overview.claims_available && (
        <p role="alert">
          The research database is not on this computer, so quarantined values are not counted.
        </p>
      )}
      <table>
        <caption className="note">
          Quarantined values are not in the main database. The assistant uses verified values only.
        </caption>
        <thead>
          <tr>
            <th scope="col">Model</th>
            {COLUMNS.map((column) => (
              <th scope="col" key={column}>
                {column[0].toUpperCase() + column.slice(1)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {overview.counts.map((model) => (
            <tr key={model.slug}>
              <th scope="row">{model.model}</th>
              {cells(model)}
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}
