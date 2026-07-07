import { useState, useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { subscribeGlobalEvents } from '../api'
import { invalidateInvoiceQueries } from '../hooks/usePaymentStatus'

function NotificationToast() {
  const [notifications, setNotifications] = useState([])
  const eventSourceRef = useRef(null)
  const queryClient = useQueryClient()

  useEffect(() => {
    // Subscribe to global events for notifications
    const es = subscribeGlobalEvents(
      (data) => {
        // Handle new unpaid invoices
        if (data.type === 'new_unpaid_invoices' && data.invoices?.length > 0) {
          const notification = {
            id: Date.now(),
            type: 'new_unpaid',
            invoices: data.invoices,
            timestamp: new Date(),
          }
          setNotifications(prev => [notification, ...prev].slice(0, 5))
        }

        // Payment status changed (e.g. payment just confirmed) — refresh
        // whatever invoice data is on screen, no user action needed
        if (data.type === 'payment_update' && data.invoices?.length > 0) {
          invalidateInvoiceQueries(queryClient)
          data.invoices.forEach((inv) => {
            queryClient.invalidateQueries({ queryKey: [`${inv.type}-invoice`, String(inv.id)] })
          })
          const paid = data.invoices.filter((inv) => inv.new_status === 'paid')
          if (paid.length > 0) {
            const notification = {
              id: Date.now(),
              type: 'payment_confirmed',
              invoices: paid,
              timestamp: new Date(),
            }
            setNotifications(prev => [notification, ...prev].slice(0, 5))
          }
        }

        // Handle tracking updates
        if (data.type === 'tracking_update') {
          const notification = {
            id: Date.now(),
            type: 'tracking',
            title: data.title,
            body: data.body,
            awb_number: data.awb_number,
            new_status: data.new_status,
            notification_type: data.notification_type,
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
  }, [queryClient])

  const dismissNotification = (id) => {
    setNotifications(prev => prev.filter(n => n.id !== id))
  }

  const formatCurrency = (amount) => {
    return new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' }).format(amount || 0)
  }

  const getTrackingBorderColor = (notificationType) => {
    switch (notificationType) {
      case 'delivered':
        return 'border-green-500'
      case 'exception':
        return 'border-red-500'
      default:
        return 'border-blue-500'
    }
  }

  const getTrackingIcon = (notificationType) => {
    switch (notificationType) {
      case 'delivered':
        return (
          <svg className="w-5 h-5 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
          </svg>
        )
      case 'exception':
        return (
          <svg className="w-5 h-5 text-red-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
          </svg>
        )
      default:
        return (
          <svg className="w-5 h-5 text-blue-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        )
    }
  }

  if (notifications.length === 0) return null

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-md">
      {notifications.map((notification) => (
        <div
          key={notification.id}
          className={`bg-white border-l-4 shadow-lg rounded-lg p-4 animate-slide-in ${
            notification.type === 'tracking'
              ? getTrackingBorderColor(notification.notification_type)
              : notification.type === 'payment_confirmed'
                ? 'border-green-500'
                : 'border-yellow-500'
          }`}
        >
          <div className="flex items-start justify-between">
            <div className="flex items-center gap-2">
              {notification.type === 'tracking' ? (
                getTrackingIcon(notification.notification_type)
              ) : notification.type === 'payment_confirmed' ? (
                <svg className="w-5 h-5 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
              ) : (
                <svg className="w-5 h-5 text-yellow-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
                </svg>
              )}
              <span className="font-medium text-gray-900">
                {notification.type === 'tracking'
                  ? notification.title
                  : notification.type === 'payment_confirmed'
                    ? `Paiement confirme (${notification.invoices.length})`
                    : `Nouvelles factures impayees (${notification.invoices.length})`
                }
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

          {notification.type === 'tracking' ? (
            <div className="mt-2">
              <p className="text-sm text-gray-600">{notification.body}</p>
              <div className="mt-2 flex justify-end">
                <Link
                  to="/tracking"
                  className="text-xs text-dhl-red hover:underline"
                  onClick={() => dismissNotification(notification.id)}
                >
                  Voir le tracking
                </Link>
              </div>
            </div>
          ) : notification.type === 'payment_confirmed' ? (
            <div className="mt-2 space-y-1">
              {notification.invoices.map((inv, idx) => (
                <Link
                  key={idx}
                  to={`/${inv.type === 'fret' ? 'fret' : 'fddq'}/${inv.id}`}
                  className="flex items-center justify-between text-sm text-gray-600 hover:bg-gray-50 rounded px-2 py-1"
                  onClick={() => dismissNotification(notification.id)}
                >
                  <span className="font-mono">{inv.invoice_number}</span>
                  <span className="font-medium text-green-600">Paye ✓</span>
                </Link>
              ))}
            </div>
          ) : (
            <>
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
            </>
          )}
        </div>
      ))}
    </div>
  )
}

export default NotificationToast
