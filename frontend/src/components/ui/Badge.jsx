import { cn } from '../../lib/utils'
import { PAYMENT_STATUS_CONFIG, TRACKING_STATUS_CONFIG, INVOICE_TYPE_CONFIG } from '../../lib/constants'

/**
 * Badge component for status indicators and labels
 *
 * @param {Object} props
 * @param {'success' | 'warning' | 'error' | 'info' | 'neutral' | 'blue' | 'amber' | 'emerald' | 'red' | 'purple' | 'indigo'} props.variant - Badge color variant
 * @param {'sm' | 'md'} props.size - Badge size
 * @param {boolean} props.dot - Show status dot
 * @param {React.ReactNode} props.children - Badge content
 */
function Badge({
  variant = 'neutral',
  size = 'md',
  dot = false,
  className,
  children,
  ...props
}) {
  const variants = {
    success: 'bg-emerald-100 text-emerald-700',
    warning: 'bg-orange-100 text-orange-700',
    error: 'bg-red-100 text-red-700',
    info: 'bg-blue-100 text-blue-700',
    neutral: 'bg-gray-100 text-gray-700',
    blue: 'bg-blue-100 text-blue-700',
    amber: 'bg-amber-100 text-amber-700',
    emerald: 'bg-emerald-100 text-emerald-700',
    red: 'bg-red-100 text-red-700',
    purple: 'bg-purple-100 text-purple-700',
    indigo: 'bg-indigo-100 text-indigo-700',
    cyan: 'bg-cyan-100 text-cyan-700',
    yellow: 'bg-yellow-100 text-yellow-700',
  }

  const dotColors = {
    success: 'bg-emerald-500',
    warning: 'bg-orange-500',
    error: 'bg-red-500',
    info: 'bg-blue-500',
    neutral: 'bg-gray-500',
    blue: 'bg-blue-500',
    amber: 'bg-amber-500',
    emerald: 'bg-emerald-500',
    red: 'bg-red-500',
    purple: 'bg-purple-500',
    indigo: 'bg-indigo-500',
    cyan: 'bg-cyan-500',
    yellow: 'bg-yellow-500',
  }

  const sizes = {
    sm: 'px-1.5 py-0.5 text-[10px]',
    md: 'px-2 py-1 text-xs',
  }

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 font-medium rounded-full',
        variants[variant],
        sizes[size],
        className
      )}
      {...props}
    >
      {dot && (
        <span className={cn('w-1.5 h-1.5 rounded-full', dotColors[variant])} />
      )}
      {children}
    </span>
  )
}

/**
 * PaymentStatusBadge - Pre-configured badge for payment statuses
 * @param {Object} props
 * @param {'paid' | 'unpaid' | 'pending' | 'overdue' | 'credit_note'} props.status - Payment status
 * @param {'sm' | 'md'} props.size - Badge size
 */
function PaymentStatusBadge({ status, size = 'md', className, ...props }) {
  const config = PAYMENT_STATUS_CONFIG[status]

  if (!config) {
    return (
      <Badge variant="neutral" size={size} className={className} {...props}>
        {status}
      </Badge>
    )
  }

  const variantMap = {
    emerald: 'success',
    orange: 'warning',
    yellow: 'warning',
    red: 'error',
  }

  return (
    <Badge
      variant={variantMap[config.color] || config.color}
      size={size}
      className={className}
      {...props}
    >
      {config.label}
    </Badge>
  )
}

/**
 * TrackingStatusBadge - Pre-configured badge for tracking statuses
 * @param {Object} props
 * @param {'pending' | 'in_transit' | 'out_for_delivery' | 'delivered' | 'exception'} props.status - Tracking status
 * @param {'sm' | 'md'} props.size - Badge size
 * @param {boolean} props.dot - Show status dot
 */
function TrackingStatusBadge({ status, size = 'md', dot = false, className, ...props }) {
  const config = TRACKING_STATUS_CONFIG[status]

  if (!config) {
    return (
      <Badge variant="neutral" size={size} dot={dot} className={className} {...props}>
        {status}
      </Badge>
    )
  }

  const variantMap = {
    gray: 'neutral',
    blue: 'info',
    indigo: 'indigo',
    emerald: 'success',
    red: 'error',
  }

  return (
    <Badge
      variant={variantMap[config.color] || config.color}
      size={size}
      dot={dot}
      className={className}
      {...props}
    >
      {config.label}
    </Badge>
  )
}

/**
 * InvoiceTypeBadge - Pre-configured badge for invoice types
 * @param {Object} props
 * @param {'fret' | 'fddq'} props.type - Invoice type
 * @param {'sm' | 'md'} props.size - Badge size
 */
function InvoiceTypeBadge({ type, size = 'md', className, ...props }) {
  const config = INVOICE_TYPE_CONFIG[type]

  if (!config) {
    return (
      <Badge variant="neutral" size={size} className={className} {...props}>
        {type?.toUpperCase()}
      </Badge>
    )
  }

  return (
    <Badge
      variant={config.color}
      size={size}
      className={cn('font-bold', className)}
      {...props}
    >
      {config.label}
    </Badge>
  )
}

/**
 * CountBadge - Small badge for counts (notifications, items, etc.)
 * @param {Object} props
 * @param {number} props.count - The count to display
 * @param {number} props.max - Maximum count before showing "+"
 * @param {'primary' | 'error' | 'neutral'} props.variant - Badge color
 */
function CountBadge({ count, max = 99, variant = 'primary', className, ...props }) {
  if (count === 0 || count === null || count === undefined) {
    return null
  }

  const displayCount = count > max ? `${max}+` : count

  const variants = {
    primary: 'bg-dhl-red text-white',
    error: 'bg-red-500 text-white',
    neutral: 'bg-gray-500 text-white',
  }

  return (
    <span
      className={cn(
        'inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 text-[10px] font-bold rounded-full',
        variants[variant],
        className
      )}
      {...props}
    >
      {displayCount}
    </span>
  )
}

export { Badge, PaymentStatusBadge, TrackingStatusBadge, InvoiceTypeBadge, CountBadge }
export default Badge
