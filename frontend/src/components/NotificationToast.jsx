import { useState, useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { subscribeGlobalEvents } from '../api'

function NotificationToast() {
  const [notifications, setNotifications] = useState([])
  const eventSourceRef = useRef(null)

  useEffect(() => {
    // Subscribe to global events for notifications
    const es = subscribeGlobalEvents(
      (data) => {
        if (data.type === 'new_unpaid_invoices' && data.invoices?.length > 0) {
          const notification = {
            id: Date.now(),
            type: 'new_unpaid',
            invoices: data.invoices,
            timestamp: new Date(),
          }
          setNotifications(prev => [notification, ...prev].slice(0, 5))
        }
      },
      (error) => {
        console.error('Global events error:', error)
      }
    )

    eventSourceRef.current = es

    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
      }
    }
  }, [])

  const dismissNotification = (id) => {
    setNotifications(prev => prev.filter(n => n.id !== id))
  }

  const formatCurrency = (amount) => {
    return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' }).format(amount || 0)
  }

  if (notifications.length === 0) return null

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-md">
      {notifications.map((notification) => (
        <div
          key={notification.id}
          className="bg-white border-l-4 border-yellow-500 shadow-lg rounded-lg p-4 animate-slide-in"
        >
          <div className="flex items-start justify-between">
            <div className="flex items-center gap-2">
              <svg className="w-5 h-5 text-yellow-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
              </svg>
              <span className="font-medium text-gray-900">
                Nouvelles factures impayees ({notification.invoices.length})
              </span>
            </div>
            <button
              onClick={() => dismissNotification(notification.id)}
              className="text-gray-400 hover:text-gray-600"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <div className="mt-2 space-y-1 max-h-40 overflow-y-auto">
            {notification.invoices.slice(0, 5).map((inv, idx) => (
              <Link
                key={idx}
                to={`/${inv.type === 'fret' ? 'fret' : 'fddq'}/${inv.id}`}
                className="flex items-center justify-between text-sm text-gray-600 hover:bg-gray-50 rounded px-2 py-1"
              >
                <span className="font-mono">{inv.invoice_number}</span>
                <span className={`font-medium ${inv.status === 'overdue' ? 'text-red-600' : 'text-yellow-600'}`}>
                  {formatCurrency(inv.amount)}
                </span>
              </Link>
            ))}
            {notification.invoices.length > 5 && (
              <p className="text-xs text-gray-500 text-center">
                +{notification.invoices.length - 5} autres factures
              </p>
            )}
          </div>

          <div className="mt-2 flex justify-end gap-2">
            <Link
              to="/accounting"
              className="text-xs text-dhl-red hover:underline"
              onClick={() => dismissNotification(notification.id)}
            >
              Voir tout
            </Link>
          </div>
        </div>
      ))}
    </div>
  )
}

export default NotificationToast
