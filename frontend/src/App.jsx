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
import InvoiceDetail from './components/InvoiceDetail'
import FddqInvoiceDetail from './components/FddqInvoiceDetail'
import SyncButton, { useLastSyncLabel } from './components/SyncButton'
import { MobileBar, IconBtn, SearchIcon, useIsDesktop } from './components/ui/mk'
import ColisLayout from './components/ColisLayout'
import Colis from './components/Colis'
import CommandPalette, { useCommandPalette } from './components/CommandPalette'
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

const ICONS = {
  home: ['M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z'],
  invoices: ['M6 3h9l4 4v14H6z', 'M9 12h7M9 16h7'],
  parcels: ['M3 7l9-4 9 4v10l-9 4-9-4z', 'M3 7l9 4 9-4M12 11v10'],
  accounts: ['M4 20V10M10 20V4M16 20v-7M22 20H2'],
}

function NavIcon({ name, className = 'w-[22px] h-[22px]' }) {
  return (
    <svg className={className} fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24" aria-hidden="true">
      {ICONS[name].map((d) => <path key={d} d={d} />)}
    </svg>
  )
}

const GearIcon = ({ className = 'w-[18px] h-[18px]' }) => (
  <svg className={className} fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24" aria-hidden="true">
    <circle cx="12" cy="12" r="3" />
    <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1" />
  </svg>
)

// Screens that draw their own phone top bar (title, subtitle, actions)
const OWN_MOBILE_BAR = ['/invoices']

// Screens not yet rebuilt on the mockup grid keep the former page padding
function Padded({ children }) {
  return <div className="max-w-[1248px] mx-auto px-4 md:px-6 py-5 md:py-8">{children}</div>
}

function DefaultMobileBar({ onSearch }) {
  const syncLabel = useLastSyncLabel()
  return (
    <MobileBar
      title="Factures DHL"
      sub={syncLabel}
      right={
        <>
          <IconBtn label="Rechercher" onClick={onSearch}><SearchIcon className="w-5 h-5" /></IconBtn>
          <SyncButton compact />
          <IconBtn label="Réglages" to="/settings"><GearIcon /></IconBtn>
        </>
      }
    />
  )
}

// Four tabs. Colis covers the three parcel screens (Suivi, Expéditions, Envois).
const NAV_LINKS = [
  { path: '/', label: 'Accueil', icon: 'home', match: ['/'] },
  { path: '/invoices', label: 'Factures', icon: 'invoices', match: ['/invoices'] },
  { path: '/colis', label: 'Colis', icon: 'parcels', match: ['/colis', '/tracking', '/shipments', '/outgoing'] },
  { path: '/accounting', label: 'Comptes', icon: 'accounts', match: ['/accounting'] },
]

