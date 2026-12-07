import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchParcels, fetchTrackedShipment, refreshTrackedShipment, uploadTrackingReceipt } from '../api'
import { formatCurrency, formatDate, formatDateTime } from '../lib/utils'
import { toast } from '../lib/feedback'
import { SkeletonList } from './ui'

const VIEWS = [
  ['active', 'En cours'],
  ['delivered', 'Livrés'],
  ['clients', 'Par client'],
]

const STEPS = ['Pris en charge', 'En transit', 'Douane / livraison', 'Livré']

const STATUS_TEXT = {
  pending: 'En attente de prise en charge',
  in_transit: 'En transit',
  out_for_delivery: 'En cours de livraison',
  delivered: 'Livré',
  exception: 'Incident',
}

const INVOICE_STATUS = {
  paid: ['Payée', 'bg-emerald-100 text-emerald-800'],
  overdue: ['En retard', 'bg-red-100 text-red-800'],
  unpaid: ['À payer', 'bg-amber-100 text-amber-900'],
}

// Same rule as the server (routers/parcels.py): customs or incident = blocked
const CUSTOMS_WORDS = ['custom', 'douane', 'clearance', 'dédouan']
function progress(p) {
  const text = `${p.tracking_status_detail || ''} ${p.tracking_location || ''}`.toLowerCase()
  const blocked = p.tracking_status === 'exception' || (p.tracking_status !== 'delivered' && CUSTOMS_WORDS.some((w) => text.includes(w)))
  const step = p.tracking_status === 'delivered' ? 4 : blocked || p.tracking_status === 'out_for_delivery' ? 3 : p.tracking_status === 'in_transit' ? 2 : 1
  return { step, blocked }
}

const kindLabel = (p) => (p.shipment_type === 'outgoing' ? 'Envoi' : 'Réception')
const title = (p) => p.label || p.counterpart_name || `AWB ${p.awb_number}`
const where = (p) => [STATUS_TEXT[p.tracking_status] || p.tracking_status_detail || 'Statut inconnu', p.tracking_location].filter(Boolean).join(' · ')

function Steps({ step, blocked, labels = false }) {
  return (
    <ol className={labels ? 'grid grid-cols-4 gap-1.5 text-xs' : 'flex gap-1'} aria-label={`Étape ${step} sur 4${blocked ? ', bloqué' : ''}`}>
      {STEPS.map((label, i) => {
        const n = i + 1
        const color = n < step || (n === step && !blocked) ? 'bg-gray-900' : n === step && blocked ? 'bg-dhl-red' : 'bg-gray-200'
        return (
          <li key={label} className={labels ? 'flex flex-col gap-1.5' : 'flex-1'}>
            <span className={`block h-1 rounded-full ${color}`} />
            {labels && (
              <span className={n === step && blocked ? 'font-semibold text-red-700' : n > step ? 'text-gray-500' : ''}>{label}</span>
            )}
          </li>
        )
      })}
    </ol>
  )
}

function InvoiceChips({ invoices }) {
  if (!invoices.length) {
    return <span className="text-xs rounded-md bg-gray-100 px-2 py-0.5 text-gray-600">Pas encore de facture</span>
  }
  return invoices.map((inv) => (
    <span key={`${inv.type}-${inv.id}`} className={`text-xs rounded-md px-2 py-0.5 ${inv.status === 'paid' ? 'bg-emerald-50 text-emerald-800' : 'bg-gray-100 text-gray-700'}`}>
      {inv.type === 'fret' ? 'FRET' : 'DDQ'} {inv.invoice_number}
    </span>
  ))
}

function ParcelCard({ parcel, selected, onOpen }) {
  const right = parcel.blocked
    ? <span className="font-semibold text-red-700">bloqué</span>
    : parcel.tracking_status === 'delivered'
      ? `livré ${formatDate(parcel.actual_delivery)}`
      : parcel.estimated_delivery
        ? `prévu ${formatDate(parcel.estimated_delivery, { weekday: 'short', day: 'numeric', month: 'short', year: undefined })}`
        : parcel.quote_amount_usd ? `devis ${formatCurrency(parcel.quote_amount_usd, 'USD')}` : ''
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-pressed={selected}
      className={`text-left bg-white rounded-2xl p-4 flex flex-col gap-2.5 hover:border-gray-400 ${
        selected || parcel.blocked ? 'border-2 border-gray-900 p-[15px]' : 'border border-gray-200'
      }`}
    >
      <div className="flex justify-between gap-2 text-xs text-gray-500">
        <span className="truncate">{kindLabel(parcel)} · AWB {parcel.awb_number}</span>
        <span className="whitespace-nowrap">{right}</span>
      </div>
      <span className="text-base font-semibold text-gray-900 truncate">{title(parcel)}</span>
      <Steps step={parcel.step} blocked={parcel.blocked} />
      <span className="text-sm text-gray-600 truncate">{where(parcel)}</span>
      <div className="flex flex-wrap gap-1.5"><InvoiceChips invoices={parcel.invoices} /></div>
    </button>
  )
}

