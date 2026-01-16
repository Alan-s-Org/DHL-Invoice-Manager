import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchFddqInvoices, getFddqPdfUrl } from '../api'
import PdfViewerModal from './PdfViewerModal'

function FddqList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })

  const matched = searchParams.get('matched')
  const status = searchParams.get('status') || ''

  const { data, isLoading } = useQuery({
    queryKey: ['fddq-invoices', matched, status, search],
    queryFn: () =>
      fetchFddqInvoices({
        matched: matched === 'true' ? true : matched === 'false' ? false : undefined,
        status: status || undefined,
        search: search || undefined,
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

  return (
    <div className="space-y-4">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      <h2 className="text-xl font-semibold">Factures FDDQ (Droit de Quai)</h2>

      {/* Filters */}
      <div className="card">
        <div className="card-body">
          <div className="flex flex-wrap gap-4">
            {/* Search */}
            <form onSubmit={handleSearch} className="flex gap-2">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Numero ou AWB..."
                className="px-3 py-2 border rounded-lg text-sm w-48"
              />
              <button
                type="submit"
                className="px-3 py-2 bg-gray-100 rounded-lg text-sm hover:bg-gray-200"
              >
                Rechercher
              </button>
            </form>

            {/* Matched filter */}
            <select
              value={matched || ''}
              onChange={(e) => handleFilterChange('matched', e.target.value)}
              className="px-3 py-2 border rounded-lg text-sm"
            >
              <option value="">Toutes</option>
              <option value="true">Matchees</option>
              <option value="false">Orphelines</option>
            </select>

            {/* Status filter */}
            <select
              value={status}
              onChange={(e) => handleFilterChange('status', e.target.value)}
              className="px-3 py-2 border rounded-lg text-sm"
            >
              <option value="">Tous les statuts</option>
              <option value="paid">Paye</option>
              <option value="unpaid">Non paye</option>
            </select>
          </div>
        </div>
      </div>

      {/* Table */}
      <div className="card">
        <div className="table-container">
          {isLoading ? (
            <div className="p-8 text-center text-gray-500">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red mx-auto"></div>
              <p className="mt-2">Chargement...</p>
            </div>
          ) : (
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
                  <th>PDF</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {data?.invoices?.length === 0 && (
                  <tr>
                    <td colSpan="9" className="text-center text-gray-500 py-8">
                      Aucune facture trouvee
                    </td>
                  </tr>
                )}
                {data?.invoices?.map((invoice) => (
                  <tr key={invoice.id}>
                    <td className="font-medium">{invoice.invoice_number}</td>
                    <td>
                      {invoice.awb_number ? (
                        <Link
                          to={`/search?awb=${invoice.awb_number}`}
                          className="font-mono text-dhl-red hover:underline"
                        >
                          {invoice.awb_number}
                        </Link>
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
                            <Link
                              key={fret}
                              to={`/fret?search=${fret}`}
                              className="text-dhl-red hover:underline text-sm"
                            >
                              {fret}
                            </Link>
                          ))}
                        </div>
                      ) : (
                        <span className="text-orange-500 text-sm">Orpheline</span>
                      )}
                    </td>
                    <td>
                      <button
                        onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                        className="text-dhl-red hover:underline text-sm"
                      >
                        PDF
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Pagination info */}
        {data && (
          <div className="px-4 py-3 border-t text-sm text-gray-500">
            Affichage de {data.invoices?.length || 0} sur {data.total} factures
          </div>
        )}
      </div>
    </div>
  )
}

export default FddqList
