import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchFretInvoices } from '../api'

function InvoiceList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [showFilters, setShowFilters] = useState(false)

  const status = searchParams.get('status') || ''
  const fromDate = searchParams.get('from') || ''
  const toDate = searchParams.get('to') || ''

  const { data, isLoading } = useQuery({
    queryKey: ['fret-invoices', status, fromDate, toDate, search],
    queryFn: () =>
      fetchFretInvoices({
        status: status || undefined,
        from: fromDate || undefined,
        to: toDate || undefined,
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

  const activeFiltersCount = [status, fromDate, toDate].filter(Boolean).length

  return (
    <div className="space-y-3 md:space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold">Factures FRET</h2>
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
                placeholder="Rechercher..."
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
              <option value="paid">Paye</option>
              <option value="unpaid">Non paye</option>
            </select>

            {/* Date filters */}
            <div className="flex gap-2">
              <input
                type="date"
                value={fromDate}
                onChange={(e) => handleFilterChange('from', e.target.value)}
                className="input flex-1"
              />
              <input
                type="date"
                value={toDate}
                onChange={(e) => handleFilterChange('to', e.target.value)}
                className="input flex-1"
              />
            </div>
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
            <Link
              key={invoice.id}
              to={`/fret/${invoice.id}`}
              className="card block p-3 hover:shadow-md transition-shadow"
            >
              <div className="flex justify-between items-start mb-2">
                <div>
                  <span className="font-medium text-dhl-red">{invoice.invoice_number}</span>
                  <p className="text-xs text-gray-500">{invoice.sequence_number || '-'}</p>
                </div>
                <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                  {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                </span>
              </div>
              <div className="flex justify-between items-end">
                <div className="text-xs text-gray-500">
                  <span>{formatDate(invoice.invoice_date)}</span>
                  {invoice.matched_fddq_count > 0 && (
                    <span className="ml-2 text-green-600">{invoice.matched_fddq_count} DDQ</span>
                  )}
                </div>
                <span className="font-bold">{formatCurrency(invoice.amount)}</span>
              </div>
            </Link>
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
                  <th>Sequence</th>
                  <th>Date</th>
                  <th>Echeance</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>DDQ</th>
                  <th>Total DDQ</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {data?.invoices?.length === 0 && (
                  <tr>
                    <td colSpan="8" className="text-center text-gray-500 py-8">
                      Aucune facture trouvee
                    </td>
                  </tr>
                )}
                {data?.invoices?.map((invoice) => (
                  <tr key={invoice.id}>
                    <td>
                      <Link
                        to={`/fret/${invoice.id}`}
                        className="text-dhl-red hover:underline font-medium"
                      >
                        {invoice.invoice_number}
                      </Link>
                    </td>
                    <td className="text-gray-600 text-xs">
                      {invoice.sequence_number || '-'}
                    </td>
                    <td className="text-gray-600">{formatDate(invoice.invoice_date)}</td>
                    <td className="text-gray-600">{formatDate(invoice.due_date)}</td>
                    <td className="font-medium">{formatCurrency(invoice.amount)}</td>
                    <td>
                      <span
                        className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}
                      >
                        {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                    <td>
                      <span
                        className={`inline-flex items-center justify-center w-6 h-6 rounded-full text-sm font-medium ${
                          invoice.matched_fddq_count > 0
                            ? 'bg-green-100 text-green-700'
                            : 'bg-gray-100 text-gray-500'
                        }`}
                      >
                        {invoice.matched_fddq_count}
                      </span>
                    </td>
                    <td className="text-gray-600">
                      {invoice.matched_fddq_count > 0
                        ? formatCurrency(invoice.total_fddq_amount)
                        : '-'}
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

export default InvoiceList