function ParcelPanel({ id, onClose }) {
  const queryClient = useQueryClient()
  const fileInput = useRef(null)
  const { data: p, isLoading, error, refetch } = useQuery({ queryKey: ['tracked-shipment', id], queryFn: () => fetchTrackedShipment(id) })

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const refresh = useMutation({
    mutationFn: () => refreshTrackedShipment(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tracked-shipment', id] })
      queryClient.invalidateQueries({ queryKey: ['parcels'] })
      toast.success('Suivi actualisé')
    },
    onError: (e) => toast.error(`Actualisation impossible : ${e.message}`),
  })
  const upload = useMutation({
    mutationFn: (file) => uploadTrackingReceipt(id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tracked-shipment', id] })
      toast.success('Reçu ajouté')
    },
    onError: (e) => toast.error(`Reçu non ajouté : ${e.message}`),
  })

  const invoices = p ? [p.fret_invoice && { ...p.fret_invoice, type: 'fret' }, p.fddq_invoice && { ...p.fddq_invoice, type: 'fddq' }].filter(Boolean) : []
  const { step, blocked } = p ? progress(p) : { step: 1, blocked: false }

  return (
    <>
      <div className="fixed inset-0 z-40 bg-gray-900/20 hidden lg:block no-print" onClick={onClose} />
      <aside aria-label="Détail du colis" className="fixed z-50 inset-0 lg:inset-y-0 lg:left-auto lg:right-0 lg:w-[480px] bg-white lg:border-l border-gray-200 shadow-2xl overflow-y-auto">
        {error ? (
          <div className="p-5 flex flex-col gap-4">
            <div className="flex justify-end">
              <button onClick={onClose} aria-label="Fermer le panneau" className="h-9 w-9 rounded-lg bg-gray-100 hover:bg-gray-200 flex items-center justify-center">✕</button>
            </div>
            <p className="text-sm text-gray-700">Ce colis n’a pas pu être chargé : {error.message}</p>
            <div className="flex gap-2">
              <button onClick={() => refetch()} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Réessayer</button>
              <button onClick={onClose} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Fermer</button>
            </div>
          </div>
        ) : isLoading || !p ? (
          <div className="p-5 flex flex-col gap-3">
            <div className="flex justify-end">
              <button onClick={onClose} aria-label="Fermer le panneau" className="h-9 w-9 rounded-lg bg-gray-100 hover:bg-gray-200 flex items-center justify-center">✕</button>
            </div>
            <SkeletonList items={4} />
          </div>
        ) : (
          <>
            <div className="p-5 border-b border-gray-200 flex flex-col gap-3">
              <div className="flex justify-between items-start gap-3">
                <div className="min-w-0">
                  <p className="text-xs text-gray-500">AWB {p.awb_number} · {kindLabel(p)}</p>
                  <h2 className="text-xl font-bold text-gray-900 truncate">{title(p)}</h2>
                  {p.counterpart_name && p.label && <p className="text-sm text-gray-600">{p.counterpart_name}</p>}
                </div>
                <button onClick={onClose} aria-label="Fermer le panneau" className="h-9 w-9 shrink-0 rounded-lg bg-gray-100 hover:bg-gray-200 flex items-center justify-center">✕</button>
              </div>
              <Steps step={step} blocked={blocked} labels />
              <p className="text-sm text-gray-600">{[p.tracking_status_detail, p.tracking_location].filter(Boolean).join(' · ') || STATUS_TEXT[p.tracking_status]}</p>
              <div className="flex flex-wrap gap-2">
                <button onClick={() => refresh.mutate()} disabled={refresh.isPending} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50 disabled:opacity-60">
                  {refresh.isPending ? 'Actualisation…' : 'Actualiser le suivi'}
                </button>
                <Link to={`/tracking?search=${encodeURIComponent(p.awb_number)}`} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50 inline-flex items-center">
                  Modifier
                </Link>
              </div>
            </div>

            <section className="p-5 border-b border-gray-200">
              <h3 className="text-sm font-semibold text-gray-500 mb-2">Historique</h3>
              {p.events?.length ? (
                <dl className="grid grid-cols-[7.5rem_1fr] gap-x-3 gap-y-2 text-sm">
                  {p.events.slice(0, 12).map((e) => (
                    <div key={e.id} className="contents">
                      <dt className="text-gray-500">{formatDateTime(e.timestamp)}</dt>
                      <dd>{[e.description || e.status, e.location].filter(Boolean).join(', ')}</dd>
                    </div>
                  ))}
                </dl>
              ) : <p className="text-sm text-gray-500">Pas encore d’événement de suivi.</p>}
            </section>

            <section className="p-5 border-b border-gray-200">
              <h3 className="text-sm font-semibold text-gray-500 mb-2">Factures liées</h3>
              {invoices.length ? invoices.map((inv) => {
                const [label, cls] = INVOICE_STATUS[inv.status] || [inv.status, 'bg-gray-100 text-gray-700']
                return (
                  <Link key={inv.type} to={`/invoices/${inv.type}/${inv.id}?status=all`} className="flex justify-between items-center gap-3 py-1.5 text-sm hover:text-dhl-red">
                    <span>{inv.invoice_number} · {inv.type === 'fret' ? 'FRET' : 'DDQ'}{inv.amount != null && ` · ${formatCurrency(inv.amount)}`}</span>
                    <span className={`text-xs rounded-full px-2 py-0.5 ${cls}`}>{label}</span>
                  </Link>
                )
              }) : <p className="text-sm text-gray-500">Aucune facture rattachée pour l’instant. Elles le seront à la prochaine synchronisation.</p>}
            </section>

            <section className="p-5 flex justify-between items-center gap-3">
              <div>
                <h3 className="text-sm font-semibold text-gray-500">Reçu DHL</h3>
                <p className="text-sm text-gray-600">{p.receipt_pdf_path ? 'Reçu enregistré' : 'Pas de reçu'}</p>
              </div>
              {p.receipt_pdf_path ? (
                <a href={`/api/tracking/${p.id}/receipt`} target="_blank" rel="noreferrer" className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50 inline-flex items-center">Ouvrir</a>
              ) : (
                <>
                  <input ref={fileInput} type="file" accept="application/pdf" className="hidden" onChange={(e) => e.target.files[0] && upload.mutate(e.target.files[0])} />
                  <button onClick={() => fileInput.current?.click()} disabled={upload.isPending} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">
                    {upload.isPending ? 'Envoi…' : 'Ajouter'}
                  </button>
                </>
              )}
            </section>
          </>
        )}
      </aside>
    </>
  )
}

