import { useState, useEffect, useRef, useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { startSync, startFetchOnly, startMatchParse, startFastSync, cancelSync, resetSync, subscribeSyncProgress, getAutoSyncConfig, setAutoSyncConfig, getCurrentSync, subscribeReparseProgress, reparseObAddresses, resyncDdqDocuments } from '../api'

function SyncButton({ onSyncComplete, onNewUnpaidInvoices }) {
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
  })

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

  // Fast sync (non-streaming, returns immediately)
  const fastSyncMutation = useMutation({
    mutationFn: startFastSync,
    onSuccess: (data) => {
      queryClient.invalidateQueries()
      if (onSyncComplete) onSyncComplete()
      setShowMenu(false)
      setError(null)
    },
    onError: (err) => {
      console.error('Fast sync error:', err)
      setError(err.message)
    },
  })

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

  const isLoading = fullSyncMutation.isPending || fetchOnlyMutation.isPending || matchParseMutation.isPending || fastSyncMutation.isPending ||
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

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        {/* Main sync button */}
        <div className="relative">
          <div className="flex">
            <button
              onClick={() => fullSyncMutation.mutate()}
              disabled={isLoading}
              className={`px-4 py-2 rounded-l-lg font-medium text-sm transition-colors relative overflow-hidden ${
                isLoading
                  ? 'bg-gray-200 text-gray-600 cursor-not-allowed'
                  : 'bg-dhl-red text-white hover:bg-red-700'
              }`}
              style={{ minWidth: '140px' }}
            >
              {isLoading && (
                <div
                  className="absolute inset-0 bg-dhl-red opacity-30 transition-all duration-300"
                  style={{ width: `${progressPercent}%` }}
                />
              )}

              <span className="relative flex items-center justify-center gap-2">
                {isLoading ? (
                  <>
                    <svg className="animate-spin h-4 w-4" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                    </svg>
                    <span>{progressPercent}%</span>
                  </>
                ) : (
                  <>
                    <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                    </svg>
                    Sync complet
                  </>
                )}
              </span>
            </button>

            {/* Dropdown toggle */}
            <button
              onClick={() => setShowMenu(!showMenu)}
              disabled={isLoading}
              className={`px-2 py-2 rounded-r-lg border-l font-medium text-sm transition-colors ${
                isLoading
                  ? 'bg-gray-200 text-gray-600 cursor-not-allowed border-gray-300'
                  : 'bg-dhl-red text-white hover:bg-red-700 border-red-600'
              }`}
            >
              <svg className={`w-4 h-4 transition-transform ${showMenu ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </button>
          </div>

          {/* Dropdown menu */}
          {showMenu && !isLoading && (
            <div className="absolute right-0 mt-1 w-48 bg-white border rounded-lg shadow-lg z-10">
              <button
                onClick={() => fetchOnlyMutation.mutate()}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2"
              >
                <svg className="w-4 h-4 text-blue-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M9 19l3 3m0 0l3-3m-3 3V10" />
                </svg>
                Recup. factures
              </button>
              <button
                onClick={() => matchParseMutation.mutate()}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2 border-t"
              >
                <svg className="w-4 h-4 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
                </svg>
                Match & Parse
              </button>
              <button
                onClick={() => fastSyncMutation.mutate()}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2 border-t"
              >
                <svg className="w-4 h-4 text-yellow-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
                Sync Rapide
              </button>
              <div className="border-t my-1" />
              <button
                onClick={() => startReparse('all')}
                disabled={reparseProgress !== null}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2 disabled:opacity-50"
              >
                <svg className="w-4 h-4 text-purple-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
                Re-parser tout
              </button>
              <button
                onClick={() => reparseAddressesMutation.mutate()}
                disabled={reparseAddressesMutation.isPending}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2 disabled:opacity-50 border-t"
              >
                <svg className="w-4 h-4 text-teal-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z" />
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 11a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
                {reparseAddressesMutation.isPending ? 'En cours...' : 'Re-parser adresses OB'}
              </button>
              <button
                onClick={() => resyncDdqDocsMutation.mutate()}
                disabled={resyncDdqDocsMutation.isPending}
                className="w-full px-4 py-2 text-left text-sm hover:bg-gray-50 flex items-center gap-2 disabled:opacity-50 border-t"
              >
                <svg className="w-4 h-4 text-orange-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                </svg>
                {resyncDdqDocsMutation.isPending ? 'En cours...' : 'Sync docs DDQ'}
              </button>
            </div>
          )}
        </div>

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
            <div className="flex items-center gap-2">
              <span className="text-gray-500 text-xs">{progressPercent}%</span>
              <button
                onClick={() => cancelMutation.mutate()}
                disabled={cancelMutation.isPending}
                className="px-2 py-1 text-xs bg-red-100 text-red-700 hover:bg-red-200 rounded transition-colors disabled:opacity-50"
                title="Annuler la synchronisation"
              >
                {cancelMutation.isPending ? 'Annulation...' : 'Annuler'}
              </button>
            </div>
          </div>

          <div className="w-full bg-gray-200 rounded-full h-2 mb-2">
            <div
              className="bg-dhl-red h-2 rounded-full transition-all duration-300"
              style={{ width: `${progressPercent}%` }}
            />
          </div>

          {/* Message and current action */}
          <div className="mb-2">
            {progress.message && (
              <p className="text-xs text-gray-700 mb-1">{progress.message}</p>
            )}
            <div className="flex items-center gap-2">
              {progress.current_item && (
                <span className="text-xs font-mono text-dhl-red truncate">{progress.current_item}</span>
              )}
              {progress.current_action && (
                <span className="text-xs text-gray-500 bg-gray-100 px-1 rounded">{progress.current_action}</span>
              )}
            </div>
          </div>

          {/* Detailed stats */}
          <div className="grid grid-cols-2 gap-2 text-xs">
            {/* FRET stats */}
            {progress.fret?.total > 0 && (
              <div className="bg-gray-50 rounded p-2">
                <div className="font-medium text-gray-700 mb-1">FRET</div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Traité:</span>
                  <span>{progress.fret.processed}/{progress.fret.total}</span>
                </div>
                {progress.fret.total - progress.fret.processed > 0 && (
                  <div className="flex justify-between text-orange-500">
                    <span>Restant:</span>
                    <span>{progress.fret.total - progress.fret.processed}</span>
                  </div>
                )}
                {progress.fret.pdfs_needed > 0 && (
                  <div className="flex justify-between text-purple-600">
                    <span>PDFs:</span>
                    <span>{progress.fret.pdfs_downloaded || 0}/{progress.fret.pdfs_needed}</span>
                  </div>
                )}
                {progress.fret.new > 0 && (
                  <div className="flex justify-between text-green-600">
                    <span>Nouveau:</span>
                    <span>+{progress.fret.new}</span>
                  </div>
                )}
                {progress.fret.updated > 0 && (
                  <div className="flex justify-between text-blue-600">
                    <span>Corrigé:</span>
                    <span>{progress.fret.updated}</span>
                  </div>
                )}
                {progress.fret.skipped > 0 && (
                  <div className="flex justify-between text-gray-400">
                    <span>Inchangé:</span>
                    <span>{progress.fret.skipped}</span>
                  </div>
                )}
                {(progress.fret.downloading > 0 || progress.fret.parsing > 0) && (
                  <div className="flex justify-between text-yellow-600">
                    <span>{progress.fret.downloading > 0 ? '⬇️ DL' : '📄 Parse'}</span>
                    <span className="animate-pulse">...</span>
                  </div>
                )}
              </div>
            )}

            {/* DDQ stats */}
            {progress.fddq?.total > 0 && (
              <div className="bg-gray-50 rounded p-2">
                <div className="font-medium text-gray-700 mb-1">DDQ</div>
                <div className="flex justify-between">
                  <span className="text-gray-500">Traité:</span>
                  <span>{progress.fddq.processed}/{progress.fddq.total}</span>
                </div>
                {progress.fddq.total - progress.fddq.processed > 0 && (
                  <div className="flex justify-between text-orange-500">
                    <span>Restant:</span>
                    <span>{progress.fddq.total - progress.fddq.processed}</span>
                  </div>
                )}
                {progress.fddq.pdfs_needed > 0 && (
                  <div className="flex justify-between text-purple-600">
                    <span>PDFs:</span>
                    <span>{progress.fddq.pdfs_downloaded || 0}/{progress.fddq.pdfs_needed}</span>
                  </div>
                )}
                {progress.fddq.new > 0 && (
                  <div className="flex justify-between text-green-600">
                    <span>Nouveau:</span>
                    <span>+{progress.fddq.new}</span>
                  </div>
                )}
                {progress.fddq.updated > 0 && (
                  <div className="flex justify-between text-blue-600">
                    <span>Corrigé:</span>
                    <span>{progress.fddq.updated}</span>
                  </div>
                )}
                {progress.fddq.skipped > 0 && (
                  <div className="flex justify-between text-gray-400">
                    <span>Inchangé:</span>
                    <span>{progress.fddq.skipped}</span>
                  </div>
                )}
                {(progress.fddq.downloading > 0 || progress.fddq.parsing > 0) && (
                  <div className="flex justify-between text-yellow-600">
                    <span>{progress.fddq.downloading > 0 ? '⬇️ DL' : '📄 Parse'}</span>
                    <span className="animate-pulse">...</span>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Documents stats */}
          {progress.documents?.total > 0 && (
            <div className="mt-2 text-xs text-gray-500">
              Documents: {progress.documents.downloaded || progress.documents.parsed}/{progress.documents.total}
            </div>
          )}
        </div>
      )}

      {/* Completed message */}
      {progress?.phase === 'completed' && (
        <div className="bg-green-50 border border-green-200 rounded-lg p-3 text-sm text-green-700">
          <div className="flex items-center gap-2">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
            <span>Synchronisation terminée!</span>
          </div>
          <div className="mt-2 grid grid-cols-2 gap-2 text-xs">
            {/* FRET summary */}
            <div className="bg-green-100/50 rounded p-2">
              <span className="font-medium">FRET:</span>
              <div className="flex flex-wrap gap-x-2">
                {progress.fret?.new > 0 && <span className="text-green-700">+{progress.fret.new} new</span>}
                {progress.fret?.updated > 0 && <span className="text-blue-600">{progress.fret.updated} MAJ</span>}
                {progress.fret?.skipped > 0 && <span className="text-gray-500">{progress.fret.skipped} ok</span>}
              </div>
            </div>
            {/* DDQ summary */}
            <div className="bg-green-100/50 rounded p-2">
              <span className="font-medium">DDQ:</span>
              <div className="flex flex-wrap gap-x-2">
                {progress.fddq?.new > 0 && <span className="text-green-700">+{progress.fddq.new} new</span>}
                {progress.fddq?.updated > 0 && <span className="text-blue-600">{progress.fddq.updated} MAJ</span>}
                {progress.fddq?.skipped > 0 && <span className="text-gray-500">{progress.fddq.skipped} ok</span>}
              </div>
            </div>
          </div>
          {(progress.matches_new > 0 || progress.shipments_created > 0) && (
            <div className="mt-1 text-xs text-green-600">
              {progress.matches_new > 0 && <span className="mr-2">+{progress.matches_new} matches</span>}
              {progress.shipments_created > 0 && <span>+{progress.shipments_created} expéditions</span>}
            </div>
          )}
        </div>
      )}

      {/* Cancelled message */}
      {progress?.phase === 'cancelled' && (
        <div className="bg-orange-50 border border-orange-200 rounded-lg p-3 text-sm text-orange-700">
          <div className="flex items-center gap-2">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
            <span>Synchronisation annulee</span>
          </div>
          <div className="mt-1 text-xs text-orange-600">
            Les donnees deja synchronisees ont ete conservees
          </div>
        </div>
      )}

      {/* Error message */}
      {error && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-3 text-sm text-red-700">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <svg className="w-5 h-5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
              <span className="font-medium">Erreur de synchronisation</span>
            </div>
            <button
              onClick={() => setError(null)}
              className="text-red-500 hover:text-red-700"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
          <p className="mt-2 text-xs text-red-600 break-words">{error}</p>
          <p className="mt-1 text-xs text-red-500">
            Les donnees deja synchronisees ont ete conservees. Reessayez la synchronisation.
          </p>
        </div>
      )}

      {/* Reparse progress */}
      {reparseProgress && reparseProgress.phase !== 'completed' && (
        <div className="bg-purple-50 border border-purple-200 rounded-lg p-3 shadow-sm text-sm">
          <div className="flex justify-between items-center mb-2">
            <span className="font-medium text-purple-700">
              {reparseProgress.phase === 'fddq' ? 'Re-parsing DDQ...' :
               reparseProgress.phase === 'fret' ? 'Re-parsing FRET...' :
               'Préparation...'}
            </span>
            <span className="text-purple-500 text-xs">{reparseProgress.percent || 0}%</span>
          </div>

          <div className="w-full bg-purple-200 rounded-full h-2 mb-2">
            <div
              className="bg-purple-600 h-2 rounded-full transition-all duration-300"
              style={{ width: `${reparseProgress.percent || 0}%` }}
            />
          </div>

          {reparseProgress.completed !== undefined && (
            <p className="text-xs text-purple-600">
              {reparseProgress.completed}/{reparseProgress.total} fichiers
              {reparseProgress.currentFile && <span className="ml-2 text-purple-400 truncate">({reparseProgress.currentFile})</span>}
            </p>
          )}
        </div>
      )}

      {/* Reparse completed */}
      {reparseProgress?.phase === 'completed' && (
        <div className="bg-purple-50 border border-purple-200 rounded-lg p-3 text-sm text-purple-700">
          <div className="flex items-center gap-2">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
            <span>Re-parsing termine! ({reparseProgress.elapsed}s)</span>
          </div>
          <div className="mt-1 text-xs">
            {reparseProgress.results?.fddq && (
              <span className="mr-2">DDQ: {reparseProgress.results.fddq.updated}/{reparseProgress.results.fddq.total} MAJ</span>
            )}
            {reparseProgress.results?.fret && (
              <span>FRET: {reparseProgress.results.fret.updated}/{reparseProgress.results.fret.total} MAJ</span>
            )}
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
