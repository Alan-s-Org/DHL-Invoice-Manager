import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  fetchFddqInvoice, fetchFretInvoice, fetchInvoiceEnvois, getDocumentPdfUrl, getFddqDocumentUrl,
  getFddqPdfUrl, getFretPdfUrl, getPaymentProofUrl, uploadPaymentProof,
} from '../api'
import { formatCurrency, formatDate, isOverdue } from '../lib/utils'
import { toast } from '../lib/feedback'
import { payInvoice } from '../lib/payment'
import PdfViewerModal from './PdfViewerModal'
import NotesSection from './NotesSection'
import { SkeletonList } from './ui'

const INVOICE_STATUS = {
  paid: ['Payée', 'bg-emerald-100 text-emerald-800'],
  overdue: ['En retard', 'bg-red-100 text-red-800'],
  unpaid: ['À payer', 'bg-amber-100 text-amber-900'],
}

const daysBetween = (a, b) => Math.round((b - a) / 86400000)

function statusPill(inv) {
  if (inv.status === 'paid') return ['Payée', INVOICE_STATUS.paid[1]]
  if (inv.due_date && isOverdue(inv.due_date) && !inv.invoice_number?.startsWith('RDHL')) {
    const days = daysBetween(new Date(inv.due_date), new Date())
    return [`En retard de ${days} jour${days > 1 ? 's' : ''}`, INVOICE_STATUS.overdue[1]]
  }
  return [inv.due_date ? `À payer · échéance ${formatDate(inv.due_date)}` : 'À payer', INVOICE_STATUS.unpaid[1]]
}

const Section = ({ title, children, right }) => (
  <section className="px-5 py-4 border-b border-gray-200 flex flex-col gap-2.5">
    <div className="flex justify-between items-baseline gap-3">
      <h3 className="text-[13px] font-semibold text-gray-500">{title}</h3>
      {right}
    </div>
    {children}
  </section>
)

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
  if (error) return <p className="text-sm text-gray-500">Envois indisponibles : {error.message}</p>
  if (!data.envois.length) return <p className="text-sm text-gray-500">Aucun envoi rattaché pour l’instant.</p>
  return data.envois.map((e) => {
    const invoices = e[other].filter((x) => !x.is_credit_note)
    const state = e.match[other]
    return (
      <div key={e.awb_number} className="flex justify-between items-start gap-3 text-sm">
        <Link to={`/colis?awb=${encodeURIComponent(e.awb_number)}`} className="tabular-nums hover:text-dhl-red" title={e.name || undefined}>
          {e.awb_number}
        </Link>
        <span className="flex flex-col items-end gap-0.5 text-right">
          {invoices.map((x) => (x.id ? (
            <Link key={x.invoice_number} to={`/invoices/${otherType}/${x.id}${qs}`} className={`font-medium ${x.status === 'paid' ? 'text-emerald-700' : 'text-amber-800'} hover:text-dhl-red`}>
              {x.invoice_number}{x.status === 'paid' ? '' : ' · à payer'}
            </Link>
          ) : (
            <span key={x.invoice_number} className="font-medium text-gray-700">{x.invoice_number}</span>
          )))}
          {!invoices.length && state === 'waiting' && <span className={e.match.pending ? 'text-amber-800 font-medium' : 'text-gray-500'}>{otherLabel} en attente</span>}
          {!invoices.length && state !== 'waiting' && (
            <span className="text-gray-500">{other === 'fret' && e.ddq_only ? 'DDQ seule' : `pas de ${otherLabel}`}</span>
          )}
        </span>
      </div>
    )
  })
}

