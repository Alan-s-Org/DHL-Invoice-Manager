import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addShipmentNote, fetchEnvoi, fetchEnvois, fetchEnvoisByClient, fetchShipmentDetail, fetchTrackedShipment,
  refreshTrackedShipment, uploadTrackingReceipt,
} from '../api'
import { formatCurrency } from '../lib/utils'
import { toast } from '../lib/feedback'
import { SkeletonList } from './ui'
import {
  Page, PageHead, Card, Btn, btnClass, CloseBtn, Tabs, Tag, TONES, Steps, MobileBar, IconBtn, SearchField,
  cx, dayMonth, dayMonthTime, plural, useIsDesktop,
} from './ui/mk'
import TrackDialog, { useImportReceipt } from './TrackDialog'

// Colis, mockups "Colis", "Colis · Par client", "Colis · suivre un AWB",
// "Mobile · Colis" and "Mobile · Détail colis". One entry per envoi (AWB),
// with its FRET and its DDQ: the two invoices arrive weeks apart, so each
// card says which one is there and which one is still awaited.

const VIEWS = [
  ['active', 'En cours'],
  ['delivered', 'Livrés'],
  ['pending', 'À rapprocher'],
  ['clients', 'Par client'],
]

const EMPTY_TEXT = {
  active: 'Aucun colis en route.',
  delivered: 'Aucun envoi livré.',
  pending: 'Rien à rapprocher : chaque DDQ a sa FRET.',
}

const PAGE = 60

const STATUS_TEXT = {
  pending: 'Étiquette créée, pas encore pris en charge',
  in_transit: 'En transit',
  out_for_delivery: 'En cours de livraison',
  delivered: 'Livré',
  exception: 'Incident',
}

const INVOICE_STATUS = {
  paid: ['Payée', 'green', 'text-[#047857]'],
  overdue: ['En retard', 'red', 'text-[#B91C1C]'],
  unpaid: ['À payer', 'amber', 'text-[#92400E]'],
}

const kindOf = (e) => (e.direction === 'outgoing' ? 'Envoi' : 'Réception')
const titleOf = (e) => e.name || e.counterpart || `AWB ${e.awb_number}`
const inTransit = (e) => Boolean(e.tracking && !e.tracking.delivered)

function trackingLine(t) {
  if (!t) return ''
  const what = t.blocked ? (t.detail || (t.status === 'exception' ? 'Incident' : 'Retenu en douane')) : t.status === 'pending' ? (t.detail || STATUS_TEXT.pending) : STATUS_TEXT[t.status] || t.detail || 'Statut inconnu'
  return [what, t.location].filter(Boolean).join(' · ')
}

/** FRET chips blue and DDQ chips purple once received, outlined while awaited */
function MatchChips({ envoi }) {
  const { match } = envoi
  const chip = (key, text, cls) => (
    <span key={key} className={cx('text-[12px] px-2 py-0.5 rounded-[6px]', cls)}>{text}</span>
  )
  const chips = []
  const waiting = (kind) => chips.push(chip(
    `${kind}-w`, `${kind} en attente`,
    match.pending ? 'bg-white text-[#92400E] shadow-[inset_0_0_0_1px_#F59E0B]' : 'bg-gray-100 text-gray-700',
  ))
  envoi.fret.forEach((inv) => chips.push(chip(`f-${inv.invoice_number}`, `${inv.is_credit_note ? 'Avoir' : 'FRET'} ${inv.invoice_number}`, TONES.fret)))
  if (match.fret === 'waiting') waiting('FRET')
  envoi.ddq.forEach((inv) => chips.push(chip(`d-${inv.invoice_number}`, `DDQ ${inv.invoice_number}`, TONES.ddq)))
  if (match.ddq === 'waiting') waiting('DDQ')
  if (match.fret === 'none') chips.push(chip('seule', 'DDQ seule', 'bg-gray-100 text-gray-700'))
  if (envoi.tracking?.has_receipt) chips.push(chip('recu', 'Reçu DHL ajouté', 'bg-gray-100 text-gray-700'))
  if (!chips.length) return null
  return <div className="flex flex-wrap gap-1.5">{chips}</div>
}

