/**
 * API client for DHL Invoice Matcher backend
 */

const API_BASE = '/api'

async function fetchApi(endpoint, options = {}) {
  const response = await fetch(`${API_BASE}${endpoint}`, {
    credentials: 'include',  // Send cookies with requests
    headers: {
      'Content-Type': 'application/json',
      ...options.headers,
    },
    ...options,
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Unknown error' }))
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// Stats
export const fetchStats = () => fetchApi('/stats')

// Sync - All modes now use the same fast API sync
export const startSync = () => fetchApi('/sync', { method: 'POST' })
export const startFetchOnly = () => fetchApi('/sync', { method: 'POST' })  // Same as startSync
export const startMatchParse = () => fetchApi('/sync/match-parse', { method: 'POST' })
export const startFastSync = () => fetchApi('/sync', { method: 'POST' })  // Same as startSync
export const startQuickSync = () => fetchApi('/sync', { method: 'POST' })  // Same as startSync
export const cancelSync = () => fetchApi('/sync/cancel', { method: 'POST' })
export const resetSync = () => fetchApi('/sync/reset', { method: 'POST' })
export const resyncDdqDocuments = (force = false) => fetchApi(`/invoices/fddq/resync-all-documents?force=${force}`, { method: 'POST' })
export const getSyncStatus = (syncId) => fetchApi(`/sync/status/${syncId}`)

// SSE for real-time sync progress
export const subscribeSyncProgress = (syncId, onMessage, onError) => {
  const eventSource = new EventSource(`${API_BASE}/sync/stream/${syncId}`)

  eventSource.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data)
      onMessage(data)
    } catch (e) {
      console.error('Failed to parse SSE message:', e)
    }
  }

  eventSource.onerror = (error) => {
    console.error('SSE error:', error)
    if (onError) onError(error)
    eventSource.close()
  }

  return eventSource
}

// SSE for global events (notifications)
export const subscribeGlobalEvents = (onMessage, onError) => {
  const eventSource = new EventSource(`${API_BASE}/sync/events`)

  eventSource.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data)
      onMessage(data)
    } catch (e) {
      console.error('Failed to parse SSE message:', e)
    }
  }

  eventSource.onerror = (error) => {
    console.error('SSE error:', error)
    if (onError) onError(error)
  }

  return eventSource
}

// Auto-sync config
export const getAutoSyncConfig = () => fetchApi('/sync/auto-config')
export const setAutoSyncConfig = (config) => fetchApi('/sync/auto-config', {
  method: 'POST',
  body: JSON.stringify(config)
})

// Auto-tracking refresh config
export const getAutoTrackingConfig = () => fetchApi('/tracking/auto-config')
export const setAutoTrackingConfig = (config) => fetchApi('/tracking/auto-config', {
  method: 'POST',
  body: JSON.stringify(config)
})

// API usage stats
export const getApiUsage = () => fetchApi('/tracking/api-usage')

// FRET Invoices
export const fetchFretInvoices = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.status) searchParams.set('status', params.status)
  if (params.from) searchParams.set('from', params.from)
  if (params.to) searchParams.set('to', params.to)
  if (params.search) searchParams.set('search', params.search)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)

  const query = searchParams.toString()
  return fetchApi(`/invoices/fret${query ? `?${query}` : ''}`)
}

export const fetchFretInvoice = (id) => fetchApi(`/invoices/fret/${id}`)

// FDDQ Invoices
export const fetchFddqInvoices = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.matched !== undefined) searchParams.set('matched', params.matched)
  if (params.status) searchParams.set('status', params.status)
  if (params.search) searchParams.set('search', params.search)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)

  const query = searchParams.toString()
  return fetchApi(`/invoices/fddq${query ? `?${query}` : ''}`)
}

export const fetchFddqInvoice = (id) => fetchApi(`/invoices/fddq/${id}`)
export const fetchOrphanFddq = () => fetchApi('/invoices/fddq/orphans')

// Toggle FDDQ standalone status (DDQ seule, sans FRET attendu)
export const toggleFddqStandalone = (invoiceId, standalone) =>
  fetchApi(`/invoices/fddq/${invoiceId}/standalone?standalone=${standalone}`, { method: 'PATCH' })

// Update FDDQ invoice (external FRET, origin/destination overrides)
export const updateFddqInvoice = (invoiceId, data) =>
  fetchApi(`/invoices/fddq/${invoiceId}`, {
    method: 'PATCH',
    body: JSON.stringify(data)
  })

