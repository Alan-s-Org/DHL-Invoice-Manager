/**
 * UI Constants for the DHL Invoice Manager
 * Centralized definitions for colors, statuses, and navigation
 */

// ============================================================================
// INVOICE TYPES
// ============================================================================

export const INVOICE_TYPES = {
  FRET: 'fret',
  DDQ: 'fddq',
}

export const INVOICE_TYPE_CONFIG = {
  fret: {
    label: 'FRET',
    labelLong: 'Facture FRET',
    color: 'blue',
    bgClass: 'bg-blue-100',
    textClass: 'text-blue-700',
    borderClass: 'border-blue-200',
    bgHoverClass: 'hover:bg-blue-50',
  },
  fddq: {
    label: 'DDQ',
    labelLong: 'Facture DDQ',
    color: 'amber',
    bgClass: 'bg-amber-100',
    textClass: 'text-amber-700',
    borderClass: 'border-amber-200',
    bgHoverClass: 'hover:bg-amber-50',
  },
}

// ============================================================================
// PAYMENT STATUS
// ============================================================================

export const PAYMENT_STATUS = {
  PAID: 'paid',
  UNPAID: 'unpaid',
  PENDING: 'pending',
  OVERDUE: 'overdue',
  CREDIT_NOTE: 'credit_note',
}

export const PAYMENT_STATUS_CONFIG = {
  paid: {
    label: 'Payé',
    color: 'emerald',
    bgClass: 'bg-emerald-100',
    textClass: 'text-emerald-700',
    borderClass: 'border-emerald-200',
    dotClass: 'bg-emerald-500',
  },
  unpaid: {
    label: 'À payer',
    color: 'orange',
    bgClass: 'bg-orange-100',
    textClass: 'text-orange-700',
    borderClass: 'border-orange-200',
    dotClass: 'bg-orange-500',
  },
  pending: {
    label: 'En attente',
    color: 'yellow',
    bgClass: 'bg-yellow-100',
    textClass: 'text-yellow-700',
    borderClass: 'border-yellow-200',
    dotClass: 'bg-yellow-500',
  },
  overdue: {
    label: 'En retard',
    color: 'red',
    bgClass: 'bg-red-100',
    textClass: 'text-red-700',
    borderClass: 'border-red-200',
    dotClass: 'bg-red-500',
  },
  credit_note: {
    label: 'Avoir',
    color: 'emerald',
    bgClass: 'bg-emerald-100',
    textClass: 'text-emerald-700',
    borderClass: 'border-emerald-200',
    dotClass: 'bg-emerald-500',
  },
}

// ============================================================================
// TRACKING STATUS
// ============================================================================

export const TRACKING_STATUS = {
  PENDING: 'pending',
  IN_TRANSIT: 'in_transit',
  OUT_FOR_DELIVERY: 'out_for_delivery',
  DELIVERED: 'delivered',
  EXCEPTION: 'exception',
}

export const TRACKING_STATUS_CONFIG = {
  pending: {
    label: 'En attente',
    color: 'gray',
    bgClass: 'bg-gray-100',
    textClass: 'text-gray-700',
    borderClass: 'border-gray-200',
    dotClass: 'bg-gray-400',
  },
  in_transit: {
    label: 'En transit',
    color: 'blue',
    bgClass: 'bg-blue-100',
    textClass: 'text-blue-700',
    borderClass: 'border-blue-200',
    dotClass: 'bg-blue-500',
  },
  out_for_delivery: {
    label: 'En livraison',
    color: 'indigo',
    bgClass: 'bg-indigo-100',
    textClass: 'text-indigo-700',
    borderClass: 'border-indigo-200',
    dotClass: 'bg-indigo-500',
  },
  delivered: {
    label: 'Livré',
    color: 'emerald',
    bgClass: 'bg-emerald-100',
    textClass: 'text-emerald-700',
    borderClass: 'border-emerald-200',
    dotClass: 'bg-emerald-500',
  },
  exception: {
    label: 'Exception',
    color: 'red',
    bgClass: 'bg-red-100',
    textClass: 'text-red-700',
    borderClass: 'border-red-200',
    dotClass: 'bg-red-500',
  },
}

