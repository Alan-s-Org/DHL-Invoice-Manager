import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchEnvoi, fetchEnvois, fetchParcels, fetchTrackedShipment, refreshTrackedShipment, uploadTrackingReceipt } from '../api'
import { formatCurrency, formatDate, formatDateTime } from '../lib/utils'
import { toast } from '../lib/feedback'
import { SkeletonList } from './ui'

const VIEWS = [
  ['active', 'En cours'],
  ['delivered', 'Livrés'],
  ['pending', 'À rapprocher'],
  ['clients', 'Par client'],
]

const EMPTY_TEXT = {
  active: 'Aucun colis en route.',
  delivered: 'Aucun envoi.',
  pending: 'Rien à rapprocher : chaque DDQ a sa FRET.',
}

const PAGE = 60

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

const STATUS_LABEL = { paid: 'payée', overdue: 'en retard', unpaid: 'à payer' }
const envoiKind = (e) => (e.direction === 'outgoing' ? 'Envoi' : 'Réception')
const envoiTitle = (e) => e.name || e.counterpart || `AWB ${e.awb_number}`

/** One chip per invoice side: the invoice itself, or what is still awaited. */
function MatchChips({ envoi }) {
  const { match } = envoi
  const chips = []
  const invoiceChip = (kind, inv) => {
    const paid = inv.status === 'paid'
    chips.push(
      <span key={`${kind}-${inv.invoice_number}`} className={`text-xs rounded-md px-2 py-0.5 ${paid ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900'}`}>
        {kind} {inv.invoice_number}{paid ? '' : ` · ${STATUS_LABEL[inv.status] || inv.status}`}
      </span>,
    )
  }
  const waitingChip = (kind) => chips.push(
    <span key={`${kind}-waiting`} className={`text-xs rounded-md px-2 py-0.5 ${match.pending ? 'bg-white border border-amber-400 text-amber-900 font-medium' : 'bg-gray-100 text-gray-700'}`}>
      {kind} en attente
    </span>,
  )
  envoi.fret.forEach((inv) => invoiceChip(inv.is_credit_note ? 'Avoir' : 'FRET', inv))
  if (match.fret === 'waiting') waitingChip('FRET')
  envoi.ddq.forEach((inv) => invoiceChip('DDQ', inv))
  if (match.ddq === 'waiting') waitingChip('DDQ')
  if (match.fret === 'none') chips.push(<span key="ddq-only" className="text-xs rounded-md px-2 py-0.5 bg-gray-100 text-gray-600">DDQ seule</span>)
  if (match.ddq === 'none' && envoi.direction === 'incoming') chips.push(<span key="no-ddq" className="text-xs rounded-md px-2 py-0.5 bg-gray-100 text-gray-500">Pas de DDQ</span>)
  return <div className="flex flex-wrap gap-1.5">{chips}</div>
}

function EnvoiCard({ envoi, selected, onOpen }) {
  const t = envoi.tracking
  const inTransit = t && !t.delivered
  const right = t?.blocked && inTransit
    ? <span className="font-semibold text-red-700">bloqué</span>
    : inTransit && t.estimated_delivery
      ? `prévu ${formatDate(t.estimated_delivery, { weekday: 'short', day: 'numeric', month: 'short', year: undefined })}`
      : envoi.date ? formatDate(envoi.date) : ''
  const line = inTransit
    ? [STATUS_TEXT[t.status] || t.detail || 'Statut inconnu', t.location].filter(Boolean).join(' · ')
    : [envoi.counterpart !== envoi.name && envoi.counterpart, envoi.route, envoi.total_eur ? formatCurrency(envoi.total_eur) : null].filter(Boolean).join(' · ')
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-pressed={selected}
      className={`text-left bg-white rounded-2xl p-4 flex flex-col gap-2.5 hover:border-gray-400 ${
        selected || (inTransit && t.blocked) ? 'border-2 border-gray-900 p-[15px]' : 'border border-gray-200'
      }`}
    >
      <div className="flex justify-between gap-2 text-xs text-gray-500">
        <span className="truncate">{envoiKind(envoi)} · AWB {envoi.awb_number}</span>
        <span className="whitespace-nowrap">{right}</span>
      </div>
      <span className="text-base font-semibold text-gray-900 truncate">{envoiTitle(envoi)}</span>
      {inTransit && <Steps step={t.step} blocked={t.blocked} />}
      {line && <span className="text-sm text-gray-600 truncate">{line}</span>}
      <MatchChips envoi={envoi} />
    </button>
  )
}

