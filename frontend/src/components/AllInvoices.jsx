import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  fetchAllInvoices, fetchHome, getOverduePaymentUrl, refreshPaymentStatus,
} from '../api'
import { formatCurrency, formatDate, isOverdue } from '../lib/utils'
import { goToPayment, rememberPayment } from '../lib/payment'
import PayAllDialog from './PayAllDialog'
import InvoicePanel from './InvoicePanel'
import { toast } from '../lib/feedback'
import { Page, PageHead, Btn, Chip, Tabs, InvoiceTag, KindTag, Tag, MobileBar, IconBtn, SearchIcon, SearchField, cx, dayMonth, plural, useIsDesktop } from './ui/mk'

const TABS = [
  ['unpaid', 'À payer'],
  ['overdue', 'En retard'],
  ['paid', 'Payées'],
  ['all', 'Toutes'],
]

function statusOf(inv) {
  if (inv.status === 'paid') return 'paid'
  if (inv.due_date && isOverdue(inv.due_date) && !inv.is_credit_note) return 'overdue'
  return 'unpaid'
}

// Rows a group shows before "Voir les N autres DDQ"
const GROUP_PREVIEW = 4

/**
 * Groups the list by envoi: each FRET followed by the DDQ that share one of
 * its AWB (links come from the invoices, tracking is not needed). A linked
 * invoice that is not in the current tab still shows in its group, greyed,
 * so a DDQ is never seen without its FRET. With a type filter the list
 * stays flat.
 */
