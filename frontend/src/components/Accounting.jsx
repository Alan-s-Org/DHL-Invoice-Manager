import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchAccountingSummary, fetchMonthlyBreakdown, fetchOverdueInvoices, getExportUrl } from '../api'
import { formatCurrency } from '../lib/utils'
import { Page, PageHead, Card, Btn, MobileBar, cx, plural } from './ui/mk'

const MONTH_NAMES = ['Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']
const MONTH_SHORT = ['Janv.', 'Févr.', 'Mars', 'Avr.', 'Mai', 'Juin', 'Juil.', 'Août', 'Sept.', 'Oct.', 'Nov.', 'Déc.']
const SEASON_ORDER = [9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8]

const currentSeason = () => {
  const now = new Date()
  return now.getMonth() + 1 >= 9 ? now.getFullYear() : now.getFullYear() - 1
}
const seasonLabel = (s) => `Sept ${s} – Août ${s + 1}`
const pct = (part, total) => (total > 0 ? Math.round((part / total) * 100) : 0)
const EUROS = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 })
const euros = (n) => EUROS.format(Math.round(n || 0))

/** Months of the period that have started (the season so far, or all of a past one). */
function elapsedMonths(months = []) {
  const now = new Date()
  const key = now.getFullYear() * 12 + now.getMonth() + 1
  return months.filter((m) => m.year * 12 + m.month <= key)
}

const unpaidOf = (m) => (m.fret?.unpaid || 0) + (m.fddq?.unpaid || 0)

function Stat({ label, value, sub, tone, compact }) {
  const color = tone === 'green' ? 'text-[#065F46]' : tone === 'red' ? 'text-[#B91C1C]' : 'text-gray-900'
  if (compact) {
    return (
      <Card as="div" className="p-[14px] flex flex-col gap-0.5">
        <span className="text-[12px] text-gray-500">{label}</span>
        <span className={cx('text-[18px] font-bold tabular-nums', color)}>{value}</span>
      </Card>
    )
  }
  return (
    <Card as="div" className="p-[18px] flex flex-col gap-1">
      <span className="text-[13px] text-gray-500">{label}</span>
      <span className={cx('text-[26px] font-bold tracking-[-0.02em] tabular-nums', color)}>{value}</span>
      {sub && <span className="text-[12px] text-gray-500">{sub}</span>}
    </Card>
  )
}

const BAR_MAX = 194

function MonthChart({ months, selected, onSelect }) {
  const max = Math.max(0, ...months.map((m) => m.combined_total || 0))
  return (
    <Card className="flex-[999_1_602px] min-w-0 p-5 flex flex-col gap-4">
      <div className="flex justify-between items-center">
        <h2 className="m-0 text-[16px] font-semibold">Par mois</h2>
        <div className="flex gap-4 text-[12px] text-gray-600">
          <span className="flex gap-1.5 items-center"><span className="w-2.5 h-2.5 bg-gray-900 rounded-[2px]" />FRET</span>
          <span className="flex gap-1.5 items-center"><span className="w-2.5 h-2.5 bg-[#F59E0B] rounded-[2px]" />DDQ</span>
        </div>
      </div>
      <div className="flex items-end gap-4 h-[250px] border-b border-gray-200 px-2">
        {months.length === 0 && <p className="m-auto text-[13px] text-gray-500">Rien sur cette période.</p>}
        {months.map((m) => {
          const total = m.combined_total || 0
          const h = max > 0 ? Math.max(total > 0 ? 4 : 0, Math.round((total / max) * BAR_MAX)) : 0
          const ddqShare = total > 0 ? ((m.fddq_total || 0) / total) * 100 : 0
          const on = selected === m.month
          return (
            <button
              key={`${m.year}-${m.month}`}
              type="button"
              onClick={() => onSelect(on ? null : m.month)}
              aria-pressed={on}
              title={`${MONTH_NAMES[m.month - 1]} ${m.year} : ${formatCurrency(total)}`}
              className="flex-1 min-w-0 flex flex-col items-center gap-1.5 bg-transparent border-0 p-0 group"
            >
              <span className="text-[12px] text-gray-600 whitespace-nowrap">{total > 0 ? euros(total) : ''}</span>
              <span
                className={cx('w-full max-w-[48px] flex flex-col rounded-t-[6px] overflow-hidden transition-opacity', selected && !on && 'opacity-40')}
                style={{ height: h }}
              >
                <span className="block bg-[#F59E0B]" style={{ height: `${ddqShare}%` }} />
                <span className="block flex-1 bg-gray-900" />
              </span>
              <span className={cx('text-[12px] group-hover:text-gray-900', on ? 'text-gray-900 font-semibold' : 'text-gray-500')}>{MONTH_SHORT[m.month - 1]}</span>
            </button>
          )
        })}
      </div>
    </Card>
  )
}

