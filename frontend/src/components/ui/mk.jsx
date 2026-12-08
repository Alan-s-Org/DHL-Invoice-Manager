// Building blocks copied from the mockups (artifact "Maquettes", Inter, DHL
// yellow / red). Sizes are the mockup's own pixel values, so screens built
// with these match the mockups one for one.
import { forwardRef, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

export const cx = (...c) => c.filter(Boolean).join(' ')

// Page column: 1200 px of content, 24 px side padding (16 on phones)
export function Page({ narrow, tight, className, children }) {
  return (
    <div
      className={cx(
        'mx-auto w-full px-4 pt-5 pb-6 md:px-6 md:pb-12 flex flex-col gap-4',
        tight ? 'md:pt-7 md:gap-5' : 'md:pt-8 md:gap-7',
        narrow === 'md' ? 'max-w-[808px]' : narrow ? 'max-w-[1048px]' : 'max-w-[1248px]',
        className,
      )}
    >
      {children}
    </div>
  )
}

export function PageHead({ title, sub, subClass, actions, className }) {
  return (
    <div className={cx('flex flex-wrap items-center justify-between gap-4', className)}>
      <div className="flex flex-col gap-1">
        <h1 className="m-0 text-[26px] md:text-[28px] font-bold tracking-[-0.02em] text-gray-900">{title}</h1>
        {sub && <p className={cx('m-0 text-[14px] text-gray-500 first-letter:uppercase', subClass)}>{sub}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function Card({ as: As = 'section', className, children, ...props }) {
  return (
    <As className={cx('bg-white border border-gray-200 rounded-[14px]', className)} {...props}>
      {children}
    </As>
  )
}

export function CardHead({ title, right, className }) {
  return (
    <div className={cx('flex items-center justify-between gap-3 px-5 py-4 border-b border-gray-200', className)}>
      <h2 className="m-0 text-[16px] font-semibold text-gray-900">{title}</h2>
      {right}
    </div>
  )
}

const BTN = {
  red: 'bg-dhl-red text-white border-0 font-semibold hover:bg-[#B8040F] hover:text-white',
  dark: 'bg-gray-900 text-white border-0 font-semibold hover:bg-black hover:text-white',
  light: 'bg-white text-gray-900 border border-gray-200 font-medium hover:bg-gray-50 hover:text-gray-900',
  danger: 'bg-white text-[#B91C1C] border border-[#FCA5A5] font-medium hover:bg-red-50 hover:text-[#B91C1C]',
  signout: 'bg-white text-[#B91C1C] border border-gray-200 font-medium hover:bg-red-50 hover:text-[#B91C1C]',
}

export function btnClass(variant = 'light', size = 'md', className) {
  return cx(
    'inline-flex items-center justify-center gap-2 whitespace-nowrap box-border transition-colors disabled:opacity-60 disabled:cursor-default',
    size === 'lg' ? 'h-12 px-4 rounded-[12px] text-[15px]' : size === 'row' ? 'h-9 px-[14px] rounded-[10px] text-[13px]' : size === 'sm' ? 'h-9 px-3 rounded-[8px] text-[13px]' : 'h-10 px-[14px] rounded-[10px] text-[14px]',
    BTN[variant],
    className,
  )
}

export const Btn = forwardRef(function Btn({ variant, size, className, to, href, ...props }, ref) {
  const cls = btnClass(variant, size, className)
  if (to) return <Link ref={ref} to={to} className={cls} {...props} />
  if (href) return <a ref={ref} href={href} className={cls} {...props} />
  return <button ref={ref} type="button" className={cls} {...props} />
})

// Status tags (12 px, radius 6)
export const TONES = {
  red: 'text-[#B91C1C] bg-[#FEE2E2]',
  amber: 'text-[#92400E] bg-[#FEF3C7]',
  blue: 'text-[#1D4ED8] bg-[#DBEAFE]',
  green: 'text-[#065F46] bg-[#D1FAE5]',
  gray: 'text-[#374151] bg-[#F3F4F6]',
  // Invoice kinds, the app's historic colours: FRET blue, DDQ purple
  fret: 'text-[#1D4ED8] bg-[#DBEAFE]',
  ddq: 'text-[#7E22CE] bg-[#F3E8FF]',
}

export function Tag({ tone = 'gray', className, children }) {
  return (
    <span className={cx('inline-block text-[12px] leading-[16px] font-semibold px-2 py-[2px] rounded-[6px] whitespace-nowrap', TONES[tone], className)}>
      {children}
    </span>
  )
}

// FRET / DDQ pill. Accepts the API's type ('fret', 'fddq', 'ddq')
export function KindTag({ type, className }) {
  const fret = type === 'fret'
  return <Tag tone={fret ? 'fret' : 'ddq'} className={className}>{fret ? 'FRET' : 'DDQ'}</Tag>
}

export const INVOICE_TAGS = {
  overdue: ['En retard', 'red'],
  unpaid: ['À payer', 'amber'],
  pending: ['En attente', 'amber'],
  paid: ['Payée', 'green'],
  credit_note: ['Avoir', 'gray'],
}

export function InvoiceTag({ status, className }) {
  const [label, tone] = INVOICE_TAGS[status] || [status || '—', 'gray']
  return <Tag tone={tone} className={className}>{label}</Tag>
}

// Underlined tabs with a count pill (dark when active, red for late items)
export function Tabs({ items, value, onChange, className, label = 'Vues' }) {
  return (
    <div role="tablist" aria-label={label} className={cx('flex gap-6 border-b border-gray-200 overflow-x-auto no-scrollbar', className)}>
      {items.map((t) => {
        const on = t.value === value
        const count = t.count != null && t.count !== '' && (
          <span
            className={cx(
              'text-[12px] leading-[16px] rounded-[10px] px-[7px] py-px tabular-nums',
              on ? 'bg-gray-900 text-white' : t.tone === 'red' && t.count ? 'bg-[#FEE2E2] text-[#B91C1C]' : t.tone === 'amber' && t.count ? 'bg-[#FEF3C7] text-[#92400E]' : 'bg-gray-100 text-gray-600',
            )}
          >
            {t.count}
          </span>
        )
        const cls = cx(
          'flex items-center gap-2 whitespace-nowrap py-2.5 text-[14px] border-b-2',
          on ? 'border-gray-900 text-gray-900 font-semibold' : 'border-transparent text-gray-600 font-medium hover:text-gray-900',
        )
        return t.to ? (
          <Link key={t.value} to={t.to} role="tab" aria-selected={on} className={cls}>{t.label}{count}</Link>
        ) : (
          <button key={t.value} type="button" role="tab" aria-selected={on} onClick={() => onChange(t.value)} className={cls}>
            {t.label}{count}
          </button>
        )
      })}
    </div>
  )
}

// Filter pills
export function Chip({ on, dashed, className, children, ...props }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      className={cx(
        'inline-flex items-center gap-1.5 h-9 px-3 rounded-[18px] text-[13px] font-medium whitespace-nowrap',
        on ? 'bg-gray-100 border border-gray-900 text-gray-900' : dashed ? 'bg-white border border-dashed border-gray-300 text-gray-600 hover:bg-gray-50' : 'bg-white border border-gray-200 text-gray-900 hover:bg-gray-50',
        className,
      )}
      {...props}
    >
      {children}
    </button>
  )
}

export function SearchIcon({ className = 'w-4 h-4' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="M20 20l-3.5-3.5" />
    </svg>
  )
}

export function SearchField({ value, onChange, placeholder, className, label }) {
  return (
    <label className={cx('flex items-center gap-2 h-9 px-3 rounded-[10px] border border-gray-200 bg-white text-gray-500 focus-within:border-gray-900', className)}>
      <SearchIcon className="w-4 h-4 shrink-0" />
      <input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        aria-label={label || placeholder}
        className="flex-1 min-w-0 bg-transparent text-[14px] text-gray-900 placeholder:text-gray-500 outline-none border-0 p-0 focus:ring-0"
      />
    </label>
  )
}

// 4-step progress bar of a parcel (black done, red blocked, grey to come)
export function Steps({ step = 1, blocked, labels, className }) {
  const names = labels === true ? ['Pris en charge', 'En transit', 'Douane', 'Livré'] : labels
  return (
    <div className={className}>
      <div className="flex gap-1" aria-label={`Étape ${step} sur 4${blocked ? ', bloqué' : ''}`}>
        {[1, 2, 3, 4].map((i) => (
          <span
            key={i}
            className={cx('flex-1 h-1 rounded-[2px]', i <= step ? (blocked && i === step ? 'bg-dhl-red' : 'bg-gray-900') : 'bg-gray-200')}
          />
        ))}
      </div>
      {names && (
        <div className="flex gap-1 mt-2">
          {names.map((n, i) => (
            <span
              key={n}
              className={cx(
                'flex-1 text-[12px] leading-[15px]',
                i + 1 === step && blocked ? 'text-[#B91C1C] font-semibold' : i + 1 <= step ? 'text-gray-900' : 'text-gray-400',
              )}
            >
              {n}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

// Close button of side panels and dialogs (36 px grey square)
export function CloseBtn({ onClick, label = 'Fermer', className }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className={cx('w-9 h-9 shrink-0 rounded-[8px] bg-gray-100 text-gray-900 flex items-center justify-center hover:bg-gray-200', className)}
    >
      <svg className="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
        <path d="M6 6l12 12M18 6L6 18" />
      </svg>
    </button>
  )
}

// Phone top bar: title + subtitle on the left, icon buttons on the right.
// The desktop header is hidden below md, every screen brings its own bar.
export function MobileBar({ title, sub, back, right, className }) {
  return (
    <div
      className={cx(
        'md:hidden sticky top-0 z-40 bg-white border-t-4 border-t-dhl-yellow border-b border-gray-200 safe-top',
        className,
      )}
    >
      <div className="h-[60px] px-4 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          {back && (
            <Link to={back} aria-label="Retour" className="-ml-2 w-10 h-10 flex items-center justify-center text-gray-900">
              <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
            </Link>
          )}
          <div className="flex flex-col min-w-0">
            <span className="font-semibold text-[15px] text-gray-900 truncate">{title}</span>
            {sub && <span className="text-[11px] text-gray-500 truncate">{sub}</span>}
          </div>
        </div>
        {right && <div className="flex items-center gap-1">{right}</div>}
      </div>
    </div>
  )
}

export function IconBtn({ label, onClick, to, children }) {
  const cls = 'w-11 h-11 flex items-center justify-center text-gray-900'
  if (to) return <Link to={to} aria-label={label} className={cls}>{children}</Link>
  return <button type="button" onClick={onClick} aria-label={label} className={cls}>{children}</button>
}

export function Toggle({ checked, onChange, label, disabled }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={!!checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cx('relative w-11 h-7 shrink-0 rounded-full transition-colors disabled:opacity-50', checked ? 'bg-gray-900' : 'bg-gray-300')}
    >
      <span className={cx('absolute top-[3px] w-[22px] h-[22px] rounded-full bg-white transition-all', checked ? 'left-[19px]' : 'left-[3px]')} />
    </button>
  )
}

export const fieldClass = 'h-10 w-full px-3 rounded-[10px] border border-gray-300 bg-white text-[15px] text-gray-900 placeholder:text-gray-500 focus:border-gray-900 focus:outline-none focus:ring-0'
export const selectClass = 'h-10 pl-3 pr-8 rounded-[10px] border border-gray-200 bg-white text-[14px] text-gray-900 focus:border-gray-900 focus:outline-none focus:ring-0'

// Short French dates as in the mockups: "25 nov.", "jeu. 10 déc."
export function dayMonth(iso, weekday = false) {
  if (!iso) return ''
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso)
  if (Number.isNaN(d.getTime())) return ''
  const opts = { day: 'numeric', month: 'short' }
  if (weekday) opts.weekday = 'short'
  if (d.getFullYear() !== new Date().getFullYear() && !weekday) opts.year = 'numeric'
  return d.toLocaleDateString('fr-FR', opts)
}

export function dayMonthTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} ${d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`
}

export const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`

// True from 768 px (Tailwind md): one layout is mounted at a time
export function useIsDesktop() {
  const query = '(min-width: 768px)'
  const [desktop, setDesktop] = useState(() => typeof window === 'undefined' || window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const on = () => setDesktop(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return desktop
}
