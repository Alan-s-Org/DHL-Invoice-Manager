import { useState, useEffect, useCallback, useMemo, useRef } from 'react'
import {
  adminFetchSeers, adminFetchSeer, adminPermissionsCatalog, adminCreateSeer,
  adminApproveSeer, adminRefuseSeer, adminRevokeSeer, adminUpdateSeer,
  adminDeleteSeer, adminBulkSeers, adminRevokeSeerSessions, adminSeerAudit,
} from '../api'
import { cn, formatDateTime, formatRelativeTime } from '../lib/utils'
import { Badge, Card, Button, Spinner } from './ui'

/**
 * Administration des observateurs (seers).
 *
 * - Demandes d'acces : approuver / refuser (avec motif)
 * - Comptes : modifier (infos, permissions, expiration, mot de passe),
 *   revoquer, supprimer, fermer les sessions
 * - Actions groupees : approbation, refus, revocation, suppression,
 *   permissions (remplacer / ajouter / retirer), expiration
 * - Journal d'activite complet
 */

const STATUS_FILTERS = [
  { key: 'all', label: 'Tous' },
  { key: 'pending', label: 'En attente' },
  { key: 'approved', label: 'Actifs' },
  { key: 'revoked', label: 'Revoques' },
  { key: 'refused', label: 'Refuses' },
  { key: 'expired', label: 'Expires' },
]

const ACTION_LABELS = {
  request_submitted: 'Demande envoyee',
  request_resubmitted: 'Demande renvoyee',
  approved: 'Approuve',
  refused: 'Refuse',
  revoked: 'Revoque',
  deleted: 'Supprime',
  updated: 'Modifie',
  permissions_updated: 'Permissions modifiees',
  expiry_updated: 'Expiration modifiee',
  created_by_admin: 'Cree par l\'admin',
  sessions_revoked: 'Sessions fermees',
  session_revoked: 'Session fermee',
  login: 'Connexion',
  login_denied: 'Connexion refusee',
}

function statusBadge(seer) {
  if (seer.status === 'approved' && seer.is_expired) {
    return <Badge variant="warning" size="sm">Expire</Badge>
  }
  switch (seer.status) {
    case 'pending':
      return <Badge variant="amber" size="sm" dot>En attente</Badge>
    case 'approved':
      return <Badge variant="success" size="sm">Actif</Badge>
    case 'refused':
      return <Badge variant="neutral" size="sm">Refuse</Badge>
    case 'revoked':
      return <Badge variant="error" size="sm">Revoque</Badge>
    default:
      return <Badge variant="neutral" size="sm">{seer.status}</Badge>
  }
}

/* ---------- Modal generique ---------- */

function Modal({ title, onClose, children, footer, wide = false }) {
  return (
    <div className="fixed inset-0 z-50 flex items-end md:items-center justify-center">
      <div className="absolute inset-0 bg-black/40" onClick={onClose} />
      <div className={cn(
        'relative bg-white w-full md:rounded-xl rounded-t-xl shadow-xl flex flex-col max-h-[92vh] md:max-h-[85vh]',
        wide ? 'md:max-w-2xl' : 'md:max-w-lg'
      )}>
        <div className="flex items-center justify-between px-4 py-3 border-b">
          <h3 className="font-semibold text-gray-900">{title}</h3>
          <button onClick={onClose} className="p-1 rounded hover:bg-gray-100 text-gray-500" aria-label="Fermer">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        <div className="px-4 py-4 overflow-y-auto flex-1">{children}</div>
        {footer && <div className="px-4 py-3 border-t bg-gray-50 md:rounded-b-xl flex justify-end gap-2 flex-wrap">{footer}</div>}
      </div>
    </div>
  )
}

/* ---------- Editeur de permissions (matrice + presets) ---------- */

