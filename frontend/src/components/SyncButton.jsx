import { useState, useEffect, useRef, useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { startSync, subscribeSyncProgress, getAutoSyncConfig, setAutoSyncConfig } from '../api'

function SyncButton({ onSyncComplete, onNewUnpaidInvoices }) {
  const [syncId, setSyncId] = useState(null)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState(null)
  const [showConfig, setShowConfig] = useState(false)
  const eventSourceRef = useRef(null)
  const queryClient = useQueryClient()

  // Get auto-sync config
  const { data: autoSyncConfig, refetch: refetchConfig } = useQuery({
    queryKey: ['auto-sync-config'],
    queryFn: getAutoSyncConfig,
  })

  // Start sync mutation
  const syncMutation = useMutation({
    mutationFn: startSync,
    onSuccess: (data) => {
      if (data.status === 'already_running') {
        setSyncId(data.sync_id)
        subscribeToProgress(data.sync_id)
      } else if (data.status === 'started') {
        setSyncId(data.sync_id)
        subscribeToProgress(data.sync_id)
      }
      setError(null)
    },
    onError: (err) => {
      console.error('Sync error:', err)
      setError(err.message)
    },
  })

  // Subscribe to sync progress via SSE
  const subscribeToProgress = useCallback((id) => {
    // Close existing connection
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
    }

    const es = subscribeSyncProgress(
      id,
      (data) => {
        setProgress(data)

        // Check if completed or error
        if (data.phase === 'completed') {
          queryClient.invalidateQueries()
          if (onSyncComplete) onSyncComplete()
          if (data.new_unpaid_invoices?.length > 0 && onNewUnpaidInvoices) {
            onNewUnpaidInvoices(data.new_unpaid_invoices)
          }
          setTimeout(() => {
            setSyncId(null)
            setProgress(null)
          }, 3000)
          es.close()
        } else if (data.phase === 'error') {
          setError(data.error || 'Sync failed')
          setTimeout(() => {
            setSyncId(null)
            setProgress(null)
          }, 5000)
          es.close()
        }
      },
      (error) => {
        console.error('SSE error:', error)
        setError('Connection lost')
      }
    )

    eventSourceRef.current = es
  }, [queryClient, onSyncComplete, onNewUnpaidInvoices])

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
      }
    }
  }, [])

  // Update auto-sync config
  const updateConfig = async (enabled, interval) => {
    try {
      await setAutoSyncConfig({ enabled, interval_minutes: interval })
      refetchConfig()
    } catch (e) {
      console.error('Failed to update config:', e)
    }
  }

  const handleClick = () => {
    setError(null)
    syncMutation.mutate()
  }

  const isLoading = syncMutation.isPending || (syncId && progress?.phase !== 'completed' && progress?.phase !== 'error')
  const progressPercent = progress?.progress_percent || 0

  // Phase labels in French
  const phaseLabels = {
    connecting: 'Connexion...',
    fetching_fret: 'Chargement FRET...',
    processing_fret: 'Traitement FRET...',
    fetching_fddq: 'Chargement FDDQ...',
    processing_fddq: 'Traitement FDDQ...',
    parsing_documents: 'Analyse documents...',
    matching: 'Matching AWB...',
    completed: 'Termine!',
    error: 'Erreur',
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        <button
          onClick={handleClick}
          disabled={isLoading}
          className={`px-4 py-2 rounded-lg font-medium text-sm transition-colors relative overflow-hidden ${
            isLoading
              ? 'bg-gray-200 text-gray-600 cursor-not-allowed'
              : 'bg-dhl-red text-white hover:bg-red-700'
          }`}
          style={{ minWidth: '160px' }}
        >
          {/* Progress bar background */}
          {isLoading && (
            <div
              className="absolute inset-0 bg-dhl-red opacity-30 transition-all duration-300"
              style={{ width: `${progressPercent}%` }}
            />
          )}

          <span className="relative flex items-center justify-center gap-2">
            {isLoading ? (
              <>
                <svg
                  className="animate-spin h-4 w-4"
                  xmlns="http://www.w3.org/2000/svg"
                  fill="none"
                  viewBox="0 0 24 24"
                >
                  <circle
                    className="opacity-25"
                    cx="12"
                    cy="12"
                    r="10"
                    stroke="currentColor"
                    strokeWidth="4"
                  />
                  <path
                    className="opacity-75"
                    fill="currentColor"
                    d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                  />
                </svg>
                <span>{progressPercent}%</span>
              </>
            ) : (
              <>
                <svg
                  className="h-4 w-4"
                  xmlns="http://www.w3.org/2000/svg"
                  fill="none"
                  viewBox="0 0 24 24"
                  stroke="currentColor"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
                  />
                </svg>
                Synchroniser
              </>
            )}
          </span>
        </button>

        {/* Auto-sync indicator */}
        <button
          onClick={() => setShowConfig(!showConfig)}
          className={`p-2 rounded-lg transition-colors ${
            autoSyncConfig?.enabled
              ? 'bg-green-100 text-green-700 hover:bg-green-200'
              : 'bg-gray-100 text-gray-500 hover:bg-gray-200'
          }`}
          title={autoSyncConfig?.enabled ? 'Auto-sync active' : 'Auto-sync desactive'}
        >
          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        </button>
      </div>

      {/* Progress details */}
      {isLoading && progress && (
        <div className="bg-white border rounded-lg p-3 shadow-sm text-sm">
          <div className="flex justify-between items-center mb-2">
            <span className="font-medium text-gray-700">
              {phaseLabels[progress.phase] || progress.phase}
            </span>
            <span className="text-gray-500 text-xs">{progressPercent}%</span>
          </div>

          {/* Progress bar */}
          <div className="w-full bg-gray-200 rounded-full h-2 mb-2">
            <div
              className="bg-dhl-red h-2 rounded-full transition-all duration-300"
              style={{ width: `${progressPercent}%` }}
            />
          </div>

          <p className="text-xs text-gray-600 truncate">{progress.message}</p>

          {/* Stats */}
          <div className="flex gap-4 mt-2 text-xs text-gray-500">
            {progress.fret?.total > 0 && (
              <span>FRET: {progress.fret.processed}/{progress.fret.total}</span>
            )}
            {progress.fddq?.total > 0 && (
              <span>FDDQ: {progress.fddq.processed}/{progress.fddq.total}</span>
            )}
            {progress.documents?.total > 0 && (
              <span>Docs: {progress.documents.parsed}/{progress.documents.total}</span>
            )}
          </div>
        </div>
      )}

      {/* Completed message */}
      {progress?.phase === 'completed' && (
        <div className="bg-green-50 border border-green-200 rounded-lg p-3 text-sm text-green-700">
          <div className="flex items-center gap-2">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
            <span>Synchronisation terminee!</span>
          </div>
          <div className="mt-1 text-xs">
            {progress.fret?.new > 0 && <span className="mr-2">+{progress.fret.new} FRET</span>}
            {progress.fddq?.new > 0 && <span className="mr-2">+{progress.fddq.new} FDDQ</span>}
            {progress.matches_new > 0 && <span>+{progress.matches_new} matches</span>}
          </div>
        </div>
      )}

      {/* Error message */}
      {error && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-3 text-sm text-red-700">
          <div className="flex items-center gap-2">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <span>{error}</span>
          </div>
        </div>
      )}

      {/* Auto-sync config */}
      {showConfig && (
        <div className="bg-white border rounded-lg p-3 shadow-sm text-sm">
          <h4 className="font-medium text-gray-700 mb-2">Configuration Auto-Sync</h4>

          <div className="flex items-center justify-between mb-2">
            <span className="text-gray-600">Active</span>
            <button
              onClick={() => updateConfig(!autoSyncConfig?.enabled, autoSyncConfig?.interval_minutes || 15)}
              className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                autoSyncConfig?.enabled ? 'bg-green-500' : 'bg-gray-300'
              }`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                  autoSyncConfig?.enabled ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>
          </div>

          <div className="flex items-center justify-between mb-2">
            <span className="text-gray-600">Intervalle</span>
            <select
              value={autoSyncConfig?.interval_minutes || 15}
              onChange={(e) => updateConfig(autoSyncConfig?.enabled, parseInt(e.target.value))}
              className="border rounded px-2 py-1 text-sm"
            >
              <option value={5}>5 min</option>
              <option value={10}>10 min</option>
              <option value={15}>15 min</option>
              <option value={30}>30 min</option>
              <option value={60}>1 heure</option>
            </select>
          </div>

          {autoSyncConfig?.last_sync && (
            <p className="text-xs text-gray-500">
              Derniere sync: {new Date(autoSyncConfig.last_sync).toLocaleString('fr-FR')}
            </p>
          )}
          {autoSyncConfig?.next_sync && autoSyncConfig?.enabled && (
            <p className="text-xs text-gray-500">
              Prochaine sync: {new Date(autoSyncConfig.next_sync).toLocaleString('fr-FR')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

export default SyncButton
