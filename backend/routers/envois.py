"""API routes: Colis by AWB. One entry per envoi with its FRET and DDQ invoices.

FRET and DDQ for the same shipment arrive weeks apart. Each envoi joins what
the DHL invoices say (Shipment + ShipmentCost, rebuilt at every sync) with the
AWB followed by hand (TrackedShipment), so the Colis screen shows, per AWB,
which invoice is there and which one is still awaited.
"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..exchange_rate import get_cached_rate, usd_to_eur
from ..common import determine_shipment_direction
from ..models import (
    AwbEntry, FddqInvoice, FretDocument, FretInvoice, Shipment, ShipmentCost, TrackedShipment,
)
from .parcels import DELIVERED, _blocked, _step

router = APIRouter()

# A FRET without DDQ is "DDQ en attente" for this long after its invoice,
# then simply "pas de DDQ" (small parcels have no customs duties)
DDQ_GRACE_DAYS = 45
VIEWS = ("active", "delivered", "pending")


def _side(cost: ShipmentCost, invoice: Optional[tuple]) -> dict:
    # The invoice row holds the live status (payment proofs and Odoo checks
    # update it); the cost row is a snapshot refreshed only at sync
    invoice_id, status = invoice or (None, cost.status)
    return {
        "invoice_number": cost.invoice_number,
        "id": invoice_id,
        "status": status or cost.status,
        "amount_eur": float(cost.amount_eur or cost.amount or 0),
        "invoice_date": cost.invoice_date.isoformat() if cost.invoice_date else None,
        "is_credit_note": bool(cost.invoice_number and cost.invoice_number.startswith("RDHL")),
    }


def _tracked_side(inv, kind: str) -> dict:
    return {
        "invoice_number": inv.invoice_number,
        "id": inv.id,
        "status": inv.status,
        "amount_eur": float(inv.amount or 0),
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "is_credit_note": kind == "fret" and inv.invoice_number.startswith("RDHL"),
    }


def _blank(awb: str, direction: str = "incoming", name=None, counterpart=None, route=None, day=None) -> dict:
    return {
        "awb_number": awb,
        "direction": direction,
        "name": name,
        "counterpart": counterpart,
        "route": route,
        "date": day.isoformat() if day else None,
        "shipment_id": None,
        "ddq_only": False,
        "total_eur": 0.0,
        "fret": [],
        "ddq": [],
        "tracking": None,
        "quote_usd": None,
    }


def _add_invoice_awbs(db: Session, envois: dict) -> None:
    """Put each invoice on the envoi of its AWB, read from the invoices.

    The FRET OB lines and the DDQ both carry the AWB, so the FRET and DDQ of
    one shipment meet here even if the shipment table missed one of them and
    the parcel was never tracked.
    """
    rows = (
        db.query(AwbEntry, FretInvoice)
        .join(FretDocument, AwbEntry.fret_document_id == FretDocument.id)
        .join(FretInvoice, FretInvoice.id == FretDocument.fret_invoice_id)
        .all()
    )
    fallback_rate = None
    for entry, inv in rows:
        awb = "".join((entry.awb_number or "").split())
        if not awb:
            continue
        e = envois.get(awb)
        if e is None:
            direction = determine_shipment_direction(
                entry.origin, entry.destination, entry.shipper_name, entry.shipper_address,
                entry.consignee_name, entry.consignee_address,
            )
            outgoing = direction == "outgoing"
            counterpart = entry.consignee_name if outgoing else entry.shipper_name
            e = envois[awb] = _blank(
                awb, "outgoing" if outgoing else "incoming", counterpart, counterpart,
                " → ".join(x for x in (entry.origin, entry.destination) if x) or None,
                entry.shipment_date or inv.invoice_date,
            )
        if inv.invoice_number not in {x["invoice_number"] for x in e["fret"]}:
            side = _tracked_side(inv, "fret")
            # A FRET bills many AWB: this envoi's share is its OB line,
            # converted like the sync does when the EUR amount was not stored
            if entry.total_amount_eur is not None:
                side["amount_eur"] = float(entry.total_amount_eur)
            elif entry.total_amount is not None:
                if inv.exchange_rate:
                    rate = float(inv.exchange_rate)
                else:
                    fallback_rate = fallback_rate or get_cached_rate() or 0.92
                    rate = fallback_rate
                side["amount_eur"] = float(usd_to_eur(float(entry.total_amount), rate))
            else:
                side["amount_eur"] = 0.0
            e["fret"].append(side)

    for inv in db.query(FddqInvoice).filter(FddqInvoice.awb_number.isnot(None)).all():
        awb = "".join(inv.awb_number.split())
        if not awb:
            continue
        e = envois.get(awb)
        if e is None:
            e = envois[awb] = _blank(awb, day=inv.invoice_date)
        if inv.standalone:
            # "DDQ seule": no FRET is expected for this envoi, whatever made it
            e["ddq_only"] = True
        if inv.invoice_number not in {x["invoice_number"] for x in e["ddq"]}:
            e["ddq"].append(_tracked_side(inv, "ddq"))

    for e in envois.values():
        if e["shipment_id"] is None and not e["total_eur"]:
            e["total_eur"] = round(sum(x["amount_eur"] for x in e["fret"] + e["ddq"]), 2)


def build_envois(db: Session) -> list:
    """Every envoi of the current user, newest first, keyed by AWB."""
    shipments = db.query(Shipment).all()
    costs_by_shipment: dict = {}
    if shipments:
        for c in db.query(ShipmentCost).filter(
            ShipmentCost.shipment_id.in_([s.id for s in shipments])
        ).all():
            costs_by_shipment.setdefault(c.shipment_id, []).append(c)
    fret_ids = {n: (i, st) for n, i, st in db.query(FretInvoice.invoice_number, FretInvoice.id, FretInvoice.status)}
    fddq_ids = {n: (i, st) for n, i, st in db.query(FddqInvoice.invoice_number, FddqInvoice.id, FddqInvoice.status)}

    envois: dict = {}
    for s in shipments:
        costs = costs_by_shipment.get(s.id, [])
        outgoing = s.direction == "outgoing"
        envois[s.awb_number] = {
            "awb_number": s.awb_number,
            "direction": "outgoing" if outgoing else "incoming",
            "name": s.custom_name or (s.consignee_name if outgoing else s.shipper_name),
            "counterpart": s.consignee_name if outgoing else s.shipper_name,
            "route": " → ".join(x for x in (s.origin, s.destination) if x) or None,
            "date": s.shipment_date.isoformat() if s.shipment_date else None,
            "shipment_id": s.id,
            "ddq_only": bool(s.is_ddq_only),
            "total_eur": float(s.total_cost_eur or 0),
            "fret": [_side(c, fret_ids.get(c.invoice_number)) for c in costs if c.cost_type == "fret"],
            "ddq": [_side(c, fddq_ids.get(c.invoice_number)) for c in costs if c.cost_type == "fddq"],
            "tracking": None,
            "quote_usd": float(s.quote_amount_usd) if s.quote_amount_usd is not None else None,
        }

    for t in db.query(TrackedShipment).all():
        e = envois.get(t.awb_number)
        if e is None:
            e = envois[t.awb_number] = {
                "awb_number": t.awb_number,
                "direction": "outgoing" if t.shipment_type == "outgoing" else "incoming",
                "name": t.label or t.counterpart_name,
                "counterpart": t.counterpart_name,
                "route": None,
                "date": t.created_at.date().isoformat() if t.created_at else None,
                "shipment_id": None,
                "ddq_only": False,
                "total_eur": 0.0,
                "fret": [],
                "ddq": [],
                "tracking": None,
                "quote_usd": None,
            }
        else:
            e["name"] = t.label or e["name"]
        # Invoices linked to the tracked AWB that the shipment table has not seen yet
        for kind, inv in (("fret", t.fret_invoice), ("ddq", t.fddq_invoice)):
            if inv is not None and inv.invoice_number not in {x["invoice_number"] for x in e[kind]}:
                e[kind].append(_tracked_side(inv, kind))
        e["tracking"] = {
            "id": t.id,
            "status": t.tracking_status,
            "detail": t.tracking_status_detail,
            "location": t.tracking_location,
            "estimated_delivery": t.estimated_delivery.isoformat() if t.estimated_delivery else None,
            "delivered": t.tracking_status == DELIVERED,
            "step": _step(t),
            "blocked": _blocked(t),
            "has_receipt": bool(t.receipt_pdf_path),
        }
        if t.quote_amount_usd is not None:
            e["quote_usd"] = float(t.quote_amount_usd)

    _add_invoice_awbs(db, envois)

    today = date.today()
    for e in envois.values():
        e["match"] = _match(e, today)
    return sorted(envois.values(), key=_sort_key, reverse=True)


def _match(e: dict, today: date) -> dict:
    """What the envoi still waits for. fret / ddq: present | waiting | none."""
    has_fret = any(not x["is_credit_note"] for x in e["fret"])
    has_ddq = bool(e["ddq"])
    in_transit = e["tracking"] is not None and not e["tracking"]["delivered"]

    if has_fret:
        fret = "present"
    elif e["ddq_only"]:
        fret = "none"
    else:
        fret = "waiting"

    if has_ddq:
        ddq = "present"
    elif e["direction"] == "outgoing":
        ddq = "none"
    else:
        dates = [x["invoice_date"] for x in e["fret"] if x["invoice_date"]]
        latest = date.fromisoformat(max(dates)) if dates else None
        recent = latest is None or latest >= today - timedelta(days=DDQ_GRACE_DAYS)
        ddq = "waiting" if (in_transit or recent) else "none"

    # Only a DDQ still waiting for its FRET, or a recent FRET waiting for its DDQ, needs a look
    pending = (fret == "waiting" and has_ddq) or (ddq == "waiting" and has_fret)
    return {"fret": fret, "ddq": ddq, "pending": pending}


def _sort_key(e: dict) -> str:
    dates = [x["invoice_date"] for x in e["fret"] + e["ddq"] if x["invoice_date"]]
    return max(dates + [e["date"] or ""])


def _in_view(e: dict, view: str) -> bool:
    in_transit = e["tracking"] is not None and not e["tracking"]["delivered"]
    if view == "active":
        return in_transit
    if view == "delivered":
        return not in_transit
    return e["match"]["pending"]


@router.get("/api/envois")
def list_envois(
    view: str = Query("active", pattern="^(active|delivered|pending)$"),
    search: Optional[str] = Query(None, description="AWB, name, client or invoice number"),
    direction: Optional[str] = Query(None, pattern="^(incoming|outgoing)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=5000),
    db: Session = Depends(get_db),
):
    """Colis screen: En cours (tracked, not delivered), Livrés, À rapprocher."""
    envois = build_envois(db)
    if search and search.strip():
        s = search.strip().lower()
        envois = [e for e in envois if any(
            s in (v or "").lower()
            for v in [e["awb_number"], e["name"], e["counterpart"]]
            + [x["invoice_number"] for x in e["fret"] + e["ddq"]]
        )]
    if direction:
        envois = [e for e in envois if e["direction"] == direction]

    counts = {v: sum(_in_view(e, v) for e in envois) for v in VIEWS}
    rows = [e for e in envois if _in_view(e, view)]
    if view == "active":
        rows.sort(key=lambda e: not e["tracking"]["blocked"])  # blocked first, stable otherwise
    return {
        "view": view,
        "counts": counts,
        "total": len(rows),
        "items": rows[skip:skip + limit],
    }


OPEN = ("unpaid", "overdue")


def client_envois(db: Session, search: Optional[str] = None):
    """(client name, envoi) for outgoing envois, one per AWB. Shared with the search."""
    needle = (search or "").strip().lower()
    for e in build_envois(db):
        if e["direction"] != "outgoing":
            continue
        client = (e["counterpart"] or e["name"] or "Sans client").strip()
        if needle and needle not in client.lower():
            continue
        yield client, e


def _client_row(e: dict) -> dict:
    fret = [x for x in e["fret"] if not x["is_credit_note"]]
    invoices = fret + e["ddq"]
    in_transit = e["tracking"] is not None and not e["tracking"]["delivered"]
    if in_transit:
        status = "in_transit"
    elif any(x["status"] in OPEN for x in invoices):
        status = "unpaid"
    elif invoices:
        status = "paid"
    else:
        status = None
    return {
        "awb_number": e["awb_number"],
        "name": e["name"],
        "date": e["date"],
        "quote_usd": e.get("quote_usd"),
        "fret_eur": round(sum(x["amount_eur"] for x in fret), 2) if fret else None,
        "ddq_eur": round(sum(x["amount_eur"] for x in e["ddq"]), 2) if e["ddq"] else None,
        "to_pay_eur": round(sum(x["amount_eur"] for x in invoices if x["status"] in OPEN), 2),
        "status": status,
    }


@router.get("/api/envois/clients")
def envois_by_client(
    search: Optional[str] = Query(None, description="Client name"),
    db: Session = Depends(get_db),
):
    """Colis · Par client: client shipments grouped by client, quote vs FRET + DDQ billed."""
    groups: dict = {}
    for client, e in client_envois(db, search):
        groups.setdefault(client, []).append(_client_row(e))

    out = []
    for name, rows in groups.items():
        rows.sort(key=lambda r: r["date"] or "", reverse=True)
        out.append({
            "name": name,
            "count": len(rows),
            "quote_usd": round(sum(r["quote_usd"] or 0 for r in rows), 2),
            "billed_eur": round(sum((r["fret_eur"] or 0) + (r["ddq_eur"] or 0) for r in rows), 2),
            "to_pay_eur": round(sum(r["to_pay_eur"] for r in rows), 2),
            "envois": rows,
        })
    out.sort(key=lambda g: max(r["date"] or "" for r in g["envois"]), reverse=True)
    return {
        "summary": {
            "clients": len(out),
            "envois": sum(g["count"] for g in out),
            "quote_usd": round(sum(g["quote_usd"] for g in out), 2),
            "billed_eur": round(sum(g["billed_eur"] for g in out), 2),
            "to_pay_eur": round(sum(g["to_pay_eur"] for g in out), 2),
        },
        "groups": out,
    }


@router.get("/api/envois/{awb_number}")
def get_envoi(awb_number: str, db: Session = Depends(get_db)):
    for e in build_envois(db):
        if e["awb_number"] == awb_number:
            return e
    raise HTTPException(status_code=404, detail="Envoi introuvable")


@router.get("/api/envois/by-invoice/{invoice_type}/{invoice_id}")
def envois_of_invoice(invoice_type: str, invoice_id: int, db: Session = Depends(get_db)):
    """Envois a FRET or DDQ invoice covers, each with its other invoice (or what is awaited).

    Powers "AWB et DDQ liées" / "FRET liée" in the Factures panel.
    """
    model = {"fret": FretInvoice, "fddq": FddqInvoice}.get(invoice_type)
    inv = db.query(model).filter(model.id == invoice_id).first() if model else None
    if inv is None:
        raise HTTPException(status_code=404, detail="Facture introuvable")
    side = "fret" if invoice_type == "fret" else "ddq"
    envois = [e for e in build_envois(db)
              if inv.invoice_number in {x["invoice_number"] for x in e[side]}
              or (invoice_type == "fddq" and inv.awb_number and e["awb_number"] == inv.awb_number)]
    return {"invoice_number": inv.invoice_number, "envois": envois}
