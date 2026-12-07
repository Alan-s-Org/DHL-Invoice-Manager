"""API routes: tracking."""
import os
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Request, UploadFile, File, Form
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, desc
import uuid

from ..database import get_db, SessionLocal, icontains
from ..models import (
    User,
    FretInvoice, FddqInvoice, Shipment, TrackedShipment, TrackingEvent
)
from ..dhl_tracking import tracking_service, DHLTrackingError, DHLRateLimitError, SHIP24_API_KEY
from ..pdf_parser import PdfParser
from ..auth import (
    is_multi_tenant_mode,
    get_current_user,
)
from pydantic import BaseModel

from ..common import (
    logger,
)

router = APIRouter()


# ============== Tracking API ==============

class CreateTrackedShipmentRequest(BaseModel):
    awb_number: str
    shipment_type: str  # 'incoming' or 'outgoing'
    label: Optional[str] = None
    counterpart_name: Optional[str] = None
    quote_amount_usd: Optional[float] = None


class UpdateTrackedShipmentRequest(BaseModel):
    label: Optional[str] = None
    counterpart_name: Optional[str] = None
    quote_amount_usd: Optional[float] = None
    is_active: Optional[bool] = None
    shipment_type: Optional[str] = None  # incoming or outgoing


@router.get("/api/tracking")
async def list_tracked_shipments(
    request: Request,
    shipment_type: Optional[str] = Query(None, description="Filter by type: incoming, outgoing"),
    status: Optional[str] = Query(None, description="Filter by tracking status"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    search: Optional[str] = Query(None, description="Search AWB, label, or counterpart"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """List all tracked shipments with optional filters."""
    query = db.query(TrackedShipment)

    # Multi-tenant filtering - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    if shipment_type:
        query = query.filter(TrackedShipment.shipment_type == shipment_type)

    if status:
        query = query.filter(TrackedShipment.tracking_status == status)

    if is_active is not None:
        query = query.filter(TrackedShipment.is_active == is_active)

    if search:
        query = query.filter(
            or_(
                icontains(TrackedShipment.awb_number, search),
                icontains(TrackedShipment.label, search),
                icontains(TrackedShipment.counterpart_name, search)
            )
        )

    total = query.count()
    shipments = query.order_by(desc(TrackedShipment.created_at)).offset(skip).limit(limit).all()

    return {
        "total": total,
        "items": [
            {
                "id": s.id,
                "awb_number": s.awb_number,
                "shipment_type": s.shipment_type,
                "label": s.label,
                "counterpart_name": s.counterpart_name,
                "quote_amount_usd": float(s.quote_amount_usd) if s.quote_amount_usd else None,
                "tracking_status": s.tracking_status,
                "tracking_status_detail": s.tracking_status_detail,
                "tracking_location": s.tracking_location,
                "ship_date": s.ship_date.isoformat() if s.ship_date else None,
                "estimated_delivery": s.estimated_delivery.isoformat() if s.estimated_delivery else None,
                "actual_delivery": s.actual_delivery.isoformat() if s.actual_delivery else None,
                "origin": s.origin,
                "origin_city": s.origin_city,
                "destination": s.destination,
                "destination_city": s.destination_city,
                "pieces": s.pieces,
                "weight_kg": float(s.weight_kg) if s.weight_kg else None,
                "weight_lbs": float(s.weight_lbs) if s.weight_lbs else None,
                "service_type": s.service_type,
                "fddq_invoice_id": s.fddq_invoice_id,
                "fret_invoice_id": s.fret_invoice_id,
                "fddq_matched_at": s.fddq_matched_at.isoformat() if s.fddq_matched_at else None,
                "fret_matched_at": s.fret_matched_at.isoformat() if s.fret_matched_at else None,
                "shipment_id": s.shipment_id,
                "last_tracking_check": s.last_tracking_check.isoformat() if s.last_tracking_check else None,
                "tracking_error": s.tracking_error,
                "is_active": s.is_active,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in shipments
        ]
    }


@router.get("/api/tracking/stats")
async def get_tracking_stats(request: Request, db: Session = Depends(get_db)):
    """Get tracking statistics."""
    # Base query with multi-tenant filtering - only show shipments assigned to current user
    base_query = db.query(TrackedShipment)
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            base_query = base_query.filter(TrackedShipment.user_id == user.id)

    total = base_query.count()
    active = base_query.filter(TrackedShipment.is_active == True).count()
    incoming = base_query.filter(TrackedShipment.shipment_type == 'incoming').count()
    outgoing = base_query.filter(TrackedShipment.shipment_type == 'outgoing').count()

    # Status breakdown
    pending = base_query.filter(TrackedShipment.tracking_status == 'pending').count()
    in_transit = base_query.filter(TrackedShipment.tracking_status == 'in_transit').count()
    delivered = base_query.filter(TrackedShipment.tracking_status == 'delivered').count()
    exception = base_query.filter(TrackedShipment.tracking_status == 'exception').count()

    # Invoice matches
    with_fddq = base_query.filter(TrackedShipment.fddq_invoice_id != None).count()
    with_fret = base_query.filter(TrackedShipment.fret_invoice_id != None).count()

    return {
        "total": total,
        "active": active,
        "by_type": {
            "incoming": incoming,
            "outgoing": outgoing,
        },
        "by_status": {
            "pending": pending,
            "in_transit": in_transit,
            "delivered": delivered,
            "exception": exception,
        },
        "invoice_matches": {
            "with_fddq": with_fddq,
            "with_fret": with_fret,
        }
    }


@router.post("/api/tracking")
async def create_tracked_shipment(
    request: Request,
    data: CreateTrackedShipmentRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Add a new AWB to track.

    For incoming shipments (from supplier):
    - Set shipment_type = 'incoming'
    - Set counterpart_name = supplier name

    For outgoing shipments (to customer):
    - Set shipment_type = 'outgoing'
    - Set counterpart_name = customer name
    - Optionally set quote_amount_usd for the quote price
    """
    # Get current user for multi-tenant mode
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    # Validate AWB format
    clean_awb = data.awb_number.strip().replace(" ", "").replace("-", "")
    if not clean_awb.isdigit() or len(clean_awb) != 10:
        raise HTTPException(
            status_code=400,
            detail="Invalid AWB format. Expected 10 digits."
        )

    # Check for duplicate (per user in multi-tenant mode)
    dup_query = db.query(TrackedShipment).filter(
        TrackedShipment.awb_number == clean_awb
    )
    if user_id:
        dup_query = dup_query.filter(TrackedShipment.user_id == user_id)
    existing = dup_query.first()

    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"AWB {clean_awb} is already being tracked."
        )

    # Validate shipment type
    if data.shipment_type not in ('incoming', 'outgoing'):
        raise HTTPException(
            status_code=400,
            detail="shipment_type must be 'incoming' or 'outgoing'"
        )

    # Create tracked shipment
    tracked = TrackedShipment(
        user_id=user_id,
        awb_number=clean_awb,
        shipment_type=data.shipment_type,
        label=data.label.strip() if data.label else None,
        counterpart_name=data.counterpart_name.strip() if data.counterpart_name else None,
        quote_amount_usd=data.quote_amount_usd,
        tracking_status="pending",
    )

    db.add(tracked)
    db.commit()
    db.refresh(tracked)

    # Immediately refresh tracking (synchronous) to get current status
    tracking_result = None
    try:
        tracking_result = await tracking_service.refresh_tracking(db, tracked)
        await tracking_service.match_invoices(db, tracked)
        db.refresh(tracked)
    except Exception as e:
        logger.warning(f"Initial tracking refresh failed for {clean_awb}: {e}")
        # Continue anyway - tracking will be updated later

    # For outgoing shipments, create a corresponding Shipment record
    # This makes it appear in OutgoingShipments with tracking info pre-filled
    if data.shipment_type == 'outgoing':
        # Check if Shipment already exists for this AWB
        existing_shipment = db.query(Shipment).filter(
            Shipment.awb_number == clean_awb
        ).first()

        if not existing_shipment:
            shipment = Shipment(
                awb_number=clean_awb,
                custom_name=data.label.strip() if data.label else None,
                direction='outgoing',
                origin=tracked.origin,
                destination=tracked.destination,
                consignee_name=data.counterpart_name.strip() if data.counterpart_name else None,
                pieces=tracked.pieces,
                weight_kg=tracked.weight_kg,
                weight_lbs=tracked.weight_lbs,
                service_type=tracked.service_type,
                shipment_date=tracked.ship_date,
                quote_amount_usd=data.quote_amount_usd,
                fret_status='pending',  # No FRET invoice yet
            )
            db.add(shipment)
            db.commit()
            db.refresh(shipment)

            # Link tracked shipment to the Shipment record
            tracked.shipment_id = shipment.id
            db.commit()

            logger.info(f"[TRACKING] Created Shipment record for outgoing tracking AWB {clean_awb}")
        else:
            # Link to existing Shipment
            tracked.shipment_id = existing_shipment.id
            db.commit()
            logger.info(f"[TRACKING] Linked tracking to existing Shipment for AWB {clean_awb}")

    return {
        "id": tracked.id,
        "awb_number": tracked.awb_number,
        "shipment_type": tracked.shipment_type,
        "label": tracked.label,
        "counterpart_name": tracked.counterpart_name,
        "quote_amount_usd": float(tracked.quote_amount_usd) if tracked.quote_amount_usd else None,
        "tracking_status": tracked.tracking_status,
        "tracking_status_detail": tracked.tracking_status_detail,
        "tracking_location": tracked.tracking_location,
        "origin": tracked.origin,
        "destination": tracked.destination,
        "estimated_delivery": tracked.estimated_delivery.isoformat() if tracked.estimated_delivery else None,
        "tracking_error": tracked.tracking_error,
        "message": "Shipment added and tracking updated." if not tracked.tracking_error else f"Shipment added. Tracking error: {tracked.tracking_error}"
    }


async def refresh_tracking_task(tracked_shipment_id: int):
    """Background task to refresh tracking and match invoices."""
    db = SessionLocal()
    try:
        tracked = db.query(TrackedShipment).filter(
            TrackedShipment.id == tracked_shipment_id
        ).first()

        if tracked:
            await tracking_service.refresh_tracking(db, tracked)
            await tracking_service.match_invoices(db, tracked)

    except Exception as e:
        logger.error(f"Error refreshing tracking for {tracked_shipment_id}: {e}")
    finally:
        db.close()


@router.get("/api/tracking/{tracking_id}")
async def get_tracked_shipment(request: Request, tracking_id: int, db: Session = Depends(get_db)):
    """Get detailed tracking information for a shipment."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    # Get events sorted by timestamp (most recent first, like Ship24)
    sorted_events = sorted(tracked.events, key=lambda e: e.event_timestamp or datetime.min, reverse=True)
    events = [
        {
            "id": e.id,
            "timestamp": e.event_timestamp.isoformat() if e.event_timestamp else None,
            "status_code": e.status_code,
            "status": e.status,
            "description": e.description,
            "location": e.location,
            "location_code": e.location_code,
        }
        for e in sorted_events
    ]

    # Get linked invoices info
    fddq_info = None
    if tracked.fddq_invoice:
        fddq_info = {
            "id": tracked.fddq_invoice.id,
            "invoice_number": tracked.fddq_invoice.invoice_number,
            "amount": float(tracked.fddq_invoice.amount) if tracked.fddq_invoice.amount else None,
            "status": tracked.fddq_invoice.status,
        }

    fret_info = None
    if tracked.fret_invoice:
        fret_info = {
            "id": tracked.fret_invoice.id,
            "invoice_number": tracked.fret_invoice.invoice_number,
            "amount": float(tracked.fret_invoice.amount) if tracked.fret_invoice.amount else None,
            "status": tracked.fret_invoice.status,
        }

    # Delivery date change log
    date_logs = [
        {
            "id": log.id,
            "previous_date": log.previous_date.isoformat() if log.previous_date else None,
            "new_date": log.new_date.isoformat() if log.new_date else None,
            "source": log.source,
            "recorded_at": log.recorded_at.isoformat() if log.recorded_at else None,
        }
        for log in tracked.delivery_date_logs
    ]

    return {
        "id": tracked.id,
        "awb_number": tracked.awb_number,
        "shipment_type": tracked.shipment_type,
        "label": tracked.label,
        "counterpart_name": tracked.counterpart_name,
        "quote_amount_usd": float(tracked.quote_amount_usd) if tracked.quote_amount_usd else None,
        "tracking_status": tracked.tracking_status,
        "tracking_status_detail": tracked.tracking_status_detail,
        "tracking_location": tracked.tracking_location,
        "ship_date": tracked.ship_date.isoformat() if tracked.ship_date else None,
        "estimated_delivery": tracked.estimated_delivery.isoformat() if tracked.estimated_delivery else None,
        "actual_delivery": tracked.actual_delivery.isoformat() if tracked.actual_delivery else None,
        "origin": tracked.origin,
        "origin_city": tracked.origin_city,
        "destination": tracked.destination,
        "destination_city": tracked.destination_city,
        "pieces": tracked.pieces,
        "weight_kg": float(tracked.weight_kg) if tracked.weight_kg else None,
        "weight_lbs": float(tracked.weight_lbs) if tracked.weight_lbs else None,
        "service_type": tracked.service_type,
        "fddq_invoice": fddq_info,
        "fret_invoice": fret_info,
        "fddq_matched_at": tracked.fddq_matched_at.isoformat() if tracked.fddq_matched_at else None,
        "fret_matched_at": tracked.fret_matched_at.isoformat() if tracked.fret_matched_at else None,
        "shipment_id": tracked.shipment_id,
        "last_tracking_check": tracked.last_tracking_check.isoformat() if tracked.last_tracking_check else None,
        "tracking_error": tracked.tracking_error,
        "is_active": tracked.is_active,
        "created_at": tracked.created_at.isoformat() if tracked.created_at else None,
        "receipt_pdf_path": tracked.receipt_pdf_path,
        "events": events,
        "delivery_date_logs": date_logs,
    }


@router.patch("/api/tracking/{tracking_id}")
async def update_tracked_shipment(
    request: Request,
    tracking_id: int,
    data: UpdateTrackedShipmentRequest,
    db: Session = Depends(get_db)
):
    """Update tracked shipment properties."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    if data.label is not None:
        tracked.label = data.label.strip() if data.label else None

    if data.counterpart_name is not None:
        tracked.counterpart_name = data.counterpart_name.strip() if data.counterpart_name else None

    if data.shipment_type is not None and data.shipment_type in ('incoming', 'outgoing'):
        tracked.shipment_type = data.shipment_type
    if data.quote_amount_usd is not None:
        tracked.quote_amount_usd = data.quote_amount_usd

    if data.is_active is not None:
        tracked.is_active = data.is_active

    db.commit()
    db.refresh(tracked)

    return {
        "id": tracked.id,
        "awb_number": tracked.awb_number,
        "shipment_type": tracked.shipment_type,
        "label": tracked.label,
        "counterpart_name": tracked.counterpart_name,
        "quote_amount_usd": float(tracked.quote_amount_usd) if tracked.quote_amount_usd else None,
        "is_active": tracked.is_active,
    }


@router.delete("/api/tracking/{tracking_id}")
async def delete_tracked_shipment(request: Request, tracking_id: int, db: Session = Depends(get_db)):
    """Remove a tracked shipment."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    awb_number = tracked.awb_number
    db.delete(tracked)
    db.commit()

    return {"status": "deleted", "id": tracking_id, "awb_number": awb_number}


@router.post("/api/tracking/{tracking_id}/refresh")
async def refresh_tracked_shipment(
    request: Request,
    tracking_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Manually refresh tracking information from DHL API."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    # Skip API call for delivered shipments - return cached data
    if tracked.tracking_status == "delivered":
        return {
            "id": tracked.id,
            "awb_number": tracked.awb_number,
            "tracking_status": tracked.tracking_status,
            "tracking_status_detail": tracked.tracking_status_detail,
            "tracking_location": tracked.tracking_location,
            "last_tracking_check": tracked.last_tracking_check.isoformat() if tracked.last_tracking_check else None,
            "tracking_error": None,
            "found": True,
            "matches": {},
            "skipped": True,
            "reason": "Shipment already delivered"
        }

    try:
        result = await tracking_service.refresh_tracking(db, tracked)
        matches = await tracking_service.match_invoices(db, tracked)

        return {
            "id": tracked.id,
            "awb_number": tracked.awb_number,
            "tracking_status": tracked.tracking_status,
            "tracking_status_detail": tracked.tracking_status_detail,
            "tracking_location": tracked.tracking_location,
            "last_tracking_check": tracked.last_tracking_check.isoformat() if tracked.last_tracking_check else None,
            "tracking_error": tracked.tracking_error,
            "found": result.get("found", False),
            "matches": matches,
        }

    except DHLRateLimitError as e:
        raise HTTPException(status_code=429, detail=str(e))

    except DHLTrackingError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.post("/api/tracking/{tracking_id}/receipt")
async def upload_tracking_receipt(
    request: Request,
    tracking_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Upload a DHL receipt PDF for a tracked shipment."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    # Validate file type
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed")

    # Create receipts directory
    receipts_dir = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs")) / "receipts"
    receipts_dir.mkdir(parents=True, exist_ok=True)

    # Generate filename
    filename = f"receipt_{tracked.awb_number}_{tracking_id}.pdf"
    file_path = receipts_dir / filename

    # Delete old file if exists
    if tracked.receipt_pdf_path and Path(tracked.receipt_pdf_path).exists():
        try:
            Path(tracked.receipt_pdf_path).unlink()
        except Exception as e:
            logger.warning(f"Failed to delete old receipt: {e}")

    # Save new file
    try:
        content = await file.read()
        with open(file_path, "wb") as f:
            f.write(content)

        tracked.receipt_pdf_path = str(file_path)
        db.commit()

        return {
            "status": "uploaded",
            "id": tracking_id,
            "awb_number": tracked.awb_number,
            "receipt_pdf_path": str(file_path)
        }
    except Exception as e:
        logger.error(f"Failed to upload receipt: {e}")
        raise HTTPException(status_code=500, detail="Failed to upload file")


@router.delete("/api/tracking/{tracking_id}/receipt")
async def delete_tracking_receipt(
    request: Request,
    tracking_id: int,
    db: Session = Depends(get_db)
):
    """Delete the receipt PDF for a tracked shipment."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    if not tracked.receipt_pdf_path:
        raise HTTPException(status_code=404, detail="No receipt file found")

    # Delete file
    try:
        if Path(tracked.receipt_pdf_path).exists():
            Path(tracked.receipt_pdf_path).unlink()
    except Exception as e:
        logger.warning(f"Failed to delete receipt file: {e}")

    tracked.receipt_pdf_path = None
    db.commit()

    return {"status": "deleted", "id": tracking_id}


@router.post("/api/tracking/import-receipt")
async def import_tracking_from_receipt(
    request: Request,
    file: UploadFile = File(...),
    label: str = Form(None),
    db: Session = Depends(get_db)
):
    """
    Import a DHL shipping receipt PDF and create a tracked outgoing shipment.

    This parses the receipt to extract:
    - AWB number
    - Estimated rate (tarif estimé) - stored as quote_amount_usd
    - Shipping/delivery dates
    - Consignee info (customer)
    - Service type, weight, etc.

    The estimated rate will be compared with the actual FRET invoice
    when it arrives, and a notification will be sent if there's a discrepancy.
    """

    # Get current user for multi-tenant mode
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    # Validate file type
    if not file.filename.lower().endswith('.pdf'):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed")

    # Save file temporarily for parsing
    receipts_dir = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs")) / "receipts"
    receipts_dir.mkdir(parents=True, exist_ok=True)

    # Create a temporary filename
    temp_filename = f"temp_receipt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{file.filename}"
    temp_path = receipts_dir / temp_filename

    try:
        content = await file.read()
        with open(temp_path, "wb") as f:
            f.write(content)

        # Parse the receipt
        receipt_data = PdfParser.parse_shipping_receipt(str(temp_path))

        if not receipt_data.get("awb_number"):
            # Clean up temp file
            temp_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail="Could not extract AWB number from receipt. Please verify it's a valid DHL shipping receipt."
            )

        awb_number = receipt_data["awb_number"]

        # Check for duplicate AWB (per user in multi-tenant mode)
        dup_query = db.query(TrackedShipment).filter(
            TrackedShipment.awb_number == awb_number
        )
        if user_id:
            dup_query = dup_query.filter(TrackedShipment.user_id == user_id)
        existing = dup_query.first()

        if existing:
            # Clean up temp file
            temp_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail=f"AWB {awb_number} is already being tracked (ID: {existing.id})"
            )

        # Rename temp file to final name
        final_filename = f"receipt_{awb_number}.pdf"
        final_path = receipts_dir / final_filename
        temp_path.rename(final_path)

        # Create TrackedShipment with all receipt data
        tracked = TrackedShipment(
            user_id=user_id,
            awb_number=awb_number,
            shipment_type='outgoing',
            label=label.strip() if label else receipt_data.get("description"),
            counterpart_name=receipt_data.get("consignee_name"),
            quote_amount_usd=receipt_data.get("estimated_rate_usd"),
            tracking_status="pending",
            ship_date=receipt_data.get("ship_date"),
            estimated_delivery=receipt_data.get("estimated_delivery"),
            service_type=receipt_data.get("service_type"),
            pieces=receipt_data.get("pieces"),
            weight_kg=receipt_data.get("weight_billable"),
            weight_lbs=receipt_data.get("weight_billable_lbs"),
            receipt_pdf_path=str(final_path),
            # Origin is SBH for outgoing shipments from SBH
            origin='SBH',
            origin_city='ST. BARTHELEMY',
            # Shipper info (us - the sender)
            shipper_name=receipt_data.get("shipper_name"),
            shipper_address=receipt_data.get("shipper_address"),
            shipper_city=receipt_data.get("shipper_city"),
            shipper_country=receipt_data.get("shipper_country"),
            # Consignee info (the customer receiving)
            consignee_name=receipt_data.get("consignee_name"),
            consignee_address=receipt_data.get("consignee_address"),
            consignee_city=receipt_data.get("consignee_city"),
            consignee_country=receipt_data.get("consignee_country"),
            # Destination from parsed country code (e.g., "US" from "United States of America")
            destination=receipt_data.get("consignee_country_code"),
            destination_city=receipt_data.get("consignee_city") or receipt_data.get("consignee_country"),
        )

        db.add(tracked)
        db.commit()
        db.refresh(tracked)

        # Log the initial estimated delivery date from receipt
        if tracked.estimated_delivery:
            from ..models import DeliveryDateLog
            date_log = DeliveryDateLog(
                tracked_shipment_id=tracked.id,
                previous_date=None,
                new_date=tracked.estimated_delivery,
                source='receipt_pdf',
            )
            db.add(date_log)
            db.commit()

        # Create corresponding Shipment record for outgoing
        existing_shipment = db.query(Shipment).filter(
            Shipment.awb_number == awb_number
        ).first()

        if not existing_shipment:
            shipment = Shipment(
                awb_number=awb_number,
                custom_name=tracked.label,
                direction='outgoing',
                # Origin is SBH for outgoing shipments
                origin='SBH',
                # Destination from parsed country code
                destination=receipt_data.get("consignee_country_code"),
                # Shipper info (us)
                shipper_name=receipt_data.get("shipper_name"),
                shipper_address=receipt_data.get("shipper_address"),
                shipper_city=receipt_data.get("shipper_city") or 'ST. BARTHELEMY',
                shipper_country=receipt_data.get("shipper_country") or 'St. Barthelemy',
                # Consignee info (customer)
                consignee_name=receipt_data.get("consignee_name"),
                consignee_address=receipt_data.get("consignee_address"),
                consignee_city=receipt_data.get("consignee_city"),
                consignee_country=receipt_data.get("consignee_country"),
                # Package info
                pieces=receipt_data.get("pieces"),
                weight_kg=receipt_data.get("weight_billable"),
                weight_lbs=receipt_data.get("weight_billable_lbs"),
                service_type=receipt_data.get("service_type"),
                shipment_date=receipt_data.get("ship_date"),
                quote_amount_usd=receipt_data.get("estimated_rate_usd"),
                declared_value_usd=receipt_data.get("declared_value_usd"),
                fret_status='pending',
            )
            db.add(shipment)
            db.commit()
            db.refresh(shipment)

            # Link tracked shipment to Shipment
            tracked.shipment_id = shipment.id
            db.commit()

            logger.info(f"[RECEIPT-IMPORT] Created Shipment and TrackedShipment for AWB {awb_number}")
        else:
            tracked.shipment_id = existing_shipment.id
            # Update shipment with receipt data if not already set
            if not existing_shipment.quote_amount_usd and receipt_data.get("estimated_rate_usd"):
                existing_shipment.quote_amount_usd = receipt_data.get("estimated_rate_usd")
            if not existing_shipment.declared_value_usd and receipt_data.get("declared_value_usd"):
                existing_shipment.declared_value_usd = receipt_data.get("declared_value_usd")
            # Update shipper/consignee info if missing (receipt has more accurate data)
            if not existing_shipment.shipper_name and receipt_data.get("shipper_name"):
                existing_shipment.shipper_name = receipt_data.get("shipper_name")
            if not existing_shipment.shipper_address and receipt_data.get("shipper_address"):
                existing_shipment.shipper_address = receipt_data.get("shipper_address")
            if not existing_shipment.shipper_city:
                existing_shipment.shipper_city = receipt_data.get("shipper_city") or 'ST. BARTHELEMY'
            if not existing_shipment.shipper_country:
                existing_shipment.shipper_country = receipt_data.get("shipper_country") or 'St. Barthelemy'
            if not existing_shipment.consignee_name and receipt_data.get("consignee_name"):
                existing_shipment.consignee_name = receipt_data.get("consignee_name")
            if not existing_shipment.consignee_address and receipt_data.get("consignee_address"):
                existing_shipment.consignee_address = receipt_data.get("consignee_address")
            if not existing_shipment.consignee_city and receipt_data.get("consignee_city"):
                existing_shipment.consignee_city = receipt_data.get("consignee_city")
            if not existing_shipment.consignee_country and receipt_data.get("consignee_country"):
                existing_shipment.consignee_country = receipt_data.get("consignee_country")
            # Set origin if missing
            if not existing_shipment.origin:
                existing_shipment.origin = 'SBH'
            # Set destination from country code if missing
            if not existing_shipment.destination and receipt_data.get("consignee_country_code"):
                existing_shipment.destination = receipt_data.get("consignee_country_code")
            db.commit()
            logger.info(f"[RECEIPT-IMPORT] Linked to existing Shipment for AWB {awb_number}")

        # Try to refresh tracking (get current status from DHL)
        tracking_result = None
        try:
            tracking_result = await tracking_service.refresh_tracking(db, tracked)
            await tracking_service.match_invoices(db, tracked)
            db.refresh(tracked)
        except Exception as e:
            logger.warning(f"[RECEIPT-IMPORT] Initial tracking refresh failed for {awb_number}: {e}")

        return {
            "status": "imported",
            "tracking_id": tracked.id,
            "shipment_id": tracked.shipment_id,
            "awb_number": awb_number,
            "quote_amount_usd": float(receipt_data.get("estimated_rate_usd")) if receipt_data.get("estimated_rate_usd") else None,
            "consignee_name": receipt_data.get("consignee_name"),
            "ship_date": receipt_data.get("ship_date").isoformat() if receipt_data.get("ship_date") else None,
            "estimated_delivery": receipt_data.get("estimated_delivery").isoformat() if receipt_data.get("estimated_delivery") else None,
            "tracking_status": tracked.tracking_status,
            "receipt_data": {
                "declared_value_usd": receipt_data.get("declared_value_usd"),
                "insured_value_usd": receipt_data.get("insured_value_usd"),
                "service_type": receipt_data.get("service_type"),
                "weight_actual_kg": receipt_data.get("weight_actual"),
                "weight_actual_lbs": receipt_data.get("weight_actual_lbs"),
                "weight_volumetric_kg": receipt_data.get("weight_volumetric"),
                "weight_volumetric_lbs": receipt_data.get("weight_volumetric_lbs"),
                "weight_billable_kg": receipt_data.get("weight_billable"),
                "weight_billable_lbs": receipt_data.get("weight_billable_lbs"),
                "pieces": receipt_data.get("pieces"),
                "description": receipt_data.get("description"),
                "incoterm": receipt_data.get("incoterm"),
            },
            "message": "Shipping receipt imported successfully. Estimated rate will be compared with FRET invoice when it arrives."
        }

    except HTTPException:
        raise
    except Exception as e:
        # Clean up temp file on error
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
        logger.error(f"[RECEIPT-IMPORT] Error importing receipt: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to import receipt: {str(e)}")


@router.get("/api/tracking/{tracking_id}/receipt")
async def download_tracking_receipt(
    request: Request,
    tracking_id: int,
    download: bool = Query(False, description="Force download instead of inline view"),
    db: Session = Depends(get_db)
):
    """Download or view the receipt PDF for a tracked shipment."""
    query = db.query(TrackedShipment).filter(TrackedShipment.id == tracking_id)

    # Multi-tenant ownership check - only show shipments assigned to current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    tracked = query.first()

    if not tracked:
        raise HTTPException(status_code=404, detail="Tracked shipment not found")

    if not tracked.receipt_pdf_path:
        raise HTTPException(status_code=404, detail="No receipt file found")

    file_path = Path(tracked.receipt_pdf_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Receipt file not found on disk")

    if download:
        return FileResponse(
            path=str(file_path),
            media_type="application/pdf",
            filename=f"receipt_{tracked.awb_number}.pdf"
        )
    else:
        # Inline viewing - no filename = no Content-Disposition attachment
        return FileResponse(
            path=str(file_path),
            media_type="application/pdf"
        )


@router.post("/api/tracking/refresh-all")
async def refresh_all_tracked_shipments(
    request: Request,
    background_tasks: BackgroundTasks,
    sync: bool = False,
    db: Session = Depends(get_db)
):
    """
    Refresh tracking for all active shipments that are NOT delivered.
    If sync=true, wait for all refreshes to complete and return results.
    If sync=false (default), run in background and return immediately.
    """
    try:
        query = db.query(TrackedShipment).filter(
            TrackedShipment.is_active == True,
            TrackedShipment.tracking_status != "delivered"  # Exclude delivered
        )

        # Multi-tenant filtering - only show shipments assigned to current user
        if is_multi_tenant_mode():
            user = get_current_user(request)
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required")
            query = query.filter(TrackedShipment.user_id == user.id)

        active_shipments = query.all()
        count = len(active_shipments)

        if sync and count > 0:
            # Synchronous refresh - wait for all and return results
            results = []
            for tracked in active_shipments:
                try:
                    result = await tracking_service.refresh_tracking(db, tracked)
                    await tracking_service.match_invoices(db, tracked)
                    results.append({
                        "id": tracked.id,
                        "awb_number": tracked.awb_number,
                        "tracking_status": tracked.tracking_status,
                        "tracking_location": tracked.tracking_location,
                        "found": result.get("found", False) if result else False,
                        "error": result.get("error") if result else None,
                    })
                except Exception as e:
                    logger.error(f"Error refreshing tracking for {tracked.awb_number}: {e}")
                    results.append({
                        "id": tracked.id,
                        "awb_number": tracked.awb_number,
                        "error": str(e),
                    })

            return {
                "message": f"Refreshed {count} shipments",
                "count": count,
                "results": results
            }
        else:
            # Background refresh
            for tracked in active_shipments:
                background_tasks.add_task(refresh_tracking_task, tracked.id)

            return {
                "message": f"Scheduled refresh for {count} active shipments",
                "count": count,
                "results": []
            }
    except HTTPException:
        raise  # Re-raise HTTP exceptions (like 401)
    except Exception as e:
        logger.error(f"Unexpected error in refresh-all: {e}")
        raise HTTPException(status_code=500, detail=f"Erreur lors du rafraichissement: {str(e)}")


@router.post("/api/tracking/assign-user")
async def assign_tracking_user(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Assign user_id to tracked shipments by AWB number.
    Used to fix ownership of shipments that were created without user_id.

    Body: { "awb_numbers": ["1234567890", ...], "user_id": 1 }
    or: { "awb_numbers": ["1234567890", ...], "email": "user@example.com" }
    """
    data = await request.json()
    awb_numbers = data.get("awb_numbers", [])
    target_user_id = data.get("user_id")
    target_email = data.get("email")

    if not awb_numbers:
        raise HTTPException(status_code=400, detail="awb_numbers is required")

    if not target_user_id and not target_email:
        raise HTTPException(status_code=400, detail="user_id or email is required")

    # Resolve user_id from email if needed
    if target_email and not target_user_id:
        user = db.query(User).filter(User.email == target_email).first()
        if not user:
            raise HTTPException(status_code=404, detail=f"User '{target_email}' not found")
        target_user_id = user.id

    # Verify user exists
    user = db.query(User).filter(User.id == target_user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail=f"User with id {target_user_id} not found")

    results = {
        "updated": [],
        "not_found": [],
        "already_assigned": [],
        "user_id": target_user_id,
        "email": user.email
    }

    for awb in awb_numbers:
        awb = str(awb).strip()
        tracked = db.query(TrackedShipment).filter(TrackedShipment.awb_number == awb).first()

        if not tracked:
            results["not_found"].append(awb)
        elif tracked.user_id == target_user_id:
            results["already_assigned"].append(awb)
        else:
            old_user_id = tracked.user_id
            tracked.user_id = target_user_id
            results["updated"].append({
                "awb": awb,
                "old_user_id": old_user_id,
                "new_user_id": target_user_id
            })

    db.commit()

    return results


@router.post("/api/tracking/reparse-receipts")
async def reparse_all_receipts(db: Session = Depends(get_db)):
    """
    Re-parse all existing receipt PDFs to update address and destination data.
    Useful after improving the parser to extract more data from receipts.
    """

    # Find all tracked shipments with a receipt PDF
    shipments_with_receipts = db.query(TrackedShipment).filter(
        TrackedShipment.receipt_pdf_path.isnot(None)
    ).all()

    results = {
        "total": len(shipments_with_receipts),
        "updated": 0,
        "skipped": 0,
        "errors": [],
        "details": []
    }

    for tracked in shipments_with_receipts:
        try:
            receipt_path = Path(tracked.receipt_pdf_path)
            if not receipt_path.exists():
                results["skipped"] += 1
                results["details"].append({
                    "awb": tracked.awb_number,
                    "status": "skipped",
                    "reason": "File not found"
                })
                continue

            # Re-parse the receipt
            receipt_data = PdfParser.parse_shipping_receipt(str(receipt_path))

            if not receipt_data.get("awb_number"):
                results["skipped"] += 1
                results["details"].append({
                    "awb": tracked.awb_number,
                    "status": "skipped",
                    "reason": "Could not parse AWB"
                })
                continue

            # Track what was updated
            updates = []

            # Update destination from country code
            if receipt_data.get("consignee_country_code") and not tracked.destination:
                tracked.destination = receipt_data["consignee_country_code"]
                updates.append(f"destination={receipt_data['consignee_country_code']}")

            # Update consignee address if we have better data
            if receipt_data.get("consignee_address"):
                old_addr = tracked.consignee_address
                new_addr = receipt_data["consignee_address"]
                # Only update if new address has more info (contains |)
                if not old_addr or ("|" in new_addr and "|" not in (old_addr or "")):
                    tracked.consignee_address = new_addr
                    updates.append(f"address updated")

            # Update consignee city if missing
            if receipt_data.get("consignee_city") and not tracked.consignee_city:
                tracked.consignee_city = receipt_data["consignee_city"]
                updates.append(f"city={receipt_data['consignee_city']}")

            # Update destination_city if missing
            if receipt_data.get("consignee_city") and not tracked.destination_city:
                tracked.destination_city = receipt_data["consignee_city"]

            # Update consignee country if missing
            if receipt_data.get("consignee_country") and not tracked.consignee_country:
                tracked.consignee_country = receipt_data["consignee_country"]
                updates.append(f"country={receipt_data['consignee_country']}")

            # Update weight_lbs (always update from receipt as source of truth)
            if receipt_data.get("weight_billable_lbs"):
                old_lbs = tracked.weight_lbs
                tracked.weight_lbs = receipt_data["weight_billable_lbs"]
                if old_lbs != receipt_data["weight_billable_lbs"]:
                    updates.append(f"weight_lbs={receipt_data['weight_billable_lbs']}")

            # Update weight_kg from billable weight
            if receipt_data.get("weight_billable"):
                old_kg = tracked.weight_kg
                tracked.weight_kg = receipt_data["weight_billable"]
                if old_kg != receipt_data["weight_billable"]:
                    updates.append(f"weight_kg={receipt_data['weight_billable']}")

            # Update quote_amount_usd from estimated rate
            if receipt_data.get("estimated_rate_usd"):
                old_quote = tracked.quote_amount_usd
                tracked.quote_amount_usd = receipt_data["estimated_rate_usd"]
                if old_quote != receipt_data["estimated_rate_usd"]:
                    updates.append(f"quote={receipt_data['estimated_rate_usd']}USD")

            # Also update the linked Shipment if exists
            if tracked.shipment_id:
                shipment = db.query(Shipment).filter(Shipment.id == tracked.shipment_id).first()
                if shipment:
                    if receipt_data.get("consignee_country_code") and not shipment.destination:
                        shipment.destination = receipt_data["consignee_country_code"]
                    if receipt_data.get("consignee_address"):
                        old_addr = shipment.consignee_address
                        new_addr = receipt_data["consignee_address"]
                        if not old_addr or ("|" in new_addr and "|" not in (old_addr or "")):
                            shipment.consignee_address = new_addr
                    if receipt_data.get("consignee_city") and not shipment.consignee_city:
                        shipment.consignee_city = receipt_data["consignee_city"]
                    if receipt_data.get("consignee_country") and not shipment.consignee_country:
                        shipment.consignee_country = receipt_data["consignee_country"]
                    # Update weight_lbs
                    if receipt_data.get("weight_billable_lbs"):
                        shipment.weight_lbs = receipt_data["weight_billable_lbs"]
                    # Update weight_kg
                    if receipt_data.get("weight_billable"):
                        shipment.weight_kg = receipt_data["weight_billable"]
                    # Update quote_amount_usd
                    if receipt_data.get("estimated_rate_usd"):
                        shipment.quote_amount_usd = receipt_data["estimated_rate_usd"]

            if updates:
                results["updated"] += 1
                results["details"].append({
                    "awb": tracked.awb_number,
                    "status": "updated",
                    "changes": updates
                })
            else:
                results["skipped"] += 1
                results["details"].append({
                    "awb": tracked.awb_number,
                    "status": "skipped",
                    "reason": "No new data to update"
                })

        except Exception as e:
            logger.error(f"[REPARSE] Error re-parsing receipt for {tracked.awb_number}: {e}")
            results["errors"].append({
                "awb": tracked.awb_number,
                "error": str(e)
            })

    db.commit()

    return {
        "message": f"Re-parsed {results['total']} receipts: {results['updated']} updated, {results['skipped']} skipped, {len(results['errors'])} errors",
        **results
    }


@router.post("/api/tracking/match-invoices")
async def match_tracked_with_invoices(request: Request, db: Session = Depends(get_db)):
    """
    Manually trigger invoice matching for all active tracked shipments.
    Useful after running a sync to associate new invoices.
    """
    query = db.query(TrackedShipment).filter(TrackedShipment.is_active == True)

    # Multi-tenant filtering - only show shipments assigned to current user
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id
            query = query.filter(TrackedShipment.user_id == user.id)

    active_shipments = query.all()

    results = {
        "total": len(active_shipments),
        "fddq_matched": 0,
        "fret_matched": 0,
        "shipments_linked": 0,
        "details": []
    }

    for tracked in active_shipments:
        matches = await tracking_service.match_invoices(db, tracked)
        if matches.get("fddq_matched"):
            results["fddq_matched"] += 1
        if matches.get("fret_matched"):
            results["fret_matched"] += 1
        if matches.get("shipment_linked"):
            results["shipments_linked"] += 1

        if any(matches.values()):
            results["details"].append({
                "awb_number": tracked.awb_number,
                "matches": matches
            })

    # Auto-cleanup old matched shipments (24h after FDDQ match, filtered by user)
    cleanup_result = cleanup_old_matched_shipments(db, user_id=user_id)
    results["cleanup"] = cleanup_result

    return results


def cleanup_old_matched_shipments(db: Session, hours: int = 24, user_id: int = None) -> dict:
    """
    Delete tracked shipments that have been matched with FDDQ invoice
    for more than the specified hours (default 24h).

    Once a shipment is matched with FDDQ, it means it arrived and has been
    invoiced, so there's no need to keep tracking it.

    Args:
        db: Database session
        hours: Hours after FDDQ match before cleanup (default 24)
        user_id: If provided, only clean up shipments for this user (multi-tenant)
    """

    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=hours)

    # Find shipments matched more than 24h ago - only show shipments assigned to current user
    query = db.query(TrackedShipment).filter(
        TrackedShipment.fddq_matched_at != None,
        TrackedShipment.fddq_matched_at < cutoff_time
    )
    if user_id:
        query = query.filter(TrackedShipment.user_id == user_id)
    old_matched = query.all()

    deleted_count = 0
    deleted_awbs = []

    for shipment in old_matched:
        deleted_awbs.append(shipment.awb_number)
        # Delete associated tracking events first
        db.query(TrackingEvent).filter(
            TrackingEvent.tracked_shipment_id == shipment.id
        ).delete()
        db.delete(shipment)
        deleted_count += 1

    if deleted_count > 0:
        db.commit()
        print(f"Cleanup: Deleted {deleted_count} old matched shipments: {deleted_awbs}")

    return {
        "deleted_count": deleted_count,
        "deleted_awbs": deleted_awbs
    }


@router.post("/api/tracking/cleanup")
async def cleanup_old_shipments(
    request: Request,
    hours: int = 24,
    db: Session = Depends(get_db)
):
    """
    Manually trigger cleanup of tracked shipments that have been
    matched with FDDQ invoice for more than the specified hours.

    Default is 24 hours. Once matched with FDDQ, the shipment has arrived
    and been invoiced, so tracking is no longer needed.
    """
    # Multi-tenant filtering
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    result = cleanup_old_matched_shipments(db, hours, user_id=user_id)
    return {
        "message": f"Cleanup completed: {result['deleted_count']} shipments removed",
        **result
    }


@router.post("/api/tracking/cleanup-delivered")
async def cleanup_delivered_shipments(
    request: Request,
    hours: int = 48,
    db: Session = Depends(get_db)
):
    """
    Cleanup tracked shipments that have been delivered for more than the specified hours.
    Also unsubscribes from Ship24 trackers to free up quota.

    Default is 48 hours after delivery.
    """

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    query = db.query(TrackedShipment).filter(
        TrackedShipment.tracking_status == "delivered",
        TrackedShipment.actual_delivery.isnot(None),
        TrackedShipment.actual_delivery < cutoff
    )

    # Multi-tenant filtering
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(TrackedShipment.user_id == user.id)

    old_delivered = query.all()

    deleted_count = 0
    deleted_awbs = []
    unsubscribed_count = 0

    # Try to unsubscribe from Ship24 for each tracker
    if SHIP24_API_KEY:
        from ..dhl_tracking import Ship24TrackingClient
        ship24_client = Ship24TrackingClient()

        for tracked in old_delivered:
            if tracked.ship24_tracker_id:
                try:
                    success = await ship24_client.unsubscribe_tracker(tracked.ship24_tracker_id)
                    if success:
                        unsubscribed_count += 1
                except Exception as e:
                    logger.warning(f"Failed to unsubscribe Ship24 tracker {tracked.ship24_tracker_id}: {e}")

    # Delete the shipments
    for tracked in old_delivered:
        deleted_awbs.append(tracked.awb_number)
        db.delete(tracked)
        deleted_count += 1

    db.commit()

    return {
        "message": f"Cleanup completed: {deleted_count} delivered shipments removed",
        "deleted_count": deleted_count,
        "deleted_awbs": deleted_awbs,
        "unsubscribed_from_ship24": unsubscribed_count,
        "hours_threshold": hours
    }


@router.post("/api/invoices/deduplicate")
async def deduplicate_invoices(
    request: Request,
    invoice_type: str = Query(None, description="Filter by type: fret, fddq, or both (default)"),
    dry_run: bool = Query(True, description="If true, only show what would be deleted without actually deleting"),
    db: Session = Depends(get_db)
):
    """
    Find and remove duplicate invoices (same invoice_number).
    Keeps the invoice with the most complete data (has PDF, AWB, amount, etc).
    If tied, keeps the oldest one (lowest ID).

    This fixes issues caused by the multi-tenant sync bug where user_id wasn't
    properly set, allowing duplicate invoices to be created.
    """

    # Multi-tenant filtering
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    results = {
        "dry_run": dry_run,
        "fret": {"duplicates_found": 0, "deleted": 0, "details": []},
        "fddq": {"duplicates_found": 0, "deleted": 0, "details": []}
    }

    # Process FRET invoices
    if invoice_type in (None, "fret"):
        # Find invoice_numbers that appear more than once
        fret_query = db.query(
            FretInvoice.invoice_number,
            func.count(FretInvoice.id).label("count")
        ).group_by(FretInvoice.invoice_number).having(func.count(FretInvoice.id) > 1)

        if user_id is not None:
            fret_query = fret_query.filter(FretInvoice.user_id == user_id)

        fret_duplicates = fret_query.all()

        for inv_number, count in fret_duplicates:
            results["fret"]["duplicates_found"] += count - 1  # count - 1 = duplicates

            # Get all invoices with this number, ordered to prefer the best one first
            invoices_query = db.query(FretInvoice).filter(
                FretInvoice.invoice_number == inv_number
            )
            if user_id is not None:
                invoices_query = invoices_query.filter(FretInvoice.user_id == user_id)

            invoices = invoices_query.order_by(
                # Prefer ones with PDF (NULLS LAST makes non-null come first)
                FretInvoice.pdf_path.is_(None).asc(),
                # Then prefer ones with amount
                FretInvoice.amount.is_(None).asc(),
                # Then oldest (lowest ID)
                FretInvoice.id.asc()
            ).all()

            # Keep first one, delete rest
            keep = invoices[0]
            to_delete = invoices[1:]

            results["fret"]["details"].append({
                "invoice_number": inv_number,
                "total_copies": count,
                "keeping_id": keep.id,
                "deleting_ids": [inv.id for inv in to_delete]
            })

            if not dry_run:
                for inv in to_delete:
                    db.delete(inv)
                results["fret"]["deleted"] += len(to_delete)

    # Process FDDQ invoices
    if invoice_type in (None, "fddq"):
        fddq_query = db.query(
            FddqInvoice.invoice_number,
            func.count(FddqInvoice.id).label("count")
        ).group_by(FddqInvoice.invoice_number).having(func.count(FddqInvoice.id) > 1)

        if user_id is not None:
            fddq_query = fddq_query.filter(FddqInvoice.user_id == user_id)

        fddq_duplicates = fddq_query.all()

        for inv_number, count in fddq_duplicates:
            results["fddq"]["duplicates_found"] += count - 1

            invoices_query = db.query(FddqInvoice).filter(
                FddqInvoice.invoice_number == inv_number
            )
            if user_id is not None:
                invoices_query = invoices_query.filter(FddqInvoice.user_id == user_id)

            invoices = invoices_query.order_by(
                # Prefer ones with PDF
                FddqInvoice.pdf_path.is_(None).asc(),
                # Then prefer ones with AWB
                FddqInvoice.awb_number.is_(None).asc(),
                # Then prefer ones with amount
                FddqInvoice.amount.is_(None).asc(),
                # Then oldest
                FddqInvoice.id.asc()
            ).all()

            keep = invoices[0]
            to_delete = invoices[1:]

            results["fddq"]["details"].append({
                "invoice_number": inv_number,
                "total_copies": count,
                "keeping_id": keep.id,
                "deleting_ids": [inv.id for inv in to_delete]
            })

            if not dry_run:
                for inv in to_delete:
                    db.delete(inv)
                results["fddq"]["deleted"] += len(to_delete)

    if not dry_run:
        db.commit()

    total_duplicates = results["fret"]["duplicates_found"] + results["fddq"]["duplicates_found"]
    total_deleted = results["fret"]["deleted"] + results["fddq"]["deleted"]

    if dry_run:
        results["message"] = f"Found {total_duplicates} duplicate invoices. Run with dry_run=false to delete them."
    else:
        results["message"] = f"Deleted {total_deleted} duplicate invoices."

    return results


# ============== Ship24 Webhooks ==============

# Ship24 webhook secret - set this in your .env file
# Get it from your Ship24 dashboard: https://dashboard.ship24.com/integrations
SHIP24_WEBHOOK_SECRET = os.getenv("SHIP24_WEBHOOK_SECRET", "")


@router.post("/api/webhooks/ship24")
async def ship24_webhook(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Receive tracking updates from Ship24 webhooks.

    Ship24 pushes tracking updates automatically when new events are detected.
    This eliminates the need for polling and provides near real-time updates.

    Configure your webhook URL in Ship24 dashboard:
    https://dashboard.ship24.com/integrations

    Set SHIP24_WEBHOOK_SECRET in .env to validate incoming webhooks.
    """
    # Validate webhook secret if configured
    if SHIP24_WEBHOOK_SECRET:
        auth_header = request.headers.get("Authorization", "")
        # Ship24 sends: "Bearer <secret>" or just "<secret>"
        provided_secret = auth_header.replace("Bearer ", "").strip()

        if provided_secret != SHIP24_WEBHOOK_SECRET:
            logger.warning(f"Ship24 webhook rejected: invalid secret")
            raise HTTPException(status_code=401, detail="Invalid webhook secret")

    try:
        # Parse webhook payload
        payload = await request.json()
        logger.info(f"Received Ship24 webhook with {len(payload.get('trackings', []))} tracking(s)")

        # Process the webhook
        result = await tracking_service.process_webhook(db, payload)

        # Log results
        if result["updates"]:
            for update in result["updates"]:
                logger.info(
                    f"Ship24 webhook updated AWB {update['awb_number']}: "
                    f"{update['old_status']} -> {update['new_status']}"
                )

        return {
            "status": "ok",
            "processed": result["processed"],
            "not_found": result["not_found"],
            "updates": result["updates"]
        }

    except json.JSONDecodeError:
        logger.error("Ship24 webhook: invalid JSON payload")
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    except Exception as e:
        logger.error(f"Ship24 webhook error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/webhooks/ship24/config")
async def get_ship24_webhook_config(request: Request):
    """
    Get Ship24 webhook configuration info.

    Returns the webhook URL to configure in Ship24 dashboard
    and the status of the webhook secret.
    """
    # Get the base URL from the request
    base_url = str(request.base_url).rstrip("/")
    webhook_url = f"{base_url}/api/webhooks/ship24"

    return {
        "webhook_url": webhook_url,
        "secret_configured": bool(SHIP24_WEBHOOK_SECRET),
        "ship24_api_configured": bool(SHIP24_API_KEY),
        "instructions": {
            "step1": "Go to https://dashboard.ship24.com/integrations",
            "step2": f"Set Webhook URL to: {webhook_url}",
            "step3": "Copy the Webhook Secret from Ship24",
            "step4": "Add SHIP24_WEBHOOK_SECRET=<secret> to your .env file",
            "step5": "Restart the server to apply changes"
        }
    }


@router.post("/api/webhooks/ship24/test")
async def test_ship24_webhook(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Test the Ship24 webhook endpoint with a sample payload.

    This simulates receiving a webhook to verify your setup works.
    """
    # Sample Ship24 webhook payload structure
    test_payload = {
        "trackings": [
            {
                "metadata": {
                    "generatedAt": datetime.now(timezone.utc).isoformat() + "Z",
                    "messageId": "test-" + str(uuid.uuid4())
                },
                "tracker": {
                    "trackerId": "test-tracker-id",
                    "trackingNumber": "TEST123456"
                },
                "shipment": {
                    "shipmentId": "test-shipment-id",
                    "origin": {"city": "Paris", "country": "France", "countryCode": "FR"},
                    "destination": {"city": "Gustavia", "country": "Saint Barthelemy", "countryCode": "BL"}
                },
                "events": [
                    {
                        "eventId": "test-event-" + str(uuid.uuid4()),
                        "status": "Test webhook received successfully",
                        "occurrenceDatetime": datetime.now(timezone.utc).isoformat(),
                        "statusCode": "test",
                        "statusCategory": "test",
                        "statusMilestone": "in_transit",
                        "location": {
                            "city": "Test City",
                            "country": "Test Country",
                            "countryCode": "XX"
                        }
                    }
                ]
            }
        ]
    }

    logger.info("Processing test Ship24 webhook")
    result = await tracking_service.process_webhook(db, test_payload)

    return {
        "status": "ok",
        "message": "Test webhook processed successfully",
        "note": "Since TEST123456 is not a real tracked shipment, it was marked as not_found",
        "result": result
    }
