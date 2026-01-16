import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchFddqInvoices, getFddqPdfUrl } from '../api'
import PdfViewerModal from './PdfViewerModal'

function FddqList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [showFilters, setShowFilters] = useState(false)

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

      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold">Factures FDDQ</h2>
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
              className="input md:w-36"
            >
              <option value="">Toutes</option>
              <option value="true">Matchees</option>
              <option value="false">Orphelines</option>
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
                  <span className="font-medium text-dhl-red">{invoice.invoice_number}</span>
                  {invoice.awb_number && (
                    <Link
                      to={`/search?awb=${invoice.awb_number}`}
                      className="block text-xs font-mono text-gray-600 hover:underline"
                    >
                      AWB: {invoice.awb_number}
                    </Link>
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
                  ) : (
                    <span className="ml-2 text-orange-500">Orpheline</span>
                  )}
                </div>
                <div className="flex items-center gap-3">
                  <span className="font-bold">{formatCurrency(invoice.amount)}</span>
                  {invoice.payment_link && invoice.status !== 'paid' && (
                    <a
                      href={invoice.payment_link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="btn-pay text-xs"
                    >
                      Payer
                    </a>
                  )}
                  <button
                    onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                    className="text-dhl-red text-sm"
                  >
                    PDF
                  </button>
                </div>
              </div>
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
                  <th>Actions</th>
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
                      <div className="flex items-center gap-2">
                        {invoice.payment_link && invoice.status !== 'paid' && (
                          <a
                            href={invoice.payment_link}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn-pay"
                          >
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 10h18M7 15h1m4 0h1m-7 4h12a3 3 0 003-3V8a3 3 0 00-3-3H6a3 3 0 00-3 3v8a3 3 0 003 3z" />
                            </svg>
                            Payer
                          </a>
                        )}
                        <button
                          onClick={() => openPdf(getFddqPdfUrl(invoice.id), invoice.invoice_number + '.pdf')}
                          className="text-dhl-red hover:underline text-sm"
                        >
                          PDF
                        </button>
                      </div>
                    </td>
                  </tr>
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
