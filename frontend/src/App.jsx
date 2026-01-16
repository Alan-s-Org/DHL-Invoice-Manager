import { Routes, Route, Link, useLocation } from 'react-router-dom'
import Dashboard from './components/Dashboard'
import InvoiceList from './components/InvoiceList'
import InvoiceDetail from './components/InvoiceDetail'
import FddqList from './components/FddqList'
import MatchList from './components/MatchList'
import AwbSearch from './components/AwbSearch'

function App() {
  const location = useLocation()

  const navLinks = [
    { path: '/', label: 'Dashboard' },
    { path: '/fret', label: 'Factures FRET' },
    { path: '/fddq', label: 'Factures FDDQ' },
    { path: '/matches', label: 'Matches' },
    { path: '/search', label: 'Recherche AWB' },
  ]

  return (
    <div className="min-h-screen">
      {/* Header */}
      <header className="bg-dhl-yellow border-b-4 border-dhl-red">
        <div className="max-w-7xl mx-auto px-4 py-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-4">
              <h1 className="text-2xl font-bold text-gray-900">
                DHL Invoice Matcher
              </h1>
              <span className="text-sm text-gray-700">Antelope SBH</span>
            </div>
          </div>
        </div>
      </header>

      {/* Navigation */}
      <nav className="bg-white shadow-sm">
        <div className="max-w-7xl mx-auto px-4">
          <div className="flex gap-1">
            {navLinks.map((link) => (
              <Link
                key={link.path}
                to={link.path}
                className={`px-4 py-3 text-sm font-medium border-b-2 transition-colors ${
                  location.pathname === link.path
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

      {/* Main content */}
      <main className="max-w-7xl mx-auto px-4 py-6">
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/fret" element={<InvoiceList />} />
          <Route path="/fret/:id" element={<InvoiceDetail />} />
          <Route path="/fddq" element={<FddqList />} />
          <Route path="/matches" element={<MatchList />} />
          <Route path="/search" element={<AwbSearch />} />
        </Routes>
      </main>

      {/* Footer */}
      <footer className="bg-gray-100 border-t mt-auto">
        <div className="max-w-7xl mx-auto px-4 py-4 text-center text-sm text-gray-600">
          DHL Invoice Matcher - Antelope Saint-Barthelemy
        </div>
      </footer>
    </div>
  )
}

export default App
