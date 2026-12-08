import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchHome, fetchStats, getOverduePaymentUrl, toggleFddqStandalone, uploadTrackingReceipt } from '../api'
import { formatCurrency } from '../lib/utils'
import { goToPayment, payInvoice, rememberPayment } from '../lib/payment'
import PayAllDialog from './PayAllDialog'
import { toast } from '../lib/feedback'
import { Page, PageHead, Card, CardHead, Btn, Steps, TONES, KindTag as TypeTag, cx, dayMonth, plural } from './ui/mk'

// Accueil "À faire", mockups "Accueil · À faire" and "Mobile · Accueil"

const KINDS = {
  overdue: ['En retard', 'red'],
  orphan: ['Orpheline', 'amber'],
  customs: ['Douane', 'blue'],
  exception: ['Incident', 'red'],
  receipt: ['Reçu', 'gray'],
}

const invoicePath = (type, id) => `/invoices/${type}/${id}?status=all`
const parcelPath = (awb) => `/colis?awb=${encodeURIComponent(awb)}`

function KindTag({ kind, mobile }) {
  const [label, tone] = KINDS[kind]
  return (
    <span
      className={cx(
        'shrink-0 text-center font-semibold rounded-[6px]',
        mobile ? 'w-[84px] text-[11px] px-1.5 py-[3px]' : 'w-[112px] text-[12px] px-2 py-1',
        TONES[tone],
      )}
    >
      {label}
    </span>
  )
}

function describe(item) {
  if (item.kind === 'overdue') {
    const awb = item.invoice_type === 'fret'
      ? (item.shipment_count ? `, ${plural(item.shipment_count, 'AWB', 'AWB')}` : '')
      : (item.awb_number ? `, AWB ${item.awb_number}` : '')
    return {
      title: `${item.invoice_number} · ${formatCurrency(item.amount)}`,
      sub: `Échue depuis ${plural(item.days_overdue, 'jour', 'jours')}${awb}`,
      mTitle: item.invoice_number,
      mSub: `Échue depuis ${plural(item.days_overdue, 'jour', 'jours')}`,
      to: invoicePath(item.invoice_type, item.id),
    }
  }
  if (item.kind === 'orphan') {
    return {
      title: `${item.invoice_number} · ${item.awb_number ? `AWB ${item.awb_number}` : 'sans AWB'}`,
      sub: 'Aucune facture FRET trouvée pour cet AWB',
      mTitle: item.invoice_number,
      mSub: 'Pas de FRET pour l’AWB',
      to: invoicePath('fddq', item.id),
    }
  }
  if (item.kind === 'receipt') {
    return {
      title: `AWB ${item.awb_number}${item.label ? ` · ${item.label}` : ''}`,
      sub: 'Livré, reçu DHL pas encore ajouté',
      mTitle: `AWB ${item.awb_number}`,
      mSub: 'Livré, reçu DHL à ajouter',
      to: parcelPath(item.awb_number),
    }
  }
  return {
    title: `AWB ${item.awb_number}${item.label ? ` · ${item.label}` : ''}`,
    sub: item.detail || (item.kind === 'customs' ? 'Retenu en douane' : 'Incident de livraison'),
    mTitle: `AWB ${item.awb_number}`,
    mSub: item.kind === 'customs' ? 'Retenu en douane' : 'Incident de livraison',
    to: parcelPath(item.awb_number),
  }
}

function ReceiptButton({ item }) {
  const queryClient = useQueryClient()
  const input = useRef(null)
  const upload = useMutation({
    mutationFn: (file) => uploadTrackingReceipt(item.id, file),
    onSuccess: () => {
      toast.success(`Reçu ajouté à l’AWB ${item.awb_number}`)
      queryClient.invalidateQueries()
    },
    onError: (e) => toast.error(`Reçu non ajouté : ${e.message}`),
  })
  return (
    <>
      <input
        ref={input}
        type="file"
        accept="application/pdf"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) upload.mutate(f)
        }}
      />
      <Btn onClick={() => input.current?.click()} disabled={upload.isPending}>
        {upload.isPending ? 'Envoi…' : 'Ajouter le reçu'}
      </Btn>
    </>
  )
}

