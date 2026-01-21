import { forwardRef } from 'react'
import { cn } from '../../lib/utils'

/**
 * Button component with iOS-like styling and animations
 *
 * @param {Object} props
 * @param {'primary' | 'secondary' | 'ghost' | 'destructive' | 'yellow' | 'success'} props.variant - Button style variant
 * @param {'sm' | 'md' | 'lg'} props.size - Button size
 * @param {boolean} props.loading - Show loading spinner
 * @param {boolean} props.disabled - Disable button
 * @param {boolean} props.fullWidth - Make button full width
 * @param {React.ReactNode} props.leftIcon - Icon to show on the left
 * @param {React.ReactNode} props.rightIcon - Icon to show on the right
 * @param {React.ReactNode} props.children - Button content
 */
const Button = forwardRef(({
  variant = 'primary',
  size = 'md',
  loading = false,
  disabled = false,
  fullWidth = false,
  leftIcon,
  rightIcon,
  className,
  children,
  ...props
}, ref) => {
  const isDisabled = disabled || loading

  const baseStyles = `
    inline-flex items-center justify-center gap-2 font-medium
    transition-all duration-fast ease-spring-snappy
    disabled:opacity-50 disabled:cursor-not-allowed
    active:scale-[0.97] disabled:active:scale-100
    focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2
  `

  const variants = {
    primary: `
      bg-dhl-red text-white
      hover:bg-red-700 active:bg-red-800
      focus-visible:ring-dhl-red
    `,
    secondary: `
      bg-gray-100 text-gray-700
      hover:bg-gray-200 active:bg-gray-300
      focus-visible:ring-gray-400
    `,
    ghost: `
      bg-transparent text-gray-700
      hover:bg-gray-100 active:bg-gray-200
      focus-visible:ring-gray-400
    `,
    destructive: `
      bg-red-600 text-white
      hover:bg-red-700 active:bg-red-800
      focus-visible:ring-red-600
    `,
    yellow: `
      bg-dhl-yellow text-gray-900
      hover:bg-yellow-400 active:bg-yellow-500
      focus-visible:ring-dhl-yellow
    `,
    success: `
      bg-emerald-600 text-white
      hover:bg-emerald-700 active:bg-emerald-800
      focus-visible:ring-emerald-600
    `,
  }

  const sizes = {
    sm: 'h-8 px-3 text-sm rounded-md',
    md: 'h-10 px-4 text-sm rounded-lg',
    lg: 'h-12 px-6 text-base rounded-lg',
  }

  return (
    <button
      ref={ref}
      disabled={isDisabled}
      className={cn(
        baseStyles,
        variants[variant],
        sizes[size],
        fullWidth && 'w-full',
        className
      )}
      {...props}
    >
      {loading ? (
        <>
          <Spinner size={size === 'sm' ? 'xs' : 'sm'} color={variant === 'primary' || variant === 'destructive' || variant === 'success' ? 'white' : 'gray'} />
          <span>{children}</span>
        </>
      ) : (
        <>
          {leftIcon && <span className="flex-shrink-0">{leftIcon}</span>}
          {children}
          {rightIcon && <span className="flex-shrink-0">{rightIcon}</span>}
        </>
      )}
    </button>
  )
})

Button.displayName = 'Button'

/**
 * IconButton component - square button for icons only
 */
const IconButton = forwardRef(({
  variant = 'ghost',
  size = 'md',
  loading = false,
  disabled = false,
  className,
  children,
  'aria-label': ariaLabel,
  ...props
}, ref) => {
  const isDisabled = disabled || loading

  const baseStyles = `
    inline-flex items-center justify-center
    transition-all duration-fast ease-spring-snappy
    disabled:opacity-50 disabled:cursor-not-allowed
    active:scale-[0.95] disabled:active:scale-100
    focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2
  `

  const variants = {
    ghost: `
      bg-transparent text-gray-600
      hover:bg-gray-100 active:bg-gray-200
      focus-visible:ring-gray-400
    `,
    secondary: `
      bg-gray-100 text-gray-600
      hover:bg-gray-200 active:bg-gray-300
      focus-visible:ring-gray-400
    `,
    primary: `
      bg-dhl-red text-white
      hover:bg-red-700 active:bg-red-800
      focus-visible:ring-dhl-red
    `,
    destructive: `
      bg-transparent text-red-600
      hover:bg-red-50 active:bg-red-100
      focus-visible:ring-red-600
    `,
  }

  const sizes = {
    sm: 'h-8 w-8 rounded-md',
    md: 'h-10 w-10 rounded-lg',
    lg: 'h-12 w-12 rounded-lg',
  }

  return (
    <button
      ref={ref}
      disabled={isDisabled}
      aria-label={ariaLabel}
      className={cn(
        baseStyles,
        variants[variant],
        sizes[size],
        className
      )}
      {...props}
    >
      {loading ? (
        <Spinner size="sm" color={variant === 'primary' ? 'white' : 'gray'} />
      ) : (
        children
      )}
    </button>
  )
})

IconButton.displayName = 'IconButton'

/**
 * Small spinner for buttons
 */
function Spinner({ size = 'sm', color = 'white' }) {
  const sizeClasses = {
    xs: 'w-3 h-3 border',
    sm: 'w-4 h-4 border-2',
    md: 'w-5 h-5 border-2',
  }

  const colorClasses = {
    white: 'border-white/30 border-t-white',
    gray: 'border-gray-200 border-t-gray-600',
    red: 'border-red-200 border-t-dhl-red',
  }

  return (
    <div
      className={cn(
        'rounded-full animate-spin',
        sizeClasses[size],
        colorClasses[color]
      )}
    />
  )
}

export { Button, IconButton }
export default Button
