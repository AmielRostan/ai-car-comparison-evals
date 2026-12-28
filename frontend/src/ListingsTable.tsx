import { useState } from 'react'
import type { FoundListing, Listing } from './api'

export type SortKey = 'price' | 'year' | 'mileage'

const number = new Intl.NumberFormat('es-AR')
const FITS: Record<FoundListing['fit'], string | null> = {
  listed: null,
  within: 'Entra en el presupuesto',
  above: 'Supera por poco el presupuesto',
  other_currency: 'No comparable: otra moneda',
}
const CONFIDENCE = { low: 'baja', medium: 'media', high: 'alta' }

export const formatDate = (iso: string) => iso.split('-').reverse().join('/')

export const nameOf = ({ make, model, trim, year }: Listing) =>
  [make, model, trim && !model.endsWith(` ${trim}`) ? trim : null, year].filter(Boolean).join(' ')

/**
 * Pesos and dollars are never put in one order: prices are sorted inside each currency, unless
 * every one has a value in dollars at a rate that the user gave. Missing data goes last.
 */
export function sortListings<T extends Listing>(items: T[], key: SortKey, rate?: number | null): T[] {
  const dollars = (item: T) => (item.currency === 'USD' ? item.price : item.price / (rate ?? 1))
  const byPrice = (a: T, b: T) =>
    rate
      ? dollars(a) - dollars(b)
      : Number(a.currency !== 'USD') - Number(b.currency !== 'USD') || a.price - b.price
  const compare = {
    price: byPrice,
    year: (a: T, b: T) => (b.year ?? 0) - (a.year ?? 0) || byPrice(a, b),
    mileage: (a: T, b: T) =>
      (a.mileage_km ?? Infinity) === (b.mileage_km ?? Infinity)
        ? byPrice(a, b)
        : (a.mileage_km ?? Infinity) - (b.mileage_km ?? Infinity),
  }[key]
  return [...items].sort(compare)
}

/** Only web addresses become links: the address was collected from a third party. */
function SourceLink({ listing }: { listing: Listing }) {
  if (!listing.url || !/^https?:\/\//.test(listing.url)) return <>{listing.site}</>
  return (
    <a
      href={listing.url}
      target="_blank"
      rel="noreferrer noopener"
      aria-label={`Aviso en ${listing.site}: ${nameOf(listing)}`}
    >
      {listing.site}
    </a>
  )
}

export function ListingsTable({
  items,
  rate,
  initialRows = Infinity,
  initialSort = null,
}: {
  items: (Listing | FoundListing)[]
  rate?: number | null
  initialRows?: number
  /** Null keeps the order received. */
  initialSort?: SortKey | null
}) {
  const [sort, setSort] = useState<SortKey | null>(initialSort)
  const [all, setAll] = useState(false)
  const sorted = sort ? sortListings(items, sort, rate) : items
  const shown = all ? sorted : sorted.slice(0, initialRows)

  const header = (key: SortKey, label: string, order: 'ascending' | 'descending') => (
    <th scope="col" aria-sort={sort === key ? order : undefined}>
      <button aria-pressed={sort === key} onClick={() => setSort(key)}>
        {label}
      </button>
    </th>
  )

  return (
    <>
      <div className="scroll" role="region" aria-label="Avisos observados" tabIndex={0}>
        <table className="listings">
          <thead>
            <tr>
              <th scope="col">Aviso</th>
              {header('price', 'Precio pedido', 'ascending')}
              {header('year', 'Año', 'descending')}
              {header('mileage', 'Kilometraje', 'ascending')}
              <th scope="col">Fuente y fecha</th>
              <th scope="col">A tener en cuenta</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((item) => (
              <tr key={item.id}>
                <th scope="row">
                  {nameOf(item)}
                  {item.title && <div className="note">“{item.title}”</div>}
                  {item.location && <div className="note">{item.location}</div>}
                </th>
                <td className="price">
                  {item.currency} {number.format(item.price)}
                  {'price_usd' in item && item.price_usd != null && (
                    <div className="note">≈ USD {number.format(item.price_usd)} con tu cotización</div>
                  )}
                  {'fit' in item && FITS[item.fit] && (
                    <div className={`note fit ${item.fit}`}>{FITS[item.fit]}</div>
                  )}
                </td>
                <td>{item.year ?? <span className="unknown">sin dato</span>}</td>
                <td>
                  {item.mileage_km === null ? (
                    <span className="unknown">sin dato</span>
                  ) : (
                    `${number.format(item.mileage_km)} km`
                  )}
                </td>
                <td>
                  <SourceLink listing={item} />
                  <div className="note">Observado el {formatDate(item.observed_at)}</div>
                  <div className="note">
                    {item.confidence && `Confianza ${CONFIDENCE[item.confidence]} · `}
                    {item.reviewed ? 'revisado' : 'sin revisión humana'}
                  </div>
                </td>
                <td>
                  <ul className="note">
                    {item.warnings.map((warning) => (
                      <li key={warning}>{warning}</li>
                    ))}
                    <li>Versión exacta sin confirmar</li>
                  </ul>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.length < items.length && (
        <button onClick={() => setAll(true)}>Ver los {items.length} avisos</button>
      )}
    </>
  )
}
