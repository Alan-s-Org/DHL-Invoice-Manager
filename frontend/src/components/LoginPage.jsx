import { useState } from 'react'
import { login, submitSeerRequest } from '../api'

function LoginPage({ onLoginSuccess }) {
  const odooUrl = 'https://dhl.antelopesbh.fr'  // Hardcoded Odoo URL
  const [view, setView] = useState('login')  // 'login' | 'request' | 'requested'
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)

  // Formulaire de demande d'acces observateur
  const [reqName, setReqName] = useState('')
  const [reqEmail, setReqEmail] = useState('')
  const [reqPassword, setReqPassword] = useState('')
  const [reqPassword2, setReqPassword2] = useState('')
  const [reqMessage, setReqMessage] = useState('')
  const [requestedInfo, setRequestedInfo] = useState('')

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

  const handleRequestSubmit = async (e) => {
    e.preventDefault()
    setError('')

    if (reqPassword !== reqPassword2) {
      setError('Les mots de passe ne correspondent pas')
      return
    }
    if (reqPassword.length < 8) {
      setError('Le mot de passe doit contenir au moins 8 caracteres')
      return
    }

    setIsLoading(true)
    try {
      const result = await submitSeerRequest({
        name: reqName,
        email: reqEmail,
        password: reqPassword,
        message: reqMessage,
      })
      setRequestedInfo(result.message || 'Votre demande a ete envoyee.')
      setView('requested')
    } catch (err) {
      setError(err.message || 'Erreur lors de la demande')
    } finally {
      setIsLoading(false)
    }
  }

  const switchView = (nextView) => {
    setError('')
    setView(nextView)
  }

  return (
    <div className="min-h-screen bg-gray-100 flex items-center justify-center p-4">
      <div className="bg-white rounded-lg shadow-lg p-8 w-full max-w-md">
        {/* Header */}
        <div className="text-center mb-6">
          <div className="bg-dhl-yellow rounded-lg p-4 mb-4 inline-block">
            <h1 className="text-2xl font-bold text-gray-900">DHL</h1>
          </div>
          <h2 className="text-xl font-semibold text-gray-800">
            {view === 'login' ? 'Gestion Factures' : "Demande d'acces"}
          </h2>
        </div>

        {/* Error message */}
        {error && (
          <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded text-red-700 text-sm">
            {error}
          </div>
        )}

        {view === 'login' && (
          <>
            {/* Form */}
            <form onSubmit={handleSubmit}>
              <div className="mb-4">
                <label htmlFor="username" className="block text-sm font-medium text-gray-700 mb-1">
                  Utilisateur Odoo ou email observateur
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
                  Mot de passe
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
            <p className="text-center text-sm mt-2">
              <button
                type="button"
                onClick={() => switchView('request')}
                className="text-gray-600 hover:text-dhl-red underline"
              >
                Pas de compte Odoo ? Demander un acces
              </button>
            </p>
          </>
        )}

        {view === 'request' && (
          <>
            <p className="text-sm text-gray-600 mb-4">
              Demandez un acces observateur : l'administrateur devra approuver
              votre demande avant votre premiere connexion.
            </p>
            <form onSubmit={handleRequestSubmit}>
              <div className="mb-3">
                <label htmlFor="req-name" className="block text-sm font-medium text-gray-700 mb-1">
                  Nom complet
                </label>
                <input
                  type="text"
                  id="req-name"
                  value={reqName}
                  onChange={(e) => setReqName(e.target.value)}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                  placeholder="Jean Dupont"
                  autoFocus
                  required
                />
              </div>

              <div className="mb-3">
                <label htmlFor="req-email" className="block text-sm font-medium text-gray-700 mb-1">
                  Email
                </label>
                <input
                  type="email"
                  id="req-email"
                  value={reqEmail}
                  onChange={(e) => setReqEmail(e.target.value)}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                  placeholder="email@exemple.com"
                  required
                />
              </div>

              <div className="mb-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="req-password" className="block text-sm font-medium text-gray-700 mb-1">
                    Mot de passe
                  </label>
                  <input
                    type="password"
                    id="req-password"
                    value={reqPassword}
                    onChange={(e) => setReqPassword(e.target.value)}
                    className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                    placeholder="8 caracteres min."
                    minLength={8}
                    required
                  />
                </div>
                <div>
                  <label htmlFor="req-password2" className="block text-sm font-medium text-gray-700 mb-1">
                    Confirmation
                  </label>
                  <input
                    type="password"
                    id="req-password2"
                    value={reqPassword2}
                    onChange={(e) => setReqPassword2(e.target.value)}
                    className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors"
                    placeholder="Repetez"
                    minLength={8}
                    required
                  />
                </div>
              </div>

              <div className="mb-4">
                <label htmlFor="req-message" className="block text-sm font-medium text-gray-700 mb-1">
                  Message pour l'administrateur <span className="text-gray-400">(optionnel)</span>
                </label>
                <textarea
                  id="req-message"
                  value={reqMessage}
                  onChange={(e) => setReqMessage(e.target.value)}
                  rows={2}
                  className="w-full px-4 py-2.5 border border-gray-300 rounded-lg focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none transition-colors resize-none"
                  placeholder="Qui etes-vous et pourquoi avez-vous besoin d'un acces ?"
                />
              </div>

              <button
                type="submit"
                disabled={isLoading || !reqName || !reqEmail || !reqPassword || !reqPassword2}
                className="w-full bg-dhl-yellow text-gray-900 font-semibold py-3 px-4 rounded-lg hover:bg-yellow-400 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              >
                {isLoading ? 'Envoi...' : 'Envoyer la demande'}
              </button>
            </form>

            <p className="text-center text-sm mt-4">
              <button
                type="button"
                onClick={() => switchView('login')}
                className="text-gray-600 hover:text-dhl-red underline"
              >
                ← Retour a la connexion
              </button>
            </p>
          </>
        )}

        {view === 'requested' && (
          <div className="text-center">
            <div className="text-5xl mb-4">📨</div>
            <p className="text-gray-800 font-medium mb-2">Demande envoyee !</p>
            <p className="text-sm text-gray-600 mb-6">{requestedInfo}</p>
            <button
              type="button"
              onClick={() => switchView('login')}
              className="w-full bg-dhl-yellow text-gray-900 font-semibold py-3 px-4 rounded-lg hover:bg-yellow-400 transition-colors"
            >
              Retour a la connexion
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

export default LoginPage
