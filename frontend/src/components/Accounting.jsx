import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchAccountingSummary, fetchMonthlyBreakdown, fetchOverdueInvoices, getExportUrl, getFretPdfUrl, getFddqPdfUrl } from '../api'
import { usePermissions } from '../lib/permissions'
import PdfViewerModal from './PdfViewerModal'
import InvoiceLink from './InvoiceLink'
import AWBLink from './AWBLink'

const MONTHS = [
  'Janvier', 'Fevrier', 'Mars', 'Avril', 'Mai', 'Juin',
  'Juillet', 'Aout', 'Septembre', 'Octobre', 'Novembre', 'Decembre'
]

const SEASON_MONTHS = [
  'Septembre', 'Octobre', 'Novembre', 'Decembre',
  'Janvier', 'Fevrier', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Aout'
]

const getCurrentSeason = () => {
  const now = new Date()
  const year = now.getFullYear()
  const month = now.getMonth() + 1
  return month >= 9 ? year : year - 1
}

function Accounting() {
  const { can } = usePermissions()
  const currentYear = new Date().getFullYear()
  const currentMonth = new Date().getMonth() + 1
  const [periodType, setPeriodType] = useState('season')
  const [selectedYear, setSelectedYear] = useState(currentYear)
  const [selectedSeason, setSelectedSeason] = useState(getCurrentSeason())
  const [selectedMonth, setSelectedMonth] = useState(null)
  const [activeTab, setActiveTab] = useState('overview')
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
    // Date-only strings (YYYY-MM-DD) parse as UTC midnight, which shifts the
    // day back in negative-offset timezones (St Barth = UTC-4). Parse as local.
    const s = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
    return new Date(s).toLocaleDateString('fr-FR')
  }

  const years = Array.from({ length: 5 }, (_, i) => currentYear - i)
  const seasons = Array.from({ length: 5 }, (_, i) => getCurrentSeason() - i)

  const openPdf = (url, title) => {
    setPdfModal({ isOpen: true, url, title })
  }

  const getPaymentProgress = (paid, total) => {
    if (!total || total === 0) return 0
    return Math.round((paid / total) * 100)
  }

  const getOverdueUrgency = (daysOverdue) => {
    if (daysOverdue > 30) return { color: 'red', label: 'Critique', bg: 'bg-red-100', text: 'text-red-700' }
    if (daysOverdue > 14) return { color: 'orange', label: 'Urgent', bg: 'bg-orange-100', text: 'text-orange-700' }
    return { color: 'yellow', label: 'A surveiller', bg: 'bg-yellow-100', text: 'text-yellow-700' }
  }

  // Calculate max value for chart
  const maxMonthlyAmount = monthly?.months ? Math.max(...monthly.months.map(m => m.combined_total)) : 0

  return (
    <div className="space-y-6 pb-8">
      {/* PDF Viewer Modal */}
      <PdfViewerModal
        isOpen={pdfModal.isOpen}
        onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
        pdfUrl={pdfModal.url}
        title={pdfModal.title}
      />

      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-start md:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-black text-gray-900 tracking-tight">Comptabilite</h1>
          <p className="text-sm text-gray-400 mt-1">
            Suivi des depenses transport DHL
          </p>
        </div>

        {/* Period Selector */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-xl border-2 border-gray-200 overflow-hidden">
            <button
              onClick={() => setPeriodType('season')}
              className={`px-4 py-2 text-sm font-medium transition-all ${
                periodType === 'season'
                  ? 'bg-dhl-red text-white'
                  : 'bg-white text-gray-700 hover:bg-gray-50'
              }`}
            >
              Saison
            </button>
            <button
              onClick={() => setPeriodType('year')}
              className={`px-4 py-2 text-sm font-medium transition-all ${
                periodType === 'year'
                  ? 'bg-dhl-red text-white'
                  : 'bg-white text-gray-700 hover:bg-gray-50'
              }`}
            >
              Annee
            </button>
          </div>

          {periodType === 'season' ? (
            <select
              value={selectedSeason}
              onChange={(e) => setSelectedSeason(parseInt(e.target.value))}
              className="px-4 py-2 border-2 border-gray-200 rounded-xl text-sm font-medium bg-white focus:outline-none focus:ring-2 focus:ring-dhl-red/20 focus:border-dhl-red"
            >
              {seasons.map(s => (
                <option key={s} value={s}>
                  Sept {s} - Aout {s + 1}
                </option>
              ))}
            </select>
          ) : (
            <>
              <select
                value={selectedYear}
                onChange={(e) => setSelectedYear(parseInt(e.target.value))}
                className="px-4 py-2 border-2 border-gray-200 rounded-xl text-sm font-medium bg-white focus:outline-none focus:ring-2 focus:ring-dhl-red/20 focus:border-dhl-red"
              >
                {years.map(y => (
                  <option key={y} value={y}>{y}</option>
                ))}
              </select>
              <select
                value={selectedMonth || ''}
                onChange={(e) => setSelectedMonth(e.target.value ? parseInt(e.target.value) : null)}
                className="px-4 py-2 border-2 border-gray-200 rounded-xl text-sm font-medium bg-white focus:outline-none focus:ring-2 focus:ring-dhl-red/20 focus:border-dhl-red"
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
      <div className="flex gap-1 border-b-2 border-gray-100">
        {[
          { id: 'overview', label: 'Vue d\'ensemble', icon: (
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
            </svg>
          )},
          { id: 'monthly', label: 'Mensuel', icon: (
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z" />
            </svg>
          )},
          { id: 'overdue', label: 'En retard', badge: overdue?.total_overdue_count, icon: (
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
          )},
        ].map(tab => (
          <button
            key={tab.id}
            onClick={() => setActiveTab(tab.id)}
            className={`flex items-center gap-2 px-4 py-3 text-sm font-medium border-b-2 -mb-[2px] transition-all ${
              activeTab === tab.id
                ? 'border-dhl-red text-dhl-red'
                : 'border-transparent text-gray-500 hover:text-gray-700'
            }`}
          >
            {tab.icon}
            {tab.label}
            {tab.badge > 0 && (
              <span className="bg-red-500 text-white text-xs w-5 h-5 rounded-full flex items-center justify-center font-bold">
                {tab.badge}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Overview Tab */}
      {activeTab === 'overview' && (
        <div className="space-y-6">
          {/* Quick YTD Stats Banner */}
          {ytdSummary && (
            (periodType === 'year' && selectedYear === currentYear && !selectedMonth) ||
            (periodType === 'season' && selectedSeason === getCurrentSeason())
          ) && (
            <div className="bg-gradient-to-r from-gray-900 to-gray-800 rounded-2xl p-6 text-white">
              <div className="flex items-center justify-between mb-4">
                <div className="flex items-center gap-2">
                  <div className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></div>
                  <span className="text-sm font-medium text-gray-300">
                    {periodType === 'season'
                      ? `Saison en cours (Sept ${getCurrentSeason()} - Aout ${getCurrentSeason() + 1})`
                      : `Annee en cours (${currentYear})`
                    }
                  </span>
                </div>
                <span className="text-xs text-gray-400 bg-gray-700 px-2 py-1 rounded-full">
                  Mois {periodType === 'season'
                    ? (currentMonth >= 9 ? currentMonth - 8 : currentMonth + 4)
                    : currentMonth
                  }/12
                </span>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-6">
                <div>
                  <p className="text-xs text-gray-400 uppercase tracking-wider">Total depense</p>
                  <p className="text-2xl font-black mt-1">{formatCurrency(ytdSummary.combined.total_amount)}</p>
                </div>
                <div>
                  <p className="text-xs text-emerald-400 uppercase tracking-wider">Paye</p>
                  <p className="text-2xl font-black mt-1 text-emerald-400">{formatCurrency(ytdSummary.combined.paid_amount)}</p>
                </div>
                <div>
                  <p className="text-xs text-orange-400 uppercase tracking-wider">Reste a payer</p>
                  <p className="text-2xl font-black mt-1 text-orange-400">{formatCurrency(ytdSummary.combined.unpaid_amount)}</p>
                </div>
                <div>
                  <p className="text-xs text-blue-400 uppercase tracking-wider">Moyenne/mois</p>
                  <p className="text-2xl font-black mt-1 text-blue-400">
                    {formatCurrency(ytdSummary.combined.total_amount / (periodType === 'season'
                      ? (currentMonth >= 9 ? currentMonth - 8 : currentMonth + 4)
                      : currentMonth
                    ))}
                  </p>
                </div>
              </div>
            </div>
          )}

          {/* Main Stats Grid */}
          {summaryLoading ? (
            <div className="flex justify-center py-12">
              <div className="animate-spin rounded-full h-10 w-10 border-4 border-gray-200 border-t-dhl-red"></div>
            </div>
          ) : summary && (
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              {/* Total */}
              <div className="col-span-2 lg:col-span-1 bg-white rounded-2xl border-2 border-gray-100 p-5">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-gray-500 uppercase tracking-wider">Total factures</span>
                    <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">
                      {formatCurrency(summary.combined.total_amount)}
                    </p>
                    <p className="text-sm text-gray-400 mt-1">
                      {summary.fret.total_count + summary.fddq.total_count} factures
                    </p>
                  </div>
                  <div className="w-12 h-12 rounded-xl bg-gray-100 flex items-center justify-center">
                    <svg className="w-6 h-6 text-gray-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 7h6m0 10v-3m-3 3h.01M9 17h.01M9 14h.01M12 14h.01M15 11h.01M12 11h.01M9 11h.01M7 21h10a2 2 0 002-2V5a2 2 0 00-2-2H7a2 2 0 00-2 2v14a2 2 0 002 2z" />
                    </svg>
                  </div>
                </div>
              </div>

              {/* Paid */}
              <div className="bg-white rounded-2xl border-2 border-emerald-100 p-5 hover:border-emerald-300 transition-all">
                <div className="flex items-start justify-between">
                  <div className="flex-1">
                    <span className="text-xs font-bold text-emerald-600 uppercase tracking-wider">Paye</span>
                    <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">
                      {formatCurrency(summary.combined.paid_amount)}
                    </p>
                    <div className="mt-3">
                      <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
                        <div
                          className="h-full bg-gradient-to-r from-emerald-400 to-emerald-500 rounded-full transition-all duration-700"
                          style={{ width: `${getPaymentProgress(summary.combined.paid_amount, summary.combined.total_amount)}%` }}
                        />
                      </div>
                      <p className="text-xs text-gray-400 mt-1">{getPaymentProgress(summary.combined.paid_amount, summary.combined.total_amount)}% du total</p>
                    </div>
                  </div>
                  <div className="w-12 h-12 rounded-xl bg-emerald-50 flex items-center justify-center ml-4">
                    <svg className="w-6 h-6 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  </div>
                </div>
              </div>

              {/* Unpaid */}
              <div className="bg-white rounded-2xl border-2 border-orange-100 p-5 hover:border-orange-300 transition-all">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-orange-600 uppercase tracking-wider">A payer</span>
                    <p className="text-3xl font-black text-gray-900 mt-2 tracking-tight">
                      {formatCurrency(summary.combined.unpaid_amount)}
                    </p>
                    <p className="text-sm text-gray-400 mt-1">
                      {summary.fret.unpaid_count + summary.fddq.unpaid_count} factures
                    </p>
                  </div>
                  <div className="w-12 h-12 rounded-xl bg-orange-50 flex items-center justify-center">
                    <svg className="w-6 h-6 text-orange-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  </div>
                </div>
              </div>

              {/* Overdue */}
              <div className={`bg-white rounded-2xl border-2 p-5 transition-all ${
                summary.combined.overdue_count > 0
                  ? 'border-red-200 hover:border-red-400'
                  : 'border-gray-100 hover:border-gray-300'
              }`}>
                <div className="flex items-start justify-between">
                  <div>
                    <span className={`text-xs font-bold uppercase tracking-wider ${
                      summary.combined.overdue_count > 0 ? 'text-red-600' : 'text-gray-500'
                    }`}>En retard</span>
                    <p className={`text-3xl font-black mt-2 tracking-tight ${
                      summary.combined.overdue_count > 0 ? 'text-red-600' : 'text-gray-400'
                    }`}>
                      {summary.combined.overdue_count}
                    </p>
                    <p className="text-sm text-gray-400 mt-1">factures</p>
                  </div>
                  <div className={`w-12 h-12 rounded-xl flex items-center justify-center ${
                    summary.combined.overdue_count > 0 ? 'bg-red-50' : 'bg-gray-50'
                  }`}>
                    <svg className={`w-6 h-6 ${summary.combined.overdue_count > 0 ? 'text-red-600' : 'text-gray-400'}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                    </svg>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* FRET vs DDQ Breakdown */}
          {summary && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* FRET Card */}
              <div className="bg-white rounded-2xl border-2 border-blue-100 overflow-hidden">
                <div className="px-5 py-4 bg-gradient-to-r from-blue-50 to-white border-b border-blue-100">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-xl bg-blue-100 flex items-center justify-center">
                        <svg className="w-5 h-5 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                        </svg>
                      </div>
                      <div>
                        <h3 className="font-bold text-gray-900">FRET</h3>
                        <p className="text-xs text-gray-500">Transport international</p>
                      </div>
                    </div>
                    <span className="text-xs font-medium text-blue-600 bg-blue-100 px-2 py-1 rounded-full">
                      {summary.fret.total_count} factures
                    </span>
                  </div>
                </div>
                <div className="p-5 space-y-4">
                  <div className="text-center">
                    <p className="text-3xl font-black text-gray-900">{formatCurrency(summary.fret.total_amount)}</p>
                  </div>
                  <div className="space-y-3">
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-gray-600">Paye</span>
                      <span className="font-bold text-emerald-600">{formatCurrency(summary.fret.paid_amount)}</span>
                    </div>
                    <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-emerald-400 to-emerald-500 rounded-full transition-all duration-700"
                        style={{ width: `${getPaymentProgress(summary.fret.paid_amount, summary.fret.total_amount)}%` }}
                      />
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-gray-600">A payer</span>
                      <span className="font-bold text-orange-600">{formatCurrency(summary.fret.unpaid_amount)}</span>
                    </div>
                  </div>
                  <div className="pt-3 border-t border-gray-100 text-center">
                    <p className="text-xs text-gray-400">
                      {summary.fret.paid_count} / {summary.fret.total_count} factures payees
                    </p>
                  </div>
                </div>
              </div>

              {/* DDQ Card */}
              <div className="bg-white rounded-2xl border-2 border-amber-100 overflow-hidden">
                <div className="px-5 py-4 bg-gradient-to-r from-amber-50 to-white border-b border-amber-100">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-xl bg-amber-100 flex items-center justify-center">
                        <svg className="w-5 h-5 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" />
                        </svg>
                      </div>
                      <div>
                        <h3 className="font-bold text-gray-900">DDQ</h3>
                        <p className="text-xs text-gray-500">Droit de quai</p>
                      </div>
                    </div>
                    <span className="text-xs font-medium text-amber-600 bg-amber-100 px-2 py-1 rounded-full">
                      {summary.fddq.total_count} factures
                    </span>
                  </div>
                </div>
                <div className="p-5 space-y-4">
                  <div className="text-center">
                    <p className="text-3xl font-black text-gray-900">{formatCurrency(summary.fddq.total_amount)}</p>
                  </div>
                  <div className="space-y-3">
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-gray-600">Paye</span>
                      <span className="font-bold text-emerald-600">{formatCurrency(summary.fddq.paid_amount)}</span>
                    </div>
                    <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-emerald-400 to-emerald-500 rounded-full transition-all duration-700"
                        style={{ width: `${getPaymentProgress(summary.fddq.paid_amount, summary.fddq.total_amount)}%` }}
                      />
                    </div>
                    <div className="flex justify-between items-center">
                      <span className="text-sm text-gray-600">A payer</span>
                      <span className="font-bold text-orange-600">{formatCurrency(summary.fddq.unpaid_amount)}</span>
                    </div>
                  </div>
                  <div className="pt-3 border-t border-gray-100 text-center">
                    <p className="text-xs text-gray-400">
                      {summary.fddq.paid_count} / {summary.fddq.total_count} factures payees
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Export Section */}
          {can('export') && (
          <div className="bg-white rounded-2xl border-2 border-gray-100 overflow-hidden">
            <div className="px-5 py-4 border-b border-gray-100">
              <h3 className="font-bold text-gray-900 flex items-center gap-2">
                <svg className="w-5 h-5 text-gray-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                </svg>
                Exporter les donnees
              </h3>
            </div>
            <div className="p-5">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <a
                  href={getExportUrl('fret', { year: selectedYear, month: selectedMonth })}
                  className="flex items-center justify-center gap-2 px-4 py-3 bg-blue-50 text-blue-700 rounded-xl text-sm font-medium hover:bg-blue-100 transition-colors"
                  download
                >
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                  </svg>
                  Export FRET
                </a>
                <a
                  href={getExportUrl('fddq', { year: selectedYear, month: selectedMonth })}
                  className="flex items-center justify-center gap-2 px-4 py-3 bg-amber-50 text-amber-700 rounded-xl text-sm font-medium hover:bg-amber-100 transition-colors"
                  download
                >
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" />
                  </svg>
                  Export DDQ
                </a>
                <a
                  href={getExportUrl('all', { year: selectedYear, month: selectedMonth })}
                  className="flex items-center justify-center gap-2 px-4 py-3 bg-dhl-red text-white rounded-xl text-sm font-medium hover:bg-red-700 transition-colors"
                  download
                >
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                  </svg>
                  Export Complet
                </a>
              </div>
              <p className="text-xs text-gray-400 mt-4 text-center">
                Format CSV compatible Excel et logiciels comptables
              </p>
            </div>
          </div>
          )}
        </div>
      )}

      {/* Monthly Tab */}
      {activeTab === 'monthly' && (
        <div className="space-y-6">
          {/* Monthly Chart */}
          {monthly && (
            <div className="bg-white rounded-2xl border-2 border-gray-100 overflow-hidden">
              <div className="px-5 py-4 border-b border-gray-100">
                <h3 className="font-bold text-gray-900">
                  Evolution mensuelle {periodType === 'season'
                    ? `Sept ${selectedSeason} - Aout ${selectedSeason + 1}`
                    : selectedYear
                  }
                </h3>
              </div>
              <div className="p-5">
                <div className="overflow-x-auto">
                  <div className="min-w-[600px]">
                    {/* Chart */}
                    <div className="flex items-end justify-between gap-2 h-52">
                      {monthly.months.map((m, i) => {
                        const height = maxMonthlyAmount > 0 ? (m.combined_total / maxMonthlyAmount) * 100 : 0
                        const paidHeight = maxMonthlyAmount > 0 ? (m.combined_paid / maxMonthlyAmount) * 100 : 0
                        const monthLabel = periodType === 'season'
                          ? SEASON_MONTHS[i]?.slice(0, 3)
                          : MONTHS[i]?.slice(0, 3)
                        const isCurrentMonth = periodType === 'season'
                          ? (m.year === currentYear && m.month === currentMonth)
                          : (selectedYear === currentYear && i + 1 === currentMonth)

                        return (
                          <div
                            key={i}
                            className="flex-1 flex flex-col items-center cursor-pointer group"
                            onClick={() => periodType === 'year' && setSelectedMonth(i + 1)}
                          >
                            <div className="w-full relative h-44 flex items-end justify-center">
                              {/* Total bar */}
                              <div
                                className="absolute bottom-0 left-1 right-1 bg-gray-200 rounded-t-lg transition-all duration-500 group-hover:bg-gray-300"
                                style={{ height: `${height}%`, minHeight: m.combined_total > 0 ? '4px' : '0' }}
                              />
                              {/* Paid bar */}
                              <div
                                className="absolute bottom-0 left-1 right-1 bg-gradient-to-t from-emerald-500 to-emerald-400 rounded-t-lg transition-all duration-500"
                                style={{ height: `${paidHeight}%`, minHeight: m.combined_paid > 0 ? '4px' : '0' }}
                              />
                              {/* Amount tooltip on hover */}
                              <div className="absolute -top-8 left-1/2 -translate-x-1/2 bg-gray-900 text-white text-xs px-2 py-1 rounded opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap z-10">
                                {formatCurrency(m.combined_total)}
                              </div>
                            </div>
                            <span className={`text-xs mt-2 font-medium transition-colors ${
                              isCurrentMonth
                                ? 'text-dhl-red font-bold'
                                : periodType === 'year' && selectedMonth === i + 1
                                  ? 'text-dhl-red'
                                  : 'text-gray-500 group-hover:text-gray-700'
                            }`}>
                              {monthLabel}
                            </span>
                          </div>
                        )
                      })}
                    </div>
                    {/* Legend */}
                    <div className="flex justify-center gap-6 mt-6">
                      <span className="flex items-center gap-2 text-sm text-gray-600">
                        <span className="w-4 h-4 bg-gray-200 rounded" /> Total
                      </span>
                      <span className="flex items-center gap-2 text-sm text-gray-600">
                        <span className="w-4 h-4 bg-gradient-to-t from-emerald-500 to-emerald-400 rounded" /> Paye
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Monthly Table */}
          {monthly && (
            <div className="bg-white rounded-2xl border-2 border-gray-100 overflow-hidden">
              <div className="px-5 py-4 border-b border-gray-100">
                <h3 className="font-bold text-gray-900">
                  Detail mensuel {periodType === 'season'
                    ? `Sept ${selectedSeason} - Aout ${selectedSeason + 1}`
                    : selectedYear
                  }
                </h3>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-gray-100 bg-gray-50/50">
                      <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Mois</th>
                      <th className="text-right text-xs font-bold text-blue-600 uppercase tracking-wider px-5 py-3">FRET</th>
                      <th className="text-right text-xs font-bold text-amber-600 uppercase tracking-wider px-5 py-3">DDQ</th>
                      <th className="text-right text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Total</th>
                      <th className="text-right text-xs font-bold text-emerald-600 uppercase tracking-wider px-5 py-3">Paye</th>
                      <th className="text-right text-xs font-bold text-orange-600 uppercase tracking-wider px-5 py-3">A payer</th>
                      <th className="text-center text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Progres</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {monthly.months.map((m, i) => {
                      const unpaid = m.combined_total - m.combined_paid
                      const progress = getPaymentProgress(m.combined_paid, m.combined_total)
                      const isCurrentMonth = periodType === 'season'
                        ? (m.year === currentYear && m.month === currentMonth)
                        : (selectedYear === currentYear && i + 1 === currentMonth)
                      const monthLabel = periodType === 'season'
                        ? `${SEASON_MONTHS[i]} ${m.year}`
                        : MONTHS[i]

                      return (
                        <tr
                          key={i}
                          className={`hover:bg-gray-50/70 transition-colors ${
                            isCurrentMonth ? 'bg-dhl-yellow/10' : ''
                          } ${periodType === 'year' ? 'cursor-pointer' : ''}`}
                          onClick={() => periodType === 'year' && setSelectedMonth(i + 1)}
                        >
                          <td className="px-5 py-4 font-medium text-gray-900">
                            {monthLabel}
                            {isCurrentMonth && (
                              <span className="ml-2 text-xs text-dhl-red font-bold bg-dhl-yellow/30 px-2 py-0.5 rounded-full">
                                Actuel
                              </span>
                            )}
                          </td>
                          <td className="px-5 py-4 text-right text-blue-600 font-medium">{formatCurrency(m.fret_total)}</td>
                          <td className="px-5 py-4 text-right text-amber-600 font-medium">{formatCurrency(m.fddq_total)}</td>
                          <td className="px-5 py-4 text-right font-bold text-gray-900">{formatCurrency(m.combined_total)}</td>
                          <td className="px-5 py-4 text-right text-emerald-600 font-medium">{formatCurrency(m.combined_paid)}</td>
                          <td className="px-5 py-4 text-right text-orange-600 font-medium">{formatCurrency(unpaid)}</td>
                          <td className="px-5 py-4">
                            <div className="flex items-center justify-center gap-2">
                              <div className="w-16 h-2 bg-gray-100 rounded-full overflow-hidden">
                                <div
                                  className="h-full bg-gradient-to-r from-emerald-400 to-emerald-500 rounded-full transition-all duration-500"
                                  style={{ width: `${progress}%` }}
                                />
                              </div>
                              <span className="text-xs text-gray-500 w-8 tabular-nums">{progress}%</span>
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                  <tfoot className="bg-gray-50 font-bold">
                    <tr>
                      <td className="px-5 py-4 text-gray-900">
                        Total {periodType === 'season' ? `Saison ${selectedSeason}` : selectedYear}
                      </td>
                      <td className="px-5 py-4 text-right text-blue-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.fret_total, 0))}
                      </td>
                      <td className="px-5 py-4 text-right text-amber-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.fddq_total, 0))}
                      </td>
                      <td className="px-5 py-4 text-right text-gray-900">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.combined_total, 0))}
                      </td>
                      <td className="px-5 py-4 text-right text-emerald-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + m.combined_paid, 0))}
                      </td>
                      <td className="px-5 py-4 text-right text-orange-600">
                        {formatCurrency(monthly.months.reduce((sum, m) => sum + (m.combined_total - m.combined_paid), 0))}
                      </td>
                      <td className="px-5 py-4 text-center text-gray-600">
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
        </div>
      )}

      {/* Overdue Tab */}
      {activeTab === 'overdue' && (
        <div className="space-y-6">
          {/* Overdue Summary Cards */}
          {overdue && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
              <div className="bg-white rounded-2xl border-2 border-red-200 p-5">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-red-600 uppercase tracking-wider">Total en retard</span>
                    <p className="text-2xl font-black text-red-600 mt-2">{formatCurrency(overdue.total_overdue_amount)}</p>
                  </div>
                  <div className="w-10 h-10 rounded-xl bg-red-100 flex items-center justify-center">
                    <svg className="w-5 h-5 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  </div>
                </div>
              </div>

              <div className="bg-white rounded-2xl border-2 border-gray-100 p-5">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-gray-500 uppercase tracking-wider">Nb factures</span>
                    <p className="text-2xl font-black text-gray-900 mt-2">{overdue.total_overdue_count}</p>
                  </div>
                  <div className="w-10 h-10 rounded-xl bg-gray-100 flex items-center justify-center">
                    <svg className="w-5 h-5 text-gray-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                    </svg>
                  </div>
                </div>
              </div>

              <div className="bg-white rounded-2xl border-2 border-blue-100 p-5">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-blue-600 uppercase tracking-wider">FRET en retard</span>
                    <p className="text-2xl font-black text-blue-600 mt-2">{overdue.fret?.length || 0}</p>
                  </div>
                  <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center">
                    <svg className="w-5 h-5 text-blue-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                    </svg>
                  </div>
                </div>
              </div>

              <div className="bg-white rounded-2xl border-2 border-amber-100 p-5">
                <div className="flex items-start justify-between">
                  <div>
                    <span className="text-xs font-bold text-amber-600 uppercase tracking-wider">DDQ en retard</span>
                    <p className="text-2xl font-black text-amber-600 mt-2">{overdue.fddq?.length || 0}</p>
                  </div>
                  <div className="w-10 h-10 rounded-xl bg-amber-50 flex items-center justify-center">
                    <svg className="w-5 h-5 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2" />
                    </svg>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Overdue List */}
          {overdue && overdue.total_overdue_count > 0 ? (
            <div className="bg-white rounded-2xl border-2 border-red-200 overflow-hidden">
              <div className="px-5 py-4 bg-gradient-to-r from-red-50 to-white border-b border-red-100">
                <h3 className="font-bold text-red-900 flex items-center gap-2">
                  <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                  </svg>
                  Factures en retard de paiement
                </h3>
              </div>

              {/* Mobile Card View */}
              <div className="md:hidden divide-y divide-gray-100">
                {[...overdue.fret, ...overdue.fddq]
                  .sort((a, b) => b.days_overdue - a.days_overdue)
                  .map((inv, i) => {
                    const urgency = getOverdueUrgency(inv.days_overdue)
                    const isFddq = !!inv.awb_number

                    return (
                      <div key={i} className="p-4 space-y-3">
                        <div className="flex justify-between items-start">
                          <div className="flex items-center gap-2">
                            <span className={`text-xs px-2 py-1 rounded-lg font-bold ${
                              isFddq ? 'bg-amber-100 text-amber-700' : 'bg-blue-100 text-blue-700'
                            }`}>
                              {isFddq ? 'DDQ' : 'FRET'}
                            </span>
                            <InvoiceLink
                              invoiceNumber={inv.invoice_number}
                              invoiceId={inv.id}
                              type={isFddq ? 'fddq' : 'fret'}
                            />
                          </div>
                          <span className={`text-xs px-2.5 py-1 rounded-full font-bold ${urgency.bg} ${urgency.text}`}>
                            {inv.days_overdue}j retard
                          </span>
                        </div>

                        {inv.awb_number && (
                          <div className="text-sm text-gray-500">
                            AWB: <AWBLink awbNumber={inv.awb_number} size="sm" />
                          </div>
                        )}

                        <div className="flex justify-between items-center">
                          <span className="text-sm text-gray-500">
                            Echeance: {formatDate(inv.due_date)}
                          </span>
                          <div className="flex items-center gap-3">
                            <span className="font-bold text-lg">{formatCurrency(inv.amount)}</span>
                            <button
                              onClick={() => openPdf(
                                isFddq ? getFddqPdfUrl(inv.id) : getFretPdfUrl(inv.id),
                                inv.invoice_number + '.pdf'
                              )}
                              className="text-dhl-red hover:text-red-700 font-medium text-sm"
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
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-red-100 bg-red-50/50">
                      <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Type</th>
                      <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Facture</th>
                      <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">AWB</th>
                      <th className="text-right text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Montant</th>
                      <th className="text-left text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Echeance</th>
                      <th className="text-center text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Retard</th>
                      <th className="text-center text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Urgence</th>
                      <th className="text-center text-xs font-bold text-gray-500 uppercase tracking-wider px-5 py-3">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-100">
                    {[...overdue.fret, ...overdue.fddq]
                      .sort((a, b) => b.days_overdue - a.days_overdue)
                      .map((inv, i) => {
                        const urgency = getOverdueUrgency(inv.days_overdue)
                        const isFddq = !!inv.awb_number

                        return (
                          <tr key={i} className="hover:bg-red-50/50 transition-colors">
                            <td className="px-5 py-4">
                              <span className={`text-xs px-2.5 py-1 rounded-lg font-bold ${
                                isFddq ? 'bg-amber-100 text-amber-700' : 'bg-blue-100 text-blue-700'
                              }`}>
                                {isFddq ? 'DDQ' : 'FRET'}
                              </span>
                            </td>
                            <td className="px-5 py-4">
                              <InvoiceLink
                                invoiceNumber={inv.invoice_number}
                                invoiceId={inv.id}
                                type={isFddq ? 'fddq' : 'fret'}
                              />
                            </td>
                            <td className="px-5 py-4">
                              {inv.awb_number ? (
                                <AWBLink awbNumber={inv.awb_number} size="sm" />
                              ) : (
                                <span className="text-gray-400">-</span>
                              )}
                            </td>
                            <td className="px-5 py-4 text-right font-bold text-gray-900">{formatCurrency(inv.amount)}</td>
                            <td className="px-5 py-4 text-gray-600">{formatDate(inv.due_date)}</td>
                            <td className="px-5 py-4 text-center">
                              <span className="text-red-600 font-bold">{inv.days_overdue}j</span>
                            </td>
                            <td className="px-5 py-4 text-center">
                              <span className={`text-xs px-2.5 py-1 rounded-full font-bold ${urgency.bg} ${urgency.text}`}>
                                {urgency.label}
                              </span>
                            </td>
                            <td className="px-5 py-4 text-center">
                              <button
                                onClick={() => openPdf(
                                  isFddq ? getFddqPdfUrl(inv.id) : getFretPdfUrl(inv.id),
                                  inv.invoice_number + '.pdf'
                                )}
                                className="inline-flex items-center gap-1 text-dhl-red hover:text-red-700 font-medium text-sm"
                              >
                                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                                </svg>
                                Voir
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
            <div className="bg-white rounded-2xl border-2 border-emerald-100 p-12 text-center">
              <div className="w-16 h-16 rounded-2xl bg-emerald-100 flex items-center justify-center mx-auto mb-4">
                <svg className="w-8 h-8 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
              </div>
              <h3 className="text-lg font-bold text-gray-900 mb-1">Aucune facture en retard</h3>
              <p className="text-gray-500">Toutes les factures sont a jour</p>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default Accounting
