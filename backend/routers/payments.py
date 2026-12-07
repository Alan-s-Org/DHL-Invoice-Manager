"""API routes: payments."""
import os
import asyncio
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_
import uuid
import shutil

from ..database import get_db
from ..models import (
    FretInvoice, FddqInvoice, FddqDocument, PaymentProof
)
from ..auth import (
    is_multi_tenant_mode,
    get_current_user,
)

from ..common import (
    logger,
    PROOFS_STORAGE_PATH,
)

from .sync import compute_invoice_status

router = APIRouter()


async def _resolve_landing_route(request: Request, query: str) -> Optional[str]:
    """Resolve the absolute URL PayZen → Odoo → our app should redirect to.

    Priority:
    1. `landing_route` in the request's JSON body — the browser always knows
       its own origin, so this is the most reliable source.
    2. APP_BASE_URL env var — deterministic, useful when the body is missing
       (e.g. direct API calls, mobile webview without JS).
    3. Request's Origin / Referer header — last-resort browser fallback.
    Returns None when none of the above is available; Odoo then keeps its
    default landing_route ("/my/invoices/").
    """
    try:
        payload = await request.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        explicit = (payload.get("landing_route") or "").strip()
        if explicit:
            return explicit

    env_base = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    if env_base:
        return f"{env_base}/payment-return?{query}"

    origin = request.headers.get('origin') or request.headers.get('referer', '')
    if origin:
        from urllib.parse import urlparse
        parsed = urlparse(origin)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}/payment-return?{query}"

    return None


