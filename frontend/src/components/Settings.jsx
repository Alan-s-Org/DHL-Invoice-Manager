import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  getAutoSyncConfig, setAutoSyncConfig,
  getAutoTrackingConfig, setAutoTrackingConfig, getApiUsage, refreshAllTracking,
  startMatchParse, resetSync, subscribeReparseProgress, reparseObAddresses, resyncDdqDocuments,
} from '../api'
import PushNotificationManager from './PushNotificationManager'
import { formatDateTime } from '../lib/utils'

const SYNC_INTERVALS = [
  [5, '5 min'], [10, '10 min'], [15, '15 min'], [30, '30 min'], [60, '1 heure'],
  [120, '2 heures'], [240, '4 heures'], [360, '6 heures'], [720, '12 heures'], [1440, '24 heures'],
]
const TRACKING_INTERVALS = [
  [10, '10 min'], [15, '15 min'], [20, '20 min'], [30, '30 min'], [45, '45 min'],
  [60, '1 heure'], [120, '2 heures'], [240, '4 heures'],
]

function Section({ title, description, children }) {
  return (
    <section className="bg-white rounded-2xl border border-gray-200">
      <header className="px-4 md:px-5 pt-4 pb-2">
        <h2 className="text-base font-semibold text-gray-900">{title}</h2>
        {description && <p className="text-sm text-gray-500 mt-0.5">{description}</p>}
      </header>
      <div className="divide-y divide-gray-100">{children}</div>
    </section>
  )
}

function Row({ label, hint, children }) {
  return (
    <div className="px-4 md:px-5 py-3 flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-[13rem] flex-1">
        <div className="text-sm font-medium text-gray-800">{label}</div>
        {hint && <div className="text-xs text-gray-500 mt-0.5">{hint}</div>}
      </div>
      <div className="flex flex-wrap items-center justify-end gap-2 ml-auto">{children}</div>
    </div>
  )
}

