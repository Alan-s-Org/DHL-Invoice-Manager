import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  checkInvoiceOdooStatus, createInvoiceNote, deleteInvoiceNote, fetchFddqInvoice, fetchFretInvoice,
  fetchInvoiceEnvois, fetchInvoiceNotes, getDocumentPdfUrl, getFddqDocumentUrl, getFddqPdfUrl,
  getFretPdfUrl, getPaymentProofUrl, toggleFddqStandalone, updateFddqInvoice, uploadPaymentProof,
} from '../api'
import { formatCurrency, isOverdue } from '../lib/utils'
import { confirmAction, toast } from '../lib/feedback'
import { payInvoice } from '../lib/payment'
import PdfViewerModal from './PdfViewerModal'
import { SkeletonList } from './ui'
import { Btn, CloseBtn, Tag, KindTag, cx, dayMonth, useIsDesktop } from './ui/mk'

// Side panel of Factures (mockups "Factures", "Factures · DDQ orpheline")
// and, on phones, the full-screen invoice page ("Mobile · Détail facture").

// Whole days between a due date and today (local calendar days)
const daysLate = (iso) => {
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.round((today - new Date(`${iso}T00:00:00`)) / 86400000)
}

function statusTag(inv) {
  if (inv.status === 'paid') return ['Payée', 'green']
  if (inv.due_date && isOverdue(inv.due_date) && !inv.invoice_number?.startsWith('RDHL')) {
    const days = daysLate(inv.due_date)
    return [`En retard de ${days} jour${days > 1 ? 's' : ''}`, 'red']
  }
  return [inv.due_date ? `À payer · ${dayMonth(inv.due_date)}` : 'À payer', 'amber']
}

const H3 = ({ children }) => <h3 className="m-0 text-[13px] font-semibold text-gray-500">{children}</h3>

function Section({ title, className, children }) {
  return (
    <section className={cx('px-5 py-4 border-b border-gray-200 last:border-b-0 flex flex-col gap-2.5', className)}>
      {title && <H3>{title}</H3>}
      {children}
    </section>
  )
}

/**
 * Linked envois: for a FRET, each AWB with its DDQ (or what is awaited);
 * for a DDQ, its AWB with its FRET. Same data as the Colis screen.
 */
function LinkedEnvois({ type, id, search }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ['invoice-envois', type, id],
    queryFn: () => fetchInvoiceEnvois(type, id),
  })
  const other = type === 'fret' ? 'ddq' : 'fret'
  const otherType = type === 'fret' ? 'fddq' : 'fret'
  const otherLabel = type === 'fret' ? 'DDQ' : 'FRET'
  const qs = search ? `?${search}` : ''

  if (isLoading) return <SkeletonList items={2} />
  if (error) return <p className="m-0 text-[14px] text-gray-500">Envois indisponibles : {error.message}</p>
  if (!data.envois.length) return <p className="m-0 text-[14px] text-gray-500">Aucun envoi rattaché pour l’instant.</p>
  return data.envois.map((e) => {
    const invoices = e[other].filter((x) => !x.is_credit_note)
    const state = e.match[other]
    return (
      <div key={e.awb_number} className="flex justify-between items-start gap-3 text-[14px]">
        <Link to={`/colis?awb=${encodeURIComponent(e.awb_number)}`} className="text-gray-900 tabular-nums hover:text-dhl-red" title={e.name || undefined}>
          {e.awb_number}
        </Link>
        <span className="flex flex-col items-end gap-0.5 text-right">
          {invoices.map((x) => (x.id ? (
            <Link
              key={x.invoice_number}
              to={`/invoices/${otherType}/${x.id}${qs}`}
              className={cx('font-medium hover:text-dhl-red', x.status === 'paid' ? 'text-[#047857]' : 'text-[#92400E]')}
            >
              <KindTag type={otherType} className="mr-1.5 align-[1px]" />{x.invoice_number}{x.status === 'paid' ? '' : ' · à payer'}
            </Link>
          ) : (
            <span key={x.invoice_number} className="font-medium text-gray-700"><KindTag type={otherType} className="mr-1.5 align-[1px]" />{x.invoice_number}</span>
          )))}
          {!invoices.length && state === 'waiting' && (
            <span className={e.match.pending ? 'text-[#92400E] font-medium' : 'text-gray-500'}>{otherLabel} en attente</span>
          )}
          {!invoices.length && state !== 'waiting' && (
            <span className="text-gray-500">{other === 'fret' && e.ddq_only ? 'DDQ seule' : `pas de ${otherLabel}`}</span>
          )}
        </span>
      </div>
    )
  })
}

