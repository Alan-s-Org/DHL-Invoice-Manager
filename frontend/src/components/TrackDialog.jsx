import { useEffect, useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { createTrackedShipment, importTrackingReceipt } from '../api'
import { toast } from '../lib/feedback'
import { Btn, CloseBtn, cx } from './ui/mk'

const refresh = (queryClient) => {
  for (const key of ['envois', 'envoi', 'envois-clients', 'home', 'parcels', 'trackedShipments']) {
    queryClient.invalidateQueries({ queryKey: [key] })
  }
}

/** Upload a DHL receipt PDF: the backend reads the AWB and creates the tracking. */
export function useImportReceipt(onDone) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (file) => importTrackingReceipt(file),
    onSuccess: (res) => {
      toast.success(res?.awb_number ? `Reçu importé : AWB ${res.awb_number}` : 'Reçu importé')
      refresh(queryClient)
      onDone?.(res)
    },
    onError: (err) => toast.error(`Import impossible : ${err.message}`),
  })
}

const field = 'h-10 w-full box-border border border-gray-300 rounded-[8px] px-3 text-[14px] text-gray-900 bg-white focus:border-gray-900 focus-visible:ring-1 focus-visible:ring-gray-900 focus-visible:ring-offset-0'
const label = 'flex flex-col gap-1.5 text-[13px] font-medium text-gray-700'

function SensOption({ checked, onChange, children }) {
  return (
    <label
      className={cx(
        'h-11 box-border rounded-[10px] flex items-center gap-2 px-3 text-[14px] cursor-pointer',
        checked ? 'border-2 border-gray-900 font-semibold' : 'border border-gray-300',
      )}
    >
      <input type="radio" name="sens" checked={checked} onChange={onChange} className="accent-gray-900" />
      {children}
    </label>
  )
}

/**
 * "Suivre un colis" (mockup "Colis · suivre un AWB"). A centred dialog on
 * desktop, a bottom sheet on phones. `initial` may be an envoi to prefill.
 */
function TrackDialog({ initial = {}, onClose, onCreated }) {
  const queryClient = useQueryClient()
  const fileRef = useRef(null)
  const awbRef = useRef(null)
  const [awb, setAwb] = useState(initial.awb_number || '')
  const [sens, setSens] = useState(initial.direction === 'outgoing' ? 'outgoing' : 'incoming')
  const [desc, setDesc] = useState(initial.label || initial.name || '')
  const [who, setWho] = useState(initial.counterpart || '')
  const [quote, setQuote] = useState(initial.quote_usd != null ? String(initial.quote_usd) : '')
  const [error, setError] = useState('')

  useEffect(() => {
    awbRef.current?.focus()
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const create = useMutation({
    mutationFn: (data) => createTrackedShipment(data),
    onSuccess: (res) => {
      toast.success(`AWB ${res?.awb_number || ''} suivi`)
      refresh(queryClient)
      onCreated?.(res?.awb_number)
    },
    onError: (err) => setError(err.message),
  })
  const importReceipt = useImportReceipt((res) => onCreated?.(res?.awb_number))

  const submit = (ev) => {
    ev.preventDefault()
    const clean = awb.replace(/[\s-]/g, '')
    if (!/^\d{10}$/.test(clean)) {
      setError('Un numéro AWB DHL compte 10 chiffres.')
      return
    }
    const amount = quote.trim() ? Number(quote.replace(',', '.').replace(/[^\d.]/g, '')) : null
    if (quote.trim() && !Number.isFinite(amount)) {
      setError('Le devis doit être un montant en dollars.')
      return
    }
    setError('')
    create.mutate({
      awb_number: clean,
      shipment_type: sens,
      label: desc.trim() || null,
      counterpart_name: who.trim() || null,
      quote_amount_usd: amount,
    })
  }

  return (
    <div className="fixed inset-0 z-[60] flex items-end md:items-start justify-center bg-[rgba(17,24,39,0.45)] md:px-4 md:pt-[80px] md:pb-8 overflow-y-auto" onClick={onClose}>
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="track-title"
        onSubmit={submit}
        onClick={(e) => e.stopPropagation()}
        className="w-full md:w-[540px] max-h-[92dvh] overflow-y-auto flex flex-col bg-white rounded-t-[20px] md:rounded-[16px] shadow-[0_20px_50px_rgba(17,24,39,0.25)]"
      >
        <div className="md:hidden w-10 h-1 rounded-[2px] bg-gray-300 self-center mt-3" />
        <div className="px-5 md:px-6 pt-4 md:pt-5 pb-1 flex justify-between items-start">
          <h2 id="track-title" className="m-0 text-[20px] font-bold text-gray-900">Suivre un colis</h2>
          <CloseBtn onClick={onClose} />
        </div>

        <div className="px-5 md:px-6 py-4 flex flex-col gap-4">
          <label className={label}>
            Numéro AWB
            <input
              ref={awbRef}
              value={awb}
              onChange={(e) => setAwb(e.target.value)}
              inputMode="numeric"
              autoComplete="off"
              placeholder="10 chiffres"
              className={cx(field, 'text-[16px] tracking-[0.04em]')}
            />
          </label>

          <fieldset className="border-0 m-0 p-0 flex flex-col gap-1.5">
            <legend className="text-[13px] font-medium text-gray-700 p-0 mb-1.5">Sens</legend>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <SensOption checked={sens === 'incoming'} onChange={() => setSens('incoming')}>Réception (vers SBH)</SensOption>
              <SensOption checked={sens === 'outgoing'} onChange={() => setSens('outgoing')}>Envoi (vers un client)</SensOption>
            </div>
          </fieldset>

          <label className={label}>
            Description
            <input value={desc} onChange={(e) => setDesc(e.target.value)} className={field} />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className={label}>
              Fournisseur ou client
              <input value={who} onChange={(e) => setWho(e.target.value)} placeholder="Optionnel" className={field} />
            </label>
            <label className={label}>
              Devis (USD)
              <input value={quote} onChange={(e) => setQuote(e.target.value)} inputMode="decimal" placeholder="Optionnel" className={field} />
            </label>
          </div>

          <div className="border border-dashed border-gray-300 rounded-[10px] p-[14px] flex items-center justify-between gap-3">
            <span className="text-[13px] text-gray-600">
              Tu as le reçu DHL ? Dépose le PDF : l'AWB et les infos sont lus automatiquement.
            </span>
            <Btn onClick={() => fileRef.current?.click()} disabled={importReceipt.isPending}>
              {importReceipt.isPending ? 'Lecture…' : 'Choisir un PDF'}
            </Btn>
            <input
              ref={fileRef}
              type="file"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0]
                e.target.value = ''
                if (file) importReceipt.mutate(file)
              }}
            />
          </div>

          {error && <p role="alert" className="m-0 text-[13px] text-[#B91C1C]">{error}</p>}
        </div>

        <div className="px-5 md:px-6 pt-2 pb-6 md:pb-5 flex flex-col-reverse md:flex-row md:justify-end gap-2">
          <Btn onClick={onClose} className="h-12 md:h-10">Annuler</Btn>
          <Btn type="submit" variant="dark" className="h-12 md:h-10 px-4" disabled={create.isPending}>
            {create.isPending ? 'Ajout…' : 'Suivre ce colis'}
          </Btn>
        </div>
      </form>
    </div>
  )
}

export default TrackDialog
