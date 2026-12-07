import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, keepPreviousData } from '@tanstack/react-query'
import { globalSearch } from '../api'
import { formatCurrency, formatDate } from '../lib/utils'

const PAGES = [
  { label: 'Accueil', path: '/', words: 'accueil à faire home' },
  { label: 'Factures à payer', path: '/invoices?status=unpaid', words: 'factures payer impayées' },
  { label: 'Factures en retard', path: '/invoices?status=overdue', words: 'factures retard échues' },
  { label: 'Colis en cours', path: '/colis', words: 'colis suivi tracking awb' },
  { label: 'Colis livrés', path: '/colis?view=delivered', words: 'colis livrés delivered' },
  { label: 'Colis par client', path: '/colis?view=clients', words: 'colis clients envois' },
  { label: 'Envois à rapprocher (FRET / DDQ)', path: '/colis?view=pending', words: 'rapprocher rapprochement matching orphelines fret ddq attente envois' },
  { label: 'Suivi détaillé', path: '/tracking', words: 'suivi tracking détaillé ajouter awb' },
  { label: 'Expéditions', path: '/shipments', words: 'expéditions shipments colis' },
  { label: 'Envois clients', path: '/outgoing', words: 'envois clients outgoing colis' },
  { label: 'Comptes', path: '/accounting', words: 'comptes comptabilité accounting' },
  { label: 'Réglages', path: '/settings', words: 'réglages paramètres synchronisation notifications' },
]

const STATUS_LABEL = {
  paid: 'Payée',
  unpaid: 'À payer',
  overdue: 'En retard',
  pending: 'En attente',
  in_transit: 'En transit',
  out_for_delivery: 'En livraison',
  delivered: 'Livré',
  exception: 'Incident',
}

const norm = (s) => (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()

/** Open with Ctrl+K / ⌘K anywhere, or with the header search button. */
export function useCommandPalette() {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  return [open, setOpen]
}

function CommandPalette({ open, onClose }) {
  const navigate = useNavigate()
  const input = useRef(null)
  const [text, setText] = useState('')
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)

  useEffect(() => {
    if (open) {
      setText('')
      setQuery('')
      setActive(0)
    }
  }, [open])

  useEffect(() => {
    const t = setTimeout(() => setQuery(text.trim()), 200)
    return () => clearTimeout(t)
  }, [text])

  const { data, isFetching } = useQuery({
    queryKey: ['global-search', query],
    queryFn: () => globalSearch(query),
    enabled: open && query.length >= 2,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  })

  const items = useMemo(() => {
    const q = norm(text.trim())
    const pages = PAGES.filter((p) => !q || norm(p.label + ' ' + p.words).includes(q)).map((p) => ({
      key: `page:${p.path}`,
      group: 'Aller à',
      title: p.label,
      path: p.path,
    }))
    if (query.length < 2 || !data) return pages
    const invoices = data.invoices.map((i) => ({
      key: `inv:${i.type}:${i.id}`,
      group: 'Factures',
      title: i.invoice_number,
      badge: i.type === 'fret' ? 'FRET' : 'DDQ',
      meta: [formatCurrency(i.amount), STATUS_LABEL[i.status] || i.status, i.invoice_date && formatDate(i.invoice_date), i.awb_number && `AWB ${i.awb_number}`].filter(Boolean).join(' · '),
      path: `/invoices/${i.type}/${i.id}?status=all`,
    }))
    const parcels = data.parcels.map((p) => ({
      key: `parcel:${p.source}:${p.id}`,
      group: 'Colis',
      title: p.awb_number,
      badge: p.shipment_type === 'outgoing' ? 'Envoi' : 'Arrivée',
      meta: [p.label, STATUS_LABEL[p.tracking_status] || p.tracking_status].filter(Boolean).join(' · '),
      path: p.source === 'shipment'
        ? `${p.shipment_type === 'outgoing' ? '/outgoing' : '/shipments'}?search=${encodeURIComponent(p.awb_number)}`
        : `/colis?awb=${encodeURIComponent(p.awb_number)}`,
    }))
    return [...invoices, ...parcels, ...pages]
  }, [data, query, text])

  useEffect(() => setActive(0), [items.length])

  if (!open) return null

  const go = (item) => {
    if (!item) return
    onClose()
    navigate(item.path)
  }

  const onKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((a) => Math.min(a + 1, items.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((a) => Math.max(a - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      go(items[active])
    } else if (e.key === 'Escape') {
      // Do not let the screen below (e.g. the invoice panel) close too
      e.stopPropagation()
      onClose()
    }
  }

  const searched = query.length >= 2 && data
  const noMatch = searched && data.invoices.length === 0 && data.parcels.length === 0
  let lastGroup = null

  return (
    <div className="fixed inset-0 z-[55] flex items-start justify-center bg-gray-900/45 px-3 pt-[12vh] no-print" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Recherche"
        className="w-full max-w-xl overflow-hidden rounded-2xl bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 border-b border-gray-100 px-4">
          <svg className="h-5 w-5 shrink-0 text-gray-400" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-4.35-4.35M17 11a6 6 0 11-12 0 6 6 0 0112 0z" />
          </svg>
          <input
            ref={input}
            autoFocus
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Facture, AWB, client, page…"
            className="h-14 flex-1 bg-transparent text-base outline-none focus-visible:ring-0 focus-visible:ring-offset-0 border-0 placeholder:text-gray-400"
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-results"
            aria-activedescendant={items[active] ? `palette-${active}` : undefined}
          />
          {isFetching && <span className="h-4 w-4 rounded-full border-2 border-gray-300 border-t-dhl-red animate-spin" aria-hidden="true" />}
          <kbd className="hidden sm:inline rounded border border-gray-200 px-1.5 py-0.5 text-xs text-gray-500">Échap</kbd>
        </div>

        <ul id="palette-results" role="listbox" className="max-h-[60vh] overflow-y-auto py-2">
          {noMatch && (
            <li className="px-4 py-3 text-sm text-gray-500">Aucune facture ni colis pour « {query} ».</li>
          )}
          {items.map((item, i) => {
            const header = item.group !== lastGroup ? item.group : null
            lastGroup = item.group
            return (
              <li key={item.key} role="presentation">
                {header && <div className="px-4 pb-1 pt-3 text-xs font-semibold uppercase tracking-wide text-gray-400">{header}</div>}
                <div
                  id={`palette-${i}`}
                  role="option"
                  aria-selected={i === active}
                  onMouseMove={() => setActive(i)}
                  onClick={() => go(item)}
                  className={`mx-2 flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2.5 ${i === active ? 'bg-yellow-50 ring-1 ring-dhl-yellow' : ''}`}
                >
                  {item.badge && (
                    <span className="w-14 shrink-0 rounded bg-gray-100 px-1.5 py-0.5 text-center text-[11px] font-semibold text-gray-600">{item.badge}</span>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-gray-900">{item.title}</div>
                    {item.meta && <div className="truncate text-xs text-gray-500">{item.meta}</div>}
                  </div>
                  {i === active && <span className="hidden sm:inline text-xs text-gray-400">Entrée</span>}
                </div>
              </li>
            )
          })}
        </ul>
        <div className="hidden sm:flex items-center gap-4 border-t border-gray-100 px-4 py-2 text-xs text-gray-400">
          <span>↑ ↓ pour choisir</span>
          <span>Entrée pour ouvrir</span>
          <span className="ml-auto">Ctrl K pour rouvrir</span>
        </div>
      </div>
    </div>
  )
}

export default CommandPalette