/** DDQ with no FRET: mark it "DDQ seule" or record a FRET paid to another forwarder */
function OrphanBox({ inv, id, onChanged }) {
  const [form, setForm] = useState(null)
  const standalone = useMutation({
    mutationFn: (value) => toggleFddqStandalone(id, value),
    onSuccess: onChanged,
    onError: (e) => toast.error(e.message),
  })
  const external = useMutation({
    mutationFn: (data) => updateFddqInvoice(id, data),
    onSuccess: () => {
      setForm(null)
      onChanged()
    },
    onError: (e) => toast.error(e.message),
  })

  if (inv.standalone || inv.external_fret_amount) {
    return (
      <Section title="Sans facture FRET DHL">
        <div className="flex items-center justify-between gap-3">
          <span className="text-[14px]">
            {inv.standalone
              ? 'DDQ seule : pas de FRET attendue pour ce colis'
              : `FRET externe ${formatCurrency(inv.external_fret_amount, inv.external_fret_currency || 'EUR')}${inv.origin_override || inv.destination_override ? ` · ${inv.origin_override || '?'} → ${inv.destination_override || '?'}` : ''}`}
          </span>
          <Btn
            size="sm"
            disabled={standalone.isPending || external.isPending}
            onClick={() => (inv.standalone ? standalone.mutate(false) : external.mutate({ external_fret_amount: 0, origin_override: '', destination_override: '' }))}
          >
            Retirer
          </Btn>
        </div>
      </Section>
    )
  }

  const input = 'h-[38px] w-full rounded-[8px] border border-gray-300 bg-white px-2.5 text-[14px] text-gray-900 focus:border-gray-900 focus:outline-none focus:ring-0'
  return (
    <section className="px-5 py-4 border-b border-gray-200 bg-[#FFFBEB] flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <Tag tone="amber">Orpheline</Tag>
        <span className="text-[14px] font-semibold">Aucune facture FRET pour cet AWB</span>
      </div>
      <p className="m-0 text-[13px] leading-[1.5] text-gray-600">
        Si la FRET arrive plus tard, la prochaine synchro la reliera toute seule. Sinon, choisis une option.
      </p>
      <div className="flex flex-col gap-2">
        <button
          type="button"
          onClick={() => standalone.mutate(true)}
          disabled={standalone.isPending}
          className="flex flex-col items-start gap-0.5 px-[14px] py-2.5 rounded-[10px] border border-gray-200 bg-white text-left hover:bg-gray-50 disabled:opacity-60"
        >
          <span className="text-[14px] font-semibold">Marquer « DDQ seule »</span>
          <span className="text-[12px] text-gray-500">Pas de FRET attendue pour ce colis</span>
        </button>
        {form ? (
          <form
            className="flex flex-col gap-2.5 px-[14px] py-3 rounded-[10px] border border-gray-900 bg-white"
            onSubmit={(e) => {
              e.preventDefault()
              const amount = parseFloat(String(form.amount).replace(',', '.'))
              if (!(amount > 0)) {
                toast.error('Indique le montant de la FRET externe.')
                return
              }
              external.mutate({
                external_fret_amount: amount,
                origin_override: form.origin.trim().toUpperCase(),
                destination_override: form.destination.trim().toUpperCase(),
              })
            }}
          >
            <span className="text-[14px] font-semibold">Indiquer un FRET externe</span>
            <label className="flex flex-col gap-1 text-[12px] font-medium text-gray-600">
              Montant de la FRET (autre transitaire), en euros
              <input autoFocus inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} className={input} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="flex flex-col gap-1 text-[12px] font-medium text-gray-600">
                Origine
                <input maxLength={10} placeholder="MIA" value={form.origin} onChange={(e) => setForm({ ...form, origin: e.target.value })} className={cx(input, 'uppercase')} />
              </label>
              <label className="flex flex-col gap-1 text-[12px] font-medium text-gray-600">
                Destination
                <input maxLength={10} placeholder="SBH" value={form.destination} onChange={(e) => setForm({ ...form, destination: e.target.value })} className={cx(input, 'uppercase')} />
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <Btn onClick={() => setForm(null)}>Annuler</Btn>
              <Btn type="submit" variant="dark" className="px-4" disabled={external.isPending}>
                {external.isPending ? 'Enregistrement…' : 'Enregistrer'}
              </Btn>
            </div>
          </form>
        ) : (
          <button
            type="button"
            onClick={() => setForm({ amount: '', origin: '', destination: '' })}
            className="flex flex-col items-start gap-0.5 px-[14px] py-2.5 rounded-[10px] border border-gray-200 bg-white text-left hover:bg-gray-50"
          >
            <span className="text-[14px] font-semibold">Indiquer un FRET externe</span>
            <span className="text-[12px] text-gray-500">Le fret a été payé à un autre transitaire</span>
          </button>
        )}
      </div>
    </section>
  )
}

