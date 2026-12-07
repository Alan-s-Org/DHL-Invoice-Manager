"""API routes: shipments."""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, func, desc

from ..database import get_db, icontains
from ..models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, FddqDocument, InvoiceMatch, Shipment, ShipmentCost, ShipmentNote, TrackedShipment
)
from ..exchange_rate import get_usd_eur_rate, usd_to_eur
from pydantic import BaseModel


router = APIRouter()


# ============== AWB Endpoints ==============

@router.get("/api/awb/{awb_number}")
def search_awb(awb_number: str, db: Session = Depends(get_db)):
    """Search for an AWB across all invoices."""
    # Find in AWB entries (from FRET documents)
    awb_entries = db.query(AwbEntry).filter(
        AwbEntry.awb_number == awb_number
    ).all()

    # Find in FDDQ invoices
    fddq_invoices = db.query(FddqInvoice).filter(
        FddqInvoice.awb_number == awb_number
    ).all()

    # Get related FRET invoices
    fret_ids = set()
    for entry in awb_entries:
        doc = entry.fret_document
        if doc:
            fret_ids.add(doc.fret_invoice_id)

    fret_invoices = db.query(FretInvoice).filter(
        FretInvoice.id.in_(fret_ids)
    ).all()

    return {
        "awb_number": awb_number,
        "fret_invoices": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "amount": float(f.amount) if f.amount else None,
                "invoice_date": f.invoice_date.isoformat() if f.invoice_date else None,
                "status": f.status
            }
            for f in fret_invoices
        ],
        "fddq_invoices": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "amount": float(f.amount) if f.amount else None,
                "invoice_date": f.invoice_date.isoformat() if f.invoice_date else None,
                "status": f.status,
                "customs_value": float(f.customs_value) if f.customs_value else None
            }
            for f in fddq_invoices
        ],
        "shipment_details": [
            {
                "id": e.id,
                "date": e.shipment_date.isoformat() if e.shipment_date else None,
                "origin": e.origin,
                "destination": e.destination,
                "pieces": e.pieces,
                "weight": float(e.weight) if e.weight else None,
                "weight_lbs": float(e.weight_lbs) if e.weight_lbs else None,
                "chargeable_weight": float(e.chargeable_weight) if e.chargeable_weight else None,
                "dimensions": e.dimensions,
                "product_code": e.product_code,
                "service_type": e.service_type,
                "freight_charges": float(e.freight_charges) if e.freight_charges else None,
                "discount": float(e.discount) if e.discount else None,
                "total_amount": float(e.total_amount) if e.total_amount else None,
                "currency": e.currency,
                "shipper": {
                    "name": e.shipper_name,
                    "address": e.shipper_address,
                    "city": e.shipper_city,
                    "country": e.shipper_country,
                    "account": e.shipper_account
                },
                "consignee": {
                    "name": e.consignee_name,
                    "address": e.consignee_address,
                    "city": e.consignee_city,
                    "country": e.consignee_country
                },
                "description": e.description,
                "reference": e.reference,
                "document": {
                    "id": e.fret_document.id if e.fret_document else None,
                    "name": e.fret_document.document_name if e.fret_document else None,
                    "type": e.fret_document.document_type if e.fret_document else None
                }
            }
            for e in awb_entries
        ]
    }


# ============== Matches Endpoint ==============

@router.get("/api/matches")
def get_all_matches(db: Session = Depends(get_db)):
    """Get all matches grouped by FRET invoice."""
    # Get all matches
    matches = db.query(InvoiceMatch).all()

    # Group by FRET invoice
    fret_groups = {}
    for match in matches:
        fret_id = match.fret_invoice_id
        if fret_id not in fret_groups:
            fret = match.fret_invoice
            fret_groups[fret_id] = {
                "fret_id": fret_id,
                "fret_number": fret.invoice_number,
                "fret_date": fret.invoice_date.isoformat() if fret.invoice_date else None,
                "fret_amount": float(fret.amount) if fret.amount else None,
                "fddq_invoices": [],
                "total_fddq_amount": 0
            }

        fddq = match.fddq_invoice
        fddq_data = {
            "id": fddq.id,
            "invoice_number": fddq.invoice_number,
            "awb_number": match.awb_number,
            "invoice_date": fddq.invoice_date.isoformat() if fddq.invoice_date else None,
            "amount": float(fddq.amount) if fddq.amount else None,
            "status": fddq.status
        }
        fret_groups[fret_id]["fddq_invoices"].append(fddq_data)
        if fddq.amount:
            fret_groups[fret_id]["total_fddq_amount"] += float(fddq.amount)

    # Convert to list and add counts
    matches_by_fret = list(fret_groups.values())
    for group in matches_by_fret:
        group["fddq_count"] = len(group["fddq_invoices"])

    # Sort by FRET date descending
    matches_by_fret.sort(key=lambda x: x["fret_date"] or "", reverse=True)

    # Calculate totals
    total_fddq_amount = sum(g["total_fddq_amount"] for g in matches_by_fret)
    fddq_matched = sum(g["fddq_count"] for g in matches_by_fret)

    return {
        "total": len(matches),
        "fret_with_matches": len(matches_by_fret),
        "fddq_matched": fddq_matched,
        "total_fddq_amount": total_fddq_amount,
        "matches_by_fret": matches_by_fret
    }



