import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchStats, fetchTrackingStats } from '../api'
import SyncButton from './SyncButton'
import InvoiceLink from './InvoiceLink'
import PushNotificationManager from './PushNotificationManager'

const API_BASE = '/api'

// Fetch all recent invoices combined
async function fetchRecentInvoices(limit = 5) {
  const response = await fetch(`${API_BASE}/v2/invoices/all?limit=${limit}`)
  if (!response.ok) throw new Error('Failed to fetch invoices')
  return response.json()
}

function Dashboard() {
  const { data: stats, isLoading: statsLoading, refetch: refetchStats } = useQuery({
    queryKey: ['stats'],
    queryFn: fetchStats,
  })

  const { data: recentInvoices, isLoading: invoicesLoading } = useQuery({
    queryKey: ['invoices-recent'],
    queryFn: () => fetchRecentInvoices(5),
  })

  const { data: trackingStats } = useQuery({
    queryKey: ['tracking-stats'],
    queryFn: fetchTrackingStats,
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

  if (statsLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red"></div>
      </div>
    )
  }

  const matchPercentage = stats?.total_fddq ? Math.round((stats.matched_fddq / stats.total_fddq) * 100) : 0

  return (
    <div className="space-y-6">
      {/* Header with sync button */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-bold text-gray-900">Tableau de bord</h2>
          {stats?.last_sync && (
            <p className="text-xs text-gray-400 mt-0.5">
              Synchro: {formatDate(stats.last_sync)} {new Date(stats.last_sync).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2">
          <PushNotificationManager compact />
          <SyncButton onSyncComplete={refetchStats} />
        </div>
      </div>

      {/* Main Stats - Clean Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {/* FRET Card */}
        <Link to="/fret" className="group">
          <div className="bg-white rounded-xl border border-gray-100 p-4 hover:border-blue-200 hover:shadow-md transition-all">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-blue-600 uppercase tracking-wide">FRET</span>
              <div className="w-8 h-8 rounded-lg bg-blue-50 flex items-center justify-center group-hover:bg-blue-100 transition-colors">
                <svg className="w-4 h-4 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                </svg>
              </div>
            </div>
            <p className="text-3xl font-bold text-gray-900">{stats?.total_fret || 0}</p>
            <p className="text-sm text-gray-500 mt-1">{formatCurrency(stats?.total_fret_amount)}</p>
          </div>
        </Link>

        {/* DDQ Card */}
        <Link to="/fddq" className="group">
          <div className="bg-white rounded-xl border border-gray-100 p-4 hover:border-amber-200 hover:shadow-md transition-all">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-amber-600 uppercase tracking-wide">DDQ</span>
              <div className="w-8 h-8 rounded-lg bg-amber-50 flex items-center justify-center group-hover:bg-amber-100 transition-colors">
                <svg className="w-4 h-4 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" />
                </svg>
              </div>
            </div>
            <p className="text-3xl font-bold text-gray-900">{stats?.total_fddq || 0}</p>
            <p className="text-sm text-gray-500 mt-1">{formatCurrency(stats?.total_fddq_amount)}</p>
          </div>
        </Link>

        {/* Match Status Card */}
        <div className="bg-white rounded-xl border border-gray-100 p-4">
          <div className="flex items-center justify-between mb-3">
            <span className="text-xs font-semibold text-emerald-600 uppercase tracking-wide">Matching</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-50 flex items-center justify-center">
              <svg className="w-4 h-4 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
          </div>
          <div className="flex items-baseline gap-2">
            <p className="text-3xl font-bold text-gray-900">{matchPercentage}%</p>
            <span className="text-sm text-gray-400">matchees</span>
          </div>
          <div className="mt-2 h-1.5 bg-gray-100 rounded-full overflow-hidden">
            <div
              className="h-full bg-emerald-500 rounded-full transition-all duration-500"
              style={{ width: `${matchPercentage}%` }}
            />
          </div>
          <p className="text-xs text-gray-400 mt-2">{stats?.matched_fddq || 0} / {stats?.total_fddq || 0} DDQ</p>
        </div>

        {/* Orphelins Card */}
        <Link to="/fddq?matched=false" className="group">
          <div className="bg-white rounded-xl border border-gray-100 p-4 hover:border-red-200 hover:shadow-md transition-all">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-red-600 uppercase tracking-wide">Orphelins</span>
              <div className="w-8 h-8 rounded-lg bg-red-50 flex items-center justify-center group-hover:bg-red-100 transition-colors">
                <svg className="w-4 h-4 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                </svg>
              </div>
            </div>
            <p className="text-3xl font-bold text-gray-900">{stats?.unmatched_fddq || 0}</p>
            <p className="text-sm text-gray-500 mt-1">DDQ sans FRET</p>
          </div>
        </Link>
      </div>

      {/* Secondary Stats Row */}
      <div className="grid grid-cols-3 gap-4">
        <Link to="/tracking" className="group">
          <div className="bg-gradient-to-br from-indigo-50 to-white rounded-xl border border-indigo-100 p-4 hover:shadow-md transition-all">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-lg bg-indigo-100 flex items-center justify-center">
                <svg className="w-5 h-5 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
              </div>
              <div>
                <p className="text-2xl font-bold text-gray-900">{trackingStats?.total || 0}</p>
                <p className="text-xs text-gray-500">Colis suivis</p>
              </div>
            </div>
            {trackingStats?.by_status?.in_transit > 0 && (
              <div className="mt-3 flex items-center gap-2">
                <span className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-blue-100 text-blue-700">
                  {trackingStats.by_status.in_transit} en transit
                </span>
              </div>
            )}
          </div>
        </Link>

        <Link to="/shipments?direction=outgoing" className="group">
          <div className="bg-gradient-to-br from-cyan-50 to-white rounded-xl border border-cyan-100 p-4 hover:shadow-md transition-all">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-lg bg-cyan-100 flex items-center justify-center">
                <svg className="w-5 h-5 text-cyan-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
                </svg>
              </div>
              <div>
                <p className="text-2xl font-bold text-gray-900">{trackingStats?.by_type?.outgoing || 0}</p>
                <p className="text-xs text-gray-500">Envois clients</p>
              </div>
            </div>
          </div>
        </Link>

        <Link to="/fddq?standalone=true" className="group">
          <div className="bg-gradient-to-br from-purple-50 to-white rounded-xl border border-purple-100 p-4 hover:shadow-md transition-all">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-lg bg-purple-100 flex items-center justify-center">
                <svg className="w-5 h-5 text-purple-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z" />
                </svg>
              </div>
              <div>
                <p className="text-2xl font-bold text-gray-900">{stats?.standalone_fddq || 0}</p>
                <p className="text-xs text-gray-500">DDQ seules</p>
              </div>
            </div>
          </div>
        </Link>
      </div>

      {/* Recent invoices */}
      <div className="bg-white rounded-xl border border-gray-100 overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-gray-50">
          <span className="text-sm font-semibold text-gray-700">Dernieres factures</span>
          <Link to="/invoices" className="text-xs text-dhl-red hover:underline font-medium">
            Voir tout
          </Link>
        </div>

        {/* Mobile Card View */}
        <div className="md:hidden divide-y divide-gray-50">
          {invoicesLoading ? (
            <div className="p-4 text-center">
              <div className="spinner mx-auto"></div>
            </div>
          ) : (
            recentInvoices?.invoices?.map((invoice) => (
              <Link
                key={`${invoice.type}-${invoice.id}`}
                to={invoice.type === 'fret' ? `/fret/${invoice.id}` : `/fddq?search=${invoice.invoice_number}`}
                className="block p-3 hover:bg-gray-50 transition-colors"
              >
                <div className="flex justify-between items-start mb-1">
                  <div className="flex items-center gap-2">
                    <span className={`text-xs px-1.5 py-0.5 rounded font-medium ${
                      invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-amber-100 text-amber-700'
                    }`}>
                      {invoice.type.toUpperCase()}
                    </span>
                    <span className="font-medium text-gray-900 text-sm">{invoice.invoice_number}</span>
                  </div>
                  <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                    invoice.status === 'paid'
                      ? 'bg-emerald-50 text-emerald-700'
                      : 'bg-orange-50 text-orange-700'
                  }`}>
                    {invoice.status === 'paid' ? 'Paye' : 'A payer'}
                  </span>
                </div>
                <div className="flex justify-between items-end">
                  <span className="text-xs text-gray-400">{formatDate(invoice.invoice_date)}</span>
                  <span className="font-semibold text-sm text-gray-900">{formatCurrency(invoice.amount_eur || invoice.amount)}</span>
                </div>
              </Link>
            ))
          )}
        </div>

        {/* Desktop Table View */}
        <div className="hidden md:block">
          {invoicesLoading ? (
            <div className="p-4 text-center text-gray-500">Chargement...</div>
          ) : (
            <table className="w-full">
              <thead className="bg-gray-50">
                <tr>
                  <th className="text-left text-xs font-semibold text-gray-500 uppercase tracking-wider px-4 py-2">Type</th>
                  <th className="text-left text-xs font-semibold text-gray-500 uppercase tracking-wider px-4 py-2">Numero</th>
                  <th className="text-left text-xs font-semibold text-gray-500 uppercase tracking-wider px-4 py-2">Date</th>
                  <th className="text-right text-xs font-semibold text-gray-500 uppercase tracking-wider px-4 py-2">Montant</th>
                  <th className="text-right text-xs font-semibold text-gray-500 uppercase tracking-wider px-4 py-2">Statut</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-50">
                {recentInvoices?.invoices?.map((invoice) => (
                  <tr key={`${invoice.type}-${invoice.id}`} className="hover:bg-gray-50 transition-colors">
                    <td className="px-4 py-3">
                      <span className={`text-xs px-2 py-1 rounded font-medium ${
                        invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-amber-100 text-amber-700'
                      }`}>
                        {invoice.type.toUpperCase()}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <InvoiceLink
                        invoiceNumber={invoice.invoice_number}
                        invoiceId={invoice.id}
                        type={invoice.type}
                      />
                    </td>
                    <td className="px-4 py-3 text-sm text-gray-500">{formatDate(invoice.invoice_date)}</td>
                    <td className="px-4 py-3 text-right font-medium text-gray-900">{formatCurrency(invoice.amount_eur || invoice.amount)}</td>
                    <td className="px-4 py-3 text-right">
                      <span className={`text-xs px-2 py-1 rounded-full font-medium ${
                        invoice.status === 'paid'
                          ? 'bg-emerald-50 text-emerald-700'
                          : 'bg-orange-50 text-orange-700'
                      }`}>
                        {invoice.status === 'paid' ? 'Paye' : 'A payer'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  )
}

export default Dashboard
