import { useState } from 'react'
import { login } from '../api'

const field = 'h-11 w-full box-border border border-gray-300 rounded-[10px] px-3 text-[15px] text-gray-900 bg-white focus:outline-none focus:border-gray-900 focus-visible:ring-1 focus-visible:ring-gray-900 focus-visible:ring-offset-0'
const label = 'flex flex-col gap-1.5 text-[13px] font-medium text-gray-700'

/** Sign-in with the Odoo Antelope portal account (mockup "Connexion"). */
function LoginPage({ onLoginSuccess }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [isLoading, setIsLoading] = useState(false)

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setIsLoading(true)
    try {
      await login({ username, password })
      onLoginSuccess()
    } catch (err) {
      setError(err.message || 'Connexion impossible')
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <div className="min-h-[100dvh] bg-gray-50 border-t-4 border-t-dhl-yellow flex items-center justify-center p-6 box-border">
      <form
        onSubmit={handleSubmit}
        className="w-[400px] max-w-full bg-white border border-gray-200 rounded-[14px] p-6 sm:p-8 flex flex-col gap-[18px] box-border"
      >
        <div className="flex items-center gap-2.5">
          <div className="w-10 h-10 rounded-[10px] bg-dhl-yellow flex items-center justify-center font-bold text-[13px] text-dhl-red">SBH</div>
          <span className="font-semibold text-[17px] text-gray-900">Factures DHL</span>
        </div>
        <div className="flex flex-col gap-1">
          <h1 className="m-0 text-[22px] font-bold text-gray-900">Connexion</h1>
          <p className="m-0 text-[14px] text-gray-600">Avec ton compte du portail Odoo Antelope</p>
        </div>

        {error && (
          <p role="alert" className="m-0 px-3 py-2.5 rounded-[10px] bg-[#FEF2F2] border border-[#FECACA] text-[13px] text-[#B91C1C]">
            {error}
          </p>
        )}

        <label className={label}>
          Utilisateur Odoo
          <input
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            className={field}
            autoFocus
            required
          />
        </label>
        <label className={label}>
          Mot de passe
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={field}
            required
          />
        </label>

        <button
          type="submit"
          disabled={isLoading || !username || !password}
          className="h-[46px] rounded-[10px] bg-gray-900 text-white text-[15px] font-semibold border-0 hover:bg-black disabled:opacity-60 disabled:cursor-default"
        >
          {isLoading ? 'Connexion…' : 'Se connecter'}
        </button>
        <p className="m-0 text-[12px] leading-[1.5] text-gray-500">
          L'adresse du portail est fixée par le serveur : elle n'est plus envoyée par le navigateur.
        </p>
      </form>
    </div>
  )
}

export default LoginPage
