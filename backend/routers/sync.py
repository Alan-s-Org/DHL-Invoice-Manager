"""API routes: sync."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import desc

from ..database import get_db, SessionLocal
from ..models import (
    User,
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, SyncLog, PaymentProof, Shipment, ShipmentCost, SyncTask
)
from ..matcher import InvoiceMatcher
from ..push_notification import push_service
from ..exchange_rate import usd_to_eur, get_cached_rate
from ..sync_manager import sync_manager, SyncProgress, SyncPhase
from ..auth import (
    is_multi_tenant_mode,
    get_current_user,
)
from pydantic import BaseModel

from ..common import (
    ensure_timezone_aware,
    logger,
    DEFAULT_CONSIGNEE_NAME,
    DEFAULT_CONSIGNEE_ADDRESS,
    determine_shipment_direction,
    save_setting_to_db,
)

router = APIRouter()


# ============== Sync Endpoints ==============

@router.post("/api/sync")
async def sync_invoices(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Synchronize invoices from Odoo.

    This endpoint triggers a background sync that:
    1. Fetches invoices from Odoo portal
    2. Downloads PDFs
    3. Parses documents for AWB extraction
    4. Runs matching algorithm
    """
    # Check if already syncing
    if sync_manager.is_syncing():
        current = sync_manager.get_current_sync()
        return {
            "status": "already_running",
            "sync_id": current.sync_id if current else None,
            "message": "Sync already in progress"
        }

    # Get user credentials for multi-tenant mode
    odoo_username = None
    odoo_password = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
            if not odoo_password:
                raise HTTPException(status_code=400, detail="Unable to decrypt Odoo credentials")

    # Create sync log
    sync_log = SyncLog(status="in_progress")
    db.add(sync_log)
    db.commit()
    db.refresh(sync_log)

    # Get user_id for multi-tenant mode
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    # Run API sync in background
    asyncio.create_task(run_api_sync_task(sync_log.id, odoo_username, odoo_password, user_id))

    return {
        "status": "started",
        "sync_id": sync_log.id,
        "mode": "api",
        "message": "Sync started (API mode)"
    }


