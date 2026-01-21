import { forwardRef } from 'react'
import { cn } from '../../lib/utils'

/**
 * Card component with iOS-like styling
 *
 * @param {Object} props
 * @param {'none' | 'sm' | 'md' | 'lg'} props.padding - Card padding
 * @param {boolean} props.hoverable - Enable hover effect
 * @param {boolean} props.pressable - Enable press effect (for clickable cards)
 * @param {boolean} props.bordered - Show border (default true)
 * @param {'sm' | 'md' | 'lg' | 'xl'} props.rounded - Border radius
 */
const Card = forwardRef(({
  padding = 'md',
  hoverable = false,
  pressable = false,
  bordered = true,
  rounded = 'lg',
  className,
  children,
  ...props
}, ref) => {
  const paddingStyles = {
    none: '',
    sm: 'p-2 md:p-3',
    md: 'p-3 md:p-4',
    lg: 'p-4 md:p-5',
  }

  const roundedStyles = {
    sm: 'rounded-md',
    md: 'rounded-lg',
    lg: 'rounded-xl',
    xl: 'rounded-2xl',
  }

  return (
    <div
      ref={ref}
      className={cn(
        'bg-white shadow-card',
        bordered && 'border border-gray-100',
        roundedStyles[rounded],
        paddingStyles[padding],
        hoverable && 'transition-all duration-normal ease-spring-smooth hover:shadow-card-hover hover:border-gray-200',
        pressable && 'cursor-pointer active:scale-[0.99] transition-transform duration-fast ease-spring-snappy',
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
})

Card.displayName = 'Card'

/**
 * Card.Header component
 */
function CardHeader({
  className,
  children,
  actions,
  ...props
}) {
  return (
    <div
      className={cn(
        'flex items-center justify-between gap-2 px-3 md:px-4 py-2 md:py-3 border-b border-gray-100',
        className
      )}
      {...props}
    >
      <div className="font-semibold text-sm md:text-base text-gray-900">
        {children}
      </div>
      {actions && (
        <div className="flex items-center gap-2">
          {actions}
        </div>
      )}
    </div>
  )
}

/**
 * Card.Body component
 */
function CardBody({
  padding = 'md',
  className,
  children,
  ...props
}) {
  const paddingStyles = {
    none: '',
    sm: 'p-2 md:p-3',
    md: 'p-3 md:p-4',
    lg: 'p-4 md:p-5',
  }

  return (
    <div
      className={cn(paddingStyles[padding], className)}
      {...props}
    >
      {children}
    </div>
  )
}

/**
 * Card.Footer component
 */
function CardFooter({
  className,
  children,
  ...props
}) {
  return (
    <div
      className={cn(
        'flex items-center justify-end gap-2 px-3 md:px-4 py-2 md:py-3 border-t border-gray-100 bg-gray-50/50',
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
}

/**
 * StatCard - Pre-styled card for dashboard statistics
 *
 * @param {Object} props
 * @param {string} props.label - Stat label
 * @param {string|number} props.value - Main value
 * @param {string} props.subtitle - Optional subtitle
 * @param {'blue' | 'amber' | 'emerald' | 'red' | 'indigo' | 'cyan' | 'purple' | 'gray'} props.color - Color theme
 * @param {React.ReactNode} props.icon - Icon component
 * @param {React.ReactNode} props.badge - Optional badge content
 * @param {string} props.to - Link destination (if clickable)
 * @param {Function} props.onClick - Click handler (if clickable)
 */
function StatCard({
  label,
  value,
  subtitle,
  color = 'blue',
  icon,
  badge,
  to,
  onClick,
  className,
  ...props
}) {
  const colorMap = {
    blue: {
      bg: 'bg-blue-50',
      text: 'text-blue-600',
      border: 'border-blue-100',
      hoverBorder: 'hover:border-blue-300',
    },
    amber: {
      bg: 'bg-amber-50',
      text: 'text-amber-600',
      border: 'border-amber-100',
      hoverBorder: 'hover:border-amber-300',
    },
    emerald: {
      bg: 'bg-emerald-50',
      text: 'text-emerald-600',
      border: 'border-emerald-100',
      hoverBorder: 'hover:border-emerald-300',
    },
    red: {
      bg: 'bg-red-50',
      text: 'text-red-600',
      border: 'border-red-100',
      hoverBorder: 'hover:border-red-300',
    },
    indigo: {
      bg: 'bg-indigo-50',
      text: 'text-indigo-600',
      border: 'border-indigo-100',
      hoverBorder: 'hover:border-indigo-300',
    },
    cyan: {
      bg: 'bg-cyan-50',
      text: 'text-cyan-600',
      border: 'border-cyan-100',
      hoverBorder: 'hover:border-cyan-300',
    },
    purple: {
      bg: 'bg-purple-50',
      text: 'text-purple-600',
      border: 'border-purple-100',
      hoverBorder: 'hover:border-purple-300',
    },
    gray: {
      bg: 'bg-gray-50',
      text: 'text-gray-600',
      border: 'border-gray-100',
      hoverBorder: 'hover:border-gray-300',
    },
  }

  const colors = colorMap[color] || colorMap.blue
  const isClickable = to || onClick

  const CardWrapper = ({ children }) => {
    if (to) {
      // Import Link dynamically to avoid dependency issues
      const Link = require('react-router-dom').Link
      return (
        <Link to={to} className="block">
          {children}
        </Link>
      )
    }
    return children
  }

  return (
    <CardWrapper>
      <div
        onClick={onClick}
        className={cn(
          'bg-white rounded-2xl border-2 p-5 transition-all duration-normal ease-spring-smooth',
          colors.border,
          isClickable && [
            'cursor-pointer',
            colors.hoverBorder,
            'hover:bg-opacity-50',
            'active:scale-[0.98]',
          ],
          'group',
          className
        )}
        {...props}
      >
        <div className="flex items-start justify-between">
          <div className="flex-1 min-w-0">
            <span className={cn('text-xs font-bold uppercase tracking-wider', colors.text)}>
              {label}
            </span>
            <p className="text-4xl font-black text-gray-900 mt-2 tracking-tight">
              {value}
            </p>
            {subtitle && (
              <p className="text-sm text-gray-500 mt-1 truncate">
                {subtitle}
              </p>
            )}
            {badge && (
              <span className={cn(
                'inline-flex items-center px-2.5 py-1 mt-3 rounded-full text-xs font-semibold',
                colors.bg,
                colors.text
              )}>
                {badge}
              </span>
            )}
          </div>
          {icon && (
            <div className={cn(
              'w-12 h-12 rounded-xl flex items-center justify-center flex-shrink-0 ml-3',
              'transition-transform duration-normal ease-spring-bounce',
              isClickable && 'group-hover:scale-110',
              colors.bg
            )}>
              {icon}
            </div>
          )}
        </div>
      </div>
    </CardWrapper>
  )
}

/**
 * ProgressCard - Card with progress bar (for matching percentage, etc.)
 */
function ProgressCard({
  label,
  percentage,
  description,
  icon,
  color = 'emerald',
  className,
  ...props
}) {
  const colorMap = {
    emerald: {
      bg: 'bg-emerald-50',
      text: 'text-emerald-600',
      border: 'border-emerald-100',
      gradient: 'from-emerald-400 to-emerald-500',
    },
    blue: {
      bg: 'bg-blue-50',
      text: 'text-blue-600',
      border: 'border-blue-100',
      gradient: 'from-blue-400 to-blue-500',
    },
  }

  const colors = colorMap[color] || colorMap.emerald

  return (
    <div
      className={cn(
        'bg-white rounded-2xl border-2 p-5',
        colors.border,
        className
      )}
      {...props}
    >
      <div className="flex items-start justify-between">
        <div className="flex-1">
          <span className={cn('text-xs font-bold uppercase tracking-wider', colors.text)}>
            {label}
          </span>
          <div className="flex items-baseline gap-2 mt-2">
            <p className="text-4xl font-black text-gray-900 tracking-tight">
              {percentage}%
            </p>
            <span className="text-sm font-medium text-gray-400">
              complete
            </span>
          </div>
          <div className="mt-4">
            <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
              <div
                className={cn(
                  'h-full rounded-full transition-all duration-700 ease-out bg-gradient-to-r',
                  colors.gradient
                )}
                style={{ width: `${Math.min(percentage, 100)}%` }}
              />
            </div>
            {description && (
              <p className="text-xs text-gray-500 mt-2 font-medium">
                {description}
              </p>
            )}
          </div>
        </div>
        {icon && (
          <div className={cn(
            'w-12 h-12 rounded-xl flex items-center justify-center flex-shrink-0 ml-3',
            colors.bg
          )}>
            {icon}
          </div>
        )}
      </div>
    </div>
  )
}

// Attach sub-components to Card
Card.Header = CardHeader
Card.Body = CardBody
Card.Footer = CardFooter

export { Card, CardHeader, CardBody, CardFooter, StatCard, ProgressCard }
export default Card
