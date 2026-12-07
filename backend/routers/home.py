"""API routes: home."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, desc

from ..database import get_db, icontains
from ..models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, InvoiceMatch, Shipment, TrackedShipment
)
from ..matcher import InvoiceMatcher


router = APIRouter()


# ============== Home ("À faire") ==============

OPEN_STATUSES = ("unpaid", "overdue")
CUSTOMS_WORDS = ("custom", "douane", "clearance", "dédouan")


@router.get("/api/home")
def get_home(db: Session = Depends(get_db)):
    """Everything the Accueil screen needs, computed on the server.

    Totals cover every open invoice (not just a first page of 100), credit
    notes (RDHL) excluded. "todo" lists what needs an action: overdue
    invoices, DDQ with no FRET, and parcels held in customs or in exception.
    """
    today = datetime.now().date()
    soon = today + timedelta(days=7)

    open_items = []
    for model, kind in ((FretInvoice, "fret"), (FddqInvoice, "fddq")):
        q = db.query(model).filter(model.status.in_(OPEN_STATUSES))
        if model is FretInvoice:
            q = q.filter(~FretInvoice.invoice_number.like("RDHL%"))
        for inv in q.all():
            open_items.append((kind, inv))

    def total(items):
        return round(sum(float(inv.amount or 0) for _, inv in items), 2)

    overdue = sorted(
        [(k, i) for k, i in open_items if i.due_date and i.due_date < today],
        key=lambda x: x[1].due_date,
    )
    due_soon = sorted(
        [(k, i) for k, i in open_items if i.due_date and today <= i.due_date <= soon],
        key=lambda x: x[1].due_date,
    )

    todo = []
    for kind, inv in overdue:
        todo.append({
            "kind": "overdue",
            "invoice_type": kind,
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "amount": float(inv.amount or 0),
            "due_date": inv.due_date.isoformat(),
            "days_overdue": (today - inv.due_date).days,
            "awb_number": getattr(inv, "awb_number", None),
            "shipment_count": getattr(inv, "shipment_count", None),
        })

    matched = db.query(InvoiceMatch.fddq_invoice_id).distinct()
    orphans = db.query(FddqInvoice).filter(
        FddqInvoice.id.notin_(matched),
        or_(FddqInvoice.standalone.is_(False), FddqInvoice.standalone.is_(None)),
        FddqInvoice.external_fret_amount.is_(None),
    ).order_by(FddqInvoice.invoice_date.desc()).all()
    for inv in orphans:
        todo.append({
            "kind": "orphan",
            "invoice_type": "fddq",
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "awb_number": inv.awb_number,
            "amount": float(inv.amount or 0),
            "status": inv.status,
        })

    from .parcels import _step  # parcels imports this module

    parcels = db.query(TrackedShipment).filter(
        TrackedShipment.is_active.is_(True),
        or_(TrackedShipment.tracking_status.is_(None), TrackedShipment.tracking_status != "delivered"),
    ).order_by(TrackedShipment.estimated_delivery.asc()).all()
    in_transit = []
    for t in parcels:
        detail = (t.tracking_status_detail or "").lower()
        problem = "exception" if t.tracking_status == "exception" else (
            "customs" if any(w in detail for w in CUSTOMS_WORDS) else None
        )
        item = {
            "id": t.id,
            "awb_number": t.awb_number,
            "label": t.label or t.counterpart_name,
            "shipment_type": t.shipment_type,
            "tracking_status": t.tracking_status,
            "detail": t.tracking_status_detail,
            "location": t.tracking_location,
            "estimated_delivery": t.estimated_delivery.isoformat() if t.estimated_delivery else None,
            "step": _step(t),
            "blocked": bool(problem),
        }
        if problem:
            todo.append({"kind": problem, **item})
        # The side card lists every parcel on its way, held ones included
        in_transit.append(item)

    # Delivered client shipments still missing their DHL receipt
    no_receipt = db.query(TrackedShipment).filter(
        TrackedShipment.is_active.is_(True),
        TrackedShipment.shipment_type == "outgoing",
        TrackedShipment.tracking_status == "delivered",
        or_(TrackedShipment.receipt_pdf_path.is_(None), TrackedShipment.receipt_pdf_path == ""),
    ).order_by(TrackedShipment.actual_delivery.desc()).all()
    for t in no_receipt:
        todo.append({
            "kind": "receipt",
            "id": t.id,
            "awb_number": t.awb_number,
            "label": t.label or t.counterpart_name,
            "shipment_type": t.shipment_type,
        })

    return {
        "today": today.isoformat(),
        "to_pay": {"amount": total(open_items), "count": len(open_items)},
        "overdue": {
            "amount": total(overdue),
            "count": len(overdue),
            "oldest_days": (today - overdue[0][1].due_date).days if overdue else 0,
        },
        "due_soon": {
            "amount": total(due_soon),
            "count": len(due_soon),
            "next_due": due_soon[0][1].due_date.isoformat() if due_soon else None,
        },
        "todo": todo,
        "in_transit": in_transit,
    }


# ============== Global search (Ctrl+K) ==============

@router.get("/api/search")
def global_search(
    q: str = Query("", description="Invoice number, AWB, client or label"),
    limit: int = Query(6, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """One box for everything: invoices (FRET and DDQ) and parcels.

    Each group is capped at `limit` and sorted newest first. Reads go through
    the tenant filter like every other endpoint.
    """
    q = (q or "").strip()
    if len(q) < 2:
        return {"query": q, "invoices": [], "parcels": [], "clients": []}

    fret_by_awb = db.query(FretDocument.fret_invoice_id).join(
        AwbEntry, AwbEntry.fret_document_id == FretDocument.id
    ).filter(icontains(AwbEntry.awb_number, q))
    frets = db.query(FretInvoice).filter(or_(
        icontains(FretInvoice.invoice_number, q),
        icontains(FretInvoice.partner_name, q),
        FretInvoice.id.in_(fret_by_awb),
    )).order_by(desc(FretInvoice.invoice_date)).limit(limit).all()
    fddqs = db.query(FddqInvoice).filter(or_(
        icontains(FddqInvoice.invoice_number, q),
        icontains(FddqInvoice.awb_number, q),
        icontains(FddqInvoice.partner_name, q),
    )).order_by(desc(FddqInvoice.invoice_date)).limit(limit).all()

    # FRET found through one of its AWB: say which one
    fret_awb = {}
    if frets:
        rows = db.query(FretDocument.fret_invoice_id, AwbEntry.awb_number).join(
            AwbEntry, AwbEntry.fret_document_id == FretDocument.id
        ).filter(
            FretDocument.fret_invoice_id.in_([f.id for f in frets]),
            icontains(AwbEntry.awb_number, q),
        ).all()
        for fid, awb in rows:
            fret_awb.setdefault(fid, awb)

    invoices = [
        {
            "type": kind,
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "awb_number": getattr(inv, "awb_number", None) or fret_awb.get(inv.id),
            "amount": float(inv.amount or 0),
            "status": inv.status,
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        }
        for kind, rows in (("fret", frets), ("fddq", fddqs))
        for inv in rows
    ]
    invoices.sort(key=lambda i: i["invoice_date"] or "", reverse=True)

    parcels = db.query(TrackedShipment).filter(or_(
        icontains(TrackedShipment.awb_number, q),
        icontains(TrackedShipment.label, q),
        icontains(TrackedShipment.counterpart_name, q),
    )).order_by(desc(TrackedShipment.created_at)).limit(limit).all()

    parcel_results = [
        {
            "id": p.id,
            "source": "tracking",
            "awb_number": p.awb_number,
            "label": p.label or p.counterpart_name,
            "shipment_type": p.shipment_type,
            "tracking_status": p.tracking_status,
            "detail": p.tracking_status_detail,
            "location": p.tracking_location,
        }
        for p in parcels
    ]
    # Parcels read from DHL invoices (Shipment) that have no tracking entry:
    # Expéditions and Envois clients list them, so the search must find them too.
    seen = {p["awb_number"] for p in parcel_results}
    shipments = db.query(Shipment).filter(or_(
        icontains(Shipment.awb_number, q),
        icontains(Shipment.custom_name, q),
        icontains(Shipment.shipper_name, q),
        icontains(Shipment.consignee_name, q),
    )).order_by(desc(Shipment.shipment_date)).limit(limit).all()
    for s in shipments:
        if s.awb_number in seen or len(parcel_results) >= limit:
            continue
        seen.add(s.awb_number)
        outgoing = s.direction == "outgoing"
        parcel_results.append({
            "id": s.id,
            "source": "shipment",
            "awb_number": s.awb_number,
            "label": s.custom_name or (s.consignee_name if outgoing else s.shipper_name),
            "shipment_type": "outgoing" if outgoing else "incoming",
            "tracking_status": None,
            "detail": None,
            "location": None,
        })

    # Clients: names on outgoing envois (as in Colis > Par client)
    counts = {}
    for (name,) in db.query(TrackedShipment.counterpart_name).filter(
        TrackedShipment.shipment_type == "outgoing",
        icontains(TrackedShipment.counterpart_name, q),
    ).all():
        if name:
            counts[name.strip()] = counts.get(name.strip(), 0) + 1
    for (name,) in db.query(Shipment.consignee_name).filter(
        Shipment.direction == "outgoing",
        icontains(Shipment.consignee_name, q),
    ).all():
        if name:
            counts[name.strip()] = counts.get(name.strip(), 0) + 1
    clients = [
        {"name": n, "count": c}
        for n, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:limit]
    ]

    return {
        "query": q,
        "invoices": invoices[:limit],
        "parcels": parcel_results,
        "clients": clients,
    }


# ============== Stats Endpoint ==============

@router.get("/api/stats")
def get_stats(db: Session = Depends(get_db)):
    """Get dashboard statistics."""
    matcher = InvoiceMatcher(db)
    return matcher.get_matching_stats()
