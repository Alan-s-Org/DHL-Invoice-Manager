import { useState, useEffect, useRef, useCallback } from 'react'
import { Link } from 'react-router-dom'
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
  const startedAt = useRef(0)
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
  const { data: currentSync, dataUpdatedAt: currentSyncAt } = useQuery({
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
    startedAt.current = Date.now()
    // Poll the running task until the stream or the server says it is over
    queryClient.setQueryData(['current-sync'], (prev) => (
      prev?.status === 'running' ? prev : { status: 'running', task: { id, phase: 'connecting', progress_percent: 0 } }
    ))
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
    } else if (
      ['completed', 'cancelled'].includes(currentSync?.status) && currentSync?.task &&
      syncId === currentSync.task.id && !['completed', 'cancelled'].includes(progress?.phase)
    ) {
      // The stream was lost (proxy, sleep): the poll brings the end instead
      const task = currentSync.task
      eventSourceRef.current?.close()
      setProgress({ ...task, sync_id: task.id, phase: currentSync.status })
      queryClient.invalidateQueries()
      if (currentSync.status === 'completed' && onSyncComplete) onSyncComplete()
      setTimeout(() => {
        setSyncId(null)
        setProgress(null)
      }, 3000)
    } else if (
      currentSync?.status === 'idle' && syncId && !progress?.phase?.includes('completed') &&
      currentSyncAt > startedAt.current + 1500
    ) {
      // Sync finished while we were away - clear state. An "idle" answer
      // older than the start (or sent before the server registered the
      // task) must not close the panel the user just opened.
      setSyncId(null)
      setProgress(null)
    }
  }, [currentSync, currentSyncAt, syncId, subscribeToProgress, progress?.phase, queryClient, onSyncComplete])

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

  // The four steps of the mockup "Synchronisation en cours"
  const STEPS = ['Liste des factures Odoo', 'Téléchargement des PDF', 'Lecture des AWB', 'Association FRET et DDQ']
  const STEP_OF = {
    connecting: 0, fetching_fret: 0, processing_fret: 0, fetching_fddq: 0, processing_fddq: 0,
    downloading_fret: 1, downloading_fddq: 1,
    parsing_fret: 2, parsing_fddq: 2, parsing_documents: 2,
    matching: 3, creating_shipments: 3,
  }
  const step = STEP_OF[progress?.phase] ?? 0
  const sum = (a, b) => (a || 0) + (b || 0)
  const counts = !progress ? null
    : step === 0 ? [sum(progress.fret?.processed, progress.fddq?.processed), sum(progress.fret?.total, progress.fddq?.total)]
      : step === 1 ? [sum(progress.fret?.pdfs_downloaded, progress.fddq?.pdfs_downloaded), sum(progress.fret?.pdfs_needed, progress.fddq?.pdfs_needed)]
        : step === 2 && progress.documents?.total ? [progress.documents.parsed || 0, progress.documents.total]
          : step === 2 ? [sum(progress.fret?.processed, progress.fddq?.processed), sum(progress.fret?.total, progress.fddq?.total)]
            : null
  const hasCounts = counts && counts[1] > 0
  const remaining = progress?.time?.estimated_remaining_seconds
  const remainingLabel = remaining == null ? null : remaining < 60 ? 'moins d’1 min' : `environ ${Math.round(remaining / 60)} min`
  const detail = [STEPS[step], hasCounts && `${counts[0]} sur ${counts[1]}`, remainingLabel].filter(Boolean).join(' · ')
  const buttonLabel = hasCounts ? `${counts[0]} / ${counts[1]}` : `${progressPercent} %`

  // Panel open while a sync runs; the header button hides or shows it again
  const [panelOpen, setPanelOpen] = useState(true)
  useEffect(() => {
    if (syncId) setPanelOpen(true)
  }, [syncId])
  const onButton = () => (isLoading ? setPanelOpen((v) => !v) : syncMutation.mutate())

  // End-of-sync toast (dark, bottom right)
  const [toastState, setToastState] = useState(null)
  useEffect(() => {
    if (progress?.phase === 'completed') {
      const fresh = sum(progress.fret?.new, progress.fddq?.new)
      const matched = progress.matches_new || 0
      const parts = []
      if (fresh) parts.push(`${fresh} nouvelle${fresh > 1 ? 's' : ''} facture${fresh > 1 ? 's' : ''}`)
      if (matched) parts.push(`${matched} associée${matched > 1 ? 's' : ''}`)
      setToastState({ title: parts.length ? `Synchro terminée : ${parts.join(', ')}` : 'Synchro terminée : tout est à jour', link: fresh > 0 })
    } else if (progress?.phase === 'cancelled') {
      setToastState({ title: 'Synchro annulée : les données déjà reçues sont gardées' })
    }
  }, [progress?.phase]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!toastState) return undefined
    const id = setTimeout(() => setToastState(null), 8000)
    return () => clearTimeout(id)
  }, [toastState])

  const lastSync = autoSyncConfig?.last_sync
  const lastSyncLabel = lastSync ? `Synchronisé ${formatRelativeTime(lastSync).toLowerCase()}` : 'Jamais synchronisé'
  const syncIcon = (cls) => (
    <svg className={cls} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
      <path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4" />
    </svg>
  )

  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={onButton}
          aria-busy={isLoading ? 'true' : 'false'}
          aria-label={isLoading ? `Synchronisation en cours, ${buttonLabel}` : 'Synchroniser'}
          className="w-11 h-11 flex items-center justify-center text-gray-900 bg-transparent border-0"
        >
          {syncIcon(`w-5 h-5 ${isLoading ? 'animate-spin' : ''}`)}
        </button>
      ) : (
        <div className="flex items-center gap-3">
          <span className="hidden xl:inline text-[12px] text-gray-500" title={lastSync ? new Date(lastSync).toLocaleString('fr-FR') : undefined}>
            {isLoading ? 'Synchronisation en cours…' : lastSyncLabel}
          </span>
          <button
            type="button"
            onClick={onButton}
            aria-busy={isLoading ? 'true' : 'false'}
            aria-expanded={isLoading ? panelOpen : undefined}
            title={isLoading ? 'Afficher la progression' : `Synchroniser avec Odoo · ${lastSyncLabel}`}
            className={`flex items-center justify-center gap-2 h-10 px-[14px] rounded-[10px] border border-gray-200 bg-white text-[14px] font-medium hover:bg-gray-50 ${isLoading ? 'text-gray-500' : 'text-gray-900'}`}
          >
            {syncIcon(`w-4 h-4 text-gray-900 ${isLoading ? 'animate-spin' : ''}`)}
            <span className="tabular-nums">{isLoading ? buttonLabel : 'Synchroniser'}</span>
          </button>
        </div>
      )}

      {/* Progress panel (mockup "Synchronisation en cours") */}
      {isLoading && panelOpen && (
        <div
          role="status"
          aria-live="polite"
          className="fixed z-50 top-[76px] inset-x-4 md:inset-x-auto md:top-[84px] md:right-[max(24px,calc(50%-576px))] md:w-[396px] bg-white border border-gray-200 rounded-[14px] shadow-[0_12px_30px_rgba(17,24,39,0.15)] p-[18px] flex flex-col gap-3 no-print"
        >
          <div className="flex justify-between items-center gap-3">
            <span className="text-[16px] font-semibold text-gray-900">Synchronisation</span>
            <button
              type="button"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
              className="h-9 px-[14px] rounded-[10px] border border-gray-200 bg-white text-[13px] font-medium text-gray-900 hover:bg-gray-50 disabled:opacity-60"
            >
              {cancelMutation.isPending ? 'Annulation…' : 'Annuler'}
            </button>
          </div>
          <div className="h-1.5 rounded-[3px] bg-gray-200 overflow-hidden" role="progressbar" aria-valuenow={progressPercent} aria-valuemin={0} aria-valuemax={100} aria-label="Progression">
            <div className="h-full bg-gray-900 transition-all duration-500" style={{ width: `${progressPercent}%` }} />
          </div>
          <span className="text-[13px] text-gray-600">{detail}</span>
          <ol className="m-0 p-0 list-none flex flex-col gap-2">
            {STEPS.map((label, i) => (
              <li key={label} className={`flex gap-2.5 items-center text-[13px] ${i <= step ? 'text-gray-900' : 'text-gray-500'}`}>
                <span
                  className={`w-[18px] h-[18px] rounded-full flex items-center justify-center box-border ${
                    i < step ? 'bg-gray-900' : i === step ? 'border-2 border-gray-900 bg-white' : 'bg-gray-100'
                  }`}
                >
                  {i < step && (
                    <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" strokeWidth={3.5} aria-hidden="true"><path d="M5 12l5 5 9-10" /></svg>
                  )}
                </span>
                {label}
              </li>
            ))}
          </ol>
          <span className="text-[12px] text-gray-500">Tu peux continuer à utiliser l'app pendant ce temps.</span>
        </div>
      )}

      {/* End of sync, cancel or error */}
      {(toastState || error) && (
        <div
          role="status"
          className="fixed z-50 right-4 md:right-[max(24px,calc(50%-576px))] left-4 md:left-auto bottom-[calc(4rem+env(safe-area-inset-bottom)+12px)] md:bottom-6 md:w-[360px] bg-gray-900 text-white rounded-[12px] px-4 py-[14px] flex gap-3 shadow-[0_12px_30px_rgba(17,24,39,0.25)] no-print"
        >
          <div className="flex-1 min-w-0 flex flex-col gap-1">
            <span className="text-[12px] text-gray-300">Synchronisation</span>
            <span className="text-[14px] font-semibold">{error ? `Synchro interrompue : ${error}` : toastState.title}</span>
            {!error && toastState.link && (
              <Link to="/invoices?status=all" onClick={() => setToastState(null)} className="text-[13px] text-dhl-yellow hover:text-dhl-yellow hover:underline">
                Voir les nouvelles factures
              </Link>
            )}
          </div>
          <button
            type="button"
            aria-label="Fermer"
            onClick={() => { setToastState(null); setError(null) }}
            className="self-start w-6 h-6 flex items-center justify-center bg-transparent border-0 text-gray-400 hover:text-white"
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
          </button>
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