function PermissionEditor({ catalog, value, onChange }) {
  if (!catalog) return <div className="py-4 text-center"><Spinner size="sm" /></div>

  const sections = value?.sections || []
  const actions = value?.actions || []

  const toggle = (bucket, key) => {
    const current = bucket === 'sections' ? sections : actions
    const next = current.includes(key) ? current.filter(k => k !== key) : [...current, key]
    onChange({ sections, actions, [bucket]: next })
  }

  const applyPreset = (presetKey) => {
    const preset = catalog.presets[presetKey]
    if (preset) onChange({ sections: [...preset.sections], actions: [...preset.actions] })
  }

  const matchesPreset = (presetKey) => {
    const preset = catalog.presets[presetKey]
    if (!preset) return false
    return preset.sections.length === sections.length &&
      preset.sections.every(k => sections.includes(k)) &&
      preset.actions.length === actions.length &&
      preset.actions.every(k => actions.includes(k))
  }

  return (
    <div className="space-y-4">
      {/* Presets */}
      <div>
        <div className="text-xs font-semibold text-gray-500 uppercase mb-1.5">Modeles</div>
        <div className="flex flex-wrap gap-1.5">
          {Object.entries(catalog.presets).map(([key, preset]) => (
            <button
              key={key}
              type="button"
              onClick={() => applyPreset(key)}
              title={preset.description}
              className={cn(
                'px-2.5 py-1 rounded-full text-xs font-medium border transition-colors',
                matchesPreset(key)
                  ? 'bg-dhl-yellow border-yellow-400 text-gray-900'
                  : 'bg-white border-gray-200 text-gray-600 hover:border-gray-300 hover:bg-gray-50'
              )}
            >
              {preset.label}
            </button>
          ))}
        </div>
      </div>

      {/* Sections */}
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <div className="text-xs font-semibold text-gray-500 uppercase">Sections visibles</div>
          <button
            type="button"
            className="text-xs text-gray-500 hover:text-dhl-red underline"
            onClick={() => onChange({
              sections: sections.length === catalog.sections.length ? [] : catalog.sections.map(s => s.key),
              actions,
            })}
          >
            {sections.length === catalog.sections.length ? 'Tout decocher' : 'Tout cocher'}
          </button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1">
          {catalog.sections.map(section => (
            <label key={section.key} className="flex items-start gap-2 p-2 rounded-lg hover:bg-gray-50 cursor-pointer">
              <input
                type="checkbox"
                checked={sections.includes(section.key)}
                onChange={() => toggle('sections', section.key)}
                className="mt-0.5 rounded border-gray-300 text-dhl-red focus:ring-dhl-red"
              />
              <span>
                <span className="block text-sm font-medium text-gray-800">{section.label}</span>
                <span className="block text-xs text-gray-500">{section.description}</span>
              </span>
            </label>
          ))}
        </div>
      </div>

      {/* Actions */}
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <div className="text-xs font-semibold text-gray-500 uppercase">Actions autorisees</div>
          <button
            type="button"
            className="text-xs text-gray-500 hover:text-dhl-red underline"
            onClick={() => onChange({
              sections,
              actions: actions.length === catalog.actions.length ? [] : catalog.actions.map(a => a.key),
            })}
          >
            {actions.length === catalog.actions.length ? 'Tout decocher' : 'Tout cocher'}
          </button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1">
          {catalog.actions.map(action => (
            <label key={action.key} className="flex items-start gap-2 p-2 rounded-lg hover:bg-gray-50 cursor-pointer">
              <input
                type="checkbox"
                checked={actions.includes(action.key)}
                onChange={() => toggle('actions', action.key)}
                className="mt-0.5 rounded border-gray-300 text-dhl-red focus:ring-dhl-red"
              />
              <span>
                <span className="block text-sm font-medium text-gray-800">{action.label}</span>
                <span className="block text-xs text-gray-500">{action.description}</span>
              </span>
            </label>
          ))}
        </div>
      </div>
    </div>
  )
}

function PermissionSummary({ permissions, catalog }) {
  const sections = permissions?.sections || []
  const actions = permissions?.actions || []
  const title = useMemo(() => {
    if (!catalog) return ''
    const sectionLabels = catalog.sections.filter(s => sections.includes(s.key)).map(s => s.label)
    const actionLabels = catalog.actions.filter(a => actions.includes(a.key)).map(a => a.label)
    return `Sections : ${sectionLabels.join(', ') || 'aucune'}\nActions : ${actionLabels.join(', ') || 'aucune'}`
  }, [catalog, permissions])

  return (
    <span className="inline-flex gap-1 cursor-help" title={title}>
      <Badge variant="blue" size="sm">{sections.length} section{sections.length > 1 ? 's' : ''}</Badge>
      <Badge variant="purple" size="sm">{actions.length} action{actions.length > 1 ? 's' : ''}</Badge>
    </span>
  )
}

/* ---------- Champ date d'expiration ---------- */

function ExpiryField({ value, onChange }) {
  return (
    <div>
      <label className="block text-sm font-medium text-gray-700 mb-1">
        Date d'expiration <span className="text-gray-400">(optionnel)</span>
      </label>
      <div className="flex items-center gap-2">
        <input
          type="date"
          value={value || ''}
          onChange={(e) => onChange(e.target.value || null)}
          className="px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none"
        />
        {value && (
          <button type="button" onClick={() => onChange(null)} className="text-xs text-gray-500 hover:text-dhl-red underline">
            Sans expiration
          </button>
        )}
      </div>
      <p className="text-xs text-gray-400 mt-1">L'acces se coupe automatiquement a la fin de cette journee.</p>
    </div>
  )
}

/* ---------- Composant principal ---------- */

