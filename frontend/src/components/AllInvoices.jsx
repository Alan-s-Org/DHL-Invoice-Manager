import { useState } from 'react'
import { useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { getFretPdfUrl, getFddqPdfUrl, getPaymentUrl } from '../api'
import { useGlobalStatusRefresh } from '../hooks/usePaymentStatus'
import { isOverdue } from '../lib/utils'
import PdfViewerModal from './PdfViewerModal'
import AWBLink from './AWBLink'
import { SkeletonInvoiceRow, SkeletonTable } from './ui/Skeleton'

const API_BASE = '/api'

// Payment status badge — surfaces overdue state instead of a generic "Non paye"
function StatusBadge({ invoice }) {
  if (invoice.status === 'paid') {
    return <span className="badge badge-paid">Paye</span>
  }
  if (isOverdue(invoice.due_date)) {
    return <span className="badge badge-overdue">En retard</span>
  }
  return <span className="badge badge-unpaid">Non paye</span>
}

// Fetch all invoices combined
async function fetchAllInvoices(params = {}) {
  const searchParams = new URLSearchParams()
  if (params.type) searchParams.set('type', params.type)
  if (params.status) searchParams.set('status', params.status)
  if (params.search) searchParams.set('search', params.search)
  if (params.from_date) searchParams.set('from_date', params.from_date)
  if (params.to_date) searchParams.set('to_date', params.to_date)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()

  const response = await fetch(`${API_BASE}/v2/invoices/all${query ? `?${query}` : ''}`)
  if (!response.ok) throw new Error('Failed to fetch invoices')
  return response.json()
}

function AllInvoices() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [search, setSearch] = useState(searchParams.get('search') || '')
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [showFilters, setShowFilters] = useState(false)
  const [paymentLoading, setPaymentLoading] = useState(null) // Track which invoice is loading
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  // Refresh payment status from Odoo on mount and when window regains focus
  // (throttled — the backend round trip to Odoo is expensive)
  useGlobalStatusRefresh(queryClient)

  const handlePay = async (invoice) => {
    setPaymentLoading(invoice.id)
    try {
      const result = await getPaymentUrl(invoice.type, invoice.id)
      if (result.redirect_form_html) {
        const div = document.createElement('div')
        div.innerHTML = result.redirect_form_html
        document.body.appendChild(div)
        const form = div.querySelector('form')
        if (form) form.submit()
      } else if (result.payment_url) {
        window.location.href = result.payment_url
      } else {
        alert('Impossible de récupérer le lien de paiement')
        setPaymentLoading(null)
      }
    } catch (e) {
      alert('Erreur: ' + e.message)
      setPaymentLoading(null)
    }
  }

  const type = searchParams.get('type') || ''
  const status = searchParams.get('status') || ''
  const fromDate = searchParams.get('from_date') || ''
  const toDate = searchParams.get('to_date') || ''

  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ['all-invoices', type, status, searchParams.get('search'), fromDate, toDate],
    queryFn: () =>
      fetchAllInvoices({
        type: type || undefined,
        status: status || undefined,
        search: searchParams.get('search') || undefined,
        from_date: fromDate || undefined,
        to_date: toDate || undefined,
        limit: 100,
      }),
    // Keep showing current rows while a filter change loads, instead of
    // blanking the whole page
    placeholderData: keepPreviousData,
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

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
  }

  const activeFiltersCount = [type, status, fromDate, toDate].filter(Boolean).length

  // Calculate totals
  const totals = data?.invoices?.reduce(
    (acc, inv) => {
      acc.total += parseFloat(inv.amount_eur || inv.amount || 0)
      if (inv.status === 'paid') {
        acc.paid += parseFloat(inv.amount_eur || inv.amount || 0)
      } else {
        acc.unpaid += parseFloat(inv.amount_eur || inv.amount || 0)
      }
      return acc
    },
    { total: 0, paid: 0, unpaid: 0 }
  ) || { total: 0, paid: 0, unpaid: 0 }

  return (
    <div className="space-y-3 md:space-y-4">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      {/* Print header - only visible when printing */}
      <div className="print-header hidden">
        <h1>DHL - Liste des Factures</h1>
        <p>
          Imprime le {new Date().toLocaleDateString('fr-FR')}
          {type ? ` | Type: ${type.toUpperCase()}` : ''}
          {status ? ` | Statut: ${status === 'paid' ? 'Paye' : 'Non paye'}` : ''}
          {fromDate ? ` | Du ${new Date(fromDate).toLocaleDateString('fr-FR')}` : ''}
          {toDate ? ` | Au ${new Date(toDate).toLocaleDateString('fr-FR')}` : ''}
        </p>
      </div>

      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold no-print">Toutes les Factures</h2>
        <div className="flex items-center gap-2">
          <button
            onClick={() => window.print()}
            className="no-print inline-flex items-center gap-1.5 px-3 py-2 text-sm text-gray-700 bg-gray-100 rounded-lg hover:bg-gray-200 transition-colors"
            title="Imprimer la liste"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z" />
            </svg>
            <span className="hidden md:inline">Imprimer</span>
          </button>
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
      </div>

      {/* Summary Cards — click to filter by status */}
      {data && (
        <div className={`grid grid-cols-3 gap-2 md:gap-4 transition-opacity ${isPlaceholderData ? 'opacity-60' : ''}`}>
          <button
            onClick={() => handleFilterChange('status', '')}
            className={`card p-3 text-center transition-shadow hover:shadow-md ${!status ? 'ring-2 ring-gray-300' : ''}`}
            title="Afficher toutes les factures"
          >
            <p className="text-xs text-gray-500">Total</p>
            <p className="text-sm md:text-lg font-bold">{formatCurrency(totals.total)}</p>
          </button>
          <button
            onClick={() => handleFilterChange('status', status === 'paid' ? '' : 'paid')}
            className={`card p-3 text-center transition-shadow hover:shadow-md ${status === 'paid' ? 'ring-2 ring-green-400' : ''}`}
            title="Afficher uniquement les factures payées"
          >
            <p className="text-xs text-gray-500">Paye</p>
            <p className="text-sm md:text-lg font-bold text-green-600">{formatCurrency(totals.paid)}</p>
          </button>
          <button
            onClick={() => handleFilterChange('status', status === 'unpaid' ? '' : 'unpaid')}
            className={`card p-3 text-center transition-shadow hover:shadow-md ${status === 'unpaid' ? 'ring-2 ring-orange-400' : ''}`}
            title="Afficher uniquement les factures à payer"
          >
            <p className="text-xs text-gray-500">A payer</p>
            <p className="text-sm md:text-lg font-bold text-orange-600">{formatCurrency(totals.unpaid)}</p>
          </button>
        </div>
      )}

      {/* Filters */}
      <div className={`card no-print ${showFilters ? 'block' : 'hidden md:block'}`}>
        <div className="card-body">
          <div className="flex flex-col gap-3">
            {/* Search row */}
            <form onSubmit={handleSearch} className="flex gap-2">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Numero, AWB, client..."
                className="input flex-1"
              />
              <button type="submit" className="btn-secondary">
                OK
              </button>
            </form>

            {/* Filter row */}
            <div className="flex flex-wrap gap-2 md:gap-4">
              {/* Type filter */}
              <select
                value={type}
                onChange={(e) => handleFilterChange('type', e.target.value)}
                className="input flex-1 md:flex-none md:w-32"
              >
                <option value="">Tous types</option>
                <option value="fret">FRET</option>
                <option value="fddq">DDQ</option>
              </select>

              {/* Status filter */}
              <select
                value={status}
                onChange={(e) => handleFilterChange('status', e.target.value)}
                className="input flex-1 md:flex-none md:w-32"
              >
                <option value="">Tous statuts</option>
                <option value="paid">Paye</option>
                <option value="unpaid">Non paye</option>
              </select>

              {/* Date range */}
              <input
                type="date"
                value={fromDate}
                onChange={(e) => handleFilterChange('from_date', e.target.value)}
                className="input flex-1 md:flex-none"
                placeholder="Du"
              />
              <input
                type="date"
                value={toDate}
                onChange={(e) => handleFilterChange('to_date', e.target.value)}
                className="input flex-1 md:flex-none"
                placeholder="Au"
              />
            </div>
          </div>
        </div>
      </div>

      {/* Loading skeletons */}
      {isLoading && (
        <>
          <div className="md:hidden space-y-2">
            {Array.from({ length: 6 }).map((_, i) => (
              <SkeletonInvoiceRow key={i} />
            ))}
          </div>
          <div className="hidden md:block card p-4">
            <SkeletonTable rows={8} columns={8} />
          </div>
        </>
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
              key={`${invoice.type}-${invoice.id}`}
              className={`card p-3 cursor-pointer hover:shadow-md transition-shadow ${invoice.is_credit_note ? 'bg-green-50 border-green-200' : ''}`}
              onClick={() => navigate(invoice.type === 'fret' ? `/fret/${invoice.id}` : `/fddq/${invoice.id}`)}
            >
              <div className="flex justify-between items-start mb-2">
                <div>
                  <div className="flex items-center gap-2">
                    <span className={`text-xs px-2 py-0.5 rounded ${
                      invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'
                    }`}>
                      {invoice.type.toUpperCase()}
                    </span>
                    {invoice.is_credit_note && (
                      <span className="text-xs px-2 py-0.5 rounded bg-green-100 text-green-700">
                        AVOIR
                      </span>
                    )}
                    <span className="font-medium text-dhl-red">
                      {invoice.invoice_number}
                    </span>
                  </div>
                  {invoice.awb_numbers && invoice.awb_numbers.length > 0 ? (
                    <div className="flex flex-wrap gap-1" onClick={(e) => e.stopPropagation()}>
                      {invoice.awb_numbers.slice(0, 3).map((awb, idx) => (
                        <AWBLink key={idx} awbNumber={awb} size="sm" className="text-gray-600" />
                      ))}
                      {invoice.awb_numbers.length > 3 && (
                        <span className="text-xs text-gray-400">+{invoice.awb_numbers.length - 3}</span>
                      )}
                    </div>
                  ) : invoice.awb_number ? (
                    <div onClick={(e) => e.stopPropagation()}>
                      <AWBLink awbNumber={invoice.awb_number} size="sm" className="text-gray-600" />
                    </div>
                  ) : null}
                </div>
                <StatusBadge invoice={invoice} />
              </div>
              <div className="flex justify-between items-end">
                <span className="text-xs text-gray-500">{formatDate(invoice.invoice_date)}</span>
                <div className="flex items-center gap-3" onClick={(e) => e.stopPropagation()}>
                  <span className="font-bold">
                    {formatCurrency(invoice.amount_eur || invoice.amount, invoice.currency || 'EUR')}
                  </span>
                  {invoice.odoo_id && invoice.status !== 'paid' && (
                    <button
                      onClick={() => handlePay(invoice)}
                      disabled={paymentLoading === invoice.id}
                      className="btn-pay text-xs disabled:opacity-50"
                    >
                      {paymentLoading === invoice.id ? '...' : 'Payer'}
                    </button>
                  )}
                  <button
                    onClick={() => {
                      const pdfUrl = invoice.type === 'fret' ? getFretPdfUrl(invoice.id) : getFddqPdfUrl(invoice.id)
                      const w = window.open(pdfUrl, '_blank')
                      if (w) {
                        w.addEventListener('load', () => { try { w.print() } catch(e) {} })
                      }
                    }}
                    className="text-gray-600 text-sm"
                    title="Imprimer"
                  >
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z" />
                    </svg>
                  </button>
                  <button
                    onClick={() => openPdf(
                      invoice.type === 'fret' ? getFretPdfUrl(invoice.id) : getFddqPdfUrl(invoice.id),
                      invoice.invoice_number + '.pdf'
                    )}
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
                  <th>Date</th>
                  <th>Type</th>
                  <th>Numero</th>
                  <th>AWB</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>Echeance</th>
                  <th>Actions</th>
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
                  <tr
                    key={`${invoice.type}-${invoice.id}`}
                    className={`cursor-pointer hover:bg-gray-50 ${invoice.is_credit_note ? 'bg-green-50 hover:bg-green-100' : ''}`}
                    onClick={() => navigate(invoice.type === 'fret' ? `/fret/${invoice.id}` : `/fddq/${invoice.id}`)}
                  >
                    <td className="text-gray-600 whitespace-nowrap">
                      {formatDate(invoice.invoice_date)}
                    </td>
                    <td>
                      <div className="flex items-center gap-1">
                        <span className={`text-xs px-2 py-1 rounded font-medium ${
                          invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'
                        }`}>
                          {invoice.type.toUpperCase()}
                        </span>
                        {invoice.is_credit_note && (
                          <span className="text-xs px-2 py-1 rounded font-medium bg-green-100 text-green-700">
                            AVOIR
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="font-medium">
                      <span className="text-dhl-red">
                        {invoice.invoice_number}
                      </span>
                    </td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {invoice.awb_numbers && invoice.awb_numbers.length > 0 ? (
                        <div className="flex flex-wrap gap-1 max-w-[200px]">
                          {invoice.awb_numbers.slice(0, 3).map((awb, idx) => (
                            <AWBLink
                              key={idx}
                              awbNumber={awb}
                              size="sm"
                              className="bg-gray-100 px-1 rounded"
                            />
                          ))}
                          {invoice.awb_numbers.length > 3 && (
                            <span className="text-xs text-gray-400" title={invoice.awb_numbers.slice(3).join(', ')}>
                              +{invoice.awb_numbers.length - 3}
                            </span>
                          )}
                        </div>
                      ) : invoice.awb_number ? (
                        <AWBLink awbNumber={invoice.awb_number} size="sm" />
                      ) : (
                        <span className="text-gray-400">-</span>
                      )}
                    </td>
                    <td className="font-medium whitespace-nowrap">
                      {formatCurrency(invoice.amount_eur || invoice.amount, 'EUR')}
                      {invoice.currency === 'USD' && invoice.amount && (
                        <span className="text-xs text-gray-400 ml-1">
                          ({formatCurrency(invoice.amount, 'USD')})
                        </span>
                      )}
                    </td>
                    <td>
                      <StatusBadge invoice={invoice} />
                    </td>
                    <td className="text-gray-600 whitespace-nowrap">
                      {invoice.due_date ? (
                        <span className={
                          isOverdue(invoice.due_date) && invoice.status !== 'paid'
                            ? 'text-red-600 font-medium'
                            : ''
                        }>
                          {formatDate(invoice.due_date)}
                        </span>
                      ) : '-'}
                    </td>
                    <td onClick={(e) => e.stopPropagation()}>
                      <div className="flex items-center gap-2">
                        {invoice.odoo_id && invoice.status !== 'paid' && (
                          <button
                            onClick={() => handlePay(invoice)}
                            disabled={paymentLoading === invoice.id}
                            className="btn-pay text-xs disabled:opacity-50"
                          >
                            {paymentLoading === invoice.id ? '...' : 'Payer'}
                          </button>
                        )}
                        <button
                          onClick={() => {
                            const pdfUrl = invoice.type === 'fret' ? getFretPdfUrl(invoice.id) : getFddqPdfUrl(invoice.id)
                            const w = window.open(pdfUrl, '_blank')
                            if (w) {
                              w.addEventListener('load', () => { try { w.print() } catch(e) {} })
                            }
                          }}
                          className="text-gray-600 hover:text-gray-900 text-sm"
                          title="Imprimer la facture"
                        >
                          <svg className="w-4 h-4 inline" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z" />
                          </svg>
                        </button>
                        <button
                          onClick={() => openPdf(
                            invoice.type === 'fret' ? getFretPdfUrl(invoice.id) : getFddqPdfUrl(invoice.id),
                            invoice.invoice_number + '.pdf'
                          )}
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
            <div className="px-4 py-3 border-t text-sm text-gray-500 flex justify-between items-center no-print">
              <span>{data.invoices?.length || 0} / {data.total} factures</span>
              <span className="text-xs">
                FRET: {data.fret_count || 0} | DDQ: {data.fddq_count || 0}
              </span>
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

export default AllInvoices