// Create PayZen payment transaction for an invoice
export const getPaymentUrl = (invoiceType, invoiceId) =>
  fetchApi(`/invoices/${invoiceType}/${invoiceId}/payment-url`, {
    method: 'POST',
    body: JSON.stringify({
      landing_route: `${window.location.origin}/payment-return?type=${invoiceType}&id=${invoiceId}`,
    }),
  })

// Create PayZen group payment covering every overdue invoice on Odoo
export const getOverduePaymentUrl = () =>
  fetchApi(`/invoices/overdue/payment-url`, {
    method: 'POST',
    body: JSON.stringify({
      landing_route: `${window.location.origin}/payment-return?type=overdue`,
    }),
  })

// Refresh payment status for unpaid invoices from Odoo
export const refreshPaymentStatus = () =>
  fetchApi('/invoices/refresh-payment-status', { method: 'POST' })

// Check Odoo status for a single invoice (with backfill + full diagnostics)
export const checkInvoiceOdooStatus = (invoiceType, invoiceId) =>
  fetchApi(`/invoices/${invoiceType}/${invoiceId}/check-odoo-status`, { method: 'POST' })

// AWB Search
export const searchAwb = (awbNumber) => fetchApi(`/awb/${awbNumber}`)

// PDF URLs
export const getFretPdfUrl = (id) => `${API_BASE}/pdf/fret/${id}`
export const getFddqPdfUrl = (id) => `${API_BASE}/pdf/fddq/${id}`
export const getDocumentPdfUrl = (id) => `${API_BASE}/pdf/document/${id}`
export const getFddqDocumentUrl = (id) => `${API_BASE}/pdf/fddq-document/${id}`

// Payment Proofs
export const getPaymentProofUrl = (id) => `${API_BASE}/payment-proof/${id}`

export const uploadPaymentProof = async (invoiceType, invoiceId, file) => {
  const formData = new FormData()
  formData.append('file', file)

  const response = await fetch(`${API_BASE}/payment-proof/${invoiceType}/${invoiceId}`, {
    method: 'POST',
    body: formData,
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Unknown error' }))
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

export const deletePaymentProof = (proofId) =>
  fetchApi(`/payment-proof/${proofId}`, { method: 'DELETE' })

// Accounting
export const fetchAccountingSummary = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.year) searchParams.set('year', params.year)
  if (params.month) searchParams.set('month', params.month)
  if (params.season) searchParams.set('season', params.season)
  const query = searchParams.toString()
  return fetchApi(`/accounting/summary${query ? `?${query}` : ''}`)
}

export const fetchMonthlyBreakdown = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.year) searchParams.set('year', params.year)
  if (params.season) searchParams.set('season', params.season)
  const query = searchParams.toString()
  return fetchApi(`/accounting/monthly${query ? `?${query}` : ''}`)
}

export const fetchOverdueInvoices = () => fetchApi('/accounting/overdue')

export const getExportUrl = (type, params = {}) => {
  const searchParams = new URLSearchParams()
  searchParams.set('type', type)
  if (params.year) searchParams.set('year', params.year)
  if (params.month) searchParams.set('month', params.month)
  if (params.status) searchParams.set('status', params.status)
  return `${API_BASE}/accounting/export?${searchParams.toString()}`
}

// Exchange Rate
export const fetchExchangeRate = () => fetchApi('/exchange-rate')

// Shipments with EUR conversion (legacy)
export const fetchFretShipments = (fretId) => fetchApi(`/fret/${fretId}/shipments`)
export const fetchShipments = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.fret_id) searchParams.set('fret_id', params.fret_id)
  const query = searchParams.toString()
  return fetchApi(`/shipments${query ? `?${query}` : ''}`)
}

// V2 API - AWB-centric shipments
export const fetchShipmentsV2 = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.status) searchParams.set('status', params.status)
  if (params.direction) searchParams.set('direction', params.direction)
  if (params.search) searchParams.set('search', params.search)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()
  return fetchApi(`/v2/shipments${query ? `?${query}` : ''}`)
}

export const fetchOutgoingShipments = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.status) searchParams.set('status', params.status)
  if (params.search) searchParams.set('search', params.search)
  if (params.include_tracked !== undefined) searchParams.set('include_tracked', params.include_tracked)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()
  return fetchApi(`/v2/outgoing-shipments${query ? `?${query}` : ''}`)
}

export const fetchShipmentDetail = (id) => fetchApi(`/v2/shipments/${id}`)

