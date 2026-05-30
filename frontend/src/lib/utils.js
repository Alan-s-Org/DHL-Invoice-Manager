/**
 * Utility functions for the DHL Invoice Manager
 */

/**
 * Merge class names conditionally (like clsx/classnames)
 * @param  {...any} inputs - Class names, objects, or arrays
 * @returns {string} Merged class string
 */
export function cn(...inputs) {
  const classes = []

  for (const input of inputs) {
    if (!input) continue

    if (typeof input === 'string') {
      classes.push(input)
    } else if (Array.isArray(input)) {
      const inner = cn(...input)
      if (inner) classes.push(inner)
    } else if (typeof input === 'object') {
      for (const [key, value] of Object.entries(input)) {
        if (value) classes.push(key)
      }
    }
  }

  return classes.join(' ')
}

/**
 * Format a number as currency
 * @param {number|null|undefined} amount - The amount to format
 * @param {string} currency - Currency code (default: EUR)
 * @param {object} options - Additional Intl options
 * @returns {string} Formatted currency string or '-' if invalid
 */
export function formatCurrency(amount, currency = 'EUR', options = {}) {
  if (amount === null || amount === undefined || isNaN(amount)) {
    return '-'
  }

  return new Intl.NumberFormat('fr-FR', {
    style: 'currency',
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
    ...options,
  }).format(amount)
}

/**
 * Format a number as compact currency (for stats)
 * @param {number|null|undefined} amount - The amount to format
 * @param {string} currency - Currency code (default: EUR)
 * @returns {string} Formatted compact currency string
 */
export function formatCurrencyCompact(amount, currency = 'EUR') {
  if (amount === null || amount === undefined || isNaN(amount)) {
    return '-'
  }

  if (Math.abs(amount) >= 1000000) {
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
      notation: 'compact',
      maximumFractionDigits: 1,
    }).format(amount)
  }

  return formatCurrency(amount, currency)
}

/**
 * Format a date string
 * @param {string|Date|null|undefined} dateStr - The date to format
 * @param {object} options - Intl.DateTimeFormat options
 * @returns {string} Formatted date string or '-' if invalid
 */
export function formatDate(dateStr, options = {}) {
  if (!dateStr) return '-'

  // Date-only strings (YYYY-MM-DD) parse as UTC midnight, which shifts the day
  // back in negative-offset timezones (St Barth = UTC-4). Parse them as local.
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
  const date = new Date(normalized)
  if (isNaN(date.getTime())) return '-'

  const defaultOptions = {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }

  return date.toLocaleDateString('fr-FR', { ...defaultOptions, ...options })
}

/**
 * Format a date with time
 * @param {string|Date|null|undefined} dateStr - The date to format
 * @returns {string} Formatted date and time string
 */
export function formatDateTime(dateStr) {
  if (!dateStr) return '-'

  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
  const date = new Date(normalized)
  if (isNaN(date.getTime())) return '-'

  const dateFormatted = date.toLocaleDateString('fr-FR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  })

  const timeFormatted = date.toLocaleTimeString('fr-FR', {
    hour: '2-digit',
    minute: '2-digit',
  })

  return `${dateFormatted} ${timeFormatted}`
}

/**
 * Format relative time (e.g., "il y a 2 heures")
 * @param {string|Date} dateStr - The date to format
 * @returns {string} Relative time string
 */
export function formatRelativeTime(dateStr) {
  if (!dateStr) return '-'

  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
  const date = new Date(normalized)
  if (isNaN(date.getTime())) return '-'

  const now = new Date()
  const diffMs = now - date
  const diffSec = Math.floor(diffMs / 1000)
  const diffMin = Math.floor(diffSec / 60)
  const diffHour = Math.floor(diffMin / 60)
  const diffDay = Math.floor(diffHour / 24)

  if (diffSec < 60) return 'À l\'instant'
  if (diffMin < 60) return `Il y a ${diffMin} min`
  if (diffHour < 24) return `Il y a ${diffHour}h`
  if (diffDay < 7) return `Il y a ${diffDay}j`

  return formatDate(dateStr)
}

/**
 * Check if a date is overdue
 * @param {string|Date} dateStr - The date to check
 * @returns {boolean} True if the date is in the past
 */
export function isOverdue(dateStr) {
  if (!dateStr) return false

  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
  const date = new Date(normalized)
  if (isNaN(date.getTime())) return false

  const today = new Date()
  today.setHours(0, 0, 0, 0)

  return date < today
}

/**
 * Truncate text with ellipsis
 * @param {string} text - The text to truncate
 * @param {number} maxLength - Maximum length
 * @returns {string} Truncated text
 */
export function truncate(text, maxLength = 50) {
  if (!text) return ''
  if (text.length <= maxLength) return text
  return text.slice(0, maxLength - 3) + '...'
}

/**
 * Debounce a function
 * @param {Function} fn - The function to debounce
 * @param {number} delay - Delay in milliseconds
 * @returns {Function} Debounced function
 */
export function debounce(fn, delay = 300) {
  let timeoutId
  return function (...args) {
    clearTimeout(timeoutId)
    timeoutId = setTimeout(() => fn.apply(this, args), delay)
  }
}

/**
 * Generate a unique ID
 * @param {string} prefix - Optional prefix
 * @returns {string} Unique ID
 */
export function uniqueId(prefix = '') {
  return prefix + Math.random().toString(36).slice(2, 11)
}

/**
 * Clamp a number between min and max
 * @param {number} value - The value to clamp
 * @param {number} min - Minimum value
 * @param {number} max - Maximum value
 * @returns {number} Clamped value
 */
export function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max)
}

/**
 * Check if the app is running as a PWA
 * @returns {boolean} True if running as PWA
 */
export function isPWA() {
  return window.matchMedia('(display-mode: standalone)').matches ||
         window.navigator.standalone === true
}

/**
 * Check if reduced motion is preferred
 * @returns {boolean} True if reduced motion is preferred
 */
export function prefersReducedMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}
