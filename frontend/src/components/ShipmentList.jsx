import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchShipmentsV2, fetchShipmentDetail, updateShipment, addShipmentNote, deleteShipmentNote, getFretPdfUrl, getFddqPdfUrl, getDocumentPdfUrl, getFddqDocumentUrl, updateFddqInvoice, uploadTrackingReceipt, deleteTrackingReceipt } from '../api'
import PdfViewerModal from './PdfViewerModal'
import InvoiceLink from './InvoiceLink'
import AWBLink from './AWBLink'

function ShipmentList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [showFilters, setShowFilters] = useState(false)
  const [expandedId, setExpandedId] = useState(null)
  const [editingNameId, setEditingNameId] = useState(null)
  const [editName, setEditName] = useState('')
  const [showNotesId, setShowNotesId] = useState(null)
  const [newNote, setNewNote] = useState('')
  const [editingFddqId, setEditingFddqId] = useState(null)
  const [editFddqData, setEditFddqData] = useState({ external_fret_amount: '', origin_override: '', destination_override: '' })
  const [uploadingReceipt, setUploadingReceipt] = useState(null)

  const queryClient = useQueryClient()
  const status = searchParams.get('status') || ''
  const direction = searchParams.get('direction') || ''

  const { data, isLoading } = useQuery({
    queryKey: ['shipments-v2', status, direction, searchParams.get('search')],
    queryFn: () =>
      fetchShipmentsV2({
        status: status || undefined,
        direction: direction || undefined,
        search: searchParams.get('search') || undefined,
      }),
  })

  // Fetch shipment detail for notes
  const { data: shipmentDetail } = useQuery({
    queryKey: ['shipment-detail', showNotesId],
    queryFn: () => fetchShipmentDetail(showNotesId),
    enabled: !!showNotesId,
  })

  // Update name mutation
  const updateNameMutation = useMutation({
    mutationFn: ({ id, custom_name }) => updateShipment(id, { custom_name }),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipments-v2'])
      setEditingNameId(null)
    },
  })

  // Toggle DDQ-only mutation
  const toggleDdqOnlyMutation = useMutation({
    mutationFn: ({ id, is_ddq_only }) => updateShipment(id, { is_ddq_only }),
    onSuccess: () => {
      // Invalidate both shipments and FDDQ queries since they are now synced
      queryClient.invalidateQueries(['shipments-v2'])
      queryClient.invalidateQueries(['fddq-invoices'])
    },
  })

  // Add note mutation
  const addNoteMutation = useMutation({
    mutationFn: ({ shipmentId, content }) => addShipmentNote(shipmentId, content),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipment-detail', showNotesId])
      queryClient.invalidateQueries(['shipments-v2'])
      setNewNote('')
    },
  })

  // Delete note mutation
  const deleteNoteMutation = useMutation({
    mutationFn: ({ shipmentId, noteId }) => deleteShipmentNote(shipmentId, noteId),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipment-detail', showNotesId])
      queryClient.invalidateQueries(['shipments-v2'])
    },
  })

  // Update FDDQ invoice mutation (external FRET, origin/dest overrides)
  const updateFddqMutation = useMutation({
    mutationFn: ({ invoiceId, data }) => updateFddqInvoice(invoiceId, data),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipments-v2'])
      queryClient.invalidateQueries(['fddq-invoices'])
      setEditingFddqId(null)
    },
    onError: (error) => {
      alert('Erreur: ' + error.message)
    }
  })

  // Upload receipt mutation
  const uploadReceiptMutation = useMutation({
    mutationFn: ({ id, file }) => uploadTrackingReceipt(id, file),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipments-v2'])
      setUploadingReceipt(null)
    },
  })

  // Delete receipt mutation
  const deleteReceiptMutation = useMutation({
    mutationFn: deleteTrackingReceipt,
    onSuccess: () => {
      queryClient.invalidateQueries(['shipments-v2'])
    },
  })

  const startFddqEdit = (e, fddqCost) => {
    e.stopPropagation()
    setEditingFddqId(fddqCost.fddq_invoice_id)
    setEditFddqData({
      external_fret_amount: fddqCost.external_fret_amount || '',
      origin_override: fddqCost.origin_override || '',
      destination_override: fddqCost.destination_override || ''
    })
  }

  const saveFddqEdit = (e) => {
    e.stopPropagation()
    updateFddqMutation.mutate({
      invoiceId: editingFddqId,
      data: {
        external_fret_amount: editFddqData.external_fret_amount ? parseFloat(editFddqData.external_fret_amount) : 0,
        origin_override: editFddqData.origin_override || '',
        destination_override: editFddqData.destination_override || ''
      }
    })
  }

  const cancelFddqEdit = (e) => {
    e.stopPropagation()
    setEditingFddqId(null)
    setEditFddqData({ external_fret_amount: '', origin_override: '', destination_override: '' })
  }

  // Handle receipt file upload
  const handleReceiptUpload = (trackingId, event) => {
    const file = event.target.files?.[0]
    if (file) {
      setUploadingReceipt(trackingId)
      uploadReceiptMutation.mutate({ id: trackingId, file })
    }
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

  const summarizeInvoiceNumbers = (invoices = []) => {
    const numbers = invoices.map((inv) => inv.invoice_number).filter(Boolean)
    if (numbers.length === 0) return '-'
    const preview = numbers.slice(0, 2).join(', ')
    const remaining = numbers.length - 2
    return remaining > 0 ? `${preview} +${remaining}` : preview
  }

  const countInvoices = (invoices = []) => invoices.length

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

  const toggleExpand = (id) => {
    setExpandedId(expandedId === id ? null : id)
  }

  const startEditName = (e, shipment) => {
    e.stopPropagation()
    setEditingNameId(shipment.id)
    setEditName(shipment.custom_name || '')
  }

  const saveName = (e, id) => {
    e.stopPropagation()
    updateNameMutation.mutate({ id, custom_name: editName })
  }

  const cancelEditName = (e) => {
    e.stopPropagation()
    setEditingNameId(null)
  }

  const openNotes = (e, id) => {
    e.stopPropagation()
    setShowNotesId(showNotesId === id ? null : id)
  }

  const handleAddNote = (e) => {
    e.preventDefault()
    if (newNote.trim() && showNotesId) {
      addNoteMutation.mutate({ shipmentId: showNotesId, content: newNote })
    }
  }

  // Calculate summary - calculate FRET and FDDQ unpaid amounts separately
  const summary = data?.shipments?.reduce(
    (acc, s) => {
      const fretAmount = parseFloat(s.total_fret_eur || 0)
      const fddqAmount = parseFloat(s.total_fddq_eur || 0)

      acc.total += fretAmount + fddqAmount
      acc.fret += fretAmount
      acc.fddq += fddqAmount

      // Calculate FRET paid/unpaid (DDQ seule shipments have no FRET to pay)
      if (s.fret_status === 'paid' || s.is_ddq_only) {
        acc.paid += fretAmount
      } else {
        acc.unpaid += fretAmount
      }

      // Calculate FDDQ paid/unpaid (outgoing shipments have no FDDQ to pay)
      if (s.fddq_status === 'paid' || s.direction === 'outgoing') {
        acc.paid += fddqAmount
      } else {
        acc.unpaid += fddqAmount
      }

      return acc
    },
    { total: 0, fret: 0, fddq: 0, paid: 0, unpaid: 0 }
  ) || { total: 0, fret: 0, fddq: 0, paid: 0, unpaid: 0 }

  const activeFiltersCount = [status, direction].filter(Boolean).length

  return (
    <div className="space-y-3 md:space-y-4">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold">Suivi des Expeditions</h2>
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

      {/* Summary Cards */}
      {data && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2 md:gap-4">
          <div className="card p-3 text-center">
            <p className="text-xs text-gray-500">Expeditions</p>
            <p className="text-lg font-bold">{data.total || 0}</p>
          </div>
          <div className="card p-3 text-center">
            <p className="text-xs text-gray-500">Total FRET</p>
            <p className="text-sm md:text-lg font-bold">{formatCurrency(summary.fret)}</p>
          </div>
          <div className="card p-3 text-center">
            <p className="text-xs text-gray-500">Total DDQ</p>
            <p className="text-sm md:text-lg font-bold">{formatCurrency(summary.fddq)}</p>
          </div>
          <div className="card p-3 text-center">
            <p className="text-xs text-gray-500">A payer</p>
            <p className="text-sm md:text-lg font-bold text-orange-600">{formatCurrency(summary.unpaid)}</p>
          </div>
        </div>
      )}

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
                placeholder="AWB, nom, expediteur, destinataire..."
                className="input flex-1"
              />
              <button type="submit" className="btn-secondary">
                OK
              </button>
            </form>

            {/* Direction filter */}
            <select
              value={direction}
              onChange={(e) => handleFilterChange('direction', e.target.value)}
              className="input md:w-40"
            >
              <option value="">Toutes directions</option>
              <option value="outgoing">Envois (depuis SBH)</option>
              <option value="incoming">Receptions (vers SBH)</option>
            </select>

            {/* Status filter */}
            <select
              value={status}
              onChange={(e) => handleFilterChange('status', e.target.value)}
              className="input md:w-40"
            >
              <option value="">Tous statuts</option>
              <option value="paid">Tout paye</option>
              <option value="unpaid">A payer</option>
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

      {/* Shipment Cards */}
      {!isLoading && (
        <div className="space-y-3">
          {data?.shipments?.length === 0 && (
            <div className="empty-state">
              <div className="empty-state-icon">📦</div>
              <p>Aucune expedition trouvee</p>
            </div>
          )}

          {data?.shipments?.map((shipment) => (
            <div key={shipment.id} className="card overflow-hidden">
              {/* Header - AWB / Route / Date */}
              <div
                className="p-4 cursor-pointer hover:bg-gray-50"
                onClick={() => toggleExpand(shipment.id)}
              >
                {/* Top row: AWB, name, and actions */}
                <div className="flex items-start justify-between mb-3">
                  <div className="flex-1">
                    <div className="flex items-center gap-3 flex-wrap">
                      <AWBLink awbNumber={shipment.awb_number} size="lg" />
                      <span className="text-sm px-2 py-1 bg-gray-100 rounded font-medium">
                        {shipment.origin || '?'} → {shipment.destination || '?'}
                      </span>
                      {shipment.direction === 'outgoing' && (
                        <span className="text-xs px-2 py-1 rounded bg-blue-100 text-blue-700 border border-blue-200 font-medium">
                          ENVOI
                        </span>
                      )}
                      {shipment.direction === 'incoming' && (
                        <span className="text-xs px-2 py-1 rounded bg-green-100 text-green-700 border border-green-200 font-medium">
                          RECEPTION
                        </span>
                      )}
                      {shipment.is_ddq_only && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            toggleDdqOnlyMutation.mutate({ id: shipment.id, is_ddq_only: false })
                          }}
                          className="text-xs px-2 py-1 rounded bg-purple-50 text-purple-700 border border-purple-100 hover:bg-purple-100 cursor-pointer"
                          title="Cliquer pour retirer le statut DDQ seule"
                        >
                          DDQ seule
                        </button>
                      )}
                      {!shipment.fret_costs?.length && !shipment.is_ddq_only && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            toggleDdqOnlyMutation.mutate({ id: shipment.id, is_ddq_only: true })
                          }}
                          className="text-xs px-2 py-1 rounded bg-red-50 text-red-700 border border-red-100 hover:bg-red-100 cursor-pointer"
                          title="Cliquer pour marquer comme DDQ seule (pas de FRET attendu)"
                        >
                          FRET manquant
                        </button>
                      )}
                      {!shipment.fddq_costs?.length && shipment.direction !== 'outgoing' && (
                        <span className="text-xs px-2 py-1 rounded bg-orange-50 text-orange-700 border border-orange-100">
                          DDQ manquant
                        </span>
                      )}

                      {/* Notes indicator */}
                      <button
                        onClick={(e) => openNotes(e, shipment.id)}
                        className={`flex items-center gap-1 text-sm px-2 py-1 rounded transition-colors ${
                          showNotesId === shipment.id
                            ? 'bg-yellow-100 text-yellow-700'
                            : shipment.notes_count > 0
                            ? 'bg-yellow-50 text-yellow-600 hover:bg-yellow-100'
                            : 'bg-gray-50 text-gray-400 hover:bg-gray-100'
                        }`}
                        title="Notes"
                      >
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 8h10M7 12h4m1 8l-4-4H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-3l-4 4z" />
                        </svg>
                        {shipment.notes_count > 0 && <span>{shipment.notes_count}</span>}
                      </button>
                    </div>

                    {/* Custom name */}
                    {editingNameId === shipment.id ? (
                      <div className="flex items-center gap-2 mt-2" onClick={(e) => e.stopPropagation()}>
                        <input
                          type="text"
                          value={editName}
                          onChange={(e) => setEditName(e.target.value)}
                          placeholder="Nom personnalise..."
                          className="input input-sm flex-1 max-w-xs"
                          autoFocus
                        />
                        <button
                          onClick={(e) => saveName(e, shipment.id)}
                          className="text-green-600 hover:text-green-700 p-1"
                          disabled={updateNameMutation.isPending}
                        >
                          <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                          </svg>
                        </button>
                        <button
                          onClick={cancelEditName}
                          className="text-gray-400 hover:text-gray-600 p-1"
                        >
                          <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 mt-1">
                        {shipment.custom_name ? (
                          <span className="text-sm font-medium text-gray-700">
                            {shipment.custom_name}
                          </span>
                        ) : (
                          <span className="text-sm text-gray-400 italic">Sans nom</span>
                        )}
                        <button
                          onClick={(e) => startEditName(e, shipment)}
                          className="text-gray-400 hover:text-gray-600 p-1"
                          title="Modifier le nom"
                        >
                          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
                          </svg>
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {shipment.shipment_date && (
                      <span className="text-sm text-gray-500">
                        {formatDate(shipment.shipment_date)}
                      </span>
                    )}
                    <svg
                      className={`w-5 h-5 text-gray-400 transition-transform ${
                        expandedId === shipment.id ? 'rotate-180' : ''
                      }`}
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                    </svg>
                  </div>
                </div>

                <div className="flex flex-wrap gap-3 text-xs text-gray-600 mb-3">
                  <span>
                    <span className="font-medium text-gray-700">FRET:</span>{' '}
                    {summarizeInvoiceNumbers(shipment.fret_costs)}
                    <span className="text-gray-400 ml-1">({countInvoices(shipment.fret_costs)})</span>
                  </span>
                  <span>
                    <span className="font-medium text-gray-700">DDQ:</span>{' '}
                    {summarizeInvoiceNumbers(shipment.fddq_costs)}
                    <span className="text-gray-400 ml-1">({countInvoices(shipment.fddq_costs)})</span>
                  </span>
                </div>

                {/* Notes panel (inline) */}
                {showNotesId === shipment.id && (
                  <div
                    className="bg-yellow-50 border border-yellow-200 rounded-lg p-3 mb-3"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <h4 className="font-medium text-sm mb-2 flex items-center gap-2">
                      <svg className="w-4 h-4 text-yellow-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 8h10M7 12h4m1 8l-4-4H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-3l-4 4z" />
                      </svg>
                      Notes
                    </h4>

                    {/* Existing notes */}
                    {shipmentDetail?.notes?.length > 0 ? (
                      <div className="space-y-2 mb-3">
                        {shipmentDetail.notes.map((note) => (
                          <div key={note.id} className="bg-white p-2 rounded border flex justify-between items-start gap-2">
                            <div className="flex-1">
                              <p className="text-sm whitespace-pre-wrap">{note.content}</p>
                              <p className="text-xs text-gray-400 mt-1">
                                {new Date(note.created_at).toLocaleString('fr-FR')}
                              </p>
                            </div>
                            <button
                              onClick={() => deleteNoteMutation.mutate({ shipmentId: shipment.id, noteId: note.id })}
                              className="text-red-400 hover:text-red-600 p-1"
                              disabled={deleteNoteMutation.isPending}
                            >
                              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                              </svg>
                            </button>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-sm text-gray-500 mb-3">Aucune note</p>
                    )}

                    {/* Add note form */}
                    <form onSubmit={handleAddNote} className="flex gap-2">
                      <input
                        type="text"
                        value={newNote}
                        onChange={(e) => setNewNote(e.target.value)}
                        placeholder="Ajouter une note..."
                        className="input input-sm flex-1"
                      />
                      <button
                        type="submit"
                        className="btn-primary text-sm px-3"
                        disabled={!newNote.trim() || addNoteMutation.isPending}
                      >
                        {addNoteMutation.isPending ? '...' : 'Ajouter'}
                      </button>
                    </form>
                  </div>
                )}

                {/* Shipper → Consignee */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-3">
                  {/* Expediteur */}
                  <div className="flex items-start gap-2">
                    <span className="text-xs text-gray-400 w-16 shrink-0">De:</span>
                    <div className="text-sm">
                      <p className="font-medium text-gray-800">
                        {shipment.shipper_name || 'Expediteur inconnu'}
                      </p>
                      {(shipment.shipper_city || shipment.shipper_country) && (
                        <p className="text-gray-500 text-xs">
                          {[shipment.shipper_city, shipment.shipper_country].filter(Boolean).join(', ')}
                        </p>
                      )}
                    </div>
                  </div>
                  {/* Destinataire */}
                  <div className="flex items-start gap-2">
                    <span className="text-xs text-gray-400 w-16 shrink-0">Vers:</span>
                    <div className="text-sm">
                      <p className="font-medium text-gray-800">
                        {shipment.consignee_name || 'Destinataire inconnu'}
                      </p>
                      {(shipment.consignee_city || shipment.consignee_country) && (
                        <p className="text-gray-500 text-xs">
                          {[shipment.consignee_city, shipment.consignee_country].filter(Boolean).join(', ')}
                        </p>
                      )}
                    </div>
                  </div>
                </div>

                {/* Shipment specs */}
                {(shipment.pieces || shipment.weight_kg || shipment.service_type) && (
                  <div className="flex flex-wrap gap-3 mb-3 text-xs">
                    {shipment.pieces && (
                      <span className="px-2 py-1 bg-gray-100 rounded">
                        {shipment.pieces} colis
                      </span>
                    )}
                    {(shipment.weight_lbs || shipment.weight_kg) && (
                      <span className="px-2 py-1 bg-gray-100 rounded">
                        {shipment.weight_lbs ? `${shipment.weight_lbs} lbs` : ''}
                        {shipment.weight_lbs && shipment.weight_kg ? ' (' : ''}
                        {shipment.weight_kg ? `${shipment.weight_kg} kg` : ''}
                        {shipment.weight_lbs && shipment.weight_kg ? ')' : ''}
                      </span>
                    )}
                    {shipment.service_type && (
                      <span className="px-2 py-1 bg-blue-50 text-blue-700 rounded">
                        {shipment.service_type}
                      </span>
                    )}
                  </div>
                )}

                {/* Costs summary */}
                <div className="flex flex-wrap items-center gap-4 pt-3 border-t">
                  {/* FRET */}
                  <div className="flex items-center gap-2">
                    <span className={`badge ${shipment.fret_status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                      FRET
                    </span>
                    <span className="font-medium">
                      {formatCurrency(shipment.total_fret_eur)}
                    </span>
                  </div>

                  {/* DDQ */}
                  <div className="flex items-center gap-2">
                    <span className={`badge ${shipment.fddq_status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                      DDQ
                    </span>
                    <span className="font-medium">
                      {formatCurrency(shipment.total_fddq_eur)}
                    </span>
                    {/* DDQ Documents buttons (DEC/FACT/AWB) */}
                    {shipment.fddq_costs?.flatMap(cost => cost.documents || []).length > 0 && (
                      <div className="flex flex-wrap gap-1 ml-1">
                        {shipment.fddq_costs.flatMap(cost => cost.documents || []).map((doc) => (
                          <button
                            key={doc.id}
                            onClick={(e) => {
                              e.stopPropagation()
                              openPdf(getFddqDocumentUrl(doc.id), doc.document_name)
                            }}
                            className={`text-xs px-1.5 py-0.5 rounded ${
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
                    )}
                  </div>

                  {/* Total */}
                  <div className="flex items-center gap-2 ml-auto">
                    <span className="text-gray-500 text-sm">Total:</span>
                    <span className="font-bold text-lg">
                      {formatCurrency(shipment.total_cost_eur)}
                    </span>
                  </div>
                </div>
              </div>

              {/* Expanded details */}
              {expandedId === shipment.id && (
                <div className="border-t bg-gray-50 p-4 space-y-4">
                  {/* Full address details */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {/* Shipper full */}
                    <div className="bg-white p-3 rounded border">
                      <h4 className="text-xs font-medium text-gray-500 mb-2">EXPEDITEUR</h4>
                      <p className="font-medium">{shipment.shipper_name || '-'}</p>
                      {shipment.shipper_address && (
                        <p className="text-sm text-gray-600">{shipment.shipper_address}</p>
                      )}
                      <p className="text-sm text-gray-600">
                        {[shipment.shipper_city, shipment.shipper_country].filter(Boolean).join(', ') || '-'}
                      </p>
                    </div>
                    {/* Consignee full */}
                    <div className="bg-white p-3 rounded border">
                      <h4 className="text-xs font-medium text-gray-500 mb-2">DESTINATAIRE</h4>
                      <p className="font-medium">{shipment.consignee_name || '-'}</p>
                      {shipment.consignee_address && (
                        <p className="text-sm text-gray-600">{shipment.consignee_address}</p>
                      )}
                      <p className="text-sm text-gray-600">
                        {[shipment.consignee_city, shipment.consignee_country].filter(Boolean).join(', ') || '-'}
                      </p>
                    </div>
                  </div>

                  {/* Description */}
                  {shipment.description && (
                    <div className="bg-white p-3 rounded border">
                      <h4 className="text-xs font-medium text-gray-500 mb-1">DESCRIPTION</h4>
                      <p className="text-sm">{shipment.description}</p>
                    </div>
                  )}

                  {/* Receipt PDF - Recu DHL (only for outgoing shipments with tracking) */}
                  {shipment.direction === 'outgoing' && shipment.tracking_id && (
                    <div className="bg-white p-4 rounded border">
                      <h4 className="font-medium text-sm mb-3">Recu DHL</h4>
                      {shipment.receipt_pdf_path ? (
                        <div className="flex items-center gap-3">
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              openPdf(`/api/tracking/${shipment.tracking_id}/receipt`, `Recu DHL - ${shipment.awb_number}`)
                            }}
                            className="flex items-center gap-2 text-blue-600 hover:text-blue-700"
                          >
                            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                            </svg>
                            Voir
                          </button>
                          <a
                            href={`/api/tracking/${shipment.tracking_id}/receipt?download=true`}
                            className="flex items-center gap-1 text-green-600 hover:text-green-700 text-sm"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                            </svg>
                            Telecharger
                          </a>
                          <button
                            onClick={(e) => {
                              e.stopPropagation()
                              if (confirm('Supprimer le recu ?')) {
                                deleteReceiptMutation.mutate(shipment.tracking_id)
                              }
                            }}
                            disabled={deleteReceiptMutation.isPending}
                            className="text-red-500 hover:text-red-600 text-sm"
                          >
                            {deleteReceiptMutation.isPending ? '...' : 'Supprimer'}
                          </button>
                          <label className="text-gray-500 hover:text-gray-600 text-sm cursor-pointer" onClick={(e) => e.stopPropagation()}>
                            Remplacer
                            <input
                              type="file"
                              accept=".pdf"
                              className="hidden"
                              onChange={(e) => handleReceiptUpload(shipment.tracking_id, e)}
                            />
                          </label>
                        </div>
                      ) : (
                        <div className="flex items-center gap-3" onClick={(e) => e.stopPropagation()}>
                          <label className={`btn-secondary text-sm cursor-pointer ${uploadingReceipt === shipment.tracking_id ? 'opacity-50' : ''}`}>
                            {uploadingReceipt === shipment.tracking_id ? 'Envoi en cours...' : 'Ajouter un recu PDF'}
                            <input
                              type="file"
                              accept=".pdf"
                              className="hidden"
                              disabled={uploadingReceipt === shipment.tracking_id}
                              onChange={(e) => handleReceiptUpload(shipment.tracking_id, e)}
                            />
                          </label>
                          <span className="text-xs text-gray-500">Conservez le recu de l'envoi DHL</span>
                        </div>
                      )}
                      {uploadReceiptMutation.isError && (
                        <p className="text-red-500 text-sm mt-2">{uploadReceiptMutation.error.message}</p>
                      )}
                    </div>
                  )}

                  {/* FRET Costs */}
                  {shipment.fret_costs?.length > 0 && (
                    <div>
                      <h4 className="font-medium text-sm mb-2">Factures FRET (Transport)</h4>
                      <div className="space-y-2">
                        {shipment.fret_costs.map((cost, idx) => (
                          <div
                            key={idx}
                            className={`flex items-center justify-between p-3 rounded border ${
                              cost.is_credit_note
                                ? 'bg-green-50 border-green-200'
                                : cost.is_refunded
                                ? 'bg-gray-100 border-gray-200 opacity-60'
                                : 'bg-white'
                            }`}
                          >
                            <div className="flex items-center gap-3">
                              <InvoiceLink
                                invoiceNumber={cost.invoice_number}
                                invoiceId={cost.fret_invoice_id}
                                type="fret"
                                className={`font-mono text-sm ${cost.is_refunded ? 'line-through text-gray-500' : ''}`}
                              />
                              {cost.is_credit_note && (
                                <span className="badge badge-sm bg-green-100 text-green-700 border-green-300">
                                  AVOIR
                                </span>
                              )}
                              {cost.is_refunded && (
                                <span className="badge badge-sm bg-orange-100 text-orange-700 border-orange-300">
                                  REMBOURSE
                                </span>
                              )}
                              {!cost.is_refunded && !cost.is_credit_note && (
                                <span className={`badge badge-sm ${cost.status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                                  {cost.status === 'paid' ? 'Paye' : 'Non paye'}
                                </span>
                              )}
                              {cost.invoice_date && (
                                <span className="text-xs text-gray-500">
                                  {formatDate(cost.invoice_date)}
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-3">
                              <div className="text-right">
                                <span className={`font-medium ${
                                  cost.is_credit_note
                                    ? 'text-green-600'
                                    : cost.is_refunded
                                    ? 'line-through text-gray-400'
                                    : ''
                                }`}>
                                  {cost.is_credit_note ? '-' : ''}{formatCurrency(Math.abs(cost.amount_eur))}
                                </span>
                                {cost.currency === 'USD' && cost.amount && (
                                  <span className="text-xs text-gray-400 ml-1">
                                    ({formatCurrency(cost.amount, 'USD')})
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-2">
                                {cost.fret_invoice_id && (
                                  <button
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      openPdf(getFretPdfUrl(cost.fret_invoice_id), 'Facture ' + cost.invoice_number + '.pdf')
                                    }}
                                    className="text-dhl-red hover:underline text-sm"
                                    title="Facture FRET"
                                  >
                                    Facture
                                  </button>
                                )}
                                {cost.ob_document_id && (
                                  <button
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      openPdf(getDocumentPdfUrl(cost.ob_document_id), 'OB_' + shipment.awb_number + '.pdf')
                                    }}
                                    className="text-blue-600 hover:underline text-sm"
                                    title="Document OB"
                                  >
                                    OB
                                  </button>
                                )}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* DDQ Costs */}
                  {shipment.fddq_costs?.length > 0 && (
                    <div>
                      <h4 className="font-medium text-sm mb-2">Factures DDQ (Droit de Quai)</h4>
                      <div className="space-y-2">
                        {shipment.fddq_costs.map((cost, idx) => (
                          <div key={idx} className="bg-white rounded border">
                            <div className="flex items-center justify-between p-3">
                              <div className="flex items-center gap-3">
                                <InvoiceLink
                                  invoiceNumber={cost.invoice_number}
                                  invoiceId={cost.fddq_invoice_id}
                                  type="fddq"
                                  className="font-mono text-sm"
                                />
                                <span className={`badge badge-sm ${cost.status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                                  {cost.status === 'paid' ? 'Paye' : 'Non paye'}
                                </span>
                                {cost.ddq_reference && (
                                  <span className="text-xs text-gray-500">
                                    {cost.ddq_reference}
                                  </span>
                                )}
                              </div>
                              <div className="flex items-center gap-3">
                                <span className="font-medium">
                                  {formatCurrency(cost.amount_eur)}
                                </span>
                                {cost.payment_link && cost.status !== 'paid' && (
                                  <a
                                    href={cost.payment_link}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="btn-pay text-xs"
                                    onClick={(e) => e.stopPropagation()}
                                  >
                                    Payer
                                  </a>
                                )}
                                {/* Document buttons (DEC/FACT/AWB) */}
                                {cost.documents?.length > 0 && (
                                  <div className="flex flex-wrap gap-1">
                                    {cost.documents.map((doc) => (
                                      <button
                                        key={doc.id}
                                        onClick={(e) => {
                                          e.stopPropagation()
                                          openPdf(getFddqDocumentUrl(doc.id), doc.document_name)
                                        }}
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
                                )}
                                {cost.fddq_invoice_id && (
                                  <button
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      openPdf(getFddqPdfUrl(cost.fddq_invoice_id), cost.invoice_number + '.pdf')
                                    }}
                                    className="text-dhl-red hover:underline text-sm"
                                  >
                                    PDF
                                  </button>
                                )}
                                <button
                                  onClick={(e) => startFddqEdit(e, cost)}
                                  className="text-gray-500 hover:text-gray-700"
                                  title="Modifier FRET externe et route"
                                >
                                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                                  </svg>
                                </button>
                              </div>
                            </div>
                            {/* External FRET indicator */}
                            {cost.external_fret_amount > 0 && (
                              <div className="px-3 pb-2 text-xs text-purple-600">
                                FRET ext: {formatCurrency(cost.external_fret_amount)}
                                {(cost.origin_override || cost.destination_override) && (
                                  <span className="ml-1">
                                    ({cost.origin_override || '?'} → {cost.destination_override || '?'})
                                  </span>
                                )}
                              </div>
                            )}
                            {/* Inline edit form */}
                            {editingFddqId === cost.fddq_invoice_id && (
                              <div className="bg-purple-50 p-3 border-t" onClick={(e) => e.stopPropagation()}>
                                <div className="flex flex-wrap items-center gap-4">
                                  <div className="flex items-center gap-2">
                                    <label className="text-sm font-medium text-gray-700">FRET externe:</label>
                                    <input
                                      type="number"
                                      step="0.01"
                                      value={editFddqData.external_fret_amount}
                                      onChange={(e) => setEditFddqData({ ...editFddqData, external_fret_amount: e.target.value })}
                                      placeholder="0.00"
                                      className="input input-sm w-28"
                                    />
                                    <span className="text-sm text-gray-500">EUR</span>
                                  </div>
                                  <div className="flex items-center gap-2">
                                    <label className="text-sm font-medium text-gray-700">Route:</label>
                                    <input
                                      type="text"
                                      value={editFddqData.origin_override}
                                      onChange={(e) => setEditFddqData({ ...editFddqData, origin_override: e.target.value.toUpperCase() })}
                                      placeholder="MIL"
                                      className="input input-sm w-16 uppercase"
                                      maxLength={10}
                                    />
                                    <span className="text-gray-400">→</span>
                                    <input
                                      type="text"
                                      value={editFddqData.destination_override}
                                      onChange={(e) => setEditFddqData({ ...editFddqData, destination_override: e.target.value.toUpperCase() })}
                                      placeholder="SBH"
                                      className="input input-sm w-16 uppercase"
                                      maxLength={10}
                                    />
                                  </div>
                                  <div className="flex items-center gap-2">
                                    <button
                                      onClick={saveFddqEdit}
                                      disabled={updateFddqMutation.isPending}
                                      className="btn-primary text-sm px-3 py-1"
                                    >
                                      {updateFddqMutation.isPending ? '...' : 'Sauver'}
                                    </button>
                                    <button
                                      onClick={cancelFddqEdit}
                                      className="btn-secondary text-sm px-3 py-1"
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
                    </div>
                  )}

                  {/* No costs */}
                  {(!shipment.fret_costs?.length && !shipment.fddq_costs?.length) && (
                    <p className="text-gray-500 text-sm">Aucune facture associee a cette expedition</p>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Pagination info */}
      {!isLoading && data && (
        <div className="text-center text-sm text-gray-500">
          {data.shipments?.length || 0} / {data.total} expeditions
        </div>
      )}
    </div>
  )
}

export default ShipmentList
