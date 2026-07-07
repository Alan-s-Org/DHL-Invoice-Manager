import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchStats, fetchTrackingStats } from '../api'
import SyncButton from './SyncButton'
import InvoiceLink from './InvoiceLink'
import PushNotificationManager from './PushNotificationManager'
import { SkeletonStatCard, SkeletonTable } from './ui/Skeleton'

const API_BASE = '/api'

// Fetch all recent invoices combined
async function fetchRecentInvoices(limit = 5) {
  const response = await fetch(`${API_BASE}/v2/invoices/all?limit=${limit}`)
  if (!response.ok) throw new Error('Failed to fetch invoices')
  return response.json()
}

// Stat Card Component for consistent styling
function StatCard({ to, label, value, subtitle, color, icon, badge }) {
  const colorMap = {
    blue: { bg: 'bg-blue-50', text: 'text-blue-600', border: 'border-blue-100', hover: 'hover:border-blue-300 hover:bg-blue-50/50' },
    amber: { bg: 'bg-amber-50', text: 'text-amber-600', border: 'border-amber-100', hover: 'hover:border-amber-300 hover:bg-amber-50/50' },
    emerald: { bg: 'bg-emerald-50', text: 'text-emerald-600', border: 'border-emerald-100', hover: 'hover:border-emerald-300 hover:bg-emerald-50/50' },
    red: { bg: 'bg-red-50', text: 'text-red-600', border: 'border-red-100', hover: 'hover:border-red-300 hover:bg-red-50/50' },
    indigo: { bg: 'bg-indigo-50', text: 'text-indigo-600', border: 'border-indigo-100', hover: 'hover:border-indigo-300 hover:bg-indigo-50/50' },
    cyan: { bg: 'bg-cyan-50', text: 'text-cyan-600', border: 'border-cyan-100', hover: 'hover:border-cyan-300 hover:bg-cyan-50/50' },
    purple: { bg: 'bg-purple-50', text: 'text-purple-600', border: 'border-purple-100', hover: 'hover:border-purple-300 hover:bg-purple-50/50' },
  }
  const colors = colorMap[color] || colorMap.blue

  const CardContent = () => (
    <div className={`bg-white rounded-2xl border-2 ${colors.border} p-5 transition-all duration-200 ${to ? colors.hover + ' cursor-pointer' : ''} group`}>
      <div className="flex items-start justify-between">
        <div className="flex-1">
          <span className={`text-xs font-bold ${colors.text} uppercase tracking-wider`}>{label}</span>
          <p className="text-4xl font-black text-gray-900 mt-2 tracking-tight">{value}</p>
          {subtitle && <p className="text-sm text-gray-500 mt-1">{subtitle}</p>}
          {badge && (
            <span className={`inline-flex items-center px-2.5 py-1 mt-3 rounded-full text-xs font-semibold ${colors.bg} ${colors.text}`}>
              {badge}
            </span>
          )}
        </div>
        <div className={`w-12 h-12 rounded-xl ${colors.bg} flex items-center justify-center transition-transform duration-200 ${to ? 'group-hover:scale-110' : ''}`}>
          {icon}
        </div>
      </div>
    </div>
  )

  if (to) {
    return (
      <Link to={to}>
        <CardContent />
      </Link>
    )
  }
  return <CardContent />
}

