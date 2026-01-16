import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchAccountingSummary, fetchMonthlyBreakdown, fetchOverdueInvoices, getExportUrl } from '../api'

const MONTHS = [
  'Janvier', 'Fevrier', 'Mars', 'Avril', 'Mai', 'Juin',
  'Juillet', 'Aout', 'Septembre', 'Octobre', 'Novembre', 'Decembre'
]

function Accounting() {
  const currentYear = new Date().getFullYear()
  const [selectedYear, setSelectedYear] = useState(currentYear)
  const [selectedMonth, setSelectedMonth] = useState(null)

  const { data: summary, isLoading: summaryLoading } = useQuery({
    queryKey: ['accounting-summary', selectedYear, selectedMonth],
    queryFn: () => fetchAccountingSummary({
      year: selectedYear,
      month: selectedMonth
    }),
  })

  const { data: monthly, isLoading: monthlyLoading } = useQuery({
    queryKey: ['monthly-breakdown', selectedYear],
    queryFn: () => fetchMonthlyBreakdown(selectedYear),
  })

  const { data: overdue } = useQuery({
    queryKey: ['overdue-invoices'],
    queryFn: fetchOverdueInvoices,
  })

  const formatCurrency = (amount) => {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency: 'EUR',
    }).format(amount || 0)
  }

  const formatDate = (dateStr) => {
    if (!dateStr) return '-'
    return new Date(dateStr).toLocaleDateString('fr-FR')
  }

  const years = Array.from({ length: 5 }, (_, i) => currentYear - i)

  return (
    <div className="space-y-4 md:space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <h2 className="text-lg md:text-xl font-semibold">Comptabilite</h2>

        {/* Period Selector */}
        <div className="flex flex-wrap gap-2">
          <select
            value={selectedYear}
            onChange={(e) => setSelectedYear(parseInt(e.target.value))}
            className="px-3 py-2 border rounded-lg text-sm flex-1 sm:flex-none"
          >
            {years.map(y => (
              <option key={y} value={y}>{y}</option>
            ))}
          </select>
          <select
            value={selectedMonth || ''}
            onChange={(e) => setSelectedMonth(e.target.value ? parseInt(e.target.value) : null)}
            className="px-3 py-2 border rounded-lg text-sm flex-1 sm:flex-none"
          >
            <option value="">Toute l'annee</option>
            {MONTHS.map((m, i) => (
              <option key={i} value={i + 1}>{m}</option>
            ))}
          </select>
        </div>
      </div>

      {/* Summary Cards */}
      {summaryLoading ? (
        <div className="flex justify-center py-8">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red"></div>
        </div>
      ) : summary && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-4">
          {/* Total */}
          <div className="card col-span-2 lg:col-span-1">
            <div className="card-body text-center">
              <p className="text-xs md:text-sm text-gray-500">Total Factures</p>
              <p className="text-xl md:text-2xl font-bold text-gray-900">
                {formatCurrency(summary.combined.total_amount)}
              </p>
              <p className="text-xs text-gray-400">
                {summary.fret.total_count + summary.fddq.total_count} factures
              </p>
            </div>
          </div>

          {/* Paid */}
          <div className="card">
            <div className="card-body text-center">
              <p className="text-xs md:text-sm text-gray-500">Paye</p>
              <p className="text-lg md:text-xl font-bold text-green-600">
                {formatCurrency(summary.combined.paid_amount)}
              </p>
              <p className="text-xs text-gray-400">
                {summary.fret.paid_count + summary.fddq.paid_count} factures
              </p>
            </div>
          </div>

          {/* Unpaid */}
          <div className="card">
            <div className="card-body text-center">
              <p className="text-xs md:text-sm text-gray-500">A payer</p>
              <p className="text-lg md:text-xl font-bold text-orange-600">
                {formatCurrency(summary.combined.unpaid_amount)}
              </p>
              <p className="text-xs text-gray-400">
                {summary.fret.unpaid_count + summary.fddq.unpaid_count} factures
              </p>
            </div>
          </div>

          {/* Overdue */}
          <div className="card">
            <div className="card-body text-center">
              <p className="text-xs md:text-sm text-gray-500">En retard</p>
              <p className="text-lg md:text-xl font-bold text-red-600">
                {summary.combined.overdue_count}
              </p>
              <p className="text-xs text-gray-400">factures</p>
            </div>
          </div>
        </div>
      )}

      {/* FRET vs FDDQ Breakdown */}
      {summary && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {/* FRET */}
          <div className="card">
            <div className="card-header">FRET (Transport)</div>
            <div className="card-body space-y-3">
              <div className="flex justify-between items-center">
                <span className="text-sm text-gray-600">Total</span>
                <span className="font-medium">{formatCurrency(summary.fret.total_amount)}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-green-600">Paye</span>
                <span className="font-medium text-green-600">{formatCurrency(summary.fret.paid_amount)}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-orange-600">A payer</span>
                <span className="font-medium text-orange-600">{formatCurrency(summary.fret.unpaid_amount)}</span>
              </div>
              <div className="h-2 bg-gray-200 rounded-full overflow-hidden">
                <div
                  className="h-full bg-green-500"
                  style={{ width: `${(summary.fret.paid_amount / (summary.fret.total_amount || 1)) * 100}%` }}
                />
              </div>
              <p className="text-xs text-gray-400 text-center">
                {summary.fret.paid_count} / {summary.fret.total_count} factures payees
              </p>
            </div>
          </div>

          {/* FDDQ */}
          <div className="card">
            <div className="card-header">FDDQ (Droit de Quai)</div>
            <div className="card-body space-y-3">
              <div className="flex justify-between items-center">
                <span className="text-sm text-gray-600">Total</span>
                <span className="font-medium">{formatCurrency(summary.fddq.total_amount)}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-green-600">Paye</span>
                <span className="font-medium text-green-600">{formatCurrency(summary.fddq.paid_amount)}</span>
              </div>
              <div className="flex justify-between items-center">
                <span className="text-sm text-orange-600">A payer</span>
                <span className="font-medium text-orange-600">{formatCurrency(summary.fddq.unpaid_amount)}</span>
              </div>
              <div className="h-2 bg-gray-200 rounded-full overflow-hidden">
                <div
                  className="h-full bg-green-500"
                  style={{ width: `${(summary.fddq.paid_amount / (summary.fddq.total_amount || 1)) * 100}%` }}
                />
              </div>
              <p className="text-xs text-gray-400 text-center">
                {summary.fddq.paid_count} / {summary.fddq.total_count} factures payees
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Monthly Chart */}
      {monthly && !selectedMonth && (
        <div className="card">
          <div className="card-header">Evolution mensuelle {selectedYear}</div>
          <div className="card-body overflow-x-auto">
            <div className="min-w-[600px]">
              <div className="flex items-end justify-between gap-1 h-48">
                {monthly.months.map((m, i) => {
                  const maxAmount = Math.max(...monthly.months.map(x => x.combined_total)) || 1
                  const height = (m.combined_total / maxAmount) * 100
                  const paidHeight = (m.combined_paid / maxAmount) * 100

                  return (
                    <div key={i} className="flex-1 flex flex-col items-center">
                      <div className="w-full relative" style={{ height: '160px' }}>
                        <div
                          className="absolute bottom-0 left-1 right-1 bg-gray-200 rounded-t"
                          style={{ height: `${height}%` }}
                        />
                        <div
                          className="absolute bottom-0 left-1 right-1 bg-green-500 rounded-t"
                          style={{ height: `${paidHeight}%` }}
                        />
                      </div>
                      <span className="text-xs mt-1 text-gray-500">{MONTHS[i].slice(0, 3)}</span>
                    </div>
                  )
                })}
              </div>
              <div className="flex justify-center gap-4 mt-4 text-xs">
                <span className="flex items-center gap-1">
                  <span className="w-3 h-3 bg-gray-200 rounded" /> Total
                </span>
                <span className="flex items-center gap-1">
                  <span className="w-3 h-3 bg-green-500 rounded" /> Paye
                </span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Overdue Invoices */}
      {overdue && overdue.total_overdue_count > 0 && (
        <div className="card border-red-200">
          <div className="card-header bg-red-50 text-red-700 flex items-center justify-between">
            <span>Factures en retard ({overdue.total_overdue_count})</span>
            <span className="font-bold">{formatCurrency(overdue.total_overdue_amount)}</span>
          </div>
          <div className="divide-y max-h-64 overflow-y-auto">
            {[...overdue.fret, ...overdue.fddq]
              .sort((a, b) => b.days_overdue - a.days_overdue)
              .slice(0, 10)
              .map((inv, i) => (
                <div key={i} className="px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                  <div>
                    <Link
                      to={inv.awb_number ? `/fddq?search=${inv.invoice_number}` : `/fret/${inv.id}`}
                      className="font-medium text-dhl-red hover:underline text-sm"
                    >
                      {inv.invoice_number}
                    </Link>
                    {inv.awb_number && (
                      <span className="text-xs text-gray-500 ml-2">AWB: {inv.awb_number}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-3 text-sm">
                    <span className="font-medium">{formatCurrency(inv.amount)}</span>
                    <span className="text-red-600 text-xs whitespace-nowrap">
                      {inv.days_overdue}j de retard
                    </span>
                  </div>
                </div>
              ))}
          </div>
        </div>
      )}

      {/* Export Section */}
      <div className="card">
        <div className="card-header">Exporter</div>
        <div className="card-body">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <a
              href={getExportUrl('fret', { year: selectedYear, month: selectedMonth })}
              className="btn-secondary text-center py-3 rounded-lg text-sm"
              download
            >
              Export FRET (CSV)
            </a>
            <a
              href={getExportUrl('fddq', { year: selectedYear, month: selectedMonth })}
              className="btn-secondary text-center py-3 rounded-lg text-sm"
              download
            >
              Export FDDQ (CSV)
            </a>
            <a
              href={getExportUrl('all', { year: selectedYear, month: selectedMonth })}
              className="btn-primary text-center py-3 rounded-lg text-sm"
              download
            >
              Export Complet (CSV)
            </a>
          </div>
          <p className="text-xs text-gray-500 mt-3 text-center">
            Format CSV compatible Excel et logiciels comptables
          </p>
        </div>
      </div>
    </div>
  )
}

export default Accounting
