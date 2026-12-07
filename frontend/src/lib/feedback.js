/**
 * App-wide feedback without native alert()/confirm(), which block the PWA on
 * iOS and say nothing about what to do next. <Feedback /> (mounted once in
 * App) renders what these functions emit.
 */
const listeners = new Set()
let nextId = 1

function emit(event) {
  listeners.forEach((fn) => fn(event))
}

export function subscribeFeedback(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

/** Short message at the bottom of the screen. kind: info | success | error */
export function toast(message, kind = 'info') {
  emit({ type: 'toast', id: nextId++, message, kind })
}
toast.success = (message) => toast(message, 'success')
toast.error = (message) => toast(message, 'error')

/** Ask before a destructive action. Resolves to true when confirmed. */
export function confirmAction(message, { confirmLabel = 'Confirmer', danger = false } = {}) {
  return new Promise((resolve) => {
    emit({ type: 'confirm', id: nextId++, message, confirmLabel, danger, resolve })
  })
}
