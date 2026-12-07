import { useEffect, useRef, useState } from 'react'
import { subscribeFeedback } from '../lib/feedback'

const TOAST_STYLES = {
  info: 'bg-gray-900 text-white',
  success: 'bg-emerald-700 text-white',
  error: 'bg-red-700 text-white',
}

/** Renders toasts and confirmation dialogs emitted by lib/feedback.js */
function Feedback() {
  const [toasts, setToasts] = useState([])
  const [pending, setPending] = useState(null)
  const confirmButton = useRef(null)

  useEffect(() => subscribeFeedback((event) => {
    if (event.type === 'toast') {
      setToasts((list) => [...list.slice(-2), event])
      setTimeout(() => setToasts((list) => list.filter((t) => t.id !== event.id)), event.kind === 'error' ? 8000 : 4000)
    } else if (event.type === 'confirm') {
      setPending(event)
    }
  }), [])

  useEffect(() => {
    if (!pending) return
    confirmButton.current?.focus()
    const onKey = (e) => e.key === 'Escape' && answer(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [pending]) // eslint-disable-line react-hooks/exhaustive-deps

  const answer = (value) => {
    pending?.resolve(value)
    setPending(null)
  }

  return (
    <>
      <div aria-live="polite" className="fixed z-[60] left-1/2 -translate-x-1/2 bottom-20 md:bottom-6 flex flex-col items-center gap-2 w-[calc(100%-2rem)] max-w-md pointer-events-none no-print">
        {toasts.map((t) => (
          <div key={t.id} role={t.kind === 'error' ? 'alert' : 'status'} className={`pointer-events-auto w-full rounded-xl px-4 py-3 text-sm shadow-lg whitespace-pre-line ${TOAST_STYLES[t.kind]}`}>
            <div className="flex items-start justify-between gap-3">
              <span>{t.message}</span>
              <button onClick={() => setToasts((l) => l.filter((x) => x.id !== t.id))} className="opacity-80 hover:opacity-100" aria-label="Fermer">✕</button>
            </div>
          </div>
        ))}
      </div>

      {pending && (
        <div className="fixed inset-0 z-[60] flex items-start justify-center bg-gray-900/45 px-4 pt-32 no-print" onClick={() => answer(false)}>
          <div role="alertdialog" aria-modal="true" aria-labelledby="confirm-msg" className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
            <p id="confirm-msg" className="text-base font-medium text-gray-900">{pending.message}</p>
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => answer(false)} className="h-10 px-4 rounded-lg border border-gray-200 text-sm font-medium">Annuler</button>
              <button
                ref={confirmButton}
                onClick={() => answer(true)}
                className={`h-10 px-4 rounded-lg text-sm font-semibold text-white ${pending.danger ? 'bg-red-700' : 'bg-gray-900'}`}
              >
                {pending.confirmLabel}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}

export default Feedback
