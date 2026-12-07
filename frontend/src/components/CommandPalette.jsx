import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, keepPreviousData } from '@tanstack/react-query'
import { globalSearch } from '../api'
import { formatCurrency } from '../lib/utils'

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
  paid: 'payée',
  unpaid: 'à payer',
  overdue: 'en retard',
  pending: 'en attente',
  in_transit: 'en transit',
  out_for_delivery: 'en livraison',
  delivered: 'livré',
  exception: 'incident',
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

const ICON = {
  Colis: ['M3 7l9-4 9 4v10l-9 4-9-4z', 'M3 7l9 4 9-4M12 11v10'],
  Factures: ['M6 3h9l4 4v14H6z', 'M9 12h7M9 16h7'],
  Clients: ['M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1', 'M9 10a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7z', 'M22 19v-1a4 4 0 0 0-3-3.9M16 3.1a3.5 3.5 0 0 1 0 6.8'],
  'Aller à': ['M5 12h14M13 6l6 6-6 6'],
}

function GroupIcon({ group }) {
  return (
    <span className="w-8 h-8 shrink-0 rounded-[8px] bg-white border border-gray-200 flex items-center justify-center">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#4B5563" strokeWidth={2} aria-hidden="true">
        {(ICON[group] || ICON['Aller à']).map((d) => <path key={d} d={d} />)}
      </svg>
    </span>
  )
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

  const searched = query.length >= 2 && !!data

  const items = useMemo(() => {
    const q = norm(text.trim())
    const pages = PAGES.filter((p) => !q || norm(p.label + ' ' + p.words).includes(q)).map((p) => ({
      key: `page:${p.path}`,
      group: 'Aller à',
      title: p.label,
      path: p.path,
    }))
    if (!searched) return pages
    const parcels = data.parcels.map((p) => {
      const where = [p.detail || STATUS_LABEL[p.tracking_status], p.location].filter(Boolean)
      return {
        key: `parcel:${p.source}:${p.id}`,
        group: 'Colis',
        title: p.label ? `AWB ${p.awb_number} · ${p.label}` : `AWB ${p.awb_number}`,
        mobileTitle: `AWB ${p.awb_number}`,
        meta: where.join(' · ') || (p.shipment_type === 'outgoing' ? 'Envoi' : 'Réception'),
        mobileMeta: [p.label, where[0]].filter(Boolean).join(' · '),
        path: `/colis?awb=${encodeURIComponent(p.awb_number)}`,
      }
    })
    const invoices = data.invoices.map((i) => {
      const kind = i.type === 'fret' ? 'FRET' : 'DDQ'
      const status = STATUS_LABEL[i.status] || i.status
      const awb = i.awb_number && (i.type === 'fret' ? `contient l'AWB ${i.awb_number}` : `AWB ${i.awb_number}`)
      return {
        key: `inv:${i.type}:${i.id}`,
        group: 'Factures',
        title: `${i.invoice_number} · ${formatCurrency(i.amount)}`,
        meta: [kind, awb, status].filter(Boolean).join(' · '),
        mobileMeta: [kind, status].filter(Boolean).join(' · '),
        path: `/invoices/${i.type}/${i.id}?status=all`,
      }
    })
    const clients = (data.clients || []).map((c) => ({
      key: `client:${c.name}`,
      group: 'Clients',
      title: c.name,
      meta: `${c.count} envoi${c.count > 1 ? 's' : ''}`,
      path: `/colis?view=clients&search=${encodeURIComponent(c.name)}`,
    }))
    return [...parcels, ...invoices, ...clients, ...pages]
  }, [data, searched, text])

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

  const noMatch = searched && data.invoices.length === 0 && data.parcels.length === 0 && !(data.clients || []).length
  const groups = []
  items.forEach((item, i) => {
    const last = groups[groups.length - 1]
    if (last && last.name === item.group) last.items.push([item, i])
    else groups.push({ name: item.group, items: [[item, i]] })
  })
  if (searched && !noMatch && !groups.some((g) => g.name === 'Clients')) {
    const at = groups.findIndex((g) => g.name === 'Aller à')
    groups.splice(at < 0 ? groups.length : at, 0, { name: 'Clients', items: [], empty: 'Aucun client ne correspond' })
  }

  return (
    <div
      className="fixed inset-0 z-[55] flex items-start justify-center bg-gray-50 md:bg-[rgba(17,24,39,0.45)] md:px-4 md:pt-[72px] md:pb-8 no-print"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Recherche"
        className="w-full h-full md:h-auto md:max-h-[calc(100dvh-104px)] md:w-[640px] flex flex-col bg-gray-50 md:bg-white md:rounded-[16px] md:shadow-[0_20px_50px_rgba(17,24,39,0.25)] overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Search field: own bar on phones, header row on desktop */}
        <div className="shrink-0 bg-white border-t-4 border-t-dhl-yellow md:border-t-0 border-b border-gray-200 px-4 py-4 md:py-[14px] flex items-center gap-2.5 safe-top">
          <div className="flex-1 flex items-center gap-2.5 h-11 md:h-auto px-3 md:px-0 rounded-[12px] md:rounded-none bg-gray-100 md:bg-transparent">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#6B7280" strokeWidth={2} aria-hidden="true" className="shrink-0"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
            <input
              ref={input}
              autoFocus
              type="search"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKeyDown}
              placeholder="Facture, AWB, client…"
              aria-label="Rechercher"
              className="flex-1 min-w-0 bg-transparent border-0 p-0 text-[17px] text-gray-900 outline-none focus-visible:ring-0 focus-visible:ring-offset-0 placeholder:text-gray-400 [&::-webkit-search-cancel-button]:hidden"
              role="combobox"
              aria-expanded="true"
              aria-controls="palette-results"
              aria-activedescendant={items[active] ? `palette-${active}` : undefined}
            />
            {isFetching && <span className="h-4 w-4 rounded-full border-2 border-gray-300 border-t-gray-900 animate-spin" aria-hidden="true" />}
          </div>
          <kbd className="hidden md:inline text-[11px] text-gray-500 border border-gray-200 rounded-[4px] px-[5px] py-px font-sans">Échap</kbd>
          <button type="button" onClick={onClose} className="md:hidden h-11 px-1 bg-transparent border-0 text-[15px] font-medium text-gray-900">Annuler</button>
        </div>

        <ul id="palette-results" role="listbox" className="flex-1 min-h-0 overflow-y-auto m-0 list-none p-0 md:px-2 md:pt-1 md:pb-2">
          {noMatch && (
            <li className="px-4 py-4 text-[13px] text-gray-500">Aucune facture, aucun colis ni client pour « {query} ».</li>
          )}
          {groups.map((g) => (
            <li key={g.name} role="presentation">
              <div className="px-4 pt-[18px] md:pt-3 pb-2 md:pb-1 text-[11px] font-semibold tracking-[0.04em] uppercase text-gray-500">{g.name}</div>
              {g.empty && <div className="px-4 pt-2 pb-3 text-[13px] text-gray-500">{g.empty}</div>}
              <ul className="m-0 p-0 list-none">
                {g.items.map(([item, i]) => (
                  <li
                    key={item.key}
                    id={`palette-${i}`}
                    role="option"
                    aria-selected={i === active}
                    onMouseMove={() => setActive(i)}
                    onClick={() => go(item)}
                    className={`cursor-pointer flex items-center gap-3 px-4 py-[14px] md:py-2.5 md:rounded-[8px] border-t border-gray-200 md:border-t-0 ${i === active ? 'md:bg-gray-100' : ''}`}
                  >
                    <span className="hidden md:flex"><GroupIcon group={item.group} /></span>
                    <span className="flex-1 min-w-0 flex flex-col">
                      <span className="truncate text-[15px] md:text-[14px] font-semibold text-gray-900">
                        <span className="md:hidden">{item.mobileTitle || item.title}</span>
                        <span className="hidden md:inline">{item.title}</span>
                      </span>
                      {item.meta && (
                        <span className="truncate text-[13px] md:text-[12px] text-gray-500">
                          <span className="md:hidden">{item.mobileMeta || item.meta}</span>
                          <span className="hidden md:inline">{item.meta}</span>
                        </span>
                      )}
                    </span>
                    {i === active && <span className="hidden md:inline text-[11px] text-gray-500">Entrée</span>}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
        <div className="hidden md:flex shrink-0 gap-4 border-t border-gray-200 px-4 py-2.5 text-[12px] text-gray-500">
          <span>↑ ↓ pour choisir</span>
          <span>Entrée pour ouvrir</span>
          <span>Cherche dans les numéros de facture, AWB et clients</span>
        </div>
      </div>
    </div>
  )
}

export default CommandPalette