function ClientGroups({ groups, onOpen, onSearch }) {
  if (!groups.length) return <Empty text="Aucun colis." />
  return (
    <div className="flex flex-col gap-3">
      {groups.map((g) => (
        <section key={g.name} className="bg-white border border-gray-200 rounded-2xl">
          <header className="flex flex-wrap justify-between items-baseline gap-2 px-4 py-3 border-b border-gray-100">
            <h2 className="font-semibold text-gray-900">{g.name}</h2>
            <span className="text-sm text-gray-500">
              {g.count} colis{g.active ? ` · ${g.active} en cours` : ''}{g.quote_usd ? ` · devis ${formatCurrency(g.quote_usd, 'USD')}` : ''}
            </span>
          </header>
          <ul>
            {g.parcels.map((p) => (
              <li key={p.id}>
                <button type="button" onClick={() => onOpen(p.id)} className="w-full text-left flex items-center gap-3 px-4 py-2.5 hover:bg-gray-50">
                  <span className="w-24 shrink-0 text-xs text-gray-500">{kindLabel(p)}</span>
                  <span className="flex-1 min-w-0 truncate text-sm">
                    <span className="font-medium">{p.awb_number}</span>
                    {p.label && p.label !== g.name && <span className="text-gray-500"> · {p.label}</span>}
                  </span>
                  <span className={`text-xs ${p.blocked ? 'font-semibold text-red-700' : 'text-gray-500'}`}>
                    {p.blocked ? 'bloqué' : STATUS_TEXT[p.tracking_status] || ''}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {g.count > g.parcels.length && (
            <button type="button" onClick={() => onSearch(g.name)} className="w-full text-left px-4 py-2.5 text-sm font-medium text-gray-600 hover:bg-gray-50 border-t border-gray-100">
              + {g.count - g.parcels.length} autres colis de ce client
            </button>
          )}
        </section>
      ))}
    </div>
  )
}

function Empty({ text }) {
  return <div className="bg-white border border-gray-200 rounded-2xl p-8 text-center text-gray-500">{text}</div>
}

/**
 * Colis: every tracked parcel in one place, with its progress and its
 * invoices. En cours puts blocked parcels (douane, incident) first.
 */
function Colis() {
  const [params, setParams] = useSearchParams()
  const view = params.get('view') || 'active'
  const openId = params.get('id')
  const [text, setText] = useState(params.get('search') || '')
  const search = params.get('search') || ''

  useEffect(() => {
    const t = setTimeout(() => {
      if (text.trim() === search) return
      const next = new URLSearchParams(params)
      text.trim() ? next.set('search', text.trim()) : next.delete('search')
      setParams(next, { replace: true })
    }, 300)
    return () => clearTimeout(t)
  }, [text]) // eslint-disable-line react-hooks/exhaustive-deps

  const { data, isLoading, error } = useQuery({
    queryKey: ['parcels', view, search],
    queryFn: () => fetchParcels({ view, search }),
  })

  const setParam = (key, value) => {
    const next = new URLSearchParams(params)
    value ? next.set(key, value) : next.delete(key)
    if (key === 'view') next.delete('id')
    setParams(next)
  }

  return (
    <>
      <div className="space-y-4">
        <div className="flex flex-wrap justify-between items-center gap-3">
          <h1 className="text-2xl md:text-3xl font-bold tracking-tight text-gray-900">Colis</h1>
          <div className="flex gap-2">
            <Link to="/tracking?import=1" className="h-10 px-3 rounded-lg border border-gray-200 bg-white text-sm font-medium hover:bg-gray-50 inline-flex items-center">Importer un reçu DHL</Link>
            <Link to="/tracking?add=1" className="h-10 px-4 rounded-lg bg-gray-900 text-white text-sm font-semibold hover:bg-gray-800 inline-flex items-center">+ Suivre un AWB</Link>
          </div>
        </div>

        <div className="flex flex-wrap items-end justify-between gap-3 border-b border-gray-200">
          <div role="tablist" aria-label="Vue" className="flex gap-6">
            {VIEWS.map(([key, label]) => {
              const count = key === 'clients' ? null : data?.counts?.[key]
              return (
                <button
                  key={key}
                  role="tab"
                  aria-selected={view === key}
                  onClick={() => setParam('view', key === 'active' ? '' : key)}
                  className={`-mb-px border-b-2 py-2.5 text-sm flex items-center gap-2 ${view === key ? 'border-gray-900 font-semibold text-gray-900' : 'border-transparent font-medium text-gray-600 hover:text-gray-900'}`}
                >
                  {label}
                  {count != null && (
                    <span className={`text-xs rounded-full px-1.5 ${view === key ? 'bg-gray-900 text-white' : 'bg-gray-100 text-gray-600'}`}>{count}</span>
                  )}
                </button>
              )
            })}
          </div>
          <nav aria-label="Vues détaillées" className="hidden md:flex gap-3 pb-2.5 text-xs text-gray-500">
            <Link to="/tracking" className="hover:text-gray-900">Suivi détaillé</Link>
            <Link to="/shipments" className="hover:text-gray-900">Expéditions</Link>
            <Link to="/outgoing" className="hover:text-gray-900">Envois clients</Link>
          </nav>
        </div>

        <input
          type="search"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="AWB, libellé, client…"
          className="input w-full md:max-w-sm"
          aria-label="Rechercher un colis"
        />

        {isLoading ? (
          <SkeletonList items={4} />
        ) : error ? (
          <Empty text={`Impossible de charger les colis : ${error.message}`} />
        ) : view === 'clients' ? (
          <ClientGroups groups={data.groups} onOpen={(id) => setParam('id', String(id))} onSearch={setText} />
        ) : data.items.length === 0 ? (
          <Empty text={view === 'active' ? 'Aucun colis en cours.' : 'Aucun colis livré.'} />
        ) : (
          <div className="grid gap-3 grid-cols-[repeat(auto-fill,minmax(min(300px,100%),1fr))]">
            {data.items.map((p) => (
              <ParcelCard key={p.id} parcel={p} selected={String(p.id) === openId} onOpen={() => setParam('id', String(p.id))} />
            ))}
          </div>
        )}

        <nav aria-label="Vues détaillées" className="md:hidden flex gap-4 text-sm text-gray-500 pt-2">
          <Link to="/tracking">Suivi détaillé</Link>
          <Link to="/shipments">Expéditions</Link>
          <Link to="/outgoing">Envois clients</Link>
        </nav>
      </div>
      {openId && <ParcelPanel key={openId} id={openId} onClose={() => setParam('id', '')} />}
    </>
  )
}

export default Colis
