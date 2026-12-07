import { useCallback, useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { refreshPaymentStatus, checkInvoiceOdooStatus, processPaymentReturn } from '../api'
import { recallPayment } from '../lib/payment'
import { formatCurrency } from '../lib/utils'
import { Btn, Card, MobileBar, Tag } from './ui/mk'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const LOOK = {
  checking: { bg: 'bg-[#F3F4F6]', stroke: '#4B5563', icon: null },
  pending: { bg: 'bg-[#FEF3C7]', stroke: '#92400E', icon: [<circle key="c" cx="12" cy="12" r="9" />, <path key="p" d="M12 7v5l3 2" />] },
  success: { bg: 'bg-[#D1FAE5]', stroke: '#047857', icon: [<path key="p" d="M5 12l5 5 9-10" />] },
  error: { bg: 'bg-[#FEE2E2]', stroke: '#B91C1C', icon: [<path key="p" d="M12 7.5v5.5M12 16.5v.5" />, <circle key="c" cx="12" cy="12" r="9" />] },
}

function StateIcon({ state }) {
  const look = LOOK[state]
  return (
    <div className={`w-[52px] h-[52px] rounded-full flex items-center justify-center ${look.bg}`}>
      {look.icon ? (
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke={look.stroke} strokeWidth={2.5} aria-hidden="true">{look.icon}</svg>
      ) : (
        <span className="w-6 h-6 rounded-full border-[3px] border-gray-300 border-t-gray-700 animate-spin" aria-hidden="true" />
      )}
    </div>
  )
}

/**
 * Back from PayZen (mockup "Retour de paiement"). One invoice
 * (?type=fret&id=12) or the grouped payment of overdue invoices (?type=overdue).
 * Odoo can take a while to confirm: the page checks a few times, then lets the
 * user check again.
 */
function PaymentReturn() {
  const [params] = useSearchParams()
  const queryClient = useQueryClient()
  const invoiceType = params.get('type')
  const invoiceId = params.get('id')
  const isGroup = invoiceType === 'overdue'
  const valid = isGroup || (['fret', 'fddq'].includes(invoiceType) && invoiceId)

  const [items, setItems] = useState(() => {
    const remembered = recallPayment()
    if (isGroup) return remembered.filter((i) => i.invoice_number)
    const mine = remembered.find((i) => i.invoice_type === invoiceType && String(i.id) === String(invoiceId))
    return [{ invoice_type: invoiceType, id: Number(invoiceId), invoice_number: mine?.invoice_number, amount: mine?.amount }]
  })
  const [paid, setPaid] = useState(() => new Set())
  const [state, setState] = useState(valid ? 'checking' : 'error')
  const [receipt, setReceipt] = useState(false)
  const running = useRef(false)

  const invalidate = useCallback(() => {
    for (const key of ['all-invoices', 'invoices', 'invoice', 'home', 'stats', 'envois', 'envoi', 'overdue-invoices', 'accounting-summary', 'monthly-breakdown']) {
      queryClient.invalidateQueries({ queryKey: [key] })
    }
  }, [queryClient])

  const check = useCallback(async (first) => {
    if (running.current) return
    running.current = true
    setState('checking')
    try {
      if (isGroup) {
        // Odoo reconciles the grouped payment invoice by invoice
        for (const delay of first ? [2000, 4000, 6000] : [0]) {
          await sleep(delay)
          const res = await refreshPaymentStatus().catch(() => null)
          const done = (res?.updated || []).filter((u) => u.new_status === 'paid')
          if (done.length) {
            invalidate()
            setPaid((prev) => new Set([...prev, ...done.map((u) => `${u.type}-${u.id}`)]))
            setItems((prev) => {
              const known = new Set(prev.map((i) => `${i.invoice_type}-${i.id}`))
              const extra = done.filter((u) => !known.has(`${u.type}-${u.id}`)).map((u) => ({ invoice_type: u.type, id: u.id, invoice_number: u.invoice_number }))
              return [...prev, ...extra]
            })
            setState('success')
            return
          }
        }
        setState('pending')
        return
      }

      if (first) {
        const data = await processPaymentReturn(invoiceType, invoiceId)
        setReceipt(!!data?.receipt_saved)
        if (data?.status === 'paid') {
          invalidate()
          setPaid(new Set([`${invoiceType}-${invoiceId}`]))
          setState('success')
          return
        }
      }
      for (const delay of first ? [3000, 5000, 8000] : [0]) {
        await sleep(delay)
        const res = await checkInvoiceOdooStatus(invoiceType, invoiceId).catch(() => null)
        if (res?.new_status === 'paid' || res?.status === 'paid') {
          invalidate()
          setPaid(new Set([`${invoiceType}-${invoiceId}`]))
          setState('success')
          return
        }
      }
      await refreshPaymentStatus().catch(() => null)
      invalidate()
      setState('pending')
    } catch {
      setState('error')
    } finally {
      running.current = false
    }
  }, [invalidate, invoiceId, invoiceType, isGroup])

  useEffect(() => {
    if (valid) check(true)
  }, [valid, check])

  // Check again when the user comes back to the tab
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === 'visible' && state === 'pending') check(false)
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [check, state])

  const shown = state === 'success' && isGroup ? items.filter((i) => paid.has(`${i.invoice_type}-${i.id}`)) : items
  const listed = shown.filter((i) => i.invoice_number)
  const total = shown.reduce((s, i) => s + (Number(i.amount) || 0), 0)
  const allAmounts = shown.length > 0 && shown.every((i) => i.amount != null)
  const single = !isGroup
  const invoiceLink = single ? `/invoices/${invoiceType}/${invoiceId}?status=all` : '/invoices?status=all'

  let title
  let text
  if (state === 'checking') {
    title = 'Vérification du paiement…'
    text = 'On demande à Odoo si le paiement est passé. Ça peut prendre quelques secondes.'
  } else if (state === 'success') {
    title = allAmounts ? `${formatCurrency(total)} payé${single ? '' : 's'}` : 'Paiement confirmé'
    text = single
      ? `${listed[0]?.invoice_number ? `La facture ${listed[0].invoice_number}` : 'La facture'} est marquée payée.${receipt ? ' Le reçu PayZen est enregistré comme preuve de paiement.' : ''}`
      : `${shown.length > 1 ? `Les ${shown.length} factures sont marquées payées` : 'La facture est marquée payée'} dans Odoo.`
  } else if (state === 'pending') {
    title = 'Paiement en cours de vérification'
    text = 'Odoo n’a pas encore confirmé le paiement. L’app revérifie à chaque retour sur l’écran ; tu peux aussi le faire maintenant.'
  } else {
    title = 'Paiement introuvable'
    text = valid
      ? 'La vérification auprès d’Odoo a échoué. Réessaie dans un instant, ou regarde la facture dans Factures.'
      : 'Ce lien de retour ne dit pas quelle facture a été payée. Regarde dans Factures si elle est passée en payée.'
  }

  return (
    <>
      <MobileBar title="Retour de paiement" back="/invoices" />
      <div className="mx-auto w-full max-w-[588px] px-4 md:px-6 pt-5 md:pt-10 pb-12 flex flex-col gap-5">
        <h1 className="hidden md:block m-0 text-[28px] font-bold tracking-[-0.02em]">Retour de paiement</h1>
        <Card className="p-6 md:p-7 flex flex-col gap-4" aria-live="polite">
          <StateIcon state={state} />
          <h2 className="m-0 text-[22px] font-bold">{title}</h2>
          <p className="m-0 text-[14px] leading-[1.5] text-gray-600">{text}</p>
          {listed.length > 0 && state !== 'error' && (
            <ul className="m-0 p-0 list-none">
              {listed.map((i) => {
                const ok = paid.has(`${i.invoice_type}-${i.id}`)
                return (
                  <li key={`${i.invoice_type}-${i.id}`} className="flex justify-between items-center gap-3 py-2 border-t border-gray-100 text-[14px]">
                    <span>{i.invoice_number}</span>
                    {state === 'checking' ? <Tag>Vérification</Tag> : ok ? <Tag tone="green">Payée</Tag> : <Tag tone="amber">En attente</Tag>}
                  </li>
                )
              })}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            {state === 'success' ? (
              <>
                <Btn variant="dark" className="px-4" to={invoiceLink}>Voir {single ? 'la facture' : 'les factures'}</Btn>
                <Btn to="/">Retour à l’accueil</Btn>
              </>
            ) : (
              <>
                {valid && (
                  <Btn variant="dark" className="px-4" disabled={state === 'checking'} onClick={() => check(false)}>
                    {state === 'checking' ? 'Vérification…' : 'Vérifier sur Odoo'}
                  </Btn>
                )}
                <Btn to={invoiceLink}>Retour aux factures</Btn>
              </>
            )}
          </div>
        </Card>
      </div>
    </>
  )
}

export default PaymentReturn