// Progress Card for matching percentage
function MatchCard({ percentage, matched, total }) {
  return (
    <div className="bg-white rounded-2xl border-2 border-emerald-100 p-5">
      <div className="flex items-start justify-between">
        <div className="flex-1">
          <span className="text-xs font-bold text-emerald-600 uppercase tracking-wider">Matching</span>
          <div className="flex items-baseline gap-2 mt-2">
            <p className="text-4xl font-black text-gray-900 tracking-tight">{percentage}%</p>
            <span className="text-sm font-medium text-gray-400">matchees</span>
          </div>
          <div className="mt-4">
            <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-emerald-400 to-emerald-500 rounded-full transition-all duration-700 ease-out"
                style={{ width: `${percentage}%` }}
              />
            </div>
            <p className="text-xs text-gray-500 mt-2 font-medium">{matched} / {total} DDQ</p>
          </div>
        </div>
        <div className="w-12 h-12 rounded-xl bg-emerald-50 flex items-center justify-center">
          <svg className="w-6 h-6 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        </div>
      </div>
    </div>
  )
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
    // Date-only strings (YYYY-MM-DD) parse as UTC midnight, which shifts the
    // day back in negative-offset timezones (St Barth = UTC-4). Parse as local.
    const s = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
    return new Date(s).toLocaleDateString('fr-FR')
  }

  if (statsLoading) {
    // Skeleton layout mirrors the real dashboard — feels faster than a spinner
    return (
      <div className="space-y-8 pb-8">
        <div className="flex items-start justify-between">
          <div>
            <h1 className="text-2xl font-black text-gray-900 tracking-tight">Tableau de bord</h1>
          </div>
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <SkeletonStatCard key={i} />
          ))}
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          {Array.from({ length: 3 }).map((_, i) => (
            <SkeletonStatCard key={i} />
          ))}
        </div>
        <div className="bg-white rounded-2xl border-2 border-gray-100 p-5">
          <SkeletonTable rows={5} columns={5} />
        </div>
      </div>
    )
  }

  const matchPercentage = stats?.total_fddq ? Math.round((stats.matched_fddq / stats.total_fddq) * 100) : 0

  return (
    <div className="space-y-8 pb-8">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-black text-gray-900 tracking-tight">Tableau de bord</h1>
          {stats?.last_sync && (
            <p className="text-sm text-gray-400 mt-1 flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
              Synchro: {formatDate(stats.last_sync)} {new Date(stats.last_sync).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}
            </p>
          )}
        </div>
        <div className="flex items-center gap-3">
          <PushNotificationManager compact />
          <SyncButton onSyncComplete={refetchStats} />
        </div>
      </div>

      {/* Main Stats Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-5">
        <StatCard
          to="/fret"
          label="FRET"
          value={stats?.total_fret || 0}
          subtitle={formatCurrency(stats?.total_fret_amount)}
          color="blue"
          icon={<svg className="w-6 h-6 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" /></svg>}
        />

        <StatCard
          to="/fddq"
          label="DDQ"
          value={stats?.total_fddq || 0}
          subtitle={formatCurrency(stats?.total_fddq_amount)}
          color="amber"
          icon={<svg className="w-6 h-6 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" /></svg>}
        />

        <MatchCard
          percentage={matchPercentage}
          matched={stats?.matched_fddq || 0}
          total={stats?.total_fddq || 0}
        />

        <StatCard
          to="/fddq?matched=false"
          label="Orphelins"
          value={stats?.unmatched_fddq || 0}
          subtitle="DDQ sans FRET"
          color="red"
          icon={<svg className="w-6 h-6 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" /></svg>}
        />
      </div>

      {/* Secondary Stats */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        <StatCard
          to="/tracking"
          label="Suivi"
          value={trackingStats?.total || 0}
          subtitle="Colis suivis"
          color="indigo"
          badge={trackingStats?.by_status?.in_transit > 0 ? `${trackingStats.by_status.in_transit} en transit` : null}
          icon={<svg className="w-6 h-6 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" /><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" /></svg>}
        />

        <StatCard
          to="/shipments?direction=outgoing"
          label="Envois"
          value={trackingStats?.by_type?.outgoing || 0}
          subtitle="Envois clients"
          color="cyan"
          icon={<svg className="w-6 h-6 text-cyan-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" /></svg>}
        />

        <StatCard
          to="/fddq?standalone=true"
          label="Standalone"
          value={stats?.standalone_fddq || 0}
          subtitle="DDQ seules"
          color="purple"
          icon={<svg className="w-6 h-6 text-purple-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 21h10a2 2 0 002-2V9.414a1 1 0 00-.293-.707l-5.414-5.414A1 1 0 0012.586 3H7a2 2 0 00-2 2v14a2 2 0 002 2z" /></svg>}
        />
      </div>

      {/* Recent Invoices */}
      <div className="bg-white rounded-2xl border-2 border-gray-100 overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-gray-100">
          <h2 className="text-base font-bold text-gray-900">Dernieres factures</h2>
          <Link to="/invoices" className="text-sm text-dhl-red hover:text-red-700 font-semibold transition-colors">
            Voir tout →
          </Link>
        </div>

        {/* Mobile Card View */}
        <div className="md:hidden divide-y divide-gray-100">
          {invoicesLoading ? (
            <div className="p-8 text-center">
              <div className="animate-spin rounded-full h-8 w-8 border-4 border-gray-200 border-t-dhl-red mx-auto"></div>
            </div>
          ) : (
            recentInvoices?.invoices?.map((invoice) => (
              <Link
                key={`${invoice.type}-${invoice.id}`}
                to={invoice.type === 'fret' ? `/fret/${invoice.id}` : `/fddq/${invoice.id}`}
                className="block p-4 hover:bg-gray-50 transition-colors active:bg-gray-100"
              >
                <div className="flex justify-between items-start mb-2">
                  <div className="flex items-center gap-2">
                    <span className={`text-xs px-2 py-1 rounded-md font-bold ${
                      invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-amber-100 text-amber-700'
                    }`}>
                      {invoice.type.toUpperCase()}
                    </span>
                    <span className="font-bold text-gray-900">{invoice.invoice_number}</span>
                  </div>
                  <span className={`text-xs px-2.5 py-1 rounded-full font-semibold ${
                    invoice.status === 'paid'
                      ? 'bg-emerald-100 text-emerald-700'
                      : 'bg-orange-100 text-orange-700'
                  }`}>
                    {invoice.status === 'paid' ? 'Paye' : 'A payer'}
                  </span>
                </div>
                <div className="flex justify-between items-end">
                  <span className="text-sm text-gray-500">{formatDate(invoice.invoice_date)}</span>
                  <span className="font-bold text-lg text-gray-900">{formatCurrency(invoice.amount_eur || invoice.amount)}</span>
                </div>
              </Link>
            ))
          )}
        </div>

        {/* Desktop Table View */}
        <div className="hidden md:block">
          {invoicesLoading ? (
            <div className="p-8 text-center">
              <div className="animate-spin rounded-full h-8 w-8 border-4 border-gray-200 border-t-dhl-red mx-auto"></div>
            </div>
          ) : (
            <table className="w-full">
              <thead>
                <tr className="border-b border-gray-100 bg-gray-50/50">
                  <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Type</th>
                  <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Numero</th>
                  <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Date</th>
                  <th className="text-right text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Montant</th>
                  <th className="text-right text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Statut</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {recentInvoices?.invoices?.map((invoice) => (
                  <tr key={`${invoice.type}-${invoice.id}`} className="hover:bg-gray-50/70 transition-colors">
                    <td className="px-5 py-4">
                      <span className={`text-xs px-2.5 py-1 rounded-md font-bold ${
                        invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-amber-100 text-amber-700'
                      }`}>
                        {invoice.type.toUpperCase()}
                      </span>
                    </td>
                    <td className="px-5 py-4">
                      <InvoiceLink
                        invoiceNumber={invoice.invoice_number}
                        invoiceId={invoice.id}
                        type={invoice.type}
                      />
                    </td>
                    <td className="px-5 py-4 text-sm text-gray-600">{formatDate(invoice.invoice_date)}</td>
                    <td className="px-5 py-4 text-right font-bold text-gray-900">{formatCurrency(invoice.amount_eur || invoice.amount)}</td>
                    <td className="px-5 py-4 text-right">
                      <span className={`text-xs px-3 py-1.5 rounded-full font-semibold ${
                        invoice.status === 'paid'
                          ? 'bg-emerald-100 text-emerald-700'
                          : 'bg-orange-100 text-orange-700'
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
