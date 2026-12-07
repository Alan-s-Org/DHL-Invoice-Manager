import { useState, useEffect, useRef, useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { startSync, cancelSync, resetSync, subscribeSyncProgress, getAutoSyncConfig, getCurrentSync } from '../api'
import { formatRelativeTime } from '../lib/utils'

/**
 * The one Synchroniser button, shown in the header on every screen.
 * All sync modes hit the same POST /api/sync, so there is a single action;
 * auto-sync settings and maintenance tools live on the Réglages page.
 */
function SyncButton({ onSyncComplete, onNewUnpaidInvoices, compact = false }) {
  const [syncId, setSyncId] = useState(null)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState(null)
  const [, setTick] = useState(0)
  const eventSourceRef = useRef(null)
  const queryClient = useQueryClient()

  // Last sync time (manual or automatic) for "Synchronisé il y a X min"
  const { data: autoSyncConfig } = useQuery({
    queryKey: ['auto-sync-config'],
    queryFn: getAutoSyncConfig,
    refetchInterval: 60 * 1000,
  })

  // Re-render every minute so the relative time stays true
  useEffect(() => {
    const id = setInterval(() => setTick((t) => t + 1), 60 * 1000)
    return () => clearInterval(id)
  }, [])

  // Check for running sync on mount (persistence) - always refetch on mount
  const { data: currentSync, isLoading: syncLoading } = useQuery({
    queryKey: ['current-sync'],
    queryFn: getCurrentSync,
    refetchOnMount: 'always',
    refetchOnWindowFocus: true,
    staleTime: 0,
    refetchInterval: (query) => {
      const data = query.state.data
      // Refetch every 1s if a sync is running
      if (data?.status === 'running') return 1000
      return false
    },
  })

  // Subscribe to sync progress via SSE
  const subscribeToProgress = useCallback((id) => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close()
    }

    const es = subscribeSyncProgress(
      id,
      (data) => {
        setProgress(data)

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
        } else if (data.phase === 'cancelled') {
          queryClient.invalidateQueries()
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
        // Don't set error - rely on polling instead
      }
    )

    eventSourceRef.current = es
  }, [queryClient, onSyncComplete, onNewUnpaidInvoices])

  // Restore running sync on page load OR update progress from polling
  useEffect(() => {
    if (currentSync?.status === 'running' && currentSync?.task) {
      const task = currentSync.task

      // Always update progress from server state
      setProgress({
        sync_id: task.id,
        phase: task.phase,
        message: task.message,
        progress_percent: task.progress_percent,
        fret: task.fret,
        fddq: task.fddq,
        documents: task.documents,
      })

      // Only subscribe once per sync ID
      if (syncId !== task.id) {
        setSyncId(task.id)
        subscribeToProgress(task.id)
      }
    } else if (currentSync?.status === 'error' && currentSync?.task) {
      // Show error from persisted task
      const task = currentSync.task
      setError(task.error_message || 'Sync failed')
      setProgress({
        sync_id: task.id,
        phase: 'error',
        message: task.message,
        error: task.error_message,
      })
      // Clear after 10 seconds
      setTimeout(() => {
        setError(null)
        setProgress(null)
      }, 10000)
    } else if (currentSync?.status === 'idle' && syncId && !progress?.phase?.includes('completed')) {
      // Sync finished while we were away - clear state
      setSyncId(null)
      setProgress(null)
    }
  }, [currentSync, syncId, subscribeToProgress, progress?.phase])

  // Jobs started elsewhere (Réglages > Maintenance) announce their sync id so
  // the header shows their progress, cancel button, errors and completion too.
  useEffect(() => {
    const onStarted = (e) => {
      if (!e.detail) return
      setSyncId(e.detail)
      subscribeToProgress(e.detail)
      setError(null)
    }
    window.addEventListener('sync-started', onStarted)
    return () => window.removeEventListener('sync-started', onStarted)
  }, [subscribeToProgress])

  const syncMutation = useMutation({
    mutationFn: startSync,
    onSuccess: (data) => {
      if (data.status === 'already_running' || data.status === 'started') {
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

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
      }
    }
  }, [])

  const isLoading = syncMutation.isPending ||
    (syncId && progress?.phase !== 'completed' && progress?.phase !== 'error' && progress?.phase !== 'cancelled')
  const progressPercent = progress?.progress_percent || 0

  // Cancel sync mutation - tries cancel first, then force reset if needed
  const cancelMutation = useMutation({
    mutationFn: async () => {
      const result = await cancelSync()
      // If cancel says no sync running, force reset to clear stale state
      if (!result.success) {
        console.log('Cancel returned false, forcing reset...')
        return resetSync()
      }
      return result
    },
    onSuccess: (result) => {
      // If we did a reset, clear UI immediately
      if (result.db_tasks_cancelled !== undefined) {
        queryClient.invalidateQueries()
        setSyncId(null)
        setProgress(null)
      }
      // Otherwise SSE will handle the UI update when cancelled phase is received
    },
    onError: (err) => {
      console.error('Cancel error:', err)
    },
  })

  // Phase labels in French
  const phaseLabels = {
    connecting: 'Connexion...',
    fetching_fret: 'Chargement FRET...',
    processing_fret: 'Traitement FRET...',
    downloading_fret: 'Téléchargement FRET...',
    parsing_fret: 'Analyse FRET...',
    fetching_fddq: 'Chargement DDQ...',
    processing_fddq: 'Traitement DDQ...',
    downloading_fddq: 'Téléchargement DDQ...',
    parsing_fddq: 'Analyse DDQ...',
    parsing_documents: 'Analyse documents...',
    matching: 'Matching AWB...',
    creating_shipments: 'Création expéditions...',
    completed: 'Terminé!',
    cancelled: 'Annulé',
    error: 'Erreur',
  }

  // Show progress panel
  const showProgressPanel = isLoading || progress?.phase === 'completed' || progress?.phase === 'cancelled' || progress?.phase === 'error'

  const lastSync = autoSyncConfig?.last_sync
  const lastSyncLabel = lastSync ? `Synchronisé ${formatRelativeTime(lastSync).toLowerCase()}` : 'Jamais synchronisé'

  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={() => (isLoading ? null : syncMutation.mutate())}
          aria-busy={isLoading ? 'true' : 'false'}
          aria-label={isLoading ? `Synchronisation en cours, ${progressPercent} %` : 'Synchroniser'}
          className="w-11 h-11 flex items-center justify-center text-gray-900"
        >
          <svg className={`w-5 h-5 ${isLoading ? 'animate-spin text-dhl-red' : ''}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
            <path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4" />
          </svg>
        </button>
      ) : (
      <div className="flex items-center gap-3">
        <span className="hidden xl:inline text-[12px] text-gray-500" title={lastSync ? new Date(lastSync).toLocaleString('fr-FR') : undefined}>
          {isLoading ? 'Synchronisation en cours…' : lastSyncLabel}
        </span>
        <button
          type="button"
          onClick={() => (isLoading ? null : syncMutation.mutate())}
          aria-busy={isLoading ? 'true' : 'false'}
          title={isLoading ? 'Synchronisation en cours' : `Synchroniser avec Odoo · ${lastSyncLabel}`}
          className={`flex items-center justify-center gap-2 h-10 px-[14px] rounded-[10px] border border-gray-200 bg-white text-[14px] font-medium text-gray-900 ${
            isLoading ? 'cursor-default' : 'hover:bg-gray-50'
          }`}
        >
          <svg className={`w-4 h-4 ${isLoading ? 'animate-spin' : ''}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
            <path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4" />
          </svg>
          <span className="tabular-nums">{isLoading ? `${progressPercent} %` : 'Synchroniser'}</span>
        </button>
      </div>
      )}

      {/* Progress Panel - Fixed position overlay (below header) */}
      {showProgressPanel && (
        <div className="fixed top-16 md:top-20 right-4 z-50 w-80 animate-in slide-in-from-right-4 duration-300">
          {/* Loading Progress */}
          {isLoading && progress && (
            <div className="bg-white rounded-2xl shadow-2xl border border-gray-100 overflow-hidden">
              {/* Header */}
              <div className="px-4 py-3 bg-gradient-to-r from-gray-50 to-white border-b border-gray-100">
                <div className="flex items-center justify-between">
                  <span className="font-bold text-gray-900">{phaseLabels[progress.phase] || progress.phase}</span>
                  <button
                    onClick={() => cancelMutation.mutate()}
                    disabled={cancelMutation.isPending}
                    className="px-3 py-1 text-xs font-semibold bg-red-100 text-red-700 hover:bg-red-200 rounded-lg transition-colors disabled:opacity-50"
                  >
                    {cancelMutation.isPending ? 'Annulation...' : 'Annuler'}
                  </button>
                </div>
              </div>

              {/* Progress bar */}
              <div className="px-4 py-3">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-xs text-gray-500 truncate flex-1 mr-2">{progress.message}</span>
                  <span className="text-sm font-bold text-dhl-red tabular-nums">{progressPercent}%</span>
                </div>
                <div className="h-2.5 bg-gray-100 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-gradient-to-r from-dhl-red to-red-500 rounded-full transition-all duration-500 ease-out relative overflow-hidden"
                    style={{ width: `${progressPercent}%` }}
                  >
                    <div className="absolute inset-0 bg-gradient-to-r from-transparent via-white/25 to-transparent animate-[shimmer_1.5s_infinite]" style={{ animation: 'shimmer 1.5s infinite', backgroundSize: '200% 100%' }} />
                  </div>
                </div>
                {/* Time info */}
                {progress.time && (
                  <div className="flex items-center justify-between mt-1.5">
                    <span className="text-[10px] text-gray-400 tabular-nums">
                      {progress.time.elapsed_formatted || ''}
                    </span>
                    {progress.time.remaining_formatted && (
                      <span className="text-[10px] text-gray-400 tabular-nums">
                        ~{progress.time.remaining_formatted} restant
                      </span>
                    )}
                  </div>
                )}
              </div>

              {/* Stats Grid */}
              <div className="px-4 pb-4 grid grid-cols-2 gap-3">
                {progress.fret?.total > 0 && (
                  <div className="bg-blue-50 rounded-xl p-3">
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-xs font-bold text-blue-700">FRET</span>
                      <span className="text-xs font-mono text-blue-600">{progress.fret.processed}/{progress.fret.total}</span>
                    </div>
                    <div className="space-y-1 text-xs">
                      {progress.fret.new > 0 && <div className="text-emerald-600 font-medium">+{progress.fret.new} nouveau</div>}
                      {progress.fret.updated > 0 && <div className="text-blue-600">{progress.fret.updated} MAJ</div>}
                    </div>
                  </div>
                )}
                {progress.fddq?.total > 0 && (
                  <div className="bg-amber-50 rounded-xl p-3">
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-xs font-bold text-amber-700">DDQ</span>
                      <span className="text-xs font-mono text-amber-600">{progress.fddq.processed}/{progress.fddq.total}</span>
                    </div>
                    <div className="space-y-1 text-xs">
                      {progress.fddq.new > 0 && <div className="text-emerald-600 font-medium">+{progress.fddq.new} nouveau</div>}
                      {progress.fddq.updated > 0 && <div className="text-blue-600">{progress.fddq.updated} MAJ</div>}
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Completed */}
          {progress?.phase === 'completed' && (
            <div className="bg-white rounded-2xl shadow-2xl border border-emerald-200 overflow-hidden">
              <div className="px-4 py-4 bg-gradient-to-r from-emerald-50 to-white">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-emerald-100 flex items-center justify-center">
                    <svg className="w-5 h-5 text-emerald-600" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                    </svg>
                  </div>
                  <div>
                    <p className="font-bold text-emerald-900">Synchronisation terminée</p>
                    <p className="text-xs text-emerald-600">
                      {progress.fret?.new > 0 && <span>+{progress.fret.new} FRET </span>}
                      {progress.fddq?.new > 0 && <span>+{progress.fddq.new} DDQ</span>}
                      {!progress.fret?.new && !progress.fddq?.new && 'Tout est à jour'}
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Cancelled */}
          {progress?.phase === 'cancelled' && (
            <div className="bg-white rounded-2xl shadow-2xl border border-orange-200 overflow-hidden">
              <div className="px-4 py-4 bg-gradient-to-r from-orange-50 to-white">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-xl bg-orange-100 flex items-center justify-center">
                    <svg className="w-5 h-5 text-orange-600" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                  </div>
                  <div>
                    <p className="font-bold text-orange-900">Synchronisation annulée</p>
                    <p className="text-xs text-orange-600">Données conservées</p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Error */}
          {error && (
            <div className="bg-white rounded-2xl shadow-2xl border border-red-200 overflow-hidden">
              <div className="px-4 py-4 bg-gradient-to-r from-red-50 to-white">
                <div className="flex items-start gap-3">
                  <div className="w-10 h-10 rounded-xl bg-red-100 flex items-center justify-center flex-shrink-0">
                    <svg className="w-5 h-5 text-red-600" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between">
                      <p className="font-bold text-red-900">Erreur</p>
                      <button onClick={() => setError(null)} className="text-red-400 hover:text-red-600">
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                      </button>
                    </div>
                    <p className="text-xs text-red-600 mt-1 break-words">{error}</p>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

    </>
  )
}

export default SyncButton

// "Synchronisé il y a 12 min", for the phone top bar
export function useLastSyncLabel() {
  const { data } = useQuery({ queryKey: ['auto-sync-config'], queryFn: getAutoSyncConfig, refetchInterval: 60 * 1000 })
  const lastSync = data?.last_sync
  return lastSync ? `Synchronisé ${formatRelativeTime(lastSync).toLowerCase()}` : 'Jamais synchronisé'
}
