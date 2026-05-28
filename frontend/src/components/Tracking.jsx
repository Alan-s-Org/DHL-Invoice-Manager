import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useSearchParams, Link } from 'react-router-dom'
import AWBLink from './AWBLink'
import PdfViewerModal from './PdfViewerModal'
import PushNotificationManager from './PushNotificationManager'
import {
  fetchTrackedShipments,
  fetchTrackedShipment,
  createTrackedShipment,
  updateTrackedShipment,
  deleteTrackedShipment,
  refreshTrackedShipment,
  refreshAllTracking,
  matchTrackedWithInvoices,
  fetchTrackingStats,
  uploadTrackingReceipt,
  deleteTrackingReceipt,
  importTrackingReceipt,
  getAutoTrackingConfig,
  setAutoTrackingConfig,
  cleanupDeliveredTracking,
  getApiUsage
} from '../api'

function Tracking() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [showAddForm, setShowAddForm] = useState(false)
  const [showImportForm, setShowImportForm] = useState(false)
  const [expandedId, setExpandedId] = useState(null)
  const [editingId, setEditingId] = useState(null)
  const [editData, setEditData] = useState({})
  const [uploadingReceipt, setUploadingReceipt] = useState(null)
  const [importFile, setImportFile] = useState(null)
  const [importLabel, setImportLabel] = useState('')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const queryClient = useQueryClient()

  // Form state for new tracking
  const [newTracking, setNewTracking] = useState({
    awb_number: '',
    shipment_type: 'incoming',
    label: '',
    counterpart_name: '',
    quote_amount_usd: ''
  })

  const shipmentType = searchParams.get('type') || ''
  const status = searchParams.get('status') || ''
  const isActive = searchParams.get('active')

  // Fetch tracked shipments - auto-refresh every 2 minutes for active shipments
  const { data, isLoading } = useQuery({
    queryKey: ['tracked-shipments', shipmentType, status, isActive, searchParams.get('search')],
    queryFn: () =>
      fetchTrackedShipments({
        shipment_type: shipmentType || undefined,
        status: status || undefined,
        is_active: isActive === 'true' ? true : isActive === 'false' ? false : undefined,
        search: searchParams.get('search') || undefined,
      }),
    refetchInterval: 2 * 60 * 1000, // Auto-refresh every 2 minutes
    refetchIntervalInBackground: false, // Only when tab is active
  })

  // Fetch stats - auto-refresh with tracking data
  const { data: stats } = useQuery({
    queryKey: ['tracking-stats'],
    queryFn: fetchTrackingStats,
    refetchInterval: 2 * 60 * 1000,
    refetchIntervalInBackground: false,
  })

  // Fetch auto-tracking config
  const { data: autoTrackingConfig, refetch: refetchTrackingConfig } = useQuery({
    queryKey: ['auto-tracking-config'],
    queryFn: getAutoTrackingConfig,
  })

  // Fetch API usage stats
  const { data: apiUsage, refetch: refetchApiUsage } = useQuery({
    queryKey: ['api-usage'],
    queryFn: getApiUsage,
    refetchInterval: 60 * 1000, // Refresh every minute
  })

  // Update auto-tracking config
  const updateTrackingConfig = async (enabled, interval) => {
    try {
      await setAutoTrackingConfig({ enabled, interval_minutes: interval })
      refetchTrackingConfig()
    } catch (e) {
      console.error('Failed to update tracking config:', e)
    }
  }

  // Fetch details for expanded item - auto-refresh for active tracking
  const { data: expandedDetail } = useQuery({
    queryKey: ['tracked-detail', expandedId],
    queryFn: () => fetchTrackedShipment(expandedId),
    enabled: !!expandedId,
    refetchInterval: (query) => {
      // Only auto-refresh if shipment is in transit
      const status = query.state.data?.tracking_status
      return status === 'in_transit' || status === 'out_for_delivery' ? 60 * 1000 : false
    },
  })

  // Create mutation
  const createMutation = useMutation({
    mutationFn: createTrackedShipment,
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      setShowAddForm(false)
      setNewTracking({
        awb_number: '',
        shipment_type: 'incoming',
        label: '',
        counterpart_name: '',
        quote_amount_usd: ''
      })
    },
  })

  // Update mutation
  const updateMutation = useMutation({
    mutationFn: ({ id, data }) => updateTrackedShipment(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracked-detail'])
      setEditingId(null)
      setEditData({})
    },
  })

  // Start editing with full form
  const startEditing = (item) => {
    setEditingId(item.id)
    setEditData({
      label: item.label || '',
      counterpart_name: item.counterpart_name || '',
      shipment_type: item.shipment_type,
      quote_amount_usd: item.quote_amount_usd || '',
    })
  }

  const cancelEditing = () => {
    setEditingId(null)
    setEditData({})
  }

  const saveEditing = () => {
    const updates = {
      label: editData.label?.trim() || null,
      counterpart_name: editData.counterpart_name?.trim() || null,
      shipment_type: editData.shipment_type,
    }
    if (editData.quote_amount_usd) {
      updates.quote_amount_usd = parseFloat(editData.quote_amount_usd)
    }
    updateMutation.mutate({ id: editingId, data: updates })
  }

  // Delete mutation
  const deleteMutation = useMutation({
    mutationFn: deleteTrackedShipment,
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      setExpandedId(null)
    },
  })

  // Refresh single mutation
  const refreshMutation = useMutation({
    mutationFn: refreshTrackedShipment,
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracked-detail'])
      queryClient.invalidateQueries(['tracking-stats'])
    },
  })

  // Refresh all mutation (synchronous)
  const refreshAllMutation = useMutation({
    mutationFn: () => refreshAllTracking(true),  // sync=true
    onSuccess: (data) => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracked-detail'])
      queryClient.invalidateQueries(['tracking-stats'])
      const errors = data.results?.filter(r => r.error)?.length || 0
      const success = (data.count || 0) - errors
      if (errors > 0) {
        alert(`${success} colis actualises, ${errors} erreur(s)`)
      } else {
        alert(`${data.count} colis actualises avec succes`)
      }
    },
    onError: (error) => {
      alert(`Erreur: ${error.message}`)
    }
  })

  // Cleanup delivered mutation
  const cleanupMutation = useMutation({
    mutationFn: () => cleanupDeliveredTracking(48),
    onSuccess: (data) => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      alert(`${data.deleted_count} colis livre(s) supprime(s)`)
    },
  })

  // Match invoices mutation
  const matchMutation = useMutation({
    mutationFn: matchTrackedWithInvoices,
    onSuccess: (data) => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracked-detail'])
      queryClient.invalidateQueries(['tracking-stats'])
      alert(`Matching termine: ${data.fddq_matched} DDQ, ${data.fret_matched} FRET associees`)
    },
  })

  // Upload receipt mutation
  const uploadReceiptMutation = useMutation({
    mutationFn: ({ id, file }) => uploadTrackingReceipt(id, file),
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-detail'])
      queryClient.invalidateQueries(['tracked-shipments'])
      setUploadingReceipt(null)
    },
  })

  // Delete receipt mutation
  const deleteReceiptMutation = useMutation({
    mutationFn: deleteTrackingReceipt,
    onSuccess: () => {
      queryClient.invalidateQueries(['tracked-detail'])
      queryClient.invalidateQueries(['tracked-shipments'])
    },
  })

  // Import receipt mutation (creates new tracked shipment from receipt)
  const importReceiptMutation = useMutation({
    mutationFn: ({ file, label }) => importTrackingReceipt(file, label),
    onSuccess: (data) => {
      queryClient.invalidateQueries(['tracked-shipments'])
      queryClient.invalidateQueries(['tracking-stats'])
      setShowImportForm(false)
      setImportFile(null)
      setImportLabel('')
      alert(`Recu importe avec succes!\nAWB: ${data.awb_number}\nTarif estime: ${data.quote_amount_usd ? data.quote_amount_usd.toFixed(2) + ' USD' : 'N/A'}`)
    },
  })

  // Handle import form submit
  const handleImportSubmit = (e) => {
    e.preventDefault()
    if (!importFile) return
    importReceiptMutation.mutate({ file: importFile, label: importLabel || null })
  }

  // Handle receipt file change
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

  const formatDateTime = (dateStr) => {
    if (!dateStr) return '-'
    return new Date(dateStr).toLocaleString('fr-FR')
  }

  const formatCurrency = (amount, currency = 'USD') => {
    if (amount === null || amount === undefined) return '-'
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
    }).format(amount)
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

  const handleCreateSubmit = (e) => {
    e.preventDefault()
    const data = {
      awb_number: newTracking.awb_number.trim(),
      shipment_type: newTracking.shipment_type,
      label: newTracking.label.trim() || null,
      counterpart_name: newTracking.counterpart_name.trim() || null,
    }
    if (newTracking.quote_amount_usd) {
      data.quote_amount_usd = parseFloat(newTracking.quote_amount_usd)
    }
    createMutation.mutate(data)
  }

  const getStatusColor = (status) => {
    switch (status) {
      case 'pending': return 'bg-gray-100 text-gray-700'
      case 'in_transit': return 'bg-blue-100 text-blue-700'
      case 'out_for_delivery': return 'bg-yellow-100 text-yellow-700'
      case 'delivered': return 'bg-green-100 text-green-700'
      case 'exception': return 'bg-red-100 text-red-700'
      default: return 'bg-gray-100 text-gray-700'
    }
  }

  const getStatusLabel = (status) => {
    switch (status) {
      case 'pending': return 'En attente'
      case 'in_transit': return 'En transit'
      case 'out_for_delivery': return 'En livraison'
      case 'delivered': return 'Livre'
      case 'exception': return 'Probleme'
      default: return status
    }
  }

  const getTypeIcon = (type) => {
    return type === 'incoming' ? '📥' : '📤'
  }

  const getTypeLabel = (type) => {
    return type === 'incoming' ? 'Reception' : 'Envoi'
  }

  // Render a single shipment card
  const renderShipmentCard = (item) => (
    <div
      key={item.id}
      className={`card overflow-hidden border-l-4 ${
        item.shipment_type === 'incoming' ? 'border-l-green-400' : 'border-l-blue-400'
      } ${item.tracking_status === 'delivered' ? 'opacity-75' : ''}`}
    >
      {/* Header */}
      <div
        className="p-4 cursor-pointer hover:bg-gray-50"
        onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}
      >
        <div className="flex items-start justify-between">
          <div className="flex-1">
            <div className="flex items-center gap-3 flex-wrap">
              <span className="text-xl" title={getTypeLabel(item.shipment_type)}>
                {getTypeIcon(item.shipment_type)}
              </span>
              <AWBLink awbNumber={item.awb_number} size="lg" />
              <span className={`text-xs px-2 py-1 rounded font-medium ${getStatusColor(item.tracking_status)}`}>
                {getStatusLabel(item.tracking_status)}
              </span>
              {item.tracking_location && (
                <span className="text-sm text-gray-500">
                  @ {item.tracking_location}
                </span>
              )}
            </div>

            {/* Label and counterpart */}
            <div className="flex items-center gap-3 mt-1 text-sm">
              {item.label ? (
                <span className="font-medium text-gray-700">{item.label}</span>
              ) : (
                <span className="text-gray-400 italic">Sans description</span>
              )}
              <button
                onClick={(e) => {
                  e.stopPropagation()
                  startEditing(item)
                }}
                className="text-gray-400 hover:text-blue-600 transition-colors"
                title="Modifier"
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
                </svg>
              </button>
              {item.counterpart_name && (
                <span className="text-gray-500">
                  ({item.shipment_type === 'incoming' ? 'de' : 'pour'} {item.counterpart_name})
                </span>
              )}
            </div>

            {/* Route info */}
            {(item.origin || item.destination) && (
              <div className="flex items-center gap-2 mt-2 text-sm text-gray-600">
                <span className="font-medium">{item.origin || '?'}</span>
                {item.origin_city && <span className="text-xs">({item.origin_city})</span>}
                <span>→</span>
                <span className="font-medium">{item.destination || '?'}</span>
                {item.destination_city && <span className="text-xs">({item.destination_city})</span>}
              </div>
            )}
          </div>

          <div className="flex items-center gap-4">
            {item.quote_amount_usd && (
              <div className="text-right">
                <p className="text-xs text-gray-500">Quote</p>
                <p className="font-medium">{formatCurrency(item.quote_amount_usd)}</p>
              </div>
            )}
            {item.estimated_delivery && item.tracking_status !== 'delivered' && (
              <div className="text-right">
                <p className="text-xs text-gray-500">Livraison prevue</p>
                <p className="font-medium">{formatDate(item.estimated_delivery)}</p>
              </div>
            )}
            {item.actual_delivery && item.tracking_status === 'delivered' && (
              <div className="text-right">
                <p className="text-xs text-green-600">Livre le</p>
                <p className="font-medium text-green-700">{formatDateTime(item.actual_delivery)}</p>
              </div>
            )}
            <svg
              className={`w-5 h-5 text-gray-400 transition-transform ${expandedId === item.id ? 'rotate-180' : ''}`}
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
            </svg>
          </div>
        </div>

        {/* Status detail and invoice badges */}
        <div className="flex items-center gap-3 mt-2">
          {item.tracking_status_detail && (
            <span className="text-xs text-gray-500">{item.tracking_status_detail}</span>
          )}
          {item.fddq_invoice_id && (
            <span className="text-xs px-2 py-0.5 rounded bg-purple-50 text-purple-700">
              DDQ associee
            </span>
          )}
          {item.fret_invoice_id && (
            <span className="text-xs px-2 py-0.5 rounded bg-orange-50 text-orange-700">
              FRET associee
            </span>
          )}
          {item.tracking_error && (
            <span className="text-xs text-red-600" title={item.tracking_error}>
              ⚠️ Erreur
            </span>
          )}
        </div>
      </div>

      {/* Edit Form Modal */}
      {editingId === item.id && (
        <div className="border-t bg-blue-50 p-4" onClick={(e) => e.stopPropagation()}>
          <h4 className="font-semibold text-sm mb-4 flex items-center gap-2">
            <svg className="w-4 h-4 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
            </svg>
            Modifier l'envoi
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium mb-1">Type d'envoi</label>
              <select
                value={editData.shipment_type}
                onChange={(e) => setEditData({ ...editData, shipment_type: e.target.value })}
                className="input w-full"
              >
                <option value="incoming">Reception (fournisseur → moi)</option>
                <option value="outgoing">Envoi (moi → client)</option>
              </select>
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Description</label>
              <input
                type="text"
                value={editData.label}
                onChange={(e) => setEditData({ ...editData, label: e.target.value })}
                placeholder="Ex: Commande Apple, Pieces iPhone..."
                className="input w-full"
              />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">
                {editData.shipment_type === 'incoming' ? 'Fournisseur' : 'Client'}
              </label>
              <input
                type="text"
                value={editData.counterpart_name}
                onChange={(e) => setEditData({ ...editData, counterpart_name: e.target.value })}
                placeholder={editData.shipment_type === 'incoming' ? 'Nom du fournisseur' : 'Nom du client'}
                className="input w-full"
              />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">Quote (USD)</label>
              <input
                type="number"
                step="0.01"
                value={editData.quote_amount_usd}
                onChange={(e) => setEditData({ ...editData, quote_amount_usd: e.target.value })}
                placeholder="Prix de la quote"
                className="input w-full"
              />
            </div>
          </div>
          <div className="flex gap-2 justify-end mt-4">
            <button
              type="button"
              onClick={cancelEditing}
              className="btn-secondary text-sm"
            >
              Annuler
            </button>
            <button
              type="button"
              onClick={saveEditing}
              disabled={updateMutation.isLoading}
              className="btn-primary text-sm"
            >
              {updateMutation.isLoading ? 'Enregistrement...' : 'Enregistrer'}
            </button>
          </div>
        </div>
      )}

      {/* Expanded Details */}
      {expandedId === item.id && expandedDetail && (
        <div className="border-t bg-gray-50 p-4 space-y-4">
          {/* Actions */}
          <div className="flex gap-2 flex-wrap">
            <button
              onClick={() => startEditing(item)}
              className="btn-secondary text-sm flex items-center gap-1"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z" />
              </svg>
              Modifier
            </button>
            {item.tracking_status !== 'delivered' && (
              <button
                onClick={() => refreshMutation.mutate(item.id)}
                disabled={refreshMutation.isPending}
                className="btn-secondary text-sm"
              >
                {refreshMutation.isPending ? '...' : 'Actualiser le tracking'}
              </button>
            )}
            <button
              onClick={() => {
                if (confirm('Supprimer ce suivi ?')) {
                  deleteMutation.mutate(item.id)
                }
              }}
              className="text-red-600 hover:text-red-700 text-sm px-3 py-1 border border-red-200 rounded hover:bg-red-50"
            >
              Supprimer
            </button>
          </div>

          {/* Receipt PDF - Only for outgoing shipments */}
          {item.shipment_type === 'outgoing' && (
            <div className="bg-white p-4 rounded border">
              <h4 className="font-medium text-sm mb-3">Recu DHL</h4>
              {expandedDetail.receipt_pdf_path ? (
                <div className="flex items-center gap-3">
                  <button
                    onClick={() => setPdfModal({
                      isOpen: true,
                      url: `/api/tracking/${item.id}/receipt`,
                      title: `Recu DHL - ${item.awb_number}`
                    })}
                    className="flex items-center gap-2 text-blue-600 hover:text-blue-700"
                  >
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                    </svg>
                    Voir
                  </button>
                  <a
                    href={`/api/tracking/${item.id}/receipt?download=true`}
                    className="flex items-center gap-1 text-green-600 hover:text-green-700 text-sm"
                  >
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                    </svg>
                    Telecharger
                  </a>
                  <button
                    onClick={() => {
                      if (confirm('Supprimer le recu ?')) {
                        deleteReceiptMutation.mutate(item.id)
                      }
                    }}
                    disabled={deleteReceiptMutation.isPending}
                    className="text-red-500 hover:text-red-600 text-sm"
                  >
                    {deleteReceiptMutation.isPending ? '...' : 'Supprimer'}
                  </button>
                  <label className="text-gray-500 hover:text-gray-600 text-sm cursor-pointer">
                    Remplacer
                    <input
                      type="file"
                      accept=".pdf"
                      className="hidden"
                      onChange={(e) => handleReceiptUpload(item.id, e)}
                    />
                  </label>
                </div>
              ) : (
                <div className="flex items-center gap-3">
                  <label className={`btn-secondary text-sm cursor-pointer ${uploadingReceipt === item.id ? 'opacity-50' : ''}`}>
                    {uploadingReceipt === item.id ? 'Envoi en cours...' : 'Ajouter un recu PDF'}
                    <input
                      type="file"
                      accept=".pdf"
                      className="hidden"
                      disabled={uploadingReceipt === item.id}
                      onChange={(e) => handleReceiptUpload(item.id, e)}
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

          {/* Package Info */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            {expandedDetail.pieces && (
              <div className="bg-white p-3 rounded border">
                <p className="text-xs text-gray-500">Colis</p>
                <p className="font-medium">{expandedDetail.pieces}</p>
              </div>
            )}
            {(expandedDetail.weight_lbs || expandedDetail.weight_kg) && (
              <div className="bg-white p-3 rounded border">
                <p className="text-xs text-gray-500">Poids</p>
                <p className="font-medium">
                  {expandedDetail.weight_lbs ? `${expandedDetail.weight_lbs} lbs` : ''}
                  {expandedDetail.weight_lbs && expandedDetail.weight_kg ? ' / ' : ''}
                  {expandedDetail.weight_kg ? `${expandedDetail.weight_kg} kg` : ''}
                </p>
              </div>
            )}
            {expandedDetail.service_type && (
              <div className="bg-white p-3 rounded border">
                <p className="text-xs text-gray-500">Service</p>
                <p className="font-medium text-sm">{expandedDetail.service_type}</p>
              </div>
            )}
            {expandedDetail.actual_delivery && (
              <div className="bg-white p-3 rounded border bg-green-50">
                <p className="text-xs text-green-600">Livre le</p>
                <p className="font-medium text-green-700">{formatDateTime(expandedDetail.actual_delivery)}</p>
              </div>
            )}
          </div>

          {/* Linked Invoices */}
          {(expandedDetail.fddq_invoice || expandedDetail.fret_invoice) && (
            <div className="bg-white p-4 rounded border">
              <h4 className="font-medium text-sm mb-3">Factures associees</h4>
              <div className="space-y-2">
                {expandedDetail.fddq_invoice && (
                  <div className="flex items-center justify-between p-2 bg-purple-50 rounded">
                    <div>
                      <span className="text-xs text-purple-600 font-medium">DDQ</span>
                      <Link
                        to={`/fddq/${expandedDetail.fddq_invoice.id}`}
                        className="ml-2 font-mono text-sm text-purple-700 hover:underline"
                      >
                        {expandedDetail.fddq_invoice.invoice_number}
                      </Link>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{formatCurrency(expandedDetail.fddq_invoice.amount, 'EUR')}</span>
                      <span className={`badge badge-sm ${expandedDetail.fddq_invoice.status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                        {expandedDetail.fddq_invoice.status === 'paid' ? 'Paye' : 'A payer'}
                      </span>
                    </div>
                  </div>
                )}
                {expandedDetail.fret_invoice && (
                  <div className="flex items-center justify-between p-2 bg-orange-50 rounded">
                    <div>
                      <span className="text-xs text-orange-600 font-medium">FRET</span>
                      <Link
                        to={`/fret/${expandedDetail.fret_invoice.id}`}
                        className="ml-2 font-mono text-sm text-orange-700 hover:underline"
                      >
                        {expandedDetail.fret_invoice.invoice_number}
                      </Link>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{formatCurrency(expandedDetail.fret_invoice.amount, 'EUR')}</span>
                      <span className={`badge badge-sm ${expandedDetail.fret_invoice.status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                        {expandedDetail.fret_invoice.status === 'paid' ? 'Paye' : 'A payer'}
                      </span>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Delivery Date Change Log */}
          {expandedDetail.delivery_date_logs?.length > 1 && (
            <div className="bg-white p-4 rounded border border-amber-200 bg-amber-50/30">
              <h4 className="font-medium text-sm mb-3">
                Historique des dates de livraison estimees
                {expandedDetail.delivery_date_logs.length > 1 && (
                  <span className="ml-2 text-xs font-normal text-amber-700 bg-amber-100 px-2 py-0.5 rounded-full">
                    {expandedDetail.delivery_date_logs.length - 1} report{expandedDetail.delivery_date_logs.length > 2 ? 's' : ''}
                  </span>
                )}
              </h4>
              <div className="space-y-2">
                {expandedDetail.delivery_date_logs.map((log, idx) => {
                  const isDelay = log.previous_date && log.new_date > log.previous_date
                  const isFirst = idx === 0
                  return (
                    <div key={log.id} className={`flex items-center gap-3 text-sm p-2 rounded ${isFirst ? 'bg-white' : isDelay ? 'bg-red-50' : 'bg-green-50'}`}>
                      <span className="text-xs text-gray-400 w-28 shrink-0">
                        {formatDateTime(log.recorded_at)}
                      </span>
                      {isFirst ? (
                        <span className="text-gray-700">
                          Date initiale: <span className="font-medium">{formatDate(log.new_date)}</span>
                          <span className="text-xs text-gray-400 ml-1">({log.source === 'receipt_pdf' ? 'recu PDF' : log.source})</span>
                        </span>
                      ) : (
                        <span className={isDelay ? 'text-red-700' : 'text-green-700'}>
                          {formatDate(log.previous_date)} {' \u2192 '} <span className="font-medium">{formatDate(log.new_date)}</span>
                          {isDelay && ' (retard)'}
                          <span className="text-xs text-gray-400 ml-1">({log.source === 'dhl_api' ? 'DHL API' : log.source === 'ship24_api' ? 'Ship24' : log.source})</span>
                        </span>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
          )}

          {/* Tracking Events */}
          {expandedDetail.events?.length > 0 && (
            <div className="bg-white p-4 rounded border">
              <h4 className="font-medium text-sm mb-3">Historique du tracking ({expandedDetail.events.length} evenements)</h4>
              <div className="space-y-3 max-h-80 overflow-y-auto pr-2">
                {expandedDetail.events.map((event, idx) => (
                  <div key={event.id || idx} className="flex gap-3">
                    <div className="flex flex-col items-center">
                      <div className={`w-3 h-3 rounded-full ${idx === 0 ? 'bg-dhl-red' : 'bg-gray-300'}`}></div>
                      {idx < expandedDetail.events.length - 1 && (
                        <div className="w-0.5 flex-1 bg-gray-200 my-1"></div>
                      )}
                    </div>
                    <div className="flex-1 pb-3">
                      <div className="flex items-start justify-between">
                        <div>
                          <p className="font-medium text-sm">{event.status || event.description}</p>
                          {event.description && event.status !== event.description && (
                            <p className="text-xs text-gray-500">{event.description}</p>
                          )}
                          {event.location && (
                            <p className="text-xs text-gray-500 mt-1">
                              📍 {event.location}
                              {event.location_code && ` (${event.location_code})`}
                            </p>
                          )}
                        </div>
                        <span className="text-xs text-gray-400">
                          {formatDateTime(event.timestamp)}
                        </span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Meta info */}
          <div className="text-xs text-gray-400 flex items-center gap-4">
            {expandedDetail.last_tracking_check && (
              <span>Derniere verification: {formatDateTime(expandedDetail.last_tracking_check)}</span>
            )}
            {expandedDetail.created_at && (
              <span>Ajoute le: {formatDateTime(expandedDetail.created_at)}</span>
            )}
            {expandedDetail.tracking_error && (
              <span className="text-red-500">Erreur: {expandedDetail.tracking_error}</span>
            )}
          </div>
        </div>
      )}
    </div>
  )

  return (
    <div className="space-y-6 pb-8">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-start md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-black text-gray-900 tracking-tight">Suivi Colis</h1>
          <p className="text-sm text-gray-400 mt-1 flex items-center gap-1.5">
            {autoTrackingConfig?.enabled ? (
              <>
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
                Actualisation auto toutes les {autoTrackingConfig?.interval_minutes >= 60
                  ? `${autoTrackingConfig.interval_minutes / 60}h`
                  : `${autoTrackingConfig.interval_minutes} min`}
              </>
            ) : (
              <>
                <span className="w-2 h-2 rounded-full bg-gray-300"></span>
                Actualisation auto désactivée
              </>
            )}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => refreshAllMutation.mutate()}
            disabled={refreshAllMutation.isPending}
            className="inline-flex items-center gap-2 px-3 py-2 bg-white border-2 border-gray-200 rounded-xl text-sm font-medium text-gray-700 hover:border-gray-300 hover:bg-gray-50 transition-all disabled:opacity-50"
            title="Actualiser tous les trackings"
          >
            <svg className={`w-4 h-4 ${refreshAllMutation.isPending ? 'animate-spin' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
            Actualiser
          </button>
          <button
            onClick={() => matchMutation.mutate()}
            disabled={matchMutation.isPending}
            className="inline-flex items-center gap-2 px-3 py-2 bg-white border-2 border-gray-200 rounded-xl text-sm font-medium text-gray-700 hover:border-emerald-300 hover:bg-emerald-50 transition-all disabled:opacity-50"
            title="Associer avec les factures"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13.828 10.172a4 4 0 00-5.656 0l-4 4a4 4 0 105.656 5.656l1.102-1.101m-.758-4.899a4 4 0 005.656 0l4-4a4 4 0 00-5.656-5.656l-1.1 1.1" />
            </svg>
            {matchMutation.isPending ? 'Matching...' : 'Matcher'}
          </button>
          <button
            onClick={() => {
              if (confirm('Supprimer tous les colis livres depuis plus de 48h ?')) {
                cleanupMutation.mutate()
              }
            }}
            disabled={cleanupMutation.isPending}
            className="inline-flex items-center gap-2 px-3 py-2 bg-white border-2 border-gray-200 rounded-xl text-sm font-medium text-gray-700 hover:border-red-300 hover:bg-red-50 transition-all disabled:opacity-50"
            title="Nettoyer les colis livres (+48h)"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
            </svg>
            {cleanupMutation.isPending ? 'Nettoyage...' : 'Nettoyer'}
          </button>
          <button
            onClick={() => {
              setShowImportForm(!showImportForm)
              setShowAddForm(false)
            }}
            className="inline-flex items-center gap-2 px-3 py-2 bg-white border-2 border-gray-200 rounded-xl text-sm font-medium text-gray-700 hover:border-blue-300 hover:bg-blue-50 transition-all"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            </svg>
            Importer
          </button>
          <button
            onClick={() => {
              setShowAddForm(!showAddForm)
              setShowImportForm(false)
            }}
            className="inline-flex items-center gap-2 px-4 py-2 bg-dhl-red text-white rounded-xl text-sm font-semibold hover:bg-red-700 transition-all active:scale-[0.98]"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
            Ajouter AWB
          </button>
          <PushNotificationManager compact />
        </div>
      </div>

      {/* Stats Cards - Modern Dashboard Style */}
      {stats && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
          <div className="bg-white rounded-2xl border-2 border-gray-100 p-5 hover:border-gray-300 transition-all">
            <div className="flex items-start justify-between">
              <div>
                <span className="text-xs font-bold text-gray-500 uppercase tracking-wider">Total</span>
                <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">{stats.total}</p>
                <p className="text-sm text-gray-400 mt-1">Colis suivis</p>
              </div>
              <div className="w-10 h-10 rounded-xl bg-gray-100 flex items-center justify-center">
                <svg className="w-5 h-5 text-gray-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4" />
                </svg>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-2xl border-2 border-blue-100 p-5 hover:border-blue-300 transition-all">
            <div className="flex items-start justify-between">
              <div>
                <span className="text-xs font-bold text-blue-600 uppercase tracking-wider">En transit</span>
                <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">{stats.by_status?.in_transit || 0}</p>
                {(stats.by_status?.out_for_delivery || 0) > 0 && (
                  <span className="inline-flex items-center px-2 py-0.5 mt-2 rounded-full text-xs font-semibold bg-yellow-100 text-yellow-700">
                    {stats.by_status.out_for_delivery} en livraison
                  </span>
                )}
              </div>
              <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center">
                <svg className="w-5 h-5 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" />
                </svg>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-2xl border-2 border-emerald-100 p-5 hover:border-emerald-300 transition-all">
            <div className="flex items-start justify-between">
              <div>
                <span className="text-xs font-bold text-emerald-600 uppercase tracking-wider">Livres</span>
                <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">{stats.by_status?.delivered || 0}</p>
              </div>
              <div className="w-10 h-10 rounded-xl bg-emerald-50 flex items-center justify-center">
                <svg className="w-5 h-5 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-2xl border-2 border-purple-100 p-5 hover:border-purple-300 transition-all">
            <div className="flex items-start justify-between">
              <div>
                <span className="text-xs font-bold text-purple-600 uppercase tracking-wider">Avec DDQ</span>
                <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">{stats.invoice_matches?.with_fddq || 0}</p>
              </div>
              <div className="w-10 h-10 rounded-xl bg-purple-50 flex items-center justify-center">
                <svg className="w-5 h-5 text-purple-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" />
                </svg>
              </div>
            </div>
          </div>

          <div className="bg-white rounded-2xl border-2 border-amber-100 p-5 hover:border-amber-300 transition-all">
            <div className="flex items-start justify-between">
              <div>
                <span className="text-xs font-bold text-amber-600 uppercase tracking-wider">Avec FRET</span>
                <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">{stats.invoice_matches?.with_fret || 0}</p>
              </div>
              <div className="w-10 h-10 rounded-xl bg-amber-50 flex items-center justify-center">
                <svg className="w-5 h-5 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                </svg>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Auto-Tracking Refresh Config */}
      <div className="bg-white rounded-2xl border-2 border-gray-100 p-4">
        <div className="flex items-center justify-between flex-wrap gap-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center">
              <svg className="w-5 h-5 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
              </svg>
            </div>
            <div>
              <span className="text-sm font-semibold text-gray-700">Actualisation auto DHL</span>
              <p className="text-xs text-gray-500">Rafraichir automatiquement le statut depuis DHL</p>
            </div>
          </div>

          <div className="flex items-center gap-4">
            <button
              onClick={() => updateTrackingConfig(!autoTrackingConfig?.enabled, autoTrackingConfig?.interval_minutes || 20)}
              className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                autoTrackingConfig?.enabled ? 'bg-blue-600' : 'bg-gray-200'
              }`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                  autoTrackingConfig?.enabled ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>

            <select
              value={autoTrackingConfig?.interval_minutes || 20}
              onChange={(e) => updateTrackingConfig(autoTrackingConfig?.enabled, parseInt(e.target.value))}
              className="border border-gray-200 rounded-lg px-3 py-1.5 text-sm font-medium bg-gray-50 focus:outline-none focus:ring-2 focus:ring-blue-500/20"
            >
              <option value={10}>10 min</option>
              <option value={15}>15 min</option>
              <option value={20}>20 min</option>
              <option value={30}>30 min</option>
              <option value={45}>45 min</option>
              <option value={60}>1 heure</option>
              <option value={120}>2 heures</option>
              <option value={240}>4 heures</option>
            </select>

            {/* Apply optimal interval button */}
            {apiUsage && apiUsage.optimal_interval_minutes !== autoTrackingConfig?.interval_minutes && (
              <button
                onClick={() => {
                  updateTrackingConfig(autoTrackingConfig?.enabled ?? true, apiUsage.optimal_interval_minutes)
                }}
                className="px-3 py-1.5 text-xs font-medium bg-emerald-50 text-emerald-700 rounded-lg border border-emerald-200 hover:bg-emerald-100 transition-colors"
                title={`Intervalle optimal: ${apiUsage.optimal_interval_minutes} min`}
              >
                Auto: {apiUsage.optimal_interval_minutes} min
              </button>
            )}
          </div>
        </div>

        {/* API Usage Stats */}
        {apiUsage && (
          <div className="mt-4 pt-4 border-t border-gray-100">
            <div className="flex items-center justify-between flex-wrap gap-3">
              <div className="flex items-center gap-4">
                {/* Remaining calls counter */}
                <div className="flex items-center gap-2">
                  <div className={`w-2 h-2 rounded-full ${
                    apiUsage.remaining > 150 ? 'bg-emerald-400' :
                    apiUsage.remaining > 50 ? 'bg-amber-400' : 'bg-red-400'
                  }`}></div>
                  <span className="text-sm text-gray-600">
                    <span className={`font-bold ${
                      apiUsage.remaining > 150 ? 'text-emerald-600' :
                      apiUsage.remaining > 50 ? 'text-amber-600' : 'text-red-600'
                    }`}>{apiUsage.remaining}</span>
                    <span className="text-gray-400">/{apiUsage.max_daily}</span> appels restants
                  </span>
                </div>

                {/* Active shipments */}
                <div className="text-sm text-gray-500">
                  {apiUsage.active_shipments} colis actif{apiUsage.active_shipments > 1 ? 's' : ''}
                </div>

                {/* Today's usage */}
                <div className="text-xs text-gray-400">
                  ({apiUsage.today_calls} appels aujourd'hui)
                </div>
              </div>

              {/* Force refresh button */}
              <button
                onClick={() => {
                  if (apiUsage.remaining <= 10) {
                    if (!confirm(`Attention: il ne reste que ${apiUsage.remaining} appels API. Continuer ?`)) {
                      return
                    }
                  }
                  refreshAllMutation.mutate()
                  setTimeout(() => refetchApiUsage(), 2000)
                }}
                disabled={refreshAllMutation.isPending || apiUsage.remaining === 0}
                className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg text-sm font-medium transition-all ${
                  apiUsage.remaining === 0
                    ? 'bg-gray-100 text-gray-400 cursor-not-allowed'
                    : apiUsage.remaining <= 10
                    ? 'bg-red-50 text-red-700 border border-red-200 hover:bg-red-100'
                    : 'bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100'
                }`}
              >
                <svg className={`w-4 h-4 ${refreshAllMutation.isPending ? 'animate-spin' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
                {refreshAllMutation.isPending ? 'Actualisation...' : 'Forcer actualisation'}
              </button>
            </div>
          </div>
        )}

        {autoTrackingConfig?.last_refresh && (
          <div className="text-xs text-gray-500 mt-3">
            Dernier refresh: {new Date(autoTrackingConfig.last_refresh).toLocaleString('fr-FR')}
            {autoTrackingConfig?.next_refresh && autoTrackingConfig?.enabled && (
              <span className="ml-2 text-blue-600 font-medium">
                • Prochain: {new Date(autoTrackingConfig.next_refresh).toLocaleString('fr-FR')}
              </span>
            )}
          </div>
        )}
      </div>

      {/* Add Form */}
      {showAddForm && (
        <div className="card bg-yellow-50 border-yellow-200">
          <div className="card-body">
            <h3 className="font-semibold mb-4">Ajouter un colis a suivre</h3>
            <form onSubmit={handleCreateSubmit} className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium mb-1">Numero AWB *</label>
                  <input
                    type="text"
                    value={newTracking.awb_number}
                    onChange={(e) => setNewTracking({ ...newTracking, awb_number: e.target.value })}
                    placeholder="1234567890"
                    className="input w-full"
                    pattern="[0-9]{10}"
                    maxLength={10}
                    required
                  />
                  <p className="text-xs text-gray-500 mt-1">10 chiffres</p>
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Type *</label>
                  <select
                    value={newTracking.shipment_type}
                    onChange={(e) => setNewTracking({ ...newTracking, shipment_type: e.target.value })}
                    className="input w-full"
                  >
                    <option value="incoming">Reception (fournisseur → moi)</option>
                    <option value="outgoing">Envoi (moi → client)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Description</label>
                  <input
                    type="text"
                    value={newTracking.label}
                    onChange={(e) => setNewTracking({ ...newTracking, label: e.target.value })}
                    placeholder="Ex: Commande Apple, Pieces iPhone..."
                    className="input w-full"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">
                    {newTracking.shipment_type === 'incoming' ? 'Fournisseur' : 'Client'}
                  </label>
                  <input
                    type="text"
                    value={newTracking.counterpart_name}
                    onChange={(e) => setNewTracking({ ...newTracking, counterpart_name: e.target.value })}
                    placeholder={newTracking.shipment_type === 'incoming' ? 'Nom du fournisseur' : 'Nom du client'}
                    className="input w-full"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">Quote (USD)</label>
                  <input
                    type="number"
                    step="0.01"
                    value={newTracking.quote_amount_usd}
                    onChange={(e) => setNewTracking({ ...newTracking, quote_amount_usd: e.target.value })}
                    placeholder="Prix de la quote"
                    className="input w-full"
                  />
                </div>
              </div>
              <div className="flex gap-2 justify-end">
                <button type="button" onClick={() => setShowAddForm(false)} className="btn-secondary">
                  Annuler
                </button>
                <button type="submit" className="btn-primary" disabled={createMutation.isLoading}>
                  {createMutation.isLoading ? 'Ajout...' : 'Ajouter et tracker'}
                </button>
              </div>
              {createMutation.isError && (
                <p className="text-red-600 text-sm">{createMutation.error.message}</p>
              )}
            </form>
          </div>
        </div>
      )}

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

      {/* Filters */}
      <div className="card">
        <div className="card-body">
          <div className="flex flex-col md:flex-row gap-3">
            <form onSubmit={handleSearch} className="flex gap-2 flex-1">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="AWB, description, fournisseur/client..."
                className="input flex-1"
              />
              <button type="submit" className="btn-secondary">
                Rechercher
              </button>
            </form>
            <select
              value={shipmentType}
              onChange={(e) => handleFilterChange('type', e.target.value)}
              className="input md:w-36"
            >
              <option value="">Tous types</option>
              <option value="incoming">Receptions</option>
              <option value="outgoing">Envois</option>
            </select>
            <select
              value={status}
              onChange={(e) => handleFilterChange('status', e.target.value)}
              className="input md:w-36"
            >
              <option value="">Tous statuts</option>
              <option value="pending">En attente</option>
              <option value="in_transit">En transit</option>
              <option value="out_for_delivery">En livraison</option>
              <option value="delivered">Livres</option>
              <option value="exception">Problemes</option>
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

      {/* List */}
      {!isLoading && (
        <div className="space-y-6">
          {data?.items?.length === 0 && (
            <div className="empty-state">
              <div className="empty-state-icon">📍</div>
              <p>Aucun colis suivi</p>
              <p className="text-sm text-gray-400 mt-1">
                Ajoutez un AWB pour commencer le suivi
              </p>
            </div>
          )}

          {/* Active shipments section */}
          {data?.items?.filter(item => item.tracking_status !== 'delivered').length > 0 && (
            <div className="space-y-2">
              <h2 className="text-lg font-semibold text-gray-800 flex items-center gap-2">
                <span className="w-2 h-2 rounded-full bg-blue-500 animate-pulse"></span>
                En cours ({data?.items?.filter(item => item.tracking_status !== 'delivered').length})
              </h2>
              {data?.items?.filter(item => item.tracking_status !== 'delivered').map(renderShipmentCard)}
            </div>
          )}

          {/* Delivered shipments section */}
          {data?.items?.filter(item => item.tracking_status === 'delivered').length > 0 && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-semibold text-gray-500 flex items-center gap-2">
                  <span className="w-2 h-2 rounded-full bg-green-500"></span>
                  Livres ({data?.items?.filter(item => item.tracking_status === 'delivered').length})
                </h2>
                <p className="text-xs text-gray-400">
                  Les colis livres depuis +48h seront automatiquement nettoyes
                </p>
              </div>
              {data?.items?.filter(item => item.tracking_status === 'delivered').map(renderShipmentCard)}
            </div>
          )}
        </div>
      )}

      {/* Total count */}
      {!isLoading && data && (
        <div className="text-center text-sm text-gray-500">
          {data.total} colis suivi{data.total > 1 ? 's' : ''}
        </div>
      )}

      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />
    </div>
  )
}

export default Tracking
