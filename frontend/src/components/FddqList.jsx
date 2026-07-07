import { useState, useRef, Fragment } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchFddqInvoices, getFddqPdfUrl, getFddqDocumentUrl, uploadPaymentProof, getPaymentProofUrl, deletePaymentProof, toggleFddqStandalone, updateFddqInvoice, getPaymentUrl } from '../api'
import PdfViewerModal from './PdfViewerModal'
import InvoiceLink from './InvoiceLink'
import AWBLink from './AWBLink'
import { usePermissions } from '../lib/permissions'

function FddqList() {
  const { can } = usePermissions()
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [showFilters, setShowFilters] = useState(false)
  const [proofModal, setProofModal] = useState({ isOpen: false, invoice: null })
  const [editingId, setEditingId] = useState(null)
  const [editData, setEditData] = useState({ external_fret_amount: '', origin_override: '', destination_override: '' })
  const [paymentLoading, setPaymentLoading] = useState(null)
  const fileInputRef = useRef(null)
  const queryClient = useQueryClient()

  const handlePay = async (invoice) => {
    setPaymentLoading(invoice.id)
    try {
      const result = await getPaymentUrl('fddq', invoice.id)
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
        setPaymentLoading(null)
      }
    } catch (e) {
      alert('Erreur: ' + e.message)
      setPaymentLoading(null)
    }
  }

  const matched = searchParams.get('matched')
  const status = searchParams.get('status') || ''

  const { data, isLoading

 } = useQuery({
    queryKey: ['fddq-invoices', matched, status, search],
    queryFn: () =>
      fetchFddqInvoices({
        matched: matched || undefined,
        status: status || undefined,
        search: search || undefined,
      }),
  })

  // Mutation for toggling standalone status
  const standaloneMutation = useMutation({
    mutationFn: ({ invoiceId, standalone }) => toggleFddqStandalone(invoiceId, standalone),
    onSuccess: () => {
      // Invalidate both FDDQ and shipments queries since they are now synced
      queryClient.invalidateQueries(['fddq-invoices'])
      queryClient.invalidateQueries(['shipments-v2'])
      queryClient.invalidateQueries(['outgoing-shipments'])
    },
    onError: (error) => {
      alert('Erreur: ' + error.message)
    }
  })

  // Mutation for updating FDDQ invoice (external FRET, origin/dest overrides)
  const updateMutation = useMutation({
    mutationFn: ({ invoiceId, data }) => updateFddqInvoice(invoiceId, data),
    onSuccess: () => {
      queryClient.invalidateQueries(['fddq-invoices'])
      setEditingId(null)
    },
    onError: (error) => {
      alert('Erreur: ' + error.message)
    }
  })

  const startEditing = (invoice) => {
    setEditingId(invoice.id)
    setEditData({
      external_fret_amount: invoice.external_fret_amount || '',
      origin_override: invoice.origin_override || '',
      destination_override: invoice.destination_override || ''
    })
  }

  const saveEdit = (invoiceId) => {
    updateMutation.mutate({
      invoiceId,
      data: {
        external_fret_amount: editData.external_fret_amount ? parseFloat(editData.external_fret_amount) : 0,
        origin_override: editData.origin_override || '',
        destination_override: editData.destination_override || ''
      }
    })
  }

  const cancelEdit = () => {
    setEditingId(null)
    setEditData({ external_fret_amount: '', origin_override: '', destination_override: '' })
  }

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

  const handleFilterChange = (key, value) => {
    const newParams = new URLSearchParams(searchParams)
    if (value) {
      newParams.set(key, value)
    } else {
      newParams.delete(key)
    }
    setSearchParams(newParams)
  }

  const handleSearch = (e) => {
    e.preventDefault()
    handleFilterChange('search', search)
  }

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
  }

  // Payment proof mutations
  const uploadMutation = useMutation({
    mutationFn: ({ invoiceId, file }) => uploadPaymentProof('fddq', invoiceId, file),
    onSuccess: () => {
      queryClient.invalidateQueries(['fddq-invoices'])
      setProofModal({ isOpen: false, invoice: null })
    },
    onError: (error) => {
      alert('Erreur lors de l\'upload: ' + error.message)
    }
  })

  const deleteMutation = useMutation({
    mutationFn: (proofId) => deletePaymentProof(proofId),
    onSuccess: () => {
      queryClient.invalidateQueries(['fddq-invoices'])
    }
  })

  const handleFileSelect = (e) => {
    const file = e.target.files?.[0]
    if (file && proofModal.invoice) {
      uploadMutation.mutate({ invoiceId: proofModal.invoice.id, file })
    }
  }

  const handleDeleteProof = (proofId) => {
    if (confirm('Supprimer cette preuve de paiement ?')) {
      deleteMutation.mutate(proofId)
    }
  }

  const activeFiltersCount = [matched, status].filter(Boolean).length

  return (
    <div className="space-y-3 md:space-y-4">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      {/* Payment Proof Modal */}
      {proofModal.isOpen && proofModal.invoice && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-50">
          <div className="bg-white rounded-lg shadow-xl w-full max-w-md mx-4 p-6">
            <div className="flex justify-between items-center mb-4">
              <h3 className="text-lg font-semibold">Preuve de paiement - {proofModal.invoice.invoice_number}</h3>
              <button
                onClick={() => setProofModal({ isOpen: false, invoice: null })}
                className="text-gray-500 hover:text-gray-700"
              >
                <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                </svg>
              </button>
            </div>

            {/* Existing proofs */}
            {proofModal.invoice.payment_proofs?.length > 0 && (
              <div className="mb-4">
                <p className="text-sm text-gray-600 mb-2">Preuves existantes:</p>
                <div className="space-y-2">
                  {proofModal.invoice.payment_proofs.map((proof) => (
                    <div key={proof.id} className="flex items-center justify-between bg-gray-50 p-2 rounded">
                      <a
                        href={getPaymentProofUrl(proof.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-sm text-dhl-red hover:underline truncate flex-1"
                      >
                        {proof.filename}
                      </a>
                      <button
                        onClick={() => handleDeleteProof(proof.id)}
                        className="ml-2 text-red-500 hover:text-red-700"
                      >
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                        </svg>
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Upload button */}
            <input
              type="file"
              ref={fileInputRef}
              onChange={handleFileSelect}
              accept=".pdf,.jpg,.jpeg,.png"
              className="hidden"
            />
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={uploadMutation.isPending}
              className="w-full btn-primary flex items-center justify-center gap-2"
            >
              {uploadMutation.isPending ? (
                <>
                  <div className="spinner w-4 h-4"></div>
                  Upload...
                </>
              ) : (
                <>
                  <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                  </svg>
                  Ajouter une preuve
                </>
              )}
            </button>
          </div>
        </div>
      )}

      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold">Factures DDQ</h2>
        <button
          onClick={() => setShowFilters(!showFilters)}
          className="md:hidden btn-secondary text-sm flex items-center gap-1"
        >
          Filtres
          {activeFiltersCount > 0 && (
            <span className="bg-dhl-red text-white text-xs w-5 h-5 rounded-full flex items-center justify-center">
              {activeFiltersCount}
            </span>
          )}
        </button>
      </div>

      {/* Filters */}
      <div className={`card ${showFilters ? 'block' : 'hidden md:block'}`}>
        <div className="card-body">
          <div className="flex flex-col md:flex-row gap-3 md:gap-4">
            {/* Search */}
            <form onSubmit={handleSearch} className="flex gap-2 flex-1">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Numero ou AWB..."
                className="input flex-1"
              />
              <button type="submit" className="btn-secondary">
                OK
              </button>
            </form>

            {/* Matched filter */}
            <select
              value={matched || ''}
              onChange={(e) => handleFilterChange('matched', e.target.value)}
              className="input md:w-40"
            >
              <option value="">Toutes</option>
              <option value="matched">Matchees</option>
              <option value="orphan">Orphelines</option>
              <option value="standalone">DDQ seule</option>
            </select>

            {/* Status filter */}
            <select
              value={status}
              onChange={(e) => handleFilterChange('status', e.target.value)}
              className="input md:w-40"
            >
              <option value="">Tous statuts</option>
              <option value="paid">Paye</option>
              <option value="unpaid">Non paye</option>
            </select>
          </div>
        </div>
      </div>

      {/* Loading */}
      {isLoading && (
        <div className="card p-8 text-center">
          <div className="spinner mx-auto"></div>
          <p className="mt-2 text-gray-500 text-sm">Chargement...</p>
        </div>
      )}

      {/* Mobile Card View */}
      {!isLoading && (
        <div className="md:hidden space-y-2">
          {data?.invoices?.length === 0 && (
            <div className="empty-state">
              <div className="empty-state-icon">📄</div>
              <p>Aucune facture trouvee</p>
            </div>
          )}
          {data?.invoices?.map((invoice) => (
            <div
              key={invoice.id}
              className="card p-3"
            >
              <div className="flex justify-between items-start mb-2">
                <div>
                  <InvoiceLink invoiceNumber={invoice.invoice_number} invoiceId={invoice.id} type="fddq" />
                  {invoice.awb_number && (
                    <span className="block text-xs text-gray-600">
                      AWB: <AWBLink awbNumber={invoice.awb_number} size="sm" />
                    </span>
                  )}
                </div>
                <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                  {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                </span>
              </div>
              <div className="flex justify-between items-end">
                <div className="text-xs text-gray-500">
                  <span>{formatDate(invoice.invoice_date)}</span>
                  {invoice.is_matched ? (
                    <span className="ml-2 text-green-600">Match</span>
                  ) : invoice.standalone ? (
                    <button
                      onClick={() => standaloneMutation.mutate({ invoiceId: invoice.id, standalone: false })}
                      className="ml-2 text-blue-600 hover:underline"
                      title="Cliquez pour remettre en orpheline"
                    >
                      DDQ seule
                    </button>
                  ) : (
                    <button
                      onClick={() => standaloneMutation.mutate({ invoiceId: invoice.id, standalone: true })}
                      className="ml-2 text-orange-500 hover:underline"
                      title="Cliquez pour marquer comme DDQ seule (sans FRET)"
                    >
                      Orpheline
                    </button>
                  )}
                  <button
                    onClick={() => startEditing(invoice)}
                    className="ml-2 text-gray-500 hover:text-gray-700"
                    title="Modifier"
                  >
                    <svg className="w-3 h-3 inline" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                    </svg>
                  </button>
                </div>
                <div className="flex items-center gap-2">
                  <span className="font-bold">{formatCurrency(invoice.amount)}</span>
                  {/* Documents buttons */}
                  {invoice.documents?.map((doc) => (
                    <button
                      key={doc.id}
                      onClick={() => openPdf(getFddqDocumentUrl(doc.id), doc.document_name)}
                      className={`text-xs px-1.5 py-0.5 rounded ${
                        doc.document_type === 'declaration'
                          ? 'bg-blue-100 text-blue-700'
                          : doc.document_type === 'awb'
                          ? 'bg-purple-100 text-purple-700'
                          : 'bg-green-100 text-green-700'
                      }`}
                      disabled={!doc.has_pdf}
                    >
                      {doc.document_type === 'declaration' ? 'D' : doc.document_type === 'awb' ? 'A' : 'F'}
                    </button>
                  ))}
                  {can('pay') && invoice.odoo_id && invoice.status !== 'paid' && (
                    <button
                      onClick={() => handlePay(invoice)}
                      disabled={paymentLoading === invoice.id}
                      className="btn-pay text-xs disabled:opacity-50"
                    >
                      {paymentLoading === invoice.id ? '...' : 'Payer'}
                    </button>
                  )}
                  <button
                    onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                    className="text-dhl-red text-sm"
                  >
                    PDF
                  </button>
                </div>
              </div>
              {/* External FRET indicator (mobile) */}
              {invoice.external_fret_amount && (
                <div className="mt-2 text-xs text-purple-600">
                  FRET ext: {formatCurrency(invoice.external_fret_amount)}
                  {(invoice.origin_override || invoice.destination_override) && (
                    <span className="ml-1">
                      ({invoice.origin_override || '?'} → {invoice.destination_override || '?'})
                    </span>
                  )}
                </div>
              )}
              {/* Mobile edit form */}
              {editingId === invoice.id && (
                <div className="mt-3 pt-3 border-t bg-purple-50 -mx-3 -mb-3 p-3 rounded-b">
                  <div className="space-y-3">
                    <div>
                      <label className="block text-xs font-medium text-gray-700 mb-1">FRET externe (EUR)</label>
                      <input
                        type="number"
                        step="0.01"
                        value={editData.external_fret_amount}
                        onChange={(e) => setEditData({ ...editData, external_fret_amount: e.target.value })}
                        placeholder="0.00"
                        className="input input-sm w-full"
                      />
                    </div>
                    <div className="flex gap-2">
                      <div className="flex-1">
                        <label className="block text-xs font-medium text-gray-700 mb-1">Origine</label>
                        <input
                          type="text"
                          value={editData.origin_override}
                          onChange={(e) => setEditData({ ...editData, origin_override: e.target.value.toUpperCase() })}
                          placeholder="MIL"
                          className="input input-sm w-full uppercase"
                          maxLength={10}
                        />
                      </div>
                      <div className="flex-1">
                        <label className="block text-xs font-medium text-gray-700 mb-1">Destination</label>
                        <input
                          type="text"
                          value={editData.destination_override}
                          onChange={(e) => setEditData({ ...editData, destination_override: e.target.value.toUpperCase() })}
                          placeholder="SBH"
                          className="input input-sm w-full uppercase"
                          maxLength={10}
                        />
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button
                        onClick={() => saveEdit(invoice.id)}
                        disabled={updateMutation.isPending}
                        className="btn-primary text-sm flex-1"
                      >
                        {updateMutation.isPending ? '...' : 'Sauver'}
                      </button>
                      <button
                        onClick={cancelEdit}
                        className="btn-secondary text-sm flex-1"
                      >
                        Annuler
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Desktop Table View */}
      {!isLoading && (
        <div className="card hidden md:block">
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>Numero</th>
                  <th>AWB</th>
                  <th>DDQ</th>
                  <th>Date</th>
                  <th>Montant</th>
                  <th>Valeur douane</th>
                  <th>Statut</th>
                  <th>Facture FRET</th>
                  <th>Documents</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {data?.invoices?.length === 0 && (
                  <tr>
                    <td colSpan="10" className="text-center text-gray-500 py-8">
                      Aucune facture trouvee
                    </td>
                  </tr>
                )}
                {data?.invoices?.map((invoice) => (
                  <Fragment key={invoice.id}>
                  <tr>
                    <td>
                      <InvoiceLink invoiceNumber={invoice.invoice_number} invoiceId={invoice.id} type="fddq" />
                    </td>
                    <td>
                      {invoice.awb_number ? (
                        <AWBLink awbNumber={invoice.awb_number} size="sm" />
                      ) : (
                        <span className="text-gray-400">-</span>
                      )}
                    </td>
                    <td className="text-gray-600 text-xs">{invoice.ddq_reference || '-'}</td>
                    <td className="text-gray-600">{formatDate(invoice.invoice_date)}</td>
                    <td className="font-medium">{formatCurrency(invoice.amount)}</td>
                    <td className="text-gray-600">
                      {formatCurrency(invoice.customs_value)}
                    </td>
                    <td>
                      <span
                        className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}
                      >
                        {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                    <td>
                      {invoice.is_matched ? (
                        <div className="flex flex-col gap-1">
                          {invoice.matched_fret.map((fret) => (
                            <InvoiceLink
                              key={fret}
                              invoiceNumber={fret}
                              type="fret"
                              useSearch
                              className="text-sm"
                            />
                          ))}
                        </div>
                      ) : invoice.standalone ? (
                        <button
                          onClick={() => standaloneMutation.mutate({ invoiceId: invoice.id, standalone: false })}
                          className="text-blue-600 text-sm hover:underline cursor-pointer"
                          title="Cliquez pour remettre en orpheline"
                        >
                          DDQ seule
                        </button>
                      ) : (
                        <button
                          onClick={() => standaloneMutation.mutate({ invoiceId: invoice.id, standalone: true })}
                          className="text-orange-500 text-sm hover:underline cursor-pointer"
                          title="Cliquez pour marquer comme DDQ seule (sans FRET)"
                        >
                          Orpheline
                        </button>
                      )}
                    </td>
                    <td>
                      {/* DDQ Documents (declaration, invoice) */}
                      {invoice.documents?.length > 0 ? (
                        <div className="flex flex-wrap gap-1">
                          {invoice.documents.map((doc) => (
                            <button
                              key={doc.id}
                              onClick={() => openPdf(getFddqDocumentUrl(doc.id), doc.document_name)}
                              className={`text-xs px-2 py-0.5 rounded ${
                                doc.document_type === 'declaration'
                                  ? 'bg-blue-100 text-blue-700 hover:bg-blue-200'
                                  : doc.document_type === 'awb'
                                  ? 'bg-purple-100 text-purple-700 hover:bg-purple-200'
                                  : 'bg-green-100 text-green-700 hover:bg-green-200'
                              }`}
                              title={doc.document_name}
                              disabled={!doc.has_pdf}
                            >
                              {doc.document_type === 'declaration' ? 'DEC' : doc.document_type === 'awb' ? 'AWB' : 'FACT'}
                            </button>
                          ))}
                        </div>
                      ) : (
                        <span className="text-gray-400 text-xs">-</span>
                      )}
                    </td>
                    <td>
                      <div className="flex items-center gap-2">
                        {can('pay') && invoice.odoo_id && invoice.status !== 'paid' && (
                          <button
                            onClick={() => handlePay(invoice)}
                            disabled={paymentLoading === invoice.id}
                            className="btn-pay disabled:opacity-50"
                          >
                            {paymentLoading === invoice.id ? (
                              <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                            ) : (
                              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z" />
                              </svg>
                            )}
                            Payer
                          </button>
                        )}
                        <button
                          onClick={() => setProofModal({ isOpen: true, invoice })}
                          className={`text-sm ${invoice.payment_proofs?.length > 0 ? 'text-green-600' : 'text-gray-500'} hover:underline`}
                          title={invoice.payment_proofs?.length > 0 ? `${invoice.payment_proofs.length} preuve(s)` : 'Ajouter preuve'}
                        >
                          {invoice.payment_proofs?.length > 0 ? `Preuve (${invoice.payment_proofs.length})` : 'Preuve'}
                        </button>
                        <button
                          onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                          className="text-dhl-red hover:underline text-sm"
                        >
                          PDF
                        </button>
                        <button
                          onClick={() => startEditing(invoice)}
                          className="text-gray-500 hover:text-gray-700 text-sm"
                          title="Modifier FRET externe et route"
                        >
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                          </svg>
                        </button>
                      </div>
                      {/* External FRET indicator */}
                      {invoice.external_fret_amount && (
                        <div className="mt-1 text-xs text-purple-600">
                          FRET ext: {formatCurrency(invoice.external_fret_amount)}
                          {(invoice.origin_override || invoice.destination_override) && (
                            <span className="ml-1">
                              ({invoice.origin_override || '?'} → {invoice.destination_override || '?'})
                            </span>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                  {/* Inline edit row */}
                  {editingId === invoice.id && (
                    <tr className="bg-purple-50">
                      <td colSpan="10" className="p-4">
                        <div className="flex flex-wrap items-center gap-4">
                          <div className="flex items-center gap-2">
                            <label className="text-sm font-medium text-gray-700">FRET externe:</label>
                            <input
                              type="number"
                              step="0.01"
                              value={editData.external_fret_amount}
                              onChange={(e) => setEditData({ ...editData, external_fret_amount: e.target.value })}
                              placeholder="0.00"
                              className="input input-sm w-28"
                            />
                            <span className="text-sm text-gray-500">EUR</span>
                          </div>
                          <div className="flex items-center gap-2">
                            <label className="text-sm font-medium text-gray-700">Route:</label>
                            <input
                              type="text"
                              value={editData.origin_override}
                              onChange={(e) => setEditData({ ...editData, origin_override: e.target.value.toUpperCase() })}
                              placeholder="MIL"
                              className="input input-sm w-16 uppercase"
                              maxLength={10}
                            />
                            <span className="text-gray-400">→</span>
                            <input
                              type="text"
                              value={editData.destination_override}
                              onChange={(e) => setEditData({ ...editData, destination_override: e.target.value.toUpperCase() })}
                              placeholder="SBH"
                              className="input input-sm w-16 uppercase"
                              maxLength={10}
                            />
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              onClick={() => saveEdit(invoice.id)}
                              disabled={updateMutation.isPending}
                              className="btn-primary text-sm px-3 py-1"
                            >
                              {updateMutation.isPending ? '...' : 'Sauver'}
                            </button>
                            <button
                              onClick={cancelEdit}
                              className="btn-secondary text-sm px-3 py-1"
                            >
                              Annuler
                            </button>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>

          {/* Pagination info */}
          {data && (
            <div className="px-4 py-3 border-t text-sm text-gray-500">
              {data.invoices?.length || 0} / {data.total} factures
            </div>
          )}
        </div>
      )}

      {/* Mobile pagination info */}
      {!isLoading && data && (
        <div className="md:hidden text-center text-sm text-gray-500">
          {data.invoices?.length || 0} / {data.total} factures
        </div>
      )}
    </div>
  )
}

export default FddqList
