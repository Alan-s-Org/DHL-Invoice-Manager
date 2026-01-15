import { useQuery } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { fetchFretInvoice, getFretPdfUrl, getDocumentPdfUrl, getFddqPdfUrl } from '../api'

function InvoiceDetail() {
  const { id } = useParams()

  const { data, isLoading, error } = useQuery({
    queryKey: ['fret-invoice', id],
    queryFn: () => fetchFretInvoice(id),
  })

  const formatCurrency = (amount, currency = 'EUR') => {
    if (amount === null || amount === undefined) return '-'
    return new Intl.NumberFormat('fr-FR', {
      style: 'currency',
      currency,
    }).format(amount)
  }

  const formatDate = (dateStr) => {
    if (!dateStr) return '-'
    return new Date(dateStr).toLocaleDateString('fr-FR')
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-dhl-red"></div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="card p-8 text-center">
        <p className="text-red-600">Erreur: {error.message}</p>
        <Link to="/fret" className="text-dhl-red hover:underline mt-4 inline-block">
          Retour a la liste
        </Link>
      </div>
    )
  }

  const { invoice, documents, awb_entries, matched_fddq, total_fddq_amount } = data

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <Link to="/fret" className="text-sm text-gray-500 hover:text-gray-700">
            &larr; Retour aux factures FRET
          </Link>
          <h2 className="text-xl font-semibold mt-1">{invoice.invoice_number}</h2>
        </div>
        <a
          href={getFretPdfUrl(invoice.id)}
          target="_blank"
          rel="noopener noreferrer"
          className="px-4 py-2 bg-dhl-red text-white rounded-lg text-sm hover:bg-red-700"
        >
          Telecharger PDF
        </a>
      </div>

      {/* Invoice info */}
      <div className="card">
        <div className="card-header">Informations facture</div>
        <div className="card-body">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div>
              <p className="text-sm text-gray-500">Numero</p>
              <p className="font-medium">{invoice.invoice_number}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Sequence DHL</p>
              <p className="font-medium">{invoice.sequence_number || '-'}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Date de facture</p>
              <p className="font-medium">{formatDate(invoice.invoice_date)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Date d'echeance</p>
              <p className="font-medium">{formatDate(invoice.due_date)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Montant</p>
              <p className="font-medium text-lg">{formatCurrency(invoice.amount)}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Statut</p>
              <span className={`badge badge-${invoice.status === 'paid' ? 'paid' : 'unpaid'}`}>
                {invoice.status === 'paid' ? 'Paye' : 'Non paye'}
              </span>
            </div>
            <div>
              <p className="text-sm text-gray-500">FDDQ associees</p>
              <p className="font-medium">{matched_fddq.length}</p>
            </div>
            <div>
              <p className="text-sm text-gray-500">Total FDDQ</p>
              <p className="font-medium">{formatCurrency(total_fddq_amount)}</p>
            </div>
          </div>
        </div>
      </div>

      {/* Documents */}
      {documents.length > 0 && (
        <div className="card">
          <div className="card-header">Documents attaches</div>
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>Document</th>
                  <th>Type</th>
                  <th>AWB extraits</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {documents.map((doc) => (
                  <tr key={doc.id}>
                    <td className="font-medium">{doc.name}</td>
                    <td>
                      <span
                        className={`badge ${
                          doc.type === 'OB'
                            ? 'bg-blue-100 text-blue-700'
                            : doc.type === 'IB'
                            ? 'bg-purple-100 text-purple-700'
                            : 'bg-gray-100 text-gray-700'
                        }`}
                      >
                        {doc.type}
                      </span>
                    </td>
                    <td>{doc.awb_count}</td>
                    <td>
                      <a
                        href={getDocumentPdfUrl(doc.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-dhl-red hover:underline text-sm"
                      >
                        Telecharger
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* AWB entries */}
      {awb_entries.length > 0 && (
        <div className="card">
          <div className="card-header">
            AWB extraits ({awb_entries.length})
          </div>
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>AWB</th>
                  <th>Date</th>
                  <th>Origine</th>
                  <th>Destination</th>
                  <th>Poids</th>
                  <th>Total</th>
                  <th>Destinataire</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {awb_entries.map((entry, idx) => (
                  <tr key={idx}>
                    <td>
                      <Link
                        to={`/search?awb=${entry.awb_number}`}
                        className="font-mono text-dhl-red hover:underline"
                      >
                        {entry.awb_number}
                      </Link>
                    </td>
                    <td className="text-gray-600">{formatDate(entry.date)}</td>
                    <td>
                      <span className="font-mono">{entry.origin}</span>
                    </td>
                    <td>
                      <span className="font-mono">{entry.destination}</span>
                    </td>
                    <td>{entry.weight ? `${entry.weight} kg` : '-'}</td>
                    <td>{formatCurrency(entry.total, 'USD')}</td>
                    <td className="text-sm text-gray-600 max-w-xs truncate">
                      {entry.consignee || '-'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Matched FDDQ */}
      <div className="card">
        <div className="card-header">
          Factures FDDQ matchees ({matched_fddq.length})
        </div>
        {matched_fddq.length === 0 ? (
          <div className="card-body text-gray-500 text-center py-8">
            Aucune facture FDDQ matchee
          </div>
        ) : (
          <div className="table-container">
            <table className="table">
              <thead>
                <tr>
                  <th>Numero</th>
                  <th>AWB</th>
                  <th>DDQ</th>
                  <th>Date</th>
                  <th>Montant</th>
                  <th>Statut</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-200">
                {matched_fddq.map((fddq) => (
                  <tr key={fddq.id}>
                    <td className="font-medium">{fddq.invoice_number}</td>
                    <td>
                      <span className="font-mono text-sm">{fddq.awb_number}</span>
                    </td>
                    <td className="text-gray-600 text-sm">{fddq.ddq_reference || '-'}</td>
                    <td className="text-gray-600">{formatDate(fddq.invoice_date)}</td>
                    <td>{formatCurrency(fddq.amount)}</td>
                    <td>
                      <span className={`badge badge-${fddq.status === 'paid' ? 'paid' : 'unpaid'}`}>
                        {fddq.status === 'paid' ? 'Paye' : 'Non paye'}
                      </span>
                    </td>
                    <td>
                      <a
                        href={getFddqPdfUrl(fddq.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-dhl-red hover:underline text-sm"
                      >
                        PDF
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

export default InvoiceDetail
