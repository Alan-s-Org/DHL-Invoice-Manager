import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchStats, fetchFretInvoices } from '../api'
import SyncButton from './SyncButton'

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

  const { data: recentFret, isLoading: fretLoading } = useQuery({
    queryKey: ['fret-recent'],
    queryFn: () => fetchFretInvoices({ limit: 5 }),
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
        <SyncButton onSyncComplete={refetchStats} />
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
      </div>

      {/* Last sync info */}
      {stats?.last_sync && (
        <div className="text-xs md:text-sm text-gray-500">
          Derniere synchronisation : {formatDate(stats.last_sync)} a{' '}
          {new Date(stats.last_sync).toLocaleTimeString('fr-FR')}
        </div>
      )}

      {/* Recent FRET invoices */}
      <div className="card">
        <div className="card-header flex items-center justify-between">
          <span className="text-sm md:text-base">Dernieres factures FRET</span>
          <Link to="/fret" className="text-xs md:text-sm text-dhl-red hover:underline">
            Voir tout
          </Link>
        </div>

        {/* Mobile Card View */}
        <div className="md:hidden divide-y">
          {fretLoading ? (
            <div className="p-4 text-center">
              <div className="spinner mx-auto"></div>
            </div>
          ) : (
            recentFret?.invoices?.map((invoice) => (
              <Link
                key={invoice.id}
                to={`/fret/${invoice.id}`}
                className="block p-3 hover:bg-gray-50"
              >
                <div className="flex justify-between items-start mb-1">
                  <span className="font-medium text-dhl-red text-sm">{invoice.invoice_number}</span>
                  <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                    {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                  </span>
                </div>
                <div className="flex justify-between items-end">
                  <span className="text-xs text-gray-500">{formatDate(invoice.invoice_date)}</span>
                  <span className="font-medium text-sm">{formatCurrency(invoice.amount)}</span>
                </div>
              </Link>
            ))
          )}
        </div>

        {/* Desktop Table View */}
        <div className="table-container hidden md:block">
          {fretLoading ? (
            <div className="p-4 text-center text-gray-500">Chargement...</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Numero</th>
                  <th>Date</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>FDDQ Matchees</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {recentFret?.invoices?.map((invoice) => (
                  <tr key={invoice.id}>
                    <td>
                      <Link
                        to={`/fret/${invoice.id}`}
                        className="text-dhl-red hover:underline font-medium"
                      >
                        {invoice.invoice_number}
                      </Link>
                    </td>
                    <td className="text-gray-600">{formatDate(invoice.invoice_date)}</td>
                    <td>{formatCurrency(invoice.amount)}</td>
                    <td>
                      <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                        {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                    <td>
                      <span className={`font-medium ${invoice.matched_fddq_count > 0 ? 'text-green-600' : 'text-gray-400'}`}>
                        {invoice.matched_fddq_count}
                      </span>
                      {invoice.matched_fddq_count > 0 && (
                        <span className="text-gray-500 text-xs ml-1">
                          ({formatCurrency(invoice.total_fddq_amount)})
                        </span>
                      )}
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