function Notes({ type, id }) {
  const queryClient = useQueryClient()
  const [text, setText] = useState('')
  const key = ['notes', type, Number(id)]
  const { data } = useQuery({ queryKey: key, queryFn: () => fetchInvoiceNotes(type, id) })
  const notes = data?.notes || data || []
  const add = useMutation({
    mutationFn: (content) => createInvoiceNote(type, id, content),
    onSuccess: () => {
      setText('')
      queryClient.invalidateQueries({ queryKey: key })
    },
    onError: (e) => toast.error(`Note non ajoutée : ${e.message}`),
  })
  const remove = useMutation({
    mutationFn: deleteInvoiceNote,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: key }),
  })
  return (
    <div className="flex flex-col gap-2.5">
      {Array.isArray(notes) && notes.map((n) => (
        <div key={n.id} className="group relative m-0 text-[14px] leading-[1.45] bg-gray-50 rounded-[8px] px-3 py-2.5 whitespace-pre-wrap">
          {n.content}
          <button
            type="button"
            aria-label="Supprimer la note"
            onClick={async () => { if (await confirmAction('Supprimer cette note ?')) remove.mutate(n.id) }}
            className="absolute top-1.5 right-2 text-[12px] text-gray-400 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-dhl-red"
          >
            Supprimer
          </button>
        </div>
      ))}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (text.trim()) add.mutate(text.trim())
        }}
      >
        <label className="flex flex-col gap-1 text-[12px] text-gray-500">
          Ajouter une note
          <input
            type="text"
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={add.isPending}
            enterKeyHint="send"
            className="h-9 rounded-[8px] border border-gray-200 px-2.5 text-[14px] text-gray-900 focus:border-gray-900 focus:outline-none focus:ring-0"
          />
        </label>
      </form>
    </div>
  )
}

function useInvoice(type, id) {
  return useQuery({
    queryKey: ['invoice-panel', type, id],
    queryFn: () => (type === 'fret' ? fetchFretInvoice(id) : fetchFddqInvoice(id)),
  })
}