@router.post("/api/sync/match-parse")
async def sync_match_parse(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Run matching and parsing on existing data.
    Does not fetch new invoices from Odoo.
    """
    if sync_manager.is_syncing():
        current = sync_manager.get_current_sync()
        return {
            "status": "already_running",
            "sync_id": current.sync_id if current else None,
            "message": "Sync already in progress"
        }

    sync_log = SyncLog(status="in_progress")
    db.add(sync_log)
    db.commit()
    db.refresh(sync_log)

    # Get user_id for multi-tenant mode
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    asyncio.create_task(run_match_parse_task(sync_log.id, user_id))

    return {
        "status": "started",
        "sync_id": sync_log.id,
        "message": "Match/Parse started"
    }


@router.get("/api/sync/stream/{sync_id}")
async def sync_stream(sync_id: int, request: Request):
    """SSE endpoint for real-time sync progress updates."""
    async def event_generator():
        queue = sync_manager.subscribe(sync_id)
        try:
            # Send initial connection event
            yield f"data: {json.dumps({'type': 'connected', 'sync_id': sync_id})}\n\n"

            while True:
                # Check if client disconnected
                if await request.is_disconnected():
                    break

                try:
                    # Wait for updates with timeout
                    data = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {data}\n\n"

                    # Check if sync completed
                    parsed = json.loads(data)
                    if parsed.get("phase") in ["completed", "error"]:
                        break

                except asyncio.TimeoutError:
                    # Send keepalive
                    yield f": keepalive\n\n"

        finally:
            sync_manager.unsubscribe(queue, sync_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/api/sync/events")
async def sync_events(request: Request):
    """SSE endpoint for global sync events and notifications."""
    async def event_generator():
        queue = sync_manager.subscribe(None)  # Global subscription
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"

            while True:
                if await request.is_disconnected():
                    break

                try:
                    data = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield f": keepalive\n\n"

        finally:
            sync_manager.unsubscribe(queue, None)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/api/sync/auto-config")
def get_auto_sync_config():
    """Get auto-sync configuration."""
    return sync_manager.get_auto_sync_config()


class AutoSyncConfigRequest(BaseModel):
    enabled: bool
    interval_minutes: int = 15


@router.post("/api/sync/auto-config")
def set_auto_sync_config(config: AutoSyncConfigRequest):
    """Configure auto-sync and persist to database."""
    sync_manager.set_auto_sync(config.enabled, config.interval_minutes)
    # Persist to database
    save_setting_to_db("auto_sync_enabled", "true" if config.enabled else "false")
    save_setting_to_db("auto_sync_interval_minutes", str(config.interval_minutes))
    return sync_manager.get_auto_sync_config()


# ============== AUTO-TRACKING REFRESH CONFIG ==============

@router.get("/api/tracking/auto-config")
def get_auto_tracking_config():
    """Get auto-tracking refresh configuration."""
    return sync_manager.get_auto_tracking_config()


class AutoTrackingConfigRequest(BaseModel):
    enabled: bool
    interval_minutes: int = 60


@router.post("/api/tracking/auto-config")
def set_auto_tracking_config(config: AutoTrackingConfigRequest, db: Session = Depends(get_db)):
    """Configure auto-tracking refresh and persist to database."""
    sync_manager.set_auto_tracking(config.enabled, config.interval_minutes)
    # Persist to database
    save_setting_to_db("auto_tracking_enabled", "true" if config.enabled else "false")
    save_setting_to_db("auto_tracking_interval_minutes", str(config.interval_minutes))
    return sync_manager.get_auto_tracking_config()


@router.get("/api/tracking/api-usage")
def get_api_usage(db: Session = Depends(get_db)):
    """Get API call usage statistics and recommended interval."""
    from ..dhl_tracking import get_api_usage_stats
    return get_api_usage_stats(db)


@router.post("/api/sync/cancel")
async def cancel_sync():
    """Cancel the current running sync."""
    if sync_manager.request_cancel():
        return {"success": True, "message": "Annulation demandée"}
    return {"success": False, "message": "Aucune synchronisation en cours"}


@router.post("/api/sync/reset")
async def reset_sync_state(db: Session = Depends(get_db)):
    """Force reset the sync state when it gets stuck."""
    was_syncing = sync_manager.is_syncing()
    sync_manager._current_sync = None
    sync_manager.clear_cancel()

    # Also mark any "running" SyncTask records in DB as cancelled
    stale_tasks = db.query(SyncTask).filter(SyncTask.status == "running").all()
    cancelled_count = 0
    for task in stale_tasks:
        task.status = "cancelled"
        task.phase = "cancelled"
        task.message = "Synchronisation annulée (reset forcé)"
        task.completed_at = datetime.now(timezone.utc)
        cancelled_count += 1
    db.commit()

    return {
        "success": True,
        "was_syncing": was_syncing,
        "db_tasks_cancelled": cancelled_count,
        "message": f"État réinitialisé, {cancelled_count} tâche(s) DB annulée(s)"
    }


async def run_api_sync_task(
    sync_log_id: int,
    odoo_username: str,
    odoo_password: str,
    user_id: int = None,
    since_date=None,
    odoo_url: str = None
):
    """Background task for API-based sync."""
    logger.info(f"[SYNC-TASK] Starting sync task {sync_log_id} for user_id={user_id}")
    from ..api_sync import api_sync_invoices

    db = SessionLocal()
    sync_log = db.query(SyncLog).filter(SyncLog.id == sync_log_id).first()

    # Get user's Odoo URL in multi-tenant mode
    if user_id and not odoo_url:
        user = db.query(User).filter(User.id == user_id).first()
        if user and user.odoo_url:
            odoo_url = user.odoo_url

    # Initialize progress tracker
    progress = SyncProgress(
        sync_id=sync_log_id,
        started_at=datetime.now(timezone.utc).isoformat() + "Z"
    )
    sync_manager._current_sync = progress
    sync_manager._last_sync_time = datetime.now(timezone.utc)

    async def progress_callback(message: str, percent: int, stats: dict, meta: dict = None):
        progress.message = message
        progress.progress_percent = percent
        # Stats
        progress.fret_new = stats.get("fret_new", 0)
        progress.fret_updated = stats.get("fret_updated", 0)
        progress.fret_skipped = stats.get("fret_skipped", 0)
        progress.fddq_new = stats.get("fddq_new", 0)
        progress.fddq_updated = stats.get("fddq_updated", 0)
        progress.fddq_skipped = stats.get("fddq_skipped", 0)
        # Phase and totals from api_sync
        if meta:
            phase_str = meta.get("phase")
            if phase_str:
                try:
                    progress.phase = SyncPhase(phase_str)
                except ValueError:
                    pass
            progress.fret_total = meta.get("fret_total", progress.fret_total)
            progress.fret_processed = meta.get("fret_processed", progress.fret_processed)
            progress.fddq_total = meta.get("fddq_total", progress.fddq_total)
            progress.fddq_processed = meta.get("fddq_processed", progress.fddq_processed)
        # Update time estimate
        if progress.started_at:
            try:
                start_dt = datetime.fromisoformat(progress.started_at.replace("Z", "+00:00"))
                progress.update_time_estimate(start_dt)
            except Exception:
                pass
        await sync_manager.broadcast(sync_log_id, progress.to_dict())

    try:
        stats = await api_sync_invoices(
            db,
            odoo_username,
            odoo_password,
            user_id=user_id,
            since_date=since_date,
            progress_callback=progress_callback,
            odoo_url=odoo_url
        )
        logger.info(f"[API-SYNC] api_sync_invoices completed: {stats.get('fret_new', 0)} new FRET, {stats.get('fddq_new', 0)} new FDDQ")

        # Phase: Parse unparsed OB/IB documents
        progress.phase = SyncPhase.PARSING_DOCUMENTS
        progress.message = "Analyse des documents OB/IB..."
        progress.progress_percent = 85
        await sync_manager.broadcast(sync_log_id, progress.to_dict())

        from ..matcher import InvoiceMatcher
        from ..models import FretDocument

        unparsed_docs = db.query(FretDocument).filter(
            FretDocument.parsed == False,
            FretDocument.pdf_path.isnot(None)
        ).all()
        logger.info(f"[API-SYNC] Found {len(unparsed_docs)} unparsed OB/IB documents")

        if unparsed_docs:
            logger.info(f"[API-SYNC] Parsing {len(unparsed_docs)} unparsed OB/IB documents")
            matcher = InvoiceMatcher(db)
            for doc in unparsed_docs:
                try:
                    matcher.parse_and_store_document(doc)
                except Exception as e:
                    logger.warning(f"[API-SYNC] Failed to parse document {doc.document_name}: {e}")
            stats["documents_parsed"] = len(unparsed_docs)

        # Phase: Create/Update Shipments
        progress.phase = SyncPhase.CREATING_SHIPMENTS
        progress.message = "Création des expéditions..."
        progress.progress_percent = 92
        await sync_manager.broadcast(sync_log_id, progress.to_dict())
        logger.info(f"[API-SYNC] Starting create_shipments_from_data...")

        shipments_created = await create_shipments_from_data(db)
        stats["shipments_created"] = shipments_created
        logger.info(f"[API-SYNC] Created/updated {shipments_created} shipments")

        # Update sync log
        sync_log.status = "success"
        sync_log.completed_at = datetime.now(timezone.utc)
        sync_log.new_fret = stats.get("fret_new", 0)
        sync_log.new_fddq = stats.get("fddq_new", 0)
        sync_log.new_matches = stats.get("matches_created", 0)
        db.commit()

        # Notify about new unpaid invoices if any
        new_unpaid = []
        if stats.get("fret_new", 0) > 0 or stats.get("fddq_new", 0) > 0:
            # Get recently created unpaid invoices (within last 10 minutes)
            recent_cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)

            # FRET unpaid
            recent_fret = db.query(FretInvoice).filter(
                FretInvoice.status.in_(["unpaid", "overdue"]),
                FretInvoice.created_at >= recent_cutoff
            ).all()
            for inv in recent_fret:
                new_unpaid.append({
                    "type": "fret",
                    "id": inv.id,
                    "invoice_number": inv.invoice_number,
                    "amount": float(inv.amount) if inv.amount else 0,
                    "status": inv.status
                })

            # FDDQ unpaid
            recent_fddq = db.query(FddqInvoice).filter(
                FddqInvoice.status.in_(["unpaid", "overdue"]),
                FddqInvoice.created_at >= recent_cutoff
            ).all()
            for inv in recent_fddq:
                new_unpaid.append({
                    "type": "fddq",
                    "id": inv.id,
                    "invoice_number": inv.invoice_number,
                    "amount": float(inv.amount) if inv.amount else 0,
                    "status": inv.status
                })

        # Add to progress and send notification
        progress.new_unpaid_invoices = new_unpaid
        if new_unpaid:
            await sync_manager.notify_new_unpaid(new_unpaid)
            # Send push notification for new invoices
            if push_service.is_configured():
                try:
                    await push_service.notify_new_invoices(db=db, invoices=new_unpaid)
                    logger.info(f"[API-SYNC] Sent push notification for {len(new_unpaid)} new unpaid invoices")
                except Exception as e:
                    logger.warning(f"[API-SYNC] Failed to send push notification for new invoices: {e}")
            logger.info(f"[API-SYNC] Notified about {len(new_unpaid)} new unpaid invoices")

        progress.phase = SyncPhase.COMPLETED
        progress.completed_at = datetime.now(timezone.utc).isoformat() + "Z"
        await sync_manager.broadcast(sync_log_id, progress.to_dict())
        logger.info(f"[SYNC-TASK] Sync task {sync_log_id} completed successfully")

    except Exception as e:
        import traceback
        logger.error(f"[SYNC-TASK] Error in sync task {sync_log_id}: {e}")
        logger.error(f"[SYNC-TASK] Traceback: {traceback.format_exc()}")
        sync_log.status = "error"
        sync_log.error_message = str(e)
        sync_log.completed_at = datetime.now(timezone.utc)
        db.commit()

        progress.phase = SyncPhase.ERROR
        progress.error = str(e)
        await sync_manager.broadcast(sync_log_id, progress.to_dict())

    finally:
        logger.info(f"[SYNC-TASK] Sync task {sync_log_id} finished (cleaning up)")
        sync_manager._current_sync = None
        db.close()


def compute_invoice_status(db: Session, invoice_type: str, invoice_id: int, odoo_status: str) -> str:
    """
    Compute the effective status of an invoice.
    If there's a payment proof uploaded, override to 'paid'.

    Args:
        db: Database session
        invoice_type: 'fret' or 'fddq'
        invoice_id: Invoice ID
        odoo_status: Status from Odoo

    Returns:
        Computed status string
    """
    # Check if there's a payment proof
    has_proof = db.query(PaymentProof).filter(
        PaymentProof.invoice_type == invoice_type,
        PaymentProof.invoice_id == invoice_id
    ).first() is not None

    if has_proof:
        return "paid"

    return odoo_status or "unpaid"


async def create_shipments_from_data(db: Session) -> int:
    """
    Create or update Shipment records from AWB data.
    Aggregates FRET costs from AwbEntry and FDDQ costs from FddqInvoice.
    Returns the number of shipments created/updated.

    NOTE: Exchange rates are taken from individual FretInvoice records (parsed from Antelope PDFs),
    NOT from a generic cached rate. This ensures accurate USD->EUR conversion.
    """
    # Fallback exchange rate only used when no invoice-specific rate is available
    fallback_exchange_rate = get_cached_rate() or 1.10

    # Get all unique AWB numbers from both sources
    awb_from_entries = db.query(AwbEntry.awb_number).distinct().all()
    awb_from_fddq = db.query(FddqInvoice.awb_number).filter(
        FddqInvoice.awb_number.isnot(None)
    ).distinct().all()

    all_awbs = set()
    for (awb,) in awb_from_entries:
        if awb:
            all_awbs.add(awb)
    for (awb,) in awb_from_fddq:
        if awb:
            all_awbs.add(awb)

    shipments_count = 0

    for awb_number in all_awbs:
        # Check if shipment exists
        shipment = db.query(Shipment).filter(Shipment.awb_number == awb_number).first()

        if not shipment:
            shipment = Shipment(awb_number=awb_number)
            db.add(shipment)
            db.flush()
            shipments_count += 1

        # Get AWB entry data (for shipment details)
        awb_entry = db.query(AwbEntry).filter(AwbEntry.awb_number == awb_number).first()

        if awb_entry:
            # Update shipment details from AWB entry
            shipment.shipment_date = awb_entry.shipment_date
            shipment.origin = awb_entry.origin
            shipment.destination = awb_entry.destination
            # Calculate direction based on origin/destination and address content
            shipment.direction = determine_shipment_direction(
                awb_entry.origin, awb_entry.destination,
                awb_entry.shipper_name, awb_entry.shipper_address,
                awb_entry.consignee_name, awb_entry.consignee_address
            )
            # Only update address fields if they have values (preserve existing data)
            if awb_entry.shipper_name:
                shipment.shipper_name = awb_entry.shipper_name
            if awb_entry.shipper_address:
                shipment.shipper_address = awb_entry.shipper_address
            if awb_entry.shipper_city:
                shipment.shipper_city = awb_entry.shipper_city
            if awb_entry.shipper_country:
                shipment.shipper_country = awb_entry.shipper_country
            if awb_entry.consignee_name:
                shipment.consignee_name = awb_entry.consignee_name
            if awb_entry.consignee_address:
                shipment.consignee_address = awb_entry.consignee_address
            if awb_entry.consignee_city:
                shipment.consignee_city = awb_entry.consignee_city
            if awb_entry.consignee_country:
                shipment.consignee_country = awb_entry.consignee_country
            shipment.pieces = awb_entry.pieces
            shipment.weight_kg = awb_entry.weight
            shipment.weight_lbs = awb_entry.weight_lbs
            shipment.service_type = awb_entry.service_type
            shipment.description = awb_entry.description

        # Calculate FRET totals from AWB entries
        # Each entry uses the exchange rate from its associated FretInvoice
        awb_entries = db.query(AwbEntry).filter(AwbEntry.awb_number == awb_number).all()
        total_fret_usd = 0.0
        total_fret_eur = 0.0

        # Create/update FRET costs for each AWB entry with an invoice
        for entry in awb_entries:
            amount_usd = float(entry.total_amount or 0)
            total_fret_usd += amount_usd

            if entry.fret_document and entry.fret_document.fret_invoice:
                fret_inv = entry.fret_document.fret_invoice

                # Use exchange rate from the specific invoice (parsed from Antelope PDF)
                invoice_exchange_rate = float(fret_inv.exchange_rate) if fret_inv.exchange_rate else fallback_exchange_rate

                # Convert USD to EUR using the invoice-specific rate
                amount_eur = usd_to_eur(amount_usd, invoice_exchange_rate)
                total_fret_eur += amount_eur

                # Check if cost already exists
                existing_cost = db.query(ShipmentCost).filter(
                    ShipmentCost.shipment_id == shipment.id,
                    ShipmentCost.cost_type == "fret",
                    ShipmentCost.invoice_number == fret_inv.invoice_number
                ).first()

                if not existing_cost:
                    cost = ShipmentCost(
                        shipment_id=shipment.id,
                        cost_type="fret",
                        invoice_number=fret_inv.invoice_number,
                        invoice_date=fret_inv.invoice_date,
                        due_date=fret_inv.due_date,
                        amount=amount_usd,
                        currency="USD",
                        amount_eur=amount_eur,
                        exchange_rate=invoice_exchange_rate,  # Store the actual rate used
                        status=fret_inv.status or "unpaid",
                        pdf_path=fret_inv.pdf_path,
                        source_document=entry.fret_document.document_name if entry.fret_document else None,
                        odoo_id=fret_inv.odoo_id
                    )
                    db.add(cost)
                else:
                    # Update existing cost status and recalculate EUR if rate changed
                    existing_cost.status = fret_inv.status or "unpaid"
                    if existing_cost.exchange_rate != invoice_exchange_rate:
                        existing_cost.exchange_rate = invoice_exchange_rate
                        existing_cost.amount_eur = amount_eur

            else:
                # AWB entry without invoice - use fallback rate for total calculation
                total_fret_eur += usd_to_eur(amount_usd, fallback_exchange_rate)

        # Process avoir/credit note logic for FRET invoices
        # When an avoir exists with multiple FRET invoices, mark the oldest as refunded
        db.flush()  # Ensure all costs are saved before querying
        fret_costs = db.query(ShipmentCost).filter(
            ShipmentCost.shipment_id == shipment.id,
            ShipmentCost.cost_type == "fret"
        ).all()

        # Separate avoirs (RDHL) from regular invoices
        avoirs = [c for c in fret_costs if c.invoice_number and c.invoice_number.startswith("RDHL")]
        regular_invoices = [c for c in fret_costs if c.invoice_number and not c.invoice_number.startswith("RDHL")]

        # Reset refund status for all regular invoices first
        for inv in regular_invoices:
            inv.is_refunded = False
            inv.refunded_by_invoice = None

        # If there's an avoir and multiple regular invoices, mark the oldest as refunded
        for avoir in avoirs:
            if len(regular_invoices) > 1:
                # Sort regular invoices by date (oldest first), None dates go to the end
                sortable_invoices = [inv for inv in regular_invoices if not inv.is_refunded]
                sortable_invoices.sort(key=lambda x: x.invoice_date or datetime.max.date())

                if sortable_invoices:
                    # Mark the oldest invoice as refunded by this avoir
                    oldest_invoice = sortable_invoices[0]
                    oldest_invoice.is_refunded = True
                    oldest_invoice.refunded_by_invoice = avoir.invoice_number

        # Recalculate FRET totals excluding refunded invoices and avoirs
        # (avoirs are not counted as they represent refunds, and refunded invoices are canceled out)
        active_fret_costs = [c for c in fret_costs
                            if not (c.invoice_number and c.invoice_number.startswith("RDHL"))
                            and not c.is_refunded]
        total_fret_eur = sum(float(c.amount_eur or 0) for c in active_fret_costs)
        total_fret_usd = sum(float(c.amount or 0) for c in active_fret_costs)

        # Calculate FRET status: "paid" only if ALL active invoices are paid
        # If no active invoices exist, consider it "paid" (nothing to pay)
        if not active_fret_costs:
            fret_status = "paid"
        elif all(c.status == "paid" for c in active_fret_costs):
            fret_status = "paid"
        else:
            fret_status = "unpaid"

        # Get FDDQ invoice for this AWB
        fddq = db.query(FddqInvoice).filter(FddqInvoice.awb_number == awb_number).first()
        total_fddq_eur = 0
        fddq_status = "unpaid"

        # Track external FRET from FDDQ
        external_fret_eur = 0

        if fddq:
            # If no FRET invoice (no awb_entry), this is a "DDQ seule" (standalone DDQ)
            # Use shipper (expéditeur) from FDDQ PDF, but set consignee to default (our business)
            if not awb_entry or not shipment.shipper_name:
                if fddq.shipper_name:
                    shipment.shipper_name = fddq.shipper_name
                if fddq.shipper_address:
                    shipment.shipper_address = fddq.shipper_address
                # For DDQ seule: use default consignee (our business address) instead of FDDQ consignee
                if not awb_entry:
                    shipment.consignee_name = DEFAULT_CONSIGNEE_NAME
                    shipment.consignee_address = DEFAULT_CONSIGNEE_ADDRESS
                elif fddq.consignee_name:
                    shipment.consignee_name = fddq.consignee_name
                    if fddq.consignee_address:
                        shipment.consignee_address = fddq.consignee_address
            total_fddq_eur = float(fddq.amount or 0)
            fddq_status = fddq.status or "unpaid"
            # External FRET is added to FRET totals
            external_fret_eur = float(fddq.external_fret_amount or 0)

            # Check if FDDQ cost already exists
            existing_fddq_cost = db.query(ShipmentCost).filter(
                ShipmentCost.shipment_id == shipment.id,
                ShipmentCost.cost_type == "fddq",
                ShipmentCost.invoice_number == fddq.invoice_number
            ).first()

            if not existing_fddq_cost:
                fddq_cost = ShipmentCost(
                    shipment_id=shipment.id,
                    cost_type="fddq",
                    invoice_number=fddq.invoice_number,
                    invoice_date=fddq.invoice_date,
                    due_date=fddq.due_date,
                    amount=fddq.amount,
                    currency="EUR",
                    amount_eur=fddq.amount,
                    ddq_reference=fddq.ddq_reference,
                    customs_value=fddq.customs_value,
                    status=fddq.status or "unpaid",
                    payment_link=fddq.payment_link,
                    pdf_path=fddq.pdf_path,
                    odoo_id=fddq.odoo_id
                )
                db.add(fddq_cost)
            else:
                # Update existing cost (including amount in case it was re-parsed from PDF)
                existing_fddq_cost.status = fddq.status or "unpaid"
                existing_fddq_cost.payment_link = fddq.payment_link
                # Update amount if it changed (e.g., from PDF re-parsing)
                if fddq.amount is not None and fddq.amount != existing_fddq_cost.amount_eur:
                    existing_fddq_cost.amount = fddq.amount
                    existing_fddq_cost.amount_eur = fddq.amount

        # Update shipment totals (FRET includes external FRET from FDDQ)
        shipment.total_fret_usd = total_fret_usd
        shipment.total_fret_eur = total_fret_eur + external_fret_eur
        shipment.total_fddq_eur = total_fddq_eur
        shipment.total_cost_eur = total_fret_eur + external_fret_eur + total_fddq_eur
        shipment.fret_status = fret_status
        shipment.fddq_status = fddq_status

    # Update ALL FDDQ ShipmentCosts to ensure amounts match their FddqInvoice
    # This handles cases where ShipmentCosts were created before PDF parsing updated the amount
    all_fddq_costs = db.query(ShipmentCost).filter(ShipmentCost.cost_type == "fddq").all()
    for fddq_cost in all_fddq_costs:
        if fddq_cost.invoice_number:
            fddq_invoice = db.query(FddqInvoice).filter(
                FddqInvoice.invoice_number == fddq_cost.invoice_number
            ).first()
            if fddq_invoice and fddq_invoice.amount is not None:
                # Always sync the amount from the source FddqInvoice
                if fddq_cost.amount_eur != fddq_invoice.amount:
                    fddq_cost.amount = fddq_invoice.amount
                    fddq_cost.amount_eur = fddq_invoice.amount
                # Also sync other fields that might have been updated
                if fddq_invoice.ddq_reference:
                    fddq_cost.ddq_reference = fddq_invoice.ddq_reference
                if fddq_invoice.customs_value:
                    fddq_cost.customs_value = fddq_invoice.customs_value

    # Recalculate shipment totals to ensure they reflect the updated FDDQ costs and external FRET
    for awb_number in all_awbs:
        shipment = db.query(Shipment).filter(Shipment.awb_number == awb_number).first()
        if shipment:
            fddq_costs = db.query(ShipmentCost).filter(
                ShipmentCost.shipment_id == shipment.id,
                ShipmentCost.cost_type == "fddq"
            ).all()
            total_fddq = sum(float(c.amount_eur or 0) for c in fddq_costs)

            # Get external FRET from FDDQ invoice
            fddq_invoice = db.query(FddqInvoice).filter(FddqInvoice.awb_number == awb_number).first()
            external_fret = float(fddq_invoice.external_fret_amount or 0) if fddq_invoice else 0

            # Get base FRET (without external) to calculate properly
            fret_costs = db.query(ShipmentCost).filter(
                ShipmentCost.shipment_id == shipment.id,
                ShipmentCost.cost_type == "fret"
            ).all()
            active_fret_costs = [c for c in fret_costs
                                if not (c.invoice_number and c.invoice_number.startswith("RDHL"))
                                and not c.is_refunded]
            base_fret_eur = sum(float(c.amount_eur or 0) for c in active_fret_costs)

            # Update totals (FRET includes external FRET)
            new_total_fret = base_fret_eur + external_fret
            if shipment.total_fddq_eur != total_fddq or shipment.total_fret_eur != new_total_fret:
                shipment.total_fddq_eur = total_fddq
                shipment.total_fret_eur = new_total_fret
                shipment.total_cost_eur = new_total_fret + total_fddq

    db.commit()
    return shipments_count


async def run_match_parse_task(sync_log_id: int, user_id: int = None):
    """Background task to parse documents and run matching (no Odoo fetch)."""
    logger = logging.getLogger("sync")

    db = SessionLocal()
    sync_log = db.query(SyncLog).filter(SyncLog.id == sync_log_id).first()

    # Create SyncTask for persistence
    sync_task = SyncTask(
        task_type="match_parse",
        status="running",
        phase="parsing_documents",
        message="Initialisation...",
        progress_percent=0,
        started_at=datetime.now(timezone.utc),
        user_id=user_id
    )
    db.add(sync_task)
    db.commit()
    db.refresh(sync_task)

    logger.info(f"[MATCH {sync_task.id}] Starting match/parse task...")

    progress = SyncProgress(
        sync_id=sync_log_id,
        started_at=datetime.now(timezone.utc).isoformat() + "Z"
    )
    sync_manager._current_sync = progress
    sync_manager._last_sync_time = datetime.now(timezone.utc)

    # Track sync start time for time estimates
    sync_started_at = datetime.now(timezone.utc)

    async def update_progress(phase: SyncPhase, message: str, percent: int):
        progress.phase = phase
        progress.message = message
        progress.progress_percent = percent

        # Update time estimates
        progress.update_time_estimate(sync_started_at)

        # Save to SyncTask for persistence
        sync_task.phase = phase.value
        sync_task.message = message
        sync_task.progress_percent = percent
        sync_task.documents_total = progress.documents_total
        sync_task.documents_parsed = progress.documents_parsed
        db.commit()

        remaining = progress.time["remaining_formatted"] if progress.estimated_remaining_seconds else "..."
        logger.info(f"[MATCH {sync_task.id}] {phase.value}: {message} ({percent}%) - ETA: {remaining}")
        await sync_manager.broadcast(sync_log_id, progress.to_dict())

    try:
        # Phase 1: Parsing documents
        await update_progress(SyncPhase.PARSING_DOCUMENTS, "Analyse des documents OB/IB...", 10)
        unparsed_docs = db.query(FretDocument).filter(
            FretDocument.parsed == False,
            FretDocument.pdf_path.isnot(None)
        ).all()

        progress.documents_total = len(unparsed_docs)
        matcher = InvoiceMatcher(db)

        for idx, doc in enumerate(unparsed_docs):
            progress.documents_parsed = idx + 1
            progress.message = f"Analyse document {idx + 1}/{len(unparsed_docs)}: {doc.document_name}"
            progress.progress_percent = 10 + int((idx / max(len(unparsed_docs), 1)) * 40)
            await sync_manager.broadcast(sync_log_id, progress.to_dict())
            matcher.parse_and_store_document(doc)

        # Phase 2: Update FDDQ AWB numbers
        await update_progress(SyncPhase.PARSING_DOCUMENTS, "Extraction AWB des FDDQ...", 55)
        fddqs_without_awb = db.query(FddqInvoice).filter(
            FddqInvoice.awb_number.is_(None),
            FddqInvoice.pdf_path.isnot(None)
        ).all()

        for idx, fddq in enumerate(fddqs_without_awb):
            progress.message = f"FDDQ {idx + 1}/{len(fddqs_without_awb)}"
            progress.progress_percent = 55 + int((idx / max(len(fddqs_without_awb), 1)) * 15)
            await sync_manager.broadcast(sync_log_id, progress.to_dict())
            matcher.update_fddq_awb(fddq)

        # Phase 3: Matching
        await update_progress(SyncPhase.MATCHING, "Matching FRET/FDDQ via AWB...", 75)
        match_stats = matcher.run_matching()
        progress.matches_new = match_stats["new_matches_created"]

        # Phase 4: Create/Update Shipments
        await update_progress(SyncPhase.MATCHING, "Creation des expeditions...", 90)
        shipments_created = await create_shipments_from_data(db)

        sync_log.status = "success"
        sync_log.completed_at = datetime.now(timezone.utc)
        sync_log.new_matches = match_stats["new_matches_created"]

        # Mark SyncTask as completed
        sync_task.status = "completed"
        sync_task.completed_at = datetime.now(timezone.utc)
        sync_task.shipments_created = shipments_created
        db.commit()

        progress.completed_at = datetime.now(timezone.utc).isoformat() + "Z"
        await update_progress(
            SyncPhase.COMPLETED,
            f"Match/Parse termine: {len(unparsed_docs)} docs, {match_stats['new_matches_created']} matches, {shipments_created} expeditions",
            100
        )

        logger.info(f"[MATCH {sync_task.id}] Completed: {len(unparsed_docs)} docs, "
                    f"{match_stats['new_matches_created']} matches, {shipments_created} shipments")

    except Exception as e:
        logger.error(f"[MATCH {sync_task.id}] Error: {str(e)}")

        sync_log.status = "error"
        sync_log.error_message = str(e)
        sync_log.completed_at = datetime.now(timezone.utc)

        sync_task.status = "error"
        sync_task.error_message = str(e)
        sync_task.completed_at = datetime.now(timezone.utc)
        db.commit()

        progress.error = str(e)
        progress.completed_at = datetime.now(timezone.utc).isoformat() + "Z"
        await update_progress(SyncPhase.ERROR, f"Erreur: {str(e)}", progress.progress_percent)
        raise

    finally:
        sync_manager._current_sync = None
        db.close()


@router.get("/api/sync/status/{sync_id}")
def get_sync_status(sync_id: int, db: Session = Depends(get_db)):
    """Get status of a sync operation."""
    sync_log = db.query(SyncLog).filter(SyncLog.id == sync_id).first()
    if not sync_log:
        raise HTTPException(status_code=404, detail="Sync not found")

    return {
        "id": sync_log.id,
        "status": sync_log.status,
        "started_at": (sync_log.started_at.isoformat() + "Z") if sync_log.started_at else None,
        "completed_at": (sync_log.completed_at.isoformat() + "Z") if sync_log.completed_at else None,
        "fret_synced": sync_log.fret_synced,
        "fddq_synced": sync_log.fddq_synced,
        "new_matches": sync_log.new_matches,
        "error_message": sync_log.error_message
    }



@router.get("/api/sync/current")
def get_current_sync(request: Request, db: Session = Depends(get_db)):
    """Get current running sync task (persists across page reloads)."""
    # Build query based on multi-tenant mode
    query = db.query(SyncTask)

    # In multi-tenant mode, filter by current user
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            query = query.filter(SyncTask.user_id == user.id)
        else:
            return {"status": "idle", "task": None}

    # Check for running sync
    running_sync = query.filter(SyncTask.status == "running").first()

    if not running_sync:
        # Check for recently completed/cancelled
        recent = query.filter(
            SyncTask.status.in_(["completed", "error", "cancelled"])
        ).order_by(desc(SyncTask.completed_at)).first()

        if recent and recent.completed_at:
            # If completed within last 5 seconds, return it
            delta = datetime.now(timezone.utc) - ensure_timezone_aware(recent.completed_at)
            if delta.total_seconds() < 5:
                return _sync_task_to_dict(recent)

        return {"status": "idle", "task": None}

    return _sync_task_to_dict(running_sync)


def _sync_task_to_dict(task: SyncTask) -> dict:
    """Convert SyncTask to dict for API response."""
    return {
        "status": task.status,
        "task": {
            "id": task.id,
            "phase": task.phase,
            "message": task.message,
            "progress_percent": task.progress_percent,
            "fret": {
                "total": task.fret_total,
                "processed": task.fret_processed,
                "new": task.fret_new
            },
            "fddq": {
                "total": task.fddq_total,
                "processed": task.fddq_processed,
                "new": task.fddq_new
            },
            "documents": {
                "total": task.documents_total,
                "parsed": task.documents_parsed
            },
            "shipments_created": task.shipments_created,
            "error_message": task.error_message,
            "started_at": (task.started_at.isoformat() + "Z") if task.started_at else None,
            "completed_at": (task.completed_at.isoformat() + "Z") if task.completed_at else None
        }
    }