export const updateShipment = (id, data) =>
  fetchApi(`/v2/shipments/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })

export const deleteShipment = (id) =>
  fetchApi(`/v2/shipments/${id}`, { method: 'DELETE' })

export const addShipmentNote = (shipmentId, content) =>
  fetchApi(`/v2/shipments/${shipmentId}/notes`, {
    method: 'POST',
    body: JSON.stringify({ content }),
  })

export const deleteShipmentNote = (shipmentId, noteId) =>
  fetchApi(`/v2/shipments/${shipmentId}/notes/${noteId}`, {
    method: 'DELETE',
  })

export const fetchAccountingSummaryV2 = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.year) searchParams.set('year', params.year)
  if (params.month) searchParams.set('month', params.month)
  const query = searchParams.toString()
  return fetchApi(`/v2/accounting/summary${query ? `?${query}` : ''}`)
}

// Current sync status (persistent)
export const getCurrentSync = () => fetchApi('/sync/current')

// Reparse OB/IB addresses
export const reparseObAddresses = () =>
  fetchApi('/reparse-ob-addresses', { method: 'POST' })

// Notes
export const fetchInvoiceNotes = (invoiceType, invoiceId) =>
  fetchApi(`/notes/${invoiceType}/${invoiceId}`)

export const createInvoiceNote = (invoiceType, invoiceId, content) =>
  fetchApi(`/notes/${invoiceType}/${invoiceId}`, {
    method: 'POST',
    body: JSON.stringify({ content }),
  })

export const updateInvoiceNote = (noteId, content) =>
  fetchApi(`/notes/${noteId}`, {
    method: 'PUT',
    body: JSON.stringify({ content }),
  })

export const deleteInvoiceNote = (noteId) =>
  fetchApi(`/notes/${noteId}`, { method: 'DELETE' })

// Health
export const healthCheck = () => fetchApi('/health')

// Tracking API
export const fetchTrackedShipments = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.shipment_type) searchParams.set('shipment_type', params.shipment_type)
  if (params.status) searchParams.set('status', params.status)
  if (params.is_active !== undefined) searchParams.set('is_active', params.is_active)
  if (params.search) searchParams.set('search', params.search)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()
  return fetchApi(`/tracking${query ? `?${query}` : ''}`)
}

export const fetchTrackedShipment = (id) => fetchApi(`/tracking/${id}`)

export const createTrackedShipment = (data) =>
  fetchApi('/tracking', {
    method: 'POST',
    body: JSON.stringify(data),
  })

export const updateTrackedShipment = (id, data) =>
  fetchApi(`/tracking/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  })

export const deleteTrackedShipment = (id) =>
  fetchApi(`/tracking/${id}`, { method: 'DELETE' })

export const refreshTrackedShipment = (id) =>
  fetchApi(`/tracking/${id}/refresh`, { method: 'POST' })

export const refreshAllTracking = (sync = true) =>
  fetchApi(`/tracking/refresh-all?sync=${sync}`, { method: 'POST' })

export const cleanupDeliveredTracking = (hours = 48) =>
  fetchApi(`/tracking/cleanup-delivered?hours=${hours}`, { method: 'POST' })

export const matchTrackedWithInvoices = () =>
  fetchApi('/tracking/match-invoices', { method: 'POST' })

export const fetchTrackingStats = () => fetchApi('/tracking/stats')

// Upload receipt PDF for tracked shipment
export const uploadTrackingReceipt = async (trackingId, file) => {
  const formData = new FormData()
  formData.append('file', file)

  const response = await fetch(`${API_BASE}/tracking/${trackingId}/receipt`, {
    method: 'POST',
    credentials: 'include',
    body: formData,
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Upload failed' }))
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// Delete receipt PDF
export const deleteTrackingReceipt = (trackingId) =>
  fetchApi(`/tracking/${trackingId}/receipt`, { method: 'DELETE' })

// Import receipt PDF and create tracking
export const importTrackingReceipt = async (file, label = null) => {
  const formData = new FormData()
  formData.append('file', file)
  if (label) {
    formData.append('label', label)
  }

  const response = await fetch(`${API_BASE}/tracking/import-receipt`, {
    method: 'POST',
    credentials: 'include',
    body: formData,
  })

  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Import failed' }))
    throw new Error(error.detail || `HTTP ${response.status}`)
  }

  return response.json()
}

// Reparse with streaming progress
export const subscribeReparseProgress = (parseType, onMessage, onError) => {
  const eventSource = new EventSource(`${API_BASE}/reparse-stream/${parseType}`)

  eventSource.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data)
      onMessage(data)
      if (data.phase === 'completed' || data.phase === 'error') {
        eventSource.close()
      }
    } catch (e) {
      console.error('Failed to parse SSE message:', e)
    }
  }

  eventSource.onerror = (error) => {
    console.error('Reparse SSE error:', error)
    if (onError) onError(error)
    eventSource.close()
  }

  return eventSource
}

