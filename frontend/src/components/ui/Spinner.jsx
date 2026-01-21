import { cn } from '../../lib/utils'

/**
 * Spinner component - Loading indicator
 *
 * @param {Object} props
 * @param {'xs' | 'sm' | 'md' | 'lg' | 'xl'} props.size - Spinner size
 * @param {'primary' | 'white' | 'gray' | 'current'} props.color - Spinner color
 * @param {string} props.className - Additional classes
 */
function Spinner({
  size = 'md',
  color = 'primary',
  className,
  ...props
}) {
  const sizes = {
    xs: 'w-3 h-3 border',
    sm: 'w-4 h-4 border-2',
    md: 'w-6 h-6 border-2',
    lg: 'w-8 h-8 border-2',
    xl: 'w-10 h-10 border-3',
  }

  const colors = {
    primary: 'border-gray-200 border-t-dhl-red',
    white: 'border-white/30 border-t-white',
    gray: 'border-gray-200 border-t-gray-600',
    current: 'border-current/20 border-t-current',
  }

  return (
    <div
      role="status"
      aria-label="Loading"
      className={cn(
        'rounded-full animate-spin',
        sizes[size],
        colors[color],
        className
      )}
      {...props}
    />
  )
}

/**
 * LoadingOverlay - Full container loading state
 *
 * @param {Object} props
 * @param {string} props.message - Loading message
 * @param {boolean} props.fullScreen - Cover full screen
 */
function LoadingOverlay({
  message = 'Chargement...',
  fullScreen = false,
  className,
  ...props
}) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center',
        fullScreen ? 'fixed inset-0 bg-white/80 backdrop-blur-sm z-50' : 'py-12',
        className
      )}
      {...props}
    >
      <Spinner size="lg" />
      {message && (
        <p className="mt-3 text-sm text-gray-500">{message}</p>
      )}
    </div>
  )
}

/**
 * LoadingDots - Animated dots loading indicator
 */
function LoadingDots({ className, ...props }) {
  return (
    <span className={cn('inline-flex items-center gap-1', className)} {...props}>
      <span className="w-1.5 h-1.5 bg-current rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
      <span className="w-1.5 h-1.5 bg-current rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
      <span className="w-1.5 h-1.5 bg-current rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
    </span>
  )
}

export { Spinner, LoadingOverlay, LoadingDots }
export default Spinner
