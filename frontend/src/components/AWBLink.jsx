import { Link } from 'react-router-dom'

/**
 * Reusable component for clickable AWB numbers.
 * Links to the expeditions page with the AWB number as search parameter.
 *
 * @param {string} awbNumber - The AWB number to display
 * @param {string} className - Optional: additional CSS classes
 * @param {string} size - Optional: 'sm', 'md' (default), 'lg' for different text sizes
 */
function AWBLink({ awbNumber, className = '', size = 'md' }) {
  if (!awbNumber) return null

  const sizeClasses = {
    sm: 'text-sm',
    md: 'text-base',
    lg: 'text-lg',
  }

  const baseClasses = `font-mono font-bold text-dhl-red hover:underline cursor-pointer ${sizeClasses[size] || sizeClasses.md}`

  return (
    <Link
      to={`/expeditions?search=${awbNumber}`}
      className={`${baseClasses} ${className}`}
      onClick={(e) => e.stopPropagation()}
    >
      {awbNumber}
    </Link>
  )
}

export default AWBLink