/** Factures side panel, as in the mockup: amount, actions, linked envois, documents, proof, notes. */
function InvoicePanel({ type, id, onClose, search }) {
  const queryClient = useQueryClient()
  const proofInput = useRef(null)
  const [pdf, setPdf] = useState(null)
  const [paying, setPaying] = useState(false)
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['invoice-panel', type, id],
    queryFn: () => (type === 'fret' ? fetchFretInvoice(id) : fetchFddqInvoice(id)),
  })

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const upload = useMutation({
    mutationFn: (file) => uploadPaymentProof(type, id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['invoice-panel', type, id] })
      queryClient.invalidateQueries({ queryKey: ['all-invoices'] })
      queryClient.invalidateQueries({ queryKey: ['home'] })
      toast.success('Preuve de paiement ajoutée')
    },
    onError: (e) => toast.error(`Preuve non ajoutée : ${e.message}`),
  })

  const pay = async () => {
    setPaying(true)
    try {
      await payInvoice(type, id)
    } catch (e) {
      toast.error(`Paiement impossible : ${e.message}`)
    } finally {
      setPaying(false)
    }
  }

  const close = (
    <button onClick={onClose} aria-label="Fermer le panneau" className="h-9 w-9 shrink-0 rounded-lg bg-gray-100 hover:bg-gray-200 flex items-center justify-center">✕</button>
  )

  let body
  if (error) {
    body = (
      <div className="p-5 flex flex-col gap-4">
        <div className="flex justify-end">{close}</div>
        <p className="text-sm text-gray-700">Cette facture n’a pas pu être chargée : {error.message}</p>
        <button onClick={() => refetch()} className="self-start h-9 px-3 rounded-lg border border-gray-200 text-sm font-medium hover:bg-gray-50">Réessayer</button>
      </div>
    )
  } else if (isLoading || !data) {
    body = (
      <div className="p-5 flex flex-col gap-3">
        <div className="flex justify-end">{close}</div>
        <SkeletonList items={4} />
      </div>
    )
  } else {
    const inv = data.invoice
    const [pillText, pillClass] = statusPill(inv)
    const isCredit = inv.invoice_number?.startsWith('RDHL')
    const kind = type === 'fret' ? (isCredit ? 'Avoir FRET' : 'FRET') : 'DDQ'
    const docs = (data.documents || []).map((d) => ({
      id: d.id,
      name: d.name || d.document_name,
      url: type === 'fret' ? getDocumentPdfUrl(d.id) : getFddqDocumentUrl(d.id),
    }))
    const proofs = data.payment_proofs || []
    body = (
      <>
        <div className="p-5 border-b border-gray-200 flex flex-col gap-3.5">
          <div className="flex justify-between items-start gap-3">
            <div className="min-w-0 flex flex-col gap-1">
              <span className="text-xs text-gray-500">{kind}{inv.invoice_date ? ` · émise le ${formatDate(inv.invoice_date)}` : ''}</span>
              <h2 className="text-xl font-bold text-gray-900 truncate">{inv.invoice_number}</h2>
            </div>
            {close}
          </div>
          <div className="flex flex-wrap items-baseline gap-3">
            <span className="text-[28px] leading-none font-bold tracking-tight tabular-nums">{formatCurrency(inv.amount)}</span>
            <span className={`text-xs font-semibold rounded-md px-2 py-1 ${pillClass}`}>{pillText}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {inv.status !== 'paid' && inv.odoo_id && !isCredit && (
              <button onClick={pay} disabled={paying} className="h-10 px-4 rounded-[10px] bg-dhl-red text-white text-sm font-semibold hover:bg-red-700 disabled:opacity-60">
                {paying ? 'Ouverture…' : `Payer ${formatCurrency(inv.amount)}`}
              </button>
            )}
            <button
              onClick={() => setPdf({ url: type === 'fret' ? getFretPdfUrl(id) : getFddqPdfUrl(id), title: `${inv.invoice_number}.pdf` })}
              className="h-10 px-3.5 rounded-[10px] border border-gray-200 text-sm font-medium hover:bg-gray-50"
            >
              PDF
            </button>
            <Link to={`/${type}/${id}`} className="h-10 px-3.5 rounded-[10px] border border-gray-200 text-sm font-medium hover:bg-gray-50 inline-flex items-center">
              Tout le détail
            </Link>
          </div>
        </div>

        <Section title={type === 'fret' ? 'AWB et DDQ liées' : 'Envoi et FRET liée'}>
          <LinkedEnvois type={type} id={id} search={search} />
        </Section>

        {docs.length > 0 && (
          <Section title="Documents">
            <div className="flex flex-wrap gap-2">
              {docs.map((d) => (
                <button key={d.id} onClick={() => setPdf({ url: d.url, title: d.name })} className="text-[13px] px-2.5 py-1.5 rounded-lg border border-gray-200 hover:bg-gray-50 max-w-full truncate">
                  {d.name}
                </button>
              ))}
            </div>
          </Section>
        )}

        <section className="px-5 py-4 border-b border-gray-200 flex justify-between items-center gap-3">
          <div className="min-w-0 flex flex-col gap-0.5">
            <h3 className="text-[13px] font-semibold text-gray-500">Preuve de paiement</h3>
            {proofs.length ? proofs.map((p) => (
              <button key={p.id} onClick={() => setPdf({ url: getPaymentProofUrl(p.id), title: p.filename })} className="text-left text-[13px] text-gray-700 hover:text-dhl-red truncate">
                {p.filename}
              </button>
            )) : <span className="text-[13px] text-gray-500">Aucune pour l’instant</span>}
          </div>
          <input ref={proofInput} type="file" accept="application/pdf,image/*" className="hidden" onChange={(e) => e.target.files[0] && upload.mutate(e.target.files[0])} />
          <button onClick={() => proofInput.current?.click()} disabled={upload.isPending} className="h-9 px-3 rounded-[10px] border border-gray-200 text-[13px] font-medium hover:bg-gray-50 shrink-0">
            {upload.isPending ? 'Envoi…' : 'Ajouter'}
          </button>
        </section>

        <div className="p-4 [&_.card]:border-0 [&_.card]:shadow-none">
          <NotesSection invoiceType={type} invoiceId={parseInt(id, 10)} />
        </div>
      </>
    )
  }

  return (
    <>
      <div className="fixed inset-0 z-40 bg-gray-900/20 lg:hidden no-print" onClick={onClose} />
      <aside
        aria-label="Détail de la facture"
        className="fixed z-50 inset-0 overflow-y-auto bg-white no-print
          lg:static lg:z-auto lg:inset-auto lg:w-[400px] lg:shrink-0 lg:self-start lg:sticky lg:top-[84px]
          lg:max-h-[calc(100vh-100px)] lg:rounded-[14px] lg:border lg:border-gray-200"
      >
        {body}
      </aside>
      <PdfViewerModal isOpen={Boolean(pdf)} onClose={() => setPdf(null)} pdfUrl={pdf?.url} title={pdf?.title} />
    </>
  )
}

export default InvoicePanel