// ============================================================================
// SHIPMENT TYPES
// ============================================================================

export const SHIPMENT_TYPES = {
  INCOMING: 'incoming',
  OUTGOING: 'outgoing',
}

export const SHIPMENT_TYPE_CONFIG = {
  incoming: {
    label: 'Entrant',
    labelShort: 'IN',
    icon: '📥',
    color: 'green',
    bgClass: 'bg-green-100',
    textClass: 'text-green-700',
    borderClass: 'border-green-400',
  },
  outgoing: {
    label: 'Sortant',
    labelShort: 'OUT',
    icon: '📤',
    color: 'blue',
    bgClass: 'bg-blue-100',
    textClass: 'text-blue-700',
    borderClass: 'border-blue-400',
  },
}

// ============================================================================
// STAT CARD COLORS
// ============================================================================

export const STAT_COLORS = {
  blue: {
    bg: 'bg-blue-50',
    text: 'text-blue-600',
    border: 'border-blue-100',
    hover: 'hover:border-blue-300 hover:bg-blue-50/50',
  },
  amber: {
    bg: 'bg-amber-50',
    text: 'text-amber-600',
    border: 'border-amber-100',
    hover: 'hover:border-amber-300 hover:bg-amber-50/50',
  },
  emerald: {
    bg: 'bg-emerald-50',
    text: 'text-emerald-600',
    border: 'border-emerald-100',
    hover: 'hover:border-emerald-300 hover:bg-emerald-50/50',
  },
  red: {
    bg: 'bg-red-50',
    text: 'text-red-600',
    border: 'border-red-100',
    hover: 'hover:border-red-300 hover:bg-red-50/50',
  },
  indigo: {
    bg: 'bg-indigo-50',
    text: 'text-indigo-600',
    border: 'border-indigo-100',
    hover: 'hover:border-indigo-300 hover:bg-indigo-50/50',
  },
  cyan: {
    bg: 'bg-cyan-50',
    text: 'text-cyan-600',
    border: 'border-cyan-100',
    hover: 'hover:border-cyan-300 hover:bg-cyan-50/50',
  },
  purple: {
    bg: 'bg-purple-50',
    text: 'text-purple-600',
    border: 'border-purple-100',
    hover: 'hover:border-purple-300 hover:bg-purple-50/50',
  },
  gray: {
    bg: 'bg-gray-50',
    text: 'text-gray-600',
    border: 'border-gray-100',
    hover: 'hover:border-gray-300 hover:bg-gray-50/50',
  },
}

// ============================================================================
// NAVIGATION
// ============================================================================

export const NAV_ITEMS = [
  { path: '/', label: 'Accueil', icon: '📊', iconName: 'home' },
  { path: '/tracking', label: 'Tracking', icon: '📍', iconName: 'location' },
  { path: '/invoices', label: 'Factures', icon: '📄', iconName: 'document' },
  { path: '/shipments', label: 'Expeditions', icon: '📦', iconName: 'package' },
  { path: '/outgoing', label: 'Envois', icon: '📤', iconName: 'send' },
  { path: '/accounting', label: 'Comptabilite', icon: '💰', iconName: 'money' },
]

// ============================================================================
// UI CONSTANTS
// ============================================================================

