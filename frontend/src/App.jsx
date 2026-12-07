import { useState, useEffect, useRef, useCallback } from 'react'
import { Routes, Route, Link, Navigate, useLocation, useParams, useSearchParams } from 'react-router-dom'
import Home from './components/Home'
import Accounting from './components/Accounting'
import NotificationToast from './components/NotificationToast'
import Feedback from './components/Feedback'
import ShipmentList from './components/ShipmentList'
import OutgoingShipments from './components/OutgoingShipments'
import AllInvoices from './components/AllInvoices'
import Tracking from './components/Tracking'
import LoginPage from './components/LoginPage'
import PaymentReturn from './components/PaymentReturn'
import Settings from './components/Settings'
import SyncButton from './components/SyncButton'
import { getAuthStatus, logout } from './api'

// Old links (/fret, /fddq?search=…, /fret/12) keep working: they open Factures
function LegacyList({ type }) {
  const [params] = useSearchParams()
  const next = new URLSearchParams({ type, status: 'all' })
  if (params.get('search')) next.set('search', params.get('search'))
  return <Navigate to={`/invoices?${next}`} replace />
}

function LegacyDetail({ type }) {
  const { id } = useParams()
  return <Navigate to={`/invoices/${type}/${id}?status=all`} replace />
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
    { path: '/', label: 'Accueil', icon: '📊' },
    { path: '/tracking', label: 'Tracking', icon: '📍' },
    { path: '/invoices', label: 'Factures', icon: '📄' },
    { path: '/shipments', label: 'Expeditions', icon: '📦' },
    { path: '/outgoing', label: 'Envois', icon: '📤' },
    { path: '/accounting', label: 'Comptabilite', icon: '💰' },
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
              <SyncButton />
              <Link
                to="/settings"
                aria-label="Réglages"
                title="Réglages"
                className={`flex items-center justify-center w-10 h-10 rounded-lg ${
                  isActive('/settings') ? 'bg-white text-dhl-red' : 'text-gray-900 hover:bg-yellow-400'
                }`}
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24" aria-hidden="true">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
                  <path strokeLinecap="round" strokeLinejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
              </Link>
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
          </div>
        </div>
      )}

      {/* Main content */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-3 md:px-4 py-4 md:py-6">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/tracking" element={<Tracking />} />
          <Route path="/invoices" element={<AllInvoices />} />
          <Route path="/invoices/:type/:id" element={<AllInvoices />} />
          <Route path="/shipments" element={<ShipmentList />} />
          <Route path="/outgoing" element={<OutgoingShipments />} />
          {/* Former FRET / DDQ screens, now part of Factures */}
          <Route path="/fret" element={<LegacyList type="fret" />} />
          <Route path="/fret/:id" element={<LegacyDetail type="fret" />} />
          <Route path="/fddq" element={<LegacyList type="fddq" />} />
          <Route path="/fddq/:id" element={<LegacyDetail type="fddq" />} />
          <Route path="/accounting" element={<Accounting />} />
          <Route path="/payment-return" element={<PaymentReturn />} />
          <Route path="/settings" element={<Settings onLogout={handleLogout} authEnabled={authState.authEnabled} />} />
        </Routes>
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
                  ? 'text-dhl-red'
                  : 'text-gray-500'
              }`}
            >
              <span className="text-base mb-0.5">{link.icon}</span>
              <span className="truncate w-full text-center px-1">{link.label}</span>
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
      <Feedback />
    </div>
  )
}

export default App
