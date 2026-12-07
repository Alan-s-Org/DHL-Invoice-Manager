import { useState, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { fetchFddqInvoice, getFddqPdfUrl, getFddqDocumentUrl, uploadPaymentProof, getPaymentProofUrl, deletePaymentProof, toggleFddqStandalone, updateFddqInvoice, getPaymentUrl, refreshPaymentStatus } from '../api'
import PdfViewerModal from './PdfViewerModal'
import NotesSection from './NotesSection'
import AWBLink from './AWBLink'

/**
 * Detail of one invoice. Rendered in the Factures side panel (id and onClose
 * given) or on its own page (id from the URL).
 */
function FddqInvoiceDetail({ id: idProp, onClose } = {}) {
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

  const { data, isLoading, error } = useQuery({
    queryKey: ['fddq-invoice', id],
    queryFn: () => fetchFddqInvoice(id),
  })

  // Refresh payment status from Odoo on mount and when window regains focus
  useEffect(() => {
    const doRefresh = () => {
      refreshPaymentStatus()
        .then((res) => {
          if (res.updated?.length > 0) {
            queryClient.invalidateQueries({ queryKey: ['fddq-invoice', id] })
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
    mutationFn: ({ file }) => uploadPaymentProof('fddq', id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['fddq-invoice', id] })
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
      queryClient.invalidateQueries({ queryKey: ['fddq-invoice', id] })
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
    }
  })

  // Mutation for toggling standalone status (DDQ seule, sans FRET attendu)
  const standaloneMutation = useMutation({
    mutationFn: (standalone) => toggleFddqStandalone(id, standalone),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['fddq-invoice', id] })
      queryClient.invalidateQueries({ queryKey: ['fddq-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
    },
    onError: (error) => {
      alert('Erreur: ' + error.message)
    }
  })

  // FRET paid to another forwarder: amount and route, shown with the DDQ
  const [externalEdit, setExternalEdit] = useState(null)
  const externalMutation = useMutation({
    mutationFn: (values) => updateFddqInvoice(id, values),
    onSuccess: () => {
      setExternalEdit(null)
      queryClient.invalidateQueries({ queryKey: ['fddq-invoice', id] })
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
    },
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
    console.log('[Pay] Starting payment for DDQ invoice:', id)
    setPaymentLoading(true)
    try {
      console.log('[Pay] Calling getPaymentUrl...')
      const result = await getPaymentUrl('fddq', id)
      console.log('[Pay] Result:', result)
      if (result.redirect_form_html) {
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
        <Link to="/invoices" className="text-dhl-red hover:underline mt-4 inline-block">
          Retour a la liste
        </Link>
      </div>
    )
  }

  const { invoice, documents, payment_proofs } = data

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
        <h1>DHL - Facture DDQ</h1>
        <p>Imprime le {new Date().toLocaleDateString('fr-FR')}</p>
      </div>

      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          {!onClose && (
            <Link to="/invoices" className="text-sm text-gray-500 hover:text-gray-700 no-print">
              &larr; Retour aux factures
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
              const pdfUrl = getFddqPdfUrl(invoice.id)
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
            onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
            className="px-4 py-2 bg-dhl-red text-white rounded-lg text-sm hover:bg-red-700"
          >
            Voir PDF
          </button>
        </div>
      </div>

      {/* Invoice info */}
      <div className="card">
        <div className="card-header">Informations facture DDQ</div>
        <div className="card-body">
          <div className={grid4}>
            <div>
              <p className="text-sm text-gray-500">Numero</p>
              <p className="font-medium">{invoice.invoice_number}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Reference DDQ</p>
              <p className="font-medium">{invoice.ddq_reference || '-'}</p>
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
              <p className="text-sm text-gray-500">AWB</p>
              {invoice.awb_number ? (
                <AWBLink awbNumber={invoice.awb_number} />
              ) : (
                <span className="font-mono text-gray-400">-</span>
              )}
            </div>
            <div>
              <p className="text-sm text-gray-500">Montant</p>
              <p className="font-medium text-lg">{formatCurrency(invoice.amount)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Statut</p>
              <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
              </span>
            </div>
            <div>
              <p className="text-sm text-gray-500">Facture FRET</p>
              {invoice.is_matched ? (
                <span className="text-green-600 font-medium">Matchee</span>
              ) : invoice.standalone ? (
                <button
                  onClick={() => standaloneMutation.mutate(false)}
                  disabled={standaloneMutation.isPending}
                  className="text-blue-600 hover:underline font-medium disabled:opacity-50"
                  title="Cliquez pour remettre en orpheline"
                >
                  {standaloneMutation.isPending ? 'En cours...' : 'DDQ seule'}
                </button>
              ) : (
                <button
                  onClick={() => standaloneMutation.mutate(true)}
                  disabled={standaloneMutation.isPending}
                  className="text-orange-500 hover:underline font-medium disabled:opacity-50"
                  title="Cliquez pour marquer comme DDQ seule (sans FRET)"
                >
                  {standaloneMutation.isPending ? 'En cours...' : 'Orpheline - Marquer DDQ seule'}
                </button>
              )}
            </div>
          </div>

          {/* FRET paid elsewhere (formerly edited from the DDQ list) */}
          {!invoice.is_matched && (
            <div className="mt-6 pt-6 border-t border-gray-200 no-print">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h4 className="font-medium text-gray-700">FRET externe</h4>
                  <p className="text-sm text-gray-500">
                    {invoice.external_fret_amount
                      ? `${formatCurrency(invoice.external_fret_amount)}${(invoice.origin_override || invoice.destination_override) ? ` · ${invoice.origin_override || '?'} → ${invoice.destination_override || '?'}` : ''}`
                      : 'Fret payé à un autre transitaire : indique le montant et la route.'}
                  </p>
                </div>
                {!externalEdit && (
                  <button
                    onClick={() => setExternalEdit({
                      external_fret_amount: invoice.external_fret_amount ?? '',
                      origin_override: invoice.origin_override || '',
                      destination_override: invoice.destination_override || '',
                    })}
                    className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50"
                  >
                    {invoice.external_fret_amount ? 'Modifier' : 'Indiquer un FRET externe'}
                  </button>
                )}
              </div>
              {externalEdit && (
                <form
                  className="mt-3 grid grid-cols-3 gap-3 items-end"
                  onSubmit={(e) => {
                    e.preventDefault()
                    externalMutation.mutate({
                      external_fret_amount: externalEdit.external_fret_amount ? parseFloat(externalEdit.external_fret_amount) : 0,
                      origin_override: externalEdit.origin_override || '',
                      destination_override: externalEdit.destination_override || '',
                    })
                  }}
                >
                  <label className="text-sm">
                    <span className="block text-gray-600 mb-1">Montant (EUR)</span>
                    <input type="number" step="0.01" className="input w-full" value={externalEdit.external_fret_amount}
                      onChange={(e) => setExternalEdit({ ...externalEdit, external_fret_amount: e.target.value })} />
                  </label>
                  <label className="text-sm">
                    <span className="block text-gray-600 mb-1">Origine</span>
                    <input type="text" maxLength={10} placeholder="MIA" className="input w-full uppercase" value={externalEdit.origin_override}
                      onChange={(e) => setExternalEdit({ ...externalEdit, origin_override: e.target.value.toUpperCase() })} />
                  </label>
                  <label className="text-sm">
                    <span className="block text-gray-600 mb-1">Destination</span>
                    <input type="text" maxLength={10} placeholder="SBH" className="input w-full uppercase" value={externalEdit.destination_override}
                      onChange={(e) => setExternalEdit({ ...externalEdit, destination_override: e.target.value.toUpperCase() })} />
                  </label>
                  <div className="col-span-3 flex items-center justify-end gap-2">
                    {externalMutation.isError && <span className="text-sm text-red-700 mr-auto">{externalMutation.error.message}</span>}
                    <button type="button" onClick={() => setExternalEdit(null)} className="h-9 px-3 rounded-lg border border-gray-200 text-sm">Annuler</button>
                    <button type="submit" disabled={externalMutation.isPending} className="h-9 px-3 rounded-lg bg-gray-900 text-white text-sm font-semibold disabled:opacity-60">
                      {externalMutation.isPending ? 'Enregistrement…' : 'Enregistrer'}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {/* Shipper/Consignee info - from DDQ PDF */}
          {(invoice.shipper_name || invoice.consignee_name) && (
            <div className="mt-6 pt-6 border-t border-gray-200">
              <h4 className="font-medium text-gray-700 mb-4">Adresses (extraites du PDF)</h4>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {/* Expediteur */}
                {invoice.shipper_name && (
                  <div className="bg-gray-50 rounded-lg p-4">
                    <p className="text-sm font-medium text-gray-600 mb-2">Expediteur</p>
                    <p className="font-medium">{invoice.shipper_name}</p>
                    {invoice.shipper_address && (
                      <p className="text-sm text-gray-600 mt-1">{invoice.shipper_address.replace(/ \| /g, ', ')}</p>
                    )}
                  </div>
                )}
                {/* Destinataire */}
                {invoice.consignee_name && (
                  <div className="bg-blue-50 rounded-lg p-4">
                    <p className="text-sm font-medium text-blue-600 mb-2">Destinataire</p>
                    <p className="font-medium">{invoice.consignee_name}</p>
                    {invoice.consignee_address && (
                      <p className="text-sm text-gray-600 mt-1">{invoice.consignee_address.replace(/ \| /g, ', ')}</p>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Documents */}
      {documents && documents.length > 0 && (
        <div className="card">
          <div className="card-header">Documents attaches ({documents.length})</div>
          <div className="card-body">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {documents.map((doc) => (
                <div
                  key={doc.id}
                  className="border rounded-lg p-4 hover:bg-gray-50 cursor-pointer transition-colors"
                  onClick={() => openPdf(getFddqDocumentUrl(doc.id), doc.document_name)}
                >
                  <div className="flex items-start gap-3">
                    <div className="flex-shrink-0">
                      <svg className="w-10 h-10 text-red-500" fill="currentColor" viewBox="0 0 24 24">
                        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" />
                        <path d="M14 2v6h6" fill="none" stroke="currentColor" strokeWidth={2} />
                      </svg>
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="font-medium text-sm truncate" title={doc.document_name}>
                        {doc.document_name}
                      </p>
                      <p className="text-xs text-gray-500 mt-1">
                        {doc.document_type === 'declaration' && 'Declaration DDQ'}
                        {doc.document_type === 'invoice' && 'Facture'}
                        {doc.document_type === 'awb' && 'AWB'}
                        {!['declaration', 'invoice', 'awb'].includes(doc.document_type) && (doc.document_type || 'Document')}
                      </p>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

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

      {/* Notes Section */}
      <div className="no-print">
        <NotesSection invoiceType="fddq" invoiceId={parseInt(id)} />
      </div>
    </div>
  )
}

export default FddqInvoiceDetail