export const UI = {
  // Touch targets (iOS HIG)
  TOUCH_TARGET_MIN: 44,
  TOUCH_TARGET_RECOMMENDED: 48,

  // Animation durations (ms)
  DURATION_INSTANT: 100,
  DURATION_FAST: 150,
  DURATION_NORMAL: 250,
  DURATION_SLOW: 350,
  DURATION_SHEET: 400,

  // Z-index layers
  Z_DROPDOWN: 100,
  Z_STICKY: 200,
  Z_MODAL_BACKDROP: 300,
  Z_MODAL: 400,
  Z_SHEET: 500,
  Z_TOAST: 600,

  // Breakpoints (px)
  BREAKPOINT_SM: 640,
  BREAKPOINT_MD: 768,
  BREAKPOINT_LG: 1024,
  BREAKPOINT_XL: 1280,

  // Page sizes
  PAGE_SIZE_DEFAULT: 20,
  PAGE_SIZE_OPTIONS: [10, 20, 50, 100],

  // Toast auto-dismiss (ms)
  TOAST_DURATION: 4000,
  TOAST_DURATION_ERROR: 6000,

  // Debounce delays (ms)
  DEBOUNCE_SEARCH: 300,
  DEBOUNCE_RESIZE: 150,
}

// ============================================================================
// ICONS (SVG paths for common icons)
// ============================================================================

export const ICONS = {
  home: 'M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6',
  document: 'M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z',
  location: 'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z M15 11a3 3 0 11-6 0 3 3 0 016 0z',
  package: 'M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 7m8 4v10M4 7v10l8 4',
  send: 'M12 19l9 2-9-18-9 18 9-2zm0 0v-8',
  money: 'M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z',
  check: 'M5 13l4 4L19 7',
  checkCircle: 'M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z',
  x: 'M6 18L18 6M6 6l12 12',
  xCircle: 'M10 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2m7-2a9 9 0 11-18 0 9 9 0 0118 0z',
  warning: 'M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z',
  info: 'M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z',
  chevronDown: 'M19 9l-7 7-7-7',
  chevronUp: 'M5 15l7-7 7 7',
  chevronRight: 'M9 5l7 7-7 7',
  chevronLeft: 'M15 19l-7-7 7-7',
  plus: 'M12 4v16m8-8H4',
  minus: 'M20 12H4',
  search: 'M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z',
  filter: 'M3 4a1 1 0 011-1h16a1 1 0 011 1v2.586a1 1 0 01-.293.707l-6.414 6.414a1 1 0 00-.293.707V17l-4 4v-6.586a1 1 0 00-.293-.707L3.293 7.293A1 1 0 013 6.586V4z',
  refresh: 'M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15',
  download: 'M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4',
  upload: 'M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12',
  trash: 'M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16',
  edit: 'M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z',
  eye: 'M15 12a3 3 0 11-6 0 3 3 0 016 0z M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z',
  eyeOff: 'M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21',
  menu: 'M4 6h16M4 12h16M4 18h16',
  logout: 'M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1',
}

// ============================================================================
// API ENDPOINTS (for reference)
// ============================================================================

export const API_BASE = '/api'

export const API_ENDPOINTS = {
  // Stats
  STATS: `${API_BASE}/stats`,
  TRACKING_STATS: `${API_BASE}/tracking/stats`,

  // Invoices
  INVOICES_ALL: `${API_BASE}/v2/invoices/all`,
  INVOICES_FRET: `${API_BASE}/invoices`,
  INVOICES_FDDQ: `${API_BASE}/fddq`,

  // Tracking
  TRACKING: `${API_BASE}/tracking`,
  TRACKING_REFRESH_ALL: `${API_BASE}/tracking/refresh-all`,

  // Shipments
  SHIPMENTS: `${API_BASE}/shipments`,
  OUTGOING_SHIPMENTS: `${API_BASE}/outgoing-shipments`,

  // Sync
  SYNC: `${API_BASE}/sync`,
  SYNC_PROGRESS: `${API_BASE}/sync/progress`,

  // Auth
  AUTH_STATUS: `${API_BASE}/auth/status`,
  AUTH_LOGIN: `${API_BASE}/auth/login`,
  AUTH_LOGOUT: `${API_BASE}/auth/logout`,
}
