import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchHome, fetchStats, getOverduePaymentUrl, getPaymentUrl, toggleFddqStandalone } from '../api'
import { formatCurrency } from '../lib/utils'
import { goToPayment } from '../lib/payment'

const dayMonth = (iso) =>
  iso ? new Date(`${iso}T00:00:00`).toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' }) : null

const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`

const BADGES = {
  overdue: ['En retard', 'bg-red-100 text-red-800'],
  orphan: ['Orpheline', 'bg-amber-100 text-amber-900'],
  customs: ['Douane', 'bg-blue-100 text-blue-800'],
  exception: ['Incident', 'bg-red-100 text-red-800'],
}

const invoicePath = (type, id) => (type === 'fret' ? `/fret/${id}` : `/fddq/${id}`)
const parcelPath = (awb) => `/tracking?search=${encodeURIComponent(awb)}`

function Kpi({ to, label, amount, sub, tone, action }) {
  return (
    <div className={`relative rounded-2xl border bg-white p-4 md:p-5 ${tone === 'red' ? 'border-red-200' : 'border-gray-200'}`}>
      <Link to={to} className="block after:absolute after:inset-0 after:content-['']">
        <span className={`text-sm font-medium ${tone === 'red' ? 'text-red-700' : 'text-gray-600'}`}>{label}</span>
      </Link>
      <p className="mt-1 text-2xl md:text-3xl font-bold tabular-nums text-gray-900">{formatCurrency(amount)}</p>
      <div className="mt-1 flex items-center justify-between gap-3">
        <span className="text-sm text-gray-500">{sub}</span>
        {action && <div className="relative z-10">{action}</div>}
      </div>
    </div>
  )
}

function PayAllDialog({ items, total, onCancel, onConfirm, pending }) {
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-gray-900/45 px-4 py-6 md:pt-24 overflow-y-auto">
      <div role="dialog" aria-modal="true" aria-labelledby="payall-title" className="w-full max-w-md max-h-[calc(100dvh-3rem)] flex flex-col rounded-2xl bg-white shadow-xl">
        <div className="px-5 pt-5">
          <h2 id="payall-title" className="text-lg font-semibold text-gray-900">
            Payer {plural(items.length, 'facture en retard', 'factures en retard')}
          </h2>
          <p className="text-sm text-gray-500">Un seul paiement pour toutes.</p>
        </div>
        <ul className="mx-5 mt-4 min-h-0 overflow-y-auto divide-y divide-gray-100 rounded-xl border border-gray-200">
          {items.map((t) => (
            <li key={`${t.invoice_type}-${t.id}`} className="flex justify-between gap-3 px-3 py-2 text-sm">
              <span>{t.invoice_number} <span className="text-gray-500">· {t.invoice_type === 'fret' ? 'FRET' : 'DDQ'}, J+{t.days_overdue}</span></span>
              <span className="tabular-nums font-medium">{formatCurrency(t.amount)}</span>
            </li>
          ))}
          <li className="flex justify-between px-3 py-2 text-sm font-semibold">
            <span>Total</span><span className="tabular-nums">{formatCurrency(total)}</span>
          </li>
        </ul>
        <p className="px-5 pt-3 text-sm text-gray-600">
          Tu vas passer sur la page de paiement sécurisée PayZen (portail Antelope). Tu reviens ici automatiquement à la fin.
        </p>
        <div className="flex justify-end gap-2 p-5">
          <button onClick={onCancel} className="h-10 px-4 rounded-lg border border-gray-200 text-sm font-medium">Annuler</button>
          <button onClick={onConfirm} disabled={pending} className="h-10 px-4 rounded-lg bg-dhl-red text-white text-sm font-semibold disabled:opacity-60">
            {pending ? 'Ouverture…' : 'Continuer vers le paiement'}
          </button>
        </div>
      </div>
    </div>
  )
}

function TodoRow({ item, onPay, paying, onStandalone, standalonePending }) {
  const [label, cls] = BADGES[item.kind]
  let title, sub, actions
  if (item.kind === 'overdue') {
    const type = item.invoice_type === 'fret' ? 'FRET' : 'DDQ'
    const awb = item.invoice_type === 'fret'
      ? (item.shipment_count ? `, ${plural(item.shipment_count, 'AWB', 'AWB')}` : '')
      : (item.awb_number ? `, AWB ${item.awb_number}` : '')
    title = `${item.invoice_number} · ${formatCurrency(item.amount)}`
    sub = `Échue depuis ${plural(item.days_overdue, 'jour', 'jours')} · ${type}${awb}`
    actions = (
      <>
        <button onClick={() => onPay(item)} disabled={paying} className="h-9 px-3 rounded-lg bg-dhl-red text-white text-sm font-semibold disabled:opacity-60">
          {paying ? 'Ouverture…' : 'Payer'}
        </button>
        <Link to={invoicePath(item.invoice_type, item.id)} className="h-9 px-3 inline-flex items-center rounded-lg border border-gray-200 text-sm font-medium">Ouvrir</Link>
      </>
    )
  } else if (item.kind === 'orphan') {
    title = `${item.invoice_number} · ${item.awb_number ? `AWB ${item.awb_number}` : 'sans AWB'}`
    sub = 'Aucune facture FRET trouvée pour cet AWB'
    actions = (
      <>
        <button onClick={() => onStandalone(item)} disabled={standalonePending} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium disabled:opacity-60">
          Marquer DDQ seule
        </button>
        <Link to={invoicePath('fddq', item.id)} className="h-9 px-3 inline-flex items-center rounded-lg border border-gray-200 text-sm font-medium">Ouvrir</Link>
      </>
    )
  } else {
    title = `AWB ${item.awb_number}${item.label ? ` · ${item.label}` : ''}`
    sub = item.detail || (item.kind === 'customs' ? 'Retenu en douane' : 'Incident de livraison')
    actions = (
      <Link to={parcelPath(item.awb_number)} className="h-9 px-3 inline-flex items-center rounded-lg border border-gray-200 text-sm font-medium">Voir le colis</Link>
    )
  }
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
      <span className={`hidden md:inline-block w-24 shrink-0 text-center text-xs font-semibold rounded-md px-2 py-1 ${cls}`}>{label}</span>
      <div className="min-w-[12rem] flex-1">
        <span className={`md:hidden inline-block mb-1 text-xs font-semibold rounded-md px-2 py-0.5 ${cls}`}>{label}</span>
        <div className="text-sm font-semibold text-gray-900">{title}</div>
        <div className="text-sm text-gray-500">{sub}</div>
      </div>
      <div className="flex gap-2 ml-auto">{actions}</div>
    </li>
  )
}

function Home() {
  const queryClient = useQueryClient()
  const [error, setError] = useState(null)
  const [payingId, setPayingId] = useState(null)
  const [confirmAll, setConfirmAll] = useState(false)

  const { data: home, isLoading, error: homeError, refetch: refetchHome, isFetching: homeFetching } = useQuery({ queryKey: ['home'], queryFn: fetchHome })
  const { data: stats } = useQuery({ queryKey: ['stats'], queryFn: fetchStats })

  const payOne = async (item) => {
    setError(null)
    setPayingId(`${item.invoice_type}-${item.id}`)
    try {
      if (!goToPayment(await getPaymentUrl(item.invoice_type, item.id))) {
        throw new Error('Odoo n’a pas renvoyé de lien de paiement.')
      }
    } catch (e) {
      setError(`Paiement de ${item.invoice_number} impossible : ${e.message}`)
      setPayingId(null)
    }
  }

  const payAll = useMutation({
    mutationFn: getOverduePaymentUrl,
    onSuccess: (result) => {
      if (!goToPayment(result)) {
        setConfirmAll(false)
        setError('Odoo n’a pas renvoyé de lien de paiement groupé.')
      }
    },
    onError: (e) => {
      setConfirmAll(false)
      setError(`Paiement groupé impossible : ${e.message}`)
    },
  })

  const standalone = useMutation({
    mutationFn: (item) => toggleFddqStandalone(item.id, true),
    onSuccess: () => queryClient.invalidateQueries(),
    onError: (e) => setError(e.message),
  })

  if (!home && homeError && !isLoading) {
    return (
      <div role="alert" className="rounded-2xl border border-red-200 bg-white p-6 text-center">
        <p className="font-medium text-gray-900">Impossible de charger l’accueil.</p>
        <p className="mt-1 text-sm text-gray-500">{homeError.message}</p>
        <button onClick={() => refetchHome()} disabled={homeFetching} className="mt-4 h-10 px-4 rounded-lg bg-gray-900 text-white text-sm font-semibold disabled:opacity-60">
          {homeFetching ? 'Nouvel essai…' : 'Réessayer'}
        </button>
      </div>
    )
  }

  if (isLoading || !home) {
    return (
      <div className="space-y-4" aria-busy="true">
        <div className="h-8 w-40 rounded bg-gray-200 animate-pulse" />
        <div className="grid gap-4 md:grid-cols-3">
          {[0, 1, 2].map((i) => <div key={i} className="h-32 rounded-2xl bg-gray-200 animate-pulse" />)}
        </div>
        <div className="h-64 rounded-2xl bg-gray-200 animate-pulse" />
      </div>
    )
  }

  const overdueItems = home.todo.filter((t) => t.kind === 'overdue')
  const todayLabel = new Date(`${home.today}T00:00:00`).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
  const n = home.todo.length
  const matchPct = stats?.total_fddq ? Math.round((stats.matched_fddq / stats.total_fddq) * 100) : null

  return (
    <>
      <div className="space-y-6 pb-8">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">À faire</h1>
          <p className="text-sm text-gray-500 first-letter:uppercase">
            {todayLabel} · {n ? `${plural(n, 'point demande', 'points demandent')} ton attention` : 'rien à traiter'}
          </p>
        </div>

        {error && (
          <div role="alert" className="flex items-start justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            <span>{error}</span>
            <button onClick={() => setError(null)} className="font-medium underline">OK</button>
          </div>
        )}

        <div className="grid gap-4 md:grid-cols-3">
          <Kpi
            to="/invoices?status=unpaid"
            label="À payer"
            amount={home.to_pay.amount}
            sub={`${plural(home.to_pay.count, 'facture', 'factures')} · FRET et DDQ`}
          />
          <Kpi
            to="/invoices?status=overdue"
            label="En retard"
            tone={home.overdue.count ? 'red' : undefined}
            amount={home.overdue.amount}
            sub={home.overdue.count
              ? `${plural(home.overdue.count, 'facture', 'factures')}, la plus ancienne à J+${home.overdue.oldest_days}`
              : 'Aucune facture en retard'}
            action={home.overdue.count > 0 && (
              <button onClick={() => setConfirmAll(true)} className="h-9 px-3 rounded-lg bg-dhl-red text-white text-sm font-semibold">
                Payer tout
              </button>
            )}
          />
          <Kpi
            to="/invoices?status=due_soon"
            label="Échéance sous 7 jours"
            amount={home.due_soon.amount}
            sub={home.due_soon.count
              ? `${plural(home.due_soon.count, 'facture', 'factures')} · prochaine le ${dayMonth(home.due_soon.next_due)}`
              : 'Rien cette semaine'}
          />
        </div>

        <section className="rounded-2xl border border-gray-200 bg-white">
          <h2 className="px-4 pt-4 pb-2 text-base font-semibold text-gray-900">À traiter</h2>
          {n ? (
            <ul className="divide-y divide-gray-100">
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
            <p className="px-4 pb-4 text-sm text-gray-500">Rien à traiter. Factures et colis sont à jour.</p>
          )}
        </section>

        <section className="rounded-2xl border border-gray-200 bg-white">
          <div className="flex items-center justify-between px-4 pt-4 pb-2">
            <h2 className="text-base font-semibold text-gray-900">Colis en route</h2>
            <Link to="/tracking" className="text-sm font-medium text-gray-600 hover:text-gray-900">Tout voir</Link>
          </div>
          {home.in_transit.length ? (
            <ul className="divide-y divide-gray-100">
              {home.in_transit.slice(0, 5).map((p) => (
                <li key={p.id}>
                  <Link to={parcelPath(p.awb_number)} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-3 hover:bg-gray-50">
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-gray-900">{p.label || `AWB ${p.awb_number}`}</div>
                      <div className="text-sm text-gray-500">
                        {p.label ? `AWB ${p.awb_number} · ` : ''}{p.shipment_type === 'outgoing' ? 'Envoi' : 'Réception'}
                        {p.location ? ` · ${p.location}` : ''}
                      </div>
                    </div>
                    {p.estimated_delivery && (
                      <span className="text-sm text-gray-600">Prévu {dayMonth(p.estimated_delivery)}</span>
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-4 pb-4 text-sm text-gray-500">Aucun colis en route.</p>
          )}
        </section>

        {stats && (
          <nav aria-label="Vue d'ensemble" className="flex flex-wrap gap-x-5 gap-y-2 text-sm text-gray-500">
            <Link to="/fret" className="hover:text-gray-900">{plural(stats.total_fret, 'facture FRET', 'factures FRET')}</Link>
            <Link to="/fddq" className="hover:text-gray-900">{plural(stats.total_fddq, 'facture DDQ', 'factures DDQ')}</Link>
            {matchPct !== null && <span>{matchPct} % des DDQ reliées à une FRET</span>}
            {stats.standalone_fddq > 0 && <span>{plural(stats.standalone_fddq, 'DDQ seule', 'DDQ seules')}</span>}
          </nav>
        )}
      </div>

      {confirmAll && (
        <PayAllDialog
          items={overdueItems}
          total={home.overdue.amount}
          pending={payAll.isPending}
          onCancel={() => setConfirmAll(false)}
          onConfirm={() => payAll.mutate()}
        />
      )}
    </>
  )
}

export default Home
