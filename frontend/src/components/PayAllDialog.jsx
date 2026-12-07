import { useEffect, useRef } from 'react'
import { formatCurrency } from '../lib/utils'
import { CloseBtn, plural } from './ui/mk'

/**
 * Confirmation before the grouped PayZen payment of every overdue invoice.
 * A centred dialog on desktop, a bottom sheet on phones (mockups
 * "Paiement · confirmation" and "Mobile · Paiement").
 * items: { invoice_type, id, invoice_number, amount, days_overdue }
 */
function PayAllDialog({ items, total, count = items.length, onCancel, onConfirm, pending }) {
  const hidden = Math.max(0, count - items.length)
  const confirmRef = useRef(null)

  useEffect(() => {
    confirmRef.current?.focus()
  }, [])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onCancel()
      }
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [onCancel])

  const kind = (t) => (t.invoice_type === 'fret' ? 'FRET' : 'DDQ')

  return (
    <div className="fixed inset-0 z-50 flex items-end md:items-start justify-center bg-[rgba(17,24,39,0.45)] md:px-4 md:pt-[120px] md:pb-8 overflow-y-auto" onClick={onCancel}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="payall-title"
        onClick={(e) => e.stopPropagation()}
        className="w-full md:w-[500px] max-h-[90dvh] flex flex-col bg-white rounded-t-[20px] md:rounded-[16px] shadow-[0_20px_50px_rgba(17,24,39,0.25)] px-5 pt-3 pb-8 gap-[14px] md:p-0 md:gap-0"
      >
        <div className="md:hidden w-10 h-1 rounded-[2px] bg-gray-300 self-center" />
        <div className="md:px-6 md:pt-5 md:pb-2 flex justify-between items-start">
          <div className="flex flex-col gap-1">
            <h2 id="payall-title" className="m-0 text-[20px] font-bold text-gray-900">
              Payer {plural(count, 'facture en retard', 'factures en retard')}
            </h2>
            <span className="hidden md:block text-[13px] text-gray-500">Un seul paiement pour toutes</span>
          </div>
          <CloseBtn onClick={onCancel} className="hidden md:flex" />
        </div>
        <ul className="m-0 md:px-6 md:py-2 text-[14px] min-h-0 overflow-y-auto">
          {items.map((t) => (
            <li key={`${t.invoice_type}-${t.id}`} className="flex justify-between gap-3 py-[10px] border-t border-gray-100">
              <span>
                <b className="font-normal md:font-semibold">{t.invoice_number}</b>{' '}
                <span className="md:text-gray-500">· {kind(t)}<span className="hidden md:inline">, J+{t.days_overdue}</span></span>
              </span>
              <span className="font-semibold tabular-nums">{formatCurrency(t.amount)}</span>
            </li>
          ))}
          {hidden > 0 && (
            <li className="py-[10px] border-t border-gray-100 text-gray-500">
              et {plural(hidden, 'autre facture', 'autres factures')}, comprises dans le total
            </li>
          )}
          <li className="flex justify-between pt-3 md:pt-[14px] md:pb-1 border-t border-gray-200 text-[17px] md:text-[16px] font-bold">
            <span>Total</span><span className="tabular-nums">{formatCurrency(total)}</span>
          </li>
        </ul>
        <p className="m-0 md:px-6 md:pt-2 text-[13px] leading-[1.5] text-gray-600">
          <span className="hidden md:inline">Tu vas passer sur la page de paiement sécurisée PayZen (portail Antelope). Tu reviens ici automatiquement à la fin.</span>
          <span className="md:hidden">Paiement sécurisé PayZen via le portail Antelope. Tu reviens dans l’app à la fin.</span>
        </p>
        <div className="flex flex-col-reverse md:flex-row md:justify-end gap-2 md:px-6 md:py-5">
          <button
            type="button"
            onClick={onCancel}
            className="h-12 md:h-10 px-[14px] rounded-[12px] md:rounded-[10px] md:border md:border-gray-200 bg-white text-[14px] font-medium text-gray-900 hover:bg-gray-50"
          >
            Annuler
          </button>
          <button
            type="button"
            ref={confirmRef}
            onClick={onConfirm}
            disabled={pending}
            className="h-[52px] md:h-10 px-4 rounded-[12px] md:rounded-[10px] bg-dhl-red text-white text-[16px] md:text-[14px] font-semibold hover:bg-[#B8040F] disabled:opacity-60"
          >
            {pending ? 'Ouverture…' : 'Continuer vers le paiement'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default PayAllDialog
