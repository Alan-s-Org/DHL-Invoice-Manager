import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchStats } from '../api'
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

function StatCard({ title, value, subtitle, color = 'blue' }) {
  const colorClasses = {
    blue: 'bg-blue-50 border-blue-200 text-blue-700',
    green: 'bg-green-50 border-green-200 text-green-700',
    red: 'bg-red-50 border-red-200 text-red-700',
    yellow: 'bg-yellow-50 border-yellow-200 text-yellow-700',
  }

  return (
    <div className={`card ${colorClasses[color]} border`}>
      <div className="p-3 md:p-4">
        <p className="text-xs md:text-sm font-medium opacity-80">{title}</p>
        <p className="text-xl md:text-3xl font-bold mt-1">{value}</p>
        {subtitle && <p className="text-xs md:text-sm mt-1 opacity-70">{subtitle}</p>}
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

  return (
    <div className="space-y-4 md:space-y-6">
      {/* Header with sync button */}
      <div className="flex items-center justify-between">
        <h2 className="text-lg md:text-xl font-semibold">Tableau de bord</h2>
        <div className="flex items-center gap-2">
          <PushNotificationManager compact />
          <SyncButton onSyncComplete={refetchStats} />
        </div>
      </div>

      {/* Stats grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
        <StatCard
          title="Factures FRET"
          value={stats?.total_fret || 0}
          subtitle={formatCurrency(stats?.total_fret_amount)}
          color="blue"
        />
        <StatCard
          title="Factures FDDQ"
          value={stats?.total_fddq || 0}
          subtitle={formatCurrency(stats?.total_fddq_amount)}
          color="yellow"
        />
        <StatCard
          title="FDDQ Matchees"
          value={stats?.matched_fddq || 0}
          subtitle={`${stats?.total_fddq ? Math.round((stats.matched_fddq / stats.total_fddq) * 100) : 0}% du total`}
          color="green"
        />
        <StatCard
          title="FDDQ Orphelines"
          value={stats?.unmatched_fddq || 0}
          subtitle="Sans facture FRET"
          color="red"
        />
        <StatCard
          title="DDQ Seule"
          value={stats?.standalone_fddq || 0}
          subtitle="Sans FRET attendu"
          color="blue"
        />
      </div>

      {/* Last sync info */}
      {stats?.last_sync && (
        <div className="text-xs md:text-sm text-gray-500">
          Derniere synchronisation : {formatDate(stats.last_sync)} a{' '}
          {new Date(stats.last_sync).toLocaleTimeString('fr-FR')}
        </div>
      )}

      {/* Recent invoices (all types) */}
      <div className="card">
        <div className="card-header flex items-center justify-between">
          <span className="text-sm md:text-base">Dernieres factures</span>
          <Link to="/invoices" className="text-xs md:text-sm text-dhl-red hover:underline">
            Voir tout
          </Link>
        </div>

        {/* Mobile Card View */}
        <div className="md:hidden divide-y">
          {invoicesLoading ? (
            <div className="p-4 text-center">
              <div className="spinner mx-auto"></div>
            </div>
          ) : (
            recentInvoices?.invoices?.map((invoice) => (
              <Link
                key={`${invoice.type}-${invoice.id}`}
                to={invoice.type === 'fret' ? `/fret/${invoice.id}` : `/fddq?search=${invoice.invoice_number}`}
                className="block p-3 hover:bg-gray-50"
              >
                <div className="flex justify-between items-start mb-1">
                  <div className="flex items-center gap-2">
                    <span className={`text-xs px-1.5 py-0.5 rounded ${
                      invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'
                    }`}>
                      {invoice.type.toUpperCase()}
                    </span>
                    <span className="font-medium text-dhl-red text-sm">{invoice.invoice_number}</span>
                  </div>
                  <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                    {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                  </span>
                </div>
                <div className="flex justify-between items-end">
                  <span className="text-xs text-gray-500">{formatDate(invoice.invoice_date)}</span>
                  <span className="font-medium text-sm">{formatCurrency(invoice.amount_eur || invoice.amount)}</span>
                </div>
              </Link>
            ))
          )}
        </div>

        {/* Desktop Table View */}
        <div className="table-container hidden md:block">
          {invoicesLoading ? (
            <div className="p-4 text-center text-gray-500">Chargement...</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Type</th>
                  <th>Numero</th>
                  <th>Date</th>
                  <th>Montant</th>
                  <th>Statut</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {recentInvoices?.invoices?.map((invoice) => (
                  <tr key={`${invoice.type}-${invoice.id}`}>
                    <td>
                      <span className={`text-xs px-2 py-1 rounded font-medium ${
                        invoice.type === 'fret' ? 'bg-blue-100 text-blue-700' : 'bg-purple-100 text-purple-700'
                      }`}>
                        {invoice.type.toUpperCase()}
                      </span>
                    </td>
                    <td>
                      <InvoiceLink
                        invoiceNumber={invoice.invoice_number}
                        invoiceId={invoice.id}
                        type={invoice.type}
                      />
                    </td>
                    <td className="text-gray-600">{formatDate(invoice.invoice_date)}</td>
                    <td>{formatCurrency(invoice.amount_eur || invoice.amount)}</td>
                    <td>
                      <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                        {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* Quick stats */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3 md:gap-4">
        <div className="card">
          <div className="card-header text-sm md:text-base">AWB Extraits</div>
          <div className="card-body">
            <p className="text-2xl md:text-3xl font-bold text-gray-900">{stats?.total_awbs || 0}</p>
            <p className="text-xs md:text-sm text-gray-500 mt-1">
              Numeros AWB extraits des documents OB/IB
            </p>
          </div>
        </div>

        <div className="card">
          <div className="card-header text-sm md:text-base">Actions rapides</div>
          <div className="card-body space-y-1 md:space-y-2">
            <Link
              to="/fddq?matched=false"
              className="block p-2 rounded hover:bg-gray-50 text-xs md:text-sm active:bg-gray-100"
            >
              Voir les FDDQ orphelines ({stats?.unmatched_fddq || 0})
            </Link>
            <Link
              to="/fret?status=unpaid"
              className="block p-2 rounded hover:bg-gray-50 text-xs md:text-sm active:bg-gray-100"
            >
              Voir les factures FRET non payees
            </Link>
            <Link
              to="/search"
              className="block p-2 rounded hover:bg-gray-50 text-xs md:text-sm active:bg-gray-100"
            >
              Rechercher un AWB
            </Link>
          </div>
        </div>
      </div>
    </div>
  )
}

export default Dashboard
