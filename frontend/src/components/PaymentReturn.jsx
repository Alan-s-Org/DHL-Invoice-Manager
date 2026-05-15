import { useState, useEffect } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { refreshPaymentStatus, checkInvoiceOdooStatus } from '../api'

const API_BASE = '/api'

function PaymentReturn() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const invoiceType = searchParams.get('type')
  const invoiceId = searchParams.get('id')
  const isOverdueGroup = invoiceType === 'overdue'

  const [status, setStatus] = useState('processing') // processing, success, error
  const [result, setResult] = useState(null)

  useEffect(() => {
    if (!isOverdueGroup && (!invoiceType || !invoiceId)) {
      setStatus('error')
      return
    }

    const invalidateAll = () => {
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['fret-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['fddq-invoices'] })
      if (!isOverdueGroup) {
        queryClient.invalidateQueries({ queryKey: [`${invoiceType}-invoice`, invoiceId] })
      }
    }

    const processGroupReturn = async () => {
      // Group payment covers many invoices — we don't know which were paid
      // until Odoo reconciles them, so just poll the global refresh a few
      // times and route the user back to the invoice list.
      setStatus('pending')
      setResult({ invoice_number: 'Paiement groupé' })
      const retryDelays = [2000, 4000, 6000]
      for (const delay of retryDelays) {
        await new Promise(r => setTimeout(r, delay))
        try {
          const res = await refreshPaymentStatus()
          invalidateAll()
          if (res.updated?.length > 0) {
            setStatus('success')
            setResult({ invoice_number: `${res.updated.length} facture(s) confirmée(s)` })
            break
          }
        } catch {}
      }
      setTimeout(() => navigate('/invoices'), 2500)
    }

    const processReturn = async () => {
      if (isOverdueGroup) {
        return processGroupReturn()
      }
      try {
        const response = await fetch(
          `${API_BASE}/payment-return?invoice_type=${invoiceType}&invoice_id=${invoiceId}`,
          { method: 'POST', credentials: 'include' }
        )

        if (!response.ok) throw new Error('Erreur lors du traitement')

        const data = await response.json()
        setResult(data)

        if (data.status === 'paid') {
          setStatus('success')
          invalidateAll()
          setTimeout(() => {
            navigate(`/${invoiceType}/${invoiceId}`)
          }, 3000)
        } else {
          // Status not yet 'paid' — use per-invoice check (backfills odoo_id + checks Odoo directly)
          setStatus('pending')
          invalidateAll()

          const retryDelays = [3000, 5000, 8000]
          let resolved = false

          for (let i = 0; i < retryDelays.length; i++) {
            if (resolved) break
            await new Promise(r => setTimeout(r, retryDelays[i]))
            try {
              // Direct per-invoice check — more reliable than global refresh
              const res = await checkInvoiceOdooStatus(invoiceType, invoiceId)
              if (res.new_status === 'paid' || res.updated) {
                setStatus('success')
                setResult(prev => ({ ...prev, status: 'paid' }))
                resolved = true
                invalidateAll()
              }
            } catch {}
          }

          // Last resort: try global refresh
          if (!resolved) {
            try {
              await refreshPaymentStatus()
              invalidateAll()
            } catch {}
          }

          setTimeout(() => {
            navigate(`/${invoiceType}/${invoiceId}`)
          }, resolved ? 2000 : 3000)
        }
      } catch (e) {
        console.error('[PaymentReturn] Error:', e)
        setStatus('error')
        // Still redirect after delay
        setTimeout(() => {
          navigate(`/${invoiceType}/${invoiceId}`)
        }, 3000)
      }
    }

    processReturn()
  }, [invoiceType, invoiceId, isOverdueGroup, navigate, queryClient])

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
            <h2 className="text-xl font-semibold mb-2 text-yellow-700">Paiement en cours de traitement</h2>
            <p className="text-gray-600 mb-1">
              Facture <span className="font-bold">{result?.invoice_number}</span>
            </p>
            <p className="text-sm text-gray-500 mb-4">
              Le paiement est en cours de confirmation. Le statut sera mis a jour automatiquement.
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
            <h2 className="text-xl font-semibold mb-2 text-red-700">Erreur</h2>
            <p className="text-gray-500 text-sm mb-4">
              Impossible de verifier le statut du paiement. Redirection...
            </p>
          </>
        )}

        {/* Manual link to go back */}
        {isOverdueGroup ? (
          <button
            onClick={() => navigate('/invoices')}
            className="mt-4 text-dhl-red hover:underline text-sm"
          >
            Voir les factures
          </button>
        ) : invoiceType && invoiceId ? (
          <button
            onClick={() => navigate(`/${invoiceType}/${invoiceId}`)}
            className="mt-4 text-dhl-red hover:underline text-sm"
          >
            Voir la facture
          </button>
        ) : null}
      </div>
    </div>
  )
}

export default PaymentReturn
