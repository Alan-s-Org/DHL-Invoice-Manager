import { useState, useEffect, useRef, useCallback } from 'react'
import { Routes, Route, Link, Navigate, useLocation } from 'react-router-dom'
import Dashboard from './components/Dashboard'
import InvoiceList from './components/InvoiceList'
import InvoiceDetail from './components/InvoiceDetail'
import FddqList from './components/FddqList'
import FddqInvoiceDetail from './components/FddqInvoiceDetail'
import Accounting from './components/Accounting'
import NotificationToast from './components/NotificationToast'
import ShipmentList from './components/ShipmentList'
import OutgoingShipments from './components/OutgoingShipments'
import AllInvoices from './components/AllInvoices'
import Tracking from './components/Tracking'
import LoginPage from './components/LoginPage'
import PaymentReturn from './components/PaymentReturn'
import Admin from './components/Admin'
import { getAuthStatus, logout, adminFetchSeers } from './api'
import { PermissionsProvider } from './lib/permissions'

// Section de permission requise pour chaque onglet (observateurs)
const NAV_LINKS = [
  { path: '/', label: 'Accueil', icon: '📊', section: 'dashboard' },
  { path: '/tracking', label: 'Tracking', icon: '📍', section: 'tracking' },
  { path: '/invoices', label: 'Factures', icon: '📄', section: 'invoices' },
  { path: '/shipments', label: 'Expeditions', icon: '📦', section: 'shipments' },
  { path: '/outgoing', label: 'Envois', icon: '📤', section: 'shipments' },
  { path: '/accounting', label: 'Comptabilite', icon: '💰', section: 'accounting' },
]