function TodoRow({ item, onPay, paying, onStandalone, standalonePending }) {
  const d = describe(item)
  let actions
  if (item.kind === 'overdue') {
    actions = (
      <Btn variant="red" className="px-4" onClick={() => onPay(item)} disabled={paying}>
        {paying ? 'Ouverture…' : 'Payer'}
      </Btn>
    )
  } else if (item.kind === 'orphan') {
    actions = (
      <div className="flex gap-2">
        <Btn onClick={() => onStandalone(item)} disabled={standalonePending}>Marquer DDQ seule</Btn>
        <Btn to={d.to}>Ouvrir</Btn>
      </div>
    )
  } else if (item.kind === 'receipt') {
    actions = <ReceiptButton item={item} />
  } else {
    actions = <Btn to={d.to}>Voir le colis</Btn>
  }
  return (
    <li className="flex flex-wrap items-center gap-4 px-5 py-4 border-b border-gray-100 last:border-b-0">
      <KindTag kind={item.kind} />
      <div className="flex-[1_1_240px] flex flex-col gap-0.5 min-w-0">
        <span className="flex items-center gap-2 text-[14px] font-semibold text-gray-900">
          {item.invoice_type && <TypeTag type={item.invoice_type} />}
          {d.title}
        </span>
        <span className="text-[13px] text-gray-500">{d.sub}</span>
      </div>
      {actions}
    </li>
  )
}

function MobileTodoRow({ item }) {
  const d = describe(item)
  return (
    <li>
      <Link to={d.to} className="flex items-center gap-3 px-4 py-3 min-h-[44px] border-t border-gray-100 text-gray-900 hover:text-gray-900">
        <KindTag kind={item.kind} mobile />
        <span className="flex-1 flex flex-col min-w-0">
          <span className="flex items-center gap-1.5 min-w-0 text-[14px] font-semibold">
            {item.invoice_type && <TypeTag type={item.invoice_type} />}
            <span className="truncate">{d.mTitle}</span>
          </span>
          <span className="text-[12px] text-gray-500 truncate">{d.mSub}</span>
        </span>
        <svg className="w-4 h-4 shrink-0 text-gray-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
      </Link>
    </li>
  )
}

function Amount({ to, label, amount, sub }) {
  return (
    <Link to={to} className="bg-white border border-gray-200 rounded-[14px] p-5 flex flex-col gap-1.5 text-gray-900 hover:text-gray-900 hover:border-gray-300">
      <span className="text-[13px] font-medium text-gray-500">{label}</span>
      <span className="text-[30px] font-bold tracking-[-0.02em] tabular-nums">{formatCurrency(amount)}</span>
      <span className="text-[13px] text-gray-500">{sub}</span>
    </Link>
  )
}

function OverdueCard({ overdue, onPayAll, mobile }) {
  const late = overdue.count > 0
  const sub = late
    ? `${plural(overdue.count, 'facture', 'factures')}, la plus ancienne à J+${overdue.oldest_days}`
    : 'Aucune facture en retard'
  return (
    <div className={cx('bg-white border rounded-[14px] flex flex-col gap-1.5', mobile ? 'p-4' : 'p-5', late ? 'border-[#FCA5A5]' : 'border-gray-200')}>
      <Link to="/invoices?status=overdue" className={cx('text-[13px] font-semibold hover:underline', late ? 'text-[#B91C1C] hover:text-[#B91C1C]' : 'text-gray-500 hover:text-gray-500')}>
        En retard
      </Link>
      <span className={cx('font-bold tracking-[-0.02em] tabular-nums', mobile ? 'text-[28px]' : 'text-[30px]')}>{formatCurrency(overdue.amount)}</span>
      {mobile ? (
        <>
          <span className="text-[13px] text-gray-500">{sub}</span>
          {late && (
            <button type="button" onClick={onPayAll} className="mt-1.5 h-12 px-4 rounded-[12px] bg-dhl-red text-white text-[15px] font-semibold">
              Payer tout
            </button>
          )}
        </>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-[13px] text-gray-500">{sub}</span>
          {late && <Btn variant="red" className="px-4" onClick={onPayAll}>Payer tout</Btn>}
        </div>
      )}
    </div>
  )
}

function RoadItem({ p }) {
  const right = p.blocked
    ? <span className="text-[#B91C1C]">bloqué</span>
    : p.estimated_delivery ? <span className="text-gray-500">{dayMonth(p.estimated_delivery, true)}</span> : null
  const where = p.blocked ? (p.tracking_status === 'exception' ? 'Incident' : 'Douane') : p.step <= 1 ? 'En attente' : 'En transit'
  return (
    <li>
      <Link to={parcelPath(p.awb_number)} className="px-5 py-2.5 flex flex-col gap-1.5 text-gray-900 hover:text-gray-900 hover:bg-gray-50">
        <span className="flex justify-between gap-3 text-[14px]">
          <span className="font-semibold truncate">{p.label || `AWB ${p.awb_number}`}</span>
          {right}
        </span>
        <Steps step={p.step} blocked={p.blocked} />
        <span className="text-[12px] text-gray-500">{where}{p.location ? ` · ${p.location}` : ''}</span>
      </Link>
    </li>
  )
}

