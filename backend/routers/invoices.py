"""API routes: invoices."""
from datetime import date as date_cls, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_

from ..database import get_db, icontains
from ..models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, FddqDocument, InvoiceMatch, PaymentProof, Shipment, ShipmentCost
)
from ..matcher import InvoiceMatcher
from ..pdf_parser import PdfParser
from ..exchange_rate import get_cached_rate
from pydantic import BaseModel

from ..common import (
    logger,
)

from .home import OPEN_STATUSES

router = APIRouter()


# ============== FRET Invoice Endpoints ==============

@router.get("/api/invoices/fret")
def list_fret_invoices(
    status: Optional[str] = Query(None, description="paid, unpaid, overdue (unpaid and past due) or due_soon (unpaid, due within 7 days)"),
    from_date: Optional[str] = Query(None, alias="from", description="Start date (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, alias="to", description="End date (YYYY-MM-DD)"),
    search: Optional[str] = Query(None, description="Search in invoice number"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """List FRET invoices with optional filters."""
    query = db.query(FretInvoice)

    if status:
        # "unpaid" should also include "overdue"
        if status == "unpaid":
            query = query.filter(FretInvoice.status.in_(["unpaid", "overdue"]))
        else:
            query = query.filter(FretInvoice.status == status)

    if from_date:
        try:
            date = datetime.strptime(from_date, "%Y-%m-%d")
            query = query.filter(FretInvoice.invoice_date >= date)
        except ValueError:
            pass

    if to_date:
        try:
            date = datetime.strptime(to_date, "%Y-%m-%d")
            query = query.filter(FretInvoice.invoice_date <= date)
        except ValueError:
            pass

    if search:
        query = query.filter(icontains(FretInvoice.invoice_number, search))

    total = query.count()
    invoices = query.order_by(FretInvoice.invoice_date.desc()).offset(skip).limit(limit).all()

    result = []
    for inv in invoices:
        # Count matched FDDQ
        matched_count = db.query(InvoiceMatch).filter(
            InvoiceMatch.fret_invoice_id == inv.id
        ).count()

        # Sum matched FDDQ amounts
        matched_fddq = db.query(FddqInvoice).join(
            InvoiceMatch, InvoiceMatch.fddq_invoice_id == FddqInvoice.id
        ).filter(InvoiceMatch.fret_invoice_id == inv.id).all()

        total_fddq_amount = sum(f.amount or 0 for f in matched_fddq)

        # FretInvoice.amount contains EUR (from Antelope PDF total_eur)
        # If amount is NULL or 0 but PDF exists, re-parse it
        amount_eur = float(inv.amount) if inv.amount else None
        if (amount_eur is None or amount_eur == 0) and inv.pdf_path:
            try:
                parsed = PdfParser.parse_antelope_invoice(inv.pdf_path)
                if parsed.get("total_eur"):
                    amount_eur = parsed["total_eur"]
                    # Update the database record
                    inv.amount = amount_eur
                    if parsed.get("exchange_rate") and not inv.exchange_rate:
                        inv.exchange_rate = parsed["exchange_rate"]
                    db.commit()
                    logger.info(f"[FRET-LIST] Auto-parsed FRET {inv.invoice_number}: {amount_eur}€")
            except Exception as e:
                logger.warning(f"[FRET-LIST] Failed to parse {inv.invoice_number}: {e}")

        result.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "sequence_number": inv.sequence_number,
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "amount": amount_eur,
            "currency": inv.currency or "EUR",
            "status": inv.status,
            "is_credit_note": inv.is_credit_note or False,
            "matched_fddq_count": matched_count,
            "total_fddq_amount": float(total_fddq_amount)
        })

    return {
        "invoices": result,
        "total": total,
        "skip": skip,
        "limit": limit
    }


@router.get("/api/invoices/fret/{invoice_id}")
def get_fret_invoice(invoice_id: int, db: Session = Depends(get_db)):
    """Get detailed FRET invoice with matched FDDQ."""
    matcher = InvoiceMatcher(db)
    result = matcher.get_fret_with_matches(invoice_id)

    if not result:
        raise HTTPException(status_code=404, detail="Invoice not found")

    return result


# ============== FDDQ Invoice Endpoints ==============

@router.get("/api/invoices/fddq")
def list_fddq_invoices(
    matched: Optional[str] = Query(None, description="Filter: 'matched', 'orphan', 'standalone', or 'all'"),
    status: Optional[str] = Query(None, description="Filter by payment status"),
    search: Optional[str] = Query(None, description="Search in invoice number or AWB"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """List FDDQ invoices with optional filters."""
    query = db.query(FddqInvoice)

    if status:
        # "unpaid" should also include "overdue"
        if status == "unpaid":
            query = query.filter(FddqInvoice.status.in_(["unpaid", "overdue"]))
        else:
            query = query.filter(FddqInvoice.status == status)

    if search:
        query = query.filter(
            or_(
                icontains(FddqInvoice.invoice_number, search),
                icontains(FddqInvoice.awb_number, search)
            )
        )

    if matched is not None:
        matched_ids = db.query(InvoiceMatch.fddq_invoice_id).distinct()
        if matched == "matched" or matched == "true":
            query = query.filter(FddqInvoice.id.in_(matched_ids))
        elif matched == "orphan":
            # Orphan = not matched AND not standalone
            query = query.filter(
                FddqInvoice.id.notin_(matched_ids),
                (FddqInvoice.standalone == False) | (FddqInvoice.standalone.is_(None))
            )
        elif matched == "standalone":
            # DDQ seule (sans FRET attendu)
            query = query.filter(FddqInvoice.standalone == True)
        elif matched == "false":
            # Legacy: unmatched = orphan + standalone
            query = query.filter(FddqInvoice.id.notin_(matched_ids))

    total = query.count()
    invoices = query.order_by(FddqInvoice.invoice_date.desc()).offset(skip).limit(limit).all()

    result = []
    for inv in invoices:
        # Check if matched
        is_matched = db.query(InvoiceMatch).filter(
            InvoiceMatch.fddq_invoice_id == inv.id
        ).first() is not None

        # Get matched FRET invoice numbers
        matched_fret = []
        if is_matched:
            matches = db.query(InvoiceMatch).filter(
                InvoiceMatch.fddq_invoice_id == inv.id
            ).all()
            for m in matches:
                fret = db.query(FretInvoice).filter(FretInvoice.id == m.fret_invoice_id).first()
                if fret:
                    matched_fret.append(fret.invoice_number)

        # Get payment proofs
        proofs = db.query(PaymentProof).filter(
            PaymentProof.invoice_type == "fddq",
            PaymentProof.invoice_id == inv.id
        ).all()
        payment_proofs = [{
            "id": p.id,
            "filename": p.filename,
            "file_type": p.file_type,
            "uploaded_at": p.uploaded_at.isoformat() if p.uploaded_at else None
        } for p in proofs]

        # Get attached documents (declaration, invoice PDFs)
        docs = db.query(FddqDocument).filter(
            FddqDocument.fddq_invoice_id == inv.id
        ).all()
        documents = [{
            "id": d.id,
            "document_name": d.document_name,
            "document_type": (d.document_type or '').lower(),
            "has_pdf": d.pdf_path is not None
        } for d in docs]

        result.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "awb_number": inv.awb_number,
            "ddq_reference": inv.ddq_reference,
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "amount": float(inv.amount) if inv.amount else None,
            "customs_value": float(inv.customs_value) if inv.customs_value else None,
            "currency": inv.currency,
            "status": inv.status,
            "standalone": inv.standalone or False,
            "shipper_name": inv.shipper_name,
            "shipper_address": inv.shipper_address,
            "payment_link": inv.payment_link,
            "is_matched": is_matched,
            "matched_fret": matched_fret,
            "payment_proofs": payment_proofs,
            "documents": documents,
            # External FRET and route overrides
            "external_fret_amount": float(inv.external_fret_amount) if inv.external_fret_amount else None,
            "external_fret_currency": inv.external_fret_currency or "EUR",
            "origin_override": inv.origin_override,
            "destination_override": inv.destination_override
        })

    return {
        "invoices": result,
        "total": total,
        "skip": skip,
        "limit": limit
    }


@router.get("/api/invoices/fddq/{invoice_id}")
def get_fddq_invoice(invoice_id: int, db: Session = Depends(get_db)):
    """Get detailed FDDQ invoice."""
    inv = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Get matched FRET invoices
    matches = db.query(InvoiceMatch).filter(
        InvoiceMatch.fddq_invoice_id == inv.id
    ).all()

    matched_fret = []
    for m in matches:
        fret = db.query(FretInvoice).filter(FretInvoice.id == m.fret_invoice_id).first()
        if fret:
            matched_fret.append({
                "id": fret.id,
                "invoice_number": fret.invoice_number,
                "amount": float(fret.amount) if fret.amount else None,
                "invoice_date": fret.invoice_date.isoformat() if fret.invoice_date else None
            })

    # Get payment proofs
    proofs = db.query(PaymentProof).filter(
        PaymentProof.invoice_type == "fddq",
        PaymentProof.invoice_id == inv.id
    ).all()
    payment_proofs = [{
        "id": p.id,
        "filename": p.filename,
        "file_type": p.file_type,
        "uploaded_at": p.uploaded_at.isoformat() if p.uploaded_at else None
    } for p in proofs]

    # Get attached documents (declaration, invoice PDFs, AWB)
    docs = db.query(FddqDocument).filter(
        FddqDocument.fddq_invoice_id == inv.id
    ).all()
    documents = [{
        "id": d.id,
        "document_name": d.document_name,
        "document_type": (d.document_type or '').lower(),
        "has_pdf": d.pdf_path is not None
    } for d in docs]

    return {
        "invoice": {
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "awb_number": inv.awb_number,
            "ddq_reference": inv.ddq_reference,
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "amount": float(inv.amount) if inv.amount else None,
            "customs_value": float(inv.customs_value) if inv.customs_value else None,
            "currency": inv.currency,
            "status": inv.status,
            "standalone": inv.standalone or False,
            "is_matched": len(matched_fret) > 0,
            "shipper_name": inv.shipper_name,
            "shipper_address": inv.shipper_address,
            "consignee_name": inv.consignee_name,
            "consignee_address": inv.consignee_address,
            "odoo_id": inv.odoo_id,
            "access_token": inv.access_token,
            "payment_link": inv.payment_link,
            "external_fret_amount": float(inv.external_fret_amount) if inv.external_fret_amount else None,
            "external_fret_currency": inv.external_fret_currency or "EUR",
            "origin_override": inv.origin_override,
            "destination_override": inv.destination_override
        },
        "matched_fret": matched_fret,
        "documents": documents,
        "payment_proofs": payment_proofs
    }


@router.get("/api/invoices/fddq/orphans")
def list_orphan_fddq(db: Session = Depends(get_db)):
    """Get FDDQ invoices without matching FRET invoices (excludes standalone)."""
    matcher = InvoiceMatcher(db)
    return {"invoices": matcher.get_orphan_fddq()}


@router.patch("/api/invoices/fddq/{invoice_id}/standalone")
def toggle_fddq_standalone(invoice_id: int, standalone: bool, db: Session = Depends(get_db)):
    """
    Mark a FDDQ invoice as standalone (DDQ seule, sans FRET attendu).

    This removes the invoice from the orphan list as it's intentionally without FRET.
    Also syncs the is_ddq_only flag on the corresponding shipment.
    """
    inv = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    inv.standalone = standalone

    # Sync with corresponding shipment via AWB number
    shipment_updated = False
    if inv.awb_number:
        shipment = db.query(Shipment).filter(Shipment.awb_number == inv.awb_number).first()
        if shipment:
            shipment.is_ddq_only = standalone
            shipment_updated = True

    db.commit()

    return {
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "standalone": inv.standalone,
        "shipment_synced": shipment_updated,
        "message": "DDQ seule" if standalone else "DDQ normale (FRET attendu)"
    }


class FddqUpdateRequest(BaseModel):
    """Request body for updating FDDQ invoice fields."""
    external_fret_amount: Optional[float] = None
    external_fret_currency: Optional[str] = None
    origin_override: Optional[str] = None
    destination_override: Optional[str] = None


@router.patch("/api/invoices/fddq/{invoice_id}")
def update_fddq_invoice(invoice_id: int, data: FddqUpdateRequest, db: Session = Depends(get_db)):
    """
    Update FDDQ invoice fields (external FRET amount, origin/destination overrides).

    Use this when freight is paid externally and you want to track the total shipping cost
    including both DDQ and external FRET.
    """
    inv = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Update fields if provided (allow setting to None/empty to clear)
    if data.external_fret_amount is not None:
        inv.external_fret_amount = data.external_fret_amount if data.external_fret_amount > 0 else None
    if data.external_fret_currency is not None:
        inv.external_fret_currency = data.external_fret_currency.upper() if data.external_fret_currency else "EUR"
    if data.origin_override is not None:
        inv.origin_override = data.origin_override.upper() if data.origin_override else None
    if data.destination_override is not None:
        inv.destination_override = data.destination_override.upper() if data.destination_override else None

    # Also update the shipment's origin/destination and totals if needed
    if inv.awb_number:
        shipment = db.query(Shipment).filter(Shipment.awb_number == inv.awb_number).first()
        if shipment:
            if data.origin_override:
                shipment.origin = data.origin_override.upper()
            if data.destination_override:
                shipment.destination = data.destination_override.upper()

            # Recalculate shipment totals to include external FRET
            if data.external_fret_amount is not None:
                # Get base FRET (from FRET invoices only)
                fret_costs = db.query(ShipmentCost).filter(
                    ShipmentCost.shipment_id == shipment.id,
                    ShipmentCost.cost_type == "fret"
                ).all()
                active_fret_costs = [c for c in fret_costs
                                    if not (c.invoice_number and c.invoice_number.startswith("RDHL"))
                                    and not c.is_refunded]
                base_fret_eur = sum(float(c.amount_eur or 0) for c in active_fret_costs)

                # External FRET is the new value (or 0 if cleared)
                external_fret = float(inv.external_fret_amount or 0)

                # Update totals: FRET includes external, total includes both
                shipment.total_fret_eur = base_fret_eur + external_fret
                shipment.total_cost_eur = shipment.total_fret_eur + float(shipment.total_fddq_eur or 0)

    db.commit()
    db.refresh(inv)

    return {
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "external_fret_amount": float(inv.external_fret_amount) if inv.external_fret_amount else None,
        "external_fret_currency": inv.external_fret_currency or "EUR",
        "origin_override": inv.origin_override,
        "destination_override": inv.destination_override,
        "message": "Facture FDDQ mise a jour"
    }



@router.get("/api/v2/invoices/all")
async def list_all_invoices(
    type: Optional[str] = Query(None, description="Filter by type: fret, fddq"),
    status: Optional[str] = Query(None, description="paid, unpaid, overdue (unpaid and past due) or due_soon (unpaid, due within 7 days)"),
    search: Optional[str] = Query(None, description="Search invoice number, AWB, client"),
    flag: Optional[str] = Query(None, description="orphan (DDQ with no FRET) or standalone (DDQ seule)"),
    from_date: Optional[str] = Query(None, description="From date (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="To date (YYYY-MM-DD)"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db)
):
    """List all invoices (FRET and FDDQ) combined in chronological order."""
    # Get exchange rate for USD to EUR conversion
    exchange_rate = get_cached_rate() or 0.92

    invoices = []

    # Query FRET invoices
    if not type or type == "fret":
        fret_query = db.query(FretInvoice)

        if search:
            # Search in invoice number, partner name, or AWB numbers (via documents)
            awb_subquery = db.query(FretDocument.fret_invoice_id).join(
                AwbEntry, AwbEntry.fret_document_id == FretDocument.id
            ).filter(icontains(AwbEntry.awb_number, search)).distinct()

            fret_query = fret_query.filter(
                or_(
                    icontains(FretInvoice.invoice_number, search),
                    icontains(FretInvoice.partner_name, search),
                    FretInvoice.id.in_(awb_subquery)
                )
            )
        if from_date:
            fret_query = fret_query.filter(FretInvoice.invoice_date >= from_date)
        if to_date:
            fret_query = fret_query.filter(FretInvoice.invoice_date <= to_date)

        fret_invoices = fret_query.all()

        for inv in fret_invoices:
            # Get AWB numbers from documents
            awb_numbers = []
            for doc in inv.documents:
                for awb in doc.awb_entries:
                    if awb.awb_number and awb.awb_number not in awb_numbers:
                        awb_numbers.append(awb.awb_number)

            # FretInvoice.amount contains EUR (from Antelope PDF total_eur)
            # If amount is NULL or 0 but PDF exists, re-parse it
            amount_eur = float(inv.amount) if inv.amount else None
            if (amount_eur is None or amount_eur == 0) and inv.pdf_path:
                try:
                    parsed = PdfParser.parse_antelope_invoice(inv.pdf_path)
                    if parsed.get("total_eur"):
                        amount_eur = parsed["total_eur"]
                        # Update the database record
                        inv.amount = amount_eur
                        if parsed.get("exchange_rate") and not inv.exchange_rate:
                            inv.exchange_rate = parsed["exchange_rate"]
                        db.commit()
                        logger.info(f"[INVOICES] Auto-parsed FRET {inv.invoice_number}: {amount_eur}€")
                except Exception as e:
                    logger.warning(f"[INVOICES] Failed to parse {inv.invoice_number}: {e}")

            amount_eur = amount_eur or 0
            # amount_usd comes from OB documents, stored in amount_usd field
            amount_usd = float(inv.amount_usd) if inv.amount_usd else None

            invoices.append({
                "id": inv.id,
                "type": "fret",
                "invoice_number": inv.invoice_number,
                "is_credit_note": inv.is_credit_note or False,
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "amount": amount_eur,
                "amount_eur": amount_eur,
                "amount_usd": amount_usd,
                "currency": "EUR",
                "status": inv.status or "unpaid",
                "partner_name": inv.partner_name,
                "awb_number": awb_numbers[0] if awb_numbers else None,
                "awb_numbers": awb_numbers,
                "payment_link": None,
                "odoo_id": inv.odoo_id,
                "sort_date": inv.invoice_date
            })

    # Query FDDQ invoices
    if not type or type == "fddq":
        fddq_query = db.query(FddqInvoice)

        if search:
            fddq_query = fddq_query.filter(
                or_(
                    icontains(FddqInvoice.invoice_number, search),
                    icontains(FddqInvoice.awb_number, search),
                    icontains(FddqInvoice.partner_name, search)
                )
            )
        if from_date:
            fddq_query = fddq_query.filter(FddqInvoice.invoice_date >= from_date)
        if to_date:
            fddq_query = fddq_query.filter(FddqInvoice.invoice_date <= to_date)

        fddq_invoices = fddq_query.all()
        matched_fddq_ids = {i for (i,) in db.query(InvoiceMatch.fddq_invoice_id).distinct()}

        for inv in fddq_invoices:
            invoices.append({
                "id": inv.id,
                "type": "fddq",
                "standalone": bool(inv.standalone),
                "is_orphan": inv.id not in matched_fddq_ids and not inv.standalone
                and inv.external_fret_amount is None,
                "invoice_number": inv.invoice_number,
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "amount": float(inv.amount or 0),
                "amount_eur": float(inv.amount or 0),
                "currency": "EUR",
                "status": inv.status or "unpaid",
                "partner_name": inv.partner_name,
                "awb_number": inv.awb_number,
                "awb_numbers": [inv.awb_number] if inv.awb_number else [],
                "payment_link": inv.payment_link,
                "odoo_id": inv.odoo_id,
                "sort_date": inv.invoice_date
            })

    # Status tabs are counted on the type/search/date selection, before the
    # status filter, so every tab shows how many invoices it holds.
    today = datetime.now().date()
    soon = today + timedelta(days=7)

    def tab_of(inv):
        is_open = inv["status"] in OPEN_STATUSES
        credit = inv.get("is_credit_note") or inv["invoice_number"].startswith("RDHL")
        due = date_cls.fromisoformat(inv["due_date"]) if inv["due_date"] else None
        return {
            "unpaid": is_open,
            "overdue": is_open and not credit and due is not None and due < today,
            "due_soon": is_open and not credit and due is not None and today <= due <= soon,
            "paid": inv["status"] == "paid",
        }

    for inv in invoices:
        inv["_tabs"] = tab_of(inv)

    status_counts = {k: sum(1 for i in invoices if i["_tabs"][k]) for k in ("unpaid", "overdue", "due_soon", "paid")}
    status_counts["all"] = len(invoices)
    flag_counts = {
        "orphan": sum(1 for i in invoices if i.get("is_orphan")),
        "standalone": sum(1 for i in invoices if i.get("standalone")),
    }

    if status:
        invoices = [i for i in invoices if i["_tabs"].get(status, i["status"] == status)]
    if flag in ("orphan", "standalone"):
        key = "is_orphan" if flag == "orphan" else "standalone"
        invoices = [i for i in invoices if i.get(key)]

    # Sort by date descending (most recent first)
    # Invoices without a date go last (comparing "" with a date used to crash)
    invoices.sort(key=lambda x: x["sort_date"] or datetime.min.date(), reverse=True)
    # Tabs of invoices to pay read as a schedule: nearest due date first
    if status in ("unpaid", "overdue", "due_soon"):
        invoices.sort(key=lambda x: (x["due_date"] is None, x["due_date"] or ""))

    # Count by type
    fret_count = sum(1 for i in invoices if i["type"] == "fret")
    fddq_count = sum(1 for i in invoices if i["type"] == "fddq")

    # Totals over the whole selection, not just the page that is returned
    totals = {"total": 0.0, "paid": 0.0, "unpaid": 0.0}
    for inv in invoices:
        amount = float(inv["amount_eur"] or 0)
        totals["total"] += amount
        totals["paid" if inv["status"] == "paid" else "unpaid"] += amount
    totals = {k: round(v, 2) for k, v in totals.items()}

    # Remove internal fields from output
    for inv in invoices:
        del inv["sort_date"]
        del inv["_tabs"]

    total = len(invoices)
    paginated = invoices[skip:skip + limit]

    return {
        "invoices": paginated,
        "total": total,
        "fret_count": fret_count,
        "fddq_count": fddq_count,
        "status_counts": status_counts,
        "flag_counts": flag_counts,
        "totals": totals,
        "skip": skip,
        "limit": limit
    }
