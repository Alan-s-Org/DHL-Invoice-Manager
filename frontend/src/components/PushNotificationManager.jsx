import { useState, useEffect } from 'react'
import { getVapidPublicKey, subscribePush, unsubscribePush, testPushNotification, urlBase64ToUint8Array } from '../api'

/**
 * Component to manage Web Push notification subscription
 */
export default function PushNotificationManager() {
  const [isSupported, setIsSupported] = useState(false)
  const [isSubscribed, setIsSubscribed] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [error, setError] = useState(null)
  const [vapidKey, setVapidKey] = useState(null)

  useEffect(() => {
    checkSupport()
  }, [])

  const checkSupport = async () => {
    // Check if push notifications are supported
    if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
      setIsSupported(false)
      setIsLoading(false)
      return
    }

    setIsSupported(true)

    try {
      // Get VAPID public key from server
      const { publicKey } = await getVapidPublicKey()
      setVapidKey(publicKey)

      // Register service worker
      const registration = await navigator.serviceWorker.register('/sw.js')
      await navigator.serviceWorker.ready

      // Check if already subscribed
      const subscription = await registration.pushManager.getSubscription()
      setIsSubscribed(!!subscription)
    } catch (err) {
      console.error('Push setup error:', err)
      if (err.message.includes('not configured')) {
        setIsSupported(false)
      } else {
        setError(err.message)
      }
    } finally {
      setIsLoading(false)
    }
  }

  const handleSubscribe = async () => {
    setIsLoading(true)
    setError(null)

    try {
      // Request notification permission
      const permission = await Notification.requestPermission()
      if (permission !== 'granted') {
        setError('Permission refusée')
        setIsLoading(false)
        return
      }

      // Get service worker registration
      const registration = await navigator.serviceWorker.ready

      // Subscribe to push
      const subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(vapidKey)
      })

      // Send subscription to backend
      await subscribePush(subscription)
      setIsSubscribed(true)
    } catch (err) {
      console.error('Subscribe error:', err)
      setError(err.message)
    } finally {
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
        // Notify backend
        await unsubscribePush(subscription)
        // Unsubscribe locally
        await subscription.unsubscribe()
      }

      setIsSubscribed(false)
    } catch (err) {
      console.error('Unsubscribe error:', err)
      setError(err.message)
    } finally {
      setIsLoading(false)
    }
  }

  const handleTest = async () => {
    setIsLoading(true)
    setError(null)

    try {
      await testPushNotification()
    } catch (err) {
      console.error('Test notification error:', err)
      setError(err.message)
    } finally {
      setIsLoading(false)
    }
  }

  if (!isSupported) {
    return null // Don't show anything if not supported
  }

  return (
    <div className="flex items-center gap-2">
      {error && (
        <span className="text-red-500 text-xs">{error}</span>
      )}

      {isSubscribed ? (
        <>
          <button
            onClick={handleTest}
            disabled={isLoading}
            className="p-2 text-gray-400 hover:text-blue-400 transition-colors"
            title="Tester les notifications"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
            </svg>
          </button>
          <button
            onClick={handleUnsubscribe}
            disabled={isLoading}
            className="p-2 text-green-400 hover:text-red-400 transition-colors"
            title="Désactiver les notifications"
          >
            <svg className="w-5 h-5" fill="currentColor" viewBox="0 0 24 24">
              <path d="M12 22c1.1 0 2-.9 2-2h-4c0 1.1.9 2 2 2zm6-6v-5c0-3.07-1.63-5.64-4.5-6.32V4c0-.83-.67-1.5-1.5-1.5s-1.5.67-1.5 1.5v.68C7.64 5.36 6 7.92 6 11v5l-2 2v1h16v-1l-2-2zm-2 1H8v-6c0-2.48 1.51-4.5 4-4.5s4 2.02 4 4.5v6z"/>
            </svg>
          </button>
        </>
      ) : (
        <button
          onClick={handleSubscribe}
          disabled={isLoading}
          className="p-2 text-gray-500 hover:text-green-400 transition-colors"
          title="Activer les notifications"
        >
          <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
          </svg>
        </button>
      )}

      {isLoading && (
        <svg className="w-4 h-4 animate-spin text-gray-400" fill="none" viewBox="0 0 24 24">
          <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
          <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
      )}
    </div>
  )
}