function Home() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [payingId, setPayingId] = useState(null)
  const [confirmAll, setConfirmAll] = useState(false)

  const { data: home, isLoading, error: homeError, refetch: refetchHome, isFetching: homeFetching } = useQuery({ queryKey: ['home'], queryFn: fetchHome })
  const { data: stats } = useQuery({ queryKey: ['stats'], queryFn: fetchStats })

  const payOne = async (item) => {
    setPayingId(`${item.invoice_type}-${item.id}`)
    try {
      await payInvoice(item.invoice_type, item.id, { invoice_number: item.invoice_number, amount: item.amount })
    } catch (e) {
      toast.error(`Paiement de ${item.invoice_number} impossible : ${e.message}`)
      setPayingId(null)
    }
  }

  const payAll = useMutation({
    mutationFn: getOverduePaymentUrl,
    onSuccess: (result) => {
      if (!goToPayment(result)) {
        setConfirmAll(false)
        toast.error('Odoo n’a pas renvoyé de lien de paiement groupé.')
      }
    },
    onError: (e) => {
      setConfirmAll(false)
      toast.error(`Paiement groupé impossible : ${e.message}`)
    },
  })

  const standalone = useMutation({
    mutationFn: (item) => toggleFddqStandalone(item.id, true),
    onSuccess: () => queryClient.invalidateQueries(),
    onError: (e) => toast.error(e.message),
  })

  if (!home && homeError && !isLoading) {
    return (
      <Page>
        <Card className="p-6 text-center" role="alert">
          <p className="font-medium text-gray-900">Impossible de charger l’accueil.</p>
          <p className="mt-1 text-[14px] text-gray-500">{homeError.message}</p>
          <Btn variant="dark" className="mt-4" onClick={() => refetchHome()} disabled={homeFetching}>
            {homeFetching ? 'Nouvel essai…' : 'Réessayer'}
          </Btn>
        </Card>
      </Page>
    )
  }

  if (isLoading || !home) {
    return (
      <Page>
        <div aria-busy="true" className="flex flex-col gap-7">
          <div className="h-9 w-40 rounded bg-gray-200 animate-pulse" />
          <div className="grid gap-4 md:grid-cols-3">
            {[0, 1, 2].map((i) => <div key={i} className="h-[146px] rounded-[14px] bg-gray-200 animate-pulse" />)}
          </div>
          <div className="h-72 rounded-[14px] bg-gray-200 animate-pulse" />
        </div>
      </Page>
    )
  }

  const overdueItems = home.todo.filter((t) => t.kind === 'overdue')
  const todayLabel = new Date(`${home.today}T00:00:00`).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
  const n = home.todo.length
  const matchPct = stats?.total_fddq ? Math.round((stats.matched_fddq / stats.total_fddq) * 100) : null
  const todoTitle = n ? `${plural(n, 'point demande', 'points demandent')} ton attention` : 'rien à traiter'

  return (
    <Page>
      <PageHead title="À faire" sub={`${todayLabel} · ${todoTitle}`} subClass="hidden md:block" />

      {/* Phone: late invoices first, then the two other amounts side by side */}
      <div className="md:hidden flex flex-col gap-4">
        <OverdueCard overdue={home.overdue} onPayAll={() => setConfirmAll(true)} mobile />
        <div className="grid grid-cols-2 gap-3">
          <Link to="/invoices?status=unpaid" className="bg-white border border-gray-200 rounded-[14px] p-[14px] flex flex-col gap-1 text-gray-900 hover:text-gray-900">
            <span className="text-[12px] text-gray-500">À payer</span>
            <span className="text-[19px] font-bold tabular-nums">{formatCurrency(home.to_pay.amount)}</span>
            <span className="text-[12px] text-gray-500">{plural(home.to_pay.count, 'facture', 'factures')}</span>
          </Link>
          <Link to="/invoices?status=due_soon" className="bg-white border border-gray-200 rounded-[14px] p-[14px] flex flex-col gap-1 text-gray-900 hover:text-gray-900">
            <span className="text-[12px] text-gray-500">Sous 7 jours</span>
            <span className="text-[19px] font-bold tabular-nums">{formatCurrency(home.due_soon.amount)}</span>
            <span className="text-[12px] text-gray-500">{plural(home.due_soon.count, 'facture', 'factures')}</span>
          </Link>
        </div>
        <Card>
          <h2 className="m-0 px-4 pt-[14px] pb-1.5 text-[15px] font-semibold">À traiter</h2>
          {n ? (
            <ul className="m-0 p-0 list-none [&>li:first-child>a]:border-t-0">
              {home.todo.map((item) => <MobileTodoRow key={`${item.kind}-${item.invoice_type || 'colis'}-${item.id}`} item={item} />)}
            </ul>
          ) : (
            <p className="px-4 pb-4 text-[14px] text-gray-500">Rien à traiter. Factures et colis sont à jour.</p>
          )}
        </Card>
      </div>

      {/* Desktop */}
      <section aria-label="Montants" className="hidden md:grid gap-4 grid-cols-[repeat(auto-fit,minmax(min(300px,100%),1fr))]">
        <Amount
          to="/invoices?status=unpaid"
          label="À payer"
          amount={home.to_pay.amount}
          sub={`${plural(home.to_pay.count, 'facture', 'factures')} · FRET et DDQ`}
        />
        <OverdueCard overdue={home.overdue} onPayAll={() => setConfirmAll(true)} />
        <Amount
          to="/invoices?status=due_soon"
          label="Échéance sous 7 jours"
          amount={home.due_soon.amount}
          sub={home.due_soon.count
            ? `${plural(home.due_soon.count, 'facture', 'factures')} · prochaine le ${dayMonth(home.due_soon.next_due)}`
            : 'Rien cette semaine'}
        />
      </section>

      <div className="hidden md:flex flex-wrap gap-6 items-start">
        <Card className="flex-[999_1_560px] min-w-0">
          <CardHead title="À traiter" right={<span className="text-[13px] text-gray-500">{plural(n, 'point', 'points')}</span>} />
          {n ? (
            <ul className="m-0 p-0 list-none">
              {home.todo.map((item) => (
                <TodoRow
                  key={`${item.kind}-${item.invoice_type || 'colis'}-${item.id}`}
                  item={item}
                  onPay={payOne}
                  paying={payingId === `${item.invoice_type}-${item.id}`}
                  onStandalone={(it) => standalone.mutate(it)}
                  standalonePending={standalone.isPending}
                />
              ))}
            </ul>
          ) : (
            <p className="m-0 px-5 py-4 text-[14px] text-gray-500">Rien à traiter. Factures et colis sont à jour.</p>
          )}
        </Card>

        <aside className="flex-[1_1_320px] min-w-0 flex flex-col gap-6">
          <Card>
            <CardHead
              title="Colis en route"
              right={<Link to="/colis" className="text-[13px] font-medium text-dhl-red hover:text-dhl-red hover:underline">Tout voir</Link>}
            />
            {home.in_transit.length ? (
              <ul className="m-0 py-2 list-none">
                {home.in_transit.slice(0, 6).map((p) => <RoadItem key={p.id} p={p} />)}
              </ul>
            ) : (
              <p className="m-0 px-5 py-4 text-[14px] text-gray-500">Aucun colis en route.</p>
            )}
          </Card>
          {stats && (
            <p className="m-0 text-[13px] leading-[1.6] text-gray-500">
              <button type="button" onClick={() => navigate('/invoices?type=fret&status=all')} className="hover:text-gray-900">{plural(stats.total_fret, 'facture FRET', 'factures FRET')}</button>
              {' · '}
              <button type="button" onClick={() => navigate('/invoices?type=fddq&status=all')} className="hover:text-gray-900">{plural(stats.total_fddq, 'DDQ', 'DDQ')}</button>
              {matchPct !== null && <> · {matchPct} % des DDQ reliées à une FRET</>}
              {stats.standalone_fddq > 0 && <> · {plural(stats.standalone_fddq, 'DDQ seule', 'DDQ seules')}</>}
            </p>
          )}
        </aside>
      </div>

      {confirmAll && (
        <PayAllDialog
          items={overdueItems}
          total={home.overdue.amount}
          count={home.overdue.count}
          pending={payAll.isPending}
          onCancel={() => setConfirmAll(false)}
          onConfirm={() => { rememberPayment(overdueItems); payAll.mutate() }}
        />
      )}
    </Page>
  )
}

export default Home
