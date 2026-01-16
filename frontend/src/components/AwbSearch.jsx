import { useState, useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useSearchParams, Link } from 'react-router-dom'
import { searchAwb, getFretPdfUrl, getFddqPdfUrl } from '../api'

function AwbSearch() {
  const [searchParams] = useSearchParams()
  const initialAwb = searchParams.get('awb') || ''
  const [awbInput, setAwbInput] = useState(initialAwb)
  const [searchAwbNumber, setSearchAwbNumber] = useState(initialAwb)

  useEffect(() => {
    const awb = searchParams.get('awb')
    if (awb) {
      setAwbInput(awb)
      setSearchAwbNumber(awb)
    }
  }, [searchParams])

  const { data, isLoading, error } = useQuery({
    queryKey: ['awb-search', searchAwbNumber],
    queryFn: () => searchAwb(searchAwbNumber),
    enabled: searchAwbNumber.length === 10,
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

  const handleSearch = (e) => {
    e.preventDefault()
    if (awbInput.length === 10) {
      setSearchAwbNumber(awbInput)
    }
  }

  return (
    <div className="space-y-6">
      <h2 className="text-xl font-semibold">Recherche AWB</h2>

      {/* Search form */}
      <div className="card">
        <div className="card-body">
          <form onSubmit={handleSearch} className="flex gap-4 items-end">
            <div className="flex-1 max-w-md">
              <label className="block text-sm font-medium text-gray-700 mb-1">
                Numero AWB (10 chiffres)
              </label>
              <input
                type="text"
                value={awbInput}
                onChange={(e) => setAwbInput(e.target.value.replace(/\D/g, '').slice(0, 10))}
                placeholder="Ex: 2566927860"
                className="w-full px-4 py-2 border rounded-lg font-mono text-lg"
                maxLength={10}
              />
            </div>
            <button
              type="submit"
              disabled={awbInput.length !== 10}
              className={`px-6 py-2 rounded-lg font-medium ${
                awbInput.length === 10
                  ? 'bg-dhl-red text-white hover:bg-red-700'
                  : 'bg-gray-200 text-gray-400 cursor-not-allowed'
              }`}
            >
              Rechercher
            </button>
          </form>
          {awbInput.length > 0 && awbInput.length < 10 && (
            <p className="text-sm text-gray-500 mt-2">
              {10 - awbInput.length} chiffres restants
            </p>
          )}
        </div>
      </div>

      {/* Loading */}
      {isLoading && (
        <div className="card p-8 text-center">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red mx-auto"></div>
          <p className="mt-2 text-gray-500">Recherche en cours...</p>
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="card p-8 text-center text-red-600">
          Erreur: {error.message}
        </div>
      )}

      {/* Results */}
      {data && (
        <div className="space-y-6">
          {/* AWB Header */}
          <div className="card">
            <div className="card-body">
              <div className="flex items-center gap-4">
                <span className="text-3xl font-mono font-bold">{data.awb_number}</span>
                <div className="flex gap-2">
                  {data.fret_invoices.length > 0 && (
                    <span className="badge bg-blue-100 text-blue-700">
                      {data.fret_invoices.length} FRET
                    </span>
                  )}
                  {data.fddq_invoices.length > 0 && (
                    <span className="badge bg-yellow-100 text-yellow-700">
                      {data.fddq_invoices.length} FDDQ
                    </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Shipment Details */}
          {data.shipment_details.length > 0 && (
            <div className="card">
              <div className="card-header">Details expedition</div>
              <div className="divide-y">
                {data.shipment_details.map((detail, idx) => (
                  <div key={idx} className="p-4">
                    {/* Header with route */}
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                      <div className="flex items-center gap-3">
                        <span className="font-mono text-lg">
                          <span className="font-bold">{detail.origin}</span>
                          <span className="mx-2 text-gray-400">→</span>
                          <span className="font-bold">{detail.destination}</span>
                        </span>
                        {detail.service_type && (
                          <span className="badge bg-blue-100 text-blue-700 text-xs">
                            {detail.service_type}
                          </span>
                        )}
                        {detail.document?.type && (
                          <span className={`badge text-xs ${detail.document.type === 'OB' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'}`}>
                            {detail.document.type}
                          </span>
                        )}
                      </div>
                      <div className="text-sm text-gray-500">
                        {formatDate(detail.date)}
                      </div>
                    </div>

                    {/* Details grid */}
                    <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3 text-sm mb-3">
                      <div>
                        <span className="text-gray-500 text-xs block">Pieces</span>
                        <span className="font-medium">{detail.pieces || '-'}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 text-xs block">Poids</span>
                        <span className="font-medium">{detail.weight ? `${detail.weight} kg` : '-'}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 text-xs block">Poids taxable</span>
                        <span className="font-medium">{detail.chargeable_weight ? `${detail.chargeable_weight} kg` : '-'}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 text-xs block">Service</span>
                        <span className="font-medium">{detail.product_code || '-'}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 text-xs block">Frais</span>
                        <span className="font-medium">{detail.freight_charges ? formatCurrency(detail.freight_charges, detail.currency || 'USD') : '-'}</span>
                      </div>
                      <div>
                        <span className="text-gray-500 text-xs block">Total</span>
                        <span className="font-bold text-green-700">{detail.total_amount ? formatCurrency(detail.total_amount, detail.currency || 'USD') : '-'}</span>
                      </div>
                    </div>

                    {/* Shipper / Consignee */}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div className="bg-gray-50 rounded-lg p-3">
                        <span className="text-xs text-gray-500 font-medium block mb-1">EXPEDITEUR</span>
                        {detail.shipper?.name ? (
                          <>
                            <p className="font-medium text-sm">{detail.shipper.name}</p>
                            {detail.shipper.address && (
                              <p className="text-xs text-gray-600 mt-0.5">{detail.shipper.address}</p>
                            )}
                            {detail.shipper.country && (
                              <p className="text-xs text-gray-500 mt-0.5">{detail.shipper.city} {detail.shipper.country}</p>
                            )}
                          </>
                        ) : (
                          <p className="text-gray-400 text-sm">Non disponible</p>
                        )}
                      </div>
                      <div className="bg-gray-50 rounded-lg p-3">
                        <span className="text-xs text-gray-500 font-medium block mb-1">DESTINATAIRE</span>
                        {detail.consignee?.name ? (
                          <>
                            <p className="font-medium text-sm">{detail.consignee.name}</p>
                            {detail.consignee.address && (
                              <p className="text-xs text-gray-600 mt-0.5">{detail.consignee.address}</p>
                            )}
                            {detail.consignee.country && (
                              <p className="text-xs text-gray-500 mt-0.5">{detail.consignee.city} {detail.consignee.country}</p>
                            )}
                          </>
                        ) : (
                          <p className="text-gray-400 text-sm">Non disponible</p>
                        )}
                      </div>
                    </div>

                    {/* Description / Reference */}
                    {(detail.description || detail.reference) && (
                      <div className="mt-2 text-xs">
                        {detail.description && (
                          <p className="text-gray-600"><span className="text-gray-500">Description:</span> {detail.description}</p>
                        )}
                        {detail.reference && (
                          <p className="text-gray-600"><span className="text-gray-500">Reference:</span> {detail.reference}</p>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* FRET Invoices */}
          <div className="card">
            <div className="card-header">
              Factures FRET ({data.fret_invoices.length})
            </div>
            {data.fret_invoices.length === 0 ? (
              <div className="card-body text-gray-500 text-center">
                Aucune facture FRET trouvee pour cet AWB
              </div>
            ) : (
              <div className="table-container">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Numero</th>
                      <th>Date</th>
                      <th>Montant</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    {data.fret_invoices.map((inv) => (
                      <tr key={inv.id}>
                        <td>
                          <Link
                            to={`/fret/${inv.id}`}
                            className="text-dhl-red hover:underline font-medium"
                          >
                            {inv.invoice_number}
                          </Link>
                        </td>
                        <td className="text-gray-600">{formatDate(inv.invoice_date)}</td>
                        <td>{formatCurrency(inv.amount)}</td>
                        <td>
                          <a
                            href={getFretPdfUrl(inv.id)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-dhl-red hover:underline text-sm"
                          >
                            PDF
                          </a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {/* FDDQ Invoices */}
          <div className="card">
            <div className="card-header">
              Factures FDDQ ({data.fddq_invoices.length})
            </div>
            {data.fddq_invoices.length === 0 ? (
              <div className="card-body text-gray-500 text-center">
                Aucune facture FDDQ trouvee pour cet AWB
              </div>
            ) : (
              <div className="table-container">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Numero</th>
                      <th>Date</th>
                      <th>Montant</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    {data.fddq_invoices.map((inv) => (
                      <tr key={inv.id}>
                        <td className="font-medium">{inv.invoice_number}</td>
                        <td className="text-gray-600">{formatDate(inv.invoice_date)}</td>
                        <td>{formatCurrency(inv.amount)}</td>
                        <td>
                          <a
                            href={getFddqPdfUrl(inv.id)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-dhl-red hover:underline text-sm"
                          >
                            PDF
                          </a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* No results message */}
      {searchAwbNumber.length === 10 && data &&
       data.fret_invoices.length === 0 &&
       data.fddq_invoices.length === 0 && (
        <div className="card p-8 text-center text-gray-500">
          Aucun resultat trouve pour l'AWB {searchAwbNumber}
        </div>
      )}
    </div>
  )
}

export default AwbSearch
