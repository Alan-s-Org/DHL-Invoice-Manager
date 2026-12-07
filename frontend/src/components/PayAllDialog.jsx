import { formatCurrency } from '../lib/utils'

const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`

/**
 * Confirmation before the grouped PayZen payment of every overdue invoice.
 * items: { invoice_type, id, invoice_number, amount, days_overdue }
 */
function PayAllDialog({ items, total, count = items.length, onCancel, onConfirm, pending }) {
  const hidden = Math.max(0, count - items.length)
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-gray-900/45 px-4 py-6 md:pt-24 overflow-y-auto">
      <div role="dialog" aria-modal="true" aria-labelledby="payall-title" className="w-full max-w-md max-h-[calc(100dvh-3rem)] flex flex-col rounded-2xl bg-white shadow-xl">
        <div className="px-5 pt-5">
          <h2 id="payall-title" className="text-lg font-semibold text-gray-900">
            Payer {plural(count, 'facture en retard', 'factures en retard')}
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
          {hidden > 0 && (
            <li className="px-3 py-2 text-sm text-gray-500">et {plural(hidden, 'autre facture', 'autres factures')}, comprises dans le total</li>
          )}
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

export default PayAllDialog