function cardRight(e) {
  const t = e.tracking
  if (inTransit(e)) {
    if (t.blocked) return <span className="font-semibold text-[#B91C1C]">bloqué</span>
    if (t.estimated_delivery) return `prévu ${dayMonth(t.estimated_delivery, true)}`
    if (e.quote_usd) return `devis ${Math.round(e.quote_usd)} USD`
    if (t.step <= 1) return 'en attente'
    return e.direction === 'outgoing' ? 'envoi' : ''
  }
  return e.date ? dayMonth(e.date) : ''
}

function EnvoiCard({ envoi: e, selected, onOpen, mobile }) {
  const t = e.tracking
  const moving = inTransit(e)
  const line = moving
    ? trackingLine(t)
    : [e.counterpart && e.counterpart !== e.name && e.counterpart, e.route, e.total_eur ? formatCurrency(e.total_eur) : null].filter(Boolean).join(' · ')
  const strong = selected || (moving && t.blocked)
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-pressed={selected}
      className={cx(
        'text-left bg-white rounded-[14px] flex flex-col min-w-0',
        mobile ? 'gap-2' : 'gap-2.5',
        strong ? cx('border-2', mobile ? 'p-[13px]' : 'p-[15px]', mobile && moving && t.blocked ? 'border-dhl-red' : 'border-gray-900')
          : cx('border border-gray-200 hover:border-gray-300', mobile ? 'p-[14px]' : 'p-4'),
      )}
    >
      <span className="flex justify-between gap-2 text-[12px] text-gray-500">
        <span className="truncate">{mobile ? '' : `${kindOf(e)} · `}AWB {e.awb_number}</span>
        <span className="whitespace-nowrap">{cardRight(e)}</span>
      </span>
      <span className="text-[16px] font-semibold text-gray-900 truncate">{titleOf(e)}</span>
      {moving && <Steps step={t.step} blocked={t.blocked} />}
      {line && <span className="text-[13px] text-gray-600 truncate">{line}</span>}
      {!mobile && <MatchChips envoi={e} />}
    </button>
  )
}

function InvoiceLine({ kind, inv, mobile }) {
  const [label, tone, color] = INVOICE_STATUS[inv.status] || [inv.status || '—', 'gray', 'text-gray-500']
  const type = kind === 'DDQ' ? 'fddq' : 'fret'
  const cls = mobile
    ? 'flex justify-between items-center gap-3 px-4 min-h-[48px] text-[14px] border-t border-gray-100 first:border-t-0 text-gray-900'
    : 'flex justify-between gap-3 text-[14px] text-gray-900'
  const content = (
    <>
      <span className="flex items-center gap-2 min-w-0">
        <Tag tone={kind === 'DDQ' ? 'ddq' : 'fret'}>{kind}</Tag>
        <span className="truncate">{inv.invoice_number}</span>
      </span>
      {mobile ? <Tag tone={tone}>{label}</Tag> : <span className={cx('font-medium', color)}>{label}</span>}
    </>
  )
  return inv.id
    ? <Link to={`/invoices/${type}/${inv.id}?status=all`} className={cx(cls, 'hover:text-dhl-red')}>{content}</Link>
    : <div className={cls}>{content}</div>
}

function WaitingLine({ kind, hint, mobile }) {
  return (
    <div className={mobile ? 'px-4 py-3 border-t border-gray-100 first:border-t-0' : ''}>
      <div className="flex justify-between gap-3 text-[14px]">
        <span className="text-gray-600">{kind} en attente</span>
        <span className="text-gray-500">pas encore reçue</span>
      </div>
      {hint && <p className="m-0 mt-1 text-[12px] leading-[1.45] text-gray-500">{hint}</p>}
    </div>
  )
}

