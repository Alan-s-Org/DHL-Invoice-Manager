import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useSearchParams, Link } from 'react-router-dom'
import { fetchOutgoingShipments, updateShipment, deleteShipment, deleteTrackedShipment, addShipmentNote, deleteShipmentNote, fetchShipmentDetail, importTrackingReceipt, uploadTrackingReceipt, deleteTrackingReceipt, getFretPdfUrl, getFddqPdfUrl, getDocumentPdfUrl, getFddqDocumentUrl } from '../api'
import SyncButton from './SyncButton'
import AWBLink from './AWBLink'
import InvoiceLink from './InvoiceLink'
import PdfViewerModal from './PdfViewerModal'

function OutgoingShipments() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [expandedId, setExpandedId] = useState(null)
  const [editingNameId, setEditingNameId] = useState(null)
  const [editName, setEditName] = useState('')
  const [showNotesId, setShowNotesId] = useState(null)
  const [newNote, setNewNote] = useState('')
  const [showImportForm, setShowImportForm] = useState(false)
  const [importFile, setImportFile] = useState(null)
  const [importLabel, setImportLabel] = useState('')
  const [deleteConfirmId, setDeleteConfirmId] = useState(null)
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [uploadingReceipt, setUploadingReceipt] = useState(null)

  const queryClient = useQueryClient()

  // Fetch outgoing shipments including tracked ones
  const { data, isLoading } = useQuery({
    queryKey: ['outgoing-shipments', searchParams.get('search')],
    queryFn: () =>
      fetchOutgoingShipments({
        search: searchParams.get('search') || undefined,
        include_tracked: true,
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
      queryClient.invalidateQueries(['outgoing-shipments'])
      setEditingNameId(null)
    },
  })

  // Add note mutation
  const addNoteMutation = useMutation({
    mutationFn: ({ shipmentId, content }) => addShipmentNote(shipmentId, content),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipment-detail', showNotesId])
      queryClient.invalidateQueries(['outgoing-shipments'])
      setNewNote('')
    },
  })

  // Delete note mutation
  const deleteNoteMutation = useMutation({
    mutationFn: ({ shipmentId, noteId }) => deleteShipmentNote(shipmentId, noteId),
    onSuccess: () => {
      queryClient.invalidateQueries(['shipment-detail', showNotesId])
      queryClient.invalidateQueries(['outgoing-shipments'])
    },
  })

  // Import receipt mutation
  const importReceiptMutation = useMutation({
    mutationFn: ({ file, label }) => importTrackingReceipt(file, label),
    onSuccess: (data) => {
      queryClient.invalidateQueries(['outgoing-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      setShowImportForm(false)
      setImportFile(null)
      setImportLabel('')
      alert(`Recu importe avec succes!\nAWB: ${data.awb_number}\nClient: ${data.consignee_name || 'N/A'}\nTarif estime: ${data.quote_amount_usd ? data.quote_amount_usd.toFixed(2) + ' USD' : 'N/A'}`)
    },
  })

  // Delete shipment mutation - handles both tracked and regular shipments
  const deleteShipmentMutation = useMutation({
    mutationFn: (shipment) => {
      // For tracked shipments (id starts with "tracked_"), use tracking API
      if (typeof shipment.id === 'string' && shipment.id.startsWith('tracked_')) {
        const trackingId = shipment.tracking_id || parseInt(shipment.id.replace('tracked_', ''))
        return deleteTrackedShipment(trackingId)
      }
      // For regular shipments, use shipment API
      return deleteShipment(shipment.id)
    },
    onSuccess: () => {
      queryClient.invalidateQueries(['outgoing-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      setDeleteConfirmId(null)
    },
  })

  // Upload receipt mutation
  const uploadReceiptMutation = useMutation({
    mutationFn: ({ id, file }) => uploadTrackingReceipt(id, file),
    onSuccess: () => {
      queryClient.invalidateQueries(['outgoing-shipments'])
      setUploadingReceipt(null)
    },
  })

  // Delete receipt mutation
  const deleteReceiptMutation = useMutation({
    mutationFn: deleteTrackingReceipt,
    onSuccess: () => {
      queryClient.invalidateQueries(['outgoing-shipments'])
    },
  })

  // Helper: Check if a shipment can be deleted (no FRET or FDDQ invoice associated)
  const canDeleteShipment = (shipment) => {
    // Tracked shipments without invoice can always be deleted
    if (typeof shipment.id === 'string' && shipment.id.startsWith('tracked_')) {
      return true
    }
    // For regular shipments, check if there are any associated invoices
    const hasFretInvoice = (shipment.fret_costs && shipment.fret_costs.length > 0) ||
                          (shipment.total_fret_usd && shipment.total_fret_usd > 0) ||
                          (shipment.total_fret_eur && shipment.total_fret_eur > 0)
    const hasFddqInvoice = (shipment.fddq_costs && shipment.fddq_costs.length > 0) ||
                          (shipment.total_fddq_eur && shipment.total_fddq_eur > 0)
    return !hasFretInvoice && !hasFddqInvoice
  }

  // Handle import form submit
  const handleImportSubmit = (e) => {
    e.preventDefault()
    if (!importFile) return
    importReceiptMutation.mutate({ file: importFile, label: importLabel || null })
  }

  // Handle receipt file upload
  const handleReceiptUpload = (trackingId, event) => {
    const file = event.target.files?.[0]
    if (file) {
      setUploadingReceipt(trackingId)
      uploadReceiptMutation.mutate({ id: trackingId, file })
    }
  }

  const formatDate = (dateStr) => {
    if (!dateStr) return '-'
    // Date-only strings (YYYY-MM-DD) parse as UTC midnight, which shifts the
    // day back in negative-offset timezones (St Barth = UTC-4). Parse as local.
    const s = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
    return new Date(s).toLocaleDateString('fr-FR')
  }

  const formatCurrency = (amount, currency = 'EUR') => {
    if (amount === null || amount === undefined) return '-'
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
    }).format(amount)
  }

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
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

  // Calculate summary totals for FRET and DDQ
  const summary = data?.shipments?.reduce(
    (acc, s) => {
      const fretAmount = parseFloat(s.total_fret_eur || 0)
      const fddqAmount = parseFloat(s.total_fddq_eur || 0)
      const quoteAmount = parseFloat(s.quote_amount_usd || 0)

      acc.fret += fretAmount
      acc.fddq += fddqAmount
      acc.quotes += quoteAmount
      acc.total += fretAmount + fddqAmount

      // Calculate unpaid
      if (s.fret_status !== 'paid' && fretAmount > 0) {
        acc.unpaid += fretAmount
      }
      if (s.fddq_status !== 'paid' && fddqAmount > 0) {
        acc.unpaid += fddqAmount
      }

      return acc
    },
    { fret: 0, fddq: 0, quotes: 0, total: 0, unpaid: 0 }
  ) || { fret: 0, fddq: 0, quotes: 0, total: 0, unpaid: 0 }

  // Group shipments by client (consignee)
  const shipmentsByClient = data?.shipments?.reduce((acc, s) => {
    const clientName = s.consignee_name || 'Client inconnu'
    if (!acc[clientName]) {
      acc[clientName] = []
    }
    acc[clientName].push(s)
    return acc
  }, {}) || {}

  const clientNames = Object.keys(shipmentsByClient).sort()

  return (
    <div className="space-y-4">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-semibold flex items-center gap-2">
            <span className="text-2xl">📤</span>
            Mes Envois Clients
          </h2>
          <p className="text-sm text-gray-500 mt-1">
            Expeditions depuis Saint-Barthelemy vers mes clients
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => setShowImportForm(!showImportForm)}
            className="btn-secondary text-sm"
            title="Importer un recu d'expedition DHL"
          >
            📄 Importer Recu
          </button>
          <SyncButton />
        </div>
      </div>

      {/* Import Receipt Form */}
      {showImportForm && (
        <div className="card bg-blue-50 border-blue-200">
          <div className="card-body">
            <h3 className="font-semibold mb-2 flex items-center gap-2">
              📄 Importer un Recu d'Expedition DHL
            </h3>
            <p className="text-sm text-gray-600 mb-4">
              Importez le PDF du recu d'expedition pour extraire automatiquement les informations
              (AWB, tarif estime, client, dates). Le tarif estime sera compare avec la facture
              FRET lorsqu'elle arrivera.
            </p>
            <form onSubmit={handleImportSubmit} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">Fichier PDF du recu *</label>
                  <input
                    type="file"
                    accept=".pdf"
                    onChange={(e) => setImportFile(e.target.files?.[0] || null)}
                    className="input w-full"
                    required
                  />
                  <p className="text-xs text-gray-500 mt-1">
                    Recu d'expedition genere par MyDHL+
                  </p>
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Description (optionnel)</label>
                  <input
                    type="text"
                    value={importLabel}
                    onChange={(e) => setImportLabel(e.target.value)}
                    placeholder="Ex: Envoi client Dupont"
                    className="input w-full"
                  />
                  <p className="text-xs text-gray-500 mt-1">
                    Si vide, la description sera extraite du recu
                  </p>
                </div>
              </div>
              <div className="flex gap-2 justify-end">
                <button
                  type="button"
                  onClick={() => {
                    setShowImportForm(false)
                    setImportFile(null)
                    setImportLabel('')
                  }}
                  className="btn-secondary"
                >
                  Annuler
                </button>
                <button
                  type="submit"
                  className="btn-primary"
                  disabled={importReceiptMutation.isLoading || !importFile}
                >
                  {importReceiptMutation.isLoading ? 'Import en cours...' : 'Importer et creer le suivi'}
                </button>
              </div>
              {importReceiptMutation.isError && (
                <p className="text-red-600 text-sm">{importReceiptMutation.error.message}</p>
              )}
            </form>
          </div>
        </div>
      )}

      {/* Summary Cards */}
      {data && (
        <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
          <div className="card p-4 text-center bg-blue-50 border-blue-200">
            <p className="text-xs text-blue-600 font-medium">ENVOIS</p>
            <p className="text-2xl font-bold text-blue-700">{data.total || 0}</p>
          </div>
          <div className="card p-4 text-center">
            <p className="text-xs text-gray-500">Clients</p>
            <p className="text-2xl font-bold">{clientNames.length}</p>
          </div>
          <div className="card p-4 text-center">
            <p className="text-xs text-gray-500">Quotes</p>
            <p className="text-lg font-bold">{formatCurrency(summary.quotes, 'USD')}</p>
          </div>
          <div className="card p-4 text-center">
            <p className="text-xs text-gray-500">Total FRET</p>
            <p className="text-lg font-bold">{formatCurrency(summary.fret)}</p>
          </div>
          <div className="card p-4 text-center">
            <p className="text-xs text-gray-500">Total DDQ</p>
            <p className="text-lg font-bold">{formatCurrency(summary.fddq)}</p>
          </div>
          {summary.unpaid > 0 && (
            <div className="card p-4 text-center">
              <p className="text-xs text-gray-500">A payer</p>
              <p className="text-lg font-bold text-orange-600">{formatCurrency(summary.unpaid)}</p>
            </div>
          )}
        </div>
      )}

      {/* Search */}
      <div className="card">
        <div className="card-body">
          <form onSubmit={handleSearch} className="flex gap-2">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="AWB, client, destination..."
              className="input flex-1"
            />
            <button type="submit" className="btn-secondary">
              Rechercher
            </button>
          </form>
        </div>
      </div>

      {/* Loading */}
      {isLoading && (
        <div className="card p-8 text-center">
          <div className="spinner mx-auto"></div>
          <p className="mt-2 text-gray-500 text-sm">Chargement...</p>
        </div>
      )}

      {/* Shipments by Client */}
      {!isLoading && (
        <div className="space-y-6">
          {data?.shipments?.length === 0 && (
            <div className="empty-state">
              <div className="empty-state-icon">📤</div>
              <p>Aucun envoi trouve</p>
              <p className="text-sm text-gray-400 mt-1">
                Les envois apparaissent ici lorsque vous expediez depuis SBH
              </p>
            </div>
          )}

          {clientNames.map((clientName) => (
            <div key={clientName} className="space-y-2">
              {/* Client Header */}
              <div className="flex items-center gap-3 px-2">
                <span className="text-lg">👤</span>
                <h3 className="font-semibold text-gray-800">{clientName}</h3>
                <span className="text-sm text-gray-500">
                  ({shipmentsByClient[clientName].length} envoi{shipmentsByClient[clientName].length > 1 ? 's' : ''})
                </span>
              </div>

              {/* Client Shipments */}
              <div className="space-y-2">
                {shipmentsByClient[clientName].map((shipment) => (
                  <div
                    key={shipment.id}
                    className={`card overflow-hidden border-l-4 ${
                      shipment.is_tracked
                        ? 'border-l-indigo-400 bg-indigo-50/30'
                        : 'border-l-blue-400'
                    }`}
                  >
                    {/* Header */}
                    <div
                      className="p-4 cursor-pointer hover:bg-gray-50"
                      onClick={() => toggleExpand(shipment.id)}
                    >
                      <div className="flex items-start justify-between mb-2">
                        <div className="flex-1">
                          <div className="flex items-center gap-3 flex-wrap">
                            <AWBLink awbNumber={shipment.awb_number} size="lg" />
                            <span className="text-sm px-2 py-1 bg-gray-100 rounded font-medium">
                              → {shipment.destination || '?'}
                            </span>
                            {/* Tracking status badge */}
                            {shipment.is_tracked && (
                              <Link
                                to={`/tracking?search=${shipment.awb_number}`}
                                className="inline-flex items-center gap-1 text-xs px-2 py-1 rounded bg-indigo-100 text-indigo-700 hover:bg-indigo-200 transition-colors"
                                onClick={(e) => e.stopPropagation()}
                              >
                                <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
                                </svg>
                                {shipment.tracking_status === 'delivered' ? 'Livre' :
                                 shipment.tracking_status === 'in_transit' ? 'En transit' :
                                 shipment.tracking_status === 'pending' ? 'En attente' : 'Suivi'}
                              </Link>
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
                              >
                                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                                </svg>
                              </button>
                              <button onClick={cancelEditName} className="text-gray-400 hover:text-gray-600 p-1">
                                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                                </svg>
                              </button>
                            </div>
                          ) : (
                            <div className="flex items-center gap-2 mt-1">
                              {shipment.custom_name ? (
                                <span className="text-sm font-medium text-gray-700">{shipment.custom_name}</span>
                              ) : (
                                <span className="text-sm text-gray-400 italic">Sans nom</span>
                              )}
                              <button
                                onClick={(e) => startEditName(e, shipment)}
                                className="text-gray-400 hover:text-gray-600 p-1"
                              >
                                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
                                </svg>
                              </button>
                            </div>
                          )}
                        </div>

                        <div className="flex items-center gap-3">
                          {shipment.shipment_date && (
                            <span className="text-sm text-gray-500">{formatDate(shipment.shipment_date)}</span>
                          )}
                          <svg
                            className={`w-5 h-5 text-gray-400 transition-transform ${expandedId === shipment.id ? 'rotate-180' : ''}`}
                            fill="none"
                            stroke="currentColor"
                            viewBox="0 0 24 24"
                          >
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                          </svg>
                        </div>
                      </div>

                      {/* Notes panel */}
                      {showNotesId === shipment.id && (
                        <div
                          className="bg-yellow-50 border border-yellow-200 rounded-lg p-3 mb-3"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <h4 className="font-medium text-sm mb-2">Notes</h4>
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
                          <form onSubmit={handleAddNote} className="flex gap-2">
                            <input
                              type="text"
                              value={newNote}
                              onChange={(e) => setNewNote(e.target.value)}
                              placeholder="Ajouter une note..."
                              className="input input-sm flex-1"
                            />
                            <button type="submit" className="btn-primary text-sm px-3" disabled={!newNote.trim()}>
                              Ajouter
                            </button>
                          </form>
                        </div>
                      )}

                      {/* Shipment info */}
                      {(shipment.pieces || shipment.weight_kg || shipment.service_type || shipment.quote_amount_usd) && (
                        <div className="flex flex-wrap gap-2 mb-3 text-xs">
                          {shipment.pieces && (
                            <span className="px-2 py-1 bg-gray-100 rounded">{shipment.pieces} colis</span>
                          )}
                          {(shipment.weight_lbs || shipment.weight_kg) && (
                            <span className="px-2 py-1 bg-gray-100 rounded">
                              {shipment.weight_lbs ? `${shipment.weight_lbs} lbs` : `${shipment.weight_kg} kg`}
                            </span>
                          )}
                          {shipment.service_type && (
                            <span className="px-2 py-1 bg-blue-50 text-blue-700 rounded">{shipment.service_type}</span>
                          )}
                          {shipment.quote_amount_usd && (
                            <span className="px-2 py-1 bg-green-50 text-green-700 rounded font-medium">
                              Quote: {shipment.quote_amount_usd.toFixed(2)} USD
                            </span>
                          )}
                        </div>
                      )}

                      {/* Costs summary - FRET and DDQ */}
                      {(shipment.total_fret_eur > 0 || shipment.total_fddq_eur > 0 || shipment.fret_costs?.length > 0 || shipment.fddq_costs?.length > 0) && (
                        <div className="flex flex-wrap items-center gap-4 mb-3 py-2 border-y bg-gray-50 -mx-4 px-4">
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
                          </div>

                          {/* Total */}
                          {(shipment.total_fret_eur > 0 || shipment.total_fddq_eur > 0) && (
                            <div className="flex items-center gap-2 ml-auto">
                              <span className="text-gray-500 text-sm">Total:</span>
                              <span className="font-bold">
                                {formatCurrency((shipment.total_fret_eur || 0) + (shipment.total_fddq_eur || 0))}
                              </span>
                            </div>
                          )}
                        </div>
                      )}

                      {/* Delivery info and actions */}
                      <div className="flex items-center gap-4 pt-3 border-t">
                        {shipment.estimated_delivery && !shipment.actual_delivery && (
                          <div className="flex items-center gap-1 text-sm text-gray-500">
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
                            </svg>
                            Livraison prevue: {formatDate(shipment.estimated_delivery)}
                          </div>
                        )}
                        {shipment.actual_delivery && (
                          <div className="flex items-center gap-1 text-sm text-green-600">
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                            </svg>
                            Livre le {formatDate(shipment.actual_delivery)}
                          </div>
                        )}
                        <div className="ml-auto flex items-center gap-2">
                          {/* Delete button - only show if no FRET or FDDQ invoice associated */}
                          {canDeleteShipment(shipment) ? (
                            deleteConfirmId === shipment.id ? (
                              <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                                <span className="text-sm text-red-600">Supprimer ?</span>
                                <button
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    deleteShipmentMutation.mutate(shipment)
                                  }}
                                  className="text-xs px-2 py-1 bg-red-600 text-white rounded hover:bg-red-700"
                                  disabled={deleteShipmentMutation.isLoading}
                                >
                                  {deleteShipmentMutation.isLoading ? '...' : 'Oui'}
                                </button>
                                <button
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    setDeleteConfirmId(null)
                                  }}
                                  className="text-xs px-2 py-1 bg-gray-200 text-gray-700 rounded hover:bg-gray-300"
                                >
                                  Non
                                </button>
                              </div>
                            ) : (
                              <button
                                onClick={(e) => {
                                  e.stopPropagation()
                                  setDeleteConfirmId(shipment.id)
                                }}
                                className="text-gray-400 hover:text-red-600 p-1"
                                title="Supprimer l'envoi"
                              >
                                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                                </svg>
                              </button>
                            )
                          ) : (
                            <span
                              className="text-gray-300 p-1 cursor-not-allowed"
                              title="Impossible de supprimer : facture FRET ou FDDQ associee"
                            >
                              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                              </svg>
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    {/* Expanded details */}
                    {expandedId === shipment.id && (
                      <div className="border-t bg-gray-50 p-4 space-y-4">
                        {/* Destination details */}
                        <div className="bg-white p-3 rounded border">
                          <h4 className="text-xs font-medium text-gray-500 mb-2">DESTINATAIRE (CLIENT)</h4>
                          <p className="font-medium">{shipment.consignee_name || '-'}</p>
                          {shipment.consignee_address && (
                            <p className="text-sm text-gray-600">{shipment.consignee_address}</p>
                          )}
                          <p className="text-sm text-gray-600">
                            {[shipment.consignee_city, shipment.consignee_country].filter(Boolean).join(', ') || '-'}
                          </p>
                        </div>

                        {/* Shipper details if available */}
                        {(shipment.shipper_name || shipment.origin) && (
                          <div className="bg-white p-3 rounded border">
                            <h4 className="text-xs font-medium text-gray-500 mb-2">EXPEDITEUR</h4>
                            {shipment.shipper_name && (
                              <p className="font-medium">{shipment.shipper_name}</p>
                            )}
                            {shipment.origin && (
                              <p className="text-sm text-gray-600">{shipment.origin}</p>
                            )}
                          </div>
                        )}

                        {/* Receipt PDF - Recu DHL */}
                        {shipment.tracking_id && (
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
                                          PDF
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
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Total */}
      {!isLoading && data && (
        <div className="text-center text-sm text-gray-500">
          {data.shipments?.length || 0} envois vers {clientNames.length} client{clientNames.length > 1 ? 's' : ''}
        </div>
      )}
    </div>
  )
}

export default OutgoingShipments
