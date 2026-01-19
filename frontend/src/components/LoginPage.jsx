import { useState } from 'react'
import { login } from '../api'

function LoginPage({ onLoginSuccess }) {
  const odooUrl = 'https://dhl.antelopesbh.fr'  // Hardcoded Odoo URL
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setIsLoading(true)

    try {
      await login({ odooUrl, username, password })
      onLoginSuccess()
    } catch (err) {
      setError(err.message || 'Erreur de connexion')
    } finally {
      setIsLoading(false)
    }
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
        </div>

        {/* Error message */}
        {error && (
          <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded text-red-700 text-sm">
            {error}
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit}>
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
              autoFocus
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

          <button
            type="submit"
            disabled={isLoading || !username || !password}
            className="w-full bg-dhl-yellow text-gray-900 font-semibold py-3 px-4 rounded-lg hover:bg-yellow-400 disabled:opacity-50 disabled:cursor-not-allowed transition-colors mt-2"
          >
            {isLoading ? 'Connexion...' : 'Se connecter'}
          </button>
        </form>

        {/* Footer */}
        <p className="text-center text-xs text-gray-400 mt-6">
          Connectez-vous avec vos identifiants Odoo
        </p>
      </div>
    </div>
  )
}

export default LoginPage