function invoiceLines(e, mobile) {
  const { match } = e
  return (
    <>
      {e.fret.map((inv) => <InvoiceLine key={inv.invoice_number} kind={inv.is_credit_note ? 'Avoir' : 'FRET'} inv={inv} mobile={mobile} />)}
      {match.fret === 'waiting' && (
        <WaitingLine mobile={mobile} kind="FRET" hint={e.ddq.length ? 'La FRET arrive souvent après la DDQ : la synchro qui suit son arrivée l’associera à cet envoi.' : null} />
      )}
      {e.ddq.map((inv) => <InvoiceLine key={inv.invoice_number} kind="DDQ" inv={inv} mobile={mobile} />)}
      {match.ddq === 'waiting' && (
        <WaitingLine mobile={mobile} kind="DDQ" hint={e.fret.length ? 'Droits et taxes sont facturés à part, souvent plus tard : la synchro l’associera à cet envoi.' : null} />
      )}
      {match.fret === 'none' && <p className={cx('m-0 text-[13px] text-gray-500', mobile && 'px-4 py-3 border-t border-gray-100')}>DDQ seule : pas de FRET attendue.</p>}
      {match.ddq === 'none' && e.direction === 'incoming' && e.fret.length > 0 && (
        <p className={cx('m-0 text-[13px] text-gray-500', mobile && 'px-4 py-3 border-t border-gray-100')}>Pas de DDQ pour cet envoi.</p>
      )}
    </>
  )
}

function useTracking(id) {
  return useQuery({ queryKey: ['tracked-shipment', id], queryFn: () => fetchTrackedShipment(id), enabled: Boolean(id) })
}

function useEnvoiActions(e) {
  const queryClient = useQueryClient()
  const id = e?.tracking?.id
  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ['tracked-shipment', id] })
    queryClient.invalidateQueries({ queryKey: ['envois'] })
    queryClient.invalidateQueries({ queryKey: ['envoi'] })
    queryClient.invalidateQueries({ queryKey: ['envois-clients'] })
    queryClient.invalidateQueries({ queryKey: ['home'] })
  }
  const refresh = useMutation({
    mutationFn: () => refreshTrackedShipment(id),
    onSuccess: () => {
      refreshAll()
      toast.success('Suivi actualisé')
    },
    onError: (err) => toast.error(`Actualisation impossible : ${err.message}`),
  })
  const upload = useMutation({
    mutationFn: (file) => uploadTrackingReceipt(id, file),
    onSuccess: () => {
      refreshAll()
      toast.success('Reçu ajouté')
    },
    onError: (err) => toast.error(`Reçu non ajouté : ${err.message}`),
  })
  return { refresh, upload }
}

function ShipmentNotes({ shipmentId, mobile }) {
  const queryClient = useQueryClient()
  const [text, setText] = useState('')
  const { data } = useQuery({ queryKey: ['shipment-detail', shipmentId], queryFn: () => fetchShipmentDetail(shipmentId) })
  const add = useMutation({
    mutationFn: (content) => addShipmentNote(shipmentId, content),
    onSuccess: () => {
      setText('')
      queryClient.invalidateQueries({ queryKey: ['shipment-detail', shipmentId] })
    },
    onError: (err) => toast.error(`Note non ajoutée : ${err.message}`),
  })
  const notes = data?.notes || []
  return (
    <div className="flex flex-col gap-2">
      {notes.map((n) => (
        <p key={n.id} className="m-0 text-[14px] leading-[1.45] bg-gray-50 rounded-[8px] px-3 py-2.5 whitespace-pre-wrap">{n.content}</p>
      ))}
      <form onSubmit={(ev) => { ev.preventDefault(); if (text.trim()) add.mutate(text.trim()) }}>
        <label className="flex flex-col gap-1 text-[12px] text-gray-500">
          {mobile ? <span className="sr-only">Note</span> : 'Note'}
          <input
            type="text"
            value={text}
            onChange={(ev) => setText(ev.target.value)}
            placeholder="Ajouter une note"
            disabled={add.isPending}
            enterKeyHint="send"
            className="h-9 rounded-[8px] border border-gray-200 px-2.5 text-[14px] text-gray-900 placeholder:text-gray-500 focus:border-gray-900 focus:outline-none focus:ring-0"
          />
        </label>
      </form>
    </div>
  )
}

function History({ events, mobile }) {
  if (!events?.length) return <p className="m-0 text-[13px] text-gray-500">Pas encore d’événement de suivi.</p>
  return (
    <div className={cx('grid gap-y-2 text-[13px]', mobile ? 'grid-cols-[84px_1fr] gap-x-2.5' : 'grid-cols-[92px_1fr] gap-x-3')}>
      {events.slice(0, 12).map((ev) => (
        <div key={ev.id} className="contents">
          <span className="text-gray-500">{dayMonthTime(ev.timestamp)}</span>
          <span>{[ev.description || ev.status, ev.location].filter(Boolean).join(', ')}</span>
        </div>
      ))}
    </div>
  )
}

