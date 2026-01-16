import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchShipmentsV2, getFretPdfUrl, getFddqPdfUrl } from '../api'
import PdfViewerModal from './PdfViewerModal'

function ShipmentList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [showFilters, setShowFilters] = useState(false)
  const [expandedId, setExpandedId] = useState(null)

  const status = searchParams.get('status') || ''

  const { data, isLoading } = useQuery({
    queryKey: ['shipments-v2', status, searchParams.get('search')],
    queryFn: () =>
      fetchShipmentsV2({
        status: status || undefined,
        search: searchParams.get('search') || undefined,
      }),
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

  const activeFiltersCount = [status].filter(Boolean).length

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
        <h2 className="text-lg md:text-xl font-semibold">Expeditions (AWB)</h2>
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
                placeholder="AWB, expediteur..."
                className="input flex-1"
              />
              <button type="submit" className="btn-secondary">
                OK
              </button>
            </form>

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
            <div key={shipment.id} className="card">
              {/* Header - AWB / Shipper / Route */}
              <div
                className="p-4 cursor-pointer hover:bg-gray-50"
                onClick={() => toggleExpand(shipment.id)}
              >
                <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
                  <div className="flex items-center gap-3">
                    <span className="font-mono font-bold text-dhl-red">
                      {shipment.awb_number}
                    </span>
                    <span className="text-sm text-gray-600">
                      {shipment.shipper_name || 'Expediteur inconnu'}
                    </span>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className="text-sm font-medium">
                      {shipment.origin || '?'} → {shipment.destination || '?'}
                    </span>
                    {shipment.shipment_date && (
                      <span className="text-xs text-gray-500">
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

                {/* Summary row */}
                <div className="flex flex-wrap gap-4 mt-2 text-sm">
                  {/* FRET */}
                  <div className="flex items-center gap-2">
                    <span className={`badge ${shipment.fret_status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                      FRET
                    </span>
                    <span className="font-medium">
                      {formatCurrency(shipment.total_fret_eur)}
                    </span>
                  </div>

                  {/* FDDQ */}
                  <div className="flex items-center gap-2">
                    <span className={`badge ${shipment.fddq_status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                      FDDQ
                    </span>
                    <span className="font-medium">
                      {formatCurrency(shipment.total_fddq_eur)}
                    </span>
                  </div>

                  {/* Total */}
                  <div className="flex items-center gap-2 ml-auto">
                    <span className="text-gray-500">Total:</span>
                    <span className="font-bold text-lg">
                      {formatCurrency(shipment.total_cost_eur)}
                    </span>
                  </div>
                </div>
              </div>

              {/* Expanded details */}
              {expandedId === shipment.id && (
                <div className="border-t bg-gray-50 p-4 space-y-4">
                  {/* Shipment details */}
                  {(shipment.pieces || shipment.weight_kg || shipment.service_type) && (
                    <div className="flex flex-wrap gap-4 text-sm text-gray-600">
                      {shipment.pieces && (
                        <span>{shipment.pieces} piece(s)</span>
                      )}
                      {shipment.weight_kg && (
                        <span>{shipment.weight_kg} kg</span>
                      )}
                      {shipment.service_type && (
                        <span className="text-blue-600">{shipment.service_type}</span>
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
                            className="flex items-center justify-between bg-white p-3 rounded border"
                          >
                            <div className="flex items-center gap-3">
                              <span className="font-mono text-sm">{cost.invoice_number}</span>
                              <span className={`badge badge-sm ${cost.status === 'paid' ? 'badge-paid' : 'badge-unpaid'}`}>
                                {cost.status === 'paid' ? 'Paye' : 'Non paye'}
                              </span>
                              {cost.invoice_date && (
                                <span className="text-xs text-gray-500">
                                  {formatDate(cost.invoice_date)}
                                </span>
                              )}
                            </div>
                            <div className="flex items-center gap-3">
                              <div className="text-right">
                                <span className="font-medium">
                                  {formatCurrency(cost.amount_eur)}
                                </span>
                                {cost.currency === 'USD' && (
                                  <span className="text-xs text-gray-400 ml-1">
                                    ({formatCurrency(cost.amount, 'USD')})
                                  </span>
                                )}
                              </div>
                              {cost.fret_invoice_id && (
                                <button
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    openPdf(getFretPdfUrl(cost.fret_invoice_id), cost.invoice_number + '.pdf')
                                  }}
                                  className="text-dhl-red hover:underline text-sm"
                                >
                                  PDF
                                </button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* FDDQ Costs */}
                  {shipment.fddq_costs?.length > 0 && (
                    <div>
                      <h4 className="font-medium text-sm mb-2">Factures FDDQ (Droit de Quai)</h4>
                      <div className="space-y-2">
                        {shipment.fddq_costs.map((cost, idx) => (
                          <div
                            key={idx}
                            className="flex items-center justify-between bg-white p-3 rounded border"
                          >
                            <div className="flex items-center gap-3">
                              <span className="font-mono text-sm">{cost.invoice_number}</span>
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
                        ))}
                      </div>
                    </div>
                  )}

                  {/* No costs */}
                  {(!shipment.fret_costs?.length && !shipment.fddq_costs?.length) && (
                    <p className="text-gray-500 text-sm">Aucune facture associee</p>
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
