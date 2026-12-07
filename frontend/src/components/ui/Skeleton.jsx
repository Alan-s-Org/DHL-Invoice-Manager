import { cn } from '../../lib/utils'

/**
 * Skeleton component - Placeholder loading state
 *
 * @param {Object} props
 * @param {number|string} props.width - Width (px or CSS value)
 * @param {number|string} props.height - Height (px or CSS value)
 * @param {'sm' | 'md' | 'lg' | 'full' | 'none'} props.rounded - Border radius
 * @param {boolean} props.circle - Make it a circle
 * @param {string} props.className - Additional classes
 */
function Skeleton({
  width,
  height,
  rounded = 'md',
  circle = false,
  className,
  style,
  ...props
}) {
  const roundedStyles = {
    none: 'rounded-none',
    sm: 'rounded',
    md: 'rounded-md',
    lg: 'rounded-lg',
    full: 'rounded-full',
  }

  const computedStyle = {
    width: typeof width === 'number' ? `${width}px` : width,
    height: typeof height === 'number' ? `${height}px` : height,
    ...style,
  }

  return (
    <div
      className={cn(
        'bg-gray-200 animate-skeleton',
        circle ? 'rounded-full' : roundedStyles[rounded],
        className
      )}
      style={computedStyle}
      {...props}
    />
  )
}

/**
 * Skeleton.Text - Text line placeholder
 */
function SkeletonText({
  lines = 1,
  lastLineWidth = '60%',
  className,
  ...props
}) {
  return (
    <div className={cn('space-y-2', className)} {...props}>
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton
          key={i}
          height={16}
          width={i === lines - 1 && lines > 1 ? lastLineWidth : '100%'}
          rounded="sm"
        />
      ))}
    </div>
  )
}

/**
 * Skeleton.Title - Title placeholder
 */
function SkeletonTitle({ width = '75%', className, ...props }) {
  return (
    <Skeleton
      height={24}
      width={width}
      rounded="sm"
      className={className}
      {...props}
    />
  )
}

/**
 * Skeleton.Avatar - Avatar placeholder
 */
function SkeletonAvatar({ size = 40, className, ...props }) {
  return (
    <Skeleton
      width={size}
      height={size}
      circle
      className={className}
      {...props}
    />
  )
}

/**
 * Skeleton.Button - Button placeholder
 */
function SkeletonButton({ width = 100, height = 40, className, ...props }) {
  return (
    <Skeleton
      width={width}
      height={height}
      rounded="lg"
      className={className}
      {...props}
    />
  )
}

/**
 * Skeleton.Card - Card placeholder
 */
function SkeletonCard({ className, ...props }) {
  return (
    <div
      className={cn(
        'bg-white rounded-xl border border-gray-100 p-4 space-y-3',
        className
      )}
      {...props}
    >
      <div className="flex items-start justify-between">
        <div className="flex-1 space-y-2">
          <Skeleton height={12} width="40%" rounded="sm" />
          <Skeleton height={32} width="60%" rounded="sm" />
          <Skeleton height={14} width="50%" rounded="sm" />
        </div>
        <Skeleton width={48} height={48} rounded="lg" />
      </div>
    </div>
  )
}

/**
 * Skeleton.StatCard - StatCard placeholder
 */
function SkeletonStatCard({ className, ...props }) {
  return (
    <div
      className={cn(
        'bg-white rounded-2xl border-2 border-gray-100 p-5',
        className
      )}
      {...props}
    >
      <div className="flex items-start justify-between">
        <div className="flex-1 space-y-3">
          <Skeleton height={10} width={60} rounded="sm" />
          <Skeleton height={36} width={80} rounded="sm" />
          <Skeleton height={14} width={100} rounded="sm" />
        </div>
        <Skeleton width={48} height={48} rounded="lg" />
      </div>
    </div>
  )
}

/**
 * Skeleton.Table - Table placeholder
 */
