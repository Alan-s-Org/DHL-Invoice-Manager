import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  fetchAllInvoices, getFretPdfUrl, getFddqPdfUrl, getPaymentUrl, getOverduePaymentUrl, refreshPaymentStatus,
} from '../api'
import { formatCurrency, formatDate, isOverdue } from '../lib/utils'
import { goToPayment } from '../lib/payment'
import PdfViewerModal from './PdfViewerModal'
import AWBLink from './AWBLink'
import PayAllDialog from './PayAllDialog'
import InvoiceDetail from './InvoiceDetail'
import FddqInvoiceDetail from './FddqInvoiceDetail'

const TABS = [
  ['unpaid', 'À payer'],
  ['overdue', 'En retard'],
  ['paid', 'Payées'],
  ['all', 'Toutes'],
]

const STATUS_BADGE = {
  paid: ['Payée', 'bg-emerald-100 text-emerald-800'],
  overdue: ['En retard', 'bg-red-100 text-red-800'],
  unpaid: ['À payer', 'bg-amber-100 text-amber-900'],
}

const pdfUrl = (inv) => (inv.type === 'fret' ? getFretPdfUrl(inv.id) : getFddqPdfUrl(inv.id))

function statusOf(inv) {
  if (inv.status === 'paid') return 'paid'
  if (inv.due_date && isOverdue(inv.due_date) && !inv.is_credit_note) return 'overdue'
  return 'unpaid'
}

function Chip({ active, onClick, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active ? 'true' : 'false'}
      className={`shrink-0 whitespace-nowrap h-8 px-3 rounded-full text-sm font-medium border transition-colors ${
        active ? 'bg-gray-900 text-white border-gray-900' : 'bg-white text-gray-700 border-gray-200 hover:border-gray-300'
      }`}
    >
      {children}
    </button>
  )
}

function DetailPanel({ type, id, onClose }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <>
      <div className="fixed inset-0 z-40 bg-gray-900/20 hidden lg:block no-print" onClick={onClose} />
      <aside
        aria-label="Détail de la facture"
        className="fixed z-50 inset-0 lg:inset-y-0 lg:left-auto lg:right-0 lg:w-[620px] bg-gray-50 lg:border-l border-gray-200 shadow-2xl overflow-y-auto"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between gap-3 bg-white border-b border-gray-200 px-4 py-2 no-print">
          <span className="text-sm font-medium text-gray-600">{type === 'fret' ? 'Facture FRET' : 'Facture DDQ'}</span>
          <button onClick={onClose} className="h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">
            Fermer
          </button>
        </div>
        <div className="p-4">
          {type === 'fret'
            ? <InvoiceDetail key={`fret-${id}`} id={id} onClose={onClose} />
            : <FddqInvoiceDetail key={`fddq-${id}`} id={id} onClose={onClose} />}
        </div>
      </aside>
    </>
  )
}

/**
 * Factures: every FRET and DDQ invoice in one list. Status tabs with counts,
 * instant search, filter chips, and a side panel for the detail, so the list
 * keeps its place. /invoices/:type/:id opens the panel (shareable URL).
 */