function App() {
  const location = useLocation()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [isPWA, setIsPWA] = useState(false)
  const [authState, setAuthState] = useState({
    loading: true,
    authEnabled: false,
    authenticated: false,
    status: null
  })
  const [pendingSeerCount, setPendingSeerCount] = useState(0)

  // Pull-to-refresh state
  const [pullDistance, setPullDistance] = useState(0)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const touchStartY = useRef(0)
  const isPulling = useRef(false)
  const PULL_THRESHOLD = 80

  // Detect if running as PWA (standalone mode)
  useEffect(() => {
    const checkPWA = () => {
      const isStandalone = window.matchMedia('(display-mode: standalone)').matches
      const isIOSStandalone = window.navigator.standalone === true
      setIsPWA(isStandalone || isIOSStandalone)
    }
    checkPWA()
    // Listen for display mode changes
    const mediaQuery = window.matchMedia('(display-mode: standalone)')
    mediaQuery.addEventListener('change', checkPWA)
    return () => mediaQuery.removeEventListener('change', checkPWA)
  }, [])

  // Pull-to-refresh handlers (only in PWA mode)
  const handleTouchStart = useCallback((e) => {
    if (!isPWA || isRefreshing) return
    // Only start pull if near top of page (with tolerance for sticky headers)
    const scrollTop = window.scrollY || document.documentElement.scrollTop || 0
    if (scrollTop <= 5) {
      touchStartY.current = e.touches[0].clientY
      isPulling.current = true
    }
  }, [isPWA, isRefreshing])

  const handleTouchMove = useCallback((e) => {
    if (!isPulling.current || !isPWA || isRefreshing) return
    const touchY = e.touches[0].clientY
    const diff = touchY - touchStartY.current
    const scrollTop = window.scrollY || document.documentElement.scrollTop || 0
    // Only pull down, not up, and only when near top
    if (diff > 0 && scrollTop <= 5) {
      // Apply resistance to make it feel natural
      const distance = Math.min(diff * 0.5, PULL_THRESHOLD * 1.5)
      setPullDistance(distance)
      // Prevent default scroll when pulling
      if (distance > 10) {
        e.preventDefault()
      }
    } else if (scrollTop > 5) {
      // User scrolled away from top, cancel pull
      isPulling.current = false
      setPullDistance(0)
    }
  }, [isPWA, isRefreshing])

  const handleTouchEnd = useCallback(() => {
    if (!isPulling.current || !isPWA) return
    isPulling.current = false
    if (pullDistance >= PULL_THRESHOLD) {
      setIsRefreshing(true)
      setPullDistance(PULL_THRESHOLD)
      // Reload the page
      setTimeout(() => {
        window.location.reload()
      }, 300)
    } else {
      setPullDistance(0)
    }
  }, [isPWA, pullDistance])

  // Add touch event listeners
  useEffect(() => {
    if (!isPWA) return
    document.addEventListener('touchstart', handleTouchStart, { passive: true })
    document.addEventListener('touchmove', handleTouchMove, { passive: false })
    document.addEventListener('touchend', handleTouchEnd, { passive: true })
    return () => {
      document.removeEventListener('touchstart', handleTouchStart)
      document.removeEventListener('touchmove', handleTouchMove)
      document.removeEventListener('touchend', handleTouchEnd)
    }
  }, [isPWA, handleTouchStart, handleTouchMove, handleTouchEnd])

  useEffect(() => {
    checkAuth()
  }, [])

  const checkAuth = async () => {
    try {
      const status = await getAuthStatus()
      setAuthState({
        loading: false,
        authEnabled: status.auth_enabled,
        authenticated: status.authenticated,
        status
      })
    } catch (error) {
      // If we get a 401, auth is required
      if (error.message.includes('401') || error.message.includes('Authentication')) {
        setAuthState({
          loading: false,
          authEnabled: true,
          authenticated: false,
          status: null
        })
      } else {
        // Network error or server down - assume no auth
        setAuthState({
          loading: false,
          authEnabled: false,
          authenticated: true,
          status: null
        })
      }
    }
  }

  const isSeer = authState.status?.is_seer === true
  const seerSections = authState.status?.seer?.permissions?.sections || []
  // Un proprietaire connecte en mode multi-comptes administre les observateurs
  const isOwnerAdmin = authState.authenticated && authState.status?.multi_tenant && !isSeer

  // Badge : nombre de demandes d'acces en attente (proprietaires uniquement)
  useEffect(() => {
    if (!isOwnerAdmin) {
      setPendingSeerCount(0)
      return
    }
    let cancelled = false
    const loadPending = async () => {
      try {
        const data = await adminFetchSeers({ limit: 1 })
        if (!cancelled) setPendingSeerCount(data.stats?.pending || 0)
      } catch {
        // silencieux : badge best-effort
      }
    }
    loadPending()
    const interval = setInterval(loadPending, 60000)
    return () => {
      cancelled = true
      clearInterval(interval)
    }
  }, [isOwnerAdmin, location.pathname])

  const handleLogout = async () => {
    await logout()
    setAuthState(prev => ({ ...prev, authenticated: false, status: null }))
  }

  // Show loading while checking auth
  if (authState.loading) {
    return (
      <div className="min-h-screen bg-gray-100 flex items-center justify-center">
        <div className="text-gray-500">Chargement...</div>
      </div>
    )
  }

  // Show login page if auth is required and not authenticated
  if (authState.authEnabled && !authState.authenticated) {
    return <LoginPage onLoginSuccess={checkAuth} />
  }

  // Onglets visibles : filtres par permissions pour les observateurs
  const navLinks = NAV_LINKS.filter(link => !isSeer || seerSections.includes(link.section))
  if (isOwnerAdmin) {
    navLinks.push({ path: '/admin', label: 'Admin', icon: '🛡️', section: null, badge: pendingSeerCount })
  }

  const firstAllowedPath = navLinks.length > 0 ? navLinks[0].path : null

  // Garde d'acces par section pour les observateurs
  const guard = (section, element) => {
    if (isSeer && section && !seerSections.includes(section)) {
      if (firstAllowedPath && firstAllowedPath !== location.pathname) {
        return <Navigate to={firstAllowedPath} replace />
      }
      return (
        <div className="bg-white rounded-lg shadow p-8 text-center text-gray-500">
          <div className="text-4xl mb-3">🔒</div>
          <p className="font-medium text-gray-700 mb-1">Acces non autorise</p>
          <p className="text-sm">Votre compte observateur n'a pas la permission d'afficher cette section.</p>
        </div>
      )
    }
    return element
  }

  const isActive = (path) => {
    if (path === '/') return location.pathname === '/'
    return location.pathname.startsWith(path)
  }

  return (
    <PermissionsProvider authStatus={authState.status}>
    <div className="min-h-screen flex flex-col">
      {/* Pull-to-refresh indicator (PWA only) */}
      {isPWA && pullDistance > 0 && (
        <div
          className="fixed top-0 left-0 right-0 flex justify-center items-center z-50 bg-dhl-yellow transition-transform"
          style={{ height: `${pullDistance}px` }}
        >
          <div className={`transition-transform ${isRefreshing ? 'animate-spin' : ''}`}
            style={{ transform: `rotate(${Math.min(pullDistance / PULL_THRESHOLD * 180, 180)}deg)` }}>
            <svg className="w-6 h-6 text-dhl-red" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
          </div>
          {pullDistance >= PULL_THRESHOLD && !isRefreshing && (
            <span className="ml-2 text-sm text-gray-700">Relacher pour rafraichir</span>
          )}
        </div>
      )}

      {/* Header */}
      <header className="bg-dhl-yellow border-b-4 border-dhl-red sticky top-0 z-40 safe-top">
        <div className="max-w-7xl mx-auto px-3 md:px-4 py-3 md:py-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 md:gap-4">
              <h1 className="text-lg md:text-2xl font-bold text-gray-900">
                Gestion Factures DHL
              </h1>
              <span className="text-xs md:text-sm text-gray-700 hidden sm:inline">SBH</span>
            </div>

            <div className="flex items-center gap-2">
              {/* Logout button (desktop) */}
              {authState.authEnabled && (
                <button
                  onClick={handleLogout}
                  className="hidden md:flex items-center gap-1 px-3 py-1.5 text-sm text-gray-700 hover:bg-yellow-400 rounded"
                  title="Deconnexion"
                >
                  <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1" />
                  </svg>
                  Deconnexion
                </button>
              )}
              {/* Mobile menu button */}
              <button
                onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
                className="md:hidden p-2 rounded-lg hover:bg-yellow-400"
              >
                <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  {mobileMenuOpen ? (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                  ) : (
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
                  )}
                </svg>
              </button>
            </div>
          </div>
        </div>
      </header>

      {/* Bandeau observateur */}
      {isSeer && (
        <div className="bg-amber-100 border-b border-amber-300 text-amber-900 text-xs md:text-sm px-3 md:px-4 py-1.5">
          <div className="max-w-7xl mx-auto flex items-center gap-2">
            <span>👁️</span>
            <span className="truncate">
              Mode consultation — {authState.status?.seer?.name || authState.status?.seer?.email}
              {authState.status?.user?.display_name && (
                <> · donnees de <strong>{authState.status.user.display_name}</strong></>
              )}
            </span>
          </div>
        </div>
      )}

      {/* Desktop Navigation */}
      <nav className="bg-white shadow-sm hidden md:block sticky top-[60px] z-30">
        <div className="max-w-7xl mx-auto px-4">
          <div className="flex gap-1 overflow-x-auto">
            {navLinks.map((link) => (
              <Link
                key={link.path}
                to={link.path}
                className={`px-4 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap inline-flex items-center gap-1.5 ${
                  isActive(link.path)
                    ? 'border-dhl-red text-dhl-red'
                    : 'border-transparent text-gray-600 hover:text-gray-900 hover:border-gray-300'
                }`}
              >
                {link.label}
                {link.badge > 0 && (
                  <span className="bg-dhl-red text-white text-[10px] font-bold rounded-full px-1.5 py-0.5 leading-none">
                    {link.badge}
                  </span>
                )}
              </Link>
            ))}
          </div>
        </div>
      </nav>

      {/* Mobile Navigation Menu */}
      {mobileMenuOpen && (
        <div className="md:hidden bg-white shadow-lg border-b fixed top-[52px] left-0 right-0 z-30">
          <div className="grid grid-cols-3 gap-1 p-2">
            {navLinks.map((link) => (
              <Link
                key={link.path}
                to={link.path}
                onClick={() => setMobileMenuOpen(false)}
                className={`relative flex flex-col items-center justify-center p-3 rounded-lg text-xs font-medium ${
                  isActive(link.path)
                    ? 'bg-dhl-yellow text-gray-900'
                    : 'text-gray-600 hover:bg-gray-100'
                }`}
              >
                <span className="text-lg mb-1">{link.icon}</span>
                {link.label}
                {link.badge > 0 && (
                  <span className="absolute top-1 right-1 bg-dhl-red text-white text-[10px] font-bold rounded-full px-1.5 py-0.5 leading-none">
                    {link.badge}
                  </span>
                )}
              </Link>
            ))}
            {/* Logout button in mobile menu */}
            {authState.authEnabled && (
              <button
                onClick={() => { handleLogout(); setMobileMenuOpen(false); }}
                className="flex flex-col items-center justify-center p-3 rounded-lg text-xs font-medium text-red-600 hover:bg-red-50"
              >
                <span className="text-lg mb-1">🚪</span>
                Deconnexion
              </button>
            )}
          </div>
        </div>
      )}

      {/* Main content */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-3 md:px-4 py-4 md:py-6">
        <Routes>
          <Route path="/" element={guard('dashboard', <Dashboard />)} />
          <Route path="/tracking" element={guard('tracking', <Tracking />)} />
          <Route path="/invoices" element={guard('invoices', <AllInvoices />)} />
          <Route path="/shipments" element={guard('shipments', <ShipmentList />)} />
          <Route path="/outgoing" element={guard('shipments', <OutgoingShipments />)} />
          <Route path="/fret" element={guard('invoices', <InvoiceList />)} />
          <Route path="/fret/:id" element={guard('invoices', <InvoiceDetail />)} />
          <Route path="/fddq" element={guard('invoices', <FddqList />)} />
          <Route path="/fddq/:id" element={guard('invoices', <FddqInvoiceDetail />)} />
          <Route path="/accounting" element={guard('accounting', <Accounting />)} />
          <Route path="/payment-return" element={<PaymentReturn />} />
          <Route
            path="/admin"
            element={isOwnerAdmin
              ? <Admin onPendingCountChange={setPendingSeerCount} />
              : <Navigate to="/" replace />}
          />
        </Routes>
      </main>

      {/* Mobile Bottom Navigation */}
      <nav className="md:hidden fixed bottom-0 left-0 right-0 bg-white border-t shadow-lg z-40 safe-bottom-nav">
        <div
          className="grid gap-0"
          style={{ gridTemplateColumns: `repeat(${navLinks.length}, minmax(0, 1fr))` }}
        >
          {navLinks.map((link) => (
            <Link
              key={link.path}
              to={link.path}
              className={`relative flex flex-col items-center justify-center py-2 text-xs ${
                isActive(link.path)
                  ? 'text-dhl-red'
                  : 'text-gray-500'
              }`}
            >
              <span className="text-base mb-0.5">{link.icon}</span>
              <span className="truncate w-full text-center px-1">{link.label}</span>
              {link.badge > 0 && (
                <span className="absolute top-0.5 right-1/2 translate-x-4 bg-dhl-red text-white text-[9px] font-bold rounded-full px-1 py-0.5 leading-none">
                  {link.badge}
                </span>
              )}
            </Link>
          ))}
        </div>
      </nav>

      {/* Bottom padding for mobile nav */}
      <div className="h-16 md:hidden safe-bottom-spacer" />

      {/* Footer - hidden on mobile */}
      <footer className="hidden md:block bg-gray-100 border-t">
        <div className="max-w-7xl mx-auto px-4 py-4 text-center text-sm text-gray-600">
          Gestion Factures DHL - Saint-Barthélemy — © Alan Strok
        </div>
      </footer>

      {/* Notification Toast */}
      <NotificationToast />
    </div>
    </PermissionsProvider>
  )
}

export default App