const STEP_NAMES = ['Pris en charge', 'En transit', 'Douane', 'Livré']

/** Desktop side panel and phone page of one envoi */
function EnvoiDetail({ awb, onClose, onTrack, mobile }) {
  const { data: e, isLoading, error, refetch } = useQuery({ queryKey: ['envoi', awb], queryFn: () => fetchEnvoi(awb) })
  const tracking = useTracking(e?.tracking?.id)
  const { refresh, upload } = useEnvoiActions(e)
  const fileInput = useRef(null)
  const [notesOpen, setNotesOpen] = useState(false)

  useEffect(() => {
    const onKey = (ev) => ev.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const close = <CloseBtn onClick={onClose} label="Fermer le panneau" />
  let body
  if (error) {
    body = (
      <div className="p-5 flex flex-col gap-4">
        {!mobile && <div className="flex justify-end">{close}</div>}
        <p className="m-0 text-[14px] text-gray-700">Cet envoi n’a pas pu être chargé : {error.message}</p>
        <Btn className="self-start" onClick={() => refetch()}>Réessayer</Btn>
      </div>
    )
  } else if (isLoading || !e) {
    body = (
      <div className="p-5 flex flex-col gap-3">
        {!mobile && <div className="flex justify-end">{close}</div>}
        <SkeletonList items={4} />
      </div>
    )
  }

  const t = e?.tracking
  const p = tracking.data
  const receiptInput = t && (
    <input
      ref={fileInput}
      type="file"
      accept="application/pdf"
      className="hidden"
      onChange={(ev) => {
        const f = ev.target.files?.[0]
        ev.target.value = ''
        if (f) upload.mutate(f)
      }}
    />
  )
  const receiptAction = t && (p?.receipt_pdf_path || t.has_receipt
    ? <a href={`/api/tracking/${t.id}/receipt`} target="_blank" rel="noreferrer" className={mobile ? 'text-gray-500' : btnClass('light', 'row')}>Ouvrir</a>
    : mobile
      ? <button type="button" onClick={() => fileInput.current?.click()} disabled={upload.isPending} className="text-gray-500">{upload.isPending ? 'Envoi…' : 'Ajouter'}</button>
      : <Btn size="row" onClick={() => fileInput.current?.click()} disabled={upload.isPending}>{upload.isPending ? 'Envoi…' : 'Ajouter'}</Btn>)
  const fullLink = e?.shipment_id && (
    <Link to={`/shipments?search=${encodeURIComponent(e.awb_number)}`} className="text-[13px] font-medium text-gray-500 hover:text-dhl-red">
      Fiche complète de l’envoi (poids, coûts)
    </Link>
  )

  if (!body && !mobile) {
    body = (
      <>
        <div className="p-5 border-b border-gray-200 flex flex-col gap-3">
          <div className="flex justify-between items-start gap-3">
            <div className="min-w-0 flex flex-col gap-1">
              <span className="text-[12px] text-gray-500">AWB {e.awb_number} · {kindOf(e)}{!t && e.date ? ` · ${dayMonth(e.date)}` : ''}</span>
              <h2 className="m-0 text-[20px] font-bold text-gray-900 truncate">{titleOf(e)}</h2>
            </div>
            {close}
          </div>
          {t ? (
            <>
              <Steps step={t.step} blocked={t.blocked} labels={STEP_NAMES} />
              <Btn size="sm" className="self-start h-9 rounded-[10px]" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
                {refresh.isPending ? 'Actualisation…' : 'Actualiser le suivi'}
              </Btn>
            </>
          ) : (
            <div className="flex items-center justify-between gap-3">
              <span className="text-[13px] text-gray-500">{[e.counterpart !== e.name && e.counterpart, e.route].filter(Boolean).join(' · ') || 'Cet AWB n’est pas suivi.'}</span>
              <Btn size="row" onClick={() => onTrack(e)}>Suivre</Btn>
            </div>
          )}
        </div>
        {t && (
          <section className="px-5 py-4 border-b border-gray-200 flex flex-col gap-2.5">
            <h3 className="m-0 text-[13px] font-semibold text-gray-500">Historique</h3>
            {tracking.isLoading ? <SkeletonList items={2} /> : <History events={p?.events} />}
          </section>
        )}
        <section className="px-5 py-4 border-b border-gray-200 flex flex-col gap-2.5">
          <div className="flex justify-between items-baseline gap-3">
            <h3 className="m-0 text-[13px] font-semibold text-gray-500">Factures liées</h3>
            {e.total_eur > 0 && <span className="text-[13px] text-gray-500">{formatCurrency(e.total_eur)}</span>}
          </div>
          {invoiceLines(e, false)}
          {!e.fret.length && !e.ddq.length && e.match.fret !== 'waiting' && e.match.ddq !== 'waiting' && (
            <p className="m-0 text-[13px] text-gray-500">Aucune facture pour l’instant.</p>
          )}
        </section>
        {t && (
          <section className="px-5 py-4 border-b border-gray-200 flex justify-between items-center gap-3">
            <div className="flex flex-col gap-0.5">
              <h3 className="m-0 text-[13px] font-semibold text-gray-500">Reçu DHL</h3>
              <span className="text-[13px] text-gray-500">{p?.receipt_pdf_path || t.has_receipt ? 'Reçu enregistré' : 'Pas de reçu'}</span>
            </div>
            {receiptInput}
            {receiptAction}
          </section>
        )}
        {e.shipment_id && (
          <section className="px-5 py-4 border-b border-gray-200">
            <ShipmentNotes shipmentId={e.shipment_id} />
          </section>
        )}
        {fullLink && <div className="px-5 py-3">{fullLink}</div>}
      </>
    )
  }

  if (!mobile) {
    return (
      <aside aria-label="Détail du colis" className="flex flex-col flex-[1_1_380px] min-w-0 max-w-[420px] self-start sticky top-[88px] max-h-[calc(100vh-104px)] overflow-y-auto bg-white border border-gray-200 rounded-[14px]">
        {body}
      </aside>
    )
  }

  // Phone page
  if (!body) {
    const statusTag = t
      ? t.blocked ? ['Douane', 'red'] : t.delivered ? ['Livré', 'green'] : t.step <= 1 ? ['En attente', 'gray'] : ['En transit', 'blue']
      : null
    body = (
      <div className="p-4 flex flex-col gap-[14px]">
        {t ? (
          <section className="bg-white border border-gray-200 rounded-[14px] p-4 flex flex-col gap-2.5">
            <div className="flex justify-between items-center gap-3">
              <Tag tone={statusTag[1]}>{t.blocked && t.status === 'exception' ? 'Incident' : statusTag[0]}</Tag>
              {t.location && <span className="text-[12px] text-gray-500 truncate">{t.location}</span>}
            </div>
            <Steps step={t.step} blocked={t.blocked} labels={STEP_NAMES} className="[&_span]:text-[11px]" />
            <button type="button" onClick={() => refresh.mutate()} disabled={refresh.isPending} className="h-11 rounded-[10px] border border-gray-200 bg-white text-[14px] font-medium disabled:opacity-60">
              {refresh.isPending ? 'Actualisation…' : 'Actualiser le suivi'}
            </button>
          </section>
        ) : (
          <section className="bg-white border border-gray-200 rounded-[14px] p-4 flex items-center justify-between gap-3">
            <span className="text-[13px] text-gray-500">Cet AWB n’est pas suivi.</span>
            <Btn size="sm" onClick={() => onTrack(e)}>Suivre</Btn>
          </section>
        )}
        {t && (
          <section className="bg-white border border-gray-200 rounded-[14px] px-4 py-[14px] flex flex-col gap-2.5">
            <h2 className="m-0 text-[13px] font-semibold text-gray-500">Historique</h2>
            {tracking.isLoading ? <SkeletonList items={2} /> : <History events={p?.events} mobile />}
          </section>
        )}
        <section className="bg-white border border-gray-200 rounded-[14px]">
          {invoiceLines(e, true)}
          {t && (
            <div className="flex justify-between items-center px-4 min-h-[48px] text-[14px] border-t border-gray-100 first:border-t-0">
              <span>Reçu DHL</span>
              {receiptInput}
              {receiptAction}
            </div>
          )}
          {e.shipment_id && (
            <div className="border-t border-gray-100 first:border-t-0">
              <button type="button" aria-expanded={notesOpen} onClick={() => setNotesOpen(!notesOpen)} className="w-full flex justify-between items-center px-4 min-h-[48px] text-[14px]">
                <span>Notes</span>
                <NotesCount shipmentId={e.shipment_id} />
              </button>
              {notesOpen && <div className="px-4 pb-4"><ShipmentNotes shipmentId={e.shipment_id} mobile /></div>}
            </div>
          )}
        </section>
        {fullLink && <div className="text-center">{fullLink}</div>}
      </div>
    )
  }
  return (
    <div className="fixed inset-x-0 top-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-50 overflow-y-auto bg-gray-50" role="dialog" aria-modal="true" aria-label="Détail du colis">
      <div className="sticky top-0 z-10 bg-white border-t-4 border-t-dhl-yellow border-b border-gray-200 safe-top">
        <div className="h-[60px] px-2 flex items-center gap-1">
          <button type="button" onClick={onClose} aria-label="Retour" className="w-11 h-11 flex items-center justify-center text-gray-900">
            <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
          </button>
          <div className="flex-1 flex flex-col min-w-0">
            <span className="font-semibold text-[15px] truncate">{e ? titleOf(e) : 'Colis'}</span>
            <span className="text-[11px] text-gray-500">AWB {awb}</span>
          </div>
        </div>
      </div>
      {body}
    </div>
  )
}

function NotesCount({ shipmentId }) {
  const { data } = useQuery({ queryKey: ['shipment-detail', shipmentId], queryFn: () => fetchShipmentDetail(shipmentId) })
  return <span className="text-gray-500">{data?.notes?.length ?? ''}</span>
}

const CLIENT_STATUS = {
  in_transit: ['En transit', 'blue'],
  paid: ['Payé', 'green'],
  unpaid: ['À payer', 'amber'],
}

const usd = (v) => `${new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 }).format(v)} USD`

function ClientView({ onOpen, mobile, initial = '' }) {
  const [text, setText] = useState(initial)
  const [search, setSearch] = useState(initial)
  useEffect(() => {
    const id = setTimeout(() => setSearch(text.trim()), 250)
    return () => clearTimeout(id)
  }, [text])
  const { data, isLoading, error } = useQuery({
    queryKey: ['envois-clients', search],
    queryFn: () => fetchEnvoisByClient(search),
    placeholderData: (prev) => prev,
  })
  if (isLoading) return <SkeletonList items={3} />
  if (error) return <Empty text={`Impossible de charger les clients : ${error.message}`} />
  const s = data.summary
  return (
    <div className="flex flex-col gap-5">
      <Card className={cx('flex flex-wrap', mobile ? 'p-4 gap-x-6 gap-y-3' : 'px-5 py-4 gap-10')}>
        {[
          ['Clients', s.clients],
          ['Envois', s.envois],
          ['Devis', usd(s.quote_usd)],
          ['Facturé FRET + DDQ', formatCurrency(s.billed_eur)],
          ['À payer', formatCurrency(s.to_pay_eur), 'text-[#92400E]'],
        ].map(([label, value, cls]) => (
          <div key={label} className="flex flex-col gap-0.5">
            <span className="text-[12px] text-gray-500">{label}</span>
            <span className={cx('text-[18px] font-bold tabular-nums', cls || 'text-gray-900')}>{value}</span>
          </div>
        ))}
      </Card>
      <SearchField value={text} onChange={setText} placeholder="Filtrer par client" className={mobile ? 'h-11' : 'w-[280px]'} />
      {!data.groups.length && <Empty text={search ? `Aucun client pour « ${search} ».` : 'Aucun envoi client pour l’instant.'} />}
      {data.groups.map((g) => (
        <Card key={g.name} className="overflow-x-auto">
          <div className="flex flex-wrap justify-between items-center gap-2 px-4 py-[14px] border-b border-gray-200">
            <h2 className="m-0 text-[16px] font-semibold">
              {g.name} <span className="font-normal text-gray-500 text-[14px]">· {plural(g.count, 'envoi', 'envois')}</span>
            </h2>
            <span className="text-[13px] text-gray-600">Devis {usd(g.quote_usd)} · facturé {formatCurrency(g.billed_eur)}</span>
          </div>
          <table className="w-full border-collapse text-[14px]">
            <thead>
              <tr className="text-left text-[12px] text-gray-500">
                <th className="px-4 py-2.5 font-semibold">Envoi</th>
                <th className="px-4 py-2.5 font-semibold text-right">Devis</th>
                <th className="px-4 py-2.5 font-semibold text-right">FRET</th>
                <th className="px-4 py-2.5 font-semibold text-right">DDQ</th>
                <th className="px-4 py-2.5 font-semibold">Statut</th>
              </tr>
            </thead>
            <tbody>
              {g.envois.map((r) => {
                const st = CLIENT_STATUS[r.status]
                return (
                  <tr key={r.awb_number} className="border-t border-gray-100 cursor-pointer hover:bg-gray-50" onClick={() => onOpen(r.awb_number)}>
                    <td className="px-4 py-3">
                      <button type="button" onClick={(ev) => { ev.stopPropagation(); onOpen(r.awb_number) }} className="text-left">
                        <div className="font-semibold">{r.name || `AWB ${r.awb_number}`}</div>
                        <div className="text-[12px] text-gray-500">AWB {r.awb_number}{r.date ? ` · ${dayMonth(r.date)}` : ''}</div>
                      </button>
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap tabular-nums">{r.quote_usd ? usd(r.quote_usd) : '—'}</td>
                    <td className="px-4 py-3 text-right whitespace-nowrap tabular-nums">{r.fret_eur != null ? formatCurrency(r.fret_eur) : '—'}</td>
                    <td className="px-4 py-3 text-right whitespace-nowrap tabular-nums">{r.ddq_eur != null ? formatCurrency(r.ddq_eur) : '—'}</td>
                    <td className="px-4 py-3">{st ? <Tag tone={st[1]}>{st[0]}</Tag> : <span className="text-gray-400">—</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </Card>
      ))}
    </div>
  )
}

function Empty({ text }) {
  return <div className="bg-white border border-gray-200 rounded-[14px] p-8 text-center text-[14px] text-gray-500">{text}</div>
}

function Colis() {
  const [params, setParams] = useSearchParams()
  const isDesktop = useIsDesktop()
  const view = params.get('view') || 'active'
  const openAwb = params.get('awb')
  const legacyId = params.get('id')
  const search = params.get('search') || ''
  const [text, setText] = useState(search)
  const [limit, setLimit] = useState(PAGE)
  const [track, setTrack] = useState(null) // null | {} | { awb_number, ... } prefill
  const receiptInput = useRef(null)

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

  useEffect(() => setLimit(PAGE), [view, search])

  // Old links: /colis?id=<tracked id>, /tracking?add=1 (now /colis?add=1)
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
  useEffect(() => {
    if (params.get('add')) {
      setTrack({})
      setParams((prev) => { const n = new URLSearchParams(prev); n.delete('add'); return n }, { replace: true })
    }
  }, [params]) // eslint-disable-line react-hooks/exhaustive-deps

  const isClients = view === 'clients'
  const envois = useQuery({
    queryKey: ['envois', isClients ? 'active' : view, search, limit],
    queryFn: () => fetchEnvois({ view: isClients ? 'active' : view, search, limit }),
    placeholderData: (prev) => prev,
  })
  const { data, isLoading, error } = envois
  const counts = data?.counts

  const setParam = (key, value) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      value ? next.set(key, value) : next.delete(key)
      if (key === 'view') {
        next.delete('awb')
        next.delete('search')
        setText('')
      }
      return next
    })
  }
  const open = (awb) => setParam('awb', awb)
  const close = () => setParam('awb', '')

  const openNew = (awb) => {
    if (awb) setParams((prev) => { const n = new URLSearchParams(prev); n.delete('view'); n.set('awb', awb); return n })
  }
  const importReceipt = useImportReceipt((res) => openNew(res?.awb_number))

  const tabs = VIEWS.map(([key, label]) => ({
    value: key,
    label,
    count: key === 'active' || (key === 'pending' && counts?.pending) ? counts?.[key] : undefined,
    tone: key === 'pending' ? 'amber' : undefined,
  }))

  const list = (mobile) => {
    if (isClients) return <ClientView key={search} onOpen={open} mobile={mobile} initial={search} />
    if (isLoading) return <SkeletonList items={4} />
    if (error) return <Empty text={`Impossible de charger les colis : ${error.message}`} />
    return (
      <div className="flex flex-col gap-4">
        {view !== 'active' && (
          <SearchField value={text} onChange={setText} placeholder="AWB, nom, client, n° de facture" className={mobile ? 'h-11' : 'w-[320px]'} />
        )}
        {view === 'pending' && data.items.length > 0 && (
          <p className="m-0 text-[13px] leading-[1.5] text-gray-600">
            FRET et DDQ d’un même envoi arrivent à quelques semaines d’écart. Ces envois n’ont reçu que l’une des deux : la synchro qui suit l’arrivée de l’autre les complète.
          </p>
        )}
        {data.items.length === 0 ? (
          <Empty text={search ? `Aucun envoi pour « ${search} ».` : EMPTY_TEXT[view]} />
        ) : (
          <div className={cx('grid', mobile ? 'gap-2.5' : 'gap-3 grid-cols-[repeat(auto-fit,minmax(min(300px,100%),1fr))]')}>
            {data.items.map((e) => (
              <EnvoiCard key={e.awb_number} envoi={e} selected={e.awb_number === openAwb} onOpen={() => open(e.awb_number)} mobile={mobile} />
            ))}
          </div>
        )}
        {data.total > data.items.length && (
          <div className="flex justify-center">
            <Btn onClick={() => setLimit((l) => l + PAGE)}>Afficher plus ({data.total - data.items.length} restants)</Btn>
          </div>
        )}
      </div>
    )
  }

  const receiptFile = (
    <input
      ref={receiptInput}
      type="file"
      accept="application/pdf"
      className="hidden"
      onChange={(ev) => {
        const f = ev.target.files?.[0]
        ev.target.value = ''
        if (f) importReceipt.mutate(f)
      }}
    />
  )

  return (
    <>
      {receiptFile}
      {isDesktop ? (
        <Page tight>
          <PageHead
            title="Colis"
            actions={(
              <>
                <Btn onClick={() => receiptInput.current?.click()} disabled={importReceipt.isPending}>
                  {importReceipt.isPending ? 'Lecture du reçu…' : 'Importer un reçu DHL'}
                </Btn>
                <Btn variant="dark" className="px-4" onClick={() => setTrack({})}>+ Suivre un AWB</Btn>
              </>
            )}
          />
          <Tabs label="Vue" items={tabs} value={view} onChange={(key) => setParam('view', key === 'active' ? '' : key)} />
          <div className="flex flex-wrap gap-5 items-start">
            <div className="flex-[999_1_560px] min-w-0">{list(false)}</div>
            {openAwb && <EnvoiDetail key={openAwb} awb={openAwb} onClose={close} onTrack={(e) => setTrack(e)} />}
          </div>
          <nav aria-label="Vues détaillées" className="flex gap-4 text-[12px] text-gray-400">
            <span>Vues détaillées :</span>
            <Link to="/tracking" className="text-gray-500 hover:text-gray-900">Suivi</Link>
            <Link to="/shipments" className="text-gray-500 hover:text-gray-900">Expéditions</Link>
            <Link to="/outgoing" className="text-gray-500 hover:text-gray-900">Envois clients</Link>
          </nav>
        </Page>
      ) : (
        <>
          <MobileBar
            title="Colis"
            sub={counts ? `${counts.active} en cours` : undefined}
            right={(
              <IconBtn label="Suivre un AWB" onClick={() => setTrack({})}>
                <svg className="w-[22px] h-[22px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
              </IconBtn>
            )}
          />
          <div className="mx-4 mt-3 grid grid-cols-4 bg-gray-100 rounded-[10px] p-[3px]" role="tablist" aria-label="Vue">
            {VIEWS.map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={view === key}
                onClick={() => setParam('view', key === 'active' ? '' : key)}
                className={cx('h-[38px] rounded-[8px] text-[13px] whitespace-nowrap', view === key ? 'bg-white text-gray-900 font-semibold' : 'text-gray-600 font-medium')}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="px-4 py-3">{list(true)}</div>
          {openAwb && <EnvoiDetail key={`m-${openAwb}`} awb={openAwb} onClose={close} onTrack={(e) => setTrack(e)} mobile />}
        </>
      )}
      {track && (
        <TrackDialog
          initial={track}
          onClose={() => setTrack(null)}
          onCreated={(awb) => { setTrack(null); openNew(awb) }}
        />
      )}
    </>
  )
}

export default Colis
