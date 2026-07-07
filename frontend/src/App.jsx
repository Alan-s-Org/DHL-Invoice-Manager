import { useState, useEffect, useRef, useCallback, lazy, Suspense } from 'react'
import { Routes, Route, Link, useLocation } from 'react-router-dom'
import Dashboard from './components/Dashboard'
import NotificationToast from './components/NotificationToast'
import LoginPage from './components/LoginPage'
import { getAuthStatus, logout } from './api'

// Lazy-load route pages so the initial bundle only carries the dashboard —
// other pages download on first visit (much faster first paint)
const InvoiceList = lazy(() => import('./components/InvoiceList'))
const InvoiceDetail = lazy(() => import('./components/InvoiceDetail'))
const FddqList = lazy(() => import('./components/FddqList'))
const FddqInvoiceDetail = lazy(() => import('./components/FddqInvoiceDetail'))
const Accounting = lazy(() => import('./components/Accounting'))
const ShipmentList = lazy(() => import('./components/ShipmentList'))
const OutgoingShipments = lazy(() => import('./components/OutgoingShipments'))
const AllInvoices = lazy(() => import('./components/AllInvoices'))
const Tracking = lazy(() => import('./components/Tracking'))
const PaymentReturn = lazy(() => import('./components/PaymentReturn'))

// Route transitions: scroll back to top (browser keeps scroll position
// otherwise, which is disorienting when opening a detail page)
function ScrollToTop() {
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])
  return null
}

function RouteFallback() {
  return (
    <div className="flex items-center justify-center h-64">
      <div className="animate-spin rounded-full h-8 w-8 border-4 border-gray-200 border-t-dhl-red"></div>
    </div>
  )
}

function App() {
  const location = useLocation()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [isPWA, setIsPWA] = useState(false)
  const [authState, setAuthState] = useState({
    loading: true,
    authEnabled: false,
    authenticated: false
  })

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
        authenticated: status.authenticated
      })
    } catch (error) {
      // If we get a 401, auth is required
      if (error.message.includes('401') || error.message.includes('Authentication')) {
        setAuthState({
          loading: false,
          authEnabled: true,
          authenticated: false
        })
      } else {
        // Network error or server down - assume no auth
        setAuthState({
          loading: false,
          authEnabled: false,
          authenticated: true
        })
      }
    }
  }

  const handleLogout = async () => {
    await logout()
    setAuthState(prev => ({ ...prev, authenticated: false }))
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
    return <LoginPage onLoginSuccess={() => setAuthState(prev => ({ ...prev, authenticated: true }))} />
  }

  const navLinks = [
    { path: '/', label: 'Accueil', shortLabel: 'Accueil', icon: '📊' },
    { path: '/tracking', label: 'Tracking', shortLabel: 'Tracking', icon: '📍' },
    { path: '/invoices', label: 'Factures', shortLabel: 'Factures', icon: '📄' },
    { path: '/shipments', label: 'Expeditions', shortLabel: 'Expés', icon: '📦' },
    { path: '/outgoing', label: 'Envois', shortLabel: 'Envois', icon: '📤' },
    { path: '/accounting', label: 'Comptabilite', shortLabel: 'Compta', icon: '💰' },
  ]

  const isActive = (path) => {
    if (path === '/') return location.pathname === '/'
    return location.pathname.startsWith(path)
  }

  return (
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

      {/* Desktop Navigation */}
      <nav className="bg-white shadow-sm hidden md:block sticky top-[60px] z-30">
        <div className="max-w-7xl mx-auto px-4">
          <div className="flex gap-1 overflow-x-auto">
            {navLinks.map((link) => (
              <Link
                key={link.path}
                to={link.path}
                className={`px-4 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
                  isActive(link.path)
                    ? 'border-dhl-red text-dhl-red'
                    : 'border-transparent text-gray-600 hover:text-gray-900 hover:border-gray-300'
                }`}
              >
                {link.label}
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
                className={`flex flex-col items-center justify-center p-3 rounded-lg text-xs font-medium ${
                  isActive(link.path)
                    ? 'bg-dhl-yellow text-gray-900'
                    : 'text-gray-600 hover:bg-gray-100'
                }`}
              >
                <span className="text-lg mb-1">{link.icon}</span>
                {link.label}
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
        <ScrollToTop />
        <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/tracking" element={<Tracking />} />
            <Route path="/invoices" element={<AllInvoices />} />
            <Route path="/shipments" element={<ShipmentList />} />
            <Route path="/outgoing" element={<OutgoingShipments />} />
            <Route path="/fret" element={<InvoiceList />} />
            <Route path="/fret/:id" element={<InvoiceDetail />} />
            <Route path="/fddq" element={<FddqList />} />
            <Route path="/fddq/:id" element={<FddqInvoiceDetail />} />
            <Route path="/accounting" element={<Accounting />} />
            <Route path="/payment-return" element={<PaymentReturn />} />
          </Routes>
        </Suspense>
      </main>

      {/* Mobile Bottom Navigation */}
      <nav className="md:hidden fixed bottom-0 left-0 right-0 bg-white border-t shadow-lg z-40 safe-bottom-nav">
        <div className="grid grid-cols-6 gap-0">
          {navLinks.map((link) => (
            <Link
              key={link.path}
              to={link.path}
              className={`flex flex-col items-center justify-center py-2 text-xs ${
                isActive(link.path)
                  ? 'text-dhl-red font-semibold'
                  : 'text-gray-500'
              }`}
            >
              <span className="text-base mb-0.5">{link.icon}</span>
              <span className="truncate w-full text-center px-1">{link.shortLabel || link.label}</span>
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
  )
}

export default App
