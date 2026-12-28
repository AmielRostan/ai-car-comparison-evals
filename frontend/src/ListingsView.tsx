import { useEffect, useState } from 'react'
import { fetchListings, type ListingOverview } from './api'
import { ListingsTable } from './ListingsTable'

const EMPTY = { currency: '', from: '', to: '', model: '', body: '', duplicates: false }

export function ListingsView() {
  const [overview, setOverview] = useState<ListingOverview | null>(null)
  const [failed, setFailed] = useState(false)
  const [filters, setFilters] = useState(EMPTY)

  useEffect(() => {
    const controller = new AbortController()
    fetchListings(controller.signal)
      .then(setOverview)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true)
      })
    return () => controller.abort()
  }, [])

  if (failed) return <p role="alert">No se pudieron cargar los avisos. ¿Está activo el backend?</p>
  if (!overview) return <p lang="es">Cargando avisos…</p>

  const change = (part: Partial<typeof EMPTY>) => setFilters((old) => ({ ...old, ...part }))
  const models = [...new Set(overview.listings.map(({ model }) => model))].sort()
  const repeated = overview.listings.filter((item) => item.duplicate_of !== null).length
  const from = Number(filters.from) || 0
  const to = Number(filters.to) || Infinity
  const found = overview.listings.filter(
    (item) =>
      (filters.duplicates || item.duplicate_of === null) &&
      (!filters.model || item.model === filters.model) &&
      (!filters.body || item.body === filters.body) &&
      (!filters.currency ||
        (item.currency === filters.currency && item.price >= from && item.price <= to)),
  )

  return (
    <section lang="es">
      <h2>Avisos observados</h2>
      <p className="caution">
        <strong>⚠ Precios pedidos.</strong> {overview.notice}
      </p>
      <p>
        Los datos son los que declara cada vendedor. Un aviso no prueba la versión, el equipamiento ni
        el estado del auto.
      </p>
      <div className="filters">
        <label>
          Moneda{' '}
          <select
            value={filters.currency}
            onChange={(event) => change({ currency: event.target.value, from: '', to: '' })}
          >
            <option value="">Todas</option>
            <option value="USD">USD</option>
            <option value="ARS">ARS</option>
          </select>
        </label>
        {(['from', 'to'] as const).map((side) => (
          <label key={side}>
            {side === 'from' ? 'Precio desde' : 'Precio hasta'}{' '}
            <input
              type="number"
              min={0}
              disabled={!filters.currency}
              value={filters[side]}
              onChange={(event) => change({ [side]: event.target.value })}
            />
          </label>
        ))}
        <label>
          Modelo{' '}
          <select value={filters.model} onChange={(event) => change({ model: event.target.value })}>
            <option value="">Todos</option>
            {models.map((model) => (
              <option key={model}>{model}</option>
            ))}
          </select>
        </label>
        <label>
          Carrocería{' '}
          <select value={filters.body} onChange={(event) => change({ body: event.target.value })}>
            <option value="">Todas</option>
            <option value="suv">SUV</option>
            <option value="sedan">Sedán</option>
          </select>
        </label>
        {repeated > 0 && (
          <label>
            <input
              type="checkbox"
              checked={filters.duplicates}
              onChange={(event) => change({ duplicates: event.target.checked })}
            />{' '}
            Mostrar {repeated} posibles duplicados
          </label>
        )}
        <button onClick={() => setFilters(EMPTY)}>Limpiar</button>
      </div>
      <p className="note" role="status">
        {found.length} {found.length === 1 ? 'aviso' : 'avisos'}.{' '}
        {filters.currency
          ? `Solo precios en ${filters.currency}.`
          : 'Elegí una moneda para filtrar por precio. Al ordenar por precio, los avisos en dólares y en pesos van por separado: no se convierten.'}
      </p>
      {found.length > 0 ? (
        <ListingsTable items={found} initialSort="price" />
      ) : (
        <p>Ningún aviso recopilado cumple esos filtros.</p>
      )}
    </section>
  )
}