function Split({ label, total, paid, unpaid, color }) {
  const p = pct(paid, total)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex justify-between text-[14px]">
        <span className="font-semibold">{label}</span>
        <span className="tabular-nums">{formatCurrency(total)}</span>
      </div>
      <div className="h-2 rounded-[4px] bg-gray-200 overflow-hidden">
        <div className={cx('h-full', color)} style={{ width: `${p}%` }} />
      </div>
      <span className="text-[12px] text-gray-500">{p} % payé · reste {formatCurrency(unpaid)}</span>
    </div>
  )
}

function Accounting() {
  const thisYear = new Date().getFullYear()
  const [mode, setMode] = useState('season')
  const [season, setSeason] = useState(currentSeason())
  const [year, setYear] = useState(thisYear)
  const [month, setMonth] = useState(null)

  const isSeason = mode === 'season'
  const periodParams = isSeason ? { season } : { year }

  const { data: summary, isLoading } = useQuery({
    queryKey: ['accounting-summary', mode, season, year],
    queryFn: () => fetchAccountingSummary(periodParams),
    placeholderData: (prev) => prev,
  })
  const { data: monthly } = useQuery({
    queryKey: ['monthly-breakdown', mode, season, year],
    queryFn: () => fetchMonthlyBreakdown(periodParams),
    placeholderData: (prev) => prev,
  })
  const { data: overdue } = useQuery({ queryKey: ['overdue-invoices'], queryFn: fetchOverdueInvoices })

  const allMonths = monthly?.months || []
  const months = elapsedMonths(allMonths)
  const picked = month ? allMonths.find((m) => m.month === month) : null

  // A picked month reads its own row of the monthly breakdown
  const totals = picked
    ? {
        fret: { total: picked.fret.total, paid: picked.fret.paid, unpaid: picked.fret.unpaid },
        fddq: { total: picked.fddq.total, paid: picked.fddq.paid, unpaid: picked.fddq.unpaid },
      }
    : summary
      ? {
          fret: { total: summary.fret.total_amount, paid: summary.fret.paid_amount, unpaid: summary.fret.unpaid_amount },
          fddq: { total: summary.fddq.total_amount, paid: summary.fddq.paid_amount, unpaid: summary.fddq.unpaid_amount },
        }
      : null
  const total = totals ? totals.fret.total + totals.fddq.total : 0
  const paid = totals ? totals.fret.paid + totals.fddq.paid : 0
  const unpaid = totals ? totals.fret.unpaid + totals.fddq.unpaid : 0
  const monthCount = month ? 1 : Math.max(1, months.length)
  const isCurrent = isSeason ? season === currentSeason() : year === thisYear
  const lateAmount = overdue?.total_overdue_amount || 0
  const lateCount = overdue?.total_overdue_count || 0

  const label = isSeason ? seasonLabel(season) : String(year)
  const periodWord = isSeason ? 'de la saison' : "de l'année"
  const totalSub = month
    ? `${MONTH_NAMES[month - 1]}${picked ? ` ${picked.year}` : ''}`
    : `${plural(months.length, 'mois', 'mois')} ${periodWord}`
  const unpaidSub = !month && isCurrent && lateAmount > 0 ? `dont ${formatCurrency(lateAmount)} en retard` : unpaid > 0 ? `${pct(unpaid, total)} % du total` : 'Tout est payé'

  const exportUrl = getExportUrl('all', isSeason ? { season, month } : { year, month })
  const monthOptions = isSeason ? SEASON_ORDER : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
  const seasons = Array.from({ length: 5 }, (_, i) => currentSeason() - i)
  const years = Array.from({ length: 5 }, (_, i) => thisYear - i)

  const select = 'h-10 border border-gray-300 rounded-[10px] px-3 text-[14px] bg-white text-gray-900'
  const value = (n) => (isLoading && !totals ? '…' : formatCurrency(n))

  const switchMode = (m) => {
    setMode(m)
    setMonth(null)
  }

  return (
    <>
      <MobileBar
        title="Comptes"
        sub={
          <select
            aria-label="Période"
            value={isSeason ? season : year}
            onChange={(e) => { setMonth(null); isSeason ? setSeason(Number(e.target.value)) : setYear(Number(e.target.value)) }}
            className="appearance-none bg-transparent border-0 p-0 text-[11px] text-gray-500"
          >
            {(isSeason ? seasons : years).map((v) => <option key={v} value={v}>{isSeason ? seasonLabel(v) : v}</option>)}
          </select>
        }
      />

      {/* Phone */}
      <div className="md:hidden p-4 flex flex-col gap-3">
        <div className="grid grid-cols-2 gap-2.5">
          <Stat compact label="Total dépensé" value={value(total)} />
          <Stat compact label="Reste à payer" value={value(unpaid)} tone={unpaid > 0 ? 'red' : undefined} />
          <Stat compact label="Payé" value={value(paid)} tone="green" />
          <Stat compact label="Moyenne / mois" value={value(total / monthCount)} />
        </div>
        <Card>
          <h2 className="m-0 px-4 pt-[14px] pb-1.5 text-[15px] font-semibold">Par mois</h2>
          <ul className="m-0 p-0 list-none text-[14px]">
            {[...months].reverse().map((m) => {
              const left = unpaidOf(m)
              const t = m.combined_total || 0
              return (
                <li key={`${m.year}-${m.month}`} className="flex justify-between px-4 py-3 border-t border-gray-100">
                  <span>{MONTH_NAMES[m.month - 1]}</span>
                  <span>
                    <b className="tabular-nums">{t > 0 ? formatCurrency(t) : '—'}</b>
                    {t > 0 && (
                      left <= 0.005
                        ? <span className="text-[12px] text-[#065F46]"> · payé</span>
                        : <span className="text-[12px] text-[#B91C1C]"> · {left >= t - 0.005 ? 'tout à payer' : `${formatCurrency(left)} dû`}</span>
                    )}
                  </span>
                </li>
              )
            })}
            {months.length === 0 && <li className="px-4 py-3 border-t border-gray-100 text-gray-500">Rien sur cette période.</li>}
          </ul>
        </Card>
        <Btn href={exportUrl} className="h-11 w-full" download>Exporter CSV</Btn>
      </div>

      {/* Desktop */}
      <Page tight className="hidden md:flex">
        <PageHead
          title="Comptes"
          actions={
            <>
              <div role="group" aria-label="Type de période" className="inline-flex bg-gray-100 rounded-[10px] p-[3px]">
                {[['season', 'Saison'], ['year', 'Année']].map(([k, l]) => (
                  <button
                    key={k}
                    type="button"
                    aria-pressed={mode === k}
                    onClick={() => switchMode(k)}
                    className={cx('h-[34px] px-[14px] border-0 rounded-[8px] text-[13px]', mode === k ? 'bg-white text-gray-900 font-semibold' : 'bg-transparent text-gray-600 font-medium')}
                  >
                    {l}
                  </button>
                ))}
              </div>
              <label className="flex items-center gap-2 text-[13px] text-gray-600">
                Période
                <select
                  value={isSeason ? season : year}
                  onChange={(e) => { setMonth(null); isSeason ? setSeason(Number(e.target.value)) : setYear(Number(e.target.value)) }}
                  className={select}
                >
                  {(isSeason ? seasons : years).map((v) => <option key={v} value={v}>{isSeason ? seasonLabel(v) : v}</option>)}
                </select>
              </label>
              <select aria-label="Mois" value={month || ''} onChange={(e) => setMonth(e.target.value ? Number(e.target.value) : null)} className={select}>
                <option value="">{isSeason ? 'Toute la saison' : "Toute l'année"}</option>
                {monthOptions.map((m) => <option key={m} value={m}>{MONTH_NAMES[m - 1]}</option>)}
              </select>
              <Btn href={exportUrl} download>Exporter CSV</Btn>
            </>
          }
        />

        <div className="grid gap-4 grid-cols-[repeat(auto-fit,minmax(min(240px,100%),1fr))]">
          <Stat label="Total dépensé" value={value(total)} sub={totalSub} />
          <Stat label="Payé" value={value(paid)} sub={`${pct(paid, total)} %`} tone="green" />
          <Stat label="Reste à payer" value={value(unpaid)} sub={unpaidSub} tone={unpaid > 0 ? 'red' : undefined} />
          <Stat label="Moyenne par mois" value={value(total / monthCount)} sub={`sur ${plural(monthCount, 'mois', 'mois')}`} />
        </div>

        <div className="flex flex-wrap gap-5 items-stretch">
          <MonthChart months={months} selected={month} onSelect={setMonth} />
          <Card className="flex-[1_1_362px] min-w-0 p-5 flex flex-col gap-[14px]">
            <h2 className="m-0 text-[16px] font-semibold">FRET et DDQ</h2>
            {totals && (
              <>
                <Split label="FRET · transport" {...totals.fret} color="bg-gray-900" />
                <Split label="DDQ · droit de quai" {...totals.fddq} color="bg-[#F59E0B]" />
              </>
            )}
            {lateCount > 0 && (
              <Link to="/invoices?status=overdue" className="mt-auto text-[13px] font-medium text-dhl-red hover:text-[#B8040F]">
                Voir {lateCount > 1 ? `les ${lateCount} factures` : 'la facture'} en retard
              </Link>
            )}
          </Card>
        </div>

        <Card className="overflow-x-auto">
          <table className="w-full border-collapse text-[14px]">
            <thead>
              <tr className="text-gray-500 text-[12px]">
                <th className="px-4 py-3 text-left font-semibold">Mois</th>
                <th className="px-4 py-3 text-right font-semibold">FRET</th>
                <th className="px-4 py-3 text-right font-semibold">DDQ</th>
                <th className="px-4 py-3 text-right font-semibold">Total</th>
                <th className="px-4 py-3 text-right font-semibold">Reste à payer</th>
              </tr>
            </thead>
            <tbody>
              {months.map((m) => {
                const left = unpaidOf(m)
                const on = month === m.month
                return (
                  <tr
                    key={`${m.year}-${m.month}`}
                    onClick={() => setMonth(on ? null : m.month)}
                    className={cx('border-t border-gray-100 cursor-pointer', on ? 'bg-[#FFFBEB]' : 'hover:bg-gray-50')}
                  >
                    <td className="px-4 py-3">{MONTH_SHORT[m.month - 1]}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{m.fret_total ? formatCurrency(m.fret_total) : '—'}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{m.fddq_total ? formatCurrency(m.fddq_total) : '—'}</td>
                    <td className="px-4 py-3 text-right font-semibold tabular-nums">{m.combined_total ? formatCurrency(m.combined_total) : '—'}</td>
                    <td className={cx('px-4 py-3 text-right tabular-nums', left > 0.005 ? 'text-[#B91C1C]' : 'text-[#065F46]')}>
                      {left > 0.005 ? formatCurrency(left) : '—'}
                    </td>
                  </tr>
                )
              })}
              {months.length === 0 && (
                <tr className="border-t border-gray-100"><td colSpan={5} className="px-4 py-6 text-center text-gray-500">Rien sur cette période.</td></tr>
              )}
            </tbody>
          </table>
        </Card>
      </Page>
    </>
  )
}

export default Accounting