function App() {
  const location = useLocation()
  const [searchOpen, setSearchOpen] = useCommandPalette()
  const isDesktop = useIsDesktop()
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

  const isActive = (path) => {
    if (path === '/') return location.pathname === '/'
    return location.pathname.startsWith(path)
  }
  const isTabActive = (link) => link.match.some(isActive)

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

      {/* Header: white bar, yellow top border, tabs inline (as in the mockups) */}
      {isDesktop ? (
      <header className="bg-white border-b border-gray-200 border-t-4 border-t-dhl-yellow sticky top-0 z-40 no-print">
        <div className="max-w-[1248px] mx-auto px-6 min-h-[64px] flex flex-wrap items-center gap-6">
          <Link to="/" className="flex items-center gap-2.5 shrink-0 text-gray-900 hover:text-gray-900" aria-label="Accueil">
            <span className="w-8 h-8 rounded-[8px] bg-dhl-yellow flex items-center justify-center text-[12px] font-bold text-dhl-red">SBH</span>
            <span className="font-semibold text-[15px]">Factures DHL</span>
          </Link>

          <nav aria-label="Navigation principale" className="flex gap-1">
            {NAV_LINKS.map((link) => (
              <Link
                key={link.path}
                to={link.path}
                aria-current={isTabActive(link) ? 'page' : undefined}
                className={`px-[14px] py-2 rounded-[8px] text-[14px] font-medium whitespace-nowrap ${
                  isTabActive(link) ? 'bg-gray-900 text-white hover:text-white' : 'text-gray-600 hover:text-dhl-red'
                }`}
              >
                {link.label}
              </Link>
            ))}
          </nav>

          <div className="flex-[1_1_200px] flex flex-wrap items-center justify-end gap-3">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              aria-label="Rechercher (Ctrl K)"
              className="flex items-center gap-2 h-10 w-[300px] max-w-full px-3 rounded-[10px] border border-gray-200 bg-gray-50 text-gray-500 text-[14px]"
            >
              <SearchIcon className="w-4 h-4 shrink-0" />
              <span className="flex-1 text-left truncate">Facture, AWB, client…</span>
              <kbd className="rounded-[4px] border border-gray-200 px-[5px] py-px text-[11px] font-sans text-gray-500">Ctrl K</kbd>
            </button>
            <SyncButton />
            <Link
              to="/settings"
              aria-label="Réglages"
              title="Réglages"
              className={`flex items-center justify-center w-10 h-10 shrink-0 rounded-[10px] border ${
                isActive('/settings') ? 'border-gray-900 bg-gray-900 text-white hover:text-white' : 'border-gray-200 bg-white text-gray-900 hover:text-gray-900 hover:bg-gray-50'
              }`}
            >
              <GearIcon />
            </Link>
          </div>
        </div>
      </header>
      ) : (
        !OWN_MOBILE_BAR.some(isActive) && <DefaultMobileBar onSearch={() => setSearchOpen(true)} />
      )}

      {/* Main content: each screen sets its own width and padding */}
      <main className="flex-1 w-full">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/invoices" element={<AllInvoices />} />
          <Route path="/invoices/:type/:id" element={<AllInvoices />} />
          {/* Full invoice detail (payment proofs, FRET charge lines) */}
          <Route path="/invoices/fret/:id/detail" element={<Padded><InvoiceDetail /></Padded>} />
          <Route path="/invoices/fddq/:id/detail" element={<Padded><FddqInvoiceDetail /></Padded>} />
          <Route element={<Padded><ColisLayout /></Padded>}>
            <Route path="/tracking" element={<Tracking />} />
            <Route path="/shipments" element={<ShipmentList />} />
            <Route path="/outgoing" element={<OutgoingShipments />} />
          </Route>
          <Route path="/colis" element={<Padded><Colis /></Padded>} />
          {/* Former FRET / DDQ screens, now part of Factures */}
          <Route path="/fret" element={<LegacyList type="fret" />} />
          <Route path="/fret/:id" element={<LegacyDetail type="fret" />} />
          <Route path="/fddq" element={<LegacyList type="fddq" />} />
          <Route path="/fddq/:id" element={<LegacyDetail type="fddq" />} />
          <Route path="/accounting" element={<Padded><Accounting /></Padded>} />
          <Route path="/payment-return" element={<Padded><PaymentReturn /></Padded>} />
          <Route path="/settings" element={<Padded><Settings onLogout={handleLogout} authEnabled={authState.authEnabled} /></Padded>} />
        </Routes>
      </main>

      {/* Phone tab bar */}
      <nav aria-label="Navigation principale" className="md:hidden fixed bottom-0 left-0 right-0 z-40 bg-white border-t border-gray-200 safe-bottom-nav no-print">
        <div className="grid grid-cols-4 h-16">
          {NAV_LINKS.map((link) => (
            <Link
              key={link.path}
              to={link.path}
              aria-current={isTabActive(link) ? 'page' : undefined}
              className={`flex flex-col items-center justify-center gap-1 text-[11px] ${
                isTabActive(link) ? 'text-dhl-red font-semibold hover:text-dhl-red' : 'text-gray-500 font-medium hover:text-gray-500'
              }`}
            >
              <NavIcon name={link.icon} />
              {link.label}
            </Link>
          ))}
        </div>
      </nav>
      <div className="h-16 md:hidden safe-bottom-spacer" />

      {/* Notification Toast */}
      <NotificationToast />
      <Feedback />
      <CommandPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
    </div>
  )
}

export default App
