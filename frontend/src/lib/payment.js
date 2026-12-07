import { getPaymentUrl } from '../api'

/**
 * Send the browser to the PayZen page returned by the payment endpoints.
 * Odoo answers either with an auto-submitting form (PayZen) or a plain URL.
 * Returns false when the answer has neither, so the caller can show an error.
 */
export function goToPayment(result) {
  if (result?.redirect_form_html) {
    const div = document.createElement('div')
    div.innerHTML = result.redirect_form_html
    document.body.appendChild(div)
    const form = div.querySelector('form')
    if (form) {
      form.submit()
      return true
    }
  }
  if (result?.payment_url) {
    window.location.href = result.payment_url
    return true
  }
  return false
}

const KEY = 'payment-items'

/**
 * Remember which invoices are being paid, so the return page can list them.
 * items: [{ invoice_type, id, invoice_number, amount }]
 */
export function rememberPayment(items) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify((items || []).map(({ invoice_type, id, invoice_number, amount }) => ({ invoice_type, id, invoice_number, amount }))))
  } catch { /* private mode: the return page simply shows no list */ }
}

export function recallPayment() {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) || '[]')
  } catch {
    return []
  }
}

/**
 * Pay one invoice: ask the backend for the PayZen page and go there.
 * Throws when Odoo gives no payment page, so callers can tell the user.
 * `info` ({ invoice_number, amount }) is shown on the return page.
 */
export async function payInvoice(invoiceType, invoiceId, info = {}) {
  rememberPayment([{ invoice_type: invoiceType, id: Number(invoiceId), ...info }])
  if (!goToPayment(await getPaymentUrl(invoiceType, invoiceId))) {
    throw new Error('Odoo n’a pas renvoyé de lien de paiement.')
  }
}
