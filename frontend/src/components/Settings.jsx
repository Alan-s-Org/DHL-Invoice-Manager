import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  getAuthStatus,
  getAutoSyncConfig, setAutoSyncConfig,
  getAutoTrackingConfig, setAutoTrackingConfig, getApiUsage, refreshAllTracking,
  startMatchParse, resetSync, subscribeReparseProgress, reparseObAddresses, resyncDdqDocuments,
} from '../api'
import PushNotificationManager from './PushNotificationManager'
import SyncButton from './SyncButton'
import { toast } from '../lib/feedback'
import { Btn, Card, MobileBar, Toggle, cx, useIsDesktop } from './ui/mk'

const SYNC_INTERVALS = [
  [5, '5 min'], [10, '10 min'], [15, '15 min'], [30, '30 min'], [60, 'heure'],
  [120, '2 heures'], [240, '4 heures'], [360, '6 heures'], [720, '12 heures'], [1440, '24 heures'],
]
const TRACKING_INTERVALS = [
  [10, '10 min'], [15, '15 min'], [20, '20 min'], [30, '30 min'], [45, '45 min'],
  [60, 'heure'], [120, '2 heures'], [240, '4 heures'],
]
const every = (label) => (label === 'heure' ? 'Toutes les heures' : `Toutes les ${label}`)

/** "aujourd'hui 10:06", "hier 18:20" or "5 déc. 10:06" */
function when(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const time = d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
  const day = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const diff = Math.round((today - day) / 86400000)
  if (diff === 0) return `aujourd'hui ${time}`
  if (diff === 1) return `hier ${time}`
  if (diff === -1) return `demain ${time}`
  return `${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} ${time}`
}
const nextLabel = (iso) => {
  const w = when(iso)
  return w.startsWith("aujourd'hui ") ? `prochaine à ${w.slice(12)}` : w ? `prochaine ${w}` : ''
}

function Section({ title, children }) {
  return (
    <Card>
      <h2 className="m-0 px-5 pt-4 pb-1 text-[16px] font-semibold">{title}</h2>
      {children}
    </Card>
  )
}

function Row({ label, hint, first, children }) {
  return (
    <div className={cx('flex justify-between items-center gap-4 px-5 py-[14px]', !first && 'border-t border-gray-100')}>
      <div className="flex flex-col gap-0.5 min-w-0">
        <span className="text-[14px] font-semibold">{label}</span>
        {hint && <span className="text-[13px] text-gray-500">{hint}</span>}
      </div>
      <div className="flex gap-2 items-center shrink-0">{children}</div>
    </div>
  )
}

// Phone: section names above grouped cards
function MGroup({ title, children }) {
  return (
    <div className="flex flex-col gap-2">
      {title && <h2 className="m-0 px-1 text-[12px] font-semibold tracking-[0.06em] uppercase text-gray-500">{title}</h2>}
      <Card className="overflow-hidden">{children}</Card>
    </div>
  )
}

function MRow({ label, hint, to, first, children }) {
  const body = (
    <>
      <div className="flex flex-col gap-0.5 min-w-0">
        <span className="text-[14px] font-semibold text-gray-900">{label}</span>
        {hint && <span className="text-[12px] text-gray-500">{hint}</span>}
      </div>
      {to ? (
        <svg className="w-4 h-4 text-gray-400 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
      ) : (
        <div className="flex gap-2 items-center shrink-0">{children}</div>
      )}
    </>
  )
  const cls = cx('flex justify-between items-center gap-3 px-4 py-[14px] min-h-[68px]', !first && 'border-t border-gray-100')
  return to ? <Link to={to} className={cx(cls, 'hover:bg-gray-50')}>{body}</Link> : <div className={cls}>{body}</div>
}

const smallSelect = 'h-9 border border-gray-300 rounded-[8px] px-2.5 text-[13px] bg-white text-gray-900'

function IntervalSelect({ value, options, onChange, label, bare }) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(e) => onChange(parseInt(e.target.value, 10))}
      className={bare ? 'appearance-none bg-transparent border-0 p-0 text-[12px] text-gray-500' : smallSelect}
    >
      {options.map(([v, l]) => <option key={v} value={v}>{every(l)}</option>)}
    </select>
  )
}