// Authentication API
export const getAuthStatus = () => fetchApi('/auth/status')

/**
 * Login - supports both legacy (password only) and multi-tenant (Odoo credentials) modes
 * @param {Object} credentials - { password } for legacy, { odooUrl, username, password } for multi-tenant
 */
export const login = async (credentials) => {
  // Build body based on what's provided
  const body = credentials.odooUrl
    ? {
        odoo_url: credentials.odooUrl,
        username: credentials.username,
        password: credentials.password,
      }
    : { password: credentials.password }

  const response = await fetch(`${API_BASE}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Connexion echouee' }))
    throw new Error(error.detail || 'Connexion echouee')
  }
  return response.json()
}

/**
 * Register a new user (multi-tenant mode only)
 * @param {Object} credentials - { odooUrl, username, password, email? }
 */
export const register = async (credentials) => {
  const response = await fetch(`${API_BASE}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify({
      odoo_url: credentials.odooUrl,
      username: credentials.username,
      password: credentials.password,
      email: credentials.email,
    }),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: 'Inscription echouee' }))
    throw new Error(error.detail || 'Inscription echouee')
  }
  return response.json()
}

export const logout = () =>
  fetch(`${API_BASE}/auth/logout`, {
    method: 'POST',
    credentials: 'include',
  }).then(r => r.json())

// ============ Observateurs (seers) ============

// Public: soumettre une demande d'acces observateur
export const submitSeerRequest = (data) =>
  fetchApi('/auth/seer-request', {
    method: 'POST',
    body: JSON.stringify(data),
  })

// Admin: liste + stats
export const adminFetchSeers = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.status) searchParams.set('status', params.status)
  if (params.search) searchParams.set('search', params.search)
  if (params.sort) searchParams.set('sort', params.sort)
  if (params.order) searchParams.set('order', params.order)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()
  return fetchApi(`/admin/seers${query ? `?${query}` : ''}`)
}

export const adminFetchSeer = (id) => fetchApi(`/admin/seers/${id}`)

export const adminPermissionsCatalog = () => fetchApi('/admin/seers/permissions-catalog')

export const adminCreateSeer = (data) =>
  fetchApi('/admin/seers', { method: 'POST', body: JSON.stringify(data) })

export const adminApproveSeer = (id, data = {}) =>
  fetchApi(`/admin/seers/${id}/approve`, { method: 'POST', body: JSON.stringify(data) })

export const adminRefuseSeer = (id, reason = null) =>
  fetchApi(`/admin/seers/${id}/refuse`, { method: 'POST', body: JSON.stringify(reason ? { reason } : {}) })

export const adminRevokeSeer = (id) =>
  fetchApi(`/admin/seers/${id}/revoke`, { method: 'POST' })

export const adminUpdateSeer = (id, data) =>
  fetchApi(`/admin/seers/${id}`, { method: 'PATCH', body: JSON.stringify(data) })

export const adminDeleteSeer = (id) =>
  fetchApi(`/admin/seers/${id}`, { method: 'DELETE' })

export const adminBulkSeers = (payload) =>
  fetchApi('/admin/seers/bulk', { method: 'POST', body: JSON.stringify(payload) })

export const adminSeerSessions = (id) => fetchApi(`/admin/seers/${id}/sessions`)

export const adminRevokeSeerSessions = (id) =>
  fetchApi(`/admin/seers/${id}/sessions`, { method: 'DELETE' })

export const adminSeerAudit = (params = {}) => {
  const searchParams = new URLSearchParams()
  if (params.seer_id) searchParams.set('seer_id', params.seer_id)
  if (params.action) searchParams.set('action', params.action)
  if (params.skip) searchParams.set('skip', params.skip)
  if (params.limit) searchParams.set('limit', params.limit)
  const query = searchParams.toString()
  return fetchApi(`/admin/seers/audit${query ? `?${query}` : ''}`)
}

// Push Notifications API
export const getVapidPublicKey = () => fetchApi('/push/vapid-public-key')

export const subscribePush = (subscription) =>
  fetchApi('/push/subscribe', {
    method: 'POST',
    body: JSON.stringify(subscription),
  })

export const unsubscribePush = (subscription) =>
  fetchApi('/push/unsubscribe', {
    method: 'POST',
    body: JSON.stringify(subscription),
  })

export const testPushNotification = () =>
  fetchApi('/push/test', { method: 'POST' })

export const getPushStatus = () => fetchApi('/push/status')

