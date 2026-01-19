import { useState, useEffect } from 'react'
import { login, register, getAuthStatus } from '../api'

function LoginPage({ onLoginSuccess }) {
  const [mode, setMode] = useState('login') // 'login' or 'register'
  const [isMultiTenant, setIsMultiTenant] = useState(true)

  // Form fields
  const [odooUrl, setOdooUrl] = useState('')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [email, setEmail] = useState('')

  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [checkingMode, setCheckingMode] = useState(true)

  // Check if multi-tenant mode on mount
  useEffect(() => {
    const checkMode = async () => {
      try {
        const status = await getAuthStatus()
        setIsMultiTenant(status.multi_tenant !== false)
      } catch (err) {
        // Default to multi-tenant if can't determine
        setIsMultiTenant(true)
      }
      setCheckingMode(false)
    }
    checkMode()
  }, [])

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setIsLoading(true)

    try {
      if (isMultiTenant) {
        // Multi-tenant mode
        if (mode === 'register') {
          await register({ odooUrl, username, password, email: email || username })
        } else {
          await login({ odooUrl, username, password })
        }
      } else {
        // Legacy mode - just password
        await login({ password })
      }
      onLoginSuccess()
    } catch (err) {
      setError(err.message || 'Erreur de connexion')
    } finally {
      setIsLoading(false)
    }
  }

  if (checkingMode) {
    return (
      <div className="min-h-screen bg-gray-100 flex items-center justify-center">
        <div className="text-gray-500">Chargement...</div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-gray-100 flex items-center justify-center p-4">
      <div className="bg-white rounded-lg shadow-lg p-8 w-full max-w-md">
        {/* Header */}
        <div className="text-center mb-6">
          <div className="bg-dhl-yellow rounded-lg p-4 mb-4 inline-block">
            <h1 className="text-2xl font-bold text-gray-900">DHL</h1>
          </div>
          <h2 className="text-xl font-semibold text-gray-800">Gestion Factures</h2>
          {!isMultiTenant && (
            <p className="text-sm text-gray-500 mt-1">Antelope SBH</p>
          )}
        </div>

        {/* Mode tabs for multi-tenant */}
        {isMultiTenant && (
          <div className="flex mb-6 bg-gray-100 rounded-lg p-1">
            <button
              type="button"
              onClick={() => { setMode('login'); setError(''); }}
              className={`flex-1 py-2 text-sm font-medium rounded-md transition-colors ${
                mode === 'login'
                  ? 'bg-white shadow text-gray-900'
                  : 'text-gray-500 hover:text-gray-700'
              }`}
            >
              Connexion
            </button>
            <button
              type="button"
              onClick={() => { setMode('register'); setError(''); }}
              className={`flex-1 py-2 text-sm font-medium rounded-md transition-colors ${
                mode === 'register'
                  ? 'bg-white shadow text-gray-900'
                  : 'text-gray-500 hover:text-gray-700'
              }`}
            >
              Inscription
            </button>
          </div>
        )}

        {/* Error message */}
        {error && (
          <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded text-red-700 text-sm">
            {error}
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit}>
          {isMultiTenant ? (
            <>
              {/* Multi-tenant form */}
              <div className="mb-4">
                <label htmlFor="odooUrl" className="block text-sm font-medium text-gray-700 mb-1">
                  URL Odoo
                </label>
                <input
                  type="text"
                  id="odooUrl"
                  value={odooUrl}
                  onChange={(e) => setOdooUrl(e.target.value)}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                  placeholder="https://monentreprise.odoo.com"
                  required
                />
              </div>

              <div className="mb-4">
                <label htmlFor="username" className="block text-sm font-medium text-gray-700 mb-1">
                  Utilisateur Odoo
                </label>
                <input
                  type="text"
                  id="username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                  placeholder="email@exemple.com"
                  required
                />
              </div>

              <div className="mb-4">
                <label htmlFor="password" className="block text-sm font-medium text-gray-700 mb-1">
                  Mot de passe Odoo
                </label>
                <input
                  type="password"
                  id="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                  placeholder="Mot de passe"
                  required
                />
              </div>

              {mode === 'register' && (
                <div className="mb-4">
                  <label htmlFor="email" className="block text-sm font-medium text-gray-700 mb-1">
                    Email (optionnel)
                  </label>
                  <input
                    type="email"
                    id="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                    placeholder="Si different de l'utilisateur Odoo"
                  />
                </div>
              )}
            </>
          ) : (
            /* Legacy single password form */
            <div className="mb-6">
              <label htmlFor="password" className="block text-sm font-medium text-gray-700 mb-2">
                Mot de passe
              </label>
              <input
                type="password"
                id="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-4 py-3 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                placeholder="Entrez le mot de passe"
                autoFocus
                required
              />
            </div>
          )}

          <button
            type="submit"
            disabled={isLoading || (isMultiTenant ? (!odooUrl || !username || !password) : !password)}
            className="w-full bg-dhl-yellow text-gray-900 font-semibold py-3 px-4 rounded-lg hover:bg-yellow-400 disabled:opacity-50 disabled:cursor-not-allowed transition-colors mt-2"
          >
            {isLoading
              ? (mode === 'register' ? 'Inscription...' : 'Connexion...')
              : (mode === 'register' ? "S'inscrire" : 'Se connecter')
            }
          </button>
        </form>

        {/* Info text */}
        {isMultiTenant && (
          <p className="text-center text-xs text-gray-400 mt-6">
            {mode === 'login'
              ? 'Connectez-vous avec vos identifiants Odoo'
              : 'Vos identifiants Odoo seront valides a la connexion'
            }
          </p>
        )}

        {/* Footer */}
        <p className="text-center text-xs text-gray-400 mt-4">
          Acces securise
        </p>
      </div>
    </div>
  )
}

export default LoginPage
