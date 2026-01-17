import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchAccountingSummary, fetchMonthlyBreakdown, fetchOverdueInvoices, getExportUrl, getFretPdfUrl, getFddqPdfUrl } from '../api'
import PdfViewerModal from './PdfViewerModal'
import InvoiceLink from './InvoiceLink'

const MONTHS = [
  'Janvier', 'Fevrier', 'Mars', 'Avril', 'Mai', 'Juin',
  'Juillet', 'Aout', 'Septembre', 'Octobre', 'Novembre', 'Decembre'
]

// Season months order (Sept-Aug)
const SEASON_MONTHS = [
  'Septembre', 'Octobre', 'Novembre', 'Decembre',
  'Janvier', 'Fevrier', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Aout'
]

// Get current season (Sept 2025 - Aug 2026 = season 2025)
const getCurrentSeason = () => {
  const now = new Date()
  const year = now.getFullYear()
  const month = now.getMonth() + 1
  // If we're in Sept-Dec, season is current year. If Jan-Aug, season is previous year
  return month >= 9 ? year : year - 1
}

function Accounting() {
  const currentYear = new Date().getFullYear()
  const currentMonth = new Date().getMonth() + 1
  const [periodType, setPeriodType] = useState('season') // 'year' or 'season'
  const [selectedYear, setSelectedYear] = useState(currentYear)
  const [selectedSeason, setSelectedSeason] = useState(getCurrentSeason())
  const [selectedMonth, setSelectedMonth] = useState(null)
  const [activeTab, setActiveTab] = useState('overview') // overview, monthly, overdue
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })

  const { data: summary, isLoading: summaryLoading } = useQuery({
    queryKey: ['accounting-summary', periodType, selectedYear, selectedSeason, selectedMonth],
    queryFn: () => fetchAccountingSummary(
      periodType === 'season'
        ? { season: selectedSeason }
        : { year: selectedYear, month: selectedMonth }
    ),
  })

  const { data: ytdSummary } = useQuery({
    queryKey: ['accounting-summary-ytd', periodType, currentYear, getCurrentSeason()],
    queryFn: () => fetchAccountingSummary(
      periodType === 'season'
        ? { season: getCurrentSeason() }
        : { year: currentYear }
    ),
  })

  const { data: monthly, isLoading: monthlyLoading } = useQuery({
    queryKey: ['monthly-breakdown', periodType, selectedYear, selectedSeason],
    queryFn: () => fetchMonthlyBreakdown(
      periodType === 'season'
        ? { season: selectedSeason }
        : { year: selectedYear }
    ),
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
  const seasons = Array.from({ length: 5 }, (_, i) => getCurrentSeason() - i)

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
  }

  // Calculate payment progress percentages
  const getPaymentProgress = (paid, total) => {
    if (!total || total === 0) return 0
    return Math.round((paid / total) * 100)
  }

  // Urgency levels for overdue invoices
  const getOverdueUrgency = (daysOverdue) => {
    if (daysOverdue > 30) return { color: 'red', label: 'Critique' }
    if (daysOverdue > 14) return { color: 'orange', label: 'Urgent' }
    return { color: 'yellow', label: 'A surveiller' }
  }

  return (
    <div className="space-y-4 md:space-y-6">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <h2 className="text-lg md:text-xl font-semibold">Comptabilite Transport</h2>

        {/* Period Selector */}
        <div className="flex flex-wrap items-center gap-2">
          {/* Period Type Toggle */}
          <div className="flex rounded-lg border overflow-hidden">
            <button
              onClick={() => setPeriodType('season')}
              className={`px-3 py-2 text-sm ${
                periodType === 'season'
                  ? 'bg-dhl-red text-white'
                  : 'bg-white text-gray-700 hover:bg-gray-50'
              }`}
            >
              Saison
            </button>
            <button
              onClick={() => setPeriodType('year')}
              className={`px-3 py-2 text-sm ${
                periodType === 'year'
                  ? 'bg-dhl-red text-white'
                  : 'bg-white text-gray-700 hover:bg-gray-50'
              }`}
            >
              Annee
            </button>
          </div>

          {/* Season Selector */}
          {periodType === 'season' && (
            <select
              value={selectedSeason}
              onChange={(e) => setSelectedSeason(parseInt(e.target.value))}
              className="px-3 py-2 border rounded-lg text-sm flex-1 sm:flex-none"
            >
              {seasons.map(s => (
                <option key={s} value={s}>
                  Sept {s} - Aout {s + 1}
                </option>
              ))}
            </select>
          )}

          {/* Year Selector */}
          {periodType === 'year' && (
            <>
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
            </>
          )}
        </div>
      </div>

      {/* Tab Navigation */}
      <div className="flex gap-1 border-b overflow-x-auto">
        <button
          onClick={() => setActiveTab('overview')}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
            activeTab === 'overview'
              ? 'border-dhl-red text-dhl-red'
              : 'border-transparent text-gray-600 hover:text-gray-900'
          }`}
        >
          Vue d'ensemble
        </button>
        <button
          onClick={() => setActiveTab('monthly')}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
            activeTab === 'monthly'
              ? 'border-dhl-red text-dhl-red'
              : 'border-transparent text-gray-600 hover:text-gray-900'
          }`}
        >
          Mensuel
        </button>
        <button
          onClick={() => setActiveTab('overdue')}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors whitespace-nowrap flex items-center gap-2 ${
            activeTab === 'overdue'
              ? 'border-dhl-red text-dhl-red'
              : 'border-transparent text-gray-600 hover:text-gray-900'
          }`}
        >
          En retard
          {overdue && overdue.total_overdue_count > 0 && (
            <span className="bg-red-500 text-white text-xs w-5 h-5 rounded-full flex items-center justify-center">
              {overdue.total_overdue_count}
            </span>
          )}
        </button>
      </div>

      {/* Overview Tab */}
      {activeTab === 'overview' && (
        <>
          {/* YTD / Season Quick Stats */}
          {ytdSummary && (
            (periodType === 'year' && selectedYear === currentYear && !selectedMonth) ||
            (periodType === 'season' && selectedSeason === getCurrentSeason())
          ) && (
            <div className="card bg-gradient-to-r from-gray-50 to-gray-100">
              <div className="card-body">
                <div className="flex items-center justify-between mb-3">
                  <span className="text-sm font-medium text-gray-700">
                    {periodType === 'season'
                      ? `Saison en cours (Sept ${getCurrentSeason()} - Aout ${getCurrentSeason() + 1})`
                      : `Annee en cours (${currentYear})`
                    }
                  </span>
                  <span className="text-xs text-gray-500">
                    {periodType === 'season'
                      ? `Mois ${currentMonth >= 9 ? currentMonth - 8 : currentMonth + 4}/12`
                      : `Mois ${currentMonth}/12`
                    }
                  </span>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                  <div>
                    <p className="text-xs text-gray-500">Total depense</p>
                    <p className="text-lg font-bold">{formatCurrency(ytdSummary.combined.total_amount)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">Paye</p>
                    <p className="text-lg font-bold text-green-600">{formatCurrency(ytdSummary.combined.paid_amount)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">Reste a payer</p>
                    <p className="text-lg font-bold text-orange-600">{formatCurrency(ytdSummary.combined.unpaid_amount)}</p>
                  </div>
                  <div>
                    <p className="text-xs text-gray-500">Moy. mensuelle</p>
                    <p className="text-lg font-bold text-blue-600">
                      {formatCurrency(ytdSummary.combined.total_amount / (periodType === 'season'
                        ? (currentMonth >= 9 ? currentMonth - 8 : currentMonth + 4)
                        : currentMonth
                      ))}
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Main Summary Cards */}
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
                  <div className="mt-2 h-1.5 bg-gray-200 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-green-500 transition-all"
                      style={{ width: `${getPaymentProgress(summary.combined.paid_amount, summary.combined.total_amount)}%` }}
                    />
                  </div>
                  <p className="text-xs text-gray-400 mt-1">
                    {getPaymentProgress(summary.combined.paid_amount, summary.combined.total_amount)}%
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
                  <p className="text-xs text-gray-400 mt-2">
                    {summary.fret.unpaid_count + summary.fddq.unpaid_count} factures
                  </p>
                </div>
              </div>

              {/* Overdue */}
              <div className="card">
                <div className="card-body text-center">
                  <p className="text-xs md:text-sm text-gray-500">En retard</p>
                  <p className={`text-lg md:text-xl font-bold ${summary.combined.overdue_count > 0 ? 'text-red-600' : 'text-gray-400'}`}>
                    {summary.combined.overdue_count}
                  </p>
                  <p className="text-xs text-gray-400 mt-2">factures</p>
                </div>
              </div>
            </div>
          )}

          {/* FRET vs FDDQ Breakdown */}
          {summary && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* FRET */}
              <div className="card">
                <div className="card-header flex items-center justify-between">
                  <span>FRET (Transport)</span>
                  <span className="text-xs text-gray-500">{summary.fret.total_count} factures</span>
                </div>
                <div className="card-body space-y-4">
                  <div className="text-center">
                    <p className="text-2xl font-bold">{formatCurrency(summary.fret.total_amount)}</p>
                  </div>

                  <div className="space-y-2">
                    <div className="flex justify-between items-center text-sm">
                      <span className="text-green-600">Paye</span>
                      <span className="font-medium text-green-600">{formatCurrency(summary.fret.paid_amount)}</span>
                    </div>
                    <div className="h-2 bg-gray-200 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-green-500"
                        style={{ width: `${getPaymentProgress(summary.fret.paid_amount, summary.fret.total_amount)}%` }}
                      />
                    </div>
                    <div className="flex justify-between items-center text-sm">
                      <span className="text-orange-600">A payer</span>
                      <span className="font-medium text-orange-600">{formatCurrency(summary.fret.unpaid_amount)}</span>
                    </div>
                  </div>

                  <div className="pt-2 border-t text-center">
                    <p className="text-xs text-gray-400">
                      {summary.fret.paid_count} / {summary.fret.total_count} factures payees
                    </p>
                  </div>
                </div>
              </div>

              {/* FDDQ */}
              <div className="card">
                <div className="card-header flex items-center justify-between">
                  <span>FDDQ (Droit de Quai)</span>
                  <span className="text-xs text-gray-500">{summary.fddq.total_count} factures</span>
                </div>
                <div className="card-body space-y-4">
                  <div className="text-center">
                    <p className="text-2xl font-bold">{formatCurrency(summary.fddq.total_amount)}</p>
                  </div>

                  <div className="space-y-2">
                    <div className="flex justify-between items-center text-sm">
                      <span className="text-green-600">Paye</span>
                      <span className="font-medium text-green-600">{formatCurrency(summary.fddq.paid_amount)}</span>
                    </div>
                    <div className="h-2 bg-gray-200 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-green-500"
                        style={{ width: `${getPaymentProgress(summary.fddq.paid_amount, summary.fddq.total_amount)}%` }}
                      />
                    </div>
                    <div className="flex justify-between items-center text-sm">
                      <span className="text-orange-600">A payer</span>
                      <span className="font-medium text-orange-600">{formatCurrency(summary.fddq.unpaid_amount)}</span>
                    </div>
                  </div>

                  <div className="pt-2 border-t text-center">
                    <p className="text-xs text-gray-400">
                      {summary.fddq.paid_count} / {summary.fddq.total_count} factures payees
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Export Section */}
          <div className="card">
            <div className="card-header">Exporter les donnees</div>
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
        </>
      )}

      {/* Monthly Tab */}
      {activeTab === 'monthly' && (
        <>
          {/* Monthly Chart */}
          {monthly && (
            <div className="card">
              <div className="card-header">
                Evolution mensuelle {periodType === 'season'
                  ? `Sept ${selectedSeason} - Aout ${selectedSeason + 1}`
                  : selectedYear
                }
              </div>
              <div className="card-body overflow-x-auto">
                <div className="min-w-[600px]">
                  <div className="flex items-end justify-between gap-1 h-48">
                    {monthly.months.map((m, i) => {
                      const maxAmount = Math.max(...monthly.months.map(x => x.combined_total)) || 1
                      const height = (m.combined_total / maxAmount) * 100
                      const paidHeight = (m.combined_paid / maxAmount) * 100
                      const monthLabel = periodType === 'season'
                        ? SEASON_MONTHS[i].slice(0, 3)
                        : MONTHS[i].slice(0, 3)

                      return (
                        <div
                          key={i}
                          className="flex-1 flex flex-col items-center cursor-pointer hover:opacity-80"
                          onClick={() => periodType === 'year' && setSelectedMonth(i + 1)}
                        >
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
                          <span className={`text-xs mt-1 ${periodType === 'year' && selectedMonth === i + 1 ? 'text-dhl-red font-bold' : 'text-gray-500'}`}>
                            {monthLabel}
                          </span>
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

          {/* Monthly Table */}
          {monthly && (
            <div className="card">
              <div className="card-header">
                Detail mensuel {periodType === 'season'
                  ? `Sept ${selectedSeason} - Aout ${selectedSeason + 1}`
                  : selectedYear
                }
              </div>
              <div className="overflow-x-auto">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Mois</th>
                      <th className="text-right">FRET</th>
                      <th className="text-right">FDDQ</th>
                      <th className="text-right">Total</th>
                      <th className="text-right">Paye</th>
                      <th className="text-right">A payer</th>
                      <th className="text-center">%</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    {monthly.months.map((m, i) => {
                      const unpaid = m.combined_total - m.combined_paid
                      const progress = getPaymentProgress(m.combined_paid, m.combined_total)
                      // For season mode, check if this is the current month based on m.month and m.year
                      const isCurrentMonth = periodType === 'season'
                        ? (m.year === currentYear && m.month === currentMonth)
                        : (selectedYear === currentYear && i + 1 === currentMonth)
                      const monthLabel = periodType === 'season'
                        ? `${SEASON_MONTHS[i]} ${m.year}`
                        : MONTHS[i]

                      return (
                        <tr
                          key={i}
                          className={`cursor-pointer hover:bg-gray-50 ${isCurrentMonth ? 'bg-yellow-50' : ''}`}
                          onClick={() => periodType === 'year' && setSelectedMonth(i + 1)}
                        >
                          <td className="font-medium">
                            {monthLabel}
                            {isCurrentMonth && <span className="ml-2 text-xs text-dhl-red">(actuel)</span>}
                          </td>
                          <td className="text-right text-blue-600">{formatCurrency(m.fret_total)}</td>
                          <td className="text-right text-purple-600">{formatCurrency(m.fddq_total)}</td>
                          <td className="text-right font-medium">{formatCurrency(m.combined_total)}</td>
                          <td className="text-right text-green-600">{formatCurrency(m.combined_paid)}</td>
                          <td className="text-right text-orange-600">{formatCurrency(unpaid)}</td>
                          <td className="text-center">
                            <div className="flex items-center justify-center gap-2">
                              <div className="w-16 h-2 bg-gray-200 rounded-full overflow-hidden">
                                <div
                                  className="h-full bg-green-500"
                                  style={{ width: `${progress}%` }}
                                />
                              </div>
                              <span className="text-xs text-gray-500 w-8">{progress}%</span>
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                  <tfoot className="bg-gray-50 font-medium">
                    <tr>
                      <td>Total {periodType === 'season' ? `Saison ${selectedSeason}` : selectedYear}</td>
                      <td className="text-right text-blue-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.fret_total, 0))}
                      </td>
                      <td className="text-right text-purple-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.fddq_total, 0))}
                      </td>
                      <td className="text-right">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.combined_total, 0))}
                      </td>
                      <td className="text-right text-green-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.combined_paid, 0))}
                      </td>
                      <td className="text-right text-orange-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + (m.combined_total - m.combined_paid), 0))}
                      </td>
                      <td className="text-center">
                        {(() => {
                          const totalAll = monthly.months.reduce((sum, m) => sum + m.combined_total, 0)
                          const paidAll = monthly.months.reduce((sum, m) => sum + m.combined_paid, 0)
                          return `${getPaymentProgress(paidAll, totalAll)}%`
                        })()}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      {/* Overdue Tab */}
      {activeTab === 'overdue' && (
        <>
          {/* Overdue Summary */}
          {overdue && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="card">
                <div className="card-body text-center">
                  <p className="text-xs text-gray-500">Total en retard</p>
                  <p className="text-xl font-bold text-red-600">{formatCurrency(overdue.total_overdue_amount)}</p>
                </div>
              </div>
              <div className="card">
                <div className="card-body text-center">
                  <p className="text-xs text-gray-500">Nb factures</p>
                  <p className="text-xl font-bold">{overdue.total_overdue_count}</p>
                </div>
              </div>
              <div className="card">
                <div className="card-body text-center">
                  <p className="text-xs text-gray-500">FRET en retard</p>
                  <p className="text-lg font-bold text-blue-600">{overdue.fret?.length || 0}</p>
                </div>
              </div>
              <div className="card">
                <div className="card-body text-center">
                  <p className="text-xs text-gray-500">FDDQ en retard</p>
                  <p className="text-lg font-bold text-purple-600">{overdue.fddq?.length || 0}</p>
                </div>
              </div>
            </div>
          )}

          {/* Overdue List */}
          {overdue && overdue.total_overdue_count > 0 ? (
            <div className="card">
              <div className="card-header bg-red-50 text-red-700">
                Factures en retard de paiement
              </div>

              {/* Mobile Card View */}
              <div className="md:hidden divide-y">
                {[...overdue.fret, ...overdue.fddq]
                  .sort((a, b) => b.days_overdue - a.days_overdue)
                  .map((inv, i) => {
                    const urgency = getOverdueUrgency(inv.days_overdue)
                    const isFddq = !!inv.awb_number

                    return (
                      <div key={i} className="p-3 space-y-2">
                        <div className="flex justify-between items-start">
                          <div>
                            <span className={`text-xs px-2 py-0.5 rounded mr-2 ${
                              isFddq ? 'bg-purple-100 text-purple-700' : 'bg-blue-100 text-blue-700'
                            }`}>
                              {isFddq ? 'FDDQ' : 'FRET'}
                            </span>
                            <InvoiceLink
                              invoiceNumber={inv.invoice_number}
                              invoiceId={inv.id}
                              type={isFddq ? 'fddq' : 'fret'}
                            />
                          </div>
                          <span className={`text-xs px-2 py-1 rounded ${
                            urgency.color === 'red' ? 'bg-red-100 text-red-700' :
                            urgency.color === 'orange' ? 'bg-orange-100 text-orange-700' :
                            'bg-yellow-100 text-yellow-700'
                          }`}>
                            {inv.days_overdue}j
                          </span>
                        </div>

                        {inv.awb_number && (
                          <Link
                            to={`/shipments?search=${inv.awb_number}`}
                            className="text-xs text-gray-500 hover:underline block"
                          >
                            AWB: {inv.awb_number}
                          </Link>
                        )}

                        <div className="flex justify-between items-center">
                          <span className="text-sm text-gray-500">
                            Echeance: {formatDate(inv.due_date)}
                          </span>
                          <div className="flex items-center gap-2">
                            <span className="font-bold">{formatCurrency(inv.amount)}</span>
                            <button
                              onClick={() => openPdf(
                                isFddq ? getFddqPdfUrl(inv.id) : getFretPdfUrl(inv.id),
                                inv.invoice_number + '.pdf'
                              )}
                              className="text-dhl-red text-sm"
                            >
                              PDF
                            </button>
                          </div>
                        </div>
                      </div>
                    )
                  })}
              </div>

              {/* Desktop Table View */}
              <div className="hidden md:block overflow-x-auto">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Type</th>
                      <th>Facture</th>
                      <th>AWB</th>
                      <th>Montant</th>
                      <th>Echeance</th>
                      <th>Retard</th>
                      <th>Urgence</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200">
                    {[...overdue.fret, ...overdue.fddq]
                      .sort((a, b) => b.days_overdue - a.days_overdue)
                      .map((inv, i) => {
                        const urgency = getOverdueUrgency(inv.days_overdue)
                        const isFddq = !!inv.awb_number

                        return (
                          <tr key={i} className="hover:bg-red-50">
                            <td>
                              <span className={`text-xs px-2 py-1 rounded font-medium ${
                                isFddq ? 'bg-purple-100 text-purple-700' : 'bg-blue-100 text-blue-700'
                              }`}>
                                {isFddq ? 'FDDQ' : 'FRET'}
                              </span>
                            </td>
                            <td>
                              <InvoiceLink
                                invoiceNumber={inv.invoice_number}
                                invoiceId={inv.id}
                                type={isFddq ? 'fddq' : 'fret'}
                              />
                            </td>
                            <td>
                              {inv.awb_number ? (
                                <Link
                                  to={`/shipments?search=${inv.awb_number}`}
                                  className="font-mono text-sm text-gray-600 hover:underline"
                                >
                                  {inv.awb_number}
                                </Link>
                              ) : '-'}
                            </td>
                            <td className="font-medium">{formatCurrency(inv.amount)}</td>
                            <td className="text-gray-600">{formatDate(inv.due_date)}</td>
                            <td className="text-red-600 font-medium">{inv.days_overdue} jours</td>
                            <td>
                              <span className={`text-xs px-2 py-1 rounded ${
                                urgency.color === 'red' ? 'bg-red-100 text-red-700' :
                                urgency.color === 'orange' ? 'bg-orange-100 text-orange-700' :
                                'bg-yellow-100 text-yellow-700'
                              }`}>
                                {urgency.label}
                              </span>
                            </td>
                            <td>
                              <button
                                onClick={() => openPdf(
                                  isFddq ? getFddqPdfUrl(inv.id) : getFretPdfUrl(inv.id),
                                  inv.invoice_number + '.pdf'
                                )}
                                className="text-dhl-red hover:underline text-sm"
                              >
                                Voir PDF
                              </button>
                            </td>
                          </tr>
                        )
                      })}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="card p-8 text-center">
              <div className="text-4xl mb-3">🎉</div>
              <p className="text-gray-600">Aucune facture en retard</p>
              <p className="text-sm text-gray-400 mt-1">Toutes les factures sont a jour</p>
            </div>
          )}
        </>
      )}
    </div>
  )
}

export default Accounting
