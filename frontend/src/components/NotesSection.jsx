import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { fetchInvoiceNotes, createInvoiceNote, updateInvoiceNote, deleteInvoiceNote } from '../api'
import { usePermissions } from '../lib/permissions'

function NotesSection({ invoiceType, invoiceId }) {
  const [newNote, setNewNote] = useState('')
  const [editingNote, setEditingNote] = useState(null)
  const [editContent, setEditContent] = useState('')
  const queryClient = useQueryClient()
  const { can } = usePermissions()
  const canNotes = can('notes')

  const { data, isLoading } = useQuery({
    queryKey: ['notes', invoiceType, invoiceId],
    queryFn: () => fetchInvoiceNotes(invoiceType, invoiceId),
  })

  const createMutation = useMutation({
    mutationFn: (content) => createInvoiceNote(invoiceType, invoiceId, content),
    onSuccess: () => {
      queryClient.invalidateQueries(['notes', invoiceType, invoiceId])
      setNewNote('')
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ noteId, content }) => updateInvoiceNote(noteId, content),
    onSuccess: () => {
      queryClient.invalidateQueries(['notes', invoiceType, invoiceId])
      setEditingNote(null)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (noteId) => deleteInvoiceNote(noteId),
    onSuccess: () => {
      queryClient.invalidateQueries(['notes', invoiceType, invoiceId])
    },
  })

  const handleSubmit = (e) => {
    e.preventDefault()
    if (newNote.trim()) {
      createMutation.mutate(newNote.trim())
    }
  }

  const handleUpdate = (noteId) => {
    if (editContent.trim()) {
      updateMutation.mutate({ noteId, content: editContent.trim() })
    }
  }

  const startEditing = (note) => {
    setEditingNote(note.id)
    setEditContent(note.content)
  }

  const formatDate = (dateStr) => {
    if (!dateStr) return ''
    const s = /^\d{4}-\d{2}-\d{2}$/.test(dateStr) ? `${dateStr}T00:00:00` : dateStr
    const date = new Date(s)
    return date.toLocaleDateString('fr-FR') + ' ' + date.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
  }

  return (
    <div className="card">
      <div className="card-header flex items-center justify-between">
        <span>Notes</span>
        <span className="text-xs text-gray-500">{data?.notes?.length || 0} note(s)</span>
      </div>
      <div className="card-body space-y-3">
        {/* Add new note form */}
        {canNotes && (
        <form onSubmit={handleSubmit} className="space-y-2">
          <textarea
            value={newNote}
            onChange={(e) => setNewNote(e.target.value)}
            placeholder="Ajouter une note..."
            className="input w-full min-h-[60px] resize-none text-sm"
            rows={2}
          />
          <button
            type="submit"
            disabled={!newNote.trim() || createMutation.isLoading}
            className="btn-primary text-sm"
          >
            {createMutation.isLoading ? 'Ajout...' : 'Ajouter'}
          </button>
        </form>
        )}

        {/* Notes list */}
        {isLoading ? (
          <div className="text-center py-4 text-sm text-gray-500">Chargement...</div>
        ) : data?.notes?.length === 0 ? (
          <div className="text-center py-4 text-sm text-gray-400">Aucune note</div>
        ) : (
          <div className="space-y-2 border-t pt-3">
            {data?.notes?.map((note) => (
              <div key={note.id} className="bg-gray-50 rounded-lg p-3">
                {editingNote === note.id ? (
                  <div className="space-y-2">
                    <textarea
                      value={editContent}
                      onChange={(e) => setEditContent(e.target.value)}
                      className="input w-full min-h-[60px] resize-none text-sm"
                      rows={2}
                    />
                    <div className="flex gap-2">
                      <button
                        onClick={() => handleUpdate(note.id)}
                        disabled={updateMutation.isLoading}
                        className="btn-primary text-xs"
                      >
                        Enregistrer
                      </button>
                      <button
                        onClick={() => setEditingNote(null)}
                        className="btn-secondary text-xs"
                      >
                        Annuler
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="text-sm whitespace-pre-wrap">{note.content}</p>
                    <div className="flex items-center justify-between mt-2 pt-2 border-t border-gray-200">
                      <span className="text-xs text-gray-400">
                        {formatDate(note.created_at)}
                        {note.updated_at && note.updated_at !== note.created_at && (
                          <span className="ml-1">(modifie)</span>
                        )}
                      </span>
                      {canNotes && (
                      <div className="flex gap-2">
                        <button
                          onClick={() => startEditing(note)}
                          className="text-xs text-blue-600 hover:underline"
                        >
                          Modifier
                        </button>
                        <button
                          onClick={() => {
                            if (confirm('Supprimer cette note ?')) {
                              deleteMutation.mutate(note.id)
                            }
                          }}
                          className="text-xs text-red-600 hover:underline"
                        >
                          Supprimer
                        </button>
                      </div>
                      )}
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default NotesSection
