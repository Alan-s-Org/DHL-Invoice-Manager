import { Link } from 'react-router-dom'

/**
 * Reusable component for clickable invoice numbers.
 * Automatically detects invoice type and links to the appropriate detail page.
 *
 * @param {string} invoiceNumber - The invoice number to display
 * @param {number|string} invoiceId - The invoice ID for the link (optional if useSearch=true)
 * @param {string} type - Optional: 'fret' or 'fddq'. Auto-detected if not provided.
 * @param {string} className - Optional: additional CSS classes
 * @param {boolean} useSearch - If true, links to search page instead of detail page (useful when ID is not available)
 */
function InvoiceLink({ invoiceNumber, invoiceId, type, className = '', useSearch = false }) {
  if (!invoiceNumber) return null

  // Auto-detect type from invoice number prefix if not provided
  // FRET invoices start with: FDHL, RDHL (avoir/credit note)
  // FDDQ invoices start with: FDDQ
  const detectedType = type || (
    invoiceNumber.startsWith('FDDQ') ? 'fddq' : 'fret'
  )

  let linkPath
  if (useSearch || !invoiceId) {
    // Use search when ID is not available
    linkPath = detectedType === 'fddq'
      ? `/fddq?search=${invoiceNumber}`
      : `/fret?search=${invoiceNumber}`
  } else {
    // Use direct link when ID is available
    linkPath = detectedType === 'fddq'
      ? `/fddq/${invoiceId}`
      : `/fret/${invoiceId}`
  }

  const baseClasses = 'text-dhl-red hover:underline font-medium cursor-pointer'

  return (
    <Link
      to={linkPath}
      className={`${baseClasses} ${className}`}
    >
      {invoiceNumber}
    </Link>
  )
}

export default InvoiceLink
