/**
 * Payment status hooks — keep invoice payment status in sync with Odoo
 * without manual refreshes, while avoiding hammering the backend
 * (every check is a full Odoo round trip server-side).
 */
import { useEffect, useState } from 'react'
import { refreshPaymentStatus, checkInvoiceOdooStatus } from '../api'

// ---- Pending payment marker (set when returning from PayZen) ----

const PENDING_KEY = 'dhl-pending-payment'
const PENDING_TTL_MS = 3 * 60 * 1000 // give up fast-polling after 3 min

export function markPaymentPending(type, id) {
  try {
    sessionStorage.setItem(PENDING_KEY, JSON.stringify({ type, id: String(id), at: Date.now() }))
  } catch { /* storage unavailable (private mode) — polling just won't happen */ }
}

export function getPendingPayment(type, id) {
  try {
    const raw = sessionStorage.getItem(PENDING_KEY)
    if (!raw) return null
    const data = JSON.parse(raw)
    if (Date.now() - data.at > PENDING_TTL_MS) {
      sessionStorage.removeItem(PENDING_KEY)
      return null
    }
    if (type && (data.type !== type || data.id !== String(id))) return null
    return data
  } catch {
    return null
  }
}

export function clearPendingPayment() {
  try { sessionStorage.removeItem(PENDING_KEY) } catch { /* ignore */ }
}

// ---- Throttle bookkeeping (module-level, shared across component mounts) ----

const lastRun = {}
function shouldRun(key, minIntervalMs) {
  const now = Date.now()
  if (lastRun[key] && now - lastRun[key] < minIntervalMs) return false
  lastRun[key] = now
  return true
}

/** Invalidate every query that displays an invoice payment status. */
export function invalidateInvoiceQueries(queryClient) {
  queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
  queryClient.invalidateQueries({ queryKey: ['invoices-recent'] })
  queryClient.invalidateQueries({ queryKey: ['fret-invoices'] })
  queryClient.invalidateQueries({ queryKey: ['fddq-invoices'] })
  queryClient.invalidateQueries({ queryKey: ['overdue-invoices'] })
  queryClient.invalidateQueries({ queryKey: ['accounting-summary'] })
  queryClient.invalidateQueries({ queryKey: ['stats'] })
}

/**
 * List pages: refresh all unpaid statuses from Odoo on mount/focus,
 * at most once per minute across the whole app.
 */
export function useGlobalStatusRefresh(queryClient) {
  useEffect(() => {
    const doRefresh = () => {
      if (!shouldRun('global-refresh', 60 * 1000)) return
      refreshPaymentStatus()
        .then((res) => {
          if (res.updated?.length > 0) invalidateInvoiceQueries(queryClient)
        })
        .catch(() => {}) // silent fail — next mount/focus will retry
    }
    doRefresh()
    window.addEventListener('focus', doRefresh)
    return () => window.removeEventListener('focus', doRefresh)
  }, [queryClient])
}

/**
 * Detail pages: keep one invoice's status fresh.
 *
 * - Normal mode: a single per-invoice Odoo check on mount/focus (throttled 30s).
 * - Confirmation mode (user just came back from PayZen): poll every 4s until
 *   the invoice flips to paid, so the badge updates in front of the user
 *   without any refresh or action.
 *
 * Returns { confirming } — true while a just-made payment awaits confirmation.
 */
export function useInvoiceStatusWatcher(type, id, status, queryClient) {
  const [confirming, setConfirming] = useState(() => !!getPendingPayment(type, id))

  // Stop the confirmation banner as soon as the invoice reports paid
  useEffect(() => {
    if (status === 'paid' && confirming) {
      setConfirming(false)
      clearPendingPayment()
    }
  }, [status, confirming])

  useEffect(() => {
    if (!id) return undefined
    let cancelled = false
    let timer = null

    const check = async () => {
      try {
        const res = await checkInvoiceOdooStatus(type, id)
        if (cancelled) return false
        if (res.updated || res.new_status === 'paid') {
          queryClient.invalidateQueries({ queryKey: [`${type}-invoice`, id] })
          invalidateInvoiceQueries(queryClient)
        }
        return res.new_status === 'paid'
      } catch {
        return false
      }
    }

    if (getPendingPayment(type, id)) {
      setConfirming(true)
      const poll = async () => {
        const paid = await check()
        if (cancelled) return
        if (paid) {
          clearPendingPayment()
          setConfirming(false)
          return
        }
        if (!getPendingPayment(type, id)) {
          // TTL expired — fall back to the normal throttled checks
          setConfirming(false)
          return
        }
        timer = setTimeout(poll, 4000)
      }
      poll()
    } else if (shouldRun(`check:${type}:${id}`, 30 * 1000)) {
      check()
    }

    const onFocus = () => {
      if (shouldRun(`check:${type}:${id}`, 30 * 1000)) check()
    }
    window.addEventListener('focus', onFocus)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
      window.removeEventListener('focus', onFocus)
    }
  }, [type, id, queryClient])

  return { confirming }
}