function Admin({ onPendingCountChange }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [selected, setSelected] = useState(new Set())
  const [catalog, setCatalog] = useState(null)
  const [modal, setModal] = useState(null) // {type, seer?}
  const [busy, setBusy] = useState(false)
  const [generatedCreds, setGeneratedCreds] = useState(null)
  const [audit, setAudit] = useState(null)
  const [auditOpen, setAuditOpen] = useState(false)
  const searchTimer = useRef(null)

  const loadSeers = useCallback(async () => {
    try {
      setError('')
      const result = await adminFetchSeers({
        status: statusFilter,
        search: search || undefined,
        limit: 500,
      })
      setData(result)
      if (onPendingCountChange) onPendingCountChange(result.stats?.pending || 0)
    } catch (err) {
      setError(err.message || 'Erreur de chargement')
    } finally {
      setLoading(false)
    }
  }, [statusFilter, search, onPendingCountChange])

  const loadAudit = useCallback(async () => {
    try {
      const result = await adminSeerAudit({ limit: 50 })
      setAudit(result.items)
    } catch {
      setAudit([])
    }
  }, [])

  useEffect(() => { loadSeers() }, [loadSeers])
  useEffect(() => { adminPermissionsCatalog().then(setCatalog).catch(() => {}) }, [])
  useEffect(() => { if (auditOpen) loadAudit() }, [auditOpen, loadAudit])

  // Recherche avec debounce
  const onSearchInput = (value) => {
    setSearchInput(value)
    clearTimeout(searchTimer.current)
    searchTimer.current = setTimeout(() => setSearch(value), 300)
  }

  const refresh = () => {
    loadSeers()
    if (auditOpen) loadAudit()
  }

  const run = async (fn, { keepModal = false, confirmText = null } = {}) => {
    if (confirmText && !window.confirm(confirmText)) return
    setBusy(true)
    setError('')
    try {
      await fn()
      if (!keepModal) setModal(null)
      refresh()
    } catch (err) {
      setError(err.message || 'Erreur')
    } finally {
      setBusy(false)
    }
  }

  const items = data?.items || []
  const stats = data?.stats || {}

  // Selection
  const toggleSelect = (id) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const visibleIds = items.map(s => s.id)
  const allSelected = visibleIds.length > 0 && visibleIds.every(id => selected.has(id))
  const toggleSelectAll = () => {
    setSelected(allSelected ? new Set() : new Set(visibleIds))
  }
  const selectedIds = [...selected].filter(id => visibleIds.includes(id))

  const bulk = (payload, confirmText = null) =>
    run(async () => {
      const result = await adminBulkSeers({ ids: selectedIds, ...payload })
      if (result.failed > 0) {
        setError(`${result.failed} operation(s) en echec sur ${result.processed}`)
      }
      setSelected(new Set())
    }, { confirmText })

  /* ----- rendu ----- */

  return (
    <div className="space-y-4">
      {/* En-tete */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg md:text-xl font-bold text-gray-900">Administration des observateurs</h2>
          <p className="text-xs md:text-sm text-gray-500">
            Demandes d'acces, permissions granulaires et sessions
          </p>
        </div>
        <Button variant="yellow" size="sm" onClick={() => setModal({ type: 'invite' })}>
          ➕ Inviter un observateur
        </Button>
      </div>

      {/* Message d'erreur global */}
      {error && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-lg text-red-700 text-sm flex items-center justify-between gap-2">
          <span>{error}</span>
          <button onClick={() => setError('')} className="text-red-400 hover:text-red-600">✕</button>
        </div>
      )}

      {/* Identifiants generes (affiches une seule fois) */}
      {generatedCreds && (
        <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-lg text-sm text-emerald-900">
          <div className="flex items-start justify-between gap-2">
            <div>
              <p className="font-medium mb-1">Observateur cree — transmettez ces identifiants :</p>
              <p>Email : <code className="bg-white px-1.5 py-0.5 rounded border">{generatedCreds.email}</code></p>
              <p className="mt-1">
                Mot de passe : <code className="bg-white px-1.5 py-0.5 rounded border">{generatedCreds.password}</code>
                <button
                  className="ml-2 text-xs underline hover:text-emerald-700"
                  onClick={() => navigator.clipboard?.writeText(generatedCreds.password)}
                >
                  Copier
                </button>
              </p>
              <p className="text-xs text-emerald-700 mt-1">Ce mot de passe ne sera plus jamais affiche.</p>
            </div>
            <button onClick={() => setGeneratedCreds(null)} className="text-emerald-500 hover:text-emerald-700">✕</button>
          </div>
        </div>
      )}

      {/* Statistiques */}
      <div className="grid grid-cols-3 md:grid-cols-6 gap-2">
        {[
          { key: 'pending', label: 'En attente', color: 'text-amber-600' },
          { key: 'approved', label: 'Actifs', color: 'text-emerald-600' },
          { key: 'expired', label: 'Expires', color: 'text-orange-600' },
          { key: 'revoked', label: 'Revoques', color: 'text-red-600' },
          { key: 'refused', label: 'Refuses', color: 'text-gray-600' },
          { key: 'total', label: 'Total', color: 'text-gray-900' },
        ].map(stat => (
          <Card
            key={stat.key}
            padding="sm"
            pressable
            onClick={() => setStatusFilter(stat.key === 'total' ? 'all' : stat.key)}
            className={cn(
              'text-center',
              statusFilter === (stat.key === 'total' ? 'all' : stat.key) && 'ring-2 ring-dhl-yellow'
            )}
          >
            <div className={cn('text-xl md:text-2xl font-bold', stat.color)}>{stats[stat.key] ?? 0}</div>
            <div className="text-[10px] md:text-xs text-gray-500">{stat.label}</div>
          </Card>
        ))}
      </div>

      {/* Liste */}
      <Card padding="none">
        {/* Barre d'outils */}
        <div className="p-3 border-b border-gray-100 flex flex-wrap items-center gap-2">
          <div className="flex gap-1 overflow-x-auto">
            {STATUS_FILTERS.map(f => (
              <button
                key={f.key}
                onClick={() => setStatusFilter(f.key)}
                className={cn(
                  'px-2.5 py-1.5 rounded-full text-xs font-medium whitespace-nowrap transition-colors',
                  statusFilter === f.key
                    ? 'bg-gray-900 text-white'
                    : 'bg-gray-100 text-gray-600 hover:bg-gray-200'
                )}
              >
                {f.label}
                {f.key === 'pending' && stats.pending > 0 && (
                  <span className="ml-1 bg-dhl-red text-white rounded-full px-1.5 text-[10px]">{stats.pending}</span>
                )}
              </button>
            ))}
          </div>
          <input
            type="search"
            value={searchInput}
            onChange={(e) => onSearchInput(e.target.value)}
            placeholder="Rechercher nom ou email..."
            className="flex-1 min-w-[160px] px-3 py-1.5 border border-gray-200 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none"
          />
        </div>

        {/* Barre d'actions groupees */}
        {selectedIds.length > 0 && (
          <div className="px-3 py-2 bg-yellow-50 border-b border-yellow-200 flex flex-wrap items-center gap-1.5 text-sm">
            <span className="font-medium text-gray-800 mr-1">{selectedIds.length} selectionne{selectedIds.length > 1 ? 's' : ''}</span>
            <Button size="sm" variant="success" disabled={busy} onClick={() => bulk({ action: 'approve' })}>✓ Approuver</Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => setModal({ type: 'bulk-perms' })}>🔑 Permissions</Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => setModal({ type: 'bulk-expiry' })}>⏳ Expiration</Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => setModal({ type: 'bulk-refuse' })}>✗ Refuser</Button>
            <Button size="sm" variant="secondary" disabled={busy}
              onClick={() => bulk({ action: 'revoke' }, `Revoquer l'acces de ${selectedIds.length} observateur(s) ? Leurs sessions seront fermees.`)}>
              ⛔ Revoquer
            </Button>
            <Button size="sm" variant="destructive" disabled={busy}
              onClick={() => bulk({ action: 'delete' }, `Supprimer definitivement ${selectedIds.length} observateur(s) ?`)}>
              🗑 Supprimer
            </Button>
            <button onClick={() => setSelected(new Set())} className="ml-auto text-gray-400 hover:text-gray-600 px-1">✕</button>
          </div>
        )}

        {loading ? (
          <div className="p-10 text-center"><Spinner /></div>
        ) : items.length === 0 ? (
          <div className="p-10 text-center text-gray-500 text-sm">
            <div className="text-3xl mb-2">👁️</div>
            {search || statusFilter !== 'all'
              ? 'Aucun observateur ne correspond a ces filtres.'
              : "Aucune demande d'acces pour le moment. Les demandes faites depuis la page de connexion apparaitront ici."}
          </div>
        ) : (
          <>
            {/* Tableau desktop */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-gray-500 uppercase border-b border-gray-100">
                    <th className="px-3 py-2 w-8">
                      <input type="checkbox" checked={allSelected} onChange={toggleSelectAll}
                        className="rounded border-gray-300 text-dhl-red focus:ring-dhl-red" />
                    </th>
                    <th className="px-3 py-2">Observateur</th>
                    <th className="px-3 py-2">Statut</th>
                    <th className="px-3 py-2">Permissions</th>
                    <th className="px-3 py-2">Expiration</th>
                    <th className="px-3 py-2">Derniere connexion</th>
                    <th className="px-3 py-2">Demande le</th>
                    <th className="px-3 py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map(seer => (
                    <tr key={seer.id} className={cn('border-b border-gray-50 hover:bg-gray-50', selected.has(seer.id) && 'bg-yellow-50')}>
                      <td className="px-3 py-2.5">
                        <input type="checkbox" checked={selected.has(seer.id)} onChange={() => toggleSelect(seer.id)}
                          className="rounded border-gray-300 text-dhl-red focus:ring-dhl-red" />
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-gray-900">{seer.name || '—'}</div>
                        <div className="text-xs text-gray-500">{seer.email}</div>
                        {seer.message && (
                          <div className="text-xs text-gray-400 italic mt-0.5 max-w-[240px] truncate" title={seer.message}>
                            « {seer.message} »
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        {statusBadge(seer)}
                        {seer.status === 'refused' && seer.refusal_reason && (
                          <div className="text-[11px] text-gray-400 mt-0.5 max-w-[140px] truncate" title={seer.refusal_reason}>
                            {seer.refusal_reason}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5"><PermissionSummary permissions={seer.permissions} catalog={catalog} /></td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">
                        {seer.expires_at ? formatDateTime(seer.expires_at).split(' ')[0] : '—'}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">
                        {seer.last_login_at ? formatRelativeTime(seer.last_login_at) : 'Jamais'}
                        {seer.active_sessions > 0 && (
                          <span className="ml-1 text-emerald-600" title={`${seer.active_sessions} session(s) active(s)`}>●</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-gray-600">
                        {seer.created_at ? formatDateTime(seer.created_at).split(' ')[0] : '—'}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex justify-end gap-1">
                          {seer.status === 'pending' && (
                            <>
                              <button
                                title="Approuver"
                                className="p-1.5 rounded-lg text-emerald-600 hover:bg-emerald-50"
                                onClick={() => setModal({ type: 'approve', seer })}
                              >✓</button>
                              <button
                                title="Refuser"
                                className="p-1.5 rounded-lg text-red-500 hover:bg-red-50"
                                onClick={() => setModal({ type: 'refuse', seer })}
                              >✗</button>
                            </>
                          )}
                          {seer.status !== 'pending' && seer.status !== 'approved' && (
                            <button
                              title="Re-approuver"
                              className="p-1.5 rounded-lg text-emerald-600 hover:bg-emerald-50"
                              onClick={() => setModal({ type: 'approve', seer })}
                            >✓</button>
                          )}
                          {seer.status === 'approved' && (
                            <button
                              title="Revoquer l'acces"
                              className="p-1.5 rounded-lg text-orange-500 hover:bg-orange-50"
                              onClick={() => run(
                                () => adminRevokeSeer(seer.id),
                                { confirmText: `Revoquer l'acces de ${seer.email} ? Ses sessions seront fermees.` }
                              )}
                            >⛔</button>
                          )}
                          <button
                            title="Modifier"
                            className="p-1.5 rounded-lg text-gray-500 hover:bg-gray-100"
                            onClick={() => setModal({ type: 'edit', seer })}
                          >✏️</button>
                          <button
                            title="Supprimer"
                            className="p-1.5 rounded-lg text-red-500 hover:bg-red-50"
                            onClick={() => run(
                              () => adminDeleteSeer(seer.id),
                              { confirmText: `Supprimer definitivement ${seer.email} ?` }
                            )}
                          >🗑</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Cartes mobile */}
            <div className="md:hidden divide-y divide-gray-100">
              {items.map(seer => (
                <div key={seer.id} className={cn('p-3', selected.has(seer.id) && 'bg-yellow-50')}>
                  <div className="flex items-start gap-2.5">
                    <input type="checkbox" checked={selected.has(seer.id)} onChange={() => toggleSelect(seer.id)}
                      className="mt-1 rounded border-gray-300 text-dhl-red focus:ring-dhl-red" />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-gray-900 truncate">{seer.name || seer.email}</span>
                        {statusBadge(seer)}
                      </div>
                      <div className="text-xs text-gray-500 truncate">{seer.email}</div>
                      {seer.message && (
                        <div className="text-xs text-gray-400 italic mt-0.5">« {seer.message} »</div>
                      )}
                      <div className="mt-1.5 flex items-center gap-2 flex-wrap text-xs text-gray-500">
                        <PermissionSummary permissions={seer.permissions} catalog={catalog} />
                        {seer.expires_at && <span>⏳ {formatDateTime(seer.expires_at).split(' ')[0]}</span>}
                        <span>{seer.last_login_at ? `Vu ${formatRelativeTime(seer.last_login_at)}` : 'Jamais connecte'}</span>
                      </div>
                      <div className="mt-2 flex gap-1.5 flex-wrap">
                        {seer.status === 'pending' ? (
                          <>
                            <Button size="sm" variant="success" onClick={() => setModal({ type: 'approve', seer })}>✓ Approuver</Button>
                            <Button size="sm" variant="secondary" onClick={() => setModal({ type: 'refuse', seer })}>✗ Refuser</Button>
                          </>
                        ) : seer.status === 'approved' ? (
                          <Button size="sm" variant="secondary"
                            onClick={() => run(() => adminRevokeSeer(seer.id),
                              { confirmText: `Revoquer l'acces de ${seer.email} ?` })}>
                            ⛔ Revoquer
                          </Button>
                        ) : (
                          <Button size="sm" variant="success" onClick={() => setModal({ type: 'approve', seer })}>✓ Re-approuver</Button>
                        )}
                        <Button size="sm" variant="ghost" onClick={() => setModal({ type: 'edit', seer })}>✏️ Modifier</Button>
                        <Button size="sm" variant="ghost" className="text-red-500"
                          onClick={() => run(() => adminDeleteSeer(seer.id),
                            { confirmText: `Supprimer definitivement ${seer.email} ?` })}>
                          🗑
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </>
        )}
      </Card>

      {/* Journal d'activite */}
      <Card padding="none">
        <button
          className="w-full px-4 py-3 flex items-center justify-between text-sm font-semibold text-gray-800 hover:bg-gray-50"
          onClick={() => setAuditOpen(!auditOpen)}
        >
          <span>📜 Journal d'activite</span>
          <span className="text-gray-400">{auditOpen ? '▲' : '▼'}</span>
        </button>
        {auditOpen && (
          <div className="border-t border-gray-100">
            {audit === null ? (
              <div className="p-6 text-center"><Spinner size="sm" /></div>
            ) : audit.length === 0 ? (
              <div className="p-6 text-center text-sm text-gray-500">Aucune activite enregistree.</div>
            ) : (
              <div className="divide-y divide-gray-50 max-h-96 overflow-y-auto">
                {audit.map(entry => (
                  <div key={entry.id} className="px-4 py-2 flex items-center gap-3 text-sm">
                    <span className={cn(
                      'shrink-0 w-2 h-2 rounded-full',
                      entry.action.includes('denied') || entry.action === 'refused' || entry.action === 'revoked' || entry.action === 'deleted'
                        ? 'bg-red-400'
                        : entry.action === 'approved' || entry.action === 'login'
                          ? 'bg-emerald-400'
                          : 'bg-gray-300'
                    )} />
                    <div className="flex-1 min-w-0">
                      <span className="font-medium text-gray-800">{ACTION_LABELS[entry.action] || entry.action}</span>
                      {entry.seer_email && <span className="text-gray-500"> — {entry.seer_email}</span>}
                      {entry.details?.reason && <span className="text-gray-400 italic"> ({entry.details.reason})</span>}
                      <div className="text-xs text-gray-400">
                        {entry.actor_type === 'admin' ? `par ${entry.actor}` : entry.actor_type === 'seer' ? 'par l\'observateur' : ''}
                      </div>
                    </div>
                    <span className="text-xs text-gray-400 whitespace-nowrap">{formatRelativeTime(entry.created_at)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </Card>

      {/* ----- Modales ----- */}

      {modal?.type === 'approve' && (
        <ApproveModal
          seer={modal.seer}
          catalog={catalog}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(payload) => run(() => adminApproveSeer(modal.seer.id, payload))}
        />
      )}

      {modal?.type === 'refuse' && (
        <RefuseModal
          seer={modal.seer}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(reason) => run(() => adminRefuseSeer(modal.seer.id, reason))}
        />
      )}

      {modal?.type === 'edit' && (
        <EditModal
          seerId={modal.seer.id}
          catalog={catalog}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(payload) => run(() => adminUpdateSeer(modal.seer.id, payload))}
          onRevokeSessions={() => run(() => adminRevokeSeerSessions(modal.seer.id), { keepModal: true })}
        />
      )}

      {modal?.type === 'invite' && (
        <InviteModal
          catalog={catalog}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(payload) => run(async () => {
            const result = await adminCreateSeer(payload)
            if (result.generated_password) {
              setGeneratedCreds({ email: result.seer.email, password: result.generated_password })
            }
          })}
        />
      )}

      {modal?.type === 'bulk-perms' && (
        <BulkPermissionsModal
          count={selectedIds.length}
          catalog={catalog}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(permissions, mode) => bulk({ action: 'set_permissions', permissions, permission_mode: mode })}
        />
      )}

      {modal?.type === 'bulk-expiry' && (
        <BulkExpiryModal
          count={selectedIds.length}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(expiresAt) => bulk({ action: 'set_expiry', expires_at: expiresAt })}
        />
      )}

      {modal?.type === 'bulk-refuse' && (
        <RefuseModal
          count={selectedIds.length}
          busy={busy}
          onClose={() => setModal(null)}
          onSubmit={(reason) => bulk({ action: 'refuse', reason: reason || undefined })}
        />
      )}
    </div>
  )
}

/* ---------- Modales specifiques ---------- */

function ApproveModal({ seer, catalog, busy, onClose, onSubmit }) {
  const [permissions, setPermissions] = useState(seer.permissions || { sections: [], actions: [] })
  const [expiresAt, setExpiresAt] = useState(seer.expires_at ? seer.expires_at.slice(0, 10) : null)

  return (
    <Modal
      title={`Approuver ${seer.name || seer.email}`}
      onClose={onClose}
      wide
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="success" loading={busy}
            onClick={() => onSubmit({ permissions, expires_at: expiresAt })}>
            ✓ Approuver l'acces
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="p-3 bg-gray-50 rounded-lg text-sm">
          <div className="font-medium text-gray-900">{seer.name}</div>
          <div className="text-gray-500">{seer.email}</div>
          {seer.message && <div className="text-gray-500 italic mt-1">« {seer.message} »</div>}
        </div>
        <PermissionEditor catalog={catalog} value={permissions} onChange={setPermissions} />
        <ExpiryField value={expiresAt} onChange={setExpiresAt} />
      </div>
    </Modal>
  )
}

function RefuseModal({ seer, count, busy, onClose, onSubmit }) {
  const [reason, setReason] = useState('')
  return (
    <Modal
      title={seer ? `Refuser ${seer.name || seer.email}` : `Refuser ${count} demande(s)`}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="destructive" loading={busy} onClick={() => onSubmit(reason)}>✗ Refuser</Button>
        </>
      }
    >
      <label className="block text-sm font-medium text-gray-700 mb-1">
        Motif <span className="text-gray-400">(optionnel, garde en interne)</span>
      </label>
      <textarea
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        rows={3}
        autoFocus
        className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none resize-none"
        placeholder="Ex : personne inconnue, demande non justifiee..."
      />
      <p className="text-xs text-gray-400 mt-2">
        La personne pourra soumettre une nouvelle demande plus tard.
      </p>
    </Modal>
  )
}

function EditModal({ seerId, catalog, busy, onClose, onSubmit, onRevokeSessions }) {
  const [detail, setDetail] = useState(null)
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [permissions, setPermissions] = useState({ sections: [], actions: [] })
  const [expiresAt, setExpiresAt] = useState(null)
  const [newPassword, setNewPassword] = useState('')

  useEffect(() => {
    adminFetchSeer(seerId).then((data) => {
      setDetail(data)
      setName(data.seer.name || '')
      setEmail(data.seer.email || '')
      setPermissions(data.seer.permissions || { sections: [], actions: [] })
      setExpiresAt(data.seer.expires_at ? data.seer.expires_at.slice(0, 10) : null)
    }).catch(() => setDetail({ error: true }))
  }, [seerId])

  const save = () => {
    const payload = {
      name,
      email,
      permissions,
      expires_at: expiresAt,
    }
    if (newPassword) payload.password = newPassword
    onSubmit(payload)
  }

  if (!detail) {
    return (
      <Modal title="Modifier" onClose={onClose} wide>
        <div className="p-8 text-center"><Spinner /></div>
      </Modal>
    )
  }

  if (detail.error) {
    return (
      <Modal title="Modifier" onClose={onClose}>
        <p className="text-sm text-red-600">Impossible de charger la fiche de l'observateur.</p>
      </Modal>
    )
  }

  return (
    <Modal
      title={`Modifier ${detail.seer.name || detail.seer.email}`}
      onClose={onClose}
      wide
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="primary" loading={busy} onClick={save}>Enregistrer</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          {statusBadge(detail.seer)}
          <span className="text-xs text-gray-400">
            {detail.seer.login_count || 0} connexion{(detail.seer.login_count || 0) > 1 ? 's' : ''} au total
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Nom</label>
            <input
              type="text" value={name} onChange={(e) => setName(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none"
            />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Email</label>
            <input
              type="email" value={email} onChange={(e) => setEmail(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none"
            />
          </div>
        </div>

        <PermissionEditor catalog={catalog} value={permissions} onChange={setPermissions} />
        <ExpiryField value={expiresAt} onChange={setExpiresAt} />

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">
            Nouveau mot de passe <span className="text-gray-400">(optionnel — ferme toutes les sessions)</span>
          </label>
          <input
            type="text" value={newPassword} onChange={(e) => setNewPassword(e.target.value)}
            minLength={8} placeholder="Laisser vide pour ne pas changer"
            className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none"
          />
        </div>

        {/* Sessions actives */}
        <div className="border border-gray-100 rounded-lg">
          <div className="px-3 py-2 flex items-center justify-between border-b border-gray-100">
            <span className="text-sm font-medium text-gray-800">
              Sessions actives ({detail.sessions.length})
            </span>
            {detail.sessions.length > 0 && (
              <Button size="sm" variant="secondary" disabled={busy}
                onClick={() => {
                  onRevokeSessions()
                  setDetail({ ...detail, sessions: [] })
                }}>
                Tout deconnecter
              </Button>
            )}
          </div>
          {detail.sessions.length === 0 ? (
            <div className="px-3 py-3 text-xs text-gray-400">Aucune session active.</div>
          ) : (
            <div className="divide-y divide-gray-50">
              {detail.sessions.map(s => (
                <div key={s.id} className="px-3 py-2 text-xs text-gray-600 flex justify-between gap-2">
                  <span className="truncate" title={s.user_agent || ''}>
                    {s.ip_address || 'IP inconnue'} · {s.user_agent ? s.user_agent.slice(0, 40) : 'appareil inconnu'}
                  </span>
                  <span className="text-gray-400 whitespace-nowrap">
                    {s.last_seen_at ? `vu ${formatRelativeTime(s.last_seen_at)}` : formatRelativeTime(s.created_at)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Historique */}
        {detail.audit?.length > 0 && (
          <div className="border border-gray-100 rounded-lg">
            <div className="px-3 py-2 text-sm font-medium text-gray-800 border-b border-gray-100">Historique recent</div>
            <div className="divide-y divide-gray-50 max-h-40 overflow-y-auto">
              {detail.audit.map(entry => (
                <div key={entry.id} className="px-3 py-1.5 text-xs text-gray-600 flex justify-between gap-2">
                  <span>
                    {ACTION_LABELS[entry.action] || entry.action}
                    {entry.actor_type === 'admin' && <span className="text-gray-400"> par {entry.actor}</span>}
                  </span>
                  <span className="text-gray-400 whitespace-nowrap">{formatRelativeTime(entry.created_at)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </Modal>
  )
}

function InviteModal({ catalog, busy, onClose, onSubmit }) {
  const defaultPreset = catalog?.presets?.[catalog?.default_preset]
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [permissions, setPermissions] = useState({
    sections: defaultPreset ? [...defaultPreset.sections] : [],
    actions: defaultPreset ? [...defaultPreset.actions] : [],
  })
  const [expiresAt, setExpiresAt] = useState(null)

  return (
    <Modal
      title="Inviter un observateur"
      onClose={onClose}
      wide
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="yellow" loading={busy} disabled={!name || !email}
            onClick={() => onSubmit({
              name, email,
              password: password || undefined,
              permissions,
              expires_at: expiresAt,
            })}>
            ➕ Creer l'acces
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-gray-500">
          Cree un compte observateur deja approuve, sans passer par une demande.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Nom</label>
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} autoFocus
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none" />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Email</label>
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
              className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none" />
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">
            Mot de passe <span className="text-gray-400">(vide = genere automatiquement)</span>
          </label>
          <input type="text" value={password} onChange={(e) => setPassword(e.target.value)} minLength={8}
            placeholder="Genere automatiquement si vide"
            className="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-dhl-yellow focus:border-dhl-yellow outline-none" />
        </div>
        <PermissionEditor catalog={catalog} value={permissions} onChange={setPermissions} />
        <ExpiryField value={expiresAt} onChange={setExpiresAt} />
      </div>
    </Modal>
  )
}

function BulkPermissionsModal({ count, catalog, busy, onClose, onSubmit }) {
  const [permissions, setPermissions] = useState({ sections: [], actions: [] })
  const [mode, setMode] = useState('replace')

  const modes = [
    { key: 'replace', label: 'Remplacer', description: 'Les permissions cochees remplacent tout' },
    { key: 'merge', label: 'Ajouter', description: 'Les permissions cochees s\'ajoutent aux existantes' },
    { key: 'remove', label: 'Retirer', description: 'Les permissions cochees sont retirees des existantes' },
  ]

  return (
    <Modal
      title={`Permissions — ${count} observateur${count > 1 ? 's' : ''}`}
      onClose={onClose}
      wide
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="primary" loading={busy} onClick={() => onSubmit(permissions, mode)}>Appliquer</Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="flex gap-1.5">
          {modes.map(m => (
            <button
              key={m.key}
              type="button"
              onClick={() => setMode(m.key)}
              title={m.description}
              className={cn(
                'flex-1 px-3 py-2 rounded-lg text-sm font-medium border transition-colors',
                mode === m.key
                  ? 'bg-gray-900 text-white border-gray-900'
                  : 'bg-white text-gray-600 border-gray-200 hover:border-gray-300'
              )}
            >
              {m.label}
            </button>
          ))}
        </div>
        <p className="text-xs text-gray-500">{modes.find(m => m.key === mode)?.description}.</p>
        <PermissionEditor catalog={catalog} value={permissions} onChange={setPermissions} />
      </div>
    </Modal>
  )
}

function BulkExpiryModal({ count, busy, onClose, onSubmit }) {
  const [expiresAt, setExpiresAt] = useState(null)
  return (
    <Modal
      title={`Expiration — ${count} observateur${count > 1 ? 's' : ''}`}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Annuler</Button>
          <Button variant="primary" loading={busy} onClick={() => onSubmit(expiresAt)}>Appliquer</Button>
        </>
      }
    >
      <ExpiryField value={expiresAt} onChange={setExpiresAt} />
      <p className="text-xs text-gray-400 mt-3">
        Laisser vide pour retirer toute date d'expiration des comptes selectionnes.
      </p>
    </Modal>
  )
}

export default Admin
