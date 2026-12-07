import { useState, useEffect } from 'react'
import { getVapidPublicKey, subscribePush, unsubscribePush, testPushNotification, getPushStatus } from '../api'

/**
 * Convert base64 URL-safe string to Uint8Array for VAPID key
 */
function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4)
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/')
  const rawData = window.atob(base64)
  const outputArray = new Uint8Array(rawData.length)
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i)
  }
  return outputArray
}

function PushNotificationManager({ compact = false, renderRow }) {
  const [isSupported, setIsSupported] = useState(false)
  const [isSubscribed, setIsSubscribed] = useState(false)
  const [isPwaInstalled, setIsPwaInstalled] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState(null)
  const [pushStatus, setPushStatus] = useState(null)
  const [testSent, setTestSent] = useState(false)
  const [showTooltip, setShowTooltip] = useState(false)

  useEffect(() => {
    checkPushSupport()
  }, [])

  const checkPushSupport = async () => {
    setIsLoading(true)
    setError(null)

    try {
      // Check if running as installed PWA
      const isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
        window.navigator.standalone === true

      setIsPwaInstalled(isStandalone)

      // Check service worker and push support
      if (!('serviceWorker' in navigator)) {
        setError('Service Worker non supporte')
        setIsLoading(false)
        return
      }

      if (!('PushManager' in window)) {
        setError('Push non supporte')
        setIsLoading(false)
        return
      }

      setIsSupported(true)

      // Check backend push status
      try {
        const status = await getPushStatus()
        setPushStatus(status)
        if (!status.configured) {
          setError('VAPID non configure')
          setIsLoading(false)
          return
        }
      } catch (e) {
        console.error('Failed to check push status:', e)
        setError('Serveur indisponible')
        setIsLoading(false)
        return
      }

      // Check if service worker is registered with timeout
      try {
        const registrations = await navigator.serviceWorker.getRegistrations()
        if (registrations.length === 0) {
          setIsSubscribed(false)
          setIsLoading(false)
          return
        }

        const timeoutPromise = new Promise((_, reject) =>
          setTimeout(() => reject(new Error('Timeout')), 5000)
        )
        const registration = await Promise.race([
          navigator.serviceWorker.ready,
          timeoutPromise
        ])

        const subscription = await registration.pushManager.getSubscription()
        setIsSubscribed(!!subscription)
      } catch (e) {
        console.error('Service worker check failed:', e)
        setIsSubscribed(false)
      }

    } catch (e) {
      console.error('Error checking push support:', e)
      setError(e.message)
    }

    setIsLoading(false)
  }

  const handleSubscribe = async () => {
    setIsLoading(true)
    setError(null)

    try {
      const { public_key } = await getVapidPublicKey()
      const applicationServerKey = urlBase64ToUint8Array(public_key)

      const permission = await Notification.requestPermission()
      if (permission !== 'granted') {
        setError('Permission refusee')
        setIsLoading(false)
        return
      }

      let registration
      try {
        const timeoutPromise = new Promise((_, reject) =>
          setTimeout(() => reject(new Error('Timeout')), 10000)
        )
        registration = await Promise.race([
          navigator.serviceWorker.ready,
          timeoutPromise
        ])
      } catch (e) {
        setError('Service worker indisponible')
        setIsLoading(false)
        return
      }

      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey
      })

      const subscriptionJson = subscription.toJSON()
      await subscribePush({
        endpoint: subscriptionJson.endpoint,
        keys: subscriptionJson.keys
      })

      setIsSubscribed(true)
      setIsLoading(false)

    } catch (e) {
      console.error('Subscribe error:', e)
      setError(e.message)
      setIsLoading(false)
    }
  }

  const handleUnsubscribe = async () => {
    setIsLoading(true)
    setError(null)

    try {
      const registration = await navigator.serviceWorker.ready
      const subscription = await registration.pushManager.getSubscription()

      if (subscription) {
        const subscriptionJson = subscription.toJSON()
        await unsubscribePush({
          endpoint: subscriptionJson.endpoint,
          keys: subscriptionJson.keys
        })
        await subscription.unsubscribe()
      }

      setIsSubscribed(false)
      await checkPushSupport()

    } catch (e) {
      console.error('Unsubscribe error:', e)
      setError(e.message)
    }

    setIsLoading(false)
  }

  const handleTestNotification = async () => {
    setTestSent(false)
    try {
      await testPushNotification()
      setTestSent(true)
      setTimeout(() => setTestSent(false), 3000)
    } catch (e) {
      setError(e.message)
    }
  }

  // Settings row: status text plus controls, laid out by the caller
  if (renderRow) {
    const configured = isSupported && pushStatus?.configured
    const hint = isLoading
      ? 'Vérification…'
      : error
        ? `Indisponible : ${error}`
        : isSubscribed ? 'Activées' : 'Désactivées'
    return renderRow({
      hint,
      subscribed: isSubscribed,
      busy: isLoading,
      configured,
      testSent,
      toggle: () => (isSubscribed ? handleUnsubscribe() : handleSubscribe()),
      test: handleTestNotification,
    })
  }

  // Compact version - just a button with tooltip
  if (compact) {
    return (
      <div className="relative">
        <button
          onClick={isSubscribed ? handleUnsubscribe : handleSubscribe}
          onMouseEnter={() => setShowTooltip(true)}
          onMouseLeave={() => setShowTooltip(false)}
          disabled={isLoading || !isSupported || !pushStatus?.configured}
          className={`p-2 rounded-lg transition-colors disabled:opacity-50 ${
            isSubscribed
              ? 'bg-green-100 text-green-700 hover:bg-green-200'
              : 'bg-gray-100 text-gray-500 hover:bg-gray-200'
          }`}
          title={isSubscribed ? 'Notifications actives' : 'Activer les notifications'}
        >
          {isLoading ? (
            <div className="w-4 h-4 border-2 border-current border-t-transparent rounded-full animate-spin" />
          ) : (
            <svg className="w-4 h-4" fill={isSubscribed ? 'currentColor' : 'none'} stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
            </svg>
          )}
        </button>

        {/* Tooltip/dropdown on hover */}
        {showTooltip && !isLoading && (
          <div className="absolute right-0 top-full mt-1 w-56 bg-white border rounded-lg shadow-lg p-3 z-20 text-sm">
            <div className="flex items-center justify-between mb-2">
              <span className="font-medium">Notifications</span>
              {isSubscribed && (
                <button
                  onClick={(e) => { e.stopPropagation(); handleTestNotification() }}
                  className="text-xs px-2 py-1 bg-blue-100 text-blue-700 rounded hover:bg-blue-200"
                >
                  Test
                </button>
              )}
            </div>

            {error ? (
              <p className="text-red-600 text-xs">{error}</p>
            ) : isSubscribed ? (
              <p className="text-green-600 text-xs">Actives - cliquez pour desactiver</p>
            ) : (
              <p className="text-gray-500 text-xs">Cliquez pour activer les notifications</p>
            )}

            {testSent && (
              <p className="text-green-600 text-xs mt-1">Test envoye!</p>
            )}

            {!isPwaInstalled && isSupported && (
              <p className="text-yellow-600 text-xs mt-2">
                iPhone: ajoutez l'app a l'ecran d'accueil
              </p>
            )}
          </div>
        )}
      </div>
    )
  }

  // Full version (fallback)
  return (
    <div className="bg-white rounded-lg shadow p-4 mb-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="font-medium text-gray-900 flex items-center gap-2">
          <span className="text-lg">🔔</span>
          Notifications Push
        </h3>
        {pushStatus && (
          <span className="text-xs text-gray-500">
            {pushStatus.active_subscriptions} abonne(s)
          </span>
        )}
      </div>

      {!isPwaInstalled && isSupported && (
        <div className="mb-3 p-2 bg-yellow-50 border border-yellow-200 rounded text-sm text-yellow-800">
          <strong>iPhone:</strong> Pour recevoir les notifications, ajoutez l'app a l'ecran d'accueil
        </div>
      )}

      {error && (
        <div className="mb-3 p-2 bg-red-50 border border-red-200 rounded text-sm text-red-700">
          {error}
        </div>
      )}

      {testSent && (
        <div className="mb-3 p-2 bg-green-50 border border-green-200 rounded text-sm text-green-700">
          Notification de test envoyee!
        </div>
      )}

      {isLoading && (
        <div className="flex items-center gap-2 text-gray-500">
          <div className="w-4 h-4 border-2 border-gray-300 border-t-gray-600 rounded-full animate-spin"></div>
          <span className="text-sm">Verification...</span>
        </div>
      )}

      {!isLoading && isSupported && pushStatus?.configured && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            {isSubscribed ? (
              <>
                <span className="text-green-600 flex items-center gap-1">
                  <svg className="w-5 h-5" fill="currentColor" viewBox="0 0 20 20">
                    <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clipRule="evenodd" />
                  </svg>
                  Active
                </span>
                <button
                  onClick={handleUnsubscribe}
                  disabled={isLoading}
                  className="px-3 py-1.5 text-sm border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-50"
                >
                  Desactiver
                </button>
                <button
                  onClick={handleTestNotification}
                  className="px-3 py-1.5 text-sm bg-blue-500 text-white rounded hover:bg-blue-600"
                >
                  Tester
                </button>
              </>
            ) : (
              <>
                <span className="text-gray-500 flex items-center gap-1">
                  <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
                  </svg>
                  Desactive
                </span>
                <button
                  onClick={handleSubscribe}
                  disabled={isLoading}
                  className="px-3 py-1.5 text-sm bg-dhl-yellow text-gray-900 rounded hover:bg-yellow-400 font-medium disabled:opacity-50"
                >
                  Activer les notifications
                </button>
              </>
            )}
          </div>

          <p className="text-xs text-gray-500">
            Recevez une notification pour: changement statut colis, nouvelles factures telechargees
          </p>
        </div>
      )}

      {!isLoading && !isSupported && !error && (
        <p className="text-sm text-gray-500">
          Les notifications push ne sont pas supportees par votre navigateur.
        </p>
      )}
    </div>
  )
}

export default PushNotificationManager