# ============== Exchange Rate ==============

@router.get("/api/exchange-rate")
async def get_exchange_rate():
    """Get current USD/EUR exchange rate."""
    rate = await get_usd_eur_rate()
    return {
        "usd_to_eur": rate,
        "eur_to_usd": round(1 / rate, 4) if rate else None,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


# ============== Shipments Grouped View ==============

@router.get("/api/shipments")
async def get_shipments_grouped(
    fret_id: Optional[int] = Query(None, description="Filter by FRET invoice ID"),
    db: Session = Depends(get_db)
):
    """
    Get shipments grouped by AWB with their associated FRET and FDDQ invoices.
    Includes USD to EUR conversion.
    """
    rate = await get_usd_eur_rate()

    # Build query based on filters
    if fret_id:
        # Get AWB entries for a specific FRET invoice
        fret = db.query(FretInvoice).filter(FretInvoice.id == fret_id).first()
        if not fret:
            raise HTTPException(status_code=404, detail="FRET invoice not found")

        awb_entries = []
        for doc in fret.documents:
            awb_entries.extend(doc.awb_entries)
    else:
        # Get all AWB entries
        awb_entries = db.query(AwbEntry).order_by(AwbEntry.shipment_date.desc()).limit(100).all()

    shipments = []
    for entry in awb_entries:
        # Get the FRET invoice for this AWB
        fret_invoice = None
        if entry.fret_document and entry.fret_document.fret_invoice:
            fret = entry.fret_document.fret_invoice
            fret_invoice = {
                "id": fret.id,
                "invoice_number": fret.invoice_number,
                "invoice_date": fret.invoice_date.isoformat() if fret.invoice_date else None,
                "amount": float(fret.amount) if fret.amount else None,
                "amount_usd": float(fret.amount_usd) if fret.amount_usd else None,
                "exchange_rate": float(fret.exchange_rate) if fret.exchange_rate else None,
                "status": fret.status,
                "pdf_path": fret.pdf_path  # Antelope invoice PDF
            }

        # Get matching FDDQ invoices via AWB number
        fddq_invoices = db.query(FddqInvoice).filter(
            FddqInvoice.awb_number == entry.awb_number
        ).all()

        fddq_list = []
        for fddq in fddq_invoices:
            fddq_list.append({
                "id": fddq.id,
                "invoice_number": fddq.invoice_number,
                "invoice_date": fddq.invoice_date.isoformat() if fddq.invoice_date else None,
                "amount_eur": float(fddq.amount) if fddq.amount else None,
                "customs_value": float(fddq.customs_value) if fddq.customs_value else None,
                "status": fddq.status
            })

        # Calculate totals
        total_usd = float(entry.total_amount) if entry.total_amount else 0
        total_eur = usd_to_eur(total_usd, rate) if total_usd else 0
        fddq_total = sum(f["amount_eur"] or 0 for f in fddq_list)

        shipments.append({
            "id": entry.id,
            "awb_number": entry.awb_number,
            "date": entry.shipment_date.isoformat() if entry.shipment_date else None,
            "route": {
                "origin": entry.origin,
                "destination": entry.destination
            },
            "details": {
                "pieces": entry.pieces,
                "weight_kg": float(entry.weight) if entry.weight else None,
                "weight_lbs": float(entry.weight_lbs) if entry.weight_lbs else None,
                "chargeable_weight_kg": float(entry.chargeable_weight) if entry.chargeable_weight else None,
                "dimensions": entry.dimensions,
                "service_type": entry.service_type,
                "product_code": entry.product_code,
                "description": entry.description,
                "reference": entry.reference
            },
            "shipper": {
                "name": entry.shipper_name,
                "address": entry.shipper_address,
                "city": entry.shipper_city,
                "country": entry.shipper_country
            },
            "consignee": {
                "name": entry.consignee_name,
                "address": entry.consignee_address,
                "city": entry.consignee_city,
                "country": entry.consignee_country
            },
            "costs": {
                "freight_usd": float(entry.freight_charges) if entry.freight_charges else None,
                "freight_eur": usd_to_eur(float(entry.freight_charges), rate) if entry.freight_charges else None,
                "discount_usd": float(entry.discount) if entry.discount else None,
                "discount_eur": usd_to_eur(float(entry.discount), rate) if entry.discount else None,
                "total_usd": total_usd,
                "total_eur": total_eur,
                "fddq_total_eur": fddq_total,
                "grand_total_eur": total_eur + fddq_total
            },
            "fret_invoice": fret_invoice,
            "fddq_invoices": fddq_list,
            "document": {
                "id": entry.fret_document.id if entry.fret_document else None,
                "name": entry.fret_document.document_name if entry.fret_document else None,
                "type": entry.fret_document.document_type if entry.fret_document else None,
                "pdf_path": entry.fret_document.pdf_path if entry.fret_document else None  # OB document PDF
            }
        })

    return {
        "exchange_rate": {
            "usd_to_eur": rate,
            "timestamp": datetime.now(timezone.utc).isoformat()
        },
        "shipments": shipments,
        "total_count": len(shipments)
    }


@router.get("/api/fret/{fret_id}/shipments")
async def get_fret_shipments(fret_id: int, db: Session = Depends(get_db)):
    """
    Get all shipments (AWB entries) for a specific FRET invoice with EUR conversion.
    Shows a clear breakdown of each shipment with its associated FDDQ.
    """
    fret = db.query(FretInvoice).filter(FretInvoice.id == fret_id).first()
    if not fret:
        raise HTTPException(status_code=404, detail="FRET invoice not found")

    # Use invoice exchange rate if available, otherwise fallback to current rate
    if fret.exchange_rate:
        # fret.exchange_rate is stored as USD/EUR (how many EUR for 1 USD)
        rate = float(fret.exchange_rate)
    else:
        rate = await get_usd_eur_rate()

    # Collect all AWB entries from all documents
    shipments = []
    total_fret_usd = 0
    total_fret_eur = 0
    total_fddq_eur = 0

    for doc in fret.documents:
        for entry in doc.awb_entries:
            # Get matching FDDQ
            fddq_invoices = db.query(FddqInvoice).filter(
                FddqInvoice.awb_number == entry.awb_number
            ).all()

            fddq_list = []
            shipment_fddq_total = 0
            for fddq in fddq_invoices:
                amount = float(fddq.amount) if fddq.amount else 0
                shipment_fddq_total += amount
                fddq_list.append({
                    "id": fddq.id,
                    "invoice_number": fddq.invoice_number,
                    "ddq_reference": fddq.ddq_reference,
                    "amount_eur": amount,
                    "customs_value": float(fddq.customs_value) if fddq.customs_value else None,
                    "status": fddq.status
                })

            fret_usd = float(entry.total_amount) if entry.total_amount else 0
            fret_eur = usd_to_eur(fret_usd, rate)

            total_fret_usd += fret_usd
            total_fret_eur += fret_eur
            total_fddq_eur += shipment_fddq_total

            shipments.append({
                "awb_number": entry.awb_number,
                "date": entry.shipment_date.isoformat() if entry.shipment_date else None,
                "origin": entry.origin,
                "destination": entry.destination,
                "pieces": entry.pieces,
                "weight_kg": float(entry.weight) if entry.weight else None,
                "weight_lbs": float(entry.weight_lbs) if entry.weight_lbs else None,
                "service_type": entry.service_type or entry.product_code,
                "shipper": entry.shipper_name,
                "consignee": entry.consignee_name,
                "description": entry.description,
                "fret_cost": {
                    "usd": fret_usd,
                    "eur": fret_eur
                },
                "fddq_invoices": fddq_list,
                "fddq_total_eur": shipment_fddq_total,
                "total_cost_eur": fret_eur + shipment_fddq_total,
                "document_type": doc.document_type
            })

    return {
        "fret_invoice": {
            "id": fret.id,
            "invoice_number": fret.invoice_number,
            "invoice_date": fret.invoice_date.isoformat() if fret.invoice_date else None,
            "status": fret.status
        },
        "exchange_rate": {
            "usd_to_eur": rate,
            "timestamp": datetime.now(timezone.utc).isoformat()
        },
        "shipments": shipments,
        "totals": {
            "shipment_count": len(shipments),
            "fret_usd": total_fret_usd,
            "fret_eur": total_fret_eur,
            "fddq_eur": total_fddq_eur,
            "grand_total_eur": total_fret_eur + total_fddq_eur
        }
    }


# ============== AWB-Centric Shipment Endpoints ==============

@router.get("/api/v2/shipments")
async def list_shipments(
    status: Optional[str] = Query(None, description="Filter by status: paid, unpaid, partial"),
    direction: Optional[str] = Query(None, description="Filter by direction: outgoing, incoming"),
    search: Optional[str] = Query(None, description="Search AWB, shipper, consignee"),
    from_date: Optional[str] = Query(None, description="From date (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, description="To date (YYYY-MM-DD)"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """List all shipments with their costs."""
    query = db.query(Shipment)

    # Filter by direction (outgoing = origin SBH, incoming = dest SBH)
    if direction:
        query = query.filter(Shipment.direction == direction)

    if search:
        query = query.filter(
            or_(
                icontains(Shipment.awb_number, search),
                icontains(Shipment.custom_name, search),
                icontains(Shipment.shipper_name, search),
                icontains(Shipment.consignee_name, search),
                icontains(Shipment.origin, search),
                icontains(Shipment.destination, search)
            )
        )

    if status:
        if status == "paid":
            # "Paid" = FRET paid (or DDQ seule) AND FDDQ paid (or outgoing)
            query = query.filter(
                or_(Shipment.fret_status == "paid", Shipment.is_ddq_only == True),
                or_(Shipment.fddq_status == "paid", Shipment.direction == "outgoing")
            )
        elif status == "unpaid":
            # "Unpaid" = FRET unpaid (and not DDQ seule) OR FDDQ unpaid (and not outgoing)
            query = query.filter(
                or_(
                    and_(Shipment.fret_status != "paid", Shipment.is_ddq_only != True),
                    and_(Shipment.fddq_status != "paid", Shipment.direction != "outgoing")
                )
            )

    if from_date:
        query = query.filter(Shipment.shipment_date >= from_date)
    if to_date:
        query = query.filter(Shipment.shipment_date <= to_date)

    total = query.count()

    # Sort by the most recent invoice date (FRET or DDQ) for each shipment
    # Create subquery to get the latest invoice date (from any cost type) for each shipment
    latest_invoice_subq = db.query(
        ShipmentCost.shipment_id,
        func.max(ShipmentCost.invoice_date).label('latest_invoice_date')
    ).group_by(
        ShipmentCost.shipment_id
    ).subquery()

    # Join with the subquery and sort by latest invoice date (fallback to shipment_date)
    shipments = query.outerjoin(
        latest_invoice_subq,
        Shipment.id == latest_invoice_subq.c.shipment_id
    ).order_by(
        desc(func.coalesce(latest_invoice_subq.c.latest_invoice_date, Shipment.shipment_date, Shipment.created_at))
    ).offset(skip).limit(limit).all()

    result = []
    for ship in shipments:
        # Get costs
        costs = db.query(ShipmentCost).filter(ShipmentCost.shipment_id == ship.id).all()

        fret_costs = [c for c in costs if c.cost_type == "fret"]
        fddq_costs = [c for c in costs if c.cost_type == "fddq"]

        # Get note count
        notes_count = db.query(ShipmentNote).filter(ShipmentNote.shipment_id == ship.id).count()

        # Find linked tracking (for outgoing shipments)
        linked_tracking = None
        if ship.direction == 'outgoing':
            linked_tracking = db.query(TrackedShipment).filter(
                TrackedShipment.awb_number == ship.awb_number,
                TrackedShipment.shipment_type == 'outgoing'
            ).first()

        result.append({
            "id": ship.id,
            "awb_number": ship.awb_number,
            "is_ddq_only": ship.is_ddq_only or False,
            "custom_name": ship.custom_name,
            "shipment_date": ship.shipment_date.isoformat() if ship.shipment_date else None,
            "origin": ship.origin,
            "destination": ship.destination,
            "direction": ship.direction,  # 'outgoing' (from SBH) or 'incoming' (to SBH)
            "shipper_name": ship.shipper_name,
            "notes_count": notes_count,
            "tracking_id": linked_tracking.id if linked_tracking else None,
            "receipt_pdf_path": linked_tracking.receipt_pdf_path if linked_tracking else None,
            "shipper_address": ship.shipper_address,
            "shipper_city": ship.shipper_city,
            "shipper_country": ship.shipper_country,
            "consignee_name": ship.consignee_name,
            "consignee_address": ship.consignee_address,
            "consignee_city": ship.consignee_city,
            "consignee_country": ship.consignee_country,
            "pieces": ship.pieces,
            "weight_kg": float(ship.weight_kg) if ship.weight_kg else None,
            "weight_lbs": float(ship.weight_lbs) if ship.weight_lbs else None,
            "service_type": ship.service_type,
            "description": ship.description,
            "total_fret_usd": float(ship.total_fret_usd) if ship.total_fret_usd else 0,
            "total_fret_eur": float(ship.total_fret_eur) if ship.total_fret_eur else 0,
            "total_fddq_eur": float(ship.total_fddq_eur) if ship.total_fddq_eur else 0,
            "total_cost_eur": float(ship.total_cost_eur) if ship.total_cost_eur else 0,
            "quote_amount_usd": float(ship.quote_amount_usd) if ship.quote_amount_usd else None,
            "fret_status": ship.fret_status,
            "fddq_status": ship.fddq_status,
            "fret_costs": [
                {
                    "id": c.id,
                    "invoice_number": c.invoice_number,
                    "invoice_date": c.invoice_date.isoformat() if c.invoice_date else None,
                    "amount": float(c.amount) if c.amount else 0,
                    "amount_eur": float(c.amount_eur) if c.amount_eur else 0,
                    "currency": c.currency,
                    "status": c.status,
                    "is_credit_note": c.invoice_number.startswith("RDHL") if c.invoice_number else False,
                    "is_refunded": c.is_refunded or False,
                    "refunded_by_invoice": c.refunded_by_invoice,
                    "pdf_path": c.pdf_path,
                    "fret_invoice_id": db.query(FretInvoice.id).filter(
                        FretInvoice.invoice_number == c.invoice_number
                    ).scalar(),
                    # OB document info for the OB PDF (use limit(1) to avoid MultipleResultsFound)
                    "ob_document_id": db.query(FretDocument.id).join(
                        AwbEntry, AwbEntry.fret_document_id == FretDocument.id
                    ).filter(
                        AwbEntry.awb_number == ship.awb_number
                    ).limit(1).scalar()
                } for c in fret_costs
            ],
            "fddq_costs": [
                (lambda fddq_inv: {
                    "id": c.id,
                    "invoice_number": c.invoice_number,
                    "invoice_date": c.invoice_date.isoformat() if c.invoice_date else None,
                    "ddq_reference": c.ddq_reference,
                    "amount_eur": float(c.amount_eur) if c.amount_eur else 0,
                    "status": c.status,
                    "payment_link": c.payment_link,
                    "pdf_path": c.pdf_path,
                    "fddq_invoice_id": fddq_inv.id if fddq_inv else None,
                    "external_fret_amount": float(fddq_inv.external_fret_amount) if fddq_inv and fddq_inv.external_fret_amount else None,
                    "origin_override": fddq_inv.origin_override if fddq_inv else None,
                    "destination_override": fddq_inv.destination_override if fddq_inv else None,
                    "documents": [{
                        "id": d.id,
                        "document_name": d.document_name,
                        "document_type": (d.document_type or '').lower(),
                        "has_pdf": d.pdf_path is not None
                    } for d in db.query(FddqDocument).filter(
                        FddqDocument.fddq_invoice_id == fddq_inv.id
                    ).all()] if fddq_inv else []
                })(db.query(FddqInvoice).filter(FddqInvoice.invoice_number == c.invoice_number).first())
                for c in fddq_costs
            ],
        })

    return {
        "shipments": result,
        "total": total,
        "skip": skip,
        "limit": limit
    }


@router.get("/api/v2/outgoing-shipments")
async def list_outgoing_shipments(
    status: Optional[str] = Query(None, description="paid, unpaid, overdue (unpaid and past due) or due_soon (unpaid, due within 7 days)"),
    search: Optional[str] = Query(None, description="Search AWB, client name"),
    include_tracked: bool = Query(True, description="Include tracked shipments without invoice"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """
    List outgoing shipments including tracked shipments without FRET invoice yet.
    Combines Shipment (from invoices) and TrackedShipment (manual tracking).
    """
    result = []
    tracked_awbs = set()

    # First, get outgoing tracked shipments that don't have a linked shipment or FRET invoice yet
    if include_tracked:
        tracked_query = db.query(TrackedShipment).filter(
            TrackedShipment.shipment_type == 'outgoing',
            TrackedShipment.is_active == True
        )

        if search:
            tracked_query = tracked_query.filter(
                or_(
                    icontains(TrackedShipment.awb_number, search),
                    icontains(TrackedShipment.label, search),
                    icontains(TrackedShipment.counterpart_name, search)
                )
            )

        tracked_shipments = tracked_query.order_by(desc(TrackedShipment.created_at)).all()

        for ts in tracked_shipments:
            # Skip if already has a FRET invoice (will be shown from Shipment)
            if ts.fret_invoice_id:
                continue

            tracked_awbs.add(ts.awb_number)

            # Check if there's already a matching shipment
            existing_ship = db.query(Shipment).filter(
                Shipment.awb_number == ts.awb_number,
                Shipment.direction == 'outgoing'
            ).first()

            if existing_ship:
                continue  # Will be shown from the Shipment query

            # Status filter for tracked
            if status == 'paid':
                continue  # Tracked without invoice are never paid

            result.append({
                "id": f"tracked_{ts.id}",
                "tracking_id": ts.id,
                "is_tracked": True,
                "awb_number": ts.awb_number,
                "is_ddq_only": False,
                "custom_name": ts.label,
                "shipment_date": ts.ship_date.strftime('%Y-%m-%d') if ts.ship_date else (ts.created_at.strftime('%Y-%m-%d') if ts.created_at else None),
                "origin": ts.origin or 'SBH',
                "destination": ts.destination,
                "origin_city": ts.origin_city or 'ST. BARTHELEMY',
                "destination_city": ts.destination_city or ts.consignee_city or ts.consignee_country,
                "direction": "outgoing",
                "shipper_name": ts.shipper_name,
                "notes_count": 0,
                "shipper_address": ts.shipper_address,
                "shipper_city": ts.shipper_city,
                "shipper_country": ts.shipper_country,
                "consignee_name": ts.consignee_name or ts.counterpart_name,
                "consignee_address": ts.consignee_address,
                "consignee_city": ts.consignee_city,
                "consignee_country": ts.consignee_country,
                "pieces": ts.pieces,
                "weight_kg": float(ts.weight_kg) if ts.weight_kg else None,
                "weight_lbs": float(ts.weight_lbs) if ts.weight_lbs else None,
                "service_type": ts.service_type,
                "description": ts.label,
                "total_fret_usd": 0,
                "total_fret_eur": 0,
                "total_fddq_eur": 0,
                "total_cost_eur": 0,
                "quote_amount_usd": float(ts.quote_amount_usd) if ts.quote_amount_usd else None,
                "fret_status": "pending",  # No invoice yet
                "fddq_status": None,
                "tracking_status": ts.tracking_status,
                "tracking_status_detail": ts.tracking_status_detail,
                "estimated_delivery": ts.estimated_delivery.isoformat() if ts.estimated_delivery else None,
                "actual_delivery": ts.actual_delivery.isoformat() if ts.actual_delivery else None,
                "receipt_pdf_path": ts.receipt_pdf_path,
                "fret_costs": [],
                "fddq_costs": [],
            })

    # Then get outgoing shipments from invoices
    ship_query = db.query(Shipment).filter(Shipment.direction == 'outgoing')

    if search:
        ship_query = ship_query.filter(
            or_(
                icontains(Shipment.awb_number, search),
                icontains(Shipment.custom_name, search),
                icontains(Shipment.consignee_name, search),
                icontains(Shipment.destination, search)
            )
        )

    if status:
        if status == "paid":
            ship_query = ship_query.filter(
                or_(Shipment.fret_status == "paid", Shipment.is_ddq_only == True)
            )
        elif status == "unpaid":
            ship_query = ship_query.filter(
                Shipment.fret_status != "paid",
                Shipment.is_ddq_only != True
            )

    total_ships = ship_query.count()
    shipments = ship_query.order_by(desc(Shipment.shipment_date)).offset(skip).limit(limit).all()

    for ship in shipments:
        costs = db.query(ShipmentCost).filter(ShipmentCost.shipment_id == ship.id).all()
        fret_costs = [c for c in costs if c.cost_type == "fret"]
        fddq_costs = [c for c in costs if c.cost_type == "fddq"]
        notes_count = db.query(ShipmentNote).filter(ShipmentNote.shipment_id == ship.id).count()

        # Find linked tracking if any
        linked_tracking = db.query(TrackedShipment).filter(
            TrackedShipment.awb_number == ship.awb_number,
            TrackedShipment.shipment_type == 'outgoing'
        ).first()

        result.append({
            "id": ship.id,
            "tracking_id": linked_tracking.id if linked_tracking else None,
            "is_tracked": linked_tracking is not None,
            "awb_number": ship.awb_number,
            "is_ddq_only": ship.is_ddq_only or False,
            "custom_name": ship.custom_name or (linked_tracking.label if linked_tracking else None),
            "shipment_date": ship.shipment_date.isoformat() if ship.shipment_date else None,
            "origin": ship.origin,
            "destination": ship.destination,
            "direction": ship.direction,
            "shipper_name": ship.shipper_name,
            "notes_count": notes_count,
            "shipper_address": ship.shipper_address,
            "shipper_city": ship.shipper_city,
            "shipper_country": ship.shipper_country,
            "consignee_name": ship.consignee_name or (linked_tracking.counterpart_name if linked_tracking else None),
            "consignee_address": ship.consignee_address,
            "consignee_city": ship.consignee_city,
            "consignee_country": ship.consignee_country,
            "pieces": ship.pieces,
            "weight_kg": float(ship.weight_kg) if ship.weight_kg else None,
            "weight_lbs": float(ship.weight_lbs) if ship.weight_lbs else None,
            "service_type": ship.service_type,
            "description": ship.description,
            "total_fret_usd": float(ship.total_fret_usd) if ship.total_fret_usd else 0,
            "total_fret_eur": float(ship.total_fret_eur) if ship.total_fret_eur else 0,
            "total_fddq_eur": float(ship.total_fddq_eur) if ship.total_fddq_eur else 0,
            "total_cost_eur": float(ship.total_cost_eur) if ship.total_cost_eur else 0,
            "quote_amount_usd": float(ship.quote_amount_usd) if ship.quote_amount_usd else (
                float(linked_tracking.quote_amount_usd) if linked_tracking and linked_tracking.quote_amount_usd else None
            ),
            "fret_status": ship.fret_status,
            "fddq_status": ship.fddq_status,
            "tracking_status": linked_tracking.tracking_status if linked_tracking else None,
            "tracking_status_detail": linked_tracking.tracking_status_detail if linked_tracking else None,
            "estimated_delivery": linked_tracking.estimated_delivery.isoformat() if linked_tracking and linked_tracking.estimated_delivery else None,
            "actual_delivery": linked_tracking.actual_delivery.isoformat() if linked_tracking and linked_tracking.actual_delivery else None,
            "receipt_pdf_path": linked_tracking.receipt_pdf_path if linked_tracking else None,
            "fret_costs": [
                {
                    "id": c.id,
                    "invoice_number": c.invoice_number,
                    "invoice_date": c.invoice_date.isoformat() if c.invoice_date else None,
                    "amount": float(c.amount) if c.amount else 0,
                    "amount_eur": float(c.amount_eur) if c.amount_eur else 0,
                    "currency": c.currency,
                    "status": c.status,
                    "is_credit_note": c.invoice_number.startswith("RDHL") if c.invoice_number else False,
                    "is_refunded": c.is_refunded or False,
                    "refunded_by_invoice": c.refunded_by_invoice,
                    "pdf_path": c.pdf_path,
                    "fret_invoice_id": db.query(FretInvoice.id).filter(
                        FretInvoice.invoice_number == c.invoice_number
                    ).scalar(),
                    "ob_document_id": db.query(FretDocument.id).join(
                        AwbEntry, AwbEntry.fret_document_id == FretDocument.id
                    ).filter(
                        AwbEntry.awb_number == ship.awb_number
                    ).limit(1).scalar()
                } for c in fret_costs
            ],
            "fddq_costs": [],  # Outgoing shipments don't have DDQ
        })

    # Sort combined result: tracked without invoice first, then by date
    result.sort(key=lambda x: (
        0 if isinstance(x['id'], str) else 1,  # Tracked first
        x.get('shipment_date') or '1900-01-01'
    ), reverse=True)

    return {
        "shipments": result[:limit],
        "total": len(result),
        "total_invoiced": total_ships,
        "total_tracked_pending": len([r for r in result if isinstance(r['id'], str)]),
        "skip": skip,
        "limit": limit
    }


@router.get("/api/v2/shipments/{shipment_id}")
async def get_shipment_detail(shipment_id: int, db: Session = Depends(get_db)):
    """Get detailed shipment info."""
    ship = db.query(Shipment).filter(Shipment.id == shipment_id).first()
    if not ship:
        raise HTTPException(status_code=404, detail="Shipment not found")

    costs = db.query(ShipmentCost).filter(ShipmentCost.shipment_id == ship.id).all()
    notes = db.query(ShipmentNote).filter(ShipmentNote.shipment_id == ship.id).order_by(desc(ShipmentNote.created_at)).all()

    return {
        "id": ship.id,
        "awb_number": ship.awb_number,
        "custom_name": ship.custom_name,
        "shipment_date": ship.shipment_date.isoformat() if ship.shipment_date else None,
        "origin": ship.origin,
        "destination": ship.destination,
        "shipper": {
            "name": ship.shipper_name,
            "address": ship.shipper_address,
            "city": ship.shipper_city,
            "country": ship.shipper_country
        },
        "consignee": {
            "name": ship.consignee_name,
            "address": ship.consignee_address,
            "city": ship.consignee_city,
            "country": ship.consignee_country
        },
        "pieces": ship.pieces,
        "weight_kg": float(ship.weight_kg) if ship.weight_kg else None,
        "weight_lbs": float(ship.weight_lbs) if ship.weight_lbs else None,
        "service_type": ship.service_type,
        "description": ship.description,
        "totals": {
            "fret_usd": float(ship.total_fret_usd) if ship.total_fret_usd else 0,
            "fret_eur": float(ship.total_fret_eur) if ship.total_fret_eur else 0,
            "fddq_eur": float(ship.total_fddq_eur) if ship.total_fddq_eur else 0,
            "total_eur": float(ship.total_cost_eur) if ship.total_cost_eur else 0,
        },
        "fret_status": ship.fret_status,
        "fddq_status": ship.fddq_status,
        "costs": [
            {
                "id": c.id,
                "type": c.cost_type,
                "invoice_number": c.invoice_number,
                "invoice_date": c.invoice_date.isoformat() if c.invoice_date else None,
                "due_date": c.due_date.isoformat() if c.due_date else None,
                "amount": float(c.amount) if c.amount else 0,
                "currency": c.currency,
                "amount_eur": float(c.amount_eur) if c.amount_eur else 0,
                "exchange_rate": float(c.exchange_rate) if c.exchange_rate else None,
                "status": c.status,
                "payment_link": c.payment_link,
                "source_document": c.source_document,
                "pdf_path": c.pdf_path
            } for c in costs
        ],
        "notes": [
            {
                "id": n.id,
                "content": n.content,
                "created_at": n.created_at.isoformat() if n.created_at else None
            } for n in notes
        ]
    }


class ShipmentUpdateRequest(BaseModel):
    custom_name: Optional[str] = None
    is_ddq_only: Optional[bool] = None


@router.patch("/api/v2/shipments/{shipment_id}")
async def update_shipment(shipment_id: int, data: ShipmentUpdateRequest, db: Session = Depends(get_db)):
    """Update shipment properties (custom name, DDQ-only flag).

    When is_ddq_only is changed, also syncs the standalone flag on related FDDQ invoices.
    """
    ship = db.query(Shipment).filter(Shipment.id == shipment_id).first()
    if not ship:
        raise HTTPException(status_code=404, detail="Shipment not found")

    if data.custom_name is not None:
        ship.custom_name = data.custom_name if data.custom_name.strip() else None

    fddq_invoices_synced = 0
    if data.is_ddq_only is not None:
        ship.is_ddq_only = data.is_ddq_only
        # Sync with corresponding FDDQ invoices via AWB number
        fddq_invoices = db.query(FddqInvoice).filter(FddqInvoice.awb_number == ship.awb_number).all()
        for inv in fddq_invoices:
            inv.standalone = data.is_ddq_only
            fddq_invoices_synced += 1

    db.commit()
    db.refresh(ship)

    return {
        "id": ship.id,
        "awb_number": ship.awb_number,
        "custom_name": ship.custom_name,
        "is_ddq_only": ship.is_ddq_only,
        "fddq_invoices_synced": fddq_invoices_synced
    }


@router.delete("/api/v2/shipments/{shipment_id}")
async def delete_shipment(shipment_id: int, db: Session = Depends(get_db)):
    """Delete a shipment and its associated notes.

    Note: This only deletes the shipment record. Associated invoices
    (FretInvoice, FddqInvoice) are NOT deleted as they represent
    actual financial documents.
    """
    ship = db.query(Shipment).filter(Shipment.id == shipment_id).first()
    if not ship:
        raise HTTPException(status_code=404, detail="Shipment not found")

    awb_number = ship.awb_number

    # Delete associated notes first
    db.query(ShipmentNote).filter(ShipmentNote.shipment_id == shipment_id).delete()

    # Delete the shipment
    db.delete(ship)
    db.commit()

    return {"status": "deleted", "id": shipment_id, "awb_number": awb_number}


class ShipmentNoteRequest(BaseModel):
    content: str


@router.post("/api/v2/shipments/{shipment_id}/notes")
async def add_shipment_note(shipment_id: int, data: ShipmentNoteRequest, db: Session = Depends(get_db)):
    """Add a note to a shipment."""
    ship = db.query(Shipment).filter(Shipment.id == shipment_id).first()
    if not ship:
        raise HTTPException(status_code=404, detail="Shipment not found")

    note = ShipmentNote(
        shipment_id=shipment_id,
        content=data.content.strip()
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat()
    }


@router.delete("/api/v2/shipments/{shipment_id}/notes/{note_id}")
async def delete_shipment_note(shipment_id: int, note_id: int, db: Session = Depends(get_db)):
    """Delete a note from a shipment."""
    note = db.query(ShipmentNote).filter(
        ShipmentNote.id == note_id,
        ShipmentNote.shipment_id == shipment_id
    ).first()

    if not note:
        raise HTTPException(status_code=404, detail="Note not found")

    db.delete(note)
    db.commit()

    return {"status": "deleted", "id": note_id}