const PanelClose = ({ onClose }) => (
  <button onClick={onClose} aria-label="Fermer le panneau" className="h-9 w-9 shrink-0 rounded-lg bg-gray-100 hover:bg-gray-200 flex items-center justify-center">✕</button>
)

function InvoiceRow({ kind, inv }) {
  const [label, cls] = INVOICE_STATUS[inv.status] || [inv.status, 'bg-gray-100 text-gray-700']
  const type = kind === 'DDQ' ? 'fddq' : 'fret'
  const content = (
    <>
      <span>{inv.invoice_number} · {kind}{inv.amount_eur ? ` · ${formatCurrency(inv.amount_eur)}` : ''}</span>
      <span className={`text-xs rounded-full px-2 py-0.5 ${cls}`}>{label}</span>
    </>
  )
  return inv.id
    ? <Link to={`/invoices/${type}/${inv.id}?status=all`} className="flex justify-between items-center gap-3 py-1.5 text-sm hover:text-dhl-red">{content}</Link>
    : <div className="flex justify-between items-center gap-3 py-1.5 text-sm">{content}</div>
}

function WaitingRow({ kind, hint }) {
  return (
    <div className="py-1.5 text-sm">
      <div className="flex justify-between items-center gap-3">
        <span className="text-gray-600">{kind} en attente</span>
        <span className="text-xs rounded-full px-2 py-0.5 bg-gray-100 text-gray-600">pas encore reçue</span>
      </div>
      {hint && <p className="text-xs text-gray-500 mt-1">{hint}</p>}
    </div>
  )
}