function Settings({ onLogout, authEnabled }) {
  const queryClient = useQueryClient()
  const [params] = useSearchParams()
  const panel = params.get('panel')
  const isDesktop = useIsDesktop()
  const [reparse, setReparse] = useState(null)
  const reparseSource = useRef(null)

  useEffect(() => () => reparseSource.current?.close(), [])

  const say = (kind, text) => (kind === 'error' ? toast.error(text) : toast.success(text))

  const { data: auth } = useQuery({ queryKey: ['auth-status'], queryFn: getAuthStatus, staleTime: Infinity })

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
      say('success', 'Association lancée. La progression s’affiche près du bouton Synchroniser.')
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

  // ---- Shared pieces (desktop rows and phone rows)
  const syncInterval = syncConfig?.interval_minutes || 15
  const trackInterval = trackingConfig?.interval_minutes || 20
  const syncHint = [
    syncConfig?.last_sync && `Dernière : ${when(syncConfig.last_sync)}`,
    syncConfig?.enabled && syncConfig?.next_sync && nextLabel(syncConfig.next_sync),
  ].filter(Boolean).join(' · ') || (syncConfig?.enabled ? 'Activée' : 'Désactivée')
  const usageHint = apiUsage
    ? `${apiUsage.today_calls} requêtes sur ${apiUsage.max_daily} aujourd’hui · ${apiUsage.active_shipments} colis actifs`
    : '…'
  const usagePct = apiUsage?.max_daily ? Math.min(100, Math.round((apiUsage.today_calls / apiUsage.max_daily) * 100)) : 0
  const usageBar = (
    <div className="w-[120px] h-2 rounded-[4px] bg-gray-200 overflow-hidden" role="progressbar" aria-valuenow={usagePct} aria-valuemin={0} aria-valuemax={100} aria-label="Quota Ship24 utilisé">
      <div className={cx('h-full', usagePct > 80 ? 'bg-dhl-red' : 'bg-gray-900')} style={{ width: `${usagePct}%` }} />
    </div>
  )
  const advice = apiUsage && apiUsage.optimal_interval_minutes !== trackingConfig?.interval_minutes && (
    <button
      type="button"
      onClick={() => updateTracking({ interval_minutes: apiUsage.optimal_interval_minutes })}
      className="h-9 px-2.5 text-[12px] font-medium text-[#065F46] bg-[#ECFDF5] border border-[#A7F3D0] rounded-[8px]"
      title="Intervalle qui fait tenir les appels dans le quota du jour"
    >
      Conseillé : {apiUsage.optimal_interval_minutes} min
    </button>
  )
  const refreshNow = (
    <Btn
      size="row"
      disabled={refreshAllMutation.isPending || apiUsage?.remaining === 0}
      onClick={() => refreshAllMutation.mutate()}
    >
      {refreshAllMutation.isPending ? 'Actualisation…' : 'Actualiser maintenant'}
    </Btn>
  )

  const launch = (mutation, label = 'Lancer') => (
    <Btn size="row" disabled={mutation.isPending} onClick={() => mutation.mutate()}>
      {mutation.isPending ? 'En cours…' : label}
    </Btn>
  )
  const reparseControl = reparse ? (
    <div className="w-[120px] h-2 rounded-[4px] bg-gray-200 overflow-hidden" role="progressbar" aria-valuenow={reparse.percent || 0} aria-valuemin={0} aria-valuemax={100} aria-label="Relecture des PDF">
      <div className="h-full bg-gray-900 transition-all" style={{ width: `${reparse.percent || 0}%` }} />
    </div>
  ) : (
    <Btn size="row" onClick={startReparse}>Lancer</Btn>
  )
  const maintenance = [
    ['Relire tous les PDF', reparse ? `En cours${reparse.total ? ` : ${reparse.completed} / ${reparse.total} fichiers` : '…'}` : 'Ré-extrait AWB et montants de toutes les factures', reparseControl],
    ['Relire les adresses OB', 'Expéditeur et destinataire des documents OB', launch(addressesMutation)],
    ['Resynchroniser les documents DDQ', 'Retélécharge les pièces jointes depuis Odoo', launch(ddqDocsMutation)],
    ['Associer colis et factures maintenant', 'Relit les PDF non analysés et associe FRET, DDQ et colis', launch(matchParseMutation)],
    ['Débloquer la synchronisation', 'Si une synchro reste affichée en cours alors qu’elle est arrêtée', launch(resetMutation, 'Débloquer')],
  ]

  const user = auth?.user
  const account = user?.display_name || user?.email || 'Compte connecté'
  const logout = (
    <Btn size="row" variant="signout" onClick={onLogout}>Se déconnecter</Btn>
  )

  const pushRow = (Wrapper, extra) => (
    <PushNotificationManager
      renderRow={(p) => (
        <Wrapper label={extra.label} hint={p.hint} first>
          {p.subscribed && !extra.phone && (
            <Btn size="row" onClick={p.test}>{p.testSent ? 'Envoyée' : 'Envoyer un test'}</Btn>
          )}
          <Toggle label="Notifications push" checked={p.subscribed} disabled={p.busy || !p.configured} onChange={p.toggle} />
        </Wrapper>
      )}
    />
  )

  // ---- Phone sub-screens
  const phonePanel = panel === 'maintenance' ? (
    <MGroup>
      {maintenance.map(([label, hint, control], i) => (
        <MRow key={label} label={label} hint={hint} first={i === 0}>{control}</MRow>
      ))}
    </MGroup>
  ) : panel === 'ship24' ? (
    <MGroup>
      <MRow label="Quota du jour" hint={usageHint} first>{usageBar}</MRow>
      <MRow label="Actualiser tous les colis" hint="Interroge DHL / Ship24 maintenant">{refreshNow}</MRow>
      {advice && <MRow label="Intervalle conseillé" hint="Tient dans le quota du jour">{advice}</MRow>}
    </MGroup>
  ) : null

  return (
    <>
      <MobileBar
        title={panel === 'maintenance' ? 'Maintenance' : panel === 'ship24' ? 'Usage API Ship24' : 'Réglages'}
        back={panel ? '/settings' : '/'}
        // This bar replaces the default one on phones: keep a sync controller
        // mounted so jobs started from Maintenance show their progress
        right={isDesktop ? null : <SyncButton compact />}
      />

      {/* Phone */}
      <div className="md:hidden p-4 flex flex-col gap-4">
        {phonePanel || (
          <>
            <MGroup title="Synchronisation">
              <MRow
                label="Synchro automatique"
                hint={<IntervalSelect bare label="Intervalle de synchro" value={syncInterval} options={SYNC_INTERVALS} onChange={(v) => updateSync({ interval_minutes: v })} />}
                first
              >
                <Toggle label="Synchro automatique" checked={!!syncConfig?.enabled} onChange={(v) => updateSync({ enabled: v })} />
              </MRow>
            </MGroup>
            <MGroup title="Colis">
              <MRow
                label="Actualisation automatique"
                hint={<IntervalSelect bare label="Intervalle d'actualisation" value={trackInterval} options={TRACKING_INTERVALS} onChange={(v) => updateTracking({ interval_minutes: v })} />}
                first
              >
                <Toggle label="Actualisation automatique" checked={!!trackingConfig?.enabled} onChange={(v) => updateTracking({ enabled: v })} />
              </MRow>
              <MRow label="Usage API Ship24" hint={apiUsage ? `${apiUsage.today_calls} sur ${apiUsage.max_daily} aujourd’hui` : '…'} to="/settings?panel=ship24" />
            </MGroup>
            <MGroup title="Notifications">
              {pushRow(MRow, { label: 'Push sur cet appareil', phone: true })}
            </MGroup>
            <MGroup title="Maintenance">
              <MRow label="Outils de maintenance" hint="Relire les PDF, adresses, docs DDQ" to="/settings?panel=maintenance" first />
            </MGroup>
            {authEnabled && (
              <button type="button" onClick={onLogout} className="h-11 w-full rounded-[10px] border border-gray-200 bg-white text-[14px] font-medium text-[#B91C1C]">
                Se déconnecter
              </button>
            )}
          </>
        )}
      </div>

      {/* Desktop */}
      <div className="hidden md:flex mx-auto w-full max-w-[808px] px-6 pt-7 pb-12 flex-col gap-5">
        <h1 className="m-0 text-[28px] font-bold tracking-[-0.02em]">Réglages</h1>

        <Section title="Synchronisation Odoo">
          <Row label="Synchro automatique" hint={syncHint} first>
            <IntervalSelect label="Intervalle de synchro" value={syncInterval} options={SYNC_INTERVALS} onChange={(v) => updateSync({ interval_minutes: v })} />
            <Toggle label="Synchro automatique" checked={!!syncConfig?.enabled} onChange={(v) => updateSync({ enabled: v })} />
          </Row>
        </Section>

        <Section title="Suivi des colis">
          <Row
            label="Actualisation automatique"
            hint={[
              trackingConfig?.last_refresh && `Dernière : ${when(trackingConfig.last_refresh)}`,
              trackingConfig?.enabled && trackingConfig?.next_refresh && nextLabel(trackingConfig.next_refresh),
            ].filter(Boolean).join(' · ') || 'Interroge DHL / Ship24 pour les colis en cours'}
            first
          >
            {advice}
            <IntervalSelect label="Intervalle d'actualisation" value={trackInterval} options={TRACKING_INTERVALS} onChange={(v) => updateTracking({ interval_minutes: v })} />
            <Toggle label="Actualisation automatique" checked={!!trackingConfig?.enabled} onChange={(v) => updateTracking({ enabled: v })} />
          </Row>
          <Row label="Usage de l'API Ship24" hint={usageHint}>
            {usageBar}
            {refreshNow}
          </Row>
        </Section>

        <Section title="Notifications">
          {pushRow(Row, { label: 'Notifications push sur cet appareil' })}
        </Section>

        <Section title="Maintenance">
          {maintenance.map(([label, hint, control], i) => (
            <Row key={label} label={label} hint={hint} first={i === 0}>{control}</Row>
          ))}
        </Section>

        {authEnabled && (
          <Section title="Compte">
            <Row label={account} hint="Compte Odoo Antelope" first>{logout}</Row>
          </Section>
        )}
      </div>
    </>
  )
}

export default Settings