function groupInvoices(invoices, flat) {
  if (flat) return invoices.map((inv) => ({ key: `${inv.type}-${inv.id}`, lead: inv, children: [] }))
  const onPage = new Map(invoices.map((i) => [`${i.type}-${i.id}`, i]))
  const asDdq = (d) => onPage.get(`fddq-${d.id}`) || { ...d, type: 'fddq', ghost: true, awb_numbers: d.awb_number ? [d.awb_number] : [] }
  const asFret = (f) => onPage.get(`fret-${f.id}`) || { ...f, type: 'fret', ghost: true, awb_numbers: [], linked_ddq: [] }
  const byFret = new Map()
  const groups = []
  invoices.forEach((inv) => {
    if (inv.type === 'fret') {
      const children = (inv.linked_ddq || []).map(asDdq)
      const g = byFret.get(inv.id)
      if (g) {
        // Opened earlier by one of its DDQ: now the FRET itself is listed
        g.lead = inv
        g.children = children
      } else {
        const ng = { key: `fret-${inv.id}`, lead: inv, children }
        byFret.set(inv.id, ng)
        groups.push(ng)
      }
      return
    }
    const fret = inv.linked_fret?.[0]
    if (!fret) {
      groups.push({ key: `fddq-${inv.id}`, lead: inv, children: [] })
      return
    }
    const g = byFret.get(fret.id)
    if (g) {
      if (!g.children.some((c) => c.id === inv.id)) g.children.push(inv)
    } else {
      const ng = { key: `fret-${fret.id}`, lead: asFret(fret), children: [inv] }
      byFret.set(fret.id, ng)
      groups.push(ng)
    }
  })
  return groups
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
  const isDesktop = useIsDesktop()

  const status = searchParams.get('status') || 'unpaid'
  const type = searchParams.get('type') || ''
  const flag = searchParams.get('flag') || ''
  const fromDate = searchParams.get('from_date') || ''
  const toDate = searchParams.get('to_date') || ''
  const urlSearch = searchParams.get('search') || ''

  const [search, setSearch] = useState(urlSearch)
  const [showDates, setShowDates] = useState(Boolean(fromDate || toDate))
  const [confirmAll, setConfirmAll] = useState(false)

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
        toast.error('Odoo n’a pas renvoyé de lien de paiement groupé.')
      }
    },
    onError: (e) => {
      setConfirmAll(false)
      toast.error(`Paiement groupé impossible : ${e.message}`)
    },
  })

  const openInvoice = (inv) => navigate({ pathname: `/invoices/${inv.type}/${inv.id}`, search: searchParams.toString() })
  const closePanel = () => navigate({ pathname: '/invoices', search: searchParams.toString() })

  const counts = data?.status_counts || {}
  const flags = data?.flag_counts || {}
  const totals = data?.totals || { total: 0, paid: 0, unpaid: 0 }
  const invoices = data?.invoices || []
  const tabLabel = TABS.find(([k]) => k === status)?.[1] || 'Toutes'
  const groups = useMemo(() => groupInvoices(invoices, Boolean(type)), [invoices, type])
  const [expanded, setExpanded] = useState(() => new Set())
  const toggleGroup = (key) => setExpanded((prev) => {
    const next = new Set(prev)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  })
  const shownChildren = (g) => (expanded.has(g.key) ? g.children : g.children.slice(0, GROUP_PREVIEW))

  const filtered = Boolean(urlSearch || type || flag || fromDate || toDate)
  const clearFlags = () => setSearchParams((prev) => {
    const n = new URLSearchParams(prev)
    n.delete('type')
    n.delete('flag')
    return n
  })
  const clearDates = () => setSearchParams((prev) => {
    const n = new URLSearchParams(prev)
    n.delete('from_date')
    n.delete('to_date')
    return n
  })
  const amountOf = (inv) => inv.amount_eur ?? inv.amount
  // Second line under the number. In a group the DDQ line names its AWB,
  // the FRET line how many DDQ go with it and what the envoi costs in all.
  const subOf = (inv, group, short = false) => {
    const awbs = inv.awb_numbers || []
    const kids = group && group.lead === inv ? group.children : []
    const linkedFret = inv.type === 'fddq' && !group && inv.linked_fret?.length
      ? `FRET ${inv.linked_fret.map((f) => f.invoice_number).join(', ')}` : null
    return [
      inv.is_credit_note && 'Avoir',
      inv.type === 'fddq' && group && group.lead !== inv && (inv.awb_number || awbs[0]) && `AWB ${inv.awb_number || awbs[0]}`,
      kids.length > 0 && (short
        ? plural(kids.length, 'DDQ', 'DDQ')
        : `${plural(kids.length, 'DDQ associée', 'DDQ associées')} · envoi ${formatCurrency(kids.reduce((t, k) => t + (amountOf(k) || 0), amountOf(inv) || 0))}`),
      linkedFret,
      inv.standalone && 'DDQ seule',
      inv.ghost && (short ? 'autre onglet' : 'hors de cet onglet'),
      inv.currency && inv.currency !== 'EUR' && inv.currency,
    ].filter(Boolean).join(' · ')
  }

  // Exporter: the list as shown, in a CSV file (opens in Excel / Numbers)
  const exportCsv = () => {
    const cell = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`
    const rows = [['Type', 'Facture', 'Émise le', 'Échéance', 'AWB', 'Client', 'Montant EUR', 'Statut', 'Associée à']]
    invoices.forEach((inv) => rows.push([
      inv.type === 'fret' ? 'FRET' : 'DDQ', inv.invoice_number, inv.invoice_date, inv.due_date,
      (inv.awb_numbers?.length ? inv.awb_numbers : [inv.awb_number]).filter(Boolean).join(' '),
      inv.partner_name, String(amountOf(inv) ?? '').replace('.', ','), { paid: 'Payée', overdue: 'En retard', unpaid: 'À payer' }[statusOf(inv)],
      ((inv.type === 'fret' ? inv.linked_ddq : inv.linked_fret) || []).map((l) => l.invoice_number).join(' '),
    ]))
    const blob = new Blob(['﻿' + rows.map((r) => r.map(cell).join(';')).join('\r\n')], { type: 'text/csv;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `factures-${status}-${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  }

  const [mobileSearch, setMobileSearch] = useState(Boolean(urlSearch))
  const { data: home } = useQuery({ queryKey: ['home'], queryFn: fetchHome, enabled: !isDesktop })
  const payLate = overdueItems.length > 0 && (
    <span>Payer le retard · {formatCurrency(overdueData?.totals?.unpaid ?? overdueTotal)}</span>
  )

  const tabs = TABS.map(([key, label]) => ({
    value: key,
    label,
    count: key === 'unpaid' || key === 'overdue' ? counts[key] : undefined,
    tone: key === 'overdue' ? 'red' : undefined,
  }))

  return (
    <>
      <MobileBar
        title="Factures"
        sub={home ? `${home.to_pay.count} à payer · ${formatCurrency(home.to_pay.amount)}` : undefined}
        right={
          <IconBtn label="Rechercher" onClick={() => setMobileSearch((v) => !v)}>
            <SearchIcon className="w-5 h-5" />
          </IconBtn>
        }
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

      {/* Phone: status pills, search on demand, big pay button, card list */}
      <div className="md:hidden">
        <div className="px-4 pt-3 flex gap-2 overflow-x-auto no-scrollbar no-print">
          {[...TABS.map(([key, label]) => [key, counts[key] !== undefined && (key === 'unpaid' || key === 'overdue') ? `${label} · ${counts[key]}` : label]), ['orphan', 'Orphelines']].map(([key, label]) => {
            const on = key === 'orphan' ? flag === 'orphan' : status === key && flag !== 'orphan'
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() => (key === 'orphan'
                  ? setSearchParams((prev) => { const n = new URLSearchParams(prev); if (flag === 'orphan') n.delete('flag'); else { n.set('flag', 'orphan'); n.set('status', 'all') } return n })
                  : setSearchParams((prev) => { const n = new URLSearchParams(prev); n.delete('flag'); if (key === 'unpaid') n.delete('status'); else n.set('status', key); return n }))}
                className={cx('h-9 px-[14px] rounded-full border text-[13px] font-medium whitespace-nowrap shrink-0', on ? 'bg-gray-900 border-gray-900 text-white' : 'bg-white border-gray-200 text-gray-900')}
              >
                {label}
              </button>
            )
          })}
        </div>
        <div className="px-4 py-3 flex flex-col gap-3">
          {mobileSearch && (
            <SearchField value={search} onChange={setSearch} placeholder="Numéro, AWB, client…" className="h-11 rounded-[12px]" />
          )}
          {overdueItems.length > 0 && (status === 'unpaid' || status === 'overdue') && (
            <button type="button" onClick={() => setConfirmAll(true)} className="h-12 rounded-[12px] bg-dhl-red text-white text-[15px] font-semibold">
              {payLate}
            </button>
          )}
          {isLoading && !data && <div className="h-64 rounded-[14px] bg-gray-200 animate-pulse" aria-busy="true" />}
          {data && invoices.length === 0 && (
            <p className="m-0 rounded-[14px] border border-gray-200 bg-white p-6 text-center text-[14px] text-gray-500">
              {urlSearch ? `Aucune facture ne correspond à « ${urlSearch} ».` : 'Aucune facture dans cet onglet.'}
            </p>
          )}
          {invoices.length > 0 && (
            <ul className="m-0 p-0 list-none bg-white border border-gray-200 rounded-[14px] overflow-hidden">
              {groups.map((g) => {
                const rows = [g.lead, ...shownChildren(g)]
                const hidden = g.children.length - rows.length + 1
                return (
                  <li key={g.key} className="border-t border-gray-200 first:border-t-0">
                    {rows.map((inv) => {
                      const child = inv !== g.lead
                      const st = statusOf(inv)
                      const due = inv.due_date
                        ? `${st === 'overdue' ? 'échue le' : 'échéance'} ${dayMonth(inv.due_date)}`
                        : dayMonth(inv.invoice_date)
                      const sub = subOf(inv, g.children.length ? g : null, true)
                      return (
                        <button
                          key={`${inv.type}-${inv.id}`}
                          type="button"
                          onClick={() => openInvoice(inv)}
                          className={cx(
                            'w-full flex justify-between items-center gap-3 py-3 min-h-[44px] text-left',
                            child ? 'pl-7 pr-4 bg-[#FAF5FF] border-t border-[#EDE4F7] border-l-[3px] border-l-[#C084FC]' : 'px-4',
                            inv.ghost && 'opacity-60',
                          )}
                        >
                          <span className="flex flex-col gap-[3px] min-w-0">
                            <span className="flex items-center gap-2 min-w-0">
                              <KindTag type={inv.type} />
                              <span className="text-[15px] font-semibold truncate">{inv.invoice_number}</span>
                            </span>
                            <span className="text-[12px] text-gray-500 truncate">
                              {inv.is_orphan ? 'Sans FRET · ' : ''}{due}{sub ? ` · ${sub}` : ''}
                            </span>
                          </span>
                          <span className="flex flex-col items-end gap-1 shrink-0">
                            <span className="text-[15px] font-semibold tabular-nums">{formatCurrency(amountOf(inv))}</span>
                            <InvoiceTag status={st} />
                          </span>
                        </button>
                      )
                    })}
                    {g.children.length > GROUP_PREVIEW && (
                      <button type="button" onClick={() => toggleGroup(g.key)} className="w-full pl-7 pr-4 py-2 min-h-[44px] text-left text-[13px] font-medium text-[#7E22CE] bg-[#FAF5FF] border-t border-[#EDE4F7] border-l-[3px] border-l-[#C084FC]">
                        {hidden > 0 ? `Voir les ${plural(hidden, 'autre DDQ', 'autres DDQ')}` : 'Réduire'}
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          )}
        </div>
      </div>

      <Page tight className="hidden md:flex">
        <PageHead
          className="no-print"
          title="Factures"
          actions={status === 'overdue' && overdueItems.length > 0 ? (
            <Btn variant="red" className="px-4" onClick={() => setConfirmAll(true)}>{payLate}</Btn>
          ) : (
            <>
              <Btn onClick={() => window.print()}>Imprimer</Btn>
              <Btn onClick={exportCsv} disabled={!invoices.length}>Exporter</Btn>
            </>
          )}
        />

        <Tabs
          className="no-print"
          label="Statut"
          items={tabs}
          value={status}
          onChange={(key) => setParam('status', key === 'unpaid' ? '' : key)}
        />

        {/* Search and filters */}
        <div className="flex flex-wrap items-center gap-2 no-print">
          <SearchField value={search} onChange={setSearch} placeholder="Filtrer cette liste" label="Filtrer la liste" className="w-[260px] text-[13px]" />
          <Chip on={!type && !flag} onClick={clearFlags}>Tous types</Chip>
          <Chip on={type === 'fret'} onClick={() => setParam('type', type === 'fret' ? '' : 'fret')}>FRET</Chip>
          <Chip on={type === 'fddq'} onClick={() => setParam('type', type === 'fddq' ? '' : 'fddq')}>DDQ</Chip>
          <Chip on={flag === 'orphan'} onClick={() => setParam('flag', flag === 'orphan' ? '' : 'orphan')}>
            Orphelines{flags.orphan !== undefined ? ` · ${flags.orphan}` : ''}{flag === 'orphan' && <span aria-hidden="true">✕</span>}
          </Chip>
          <Chip on={flag === 'standalone'} onClick={() => setParam('flag', flag === 'standalone' ? '' : 'standalone')}>
            DDQ seules{flag === 'standalone' && <span aria-hidden="true">✕</span>}
          </Chip>
          {fromDate || toDate ? (
            <Chip on onClick={clearDates} aria-label="Effacer la période">
              {fromDate ? `Du ${dayMonth(fromDate)}` : 'Jusqu’au'} {toDate ? `${fromDate ? 'au ' : ''}${dayMonth(toDate)}` : ''} <span aria-hidden="true">✕</span>
            </Chip>
          ) : (
            <Chip dashed onClick={() => setShowDates(!showDates)} aria-expanded={showDates}>+ Période</Chip>
          )}
          {data && (
            <span className="ml-auto text-[13px] text-gray-500">
              {filtered
                ? `${plural(data.total, 'résultat', 'résultats')} · ${formatCurrency(totals.total)}`
                : `Total ${formatCurrency(status === 'all' ? totals.total : status === 'paid' ? totals.paid : totals.total)}`}
              {status === 'all' && totals.unpaid > 0 && <> · dont {formatCurrency(totals.unpaid)} à payer</>}
            </span>
          )}
        </div>
        {showDates && (
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-gray-600 no-print -mt-2">
            <label className="flex items-center gap-2">Du
              <input type="date" value={fromDate} onChange={(e) => setParam('from_date', e.target.value)} className="h-9 px-2 rounded-[10px] border border-gray-200 bg-white" />
            </label>
            <label className="flex items-center gap-2">au
              <input type="date" value={toDate} onChange={(e) => setParam('to_date', e.target.value)} className="h-9 px-2 rounded-[10px] border border-gray-200 bg-white" />
            </label>
          </div>
        )}

        {/* List and the detail panel beside it */}
        <div className="flex flex-wrap gap-5 items-start">
          <div className="flex-[999_1_560px] min-w-0 flex flex-col gap-4">
            {isLoading && !data && (
              <div className="flex flex-col gap-2" aria-busy="true">
                {[0, 1, 2, 3, 4].map((i) => <div key={i} className="h-14 rounded-[14px] bg-gray-200 animate-pulse" />)}
              </div>
            )}

            {!data && listError && !isLoading && (
              <div role="alert" className="rounded-[14px] border border-red-200 bg-white p-6 text-center">
                <p className="m-0 font-medium text-gray-900">Impossible de charger les factures.</p>
                <p className="mt-1 text-[14px] text-gray-500">{listError.message}</p>
                <Btn variant="dark" className="mt-4" onClick={() => refetch()} disabled={isFetching}>
                  {isFetching ? 'Nouvel essai…' : 'Réessayer'}
                </Btn>
              </div>
            )}

            {data && invoices.length === 0 && (
              <div className="rounded-[14px] border border-gray-200 bg-white p-8 text-center text-[14px] text-gray-500">
                {urlSearch ? `Aucune facture ne correspond à « ${urlSearch} ».` : 'Aucune facture dans cet onglet.'}
              </div>
            )}

            {invoices.length > 0 && (
              <div className="bg-white border border-gray-200 rounded-[14px] overflow-x-auto">
                <table className="w-full border-collapse text-[14px]">
                  <thead>
                    <tr className="text-left text-[12px] font-semibold text-gray-500">
                      <th className="px-4 py-3 font-semibold">Échéance</th>
                      <th className="px-4 py-3 font-semibold">Facture</th>
                      <th className="px-4 py-3 font-semibold">AWB</th>
                      <th className="px-4 py-3 font-semibold text-right">Montant</th>
                      <th className="px-4 py-3 font-semibold">Statut</th>
                    </tr>
                  </thead>
                  {groups.map((g) => {
                    const rows = [g.lead, ...shownChildren(g)]
                    const hidden = g.children.length - rows.length + 1
                    return (
                      <tbody key={g.key} className="border-t border-gray-200">
                        {rows.map((inv) => {
                          const child = inv !== g.lead
                          const st = statusOf(inv)
                          const selected = panelType === inv.type && String(panelId) === String(inv.id)
                          const awbs = inv.awb_numbers || []
                          const sub = subOf(inv, g.children.length ? g : null)
                          return (
                            <tr
                              key={`${inv.type}-${inv.id}`}
                              onClick={() => openInvoice(inv)}
                              aria-selected={selected}
                              className={cx(
                                'cursor-pointer',
                                child && 'border-t border-[#EDE4F7]',
                                selected ? 'bg-[#FFFBEB]' : child ? 'bg-[#FAF5FF] hover:bg-[#F3E8FF]' : 'hover:bg-gray-50',
                                inv.ghost && 'text-gray-500',
                              )}
                            >
                              <td className={cx(
                                'px-4 py-3 whitespace-nowrap',
                                child && 'border-l-[3px] border-l-[#C084FC]',
                                st === 'overdue' && !inv.ghost ? 'text-[#B91C1C] font-semibold' : inv.ghost ? 'text-gray-400' : 'text-gray-900',
                              )}>
                                {dayMonth(inv.due_date || inv.invoice_date)}
                              </td>
                              <td className={cx('py-3 pr-4', child ? 'pl-9' : 'pl-4')}>
                                <button type="button" onClick={(e) => { e.stopPropagation(); openInvoice(inv) }} className="text-left">
                                  <div className="flex items-center gap-2">
                                    <KindTag type={inv.type} />
                                    <span className={cx('font-semibold', inv.ghost ? 'text-gray-500' : 'text-gray-900')}>{inv.invoice_number}</span>
                                    {inv.is_orphan && <Tag tone="amber">Sans FRET</Tag>}
                                  </div>
                                  {sub && <div className="mt-0.5 text-[12px] text-gray-500">{sub}</div>}
                                </button>
                              </td>
                              <td className="px-4 py-3 text-gray-600 tabular-nums" title={awbs.length > 1 ? awbs.join(', ') : undefined}>
                                {awbs.length > 1 ? `${awbs.length} AWB` : awbs[0] || inv.awb_number || <span className="text-gray-400">—</span>}
                              </td>
                              <td className={cx('px-4 py-3 text-right font-semibold tabular-nums whitespace-nowrap', inv.ghost && 'text-gray-500')}>{formatCurrency(amountOf(inv))}</td>
                              <td className={cx('px-4 py-3', inv.ghost && 'opacity-60')}><InvoiceTag status={st} /></td>
                            </tr>
                          )
                        })}
                        {g.children.length > GROUP_PREVIEW && (
                          <tr className="border-t border-[#EDE4F7] bg-[#FAF5FF]">
                            <td colSpan={5} className="border-l-[3px] border-l-[#C084FC] pl-9 pr-4 py-2">
                              <button type="button" onClick={() => toggleGroup(g.key)} className="text-[13px] font-medium text-[#7E22CE] hover:underline">
                                {hidden > 0 ? `Voir les ${plural(hidden, 'autre DDQ', 'autres DDQ')}` : 'Réduire'}
                              </button>
                            </td>
                          </tr>
                        )}
                      </tbody>
                    )
                  })}
                </table>
                {data.total > invoices.length && (
                  <p className="m-0 px-4 py-3 border-t border-gray-100 text-[13px] text-gray-500">
                    {invoices.length} affichées sur {data.total}. Affine la recherche pour voir les autres.
                  </p>
                )}
              </div>
            )}
          </div>
          {panelType && panelId && isDesktop && (
            <InvoicePanel key={`${panelType}-${panelId}`} type={panelType} id={panelId} onClose={closePanel} search={searchParams.toString()} />
          )}
        </div>
      </Page>

      {panelType && panelId && !isDesktop && (
        <InvoicePanel key={`m-${panelType}-${panelId}`} type={panelType} id={panelId} onClose={closePanel} search={searchParams.toString()} />
      )}

      {confirmAll && (
        <PayAllDialog
          items={overdueItems}
          // Server totals cover every overdue invoice, beyond the 500 listed
          total={overdueData?.totals?.unpaid ?? overdueTotal}
          count={overdueData?.total ?? overdueItems.length}
          pending={payAll.isPending}
          onCancel={() => setConfirmAll(false)}
          onConfirm={() => { rememberPayment(overdueItems); payAll.mutate() }}
        />
      )}
    </>
  )
}

export default AllInvoices
