import { useState, useEffect } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { markPaymentPending, clearPendingPayment, invalidateInvoiceQueries } from '../hooks/usePaymentStatus'
import { refreshPaymentStatus } from '../api'

const API_BASE = '/api'

/**
 * Landing page after PayZen redirects back to the app.
 *
 * Does one quick server-side check (which also saves the PayZen receipt when
 * the payment is already visible in Odoo), then routes to the invoice page.
 * If Odoo hasn't confirmed yet, the invoice page keeps polling and the badge
 * flips to "Payé" on its own — the user never needs to refresh.
 */
function PaymentReturn() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const invoiceType = searchParams.get('type')
  const invoiceId = searchParams.get('id')

  const [status, setStatus] = useState('processing') // processing, success, pending, error
  const [result, setResult] = useState(null)

  useEffect(() => {
    // Legacy: group payments (removed feature) initiated before the update
    // still return with type=overdue and no id — refresh statuses once and
    // route back to the invoice list.
    if (invoiceType === 'overdue') {
      refreshPaymentStatus()
        .then((res) => {
          if (res.updated?.length > 0) invalidateInvoiceQueries(queryClient, res.updated)
        })
        .catch(() => {})
        .finally(() => navigate('/invoices'))
      return
    }

    if (!invoiceType || !invoiceId) {
      setStatus('error')
      return
    }

    const goToInvoice = (delay) => {
      setTimeout(() => navigate(`/${invoiceType}/${invoiceId}`), delay)
    }

    const processReturn = async () => {
      try {
        const response = await fetch(
          `${API_BASE}/payment-return?invoice_type=${invoiceType}&invoice_id=${invoiceId}`,
          { method: 'POST', credentials: 'include' }
        )

        if (!response.ok) throw new Error('Erreur lors du traitement')

        const data = await response.json()
        setResult(data)
        invalidateInvoiceQueries(queryClient, [{ type: invoiceType, id: invoiceId }])

        if (data.status === 'paid') {
          clearPendingPayment()
          setStatus('success')
          goToInvoice(2000)
        } else {
          // Not confirmed yet (PayZen → Odoo can lag a little). Hand off to
          // the invoice page, which polls until the status flips.
          markPaymentPending(invoiceType, invoiceId)
          setStatus('pending')
          goToInvoice(1500)
        }
      } catch (e) {
        console.error('[PaymentReturn] Error:', e)
        // Still let the invoice page poll — the payment may well have gone through
        markPaymentPending(invoiceType, invoiceId)
        setStatus('error')
        goToInvoice(2500)
      }
    }

    processReturn()
  }, [invoiceType, invoiceId, navigate, queryClient])

  return (
    <div className="min-h-[60vh] flex items-center justify-center">
      <div className="card max-w-md w-full mx-4 text-center p-8">
        {status === 'processing' && (
          <>
            <div className="w-16 h-16 border-4 border-gray-200 border-t-dhl-red rounded-full animate-spin mx-auto mb-6"></div>
            <h2 className="text-xl font-semibold mb-2">Traitement du paiement...</h2>
            <p className="text-gray-500 text-sm">
              Verification du statut aupres de votre banque
            </p>
          </>
        )}

        {status === 'success' && (
          <>
            <div className="w-16 h-16 bg-green-100 rounded-full flex items-center justify-center mx-auto mb-6">
              <svg className="w-8 h-8 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
              </svg>
            </div>
            <h2 className="text-xl font-semibold mb-2 text-green-700">Paiement confirme</h2>
            <p className="text-gray-600 mb-1">
              Facture <span className="font-bold">{result?.invoice_number}</span>
            </p>
            {result?.receipt_saved && (
              <p className="text-sm text-green-600 mb-4">
                Recu PayZen sauvegarde automatiquement
              </p>
            )}
            <p className="text-sm text-gray-400">Redirection en cours...</p>
          </>
        )}

        {status === 'pending' && (
          <>
            <div className="w-16 h-16 bg-yellow-100 rounded-full flex items-center justify-center mx-auto mb-6">
              <svg className="w-8 h-8 text-yellow-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
            <h2 className="text-xl font-semibold mb-2 text-yellow-700">Paiement en cours de confirmation</h2>
            <p className="text-gray-600 mb-1">
              Facture <span className="font-bold">{result?.invoice_number}</span>
            </p>
            <p className="text-sm text-gray-500 mb-4">
              Le statut se mettra a jour automatiquement sur la facture, sans action de votre part.
            </p>
            <p className="text-sm text-gray-400">Redirection en cours...</p>
          </>
        )}

        {status === 'error' && (
          <>
            <div className="w-16 h-16 bg-red-100 rounded-full flex items-center justify-center mx-auto mb-6">
              <svg className="w-8 h-8 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L3.268 16.5c-.77.833.192 2.5 1.732 2.5z" />
              </svg>
            </div>
            <h2 className="text-xl font-semibold mb-2 text-red-700">Verification impossible</h2>
            <p className="text-gray-500 text-sm mb-4">
              Le statut sera verifie automatiquement sur la page de la facture.
            </p>
          </>
        )}

        {/* Manual link to go back */}
        {invoiceType && invoiceId ? (
          <button
            onClick={() => navigate(`/${invoiceType}/${invoiceId}`)}
            className="mt-4 text-dhl-red hover:underline text-sm"
          >
            Voir la facture
          </button>
        ) : (
          <button
            onClick={() => navigate('/invoices')}
            className="mt-4 text-dhl-red hover:underline text-sm"
          >
            Voir les factures
          </button>
        )}
      </div>
    </div>
  )
}

export default PaymentReturn