function AllInvoices() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { type: panelType, id: panelId } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()

  const status = searchParams.get('status') || 'unpaid'
  const type = searchParams.get('type') || ''
  const flag = searchParams.get('flag') || ''
  const fromDate = searchParams.get('from_date') || ''
  const toDate = searchParams.get('to_date') || ''
  const urlSearch = searchParams.get('search') || ''

  const [search, setSearch] = useState(urlSearch)
  const [showDates, setShowDates] = useState(Boolean(fromDate || toDate))
  const [pdfModal, setPdfModal] = useState({ isOpen: false, url: '', title: '' })
  const [payingKey, setPayingKey] = useState(null)
  const [confirmAll, setConfirmAll] = useState(false)
  const [error, setError] = useState(null)

  // Functional update: a debounced search that fires after a tab or filter
  // click applies to the latest URL instead of reverting that click
  const setParam = (key, value) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value) next.set(key, value)
      else next.delete(key)
      return next
    }, { replace: key === 'search' })
  }

  // Instant search: the URL follows the field after a short pause
  useEffect(() => {
    if (search === urlSearch) return
    const t = setTimeout(() => setParam('search', search.trim()), 300)
    return () => clearTimeout(t)
  }, [search]) // eslint-disable-line react-hooks/exhaustive-deps

  // Refresh payment status from Odoo on mount and when the window regains focus
  useEffect(() => {
    const doRefresh = () => {
      refreshPaymentStatus()
        .then((res) => {
          if (res.updated?.length > 0) {
            queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
            queryClient.invalidateQueries({ queryKey: ['home'] })
          }
        })
        .catch(() => {})
    }
    doRefresh()
    window.addEventListener('focus', doRefresh)
    return () => window.removeEventListener('focus', doRefresh)
  }, [queryClient])

  const params = {
    status: status === 'all' ? undefined : status,
    type: type || undefined,
    flag: flag || undefined,
    search: urlSearch || undefined,
    from_date: fromDate || undefined,
    to_date: toDate || undefined,
    limit: 500,
  }
  const { data, isLoading, error: listError, refetch, isFetching } = useQuery({
    queryKey: ['all-invoices', params],
    queryFn: () => fetchAllInvoices(params),
    placeholderData: (prev) => prev,
  })

  const { data: overdueData } = useQuery({
    queryKey: ['all-invoices', { status: 'overdue', limit: 500 }],
    queryFn: () => fetchAllInvoices({ status: 'overdue', limit: 500 }),
  })
  const overdueItems = useMemo(() => (overdueData?.invoices || []).map((inv) => ({
    invoice_type: inv.type,
    id: inv.id,
    invoice_number: inv.invoice_number,
    amount: inv.amount_eur ?? inv.amount,
    days_overdue: Math.max(0, Math.floor((Date.now() - new Date(`${inv.due_date}T00:00:00`)) / 86400000)),
  })), [overdueData])
  const overdueTotal = overdueItems.reduce((s, i) => s + (i.amount || 0), 0)

  const payAll = useMutation({
    mutationFn: getOverduePaymentUrl,
    onSuccess: (result) => {
      if (!goToPayment(result)) {
        setConfirmAll(false)
        setError('Odoo n’a pas renvoyé de lien de paiement groupé.')
      }
    },
    onError: (e) => {
      setConfirmAll(false)
      setError(`Paiement groupé impossible : ${e.message}`)
    },
  })

  const payOne = async (inv) => {
    const key = `${inv.type}-${inv.id}`
    setError(null)
    setPayingKey(key)
    try {
      if (!goToPayment(await getPaymentUrl(inv.type, inv.id))) {
        throw new Error('Odoo n’a pas renvoyé de lien de paiement.')
      }
    } catch (e) {
      setError(`Paiement de ${inv.invoice_number} impossible : ${e.message}`)
      setPayingKey(null)
    }
  }

  const openInvoice = (inv) => navigate({ pathname: `/invoices/${inv.type}/${inv.id}`, search: searchParams.toString() })
  const closePanel = () => navigate({ pathname: '/invoices', search: searchParams.toString() })

  const counts = data?.status_counts || {}
  const flags = data?.flag_counts || {}
  const totals = data?.totals || { total: 0, paid: 0, unpaid: 0 }
  const invoices = data?.invoices || []
  const tabLabel = TABS.find(([k]) => k === status)?.[1] || 'Toutes'

  return (
    <>
      <div className="space-y-4">
        <PdfViewerModal
          isOpen={pdfModal.isOpen}
          onClose={() => setPdfModal({ isOpen: false, url: '', title: '' })}
          pdfUrl={pdfModal.url}
          title={pdfModal.title}
        />

        {/* Print header - only visible when printing */}
        <div className="print-header hidden">
          <h1>DHL - Factures · {tabLabel}</h1>
          <p>
            Imprimé le {new Date().toLocaleDateString('fr-FR')}
            {type ? ` | Type : ${type === 'fret' ? 'FRET' : 'DDQ'}` : ''}
            {fromDate ? ` | Du ${formatDate(fromDate)}` : ''}
            {toDate ? ` | Au ${formatDate(toDate)}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 no-print">
          <h1 className="text-2xl font-bold text-gray-900">Factures</h1>
          <div className="flex items-center gap-2">
            {overdueItems.length > 0 && (
              <button onClick={() => setConfirmAll(true)} className="h-10 px-4 rounded-lg bg-dhl-red text-white text-sm font-semibold">
                Payer le retard · {formatCurrency(overdueTotal)}
              </button>
            )}
            <button onClick={() => window.print()} className="hidden md:inline-flex items-center h-10 px-3 rounded-lg border border-gray-200 bg-white text-sm font-medium hover:bg-gray-50">
              Imprimer
            </button>
          </div>
        </div>

        {error && (
          <div role="alert" className="flex items-start justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 no-print">
            <span>{error}</span>
            <button onClick={() => setError(null)} className="font-medium underline">OK</button>
          </div>
        )}

        {/* Status tabs */}
        <div role="tablist" aria-label="Statut" className="flex gap-1 overflow-x-auto border-b border-gray-200 no-print">
          {TABS.map(([key, label]) => (
            <button
              key={key}
              role="tab"
              aria-selected={status === key ? 'true' : 'false'}
              onClick={() => setParam('status', key === 'unpaid' ? '' : key)}
              className={`flex items-center gap-2 px-3 py-2 -mb-px border-b-2 text-sm font-medium whitespace-nowrap ${
                status === key ? 'border-dhl-red text-gray-900' : 'border-transparent text-gray-500 hover:text-gray-800'
              }`}
            >
              {label}
              {counts[key] !== undefined && (
                <span className={`text-xs rounded-full px-2 py-0.5 tabular-nums ${
                  key === 'overdue' && counts[key] > 0 ? 'bg-red-100 text-red-800' : 'bg-gray-100 text-gray-600'
                }`}>
                  {counts[key]}
                </span>
              )}
            </button>
          ))}
        </div>

        {/* Search and filters */}
        <div className="flex flex-wrap items-center gap-2 no-print">
          <label className="relative flex-1 min-w-[14rem]">
            <span className="sr-only">Rechercher</span>
            <svg className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" />
            </svg>
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Numéro, AWB, client…"
              className="w-full h-10 pl-9 pr-3 rounded-lg border border-gray-200 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-dhl-red/20"
            />
          </label>
          <div className="flex gap-2 overflow-x-auto -mx-3 px-3 md:mx-0 md:px-0 pb-1 md:pb-0 w-full md:w-auto">
          <Chip active={!type && !flag} onClick={() => { const n = new URLSearchParams(searchParams); n.delete('type'); n.delete('flag'); setSearchParams(n) }}>Tous types</Chip>
          <Chip active={type === 'fret'} onClick={() => setParam('type', type === 'fret' ? '' : 'fret')}>FRET</Chip>
          <Chip active={type === 'fddq'} onClick={() => setParam('type', type === 'fddq' ? '' : 'fddq')}>DDQ</Chip>
          {(flags.orphan > 0 || flag === 'orphan') && (
            <Chip active={flag === 'orphan'} onClick={() => setParam('flag', flag === 'orphan' ? '' : 'orphan')}>Orphelines · {flags.orphan}</Chip>
          )}
          {(flags.standalone > 0 || flag === 'standalone') && (
            <Chip active={flag === 'standalone'} onClick={() => setParam('flag', flag === 'standalone' ? '' : 'standalone')}>DDQ seules · {flags.standalone}</Chip>
          )}
          <Chip active={showDates || Boolean(fromDate || toDate)} onClick={() => setShowDates(!showDates)}>Dates</Chip>
          </div>
        </div>
        {showDates && (
          <div className="flex flex-wrap items-center gap-2 text-sm no-print">
            <label className="flex items-center gap-2">Du
              <input type="date" value={fromDate} onChange={(e) => setParam('from_date', e.target.value)} className="h-9 px-2 rounded-lg border border-gray-200" />
            </label>
            <label className="flex items-center gap-2">au
              <input type="date" value={toDate} onChange={(e) => setParam('to_date', e.target.value)} className="h-9 px-2 rounded-lg border border-gray-200" />
            </label>
            {(fromDate || toDate) && (
              <button onClick={() => { const n = new URLSearchParams(searchParams); n.delete('from_date'); n.delete('to_date'); setSearchParams(n) }} className="underline text-gray-600">
                Effacer
              </button>
            )}
          </div>
        )}

        {/* Result summary: computed by the server over every matching invoice */}
        {data && (
          <p className="text-sm text-gray-600">
            {data.total} résultat{data.total > 1 ? 's' : ''} · {formatCurrency(totals.total)}
            {status === 'all' && totals.unpaid > 0 && <> · dont {formatCurrency(totals.unpaid)} à payer</>}
          </p>
        )}

        {isLoading && !data && (
          <div className="space-y-2" aria-busy="true">
            {[0, 1, 2, 3, 4].map((i) => <div key={i} className="h-14 rounded-xl bg-gray-200 animate-pulse" />)}
          </div>
        )}

        {!data && listError && !isLoading && (
          <div role="alert" className="rounded-2xl border border-red-200 bg-white p-6 text-center">
            <p className="font-medium text-gray-900">Impossible de charger les factures.</p>
            <p className="mt-1 text-sm text-gray-500">{listError.message}</p>
            <button onClick={() => refetch()} disabled={isFetching} className="mt-4 h-10 px-4 rounded-lg bg-gray-900 text-white text-sm font-semibold disabled:opacity-60">
              {isFetching ? 'Nouvel essai…' : 'Réessayer'}
            </button>
          </div>
        )}

        {data && invoices.length === 0 && (
          <div className="rounded-2xl border border-gray-200 bg-white p-8 text-center text-sm text-gray-500">
            {urlSearch ? `Aucune facture ne correspond à « ${urlSearch} ».` : 'Aucune facture dans cet onglet.'}
          </div>
        )}

        {invoices.length > 0 && (
          <div className="rounded-2xl border border-gray-200 bg-white overflow-hidden">
            {/* Desktop table */}
            <table className="hidden md:table w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs font-semibold text-gray-500">
                <tr>
                  <th className="px-4 py-2">Échéance</th>
                  <th className="px-4 py-2">Facture</th>
                  <th className="px-4 py-2">AWB</th>
                  <th className="px-4 py-2 text-right">Montant</th>
                  <th className="px-4 py-2">Statut</th>
                  <th className="px-4 py-2 no-print"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {invoices.map((inv) => {
                  const st = statusOf(inv)
                  const key = `${inv.type}-${inv.id}`
                  const selected = panelType === inv.type && String(panelId) === String(inv.id)
                  return (
                    <tr
                      key={key}
                      onClick={() => openInvoice(inv)}
                      className={`cursor-pointer ${selected ? 'bg-amber-50' : 'hover:bg-gray-50'}`}
                    >
                      <td className={`px-4 py-3 whitespace-nowrap ${st === 'overdue' ? 'text-red-700 font-medium' : 'text-gray-600'}`}>
                        {formatDate(inv.due_date || inv.invoice_date)}
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-gray-900">{inv.invoice_number}</div>
                        <div className="text-xs text-gray-500">
                          {inv.type === 'fret' ? 'FRET' : 'DDQ'}
                          {inv.is_credit_note && ' · avoir'}
                          {inv.is_orphan && ' · orpheline'}
                          {inv.standalone && ' · DDQ seule'}
                          {inv.partner_name && ` · ${inv.partner_name}`}
                        </div>
                      </td>
                      <td className="px-4 py-3" onClick={(e) => e.stopPropagation()}>
                        {inv.awb_numbers?.length > 0 ? (
                          <div className="flex flex-wrap gap-1 max-w-[220px]">
                            {inv.awb_numbers.slice(0, 2).map((awb) => <AWBLink key={awb} awbNumber={awb} size="sm" />)}
                            {inv.awb_numbers.length > 2 && (
                              <span className="text-xs text-gray-500" title={inv.awb_numbers.slice(2).join(', ')}>+{inv.awb_numbers.length - 2}</span>
                            )}
                          </div>
                        ) : <span className="text-gray-400">-</span>}
                      </td>
                      <td className="px-4 py-3 text-right font-semibold tabular-nums whitespace-nowrap">
                        {formatCurrency(inv.amount_eur ?? inv.amount)}
                      </td>
                      <td className="px-4 py-3">
                        <span className={`text-xs font-semibold rounded-md px-2 py-1 whitespace-nowrap ${STATUS_BADGE[st][1]}`}>{STATUS_BADGE[st][0]}</span>
                      </td>
                      <td className="px-4 py-3 no-print" onClick={(e) => e.stopPropagation()}>
                        <div className="flex justify-end gap-2">
                          {inv.odoo_id && inv.status !== 'paid' && (
                            <button
                              onClick={() => payOne(inv)}
                              disabled={payingKey === key}
                              className="h-8 px-3 rounded-lg bg-dhl-red text-white text-xs font-semibold disabled:opacity-60"
                            >
                              {payingKey === key ? '…' : 'Payer'}
                            </button>
                          )}
                          <button
                            onClick={() => setPdfModal({ isOpen: true, url: pdfUrl(inv), title: `${inv.invoice_number}.pdf` })}
                            className="h-8 px-3 rounded-lg border border-gray-200 text-xs font-medium hover:bg-gray-50"
                          >
                            PDF
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>

            {/* Mobile list */}
            <ul className="md:hidden divide-y divide-gray-100">
              {invoices.map((inv) => {
                const st = statusOf(inv)
                const key = `${inv.type}-${inv.id}`
                return (
                  <li key={key} className="flex items-center gap-3 px-4 py-3" onClick={() => openInvoice(inv)}>
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold text-gray-900">{inv.invoice_number}</div>
                      <div className="text-xs text-gray-500 truncate">
                        {inv.type === 'fret' ? 'FRET' : 'DDQ'}
                        {inv.awb_number && ` · AWB ${inv.awb_number}`}
                        {' · '}{formatDate(inv.due_date || inv.invoice_date)}
                      </div>
                    </div>
                    <div className="text-right">
                      <div className="font-semibold tabular-nums">{formatCurrency(inv.amount_eur ?? inv.amount)}</div>
                      <span className={`text-[11px] font-semibold rounded px-1.5 py-0.5 ${STATUS_BADGE[st][1]}`}>{STATUS_BADGE[st][0]}</span>
                    </div>
                  </li>
                )
              })}
            </ul>

            {data.total > invoices.length && (
              <p className="px-4 py-3 border-t border-gray-100 text-sm text-gray-500">
                {invoices.length} affichées sur {data.total}. Affine la recherche pour voir les autres.
              </p>
            )}
          </div>
        )}

      </div>

      {/* Outside the spaced container: a fixed element there would get its margin */}
      {panelType && panelId && <DetailPanel type={panelType} id={panelId} onClose={closePanel} />}

      {confirmAll && (
        <PayAllDialog
          items={overdueItems}
          // Server totals cover every overdue invoice, beyond the 500 listed
          total={overdueData?.totals?.unpaid ?? overdueTotal}
          count={overdueData?.total ?? overdueItems.length}
          pending={payAll.isPending}
          onCancel={() => setConfirmAll(false)}
          onConfirm={() => payAll.mutate()}
        />
      )}
    </>
  )
}

export default AllInvoices