/** Tracking part of the panel: progress, history, refresh, DHL receipt. */
function TrackingSections({ id }) {
  const queryClient = useQueryClient()
  const fileInput = useRef(null)
  const { data: p, isLoading, error, refetch } = useQuery({ queryKey: ['tracked-shipment', id], queryFn: () => fetchTrackedShipment(id) })
  const refresh = useMutation({
    mutationFn: () => refreshTrackedShipment(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tracked-shipment', id] })
      queryClient.invalidateQueries({ queryKey: ['envois'] })
      queryClient.invalidateQueries({ queryKey: ['envoi'] })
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

  if (error) {
    return (
      <section className="p-5 border-b border-gray-200 text-sm text-gray-700 flex flex-col gap-3">
        <p>Le suivi n’a pas pu être chargé : {error.message}</p>
        <button onClick={() => refetch()} className="self-start h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Réessayer</button>
      </section>
    )
  }
  if (isLoading || !p) return <div className="p-5 border-b border-gray-200"><SkeletonList items={2} /></div>
  const { step, blocked } = progress(p)
  return (
    <>
      <section className="p-5 border-b border-gray-200 flex flex-col gap-3">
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
      </section>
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
      <section className="p-5 border-b border-gray-200 flex justify-between items-center gap-3">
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
  )
}

/** Side panel for one envoi: its FRET and DDQ, then its tracking if followed. */
function EnvoiPanel({ awb, onClose }) {
  const { data: e, isLoading, error, refetch } = useQuery({ queryKey: ['envoi', awb], queryFn: () => fetchEnvoi(awb) })

  useEffect(() => {
    const onKey = (ev) => ev.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  let content
  if (error) {
    content = (
      <div className="p-5 flex flex-col gap-4">
        <div className="flex justify-end"><PanelClose onClose={onClose} /></div>
        <p className="text-sm text-gray-700">Cet envoi n’a pas pu être chargé : {error.message}</p>
        <div className="flex gap-2">
          <button onClick={() => refetch()} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Réessayer</button>
          <button onClick={onClose} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Fermer</button>
        </div>
      </div>
    )
  } else if (isLoading || !e) {
    content = (
      <div className="p-5 flex flex-col gap-3">
        <div className="flex justify-end"><PanelClose onClose={onClose} /></div>
        <SkeletonList items={4} />
      </div>
    )
  } else {
    const { match } = e
    content = (
      <>
        <div className="p-5 border-b border-gray-200 flex justify-between items-start gap-3">
          <div className="min-w-0">
            <p className="text-xs text-gray-500">AWB {e.awb_number} · {envoiKind(e)}{e.date ? ` · ${formatDate(e.date)}` : ''}</p>
            <h2 className="text-xl font-bold text-gray-900 truncate">{envoiTitle(e)}</h2>
            {(e.counterpart && e.counterpart !== e.name) || e.route
              ? <p className="text-sm text-gray-600">{[e.counterpart !== e.name && e.counterpart, e.route].filter(Boolean).join(' · ')}</p>
              : null}
          </div>
          <PanelClose onClose={onClose} />
        </div>

        <section className="p-5 border-b border-gray-200">
          <div className="flex justify-between items-baseline gap-3 mb-2">
            <h3 className="text-sm font-semibold text-gray-500">Factures de l’envoi</h3>
            {e.total_eur > 0 && <span className="text-sm text-gray-600">Total {formatCurrency(e.total_eur)}</span>}
          </div>
          {e.fret.map((inv) => <InvoiceRow key={inv.invoice_number} kind={inv.is_credit_note ? 'Avoir' : 'FRET'} inv={inv} />)}
          {match.fret === 'waiting' && (
            <WaitingRow kind="FRET" hint={e.ddq.length ? 'La FRET arrive souvent après la DDQ. Elle sera associée à cet envoi à la prochaine synchronisation.' : null} />
          )}
          {e.ddq.map((inv) => <InvoiceRow key={inv.invoice_number} kind="DDQ" inv={inv} />)}
          {match.ddq === 'waiting' && (
            <WaitingRow kind="DDQ" hint={e.fret.length ? 'Les droits et taxes (DDQ) sont facturés à part, souvent plus tard. Elle sera associée à la prochaine synchronisation.' : null} />
          )}
          {match.fret === 'none' && <p className="py-1.5 text-sm text-gray-500">DDQ seule : pas de FRET attendue pour cet envoi.</p>}
          {match.ddq === 'none' && e.direction === 'incoming' && <p className="py-1.5 text-sm text-gray-500">Pas de DDQ pour cet envoi.</p>}
          {e.shipment_id && (
            <Link to={`/shipments?search=${encodeURIComponent(e.awb_number)}`} className="mt-2 inline-block text-sm font-medium text-gray-600 hover:text-gray-900">
              Fiche complète de l’envoi (poids, coûts, notes) →
            </Link>
          )}
        </section>

        {e.tracking ? (
          <TrackingSections id={e.tracking.id} />
        ) : (
          <section className="p-5 flex justify-between items-center gap-3">
            <div>
              <h3 className="text-sm font-semibold text-gray-500">Suivi</h3>
              <p className="text-sm text-gray-600">Cet AWB n’est pas suivi.</p>
            </div>
            <Link to="/tracking?add=1" className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50 inline-flex items-center">Suivre</Link>
          </section>
        )}
      </>
    )
  }

  return (
    <>
      <div className="fixed inset-0 z-40 bg-gray-900/20 hidden lg:block no-print" onClick={onClose} />
      <aside aria-label="Détail de l’envoi" className="fixed z-50 inset-0 lg:inset-y-0 lg:left-auto lg:right-0 lg:w-[480px] bg-white lg:border-l border-gray-200 shadow-2xl overflow-y-auto">
        {content}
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
                <button type="button" onClick={() => onOpen(p.awb_number)} className="w-full text-left flex items-center gap-3 px-4 py-2.5 hover:bg-gray-50">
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
 * Colis: every envoi by AWB, whether it comes from the DHL invoices or is
 * followed by hand. Each one shows its FRET and its DDQ, or which one is still
 * awaited (the two invoices arrive weeks apart). En cours puts blocked
 * parcels (douane, incident) first; À rapprocher lists what waits for its
 * second invoice.
 */
function Colis() {
  const [params, setParams] = useSearchParams()
  const view = params.get('view') || 'active'
  const direction = params.get('direction') || ''
  const openAwb = params.get('awb')
  const legacyId = params.get('id')
  const [text, setText] = useState(params.get('search') || '')
  const [limit, setLimit] = useState(PAGE)
  const search = params.get('search') || ''

  useEffect(() => {
    const t = setTimeout(() => {
      if (text.trim() === search) return
      setParams((prev) => {
        const next = new URLSearchParams(prev)
        text.trim() ? next.set('search', text.trim()) : next.delete('search')
        return next
      }, { replace: true })
    }, 300)
    return () => clearTimeout(t)
  }, [text]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => setLimit(PAGE), [view, direction, search])

  // Old links (/colis?id=<tracked id>) open the same envoi by its AWB
  useEffect(() => {
    if (!legacyId || openAwb) return
    fetchTrackedShipment(legacyId)
      .then((t) => setParams((prev) => {
        const next = new URLSearchParams(prev)
        next.delete('id')
        next.set('awb', t.awb_number)
        return next
      }, { replace: true }))
      .catch(() => toast.error('Ce colis est introuvable.'))
  }, [legacyId, openAwb]) // eslint-disable-line react-hooks/exhaustive-deps

  const isClients = view === 'clients'
  const envois = useQuery({
    queryKey: ['envois', isClients ? 'active' : view, search, direction, limit],
    queryFn: () => fetchEnvois({ view: isClients ? 'active' : view, search, direction, limit }),
    placeholderData: (prev) => prev,
  })
  const clients = useQuery({
    queryKey: ['parcels', 'clients', search],
    queryFn: () => fetchParcels({ view: 'clients', search }),
    enabled: isClients,
  })
  const { data, isLoading, error } = isClients ? clients : envois
  const counts = envois.data?.counts

  const setParam = (key, value) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      value ? next.set(key, value) : next.delete(key)
      if (key === 'view') next.delete('awb')
      return next
    })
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
          <div role="tablist" aria-label="Vue" className="flex gap-6 overflow-x-auto">
            {VIEWS.map(([key, label]) => {
              const count = key === 'clients' ? null : counts?.[key]
              const alert = key === 'pending' && count > 0
              return (
                <button
                  key={key}
                  role="tab"
                  aria-selected={view === key}
                  onClick={() => setParam('view', key === 'active' ? '' : key)}
                  className={`-mb-px border-b-2 py-2.5 text-sm flex items-center gap-2 whitespace-nowrap ${view === key ? 'border-gray-900 font-semibold text-gray-900' : 'border-transparent font-medium text-gray-600 hover:text-gray-900'}`}
                >
                  {label}
                  {count != null && (
                    <span className={`text-xs rounded-full px-1.5 ${view === key ? 'bg-gray-900 text-white' : alert ? 'bg-amber-100 text-amber-900' : 'bg-gray-100 text-gray-600'}`}>{count}</span>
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

        <div className="flex flex-wrap gap-2 items-center">
          <input
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="AWB, nom, client, n° de facture…"
            className="input w-full md:max-w-sm"
            aria-label="Rechercher un envoi"
          />
          {!isClients && [['', 'Tous'], ['incoming', 'Réceptions'], ['outgoing', 'Envois']].map(([key, label]) => (
            <button
              key={key || 'all'}
              type="button"
              aria-pressed={direction === key}
              onClick={() => setParam('direction', key)}
              className={`h-9 px-3 rounded-full border text-sm font-medium ${direction === key ? 'border-gray-900 bg-gray-100' : 'border-gray-200 bg-white hover:bg-gray-50'}`}
            >
              {label}
            </button>
          ))}
        </div>

        {view === 'pending' && data?.items?.length > 0 && (
          <p className="text-sm text-gray-600">
            FRET et DDQ d’un même envoi arrivent à quelques semaines d’écart. Ces envois n’ont reçu que l’une des deux : l’autre leur sera associée à la synchronisation qui suit son arrivée.
          </p>
        )}

        {isLoading ? (
          <SkeletonList items={4} />
        ) : error ? (
          <Empty text={`Impossible de charger les colis : ${error.message}`} />
        ) : isClients ? (
          <ClientGroups groups={data.groups} onOpen={(awb) => setParam('awb', awb)} onSearch={setText} />
        ) : data.items.length === 0 ? (
          <Empty text={search ? `Aucun envoi pour « ${search} ».` : EMPTY_TEXT[view]} />
        ) : (
          <>
            <div className="grid gap-3 grid-cols-[repeat(auto-fill,minmax(min(300px,100%),1fr))]">
              {data.items.map((e) => (
                <EnvoiCard key={e.awb_number} envoi={e} selected={e.awb_number === openAwb} onOpen={() => setParam('awb', e.awb_number)} />
              ))}
            </div>
            {data.total > data.items.length && (
              <div className="flex justify-center">
                <button type="button" onClick={() => setLimit((l) => l + PAGE)} className="h-10 px-4 rounded-lg border border-gray-200 bg-white text-sm font-medium hover:bg-gray-50">
                  Afficher plus ({data.total - data.items.length} restants)
                </button>
              </div>
            )}
          </>
        )}

        <nav aria-label="Vues détaillées" className="md:hidden flex gap-4 text-sm text-gray-500 pt-2">
          <Link to="/tracking">Suivi détaillé</Link>
          <Link to="/shipments">Expéditions</Link>
          <Link to="/outgoing">Envois clients</Link>
        </nav>
      </div>
      {openAwb && <EnvoiPanel key={openAwb} awb={openAwb} onClose={() => setParam('awb', '')} />}
    </>
  )
}

export default Colis