function Toggle({ checked, onChange, label }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked ? 'true' : 'false'}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors ${checked ? 'bg-emerald-500' : 'bg-gray-300'}`}
    >
      <span className={`inline-block h-5 w-5 rounded-full bg-white shadow transition-transform ${checked ? 'translate-x-6' : 'translate-x-1'}`} />
    </button>
  )
}

function IntervalSelect({ value, options, onChange, label }) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(e) => onChange(parseInt(e.target.value, 10))}
      className="h-9 border border-gray-200 rounded-lg px-2 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-dhl-red/20"
    >
      {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
    </select>
  )
}

function ActionButton({ onClick, pending, children, pendingLabel = 'En cours…', disabled }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={pending || disabled}
      className="h-9 px-3 rounded-lg border border-gray-200 bg-white text-sm font-medium text-gray-800 hover:bg-gray-50 disabled:opacity-50"
    >
      {pending ? pendingLabel : children}
    </button>
  )
}

function Settings({ onLogout, authEnabled }) {
  const queryClient = useQueryClient()
  const [notice, setNotice] = useState(null)
  const [reparse, setReparse] = useState(null)
  const reparseSource = useRef(null)

  useEffect(() => () => reparseSource.current?.close(), [])

  const say = (kind, text) => setNotice({ kind, text })

  // ---- Synchronisation Odoo
  const { data: syncConfig } = useQuery({ queryKey: ['auto-sync-config'], queryFn: getAutoSyncConfig })
  const syncConfigMutation = useMutation({
    mutationFn: setAutoSyncConfig,
    onSuccess: (data) => queryClient.setQueryData(['auto-sync-config'], data),
    onError: (e) => say('error', `Réglage non enregistré : ${e.message}`),
  })
  const updateSync = (patch) => syncConfigMutation.mutate({
    enabled: syncConfig?.enabled ?? false,
    interval_minutes: syncConfig?.interval_minutes || 15,
    ...patch,
  })

  // ---- Suivi des colis
  const { data: trackingConfig, refetch: refetchTrackingConfig } = useQuery({
    queryKey: ['auto-tracking-config'],
    queryFn: getAutoTrackingConfig,
  })
  const { data: apiUsage, refetch: refetchApiUsage } = useQuery({
    queryKey: ['api-usage'],
    queryFn: getApiUsage,
    refetchInterval: 60 * 1000,
  })
  const trackingConfigMutation = useMutation({
    mutationFn: setAutoTrackingConfig,
    onSuccess: () => refetchTrackingConfig(),
    onError: (e) => say('error', `Réglage non enregistré : ${e.message}`),
  })
  const updateTracking = (patch) => trackingConfigMutation.mutate({
    enabled: trackingConfig?.enabled ?? false,
    interval_minutes: trackingConfig?.interval_minutes || 20,
    ...patch,
  })
  const refreshAllMutation = useMutation({
    mutationFn: () => refreshAllTracking(true),
    onSuccess: () => {
      queryClient.invalidateQueries()
      refetchApiUsage()
      say('success', 'Suivi de tous les colis actualisé.')
    },
    onError: (e) => say('error', `Actualisation impossible : ${e.message}`),
  })

  // ---- Maintenance
  const matchParseMutation = useMutation({
    mutationFn: startMatchParse,
    onSuccess: (data) => {
      if (data?.sync_id) window.dispatchEvent(new CustomEvent('sync-started', { detail: data.sync_id }))
      say('success', 'Analyse et association lancées. La progression s’affiche en haut à droite.')
    },
    onError: (e) => say('error', e.message),
  })
  const addressesMutation = useMutation({
    mutationFn: reparseObAddresses,
    onSuccess: (d) => {
      queryClient.invalidateQueries()
      say('success', `Adresses relues : ${d.updated_awb_entries} AWB et ${d.updated_shipments} expéditions, en ${d.elapsed_seconds} s.`)
    },
    onError: (e) => say('error', e.message),
  })
  const ddqDocsMutation = useMutation({
    mutationFn: () => resyncDdqDocuments(false),
    onSuccess: (d) => {
      queryClient.invalidateQueries()
      say('success', `Documents DDQ : ${d.invoices_with_missing_docs} factures traitées, ${d.total_documents_downloaded} documents téléchargés.`)
    },
    onError: (e) => say('error', e.message),
  })
  const resetMutation = useMutation({
    mutationFn: resetSync,
    onSuccess: () => {
      queryClient.invalidateQueries()
      say('success', 'Synchronisation débloquée. Tu peux en relancer une.')
    },
    onError: (e) => say('error', e.message),
  })

  const startReparse = () => {
    reparseSource.current?.close()
    setReparse({ phase: 'starting', percent: 0 })
    reparseSource.current = subscribeReparseProgress(
      'all',
      (data) => {
        if (data.phase === 'completed') {
          setReparse(null)
          queryClient.invalidateQueries()
          const r = data.results || {}
          say('success', `PDF relus : ${r.fddq?.updated ?? 0} DDQ et ${r.fret?.updated ?? 0} FRET mises à jour.`)
        } else if (data.phase === 'error') {
          setReparse(null)
          say('error', data.error || 'La relecture des PDF a échoué.')
        } else if (data.completed !== undefined) {
          setReparse((p) => ({ ...p, percent: data.percent, completed: data.completed, total: data.total }))
        } else if (data.phase) {
          setReparse((p) => ({ ...p, phase: data.phase }))
        }
      },
      () => {
        setReparse(null)
        say('error', 'Connexion perdue pendant la relecture des PDF.')
      },
    )
  }

  const usageColor = !apiUsage ? '' : apiUsage.remaining > 150 ? 'text-emerald-700' : apiUsage.remaining > 50 ? 'text-amber-700' : 'text-red-700'

  return (
    <div className="max-w-3xl mx-auto space-y-5 pb-8">
      <h1 className="text-2xl font-bold text-gray-900">Réglages</h1>

      {notice && (
        <div
          role="status"
          className={`flex items-start justify-between gap-3 rounded-xl px-4 py-3 text-sm ${
            notice.kind === 'error' ? 'bg-red-50 text-red-800 border border-red-200' : 'bg-emerald-50 text-emerald-800 border border-emerald-200'
          }`}
        >
          <span>{notice.text}</span>
          <button onClick={() => setNotice(null)} className="font-medium underline">OK</button>
        </div>
      )}

      <Section title="Synchronisation Odoo" description="Le bouton Synchroniser de l’en-tête lance une synchro à la main.">
        <Row
          label="Synchro automatique"
          hint={[
            syncConfig?.last_sync && `Dernière : ${formatDateTime(syncConfig.last_sync)}`,
            syncConfig?.enabled && syncConfig?.next_sync && `prochaine : ${formatDateTime(syncConfig.next_sync)}`,
          ].filter(Boolean).join(' · ') || undefined}
        >
          <IntervalSelect
            label="Intervalle de synchro"
            value={syncConfig?.interval_minutes || 15}
            options={SYNC_INTERVALS}
            onChange={(v) => updateSync({ interval_minutes: v })}
          />
          <Toggle label="Synchro automatique" checked={!!syncConfig?.enabled} onChange={(v) => updateSync({ enabled: v })} />
        </Row>
      </Section>

      <Section title="Suivi des colis" description="Statuts DHL interrogés via Ship24 pour les colis en cours.">
        <Row
          label="Actualisation automatique"
          hint={[
            trackingConfig?.last_refresh && `Dernière : ${formatDateTime(trackingConfig.last_refresh)}`,
            trackingConfig?.enabled && trackingConfig?.next_refresh && `prochaine : ${formatDateTime(trackingConfig.next_refresh)}`,
          ].filter(Boolean).join(' · ') || undefined}
        >
          {apiUsage && apiUsage.optimal_interval_minutes !== trackingConfig?.interval_minutes && (
            <button
              type="button"
              onClick={() => updateTracking({ interval_minutes: apiUsage.optimal_interval_minutes })}
              className="h-9 px-2 text-xs font-medium text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg"
              title="Intervalle qui fait tenir les appels API dans le quota du jour"
            >
              Conseillé : {apiUsage.optimal_interval_minutes} min
            </button>
          )}
          <IntervalSelect
            label="Intervalle d'actualisation"
            value={trackingConfig?.interval_minutes || 20}
            options={TRACKING_INTERVALS}
            onChange={(v) => updateTracking({ interval_minutes: v })}
          />
          <Toggle label="Actualisation automatique" checked={!!trackingConfig?.enabled} onChange={(v) => updateTracking({ enabled: v })} />
        </Row>
        {apiUsage && (
          <Row
            label="Quota API Ship24"
            hint={`${apiUsage.active_shipments} colis actif${apiUsage.active_shipments > 1 ? 's' : ''} · ${apiUsage.today_calls} appels aujourd’hui`}
          >
            <span className={`text-sm font-semibold tabular-nums ${usageColor}`}>
              {apiUsage.remaining} / {apiUsage.max_daily} restants
            </span>
            <ActionButton
              pending={refreshAllMutation.isPending}
              pendingLabel="Actualisation…"
              disabled={apiUsage.remaining === 0}
              onClick={() => refreshAllMutation.mutate()}
            >
              Actualiser maintenant
            </ActionButton>
          </Row>
        )}
      </Section>

      <Section title="Notifications" description="Alertes push sur cet appareil : nouvelles factures, changements de statut des colis.">
        <div className="px-4 md:px-5 py-3">
          <PushNotificationManager />
        </div>
      </Section>

      <Section title="Maintenance" description="À utiliser si des montants, des AWB ou des documents semblent faux ou manquants.">
        <Row label="Analyser et associer" hint="Relit les PDF non analysés et associe FRET, DDQ et colis.">
          <ActionButton pending={matchParseMutation.isPending} onClick={() => matchParseMutation.mutate()}>Lancer</ActionButton>
        </Row>
        <Row
          label="Relire tous les PDF"
          hint={reparse
            ? `En cours${reparse.total ? ` : ${reparse.completed} / ${reparse.total} fichiers` : '…'}`
            : 'Ré-extrait AWB et montants de toutes les factures.'}
        >
          {reparse ? (
            <div className="w-32 h-2 bg-gray-100 rounded-full overflow-hidden" role="progressbar" aria-valuenow={reparse.percent || 0} aria-valuemin={0} aria-valuemax={100}>
              <div className="h-full bg-dhl-red transition-all" style={{ width: `${reparse.percent || 0}%` }} />
            </div>
          ) : (
            <ActionButton onClick={startReparse}>Lancer</ActionButton>
          )}
        </Row>
        <Row label="Relire les adresses OB" hint="Expéditeur et destinataire des documents OB.">
          <ActionButton pending={addressesMutation.isPending} onClick={() => addressesMutation.mutate()}>Lancer</ActionButton>
        </Row>
        <Row label="Récupérer les documents DDQ" hint="Retélécharge les pièces jointes manquantes des factures DDQ.">
          <ActionButton pending={ddqDocsMutation.isPending} onClick={() => ddqDocsMutation.mutate()}>Lancer</ActionButton>
        </Row>
        <Row label="Débloquer la synchronisation" hint="Si une synchro reste affichée en cours alors qu’elle est arrêtée.">
          <ActionButton pending={resetMutation.isPending} onClick={() => resetMutation.mutate()}>Débloquer</ActionButton>
        </Row>
      </Section>

      {authEnabled && (
        <Section title="Compte">
          <Row label="Se déconnecter de cet appareil">
            <button
              type="button"
              onClick={onLogout}
              className="h-9 px-3 rounded-lg border border-red-200 bg-white text-sm font-medium text-red-700 hover:bg-red-50"
            >
              Déconnexion
            </button>
          </Row>
        </Section>
      )}
    </div>
  )
}

export default Settings
