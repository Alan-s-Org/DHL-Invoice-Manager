import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { fetchFretInvoice, getFretPdfUrl, getDocumentPdfUrl, getFddqPdfUrl, uploadPaymentProof, getPaymentProofUrl, deletePaymentProof } from '../api'
import PdfViewerModal from './PdfViewerModal'
import NotesSection from './NotesSection'

function InvoiceDetail() {
  const { id } = useParams()
  const queryClient = useQueryClient()

  // PDF viewer modal state
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })

  // Upload state
  const [uploading, setUploading] = useState(false)

  const { data, isLoading, error } = useQuery({
    queryKey: ['fret-invoice', id],
    queryFn: () => fetchFretInvoice(id),
  })

  const uploadMutation = useMutation({
    mutationFn: ({ file }) => uploadPaymentProof('fret', id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['fret-invoice', id] })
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
    return new Date(dateStr).toLocaleDateString('fr-FR')
  }

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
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

      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <Link to="/fret" className="text-sm text-gray-500 hover:text-gray-700">
            &larr; Retour aux factures FRET
          </Link>
          <h2 className="text-xl font-semibold mt-1">{invoice.invoice_number}</h2>
        </div>
        <button
          onClick={() => openPdf(getFretPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
          className="px-4 py-2 bg-dhl-red text-white rounded-lg text-sm hover:bg-red-700"
        >
          Voir PDF
        </button>
      </div>

      {/* Invoice info */}
      <div className="card">
        <div className="card-header">Informations facture</div>
        <div className="card-body">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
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
              <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
              </span>
            </div>
            <div>
              <p className="text-sm text-gray-500">FDDQ associees</p>
              <p className="font-medium">{matched_fddq.length}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Total FDDQ</p>
              <p className="font-medium">{formatCurrency(total_fddq_amount)}</p>
            </div>
          </div>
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
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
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

      {/* AWB entries - Shipment Details */}
      {awb_entries.length > 0 && (
        <div className="card">
          <div className="card-header">
            Expeditions ({awb_entries.length})
          </div>
          <div className="divide-y">
            {awb_entries.map((entry, idx) => (
              <div key={idx} className="p-4">
                {/* Header with AWB and route */}
                <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                  <div className="flex items-center gap-3">
                    <Link
                      to={`/search?awb=${entry.awb_number}`}
                      className="font-mono text-lg text-dhl-red hover:underline font-bold"
                    >
                      {entry.awb_number}
                    </Link>
                    <span className="text-gray-400">|</span>
                    <span className="font-mono text-sm">
                      <span className="font-bold">{entry.origin}</span>
                      <span className="mx-1 text-gray-400">→</span>
                      <span className="font-bold">{entry.destination}</span>
                    </span>
                    {entry.document_type && (
                      <span className={`badge text-xs ${entry.document_type === 'OB' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'}`}>
                        {entry.document_type}
                      </span>
                    )}
                  </div>
                  <div className="text-sm text-gray-500">
                    {formatDate(entry.date)}
                  </div>
                </div>

                {/* Details grid */}
                <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3 text-sm">
                  <div>
                    <span className="text-gray-500 text-xs block">Pieces</span>
                    <span className="font-medium">{entry.pieces || '-'}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 text-xs block">Poids</span>
                    <span className="font-medium">{entry.weight ? `${entry.weight} kg` : '-'}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 text-xs block">Poids taxable</span>
                    <span className="font-medium">{entry.chargeable_weight ? `${entry.chargeable_weight} kg` : '-'}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 text-xs block">Service</span>
                    <span className="font-medium">{entry.service_type || entry.product_code || '-'}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 text-xs block">Frais transport</span>
                    <span className="font-medium">{entry.freight_charges ? formatCurrency(entry.freight_charges, entry.currency || 'USD') : '-'}</span>
                  </div>
                  <div>
                    <span className="text-gray-500 text-xs block">Total</span>
                    <span className="font-bold text-green-700">{entry.total ? formatCurrency(entry.total, entry.currency || 'USD') : '-'}</span>
                  </div>
                </div>

                {/* Shipper / Consignee */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-3 pt-3 border-t border-gray-100">
                  <div className="bg-gray-50 rounded-lg p-3">
                    <span className="text-xs text-gray-500 font-medium block mb-1">EXPEDITEUR</span>
                    {entry.shipper?.name ? (
                      <>
                        <p className="font-medium text-sm">{entry.shipper.name}</p>
                        {entry.shipper.address && (
                          <p className="text-xs text-gray-600 mt-0.5">{entry.shipper.address}</p>
                        )}
                        {entry.shipper.country && (
                          <p className="text-xs text-gray-500 mt-0.5">{entry.shipper.city} {entry.shipper.country}</p>
                        )}
                      </>
                    ) : (
                      <p className="text-gray-400 text-sm">Non disponible</p>
                    )}
                  </div>
                  <div className="bg-gray-50 rounded-lg p-3">
                    <span className="text-xs text-gray-500 font-medium block mb-1">DESTINATAIRE</span>
                    {entry.consignee?.name ? (
                      <>
                        <p className="font-medium text-sm">{entry.consignee.name}</p>
                        {entry.consignee.address && (
                          <p className="text-xs text-gray-600 mt-0.5">{entry.consignee.address}</p>
                        )}
                        {entry.consignee.country && (
                          <p className="text-xs text-gray-500 mt-0.5">{entry.consignee.city} {entry.consignee.country}</p>
                        )}
                      </>
                    ) : (
                      <p className="text-gray-400 text-sm">Non disponible</p>
                    )}
                  </div>
                </div>

                {/* Description / Reference */}
                {(entry.description || entry.reference) && (
                  <div className="mt-2 text-xs">
                    {entry.description && (
                      <p className="text-gray-600"><span className="text-gray-500">Description:</span> {entry.description}</p>
                    )}
                    {entry.reference && (
                      <p className="text-gray-600"><span className="text-gray-500">Reference:</span> {entry.reference}</p>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Matched FDDQ */}
      <div className="card">
        <div className="card-header">
          Factures FDDQ matchees ({matched_fddq.length})
        </div>
        {matched_fddq.length === 0 ? (
          <div className="card-body text-gray-500 text-center py-8">
            Aucune facture FDDQ matchee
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
                    <td className="font-medium">{fddq.invoice_number}</td>
                    <td>
                      <span className="font-mono text-sm">{fddq.awb_number}</span>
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
      <NotesSection invoiceType="fret" invoiceId={parseInt(id)} />
    </div>
  )
}

export default InvoiceDetail
