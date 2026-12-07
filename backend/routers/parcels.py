"""API routes: Colis, one list of parcels with their invoices (En cours, Livrés, Par client)."""
from collections import OrderedDict
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, desc, func
from sqlalchemy.orm import Session

from ..database import get_db, icontains
from ..models import TrackedShipment
from .home import CUSTOMS_WORDS

router = APIRouter()

DELIVERED = "delivered"
PER_CLIENT = 10  # parcels listed under each client in Par client


def _blocked(p: TrackedShipment) -> bool:
    if p.tracking_status == "exception":
        return True
    detail = f"{p.tracking_status_detail or ''} {p.tracking_location or ''}".lower()
    return p.tracking_status != DELIVERED and any(w in detail for w in CUSTOMS_WORDS)


def _step(p: TrackedShipment) -> int:
    """Progress on 4 steps: pris en charge, en transit, douane / livraison, livré."""
    status = p.tracking_status or "pending"
    if status == DELIVERED:
        return 4
    if status == "out_for_delivery" or _blocked(p):
        return 3
    if status == "in_transit":
        return 2
    return 1


def _invoice(kind: str, inv) -> Optional[dict]:
    if inv is None:
        return None
    return {"type": kind, "id": inv.id, "invoice_number": inv.invoice_number,
            "status": inv.status, "amount": float(inv.amount or 0)}


def _parcel(p: TrackedShipment) -> dict:
    return {
        "id": p.id,
        "awb_number": p.awb_number,
        "shipment_type": p.shipment_type,
        "label": p.label,
        "counterpart_name": p.counterpart_name,
        "tracking_status": p.tracking_status,
        "tracking_status_detail": p.tracking_status_detail,
        "tracking_location": p.tracking_location,
        "estimated_delivery": p.estimated_delivery.isoformat() if p.estimated_delivery else None,
        "actual_delivery": p.actual_delivery.isoformat() if p.actual_delivery else None,
        "quote_amount_usd": float(p.quote_amount_usd) if p.quote_amount_usd else None,
        "step": _step(p),
        "blocked": _blocked(p),
        "has_receipt": bool(p.receipt_pdf_path),
        "invoices": [i for i in (_invoice("fret", p.fret_invoice), _invoice("fddq", p.fddq_invoice)) if i],
    }


@router.get("/api/parcels")
def list_parcels(
    view: str = Query("active", pattern="^(active|delivered|clients)$"),
    search: Optional[str] = Query(None, description="AWB, label or client"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """Colis screen. Blocked parcels (customs, incident) come first in En cours."""
    base = db.query(TrackedShipment)
    if search and search.strip():
        s = search.strip()
        base = base.filter(or_(
            icontains(TrackedShipment.awb_number, s),
            icontains(TrackedShipment.label, s),
            icontains(TrackedShipment.counterpart_name, s),
        ))

    not_delivered = or_(TrackedShipment.tracking_status.is_(None), TrackedShipment.tracking_status != DELIVERED)
    counts = {
        "active": base.filter(not_delivered).count(),
        "delivered": base.filter(TrackedShipment.tracking_status == DELIVERED).count(),
    }

    if view == "clients":
        # Totals over every matching parcel; each group lists its newest ones only
        # (a search lists them all: "+ N autres" searches the client's name)
        per_client = None if search and search.strip() else PER_CLIENT
        groups: "OrderedDict[str, dict]" = OrderedDict()
        rows = base.order_by(desc(TrackedShipment.created_at)).all()
        for p in rows:
            name = (p.counterpart_name or p.label or "").strip() or "Sans client"
            g = groups.setdefault(name.lower(), {"name": name, "count": 0, "active": 0,
                                                 "quote_usd": 0.0, "parcels": []})
            g["count"] += 1
            g["active"] += p.tracking_status != DELIVERED
            g["quote_usd"] += float(p.quote_amount_usd or 0)
            if per_client is None or len(g["parcels"]) < per_client:
                g["parcels"].append(_parcel(p))
        return {"view": view, "counts": counts, "groups": list(groups.values())}

    if view == "delivered":
        rows = base.filter(TrackedShipment.tracking_status == DELIVERED).order_by(
            desc(func.coalesce(TrackedShipment.actual_delivery, TrackedShipment.created_at))
        ).limit(limit).all()
    else:
        # Blocked parcels first, decided before the limit so an old parcel held
        # in customs is never cut off by newer ones (newest first otherwise)
        rows = base.filter(not_delivered).order_by(desc(TrackedShipment.created_at)).all()
        rows = sorted(rows, key=lambda p: not _blocked(p))[:limit]
    return {"view": view, "counts": counts, "items": [_parcel(p) for p in rows]}
