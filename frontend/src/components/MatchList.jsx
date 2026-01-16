import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getFretPdfUrl, getFddqPdfUrl } from '../api'

const API_BASE = '/api'

// Fetch matches from API
const fetchMatches = async () => {
  const response = await fetch(`${API_BASE}/matches`)
  if (!response.ok) throw new Error('Failed to fetch matches')
  return response.json()
}

function MatchList() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['matches'],
    queryFn: fetchMatches,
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

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red"></div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="card p-8 text-center text-red-600">
        Erreur: {error.message}
      </div>
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-semibold">Matches FRET - FDDQ</h2>
        <div className="text-sm text-gray-500">
          {data?.total || 0} associations trouvees
        </div>
      </div>

      {/* Summary stats */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="card bg-blue-50 border border-blue-200">
          <div className="p-4">
            <p className="text-sm text-blue-700">Factures FRET avec matches</p>
            <p className="text-2xl font-bold text-blue-800">{data?.fret_with_matches || 0}</p>
          </div>
        </div>
        <div className="card bg-green-50 border border-green-200">
          <div className="p-4">
            <p className="text-sm text-green-700">FDDQ matchees</p>
            <p className="text-2xl font-bold text-green-800">{data?.fddq_matched || 0}</p>
          </div>
        </div>
        <div className="card bg-yellow-50 border border-yellow-200">
          <div className="p-4">
            <p className="text-sm text-yellow-700">Total FDDQ associe</p>
            <p className="text-2xl font-bold text-yellow-800">
              {formatCurrency(data?.total_fddq_amount || 0)}
            </p>
          </div>
        </div>
      </div>

      {/* Matches grouped by FRET */}
      <div className="space-y-4">
        {data?.matches_by_fret?.map((group) => (
          <div key={group.fret_id} className="card">
            {/* FRET header */}
            <div className="card-header bg-gray-50 flex items-center justify-between">
              <div className="flex items-center gap-4">
                <Link
                  to={`/fret/${group.fret_id}`}
                  className="text-dhl-red hover:underline font-bold"
                >
                  {group.fret_number}
                </Link>
                <span className="text-gray-500">
                  {formatDate(group.fret_date)}
                </span>
                <span className="font-medium">
                  {formatCurrency(group.fret_amount)}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="badge bg-green-100 text-green-700">
                  {group.fddq_count} FDDQ
                </span>
                <a
                  href={getFretPdfUrl(group.fret_id)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-dhl-red hover:underline"
                >
                  PDF
                </a>
              </div>
            </div>

            {/* FDDQ list */}
            <div className="divide-y divide-gray-100">
              {group.fddq_invoices.map((fddq) => (
                <div
                  key={fddq.id}
                  className="px-4 py-3 flex items-center justify-between hover:bg-gray-50"
                >
                  <div className="flex items-center gap-4">
                    <span className="font-mono text-sm bg-gray-100 px-2 py-1 rounded">
                      AWB: {fddq.awb_number}
                    </span>
                    <span className="font-medium">{fddq.invoice_number}</span>
                    <span className="text-gray-500 text-sm">
                      {formatDate(fddq.invoice_date)}
                    </span>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className="font-medium">
                      {formatCurrency(fddq.amount)}
                    </span>
                    <span className={`badge badge-${fddq.status === 'paid' ? 'paid' : 'unpaid'}`}>
                      {fddq.status === 'paid' ? 'Paye' : 'Non paye'}
                    </span>
                    <a
                      href={getFddqPdfUrl(fddq.id)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-sm text-dhl-red hover:underline"
                    >
                      PDF
                    </a>
                  </div>
                </div>
              ))}
            </div>

            {/* FDDQ total */}
            <div className="px-4 py-2 bg-gray-50 text-right border-t">
              <span className="text-sm text-gray-500">Total FDDQ: </span>
              <span className="font-bold">
                {formatCurrency(group.total_fddq_amount)}
              </span>
            </div>
          </div>
        ))}

        {(!data?.matches_by_fret || data.matches_by_fret.length === 0) && (
          <div className="card p-8 text-center text-gray-500">
            Aucun match trouve. Lancez une synchronisation pour importer les factures.
          </div>
        )}
      </div>
    </div>
  )
}

export default MatchList
