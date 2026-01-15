import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { fetchFretInvoices } from '../api'

function InvoiceList() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')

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

  return (
    <div className="space-y-4">
      <h2 className="text-xl font-semibold">Factures FRET</h2>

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
                placeholder="Rechercher..."
                className="px-3 py-2 border rounded-lg text-sm w-48"
              />
              <button
                type="submit"
                className="px-3 py-2 bg-gray-100 rounded-lg text-sm hover:bg-gray-200"
              >
                Rechercher
              </button>
            </form>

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

            {/* Date filters */}
            <input
              type="date"
              value={fromDate}
              onChange={(e) => handleFilterChange('from', e.target.value)}
              className="px-3 py-2 border rounded-lg text-sm"
              placeholder="Du"
            />
            <input
              type="date"
              value={toDate}
              onChange={(e) => handleFilterChange('to', e.target.value)}
              className="px-3 py-2 border rounded-lg text-sm"
              placeholder="Au"
            />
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
                  <th>Sequence</th>
                  <th>Date</th>
                  <th>Echeance</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>FDDQ Matchees</th>
                  <th>Total FDDQ</th>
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

export default InvoiceList
