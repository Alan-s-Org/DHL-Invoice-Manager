import { useState, useEffect, useRef, useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { startSync, startFetchOnly, startMatchParse, startFastSync, startQuickSync, cancelSync, resetSync, subscribeSyncProgress, getAutoSyncConfig, setAutoSyncConfig, getCurrentSync, subscribeReparseProgress, reparseObAddresses, resyncDdqDocuments } from '../api'
import { usePermissions } from '../lib/permissions'

function SyncButton({ onSyncComplete, onNewUnpaidInvoices }) {
  const { can } = usePermissions()
  const canSync = can('sync')
  const [syncId, setSyncId] = useState(null)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState(null)
  const [showConfig, setShowConfig] = useState(false)
  const [showMenu, setShowMenu] = useState(false)
  const [reparseProgress, setReparseProgress] = useState(null)
  const eventSourceRef = useRef(null)
  const reparseEventSourceRef = useRef(null)
  const queryClient = useQueryClient()

  // Get auto-sync config
  const { data: autoSyncConfig, refetch: refetchConfig } = useQuery({
    queryKey: ['auto-sync-config'],
    queryFn: getAutoSyncConfig,
    enabled: canSync,
  })

  // Check for running sync on mount (persistence) - always refetch on mount
  const { data: currentSync, isLoading: syncLoading } = useQuery({
    queryKey: ['current-sync'],
    queryFn: getCurrentSync,
    enabled: canSync,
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

  // Generic sync mutation
  const createSyncMutation = (syncFn) => useMutation({
    mutationFn: syncFn,
    onSuccess: (data) => {
      if (data.status === 'already_running') {
        setSyncId(data.sync_id)
        subscribeToProgress(data.sync_id)
      } else if (data.status === 'started') {
        setSyncId(data.sync_id)
        subscribeToProgress(data.sync_id)
      }
      setError(null)
      setShowMenu(false)
    },
    onError: (err) => {
      console.error('Sync error:', err)
      setError(err.message)
    },
  })

  const fullSyncMutation = createSyncMutation(startSync)
  const fetchOnlyMutation = createSyncMutation(startFetchOnly)
  const matchParseMutation = createSyncMutation(startMatchParse)
  // Quick sync: first page only (fastest - recommended default)
  const quickSyncMutation = createSyncMutation(startQuickSync)
  // Fast sync: all pages with parallel processing
  const fastSyncMutation = createSyncMutation(startFastSync)

  // Reparse OB addresses
  const reparseAddressesMutation = useMutation({
    mutationFn: reparseObAddresses,
    onSuccess: (data) => {
      queryClient.invalidateQueries()
      setShowMenu(false)
      alert(`Adresses re-parsées!\n${data.updated_awb_entries} AWB\n${data.updated_shipments} expéditions\nTemps: ${data.elapsed_seconds}s`)
    },
    onError: (err) => {
      console.error('Reparse addresses error:', err)
      setError(err.message)
    },
  })

  // Resync DDQ documents
  const resyncDdqDocsMutation = useMutation({
    mutationFn: () => resyncDdqDocuments(false),
    onSuccess: (data) => {
      queryClient.invalidateQueries()
      setShowMenu(false)
      alert(`Documents DDQ synchronisés!\n${data.invoices_with_missing_docs} factures traitées\n${data.total_documents_downloaded} documents téléchargés`)
    },
    onError: (err) => {
      console.error('Resync DDQ docs error:', err)
      setError(err.message)
    },
  })

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (eventSourceRef.current) {
        eventSourceRef.current.close()
      }
      if (reparseEventSourceRef.current) {
        reparseEventSourceRef.current.close()
      }
    }
  }, [])

  // Start reparse with streaming progress
  const startReparse = (parseType) => {
    setShowMenu(false)
    setReparseProgress({ phase: 'starting', percent: 0 })

    const es = subscribeReparseProgress(
      parseType,
      (data) => {
        if (data.phase === 'completed') {
          setReparseProgress({ phase: 'completed', results: data.results, elapsed: data.elapsed_seconds })
          queryClient.invalidateQueries()
          setTimeout(() => setReparseProgress(null), 5000)
        } else if (data.phase === 'error') {
          setError(data.error)
          setReparseProgress(null)
        } else if (data.completed !== undefined) {
          setReparseProgress(prev => ({
            ...prev,
            percent: data.percent,
            completed: data.completed,
            total: data.total,
            currentFile: data.current_file
          }))
        } else if (data.phase) {
          setReparseProgress(prev => ({ ...prev, phase: data.phase, message: data.message }))
        }
      },
      (error) => {
        console.error('Reparse SSE error:', error)
        setReparseProgress(null)
      }
    )
    reparseEventSourceRef.current = es
  }

  // Update auto-sync config
  const updateConfig = async (enabled, interval) => {
    try {
      await setAutoSyncConfig({ enabled, interval_minutes: interval })
      refetchConfig()
    } catch (e) {
      console.error('Failed to update config:', e)
    }
  }

  const isLoading = fullSyncMutation.isPending || fetchOnlyMutation.isPending || matchParseMutation.isPending ||
    quickSyncMutation.isPending || fastSyncMutation.isPending ||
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

  // Observateurs sans permission de synchronisation : bouton masque
  if (!canSync) return null

  return (
    <>
      {/* Main Button Row */}
      <div className="flex items-center gap-2">
        {/* Sync Button with Progress */}
        <div className="relative">
          <div className="flex">
            <button
              onClick={() => isLoading ? null : quickSyncMutation.mutate()}
              className={`relative px-4 py-2.5 rounded-l-xl font-semibold text-sm transition-all duration-200 overflow-hidden ${
                isLoading
                  ? 'bg-gray-100 text-gray-700 cursor-default'
                  : 'bg-dhl-red text-white hover:bg-red-700 active:scale-[0.98]'
              }`}
              style={{ minWidth: '130px' }}
              title="Sync rapide - nouvelles factures uniquement"
            >
              {/* Progress fill */}
              {isLoading && (
                <div
                  className="absolute inset-0 bg-gradient-to-r from-dhl-red/20 to-dhl-red/40 transition-all duration-500"
                  style={{ width: `${progressPercent}%` }}
                />
              )}

              <span className="relative flex items-center justify-center gap-2">
                {isLoading ? (
                  <>
                    <div className="relative w-4 h-4">
                      <svg className="animate-spin w-4 h-4 text-dhl-red" fill="none" viewBox="0 0 24 24">
                        <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" />
                        <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                      </svg>
                    </div>
                    <span className="tabular-nums font-bold">{progressPercent}%</span>
                  </>
                ) : (
                  <>
                    <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2.5}>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                    <span>Sync</span>
                  </>
                )}
              </span>
            </button>

            {/* Dropdown toggle */}
            <button
              onClick={() => setShowMenu(!showMenu)}
              disabled={isLoading}
              className={`px-2 py-2.5 rounded-r-xl border-l transition-all duration-200 ${
                isLoading
                  ? 'bg-gray-100 text-gray-400 cursor-not-allowed border-gray-200'
                  : 'bg-dhl-red text-white hover:bg-red-700 border-red-600 active:scale-[0.98]'
              }`}
            >
              <svg className={`w-4 h-4 transition-transform duration-200 ${showMenu ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M19 9l-7 7-7-7" />
              </svg>
            </button>
          </div>

          {/* Dropdown menu */}
          {showMenu && !isLoading && (
            <>
              {/* Backdrop */}
              <div className="fixed inset-0 z-10" onClick={() => setShowMenu(false)} />

              <div className="absolute right-0 mt-2 w-52 bg-white rounded-xl shadow-xl border border-gray-100 z-20 py-2 animate-in fade-in slide-in-from-top-2 duration-200">
                <div className="px-3 py-1.5 text-xs font-bold text-gray-400 uppercase tracking-wider">Synchronisation</div>

                <button
                  onClick={() => fetchOnlyMutation.mutate()}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors"
                >
                  <div className="w-8 h-8 rounded-lg bg-blue-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-blue-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M9 19l3 3m0 0l3-3m-3 3V10" />
                    </svg>
                  </div>
                  <span className="font-medium text-gray-700">Recup. factures</span>
                </button>

                <button
                  onClick={() => matchParseMutation.mutate()}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors"
                >
                  <div className="w-8 h-8 rounded-lg bg-emerald-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-emerald-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
                    </svg>
                  </div>
                  <span className="font-medium text-gray-700">Match & Parse</span>
                </button>

                <button
                  onClick={() => fastSyncMutation.mutate()}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors"
                >
                  <div className="w-8 h-8 rounded-lg bg-amber-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-amber-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                  </div>
                  <div>
                    <span className="font-medium text-gray-700">Sync Complet</span>
                    <p className="text-xs text-gray-400">Toutes les factures</p>
                  </div>
                </button>

                <div className="my-2 border-t border-gray-100" />
                <div className="px-3 py-1.5 text-xs font-bold text-gray-400 uppercase tracking-wider">Outils</div>

                <button
                  onClick={() => startReparse('all')}
                  disabled={reparseProgress !== null}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors disabled:opacity-50"
                >
                  <div className="w-8 h-8 rounded-lg bg-purple-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-purple-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                    </svg>
                  </div>
                  <span className="font-medium text-gray-700">Re-parser tout</span>
                </button>

                <button
                  onClick={() => reparseAddressesMutation.mutate()}
                  disabled={reparseAddressesMutation.isPending}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors disabled:opacity-50"
                >
                  <div className="w-8 h-8 rounded-lg bg-teal-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-teal-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
                      <path strokeLinecap="round" strokeLinejoin="round" d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" />
                    </svg>
                  </div>
                  <span className="font-medium text-gray-700">{reparseAddressesMutation.isPending ? 'En cours...' : 'Adresses OB'}</span>
                </button>

                <button
                  onClick={() => resyncDdqDocsMutation.mutate()}
                  disabled={resyncDdqDocsMutation.isPending}
                  className="w-full px-3 py-2.5 text-left text-sm hover:bg-gray-50 flex items-center gap-3 transition-colors disabled:opacity-50"
                >
                  <div className="w-8 h-8 rounded-lg bg-orange-50 flex items-center justify-center">
                    <svg className="w-4 h-4 text-orange-600" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                    </svg>
                  </div>
                  <span className="font-medium text-gray-700">{resyncDdqDocsMutation.isPending ? 'En cours...' : 'Docs DDQ'}</span>
                </button>
              </div>
            </>
          )}
        </div>

        {/* Auto-sync indicator */}
        <button
          onClick={() => setShowConfig(!showConfig)}
          className={`p-2.5 rounded-xl transition-all duration-200 ${
            autoSyncConfig?.enabled
              ? 'bg-emerald-100 text-emerald-700 hover:bg-emerald-200'
              : 'bg-gray-100 text-gray-400 hover:bg-gray-200 hover:text-gray-600'
          }`}
          title={autoSyncConfig?.enabled ? 'Auto-sync active' : 'Auto-sync desactive'}
        >
          <svg className="w-4 h-4" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
          </svg>
        </button>
      </div>

      {/* Progress Panel - Fixed position overlay (below header) */}
      {showProgressPanel && (
        <div className="fixed top-16 md:top-28 right-4 z-50 w-80 animate-in slide-in-from-right-4 duration-300">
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
                    <p className="font-bold text-emerald-900">Sync terminee</p>
                    <p className="text-xs text-emerald-600">
                      {progress.fret?.new > 0 && <span>+{progress.fret.new} FRET </span>}
                      {progress.fddq?.new > 0 && <span>+{progress.fddq.new} DDQ</span>}
                      {!progress.fret?.new && !progress.fddq?.new && 'Tout est a jour'}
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
                    <p className="font-bold text-orange-900">Sync annulee</p>
                    <p className="text-xs text-orange-600">Donnees conservees</p>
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

      {/* Reparse Progress - Same style (below header) */}
      {reparseProgress && reparseProgress.phase !== 'completed' && (
        <div className="fixed top-16 md:top-28 right-4 z-50 w-80 animate-in slide-in-from-right-4 duration-300">
          <div className="bg-white rounded-2xl shadow-2xl border border-purple-100 overflow-hidden">
            <div className="px-4 py-3 bg-gradient-to-r from-purple-50 to-white border-b border-purple-100">
              <span className="font-bold text-purple-900">
                {reparseProgress.phase === 'fddq' ? 'Re-parsing DDQ' :
                 reparseProgress.phase === 'fret' ? 'Re-parsing FRET' : 'Preparation'}
              </span>
            </div>
            <div className="px-4 py-3">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs text-purple-600 truncate flex-1 mr-2">
                  {reparseProgress.completed !== undefined && `${reparseProgress.completed}/${reparseProgress.total} fichiers`}
                </span>
                <span className="text-sm font-bold text-purple-700 tabular-nums">{reparseProgress.percent || 0}%</span>
              </div>
              <div className="h-2 bg-purple-100 rounded-full overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-purple-500 to-purple-600 rounded-full transition-all duration-500"
                  style={{ width: `${reparseProgress.percent || 0}%` }}
                />
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Reparse Completed (below header) */}
      {reparseProgress?.phase === 'completed' && (
        <div className="fixed top-16 md:top-28 right-4 z-50 w-80 animate-in slide-in-from-right-4 duration-300">
          <div className="bg-white rounded-2xl shadow-2xl border border-purple-200 overflow-hidden">
            <div className="px-4 py-4 bg-gradient-to-r from-purple-50 to-white">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-purple-100 flex items-center justify-center">
                  <svg className="w-5 h-5 text-purple-600" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                  </svg>
                </div>
                <div>
                  <p className="font-bold text-purple-900">Re-parse termine</p>
                  <p className="text-xs text-purple-600">
                    {reparseProgress.results?.fddq && <span>DDQ: {reparseProgress.results.fddq.updated} MAJ </span>}
                    {reparseProgress.results?.fret && <span>FRET: {reparseProgress.results.fret.updated} MAJ</span>}
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Auto-sync config modal (below header) */}
      {showConfig && (
        <>
          <div className="fixed inset-0 z-40" onClick={() => setShowConfig(false)} />
          <div className="fixed top-20 md:top-32 right-4 z-50 w-72 bg-white rounded-2xl shadow-2xl border border-gray-100 overflow-hidden animate-in slide-in-from-top-2 duration-200">
            <div className="px-4 py-3 bg-gradient-to-r from-gray-50 to-white border-b border-gray-100">
              <h4 className="font-bold text-gray-900">Auto-Sync</h4>
            </div>
            <div className="p-4 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-gray-700">Active</span>
                <button
                  onClick={() => updateConfig(!autoSyncConfig?.enabled, autoSyncConfig?.interval_minutes || 15)}
                  className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors duration-200 ${
                    autoSyncConfig?.enabled ? 'bg-emerald-500' : 'bg-gray-200'
                  }`}
                >
                  <span
                    className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-sm transition-transform duration-200 ${
                      autoSyncConfig?.enabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>

              <div className="flex items-center justify-between">
                <span className="text-sm font-medium text-gray-700">Intervalle</span>
                <select
                  value={autoSyncConfig?.interval_minutes || 15}
                  onChange={(e) => updateConfig(autoSyncConfig?.enabled, parseInt(e.target.value))}
                  className="border border-gray-200 rounded-lg px-3 py-1.5 text-sm font-medium bg-gray-50 focus:outline-none focus:ring-2 focus:ring-dhl-red/20"
                >
                  <option value={5}>5 min</option>
                  <option value={10}>10 min</option>
                  <option value={15}>15 min</option>
                  <option value={30}>30 min</option>
                  <option value={60}>1 heure</option>
                  <option value={120}>2 heures</option>
                  <option value={240}>4 heures</option>
                  <option value={360}>6 heures</option>
                  <option value={720}>12 heures</option>
                  <option value={1440}>24 heures</option>
                </select>
              </div>

              {(() => {
                const formatDate = (dateStr) => {
                  if (!dateStr) return null
                  const date = new Date(dateStr)
                  return isNaN(date.getTime()) ? null : date.toLocaleString('fr-FR')
                }
                const lastSync = formatDate(autoSyncConfig?.last_sync)
                const nextSync = formatDate(autoSyncConfig?.next_sync)

                if (!lastSync && !nextSync) return null

                return (
                  <div className="pt-2 border-t border-gray-100 space-y-1">
                    {lastSync && (
                      <p className="text-xs text-gray-500">
                        Derniere: {lastSync}
                      </p>
                    )}
                    {nextSync && autoSyncConfig?.enabled && (
                      <p className="text-xs text-emerald-600 font-medium">
                        Prochaine: {nextSync}
                      </p>
                    )}
                  </div>
                )
              })()}
            </div>
          </div>
        </>
      )}
    </>
  )
}

export default SyncButton