@router.post("/api/invoices/{invoice_type}/{invoice_id}/payment-url")
async def get_payment_url(
    invoice_type: str,
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Create a payment transaction in Odoo and return the PayZen redirect form.

    Replicates the Odoo portal "Payer" button flow:
    1. Connects to Odoo via XML-RPC to get invoice & provider info
    2. Authenticates to Odoo web session
    3. POSTs to /payment/transaction (same as the browser)
    4. Returns the redirect_form_html for the frontend to auto-submit to PayZen
    """
    from ..odoo_api_client import OdooAPIClient

    logger.info(f"[PAYMENT] Getting payment URL for {invoice_type} invoice {invoice_id}")

    # Validate invoice type
    if invoice_type not in ["fret", "fddq"]:
        logger.warning(f"[PAYMENT] Invalid invoice type: {invoice_type}")
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    # Get invoice from database
    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        logger.warning(f"[PAYMENT] Invoice not found: {invoice_type}/{invoice_id}")
        raise HTTPException(status_code=404, detail="Invoice not found")

    logger.info(f"[PAYMENT] Found invoice: {invoice.invoice_number}, odoo_id={invoice.odoo_id}, status={invoice.status}")

    if not invoice.odoo_id:
        logger.warning(f"[PAYMENT] Invoice has no Odoo ID")
        raise HTTPException(status_code=400, detail="Invoice has no Odoo ID")

    if invoice.status == "paid":
        logger.warning(f"[PAYMENT] Invoice is already paid")
        raise HTTPException(status_code=400, detail="Invoice is already paid")

    # Get Odoo credentials
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
        else:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        odoo_url = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        raise HTTPException(status_code=500, detail="Odoo credentials not configured")

    # Build return URL so PayZen → Odoo redirects back to our app's
    # payment-return page, which polls Odoo for the new status and confirms.
    app_return_url = await _resolve_landing_route(
        request, f"type={invoice_type}&id={invoice_id}"
    )
    if app_return_url:
        logger.info(f"[PAYMENT] Will request landing_route={app_return_url}")
    else:
        logger.warning(f"[PAYMENT] No landing_route in body / APP_BASE_URL / Referer — falling back to Odoo's default")

    # Connect to Odoo and create payment transaction
    try:
        client = OdooAPIClient(
            url=odoo_url,
            username=odoo_username,
            password=odoo_password
        )
        client.authenticate()

        result = client.get_payment_link(invoice.odoo_id, app_return_url=app_return_url)

        if result and result.get('redirect_form_html'):
            logger.info(f"[PAYMENT] Got PayZen redirect form for invoice {invoice.invoice_number}")
            return {
                "redirect_form_html": result['redirect_form_html'],
            }

        if result and result.get('redirect_url'):
            logger.info(f"[PAYMENT] Got redirect URL for invoice {invoice.invoice_number}")
            return {
                "payment_url": result['redirect_url'],
            }

        # Fallback: portal URL. Refresh the access_token from Odoo when our DB
        # doesn't have one — otherwise the user lands on the Odoo login page.
        fallback_url = _build_portal_fallback_url(client, odoo_url, invoice)
        logger.warning(f"[PAYMENT] Could not create payment transaction, falling back to portal URL")
        return {"payment_url": fallback_url}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[PAYMENT] Error creating payment transaction: {e}")
        try:
            fallback_url = _build_portal_fallback_url(client, odoo_url, invoice)
        except Exception:
            fallback_url = f"{odoo_url.rstrip('/')}/my/invoices/{invoice.odoo_id}"
        logger.warning(f"[PAYMENT] Falling back to portal URL: {fallback_url}")
        return {"payment_url": fallback_url}


def _build_portal_fallback_url(client, odoo_url: str, invoice) -> str:
    """Build /my/invoices/<id>?access_token=..., refreshing the token from Odoo
    when our local DB doesn't have one — without it the user is redirected to
    the Odoo login page."""
    access_token = getattr(invoice, 'access_token', None)
    if not access_token and getattr(invoice, 'odoo_id', None):
        try:
            access_token = client.ensure_invoice_access_token(invoice.odoo_id)
        except Exception as e:
            logger.warning(f"[PAYMENT] Could not refresh access_token: {e}")
            access_token = None
    fallback_url = f"{odoo_url.rstrip('/')}/my/invoices/{invoice.odoo_id}"
    if access_token:
        fallback_url += f"?access_token={access_token}"
    return fallback_url


@router.post("/api/invoices/overdue/payment-url")
async def get_overdue_group_payment_url(
    request: Request,
    db: Session = Depends(get_db)
):
    """Create a PayZen group payment for every overdue invoice on the
    logged-in partner's Odoo account.

    Mirrors clicking "Payer" on /my/invoices/overdue: Odoo aggregates the
    partner's overdue residuals into an account.payment.group server-side and
    returns a PayZen redirect form. The frontend auto-submits the form, exactly
    like single-invoice pay.
    """
    from ..odoo_api_client import OdooAPIClient

    logger.info(f"[PAYMENT] Group pay: getting overdue payment URL")

    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
        else:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        odoo_url = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        raise HTTPException(status_code=500, detail="Odoo credentials not configured")

    app_return_url = await _resolve_landing_route(request, "type=overdue")
    if app_return_url:
        logger.info(f"[PAYMENT] Group pay will request landing_route={app_return_url}")
    else:
        logger.warning(f"[PAYMENT] Group pay: no landing_route in body / APP_BASE_URL / Referer")

    try:
        client = OdooAPIClient(
            url=odoo_url,
            username=odoo_username,
            password=odoo_password,
        )
        client.authenticate()

        result = client.get_overdue_payment_link(app_return_url=app_return_url)

        if result and result.get('redirect_form_html'):
            logger.info(f"[PAYMENT] Group pay: got PayZen redirect form for {result.get('payment_reference')}")
            return {
                "redirect_form_html": result['redirect_form_html'],
                "payment_reference": result.get('payment_reference'),
                "amount": result.get('amount'),
            }

        if result and result.get('redirect_url'):
            return {
                "payment_url": result['redirect_url'],
                "payment_reference": result.get('payment_reference'),
            }

        # No PayZen form back — usually means no overdue invoices, or Odoo
        # didn't render the o_payment_form for this partner.
        raise HTTPException(
            status_code=404,
            detail="Aucune facture en retard à payer sur Odoo",
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[PAYMENT] Group pay failed: {e}")
        raise HTTPException(status_code=500, detail=f"Erreur paiement groupé: {e}")


@router.post("/api/invoices/refresh-payment-status")
async def refresh_payment_status(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Check Odoo for updated payment status on all unpaid invoices.
    Returns list of invoices whose status changed.
    """
    from ..odoo_api_client import OdooAPIClient

    # Get all unpaid invoices that have odoo_ids
    unpaid_fret = db.query(FretInvoice).filter(
        FretInvoice.odoo_id.isnot(None),
        FretInvoice.status != 'paid',
    ).all()

    unpaid_fddq = db.query(FddqInvoice).filter(
        FddqInvoice.odoo_id.isnot(None),
        FddqInvoice.status != 'paid',
    ).all()

    logger.info(f"[PAYMENT] Refresh: found {len(unpaid_fret)} unpaid FRET, {len(unpaid_fddq)} unpaid FDDQ")
    for inv in unpaid_fret + unpaid_fddq:
        logger.info(f"[PAYMENT] Refresh: {inv.invoice_number} odoo_id={inv.odoo_id} status={inv.status} odoo_status={inv.odoo_status}")

    all_odoo_ids = [inv.odoo_id for inv in unpaid_fret + unpaid_fddq]
    if not all_odoo_ids:
        logger.info("[PAYMENT] Refresh: no unpaid invoices with odoo_ids to check")
        return {"updated": []}

    # Get Odoo credentials
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
        else:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        odoo_url = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        raise HTTPException(status_code=500, detail="Odoo credentials not configured")

    try:
        client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
        client.authenticate()
        statuses = client.check_payment_status(all_odoo_ids)
    except Exception as e:
        logger.error(f"[PAYMENT] Failed to check payment status from Odoo: {e}")
        raise HTTPException(status_code=502, detail="Could not reach Odoo")

    updated = []

    for inv in unpaid_fret:
        new_status = statuses.get(inv.odoo_id)
        if new_status and new_status != inv.status:
            effective = compute_invoice_status(db, 'fret', inv.id, new_status)
            old = inv.status
            inv.odoo_status = new_status
            inv.status = effective
            updated.append({
                "type": "fret", "id": inv.id,
                "invoice_number": inv.invoice_number,
                "old_status": old, "new_status": effective,
            })

    for inv in unpaid_fddq:
        new_status = statuses.get(inv.odoo_id)
        if new_status and new_status != inv.status:
            effective = compute_invoice_status(db, 'fddq', inv.id, new_status)
            old = inv.status
            inv.odoo_status = new_status
            inv.status = effective
            updated.append({
                "type": "fddq", "id": inv.id,
                "invoice_number": inv.invoice_number,
                "old_status": old, "new_status": effective,
            })

    if updated:
        db.commit()
        logger.info(f"[PAYMENT] Refreshed payment status: {len(updated)} invoice(s) updated")
    else:
        logger.info(f"[PAYMENT] Refreshed payment status: no changes (checked {len(all_odoo_ids)} invoices)")

    return {"updated": updated}


@router.post("/api/invoices/{invoice_type}/{invoice_id}/check-odoo-status")
async def check_invoice_odoo_status(
    invoice_type: str,
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Check and update the payment status of a single invoice directly from Odoo.
    Returns full diagnostic info about what Odoo returns.
    Also backfills odoo_id if missing (by looking up invoice number in Odoo).
    """
    from ..odoo_api_client import OdooAPIClient

    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Get Odoo credentials
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
        else:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        odoo_url = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        raise HTTPException(status_code=500, detail="Odoo credentials not configured")

    try:
        client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
        client.authenticate()
    except Exception as e:
        logger.error(f"[CHECK-STATUS] Odoo auth failed: {e}")
        raise HTTPException(status_code=502, detail="Could not connect to Odoo")

    result = {
        "invoice_number": invoice.invoice_number,
        "db_status": invoice.status,
        "db_odoo_status": invoice.odoo_status,
        "db_odoo_id": invoice.odoo_id,
        "odoo_response": None,
        "mapped_status": None,
        "updated": False,
    }

    # Backfill odoo_id if missing
    if not invoice.odoo_id:
        logger.info(f"[CHECK-STATUS] {invoice.invoice_number}: no odoo_id, looking up by name...")
        try:
            lookup = client.lookup_invoices_by_name([invoice.invoice_number])
            odoo_data = lookup.get(invoice.invoice_number)
            if odoo_data:
                invoice.odoo_id = odoo_data['odoo_id']
                invoice.odoo_status = odoo_data.get('odoo_status')
                db.commit()
                result["db_odoo_id"] = invoice.odoo_id
                logger.info(f"[CHECK-STATUS] {invoice.invoice_number}: backfilled odoo_id={invoice.odoo_id}")
            else:
                logger.warning(f"[CHECK-STATUS] {invoice.invoice_number}: not found in Odoo by name")
                result["error"] = "Invoice not found in Odoo (by name lookup)"
                return result
        except Exception as e:
            logger.error(f"[CHECK-STATUS] Lookup failed: {e}")
            result["error"] = f"Odoo lookup failed: {str(e)}"
            return result

    # Query Odoo for full invoice details
    try:
        invoices = client._execute(
            'account.move', 'search_read',
            [['id', '=', invoice.odoo_id]],
            fields=['id', 'name', 'payment_state', 'state', 'amount_residual',
                    'amount_total', 'amount_untaxed', 'amount_tax'],
        )

        if not invoices:
            logger.warning(f"[CHECK-STATUS] odoo_id={invoice.odoo_id} not found in Odoo")
            result["error"] = f"odoo_id={invoice.odoo_id} not found in Odoo"
            return result

        odoo_inv = invoices[0]
        raw_state = odoo_inv.get('payment_state')
        mapped = client._map_payment_state(raw_state)

        logger.info(f"[CHECK-STATUS] {invoice.invoice_number} (odoo_id={invoice.odoo_id}): "
                     f"payment_state={raw_state!r}, state={odoo_inv.get('state')!r}, "
                     f"amount_residual={odoo_inv.get('amount_residual')}, "
                     f"amount_total={odoo_inv.get('amount_total')} -> mapped={mapped!r}")

        result["odoo_response"] = {
            "payment_state": raw_state,
            "state": odoo_inv.get('state'),
            "amount_residual": odoo_inv.get('amount_residual'),
            "amount_total": odoo_inv.get('amount_total'),
            "amount_untaxed": odoo_inv.get('amount_untaxed'),
            "amount_tax": odoo_inv.get('amount_tax'),
            "name": odoo_inv.get('name'),
        }
        result["mapped_status"] = mapped

        # Also use check_payment_status for full fallback logic
        full_check = client.check_payment_status([invoice.odoo_id])
        full_status = full_check.get(invoice.odoo_id)
        result["full_check_status"] = full_status

        # Use the most authoritative status (full check has fallback logic)
        effective_status = full_status or mapped

        # Update DB if status changed
        old_status = invoice.status
        if effective_status and effective_status != old_status:
            invoice.odoo_status = raw_state
            invoice.status = effective_status
            db.commit()
            result["updated"] = True
            result["new_status"] = effective_status
            logger.info(f"[CHECK-STATUS] Updated {invoice.invoice_number}: {old_status} -> {effective_status}")
        else:
            result["new_status"] = old_status

    except Exception as e:
        logger.error(f"[CHECK-STATUS] Error checking Odoo: {e}")
        result["error"] = str(e)

    return result


@router.post("/api/payment-return")
async def handle_payment_return(
    request: Request,
    invoice_type: str = Query(...),
    invoice_id: int = Query(...),
    db: Session = Depends(get_db)
):
    """
    Handle return from PayZen payment.

    1. Immediately checks Odoo for updated payment status
    2. Fetches the PayZen transaction details
    3. Generates a receipt PDF and saves as payment proof
    4. Returns the updated status
    """
    from ..odoo_api_client import OdooAPIClient

    logger.info(f"[PAYMENT-RETURN] Processing return for {invoice_type}/{invoice_id}")

    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    # Get invoice from database
    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Get Odoo credentials
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
        else:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        odoo_url = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        raise HTTPException(status_code=500, detail="Odoo credentials not configured")

    receipt_saved = False
    new_status = invoice.status or "unpaid"

    # Backfill odoo_id if missing — look up by invoice number in Odoo
    if not invoice.odoo_id:
        logger.info(f"[PAYMENT-RETURN] {invoice.invoice_number}: no odoo_id, attempting lookup by name...")
        try:
            client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
            client.authenticate()
            lookup = client.lookup_invoices_by_name([invoice.invoice_number])
            odoo_data = lookup.get(invoice.invoice_number)
            if odoo_data:
                invoice.odoo_id = odoo_data['odoo_id']
                invoice.odoo_status = odoo_data.get('odoo_status')
                if odoo_data.get('status') == 'paid':
                    invoice.status = 'paid'
                    new_status = 'paid'
                db.commit()
                logger.info(f"[PAYMENT-RETURN] {invoice.invoice_number}: backfilled odoo_id={invoice.odoo_id}, status={odoo_data.get('status')}")
            else:
                logger.warning(f"[PAYMENT-RETURN] {invoice.invoice_number}: not found in Odoo by name")
                return {"status": new_status, "receipt_saved": False}
        except Exception as e:
            logger.error(f"[PAYMENT-RETURN] odoo_id backfill failed: {e}")
            return {"status": new_status, "receipt_saved": False}

    try:
        client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
        client.authenticate()

        # 1. Check payment status — retry up to 8 times with increasing delays
        #    PayZen IPN may not have reached Odoo yet when user is redirected back.
        #    Odoo reconciliation can also be deferred (cron), so we need a longer window.
        odoo_status = None
        delays = [2, 3, 4, 5, 5, 8, 8]  # seconds between retries (~35s total)
        for attempt in range(8):
            statuses = client.check_payment_status([invoice.odoo_id])
            odoo_status = statuses.get(invoice.odoo_id)
            if odoo_status and odoo_status not in ('unpaid',):
                logger.info(f"[PAYMENT-RETURN] Attempt {attempt+1}: got status '{odoo_status}'")
                break
            if attempt < 7:
                delay = delays[attempt] if attempt < len(delays) else 8
                logger.info(f"[PAYMENT-RETURN] Attempt {attempt+1}: status still '{odoo_status}', waiting {delay}s...")
                await asyncio.sleep(delay)

        if odoo_status and odoo_status != invoice.status:
            old_status = invoice.status
            invoice.odoo_status = odoo_status
            invoice.status = odoo_status
            new_status = odoo_status
            db.commit()
            logger.info(f"[PAYMENT-RETURN] Updated {invoice.invoice_number}: {old_status} -> {new_status}")

        # 2. Fetch transaction details and generate receipt
        if new_status in ('paid', 'in_payment'):
            transactions = client.get_payment_transactions(invoice.odoo_id)
            if transactions:
                # Check if we already saved a receipt for this invoice
                existing_proof = db.query(PaymentProof).filter(
                    PaymentProof.invoice_type == invoice_type,
                    PaymentProof.invoice_id == invoice_id,
                    PaymentProof.filename.like('recu_payzen_%'),
                ).first()

                if not existing_proof:
                    tx = transactions[-1]  # Latest transaction
                    tx_ref = tx.get('provider_reference', 'N-A')
                    receipt_path = None

                    # Try 1: Fetch real receipt from Odoo attachments
                    try:
                        attachment = client.get_transaction_attachment(tx['id'])
                        if attachment and attachment.get('datas'):
                            import base64
                            pdf_data = base64.b64decode(attachment['datas'])
                            att_name = attachment.get('name', f'recu_payzen_{tx_ref}.pdf')
                            unique_name = f"recu_payzen_{uuid.uuid4().hex[:8]}.pdf"
                            receipt_path = PROOFS_STORAGE_PATH / unique_name
                            with open(receipt_path, 'wb') as f:
                                f.write(pdf_data)
                            logger.info(f"[PAYMENT-RETURN] Saved Odoo attachment '{att_name}' as receipt")
                    except Exception as e:
                        logger.warning(f"[PAYMENT-RETURN] Could not fetch Odoo attachment: {e}")

                    # Try 2: Generate our own receipt PDF as fallback
                    if not receipt_path:
                        try:
                            receipt_path = _generate_payzen_receipt(
                                invoice=invoice,
                                invoice_type=invoice_type,
                                transaction=tx,
                            )
                        except Exception as e:
                            logger.warning(f"[PAYMENT-RETURN] Failed to generate receipt: {e}")

                    if receipt_path:
                        proof = PaymentProof(
                            invoice_type=invoice_type,
                            invoice_id=invoice_id,
                            filename=f"recu_payzen_{tx_ref}.pdf",
                            file_type="pdf",
                            file_path=str(receipt_path),
                        )
                        db.add(proof)
                        db.commit()
                        receipt_saved = True
                        logger.info(f"[PAYMENT-RETURN] Saved PayZen receipt for {invoice.invoice_number}")
                else:
                    receipt_saved = True  # Already exists
                    logger.info(f"[PAYMENT-RETURN] Receipt already exists for {invoice.invoice_number}")

    except Exception as e:
        logger.error(f"[PAYMENT-RETURN] Error processing return: {e}")

    return {
        "status": new_status,
        "invoice_number": invoice.invoice_number,
        "receipt_saved": receipt_saved,
    }


def _generate_payzen_receipt(invoice, invoice_type: str, transaction: dict) -> Optional[Path]:
    """Generate a PDF receipt from PayZen transaction data."""
    from fpdf import FPDF
    import uuid

    tx_ref = transaction.get('provider_reference', 'N/A')
    odoo_ref = transaction.get('reference', 'N/A')
    amount = transaction.get('amount', 0)
    currency = 'EUR'
    if transaction.get('currency_id'):
        currency_data = transaction['currency_id']
        if isinstance(currency_data, (list, tuple)) and len(currency_data) > 1:
            currency = currency_data[1]  # (id, name) tuple
    tx_date = transaction.get('date', '')
    partner_name = ''
    if transaction.get('partner_name'):
        partner_name = transaction['partner_name']
    elif transaction.get('partner_id'):
        pid = transaction['partner_id']
        if isinstance(pid, (list, tuple)) and len(pid) > 1:
            partner_name = pid[1]

    pdf = FPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)

    # Header
    pdf.set_fill_color(212, 5, 17)  # DHL Red
    pdf.rect(0, 0, 210, 40, 'F')
    pdf.set_font('Helvetica', 'B', 22)
    pdf.set_text_color(255, 255, 255)
    pdf.set_y(10)
    pdf.cell(0, 12, 'Recu de paiement', align='C', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 11)
    pdf.cell(0, 8, 'DHL - SBH', align='C', new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(50)
    pdf.set_text_color(0, 0, 0)

    # Transaction details
    pdf.set_font('Helvetica', 'B', 14)
    pdf.cell(0, 10, 'Details de la transaction', new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(5)

    def add_row(label, value):
        pdf.set_font('Helvetica', '', 11)
        pdf.set_text_color(100, 100, 100)
        pdf.cell(60, 8, label)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font('Helvetica', 'B', 11)
        pdf.cell(0, 8, str(value), new_x="LMARGIN", new_y="NEXT")

    add_row('Reference PayZen:', tx_ref)
    add_row('Reference Odoo:', odoo_ref)
    add_row('Date:', str(tx_date) if tx_date else 'N/A')
    add_row('Statut:', 'Paye')
    pdf.ln(3)

    # Invoice details
    pdf.set_font('Helvetica', 'B', 14)
    pdf.set_text_color(0, 0, 0)
    pdf.cell(0, 10, 'Details de la facture', new_x="LMARGIN", new_y="NEXT")
    pdf.line(10, pdf.get_y(), 200, pdf.get_y())
    pdf.ln(5)

    add_row('Facture:', invoice.invoice_number)
    add_row('Type:', 'FRET' if invoice_type == 'fret' else 'DDQ')
    if partner_name:
        add_row('Client:', partner_name)

    # Amount box
    pdf.ln(10)
    pdf.set_fill_color(240, 253, 244)  # Light green
    pdf.set_draw_color(34, 197, 94)  # Green border
    pdf.rect(10, pdf.get_y(), 190, 25, 'DF')
    pdf.set_y(pdf.get_y() + 3)
    pdf.set_font('Helvetica', '', 12)
    pdf.set_text_color(100, 100, 100)
    pdf.cell(60, 8, '  Montant paye:')
    pdf.set_font('Helvetica', 'B', 18)
    pdf.set_text_color(22, 163, 74)  # Green
    formatted_amount = f"{amount:,.2f} {currency}".replace(',', ' ')
    pdf.cell(0, 10, formatted_amount, new_x="LMARGIN", new_y="NEXT")

    # Footer
    pdf.set_y(-30)
    pdf.set_font('Helvetica', 'I', 8)
    pdf.set_text_color(150, 150, 150)
    pdf.cell(0, 5, f'Document genere automatiquement - {tx_date or ""}', align='C', new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 5, 'Ce document atteste du paiement effectue via PayZen', align='C')

    # Save
    filename = f"recu_payzen_{uuid.uuid4().hex[:8]}.pdf"
    filepath = PROOFS_STORAGE_PATH / filename
    pdf.output(str(filepath))
    return filepath


@router.post("/api/invoices/fddq/{invoice_id}/resync-documents")
async def resync_fddq_documents(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Manually resync documents for a specific FDDQ invoice using Odoo API.

    This fetches attachments from Odoo and downloads any missing documents.
    """
    from ..odoo_api_client import OdooAPIClient

    fddq = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()
    if not fddq:
        raise HTTPException(status_code=404, detail="FDDQ invoice not found")

    if not fddq.odoo_id:
        raise HTTPException(status_code=400, detail="Invoice has no Odoo ID")

    # Get user credentials for multi-tenant mode
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)

    result = {
        "invoice_id": invoice_id,
        "invoice_number": fddq.invoice_number,
        "odoo_id": fddq.odoo_id,
        "documents_found": 0,
        "documents_already_exist": 0,
        "documents_downloaded": 0,
        "details": []
    }

    try:
        client = OdooAPIClient(
            url=odoo_url,
            username=odoo_username,
            password=odoo_password
        )
        client.authenticate()

        # Download all PDF attachments
        attachments = client.download_all_attachments(
            fddq.odoo_id,
            fddq.invoice_number,
            subfolder="fddq"
        )

        result["documents_found"] = len(attachments)

        for doc_name, pdf_path in attachments.items():
            # Check if document already exists in DB
            existing_doc = db.query(FddqDocument).filter(
                FddqDocument.fddq_invoice_id == fddq.id,
                FddqDocument.document_name == doc_name
            ).first()

            if existing_doc and existing_doc.pdf_path and Path(existing_doc.pdf_path).exists():
                result["documents_already_exist"] += 1
                result["details"].append({
                    "name": doc_name,
                    "status": "exists",
                    "path": existing_doc.pdf_path
                })
                continue

            # Detect document type
            doc_type = _detect_fddq_document_type(doc_name)

            # Create or update document record
            if not existing_doc:
                doc = FddqDocument(
                    fddq_invoice_id=fddq.id,
                    document_name=doc_name,
                    document_type=doc_type,
                    pdf_path=pdf_path
                )
                db.add(doc)
            else:
                existing_doc.pdf_path = pdf_path

            result["documents_downloaded"] += 1
            result["details"].append({
                "name": doc_name,
                "status": "downloaded",
                "path": pdf_path
            })

        db.commit()
        return result

    except Exception as e:
        logger.error(f"Error resyncing documents for FDDQ {fddq.invoice_number}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _detect_fddq_document_type(filename: str) -> str:
    """Detect document type from filename."""
    name_lower = filename.lower()
    if 'declaration' in name_lower or 'ddq' in name_lower:
        return 'DECLARATION'
    elif 'awb' in name_lower:
        return 'AWB'
    elif 'invoice' in name_lower or 'facture' in name_lower:
        return 'INVOICE'
    else:
        return 'OTHER'


@router.post("/api/invoices/fddq/resync-all-documents")
async def resync_all_fddq_documents(
    request: Request,
    force: bool = Query(False, description="Force re-download all documents, even if they already exist"),
    db: Session = Depends(get_db)
):
    """
    Resync documents for ALL FDDQ invoices using Odoo API.

    By default, only downloads missing documents (no pdf_path or file doesn't exist).
    Use force=true to re-download ALL documents.
    """
    from ..odoo_api_client import OdooAPIClient

    # Get user credentials for multi-tenant mode
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = user.odoo_url
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
            logger.info(f"[RESYNC-DOCS] Using multi-tenant credentials for user: {odoo_username}")
        else:
            raise HTTPException(status_code=401, detail="No Odoo credentials configured for this user")

    # Find all FDDQ invoices with odoo_id (filter by user in multi-tenant mode)
    query = db.query(FddqInvoice).filter(FddqInvoice.odoo_id.isnot(None))
    if is_multi_tenant_mode() and user:
        query = query.filter(FddqInvoice.user_id == user.id)
    fddq_invoices = query.all()

    result = {
        "total_invoices": len(fddq_invoices),
        "invoices_processed": 0,
        "invoices_with_missing_docs": 0,
        "total_documents_downloaded": 0,
        "force_mode": force,
        "invoice_results": []
    }

    try:
        client = OdooAPIClient(
            url=odoo_url,
            username=odoo_username,
            password=odoo_password
        )
        client.authenticate()

        for fddq in fddq_invoices:
            # Check if needs processing
            if not force:
                total_docs = db.query(FddqDocument).filter(
                    FddqDocument.fddq_invoice_id == fddq.id
                ).count()

                missing_docs = db.query(FddqDocument).filter(
                    FddqDocument.fddq_invoice_id == fddq.id,
                    or_(
                        FddqDocument.pdf_path.is_(None),
                        FddqDocument.pdf_path == ""
                    )
                ).count()

                # Also check for documents where file doesn't exist
                existing_docs = db.query(FddqDocument).filter(
                    FddqDocument.fddq_invoice_id == fddq.id,
                    FddqDocument.pdf_path.isnot(None)
                ).all()

                for doc in existing_docs:
                    if not Path(doc.pdf_path).exists():
                        missing_docs += 1

                needs_processing = total_docs == 0 or missing_docs > 0
                if not needs_processing:
                    continue

            result["invoices_with_missing_docs"] += 1
            invoice_result = {
                "invoice_id": fddq.id,
                "invoice_number": fddq.invoice_number,
                "documents_downloaded": 0,
            }

            try:
                # Download all attachments via API
                attachments = client.download_all_attachments(
                    fddq.odoo_id,
                    fddq.invoice_number,
                    subfolder="fddq"
                )

                for doc_name, pdf_path in attachments.items():
                    # Check if document already exists
                    existing_doc = db.query(FddqDocument).filter(
                        FddqDocument.fddq_invoice_id == fddq.id,
                        FddqDocument.document_name == doc_name
                    ).first()

                    # Skip if exists and not force mode
                    if not force and existing_doc and existing_doc.pdf_path and Path(existing_doc.pdf_path).exists():
                        continue

                    doc_type = _detect_fddq_document_type(doc_name)

                    if not existing_doc:
                        doc = FddqDocument(
                            fddq_invoice_id=fddq.id,
                            document_name=doc_name,
                            document_type=doc_type,
                            pdf_path=pdf_path
                        )
                        db.add(doc)
                    else:
                        existing_doc.pdf_path = pdf_path

                    invoice_result["documents_downloaded"] += 1
                    result["total_documents_downloaded"] += 1

                result["invoices_processed"] += 1
                result["invoice_results"].append(invoice_result)
                db.commit()

            except Exception as e:
                logger.error(f"Error processing FDDQ {fddq.invoice_number}: {e}")
                invoice_result["error"] = str(e)
                result["invoice_results"].append(invoice_result)

        return result

    except Exception as e:
        logger.error(f"Error in resync_all_fddq_documents: {e}")
        raise HTTPException(status_code=500, detail=str(e))



# ============== Payment Proof Endpoints ==============

@router.post("/api/payment-proof/{invoice_type}/{invoice_id}")
async def upload_payment_proof(
    invoice_type: str,
    invoice_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Upload a payment proof (PDF or image) for an invoice."""
    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    # Validate invoice exists
    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Validate file type
    allowed_types = {
        "application/pdf": "pdf",
        "image/jpeg": "image",
        "image/jpg": "image",
        "image/png": "image"
    }

    content_type = file.content_type
    if content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type. Allowed: PDF, JPEG, PNG"
        )

    file_type = allowed_types[content_type]

    # Generate unique filename
    ext = Path(file.filename).suffix or (".pdf" if file_type == "pdf" else ".jpg")
    unique_filename = f"{uuid.uuid4()}{ext}"
    file_path = PROOFS_STORAGE_PATH / unique_filename

    # Save file
    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error saving file: {e}")

    # Create database record
    proof = PaymentProof(
        invoice_type=invoice_type,
        invoice_id=invoice_id,
        filename=file.filename,
        file_type=file_type,
        file_path=str(file_path)
    )
    db.add(proof)

    # Update invoice status to paid (payment proof override)
    invoice.status = "paid"

    db.commit()
    db.refresh(proof)

    return {
        "id": proof.id,
        "filename": proof.filename,
        "file_type": proof.file_type,
        "uploaded_at": proof.uploaded_at.isoformat(),
        "invoice_status": "paid"
    }


@router.get("/api/payment-proof/{proof_id}")
def get_payment_proof(proof_id: int, db: Session = Depends(get_db)):
    """Download/view a payment proof file."""
    proof = db.query(PaymentProof).filter(PaymentProof.id == proof_id).first()

    if not proof:
        raise HTTPException(status_code=404, detail="Proof not found")

    file_path = Path(proof.file_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    if proof.file_type == "pdf":
        media_type = "application/pdf"
    else:
        ext = file_path.suffix.lower()
        media_types = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
        media_type = media_types.get(ext, "application/octet-stream")

    return FileResponse(
        file_path,
        media_type=media_type,
        headers={"Content-Disposition": f"inline; filename=\"{proof.filename}\""}
    )


@router.delete("/api/payment-proof/{proof_id}")
def delete_payment_proof(proof_id: int, db: Session = Depends(get_db)):
    """Delete a payment proof."""
    proof = db.query(PaymentProof).filter(PaymentProof.id == proof_id).first()

    if not proof:
        raise HTTPException(status_code=404, detail="Proof not found")

    # Save invoice info before deleting proof
    invoice_type = proof.invoice_type
    invoice_id = proof.invoice_id

    # Delete file
    file_path = Path(proof.file_path)
    if file_path.exists():
        try:
            file_path.unlink()
        except Exception as e:
            print(f"Error deleting file: {e}")

    # Delete database record
    db.delete(proof)
    db.commit()

    # Recalculate invoice status
    # Check if there are any remaining proofs
    remaining_proofs = db.query(PaymentProof).filter(
        PaymentProof.invoice_type == invoice_type,
        PaymentProof.invoice_id == invoice_id
    ).count()

    if remaining_proofs == 0:
        # No more proofs, revert to Odoo status
        if invoice_type == "fret":
            invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
        else:
            invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

        if invoice:
            invoice.status = invoice.odoo_status or "unpaid"
            db.commit()

    return {"status": "deleted", "id": proof_id}
