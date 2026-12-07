import { useState, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { fetchFretInvoice, fetchFretShipments, getFretPdfUrl, getDocumentPdfUrl, getFddqPdfUrl, uploadPaymentProof, getPaymentProofUrl, deletePaymentProof, getPaymentUrl, refreshPaymentStatus, checkInvoiceOdooStatus } from '../api'
import PdfViewerModal from './PdfViewerModal'
import NotesSection from './NotesSection'
import InvoiceLink from './InvoiceLink'
import AWBLink from './AWBLink'

/**
 * Detail of one invoice. Rendered in the Factures side panel (id and onClose
 * given) or on its own page (id from the URL).
 */
function InvoiceDetail({ id: idProp, onClose } = {}) {
  const params = useParams()
  const id = String(idProp ?? params.id)
  const grid4 = onClose ? 'grid grid-cols-2 gap-4' : 'grid grid-cols-2 md:grid-cols-4 gap-4'
  const queryClient = useQueryClient()

  // PDF viewer modal state
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })

  // Upload state
  const [uploading, setUploading] = useState(false)

  // Payment state
  const [paymentLoading, setPaymentLoading] = useState(false)
  const [statusRefreshing, setStatusRefreshing] = useState(false)

  const { data, isLoading, error } = useQuery({
    queryKey: ['fret-invoice', id],
    queryFn: () => fetchFretInvoice(id),
  })

  // Fetch shipments with EUR conversion
  const { data: shipmentsData } = useQuery({
    queryKey: ['fret-shipments', id],
    queryFn: () => fetchFretShipments(id),
    enabled: !!id,
  })

  // Refresh payment status from Odoo on mount and when window regains focus
  // Uses per-invoice check (fast, includes transaction fallback + odoo_id backfill)
  useEffect(() => {
    const doRefresh = () => {
      checkInvoiceOdooStatus('fret', id)
        .then((res) => {
          if (res.updated || res.new_status === 'paid') {
            queryClient.invalidateQueries({ queryKey: ['fret-invoice', id] })
            queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
          }
        })
        .catch(() => {})
    }
    doRefresh()
    const onFocus = () => doRefresh()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [id, queryClient])

  const uploadMutation = useMutation({
    mutationFn: ({ file }) => uploadPaymentProof('fret', id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['fret-invoice', id] })
      // a proof changes the invoice status: refresh the list and Accueil too
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
      setUploading(false)
    },
    onError: (error) => {
      alert('Erreur lors de l\'upload: ' + error.message)
      setUploading(false)
    }
  })

  const deleteMutation = useMutation({
    mutationFn: (proofId) => deletePaymentProof(proofId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['fret-invoice', id] })
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
    }
  })

  const formatCurrency = (amount, currency = 'EUR') => {
    if (amount === null || amount === undefined) return '-'
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
    }).format(amount)
  }

  const formatDate = (dateStr) => {
    if (!dateStr) return '-'
    // Date-only strings (YYYY-MM-DD) parse as UTC midnight, which shifts the
    // day back in negative-offset timezones (St Barth = UTC-4). Parse as local.
    const s = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
    return new Date(s).toLocaleDateString('fr-FR')
  }

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
  }

  const handlePay = async () => {
    console.log('[Pay] Starting payment for invoice:', id)
    setPaymentLoading(true)
    try {
      console.log('[Pay] Calling getPaymentUrl...')
      const result = await getPaymentUrl('fret', id)
      console.log('[Pay] Result:', result)
      if (result.redirect_form_html) {
        // PayZen requires a POST form submission - inject and auto-submit
        const div = document.createElement('div')
        div.innerHTML = result.redirect_form_html
        document.body.appendChild(div)
        const form = div.querySelector('form')
        if (form) form.submit()
      } else if (result.payment_url) {
        window.location.href = result.payment_url
      } else {
        alert('Impossible de récupérer le lien de paiement')
        setPaymentLoading(false)
      }
    } catch (e) {
      console.error('[Pay] Error:', e)
      alert('Erreur: ' + e.message)
      setPaymentLoading(false)
    }
  }

  const handleFileUpload = (e) => {
    const file = e.target.files?.[0]
    if (file) {
      setUploading(true)
      uploadMutation.mutate({ file })
    }
    e.target.value = ''
  }

  const handleDeleteProof = (proofId) => {
    if (confirm('Supprimer cette preuve de paiement ?')) {
      deleteMutation.mutate(proofId)
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red"></div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="card p-8 text-center">
        <p className="text-red-600">Erreur: {error.message}</p>
        <Link to="/fret" className="text-dhl-red hover:underline mt-4 inline-block">
          Retour a la liste
        </Link>
      </div>
    )
  }

  const { invoice, documents, awb_entries, matched_fddq, total_fddq_amount, payment_proofs } = data

  return (
    <div className="space-y-6">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      {/* Print header - only visible when printing */}
      <div className="print-header hidden">
        <h1>DHL - Facture FRET</h1>
        <p>Imprime le {new Date().toLocaleDateString('fr-FR')}</p>
      </div>

      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          {!onClose && (
            <Link to="/fret" className="text-sm text-gray-500 hover:text-gray-700 no-print">
              &larr; Retour aux factures FRET
            </Link>
          )}
          <h2 className="text-xl font-semibold mt-1">{invoice.invoice_number}</h2>
        </div>
        <div className="flex items-center gap-2 no-print">
          {/* Pay button - only show for unpaid invoices with Odoo ID */}
          {invoice.status !== 'paid' && invoice.odoo_id && (
            <button
              onClick={handlePay}
              disabled={paymentLoading}
              className="px-4 py-2 bg-green-600 text-white rounded-lg text-sm hover:bg-green-700 disabled:bg-green-400 flex items-center gap-2"
            >
              {paymentLoading ? (
                <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
              ) : (
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z" />
                </svg>
              )}
              {paymentLoading ? 'Chargement...' : 'Payer'}
            </button>
          )}
          <button
            onClick={() => {
              const pdfUrl = getFretPdfUrl(invoice.id)
              const w = window.open(pdfUrl, '_blank')
              if (w) {
                w.addEventListener('load', () => { try { w.print() } catch(e) {} })
              }
            }}
            className="px-3 md:px-4 py-2 bg-gray-100 text-gray-700 rounded-lg text-sm hover:bg-gray-200 flex items-center gap-1.5"
            title="Imprimer la facture PDF"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z" />
            </svg>
            <span className="hidden md:inline">Imprimer</span>
          </button>
          <button
            onClick={() => openPdf(getFretPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
            className="px-4 py-2 bg-dhl-red text-white rounded-lg text-sm hover:bg-red-700"
          >
            Voir PDF
          </button>
        </div>
      </div>

      {/* Invoice info */}
      <div className="card">
        <div className="card-header">Informations facture</div>
        <div className="card-body">
          <div className={grid4}>
            <div>
              <p className="text-sm text-gray-500">Numero</p>
              <p className="font-medium">{invoice.invoice_number}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Sequence DHL</p>
              <p className="font-medium">{invoice.sequence_number || '-'}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Date de facture</p>
              <p className="font-medium">{formatDate(invoice.invoice_date)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Date d'echeance</p>
              <p className="font-medium">{formatDate(invoice.due_date)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Montant</p>
              <p className="font-medium text-lg">{formatCurrency(invoice.amount)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Statut</p>
              <div className="flex items-center gap-2">
                <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                  {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                </span>
                {invoice.status !== 'paid' && (
                  <button
                    onClick={async () => {
                      setStatusRefreshing(true)
                      try {
                        const res = await checkInvoiceOdooStatus('fret', id)
                        if (res.updated || res.new_status === 'paid') {
                          queryClient.invalidateQueries({ queryKey: ['fret-invoice', id] })
                          queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
                        }
                      } catch {}
                      setStatusRefreshing(false)
                    }}
                    disabled={statusRefreshing}
                    className="text-xs text-blue-600 hover:text-blue-800 disabled:text-gray-400 no-print"
                    title="Verifier le statut sur Odoo"
                  >
                    {statusRefreshing ? (
                      <span className="flex items-center gap-1">
                        <div className="w-3 h-3 border-2 border-blue-400 border-t-transparent rounded-full animate-spin" />
                        Verification...
                      </span>
                    ) : (
                      <span className="flex items-center gap-1">
                        <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                        </svg>
                        Rafraichir
                      </span>
                    )}
                  </button>
                )}
              </div>
            </div>
            <div>
              <p className="text-sm text-gray-500">DDQ associees</p>
              <p className="font-medium">{matched_fddq.length}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Total DDQ</p>
              <p className="font-medium">{formatCurrency(total_fddq_amount)}</p>
            </div>
          </div>

          {/* All AWBs */}
          {awb_entries?.length > 0 && (
            <div className="mt-4 pt-4 border-t">
              <p className="text-sm text-gray-500 mb-2">AWB associes ({awb_entries.length})</p>
              <div className="flex flex-wrap gap-2">
                {awb_entries.map((entry, idx) => (
                  <AWBLink
                    key={idx}
                    awbNumber={entry.awb_number}
                    size="sm"
                    className="bg-gray-100 px-2 py-1 rounded hover:bg-gray-200 transition-colors"
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Payment Proofs */}
      <div className="card">
        <div className="card-header flex items-center justify-between">
          <span>Preuves de paiement</span>
          <label className="px-3 py-1.5 bg-dhl-yellow text-gray-900 rounded-lg text-sm hover:bg-yellow-400 cursor-pointer transition-colors">
            {uploading ? 'Upload...' : 'Ajouter'}
            <input
              type="file"
              accept=".pdf,.jpg,.jpeg,.png"
              onChange={handleFileUpload}
              className="hidden"
              disabled={uploading}
            />
          </label>
        </div>
        <div className="card-body">
          {(!payment_proofs || payment_proofs.length === 0) ? (
            <p className="text-gray-500 text-center py-4">Aucune preuve de paiement</p>
          ) : (
            <div className={grid4}>
              {payment_proofs.map((proof) => (
                <div key={proof.id} className="border rounded-lg p-3 relative group">
                  <button
                    onClick={() => handleDeleteProof(proof.id)}
                    className="absolute top-1 right-1 p-1 bg-red-100 text-red-600 rounded-full opacity-0 group-hover:opacity-100 transition-opacity hover:bg-red-200"
                  >
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                    </svg>
                  </button>
                  {proof.file_type === 'pdf' ? (
                    <button
                      onClick={() => openPdf(getPaymentProofUrl(proof.id), proof.filename)}
                      className="w-full"
                    >
                      <div className="h-20 bg-gray-100 rounded flex items-center justify-center mb-2">
                        <svg className="w-10 h-10 text-red-500" fill="currentColor" viewBox="0 0 24 24">
                          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" />
                          <path d="M14 2v6h6" fill="none" stroke="currentColor" strokeWidth={2} />
                        </svg>
                      </div>
                      <p className="text-xs text-gray-600 truncate">{proof.filename}</p>
                    </button>
                  ) : (
                    <button
                      onClick={() => openPdf(getPaymentProofUrl(proof.id), proof.filename)}
                      className="w-full"
                    >
                      <img
                        src={getPaymentProofUrl(proof.id)}
                        alt={proof.filename}
                        className="h-20 w-full object-cover rounded mb-2"
                      />
                      <p className="text-xs text-gray-600 truncate">{proof.filename}</p>
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Documents */}
      {documents.length > 0 && (
        <div className="card">
          <div className="card-header">Documents attaches</div>
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>Document</th>
                  <th>Type</th>
                  <th>AWB extraits</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {documents.map((doc) => (
                  <tr key={doc.id}>
                    <td className="font-medium">{doc.name}</td>
                    <td>
                      <span
                        className={`badge ${
                          doc.type === 'OB'
                            ? 'bg-blue-100 text-blue-700'
                            : doc.type === 'IB'
                            ? 'bg-purple-100 text-purple-700'
                            : 'bg-gray-100 text-gray-700'
                        }`}
                      >
                        {doc.type}
                      </span>
                    </td>
                    <td>{doc.awb_count}</td>
                    <td>
                      <button
                        onClick={() => openPdf(getDocumentPdfUrl(doc.id), doc.name)}
                        className="text-dhl-red hover:underline text-sm"
                      >
                        Voir PDF
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Shipments - Clean grouped view */}
      {shipmentsData?.shipments?.length > 0 && (
        <div className="card">
          <div className="card-header flex items-center justify-between">
            <span>Expeditions ({shipmentsData.shipments.length})</span>
            <span className="text-xs text-gray-500">
              Taux EUR/USD: {shipmentsData.exchange_rate?.usd_to_eur ? (1 / shipmentsData.exchange_rate.usd_to_eur).toFixed(4) : '-'}
            </span>
          </div>

          <div className="divide-y">
            {shipmentsData.shipments.map((shipment, idx) => (
              <div key={idx} className="p-4 space-y-3">
                {/* Line 1: AWB - Shipper - Origin/Destination */}
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <AWBLink awbNumber={shipment.awb_number} size="sm" />
                  <span className="text-gray-400">-</span>
                  <span className="font-medium">{shipment.shipper || 'N/A'}</span>
                  <span className="text-gray-400">-</span>
                  <span className="font-mono">
                    {shipment.origin} → {shipment.destination}
                  </span>
                </div>

                {/* Line 2: FRET invoice + price */}
                <div className="flex items-center gap-2 text-sm pl-4 border-l-2 border-blue-300">
                  <span className="text-gray-600">Facture FRET:</span>
                  <button
                    onClick={() => openPdf(getFretPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                    className="text-blue-600 hover:underline font-medium"
                  >
                    {invoice.invoice_number}
                  </button>
                  <span className="font-bold">
                    ${shipment.fret_cost?.usd?.toFixed(2)} = {formatCurrency(shipment.fret_cost?.eur)}
                  </span>
                </div>

                {/* Line 3: DDQ invoices + prices */}
                {shipment.fddq_invoices?.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-2 text-sm pl-4 border-l-2 border-yellow-300">
                    <span className="text-gray-600">Facture DDQ:</span>
                    {shipment.fddq_invoices.map((fddq, fddqIdx) => (
                      <span key={fddq.id} className="inline-flex items-center gap-1">
                        {fddqIdx > 0 && <span className="text-gray-400">+</span>}
                        <InvoiceLink
                          invoiceNumber={fddq.invoice_number}
                          invoiceId={fddq.id}
                          type="fddq"
                          className="text-yellow-700"
                        />
                        <span className="font-bold">{formatCurrency(fddq.amount_eur)}</span>
                        <span className={`w-2 h-2 rounded-full ${fddq.status === 'paid' ? 'bg-green-500' : 'bg-red-500'}`}></span>
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="text-sm pl-4 border-l-2 border-gray-200 text-gray-400">
                    Pas de DDQ associee
                  </div>
                )}

                {/* Line 4: Total */}
                <div className="flex items-center gap-2 text-sm pl-4 border-l-2 border-green-400 bg-green-50 py-1 rounded-r">
                  <span className="text-gray-600 font-medium">TOTAL:</span>
                  <span className="font-bold text-lg text-green-700">{formatCurrency(shipment.total_cost_eur)}</span>
                  <span className="text-xs text-gray-500">
                    (FRET {formatCurrency(shipment.fret_cost?.eur)} + DDQ {formatCurrency(shipment.fddq_total_eur || 0)})
                  </span>
                </div>
              </div>
            ))}
          </div>

          {/* Grand total */}
          <div className="bg-gray-100 border-t px-4 py-3">
            <div className="flex items-center justify-between">
              <span className="font-medium">TOTAL GENERAL</span>
              <span className="font-bold text-xl text-green-700">{formatCurrency(shipmentsData.totals?.grand_total_eur)}</span>
            </div>
          </div>
        </div>
      )}

      {/* Matched DDQ */}
      <div className="card">
        <div className="card-header">
          Factures DDQ matchees ({matched_fddq.length})
        </div>
        {matched_fddq.length === 0 ? (
          <div className="card-body text-gray-500 text-center py-8">
            Aucune facture DDQ matchee
          </div>
        ) : (
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>Numero</th>
                  <th>AWB</th>
                  <th>DDQ</th>
                  <th>Date</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {matched_fddq.map((fddq) => (
                  <tr key={fddq.id}>
                    <td>
                      <InvoiceLink invoiceNumber={fddq.invoice_number} invoiceId={fddq.id} type="fddq" />
                    </td>
                    <td>
                      <AWBLink awbNumber={fddq.awb_number} size="sm" />
                    </td>
                    <td className="text-gray-600 text-sm">{fddq.ddq_reference || '-'}</td>
                    <td className="text-gray-600">{formatDate(fddq.invoice_date)}</td>
                    <td>{formatCurrency(fddq.amount)}</td>
                    <td>
                      <span className={`badge badge-${fddq.status === 'paid' ? 'paid' : 'unpaid'}`}>
                        {fddq.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                    <td>
                      <button
                        onClick={() => openPdf(getFddqPdfUrl(fddq.id), fddq.invoice_number + '.pdf')}
                        className="text-dhl-red hover:underline text-sm"
                      >
                        PDF
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Notes Section */}
      <div className="no-print">
        <NotesSection invoiceType="fret" invoiceId={parseInt(id)} />
      </div>
    </div>
  )
}

export default InvoiceDetail