/** Factures side panel / phone invoice page */
function InvoicePanel({ type, id, onClose, search }) {
  const queryClient = useQueryClient()
  const proofInput = useRef(null)
  const [pdf, setPdf] = useState(null)
  const [paying, setPaying] = useState(false)
  const [checking, setChecking] = useState(false)
  const [open, setOpen] = useState(null) // phone: which list row is unfolded
  const { data, isLoading, error, refetch } = useInvoice(type, id)
  const isDesktop = useIsDesktop()

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && !pdf && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, pdf])

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ['invoice-panel', type, id] })
    queryClient.invalidateQueries({ queryKey: ['invoice-envois'] })
    queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
    queryClient.invalidateQueries({ queryKey: ['home'] })
    queryClient.invalidateQueries({ queryKey: ['envois'] })
  }

  const upload = useMutation({
    mutationFn: (file) => uploadPaymentProof(type, id, file),
    onSuccess: () => {
      refreshAll()
      toast.success('Preuve de paiement ajoutée')
    },
    onError: (e) => toast.error(`Preuve non ajoutée : ${e.message}`),
  })

  const pay = async () => {
    setPaying(true)
    try {
      await payInvoice(type, id, { invoice_number: data?.invoice?.invoice_number, amount: data?.invoice?.amount })
    } catch (e) {
      toast.error(`Paiement impossible : ${e.message}`)
    } finally {
      setPaying(false)
    }
  }

  const checkOdoo = async () => {
    setChecking(true)
    try {
      const res = await checkInvoiceOdooStatus(type, id)
      if (res.updated || res.new_status === 'paid') {
        refreshAll()
        toast.success('Statut mis à jour depuis Odoo')
      } else {
        toast('Odoo confirme le statut actuel')
      }
    } catch (e) {
      toast.error(`Vérification impossible : ${e.message}`)
    } finally {
      setChecking(false)
    }
  }

  const close = <CloseBtn onClick={onClose} label="Fermer le panneau" />

  let body
  let mobile
  let inv
  if (error) {
    body = (
      <div className="p-5 flex flex-col gap-4">
        <div className="flex justify-end">{close}</div>
        <p className="m-0 text-[14px] text-gray-700">Cette facture n’a pas pu être chargée : {error.message}</p>
        <Btn className="self-start" onClick={() => refetch()}>Réessayer</Btn>
      </div>
    )
    mobile = body
  } else if (isLoading || !data) {
    body = (
      <div className="p-5 flex flex-col gap-3">
        <div className="flex justify-end">{close}</div>
        <SkeletonList items={4} />
      </div>
    )
    mobile = body
  } else {
    inv = data.invoice
    const [tagText, tagTone] = statusTag(inv)
    const isCredit = inv.invoice_number?.startsWith('RDHL')
    const kindParts = [
      isCredit && 'Avoir',
      type === 'fddq' && inv.awb_number && `AWB ${inv.awb_number}`,
      inv.invoice_date && `émise le ${dayMonth(inv.invoice_date)}`,
    ]
    const kind = (extra = []) => (
      <>
        <KindTag type={type} className="mr-1.5 align-[1px]" />
        {[...kindParts, ...extra].filter(Boolean).join(' · ')}
      </>
    )
    const docs = (data.documents || []).map((d) => ({
      id: d.id,
      name: d.name || d.document_name,
      url: type === 'fret' ? getDocumentPdfUrl(d.id) : getFddqDocumentUrl(d.id),
    }))
    const proofs = data.payment_proofs || []
    const canPay = inv.status !== 'paid' && inv.odoo_id && !isCredit
    const orphanCase = type === 'fddq' && !inv.is_matched
    const openPdf = () => setPdf({ url: type === 'fret' ? getFretPdfUrl(id) : getFddqPdfUrl(id), title: `${inv.invoice_number}.pdf` })
    const proofInputEl = (
      <input
        ref={proofInput}
        type="file"
        accept="application/pdf,image/*"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) upload.mutate(f)
        }}
      />
    )
    const proofList = proofs.length ? proofs.map((p) => (
      <button key={p.id} type="button" onClick={() => setPdf({ url: getPaymentProofUrl(p.id), title: p.filename })} className="text-left text-[13px] text-gray-700 hover:text-dhl-red truncate">
        {p.filename}
      </button>
    )) : <span className="text-[13px] text-gray-500">Aucune pour l’instant</span>
    const docButtons = (
      <div className="flex flex-wrap gap-2">
        {docs.map((d) => (
          <button key={d.id} type="button" onClick={() => setPdf({ url: d.url, title: d.name })} className="text-[13px] px-2.5 py-1.5 rounded-[8px] border border-gray-200 bg-white hover:bg-gray-50 max-w-full truncate">
            {d.name}
          </button>
        ))}
      </div>
    )
    const addresses = type === 'fddq' && (inv.shipper_name || inv.consignee_name) && (
      <Section title="Adresses lues sur le PDF">
        <div className="grid grid-cols-2 gap-3 text-[13px] leading-[1.45]">
          {[['Expéditeur', inv.shipper_name, inv.shipper_address], ['Destinataire', inv.consignee_name, inv.consignee_address]].map(([label, name, address]) => (
            <div key={label}>
              <div className="font-semibold">{label}</div>
              <div className="text-gray-600 whitespace-pre-line">{[name, address].filter(Boolean).join('\n') || '—'}</div>
            </div>
          ))}
        </div>
      </Section>
    )
    const customs = type === 'fddq' && inv.customs_value != null && (
      <Section title="Valeur en douane">
        <span className="text-[14px]">{formatCurrency(inv.customs_value, inv.currency || 'EUR')}</span>
      </Section>
    )
    const detailLink = (
      <Link to={`/invoices/${type}/${id}/detail`} className="text-[13px] font-medium text-gray-500 hover:text-dhl-red">
        Tout le détail de la facture
      </Link>
    )

    body = (
      <>
        <div className="p-5 border-b border-gray-200 flex flex-col gap-[14px]">
          <div className="flex justify-between items-start gap-3">
            <div className="min-w-0 flex flex-col gap-1">
              <span className="text-[12px] text-gray-500">
                {kind()}
              </span>
              <h2 className="m-0 text-[20px] font-bold text-gray-900 truncate">{inv.invoice_number}</h2>
            </div>
            {close}
          </div>
          <div className="flex flex-wrap items-baseline gap-3">
            <span className="text-[28px] leading-none font-bold tracking-[-0.02em] tabular-nums">{formatCurrency(inv.amount)}</span>
            <Tag tone={tagTone}>{tagText}</Tag>
          </div>
          <div className="flex flex-wrap gap-2">
            {canPay && (
              <Btn variant="red" className="px-4" onClick={pay} disabled={paying}>
                {paying ? 'Ouverture…' : `Payer ${formatCurrency(inv.amount)}`}
              </Btn>
            )}
            <Btn onClick={openPdf}>PDF</Btn>
            {inv.status !== 'paid' && (
              <Btn onClick={checkOdoo} disabled={checking}>{checking ? 'Vérification…' : 'Vérifier sur Odoo'}</Btn>
            )}
          </div>
        </div>

        {orphanCase && <OrphanBox inv={inv} id={id} onChanged={refreshAll} />}

        {!(orphanCase && !inv.standalone && !inv.external_fret_amount) && (
          <Section title={type === 'fret' ? 'AWB et DDQ liées' : 'Envoi et FRET liée'}>
            <LinkedEnvois type={type} id={id} search={search} />
          </Section>
        )}

        {addresses}
        {customs}

        {docs.length > 0 && <Section title="Documents">{docButtons}</Section>}

        <section className="px-5 py-4 border-b border-gray-200 flex justify-between items-center gap-3">
          <div className="min-w-0 flex flex-col gap-0.5">
            <H3>Preuve de paiement</H3>
            {proofList}
          </div>
          {proofInputEl}
          <Btn size="row" onClick={() => proofInput.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? 'Envoi…' : 'Ajouter'}
          </Btn>
        </section>

        <Section title="Notes">
          <Notes type={type} id={id} />
        </Section>

        <div className="px-5 py-3">{detailLink}</div>
      </>
    )

    // Phone page: same content as cards, the long parts folded in a list
    const Row = ({ name, label, value, children }) => (
      <div className="border-t border-gray-100 first:border-t-0">
        <button
          type="button"
          aria-expanded={open === name}
          onClick={() => setOpen(open === name ? null : name)}
          className="w-full flex justify-between items-center px-4 min-h-[48px] text-[14px] text-gray-900"
        >
          <span>{label}</span>
          <span className="text-gray-500">{value}</span>
        </button>
        {open === name && <div className="px-4 pb-4">{children}</div>}
      </div>
    )
    mobile = (
      <div className="px-4 pt-5 pb-[100px] flex flex-col gap-[14px]">
        <div className="flex flex-col gap-1.5">
          <span className="text-[12px] text-gray-500">
            {kind([inv.due_date && `${inv.status !== 'paid' && isOverdue(inv.due_date) ? 'échue le' : 'échéance'} ${dayMonth(inv.due_date)}`])}
          </span>
          <span className="text-[32px] font-bold tracking-[-0.02em] tabular-nums">{formatCurrency(inv.amount)}</span>
          <Tag tone={tagTone} className="self-start">{tagText}</Tag>
        </div>
        {canPay && (
          <button type="button" onClick={pay} disabled={paying} className="h-[52px] rounded-[12px] bg-dhl-red text-white text-[16px] font-semibold disabled:opacity-60">
            {paying ? 'Ouverture…' : `Payer ${formatCurrency(inv.amount)}`}
          </button>
        )}
        {inv.status !== 'paid' && (
          <button type="button" onClick={checkOdoo} disabled={checking} className="h-11 rounded-[12px] border border-gray-200 bg-white text-[14px] font-medium disabled:opacity-60">
            {checking ? 'Vérification…' : 'Vérifier le statut sur Odoo'}
          </button>
        )}
        {orphanCase && (
          <div className="rounded-[14px] border border-gray-200 overflow-hidden bg-white [&>section]:border-b-0">
            <OrphanBox inv={inv} id={id} onChanged={refreshAll} />
          </div>
        )}
        {!(orphanCase && !inv.standalone && !inv.external_fret_amount) && (
          <section className="bg-white border border-gray-200 rounded-[14px] px-4 py-[14px] flex flex-col gap-2.5">
            <H3>{type === 'fret' ? 'AWB et DDQ liées' : 'Envoi et FRET liée'}</H3>
            <LinkedEnvois type={type} id={id} search={search} />
          </section>
        )}
        <section className="bg-white border border-gray-200 rounded-[14px]">
          {proofInputEl}
          <Row name="docs" label="Documents" value={docs.length}>{docs.length ? docButtons : <span className="text-[13px] text-gray-500">Aucun document</span>}</Row>
          <div className="border-t border-gray-100 flex justify-between items-center px-4 min-h-[48px] text-[14px]">
            <span>Preuve de paiement</span>
            {proofs.length ? (
              <button type="button" onClick={() => setPdf({ url: getPaymentProofUrl(proofs[0].id), title: proofs[0].filename })} className="text-gray-500">Voir</button>
            ) : (
              <button type="button" onClick={() => proofInput.current?.click()} disabled={upload.isPending} className="text-gray-500">
                {upload.isPending ? 'Envoi…' : 'Ajouter'}
              </button>
            )}
          </div>
          <Row name="notes" label="Notes" value={<NotesCount type={type} id={id} />}><Notes type={type} id={id} /></Row>
        </section>
        {(addresses || customs) && (
          <div className="bg-white border border-gray-200 rounded-[14px] overflow-hidden">{addresses}{customs}</div>
        )}
        <div className="text-center">{detailLink}</div>
      </div>
    )
  }

  return (
    <>
      {/* Desktop: panel beside the list */}
      {isDesktop ? (
      <aside
        aria-label="Détail de la facture"
        className="flex flex-col flex-[1_1_380px] min-w-0 max-w-[420px] self-start sticky top-[88px] max-h-[calc(100vh-104px)] overflow-y-auto bg-white border border-gray-200 rounded-[14px] no-print"
      >
        {body}
      </aside>
      ) : (
      /* Phone: full page over the list, with its own top bar */
      <div className="fixed inset-x-0 top-0 bottom-[calc(4rem+env(safe-area-inset-bottom))] z-50 overflow-y-auto bg-gray-50 no-print" role="dialog" aria-modal="true" aria-label="Détail de la facture">
        <div className="sticky top-0 z-10 bg-white border-t-4 border-t-dhl-yellow border-b border-gray-200 safe-top">
          <div className="h-[60px] px-2 flex items-center gap-1">
            <button type="button" onClick={onClose} aria-label="Retour aux factures" className="w-11 h-11 flex items-center justify-center text-gray-900">
              <svg className="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="M15 6l-6 6 6 6" /></svg>
            </button>
            <span className="flex-1 font-semibold text-[15px] truncate">{inv?.invoice_number || 'Facture'}</span>
            {inv && (
              <button
                type="button"
                onClick={() => setPdf({ url: type === 'fret' ? getFretPdfUrl(id) : getFddqPdfUrl(id), title: `${inv.invoice_number}.pdf` })}
                aria-label="Ouvrir le PDF"
                className="h-9 px-3 mr-2 rounded-[10px] border border-gray-200 bg-white text-[13px] font-medium"
              >
                PDF
              </button>
            )}
          </div>
        </div>
        {mobile}
      </div>
      )}

      <PdfViewerModal isOpen={Boolean(pdf)} onClose={() => setPdf(null)} pdfUrl={pdf?.url} title={pdf?.title} />
    </>
  )
}

function NotesCount({ type, id }) {
  const { data } = useQuery({ queryKey: ['notes', type, Number(id)], queryFn: () => fetchInvoiceNotes(type, id) })
  const notes = data?.notes || data
  return Array.isArray(notes) ? notes.length : ''
}

export default InvoicePanel