function SkeletonTable({ rows = 5, columns = 4, className, ...props }) {
  return (
    <div className={cn('space-y-2', className)} {...props}>
      {/* Header */}
      <div className="flex gap-4 p-3 bg-gray-50 rounded-lg">
        {Array.from({ length: columns }).map((_, i) => (
          <Skeleton key={i} height={12} className="flex-1" rounded="sm" />
        ))}
      </div>
      {/* Rows */}
      {Array.from({ length: rows }).map((_, rowIndex) => (
        <div key={rowIndex} className="flex gap-4 p-3">
          {Array.from({ length: columns }).map((_, colIndex) => (
            <Skeleton
              key={colIndex}
              height={16}
              className="flex-1"
              rounded="sm"
              style={{ width: colIndex === 0 ? '30%' : '100%' }}
            />
          ))}
        </div>
      ))}
    </div>
  )
}

/**
 * Skeleton.List - List placeholder
 */
function SkeletonList({ items = 3, className, ...props }) {
  return (
    <div className={cn('space-y-3', className)} {...props}>
      {Array.from({ length: items }).map((_, i) => (
        <div key={i} className="flex items-center gap-3 p-3 bg-white rounded-lg border border-gray-100">
          <Skeleton width={40} height={40} rounded="lg" />
          <div className="flex-1 space-y-2">
            <Skeleton height={14} width="60%" rounded="sm" />
            <Skeleton height={12} width="40%" rounded="sm" />
          </div>
          <Skeleton height={24} width={60} rounded="full" />
        </div>
      ))}
    </div>
  )
}

/**
 * Skeleton.InvoiceRow - Invoice row placeholder (mobile card style)
 */
function SkeletonInvoiceRow({ className, ...props }) {
  return (
    <div
      className={cn(
        'bg-white rounded-lg border border-gray-100 p-4',
        className
      )}
      {...props}
    >
      <div className="flex justify-between items-start mb-3">
        <div className="flex items-center gap-2">
          <Skeleton height={22} width={40} rounded="md" />
          <Skeleton height={18} width={100} rounded="sm" />
        </div>
        <Skeleton height={22} width={60} rounded="full" />
      </div>
      <div className="flex justify-between items-end">
        <Skeleton height={14} width={80} rounded="sm" />
        <Skeleton height={22} width={90} rounded="sm" />
      </div>
    </div>
  )
}

/**
 * Skeleton.Detail - Invoice detail placeholder (title, key figures, two cards)
 */
function SkeletonDetail({ className, ...props }) {
  return (
    <div className={cn('space-y-4', className)} aria-busy="true" aria-label="Chargement" {...props}>
      <div className="space-y-2">
        <Skeleton height={14} width={90} rounded="sm" />
        <Skeleton height={28} width="45%" rounded="sm" />
      </div>
      <div className="grid grid-cols-2 gap-3">
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="bg-white rounded-lg border border-gray-100 p-3 space-y-2">
            <Skeleton height={10} width="50%" rounded="sm" />
            <Skeleton height={18} width="70%" rounded="sm" />
          </div>
        ))}
      </div>
      <SkeletonCard />
      <SkeletonList items={3} />
    </div>
  )
}

// Attach sub-components to Skeleton
Skeleton.Text = SkeletonText
Skeleton.Title = SkeletonTitle
Skeleton.Avatar = SkeletonAvatar
Skeleton.Button = SkeletonButton
Skeleton.Card = SkeletonCard
Skeleton.StatCard = SkeletonStatCard
Skeleton.Table = SkeletonTable
Skeleton.List = SkeletonList
Skeleton.InvoiceRow = SkeletonInvoiceRow
Skeleton.Detail = SkeletonDetail

export {
  Skeleton,
  SkeletonText,
  SkeletonTitle,
  SkeletonAvatar,
  SkeletonButton,
  SkeletonCard,
  SkeletonStatCard,
  SkeletonTable,
  SkeletonList,
  SkeletonInvoiceRow,
  SkeletonDetail,
}
export default Skeleton
