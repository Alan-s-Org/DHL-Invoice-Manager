import { useState } from 'react'
import { login } from '../api'

function LoginPage({ onLoginSuccess }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setIsLoading(true)

    try {
      await login(password)
      onLoginSuccess()
    } catch (err) {
      setError(err.message || 'Mot de passe incorrect')
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-gray-100 flex items-center justify-center p-4">
      <div className="bg-white rounded-lg shadow-lg p-8 w-full max-w-md">
        {/* Header */}
        <div className="text-center mb-8">
          <div className="bg-dhl-yellow rounded-lg p-4 mb-4 inline-block">
            <h1 className="text-2xl font-bold text-gray-900">DHL</h1>
          </div>
          <h2 className="text-xl font-semibold text-gray-800">Gestion Factures</h2>
          <p className="text-sm text-gray-500 mt-1">Antelope SBH</p>
        </div>

        {/* Error message */}
        {error && (
          <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded text-red-700 text-sm">
            {error}
          </div>
        )}

        {/* Login form */}
        <form onSubmit={handleSubmit}>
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

          <button
            type="submit"
            disabled={isLoading || !password}
            className="w-full bg-dhl-yellow text-gray-900 font-semibold py-3 px-4 rounded-lg hover:bg-yellow-400 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {isLoading ? 'Connexion...' : 'Se connecter'}
          </button>
        </form>

        {/* Footer */}
        <p className="text-center text-xs text-gray-400 mt-8">
          Acces securise
        </p>
      </div>
    </div>
  )
}

export default LoginPage
