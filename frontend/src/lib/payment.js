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
