import { useState, useEffect } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { startSync, getSyncStatus } from '../api'

function SyncButton({ onSyncComplete }) {
  const [syncId, setSyncId] = useState(null)
  const [polling, setPolling] = useState(false)
  const [error, setError] = useState(null)
  const queryClient = useQueryClient()

  const syncMutation = useMutation({
    mutationFn: startSync,
    onSuccess: (data) => {
      console.log('Sync started:', data)
      setSyncId(data.sync_id)
      setPolling(true)
      setError(null)
    },
    onError: (err) => {
      console.error('Sync error:', err)
      setError(err.message)
    },
  })

  // Poll for sync status
  const { data: statusData } = useQuery({
    queryKey: ['sync-status', syncId],
    queryFn: () => getSyncStatus(syncId),
    enabled: polling && syncId !== null,
    refetchInterval: polling ? 2000 : false,
  })

  // Handle status changes
  useEffect(() => {
    if (statusData) {
      console.log('Sync status:', statusData)
      if (statusData.status === 'success') {
        setPolling(false)
        setSyncId(null)
        // Invalidate all queries to refresh data
        queryClient.invalidateQueries()
        if (onSyncComplete) {
          onSyncComplete()
        }
      } else if (statusData.status === 'error') {
        setPolling(false)
        setSyncId(null)
        setError(statusData.error_message || 'Sync failed')
      }
    }
  }, [statusData, onSyncComplete, queryClient])

  const isLoading = syncMutation.isPending || polling

  const handleClick = () => {
    console.log('Sync button clicked')
    setError(null)
    syncMutation.mutate()
  }

  return (
    <div className="flex items-center gap-2">
      <button
        onClick={handleClick}
        disabled={isLoading}
        className={`px-4 py-2 rounded-lg font-medium text-sm transition-colors ${
          isLoading
            ? 'bg-gray-300 text-gray-500 cursor-not-allowed'
            : 'bg-dhl-red text-white hover:bg-red-700'
        }`}
      >
        {isLoading ? (
          <span className="flex items-center gap-2">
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
            Synchronisation...
          </span>
        ) : (
          <span className="flex items-center gap-2">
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
          </span>
        )}
      </button>
      {error && (
        <span className="text-red-600 text-sm">{error}</span>
      )}
    </div>
  )
}

export default SyncButton
