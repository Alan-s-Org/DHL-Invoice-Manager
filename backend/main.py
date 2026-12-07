"""FastAPI application for Gestion Factures DHL."""
import os
import re
import asyncio
import json
import logging
import mimetypes
from datetime import date as date_cls, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import FastAPI, Depends, HTTPException, Query, BackgroundTasks, Request, UploadFile, File, Response, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from sqlalchemy import or_, and_, func, desc, text
from dotenv import load_dotenv
import uuid
import shutil

from .database import get_db, init_db, engine, SessionLocal, is_mysql, is_postgresql, icontains
from .models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, FddqDocument, InvoiceMatch, SyncLog, PaymentProof, InvoiceNote, Base,
    Shipment, ShipmentCost, ShipmentNote, SyncTask, AppSetting, ParsingError,
    TrackedShipment, TrackingEvent, PushSubscription
)
from .matcher import InvoiceMatcher
from .dhl_tracking import tracking_service, DHLTrackingError, DHLRateLimitError, SHIP24_API_KEY
from .push_notification import push_service
from .pdf_parser import PdfParser
from .exchange_rate import get_usd_eur_rate, usd_to_eur, get_cached_rate
from .sync_manager import sync_manager, SyncProgress, SyncPhase
from .auth import (
    AuthMiddleware, is_auth_enabled, is_multi_tenant_mode,
    verify_legacy_password, create_legacy_session, validate_legacy_session,
    invalidate_legacy_session, get_session_token, get_current_user,
    get_server_odoo_url, is_login_allowed,
)
from .tenancy import adopt_unowned_rows
from .odoo_auth import OdooAuthService
from .models import User, UserSession
from pydantic import BaseModel

load_dotenv()


def ensure_timezone_aware(dt: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (UTC). Handles naive datetimes from DB."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger("dhl-invoice")

# Configure parser loggers
logging.getLogger("pdf-parser").setLevel(logging.INFO)
logging.getLogger("parallel-parser").setLevel(logging.INFO)

# Keywords that identify "my" addresses (SBH business)
MY_ADDRESS_KEYWORDS = ["SAS SEAM", "LAURENT EFFEL", "SEAM BOUTIQUE", "SEAM-BOUTIQUE"]

# Default consignee (destinataire) for standalone DDQ invoices (DDQ seules, sans FRET)
# When a DDQ has no matching FRET invoice, we use the shipper from the FDDQ PDF
# and set the consignee to the business owner's address
DEFAULT_CONSIGNEE_NAME = "SAS SEAM - LAURENT EFFEL"
DEFAULT_CONSIGNEE_ADDRESS = "Rue du General de Gaulle\nSaint Barthélémy Gustavia 97133\nSaint Barthélémy"


def determine_shipment_direction(origin: str, destination: str,
                                  shipper_name: str = None, shipper_address: str = None,
                                  consignee_name: str = None, consignee_address: str = None) -> str:
    """
    Determine shipment direction based on origin/destination codes and address content.

    Returns:
        'outgoing' if shipping FROM SBH (we're sending)
        'incoming' if shipping TO SBH (we're receiving)
        'unknown' if cannot determine
    """
    # First check origin/destination codes
    if origin and origin.upper() == 'SBH':
        return 'outgoing'
    if destination and destination.upper() == 'SBH':
        return 'incoming'

    # Check address content for our business keywords
    def contains_my_address(name: str, address: str) -> bool:
        text = f"{name or ''} {address or ''}".upper()
        return any(kw.upper() in text for kw in MY_ADDRESS_KEYWORDS)

    # If shipper contains our address → we're sending → outgoing
    if contains_my_address(shipper_name, shipper_address):
        return 'outgoing'

    # If consignee contains our address → we're receiving → incoming
    if contains_my_address(consignee_name, consignee_address):
        return 'incoming'

    return 'unknown'


# Create tables
Base.metadata.create_all(bind=engine)


def run_migrations():
    """Run database migrations for schema updates."""
    from sqlalchemy import inspect
    inspector = inspect(engine)

    def add_column_if_missing(table_name, column_name, column_def):
        """Helper to add column if it doesn't exist."""
        if table_name in inspector.get_table_names():
            columns = [c['name'] for c in inspector.get_columns(table_name)]
            if column_name not in columns:
                with engine.connect() as conn:
                    conn.execute(text(f'ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}'))
                    conn.commit()
                    print(f"Migration: Added {column_name} column to {table_name}")

    # Shipments table
    add_column_if_missing('shipments', 'custom_name', 'VARCHAR(200)')
    add_column_if_missing('shipments', 'direction', 'VARCHAR(10)')  # 'outgoing' or 'incoming'
    add_column_if_missing('shipments', 'is_ddq_only', 'BOOLEAN DEFAULT FALSE')  # User-declared DDQ-only flag

    # FretInvoice table - new fields for Antelope invoice data
    add_column_if_missing('fret_invoices', 'amount_usd', 'NUMERIC(10,2)')
    add_column_if_missing('fret_invoices', 'exchange_rate', 'NUMERIC(10,6)')
    add_column_if_missing('fret_invoices', 'shipment_count', 'INTEGER')
    add_column_if_missing('fret_invoices', 'total_weight_kg', 'NUMERIC(10,2)')
    add_column_if_missing('fret_invoices', 'is_credit_note', 'BOOLEAN DEFAULT FALSE')  # RDHL avoirs

    # FretDocument table - OB header information
    add_column_if_missing('fret_documents', 'sequence_number', 'VARCHAR(50)')
    add_column_if_missing('fret_documents', 'account_number', 'VARCHAR(50)')
    add_column_if_missing('fret_documents', 'total_usd', 'NUMERIC(10,2)')

    # AwbEntry table - EUR conversion
    add_column_if_missing('awb_entries', 'total_amount_eur', 'NUMERIC(10,2)')
    # Weight in LBS (original from PDF) - weights are extracted in LBS and converted to KG
    add_column_if_missing('awb_entries', 'weight_lbs', 'NUMERIC(10,2)')
    add_column_if_missing('shipments', 'weight_lbs', 'NUMERIC(10,2)')
    add_column_if_missing('tracked_shipments', 'weight_lbs', 'NUMERIC(10,2)')

    # FddqInvoice table - standalone option
    add_column_if_missing('fddq_invoices', 'standalone', 'BOOLEAN DEFAULT FALSE')

    # FddqInvoice table - consignee (destinataire) from FDDQ PDF
    add_column_if_missing('fddq_invoices', 'consignee_name', 'VARCHAR(200)')
    add_column_if_missing('fddq_invoices', 'consignee_address', 'TEXT')

    # FddqInvoice table - external FRET tracking and origin/destination overrides
    add_column_if_missing('fddq_invoices', 'external_fret_amount', 'NUMERIC(10,2)')
    add_column_if_missing('fddq_invoices', 'external_fret_currency', 'VARCHAR(3) DEFAULT "EUR"')
    add_column_if_missing('fddq_invoices', 'origin_override', 'VARCHAR(10)')
    add_column_if_missing('fddq_invoices', 'destination_override', 'VARCHAR(10)')

    # ShipmentCost table - refund tracking for avoir logic
    add_column_if_missing('shipment_costs', 'is_refunded', 'BOOLEAN DEFAULT FALSE')
    add_column_if_missing('shipment_costs', 'refunded_by_invoice', 'VARCHAR(50)')

    # Shipments table - quote amount for outgoing shipments
    add_column_if_missing('shipments', 'quote_amount_usd', 'NUMERIC(10,2)')

    # Shipments table - declared value from receipt
    add_column_if_missing('shipments', 'declared_value_usd', 'NUMERIC(10,2)')

    # TrackedShipments table - receipt PDF path
    add_column_if_missing('tracked_shipments', 'receipt_pdf_path', 'VARCHAR(500)')

    # TrackedShipments table - shipper information
    add_column_if_missing('tracked_shipments', 'shipper_name', 'VARCHAR(200)')
    add_column_if_missing('tracked_shipments', 'shipper_address', 'TEXT')
    add_column_if_missing('tracked_shipments', 'shipper_city', 'VARCHAR(100)')
    add_column_if_missing('tracked_shipments', 'shipper_country', 'VARCHAR(100)')

    # TrackedShipments table - consignee information
    add_column_if_missing('tracked_shipments', 'consignee_name', 'VARCHAR(200)')
    add_column_if_missing('tracked_shipments', 'consignee_address', 'TEXT')
    add_column_if_missing('tracked_shipments', 'consignee_city', 'VARCHAR(100)')
    add_column_if_missing('tracked_shipments', 'consignee_country', 'VARCHAR(100)')

    # TrackingEvents table - convert status and status_code columns to TEXT for long Ship24 texts
    if 'tracking_events' in inspector.get_table_names():
        with engine.connect() as conn:
            if is_mysql:
                # Check and convert status column
                result = conn.execute(text(
                    "SELECT DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_NAME = 'tracking_events' AND COLUMN_NAME = 'status'"
                ))
                row = result.fetchone()
                current_type = row[0].upper() if row else ''

                if current_type != 'TEXT':
                    conn.execute(text('ALTER TABLE tracking_events MODIFY COLUMN status TEXT'))
                    conn.commit()
                    print(f"Migration: Converted tracking_events.status from {current_type} to TEXT")

                # Check and convert status_code column (Ship24 codes like "delivery_out_for_delivery")
                result = conn.execute(text(
                    "SELECT DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_NAME = 'tracking_events' AND COLUMN_NAME = 'status_code'"
                ))
                row = result.fetchone()
                current_type = row[0].upper() if row else ''

                if current_type != 'TEXT':
                    conn.execute(text('ALTER TABLE tracking_events MODIFY COLUMN status_code TEXT'))
                    conn.commit()
                    print(f"Migration: Converted tracking_events.status_code from {current_type} to TEXT")
            elif is_postgresql:
                # Check and convert status column using PostgreSQL information_schema
                result = conn.execute(text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'tracking_events' AND column_name = 'status'"
                ))
                row = result.fetchone()
                current_type = row[0].upper() if row else ''

                if current_type not in ('TEXT', 'CHARACTER VARYING'):
                    conn.execute(text('ALTER TABLE tracking_events ALTER COLUMN status TYPE TEXT'))
                    conn.commit()
                    print(f"Migration: Converted tracking_events.status from {current_type} to TEXT")

                # Check and convert status_code column
                result = conn.execute(text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'tracking_events' AND column_name = 'status_code'"
                ))
                row = result.fetchone()
                current_type = row[0].upper() if row else ''

                if current_type not in ('TEXT', 'CHARACTER VARYING'):
                    conn.execute(text('ALTER TABLE tracking_events ALTER COLUMN status_code TYPE TEXT'))
                    conn.commit()
                    print(f"Migration: Converted tracking_events.status_code from {current_type} to TEXT")


# Run migrations
run_migrations()


def load_settings_from_db():
    """Load persisted settings from database on startup."""
    db = SessionLocal()
    try:
        from .models import AppSetting, SyncLog

        # Load auto-sync settings
        auto_sync_enabled = db.query(AppSetting).filter(AppSetting.key == "auto_sync_enabled").first()
        auto_sync_interval = db.query(AppSetting).filter(AppSetting.key == "auto_sync_interval_minutes").first()

        if auto_sync_enabled:
            sync_manager._auto_sync_enabled = auto_sync_enabled.value == "true"
        if auto_sync_interval:
            sync_manager._auto_sync_interval_minutes = int(auto_sync_interval.value)

        # Load last sync time from SyncLog
        last_sync = db.query(SyncLog).filter(
            SyncLog.status == "success"
        ).order_by(SyncLog.completed_at.desc()).first()
        if last_sync and last_sync.completed_at:
            # Ensure the time is timezone-aware and in UTC
            last_time = last_sync.completed_at
            if last_time.tzinfo is None:
                # Naive datetime - assume it's UTC
                last_time = last_time.replace(tzinfo=timezone.utc)
            else:
                # Convert to UTC
                last_time = last_time.astimezone(timezone.utc)
            sync_manager._last_sync_time = last_time
            print(f"[STARTUP] Last sync: {last_time.isoformat()}")

        # Load auto-tracking settings
        auto_tracking_enabled = db.query(AppSetting).filter(AppSetting.key == "auto_tracking_enabled").first()
        auto_tracking_interval = db.query(AppSetting).filter(AppSetting.key == "auto_tracking_interval_minutes").first()

        if auto_tracking_enabled:
            sync_manager._auto_tracking_enabled = auto_tracking_enabled.value == "true"
        if auto_tracking_interval:
            sync_manager._auto_tracking_interval_minutes = int(auto_tracking_interval.value)

        print(f"[STARTUP] Loaded settings - Auto-sync: {sync_manager._auto_sync_enabled} ({sync_manager._auto_sync_interval_minutes}min), "
              f"Auto-tracking: {sync_manager._auto_tracking_enabled} ({sync_manager._auto_tracking_interval_minutes}min)")
    except Exception as e:
        print(f"[STARTUP] Error loading settings: {e}")
    finally:
        db.close()


def save_setting_to_db(key: str, value: str):
    """Save a setting to the database."""
    db = SessionLocal()
    try:
        from .models import AppSetting
        setting = db.query(AppSetting).filter(AppSetting.key == key).first()
        if setting:
            setting.value = value
        else:
            setting = AppSetting(key=key, value=value)
            db.add(setting)
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan - start/stop background tasks."""
    # Load settings from database
    load_settings_from_db()

    # Reads are filtered by user: give pre-multi-tenant rows their owner.
    if is_multi_tenant_mode():
        db = SessionLocal()
        try:
            adopt_unowned_rows(db)
        except Exception as e:
            db.rollback()
            logger.warning(f"[TENANCY] Could not assign unowned rows: {e}")
        finally:
            db.close()

    # Start auto-sync scheduler
    async def auto_sync_callback():
        db = SessionLocal()
        try:
            if is_multi_tenant_mode():
                # In multi-tenant mode, sync for each user with Odoo credentials
                from .crypto import decrypt_credential
                users = db.query(User).filter(
                    User.odoo_username.isnot(None),
                    User.odoo_password_encrypted.isnot(None)
                ).all()

                if not users:
                    print("[AUTO-SYNC] No users with Odoo credentials found")
                    return

                print(f"[AUTO-SYNC] Running sync for {len(users)} users")
                for user in users:
                    try:
                        odoo_password = decrypt_credential(user.odoo_password_encrypted)
                        if not odoo_password:
                            continue

                        sync_log = SyncLog(status="in_progress")
                        db.add(sync_log)
                        db.commit()
                        db.refresh(sync_log)

                        print(f"[AUTO-SYNC] Starting sync for user {user.odoo_username}")
                        # Create task and add error handler
                        task = asyncio.create_task(run_api_sync_task(
                            sync_log.id,
                            user.odoo_username,
                            odoo_password,
                            user.id
                        ))
                        # Add a callback to log any unhandled exceptions
                        def log_task_exception(t):
                            if t.cancelled():
                                print(f"[AUTO-SYNC] Task cancelled for {user.odoo_username}")
                            elif t.exception():
                                print(f"[AUTO-SYNC] Task exception for {user.odoo_username}: {t.exception()}")
                            else:
                                print(f"[AUTO-SYNC] Task completed successfully for {user.odoo_username}")
                        task.add_done_callback(log_task_exception)
                    except Exception as e:
                        print(f"[AUTO-SYNC] Error syncing for user {user.odoo_username}: {e}")
            else:
                # Single-tenant mode: use env credentials
                sync_log = SyncLog(status="in_progress")
                db.add(sync_log)
                db.commit()
                db.refresh(sync_log)
                asyncio.create_task(run_api_sync_task(sync_log.id, None, None, None))
        finally:
            db.close()

    await sync_manager.start_scheduler(auto_sync_callback)
    print("Auto-sync scheduler started")

    # Start auto-tracking refresh scheduler
    async def auto_tracking_refresh_callback():
        """Refresh tracking for all active shipments."""
        from .dhl_tracking import tracking_service
        import logging
        logger = logging.getLogger("auto-tracking")

        db = SessionLocal()
        try:
            # Get all active tracked shipments
            active_shipments = db.query(TrackedShipment).filter(
                TrackedShipment.is_active == True
            ).all()

            if not active_shipments:
                logger.debug("[AUTO-TRACKING] No active shipments to refresh")
                return

            logger.info(f"[AUTO-TRACKING] Refreshing {len(active_shipments)} active shipments")
            refreshed = 0
            errors = 0

            for tracked in active_shipments:
                old_status = tracked.tracking_status
                try:
                    result = await tracking_service.refresh_tracking(db, tracked, send_notification=True)
                    await tracking_service.match_invoices(db, tracked)
                    refreshed += 1

                    # Log status changes
                    new_status = tracked.tracking_status
                    if old_status != new_status:
                        logger.info(f"[AUTO-TRACKING] {tracked.awb_number}: status changed from '{old_status}' to '{new_status}'")
                    else:
                        logger.debug(f"[AUTO-TRACKING] {tracked.awb_number}: status unchanged ({new_status})")

                    # Log if tracking returned an error
                    if result and not result.get("found"):
                        logger.warning(f"[AUTO-TRACKING] {tracked.awb_number}: tracking not found - {result.get('error', 'unknown error')}")

                except Exception as e:
                    errors += 1
                    logger.error(f"[AUTO-TRACKING] Error refreshing {tracked.awb_number}: {e}", exc_info=True)
                # Small delay to respect rate limits
                await asyncio.sleep(1)

            logger.info(f"[AUTO-TRACKING] Completed: {refreshed} refreshed, {errors} errors")
        except Exception as e:
            logger.error(f"[AUTO-TRACKING] Error: {e}", exc_info=True)
        finally:
            db.close()

    await sync_manager.start_tracking_scheduler(auto_tracking_refresh_callback)
    print("Auto-tracking refresh scheduler started")

    yield

    # Cleanup
    sync_manager.stop_scheduler()
    sync_manager.stop_tracking_scheduler()
    print("Auto-sync and tracking schedulers stopped")


app = FastAPI(
    title="Gestion Factures DHL",
    description="API pour la gestion des factures DHL FRET et FDDQ - SBH",
    version="2.0.0",
    lifespan=lifespan
)

# CORS middleware for frontend
app.add_middleware(
    CORSMiddleware,
    # No "*": with credentials allowed, a wildcard would let any site call the
    # API with the user's cookie. The app itself is served from the same origin.
    allow_origins=["http://localhost:5173", "http://localhost:3000"]
    + [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Auth middleware - must be added after CORS
app.add_middleware(AuthMiddleware)

PDF_STORAGE_PATH = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
PROOFS_STORAGE_PATH = PDF_STORAGE_PATH / "proofs"
PROOFS_STORAGE_PATH.mkdir(parents=True, exist_ok=True)


# ============== Sync Endpoints ==============

@app.post("/api/sync")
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
            from .crypto import decrypt_credential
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


@app.post("/api/sync/fetch-only")
async def sync_fetch_only(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Fetch invoices from Odoo without parsing/matching.
    Just downloads invoices and PDFs.
    """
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
            from .crypto import decrypt_credential
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
            if not odoo_password:
                raise HTTPException(status_code=400, detail="Unable to decrypt Odoo credentials")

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

    # Use API sync (includes fetch, parse, and match)
    asyncio.create_task(run_api_sync_task(sync_log.id, odoo_username, odoo_password, user_id))

    return {
        "status": "started",
        "sync_id": sync_log.id,
        "mode": "api",
        "message": "Sync started (API mode)"
    }


@app.post("/api/sync/match-parse")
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


@app.get("/api/sync/stream/{sync_id}")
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


@app.get("/api/sync/events")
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


@app.get("/api/sync/auto-config")
def get_auto_sync_config():
    """Get auto-sync configuration."""
    return sync_manager.get_auto_sync_config()


class AutoSyncConfigRequest(BaseModel):
    enabled: bool
    interval_minutes: int = 15


@app.post("/api/sync/auto-config")
def set_auto_sync_config(config: AutoSyncConfigRequest):
    """Configure auto-sync and persist to database."""
    sync_manager.set_auto_sync(config.enabled, config.interval_minutes)
    # Persist to database
    save_setting_to_db("auto_sync_enabled", "true" if config.enabled else "false")
    save_setting_to_db("auto_sync_interval_minutes", str(config.interval_minutes))
    return sync_manager.get_auto_sync_config()


# ============== AUTO-TRACKING REFRESH CONFIG ==============

@app.get("/api/tracking/auto-config")
def get_auto_tracking_config():
    """Get auto-tracking refresh configuration."""
    return sync_manager.get_auto_tracking_config()


class AutoTrackingConfigRequest(BaseModel):
    enabled: bool
    interval_minutes: int = 60


@app.post("/api/tracking/auto-config")
def set_auto_tracking_config(config: AutoTrackingConfigRequest, db: Session = Depends(get_db)):
    """Configure auto-tracking refresh and persist to database."""
    sync_manager.set_auto_tracking(config.enabled, config.interval_minutes)
    # Persist to database
    save_setting_to_db("auto_tracking_enabled", "true" if config.enabled else "false")
    save_setting_to_db("auto_tracking_interval_minutes", str(config.interval_minutes))
    return sync_manager.get_auto_tracking_config()


@app.get("/api/tracking/api-usage")
def get_api_usage(db: Session = Depends(get_db)):
    """Get API call usage statistics and recommended interval."""
    from .dhl_tracking import get_api_usage_stats
    return get_api_usage_stats(db)


@app.post("/api/sync/cancel")
async def cancel_sync():
    """Cancel the current running sync."""
    if sync_manager.request_cancel():
        return {"success": True, "message": "Annulation demandée"}
    return {"success": False, "message": "Aucune synchronisation en cours"}


@app.post("/api/sync/reset")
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


@app.post("/api/sync/fast")
async def fast_sync(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    quick: bool = False,
    max_pages: int = None,
    incremental: bool = False
):
    """
    Ultra-fast sync with parallel downloads and parsing.
    - Downloads PDFs concurrently (10 at a time)
    - Parses PDFs in parallel using all CPU cores
    - Batches database operations
    - Now with real-time progress updates via SSE!

    Query params:
    - quick: If true, only fetch first page of invoices (fastest option for getting latest)
    - max_pages: Limit number of pages to fetch (default: all pages)
    - incremental: If true, stop fetching when hitting existing invoices (smart sync)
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
            from .crypto import decrypt_credential
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
            if not odoo_password:
                raise HTTPException(status_code=400, detail="Unable to decrypt Odoo credentials")

    # Create sync log
    sync_log = SyncLog(
        started_at=datetime.now(timezone.utc),
        status="running"
    )
    db.add(sync_log)
    db.commit()
    db.refresh(sync_log)

    # Get user_id for multi-tenant mode
    user_id = None
    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user:
            user_id = user.id

    # Run API sync in background (API is already fast and incremental by default)
    asyncio.create_task(run_api_sync_task(
        sync_log.id,
        odoo_username,
        odoo_password,
        user_id
    ))

    return {
        "status": "started",
        "sync_id": sync_log.id,
        "mode": "api",
        "message": "Sync started (API mode - auto-incremental)"
    }


@app.post("/api/sync/api")
async def api_sync(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    since_date: str = None
):
    """
    Sync using Odoo XML-RPC API.
    - Reliable direct API calls
    - Native date filtering for incremental sync

    Query params:
    - since_date: Only sync invoices after this date (YYYY-MM-DD format)
    """
    from datetime import datetime as dt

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
    user_id = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from .crypto import decrypt_credential
            odoo_username = user.odoo_username
            odoo_password = decrypt_credential(user.odoo_password_encrypted)
            user_id = user.id
            if not odoo_password:
                raise HTTPException(status_code=400, detail="Unable to decrypt Odoo credentials")
        else:
            raise HTTPException(status_code=400, detail="Odoo credentials required")

    # Parse since_date if provided
    parsed_since = None
    if since_date:
        try:
            parsed_since = dt.strptime(since_date, '%Y-%m-%d').date()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    # Create sync log
    sync_log = SyncLog(
        started_at=datetime.now(timezone.utc),
        status="running"
    )
    db.add(sync_log)
    db.commit()
    db.refresh(sync_log)

    # Run API sync in background
    asyncio.create_task(run_api_sync_task(
        sync_log.id,
        odoo_username,
        odoo_password,
        user_id,
        parsed_since
    ))

    return {
        "status": "started",
        "sync_id": sync_log.id,
        "mode": "api",
        "message": "API sync started (10x faster than scraping)"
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
    from .api_sync import api_sync_invoices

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
        from datetime import datetime as dt_cls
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

        from .matcher import InvoiceMatcher
        from .models import FretDocument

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
    import logging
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


@app.get("/api/sync/status/{sync_id}")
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


# ============== Home ("À faire") ==============

OPEN_STATUSES = ("unpaid", "overdue")
CUSTOMS_WORDS = ("custom", "douane", "clearance", "dédouan")


@app.get("/api/home")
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

    parcels = db.query(TrackedShipment).filter(
        TrackedShipment.is_active.is_(True),
        TrackedShipment.tracking_status != "delivered",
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
        }
        if problem:
            todo.append({"kind": problem, **item})
        else:
            in_transit.append(item)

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

@app.get("/api/search")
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
        return {"query": q, "invoices": [], "parcels": []}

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

    invoices = [
        {
            "type": kind,
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "awb_number": getattr(inv, "awb_number", None),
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
        })

    return {
        "query": q,
        "invoices": invoices[:limit],
        "parcels": parcel_results,
    }


# ============== Stats Endpoint ==============

@app.get("/api/stats")
def get_stats(db: Session = Depends(get_db)):
    """Get dashboard statistics."""
    matcher = InvoiceMatcher(db)
    return matcher.get_matching_stats()


# ============== FRET Invoice Endpoints ==============

@app.get("/api/invoices/fret")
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


@app.get("/api/invoices/fret/{invoice_id}")
def get_fret_invoice(invoice_id: int, db: Session = Depends(get_db)):
    """Get detailed FRET invoice with matched FDDQ."""
    matcher = InvoiceMatcher(db)
    result = matcher.get_fret_with_matches(invoice_id)

    if not result:
        raise HTTPException(status_code=404, detail="Invoice not found")

    return result


# ============== FDDQ Invoice Endpoints ==============

@app.get("/api/invoices/fddq")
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


@app.get("/api/invoices/fddq/{invoice_id}")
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


@app.get("/api/invoices/fddq/orphans")
def list_orphan_fddq(db: Session = Depends(get_db)):
    """Get FDDQ invoices without matching FRET invoices (excludes standalone)."""
    matcher = InvoiceMatcher(db)
    return {"invoices": matcher.get_orphan_fddq()}


@app.patch("/api/invoices/fddq/{invoice_id}/standalone")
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


@app.patch("/api/invoices/fddq/{invoice_id}")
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


@app.post("/api/invoices/{invoice_type}/{invoice_id}/payment-url")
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
    from .odoo_api_client import OdooAPIClient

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
            from .crypto import decrypt_credential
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


@app.post("/api/invoices/overdue/payment-url")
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
    from .odoo_api_client import OdooAPIClient

    logger.info(f"[PAYMENT] Group pay: getting overdue payment URL")

    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from .crypto import decrypt_credential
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


@app.post("/api/invoices/refresh-payment-status")
async def refresh_payment_status(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Check Odoo for updated payment status on all unpaid invoices.
    Returns list of invoices whose status changed.
    """
    from .odoo_api_client import OdooAPIClient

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
            from .crypto import decrypt_credential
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


@app.post("/api/invoices/{invoice_type}/{invoice_id}/check-odoo-status")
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
    from .odoo_api_client import OdooAPIClient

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
            from .crypto import decrypt_credential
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


@app.post("/api/payment-return")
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
    from .odoo_api_client import OdooAPIClient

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
            from .crypto import decrypt_credential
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


@app.post("/api/invoices/fddq/{invoice_id}/resync-documents")
async def resync_fddq_documents(
    invoice_id: int,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Manually resync documents for a specific FDDQ invoice using Odoo API.

    This fetches attachments from Odoo and downloads any missing documents.
    """
    from .odoo_api_client import OdooAPIClient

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
            from .crypto import decrypt_credential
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


@app.post("/api/invoices/fddq/resync-all-documents")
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
    from .odoo_api_client import OdooAPIClient

    # Get user credentials for multi-tenant mode
    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        user = get_current_user(request)
        if user and user.odoo_password_encrypted:
            from .crypto import decrypt_credential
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


# ============== PDF Download Endpoints ==============

def _pdf_path_looks_like_main_invoice(pdf_path: Optional[str], invoice_number: str) -> bool:
    """Heuristic: does the stored pdf_path actually point to the main invoice?

    A previous bug picked any PDF attachment (e.g. customs declaration) as the
    main invoice and cached its path. This catches those entries by filename so
    the endpoint can re-render the real invoice from Odoo's portal report.
    """
    if not pdf_path:
        return False
    name = Path(pdf_path).name.lower()
    inv_lower = invoice_number.lower()
    inv_normalized = inv_lower.replace('-', '').replace('_', '').replace(' ', '')
    if inv_lower in name:
        return True
    if inv_normalized in name.replace('-', '').replace('_', '').replace(' ', ''):
        return True
    from .api_sync import _ATTACHMENT_FILENAME_HINTS
    if any(kw in name for kw in _ATTACHMENT_FILENAME_HINTS):
        return False
    return True


def _fetch_invoice_pdf_on_demand(inv, subfolder: str, request: Request, db: Session) -> Optional[Path]:
    """Recovery path: render the invoice PDF from Odoo and persist the path.

    Normal sync writes the proper PDF to disk via the portal report. This is
    only triggered by the view endpoint when the on-disk file is missing or
    the cached path is suspicious — e.g. the user deleted the file or the row
    predates the portal-render sync.
    """
    if not getattr(inv, 'odoo_id', None):
        return None

    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        owner = None
        if getattr(inv, 'user_id', None):
            owner = db.query(User).filter(User.id == inv.user_id).first()
        if not owner:
            owner = get_current_user(request)
        if owner and owner.odoo_password_encrypted:
            from .crypto import decrypt_credential
            odoo_url = owner.odoo_url
            odoo_username = owner.odoo_username
            odoo_password = decrypt_credential(owner.odoo_password_encrypted)
    else:
        odoo_url = os.getenv("ODOO_URL")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        return None

    try:
        from .odoo_api_client import OdooAPIClient
        client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
        client.authenticate()

        saved_path = client.render_portal_invoice_pdf(
            inv.odoo_id, inv.invoice_number, subfolder=subfolder
        )

        if not saved_path:
            # Last resort: try a strict attachment match (no "first PDF"
            # fallback — that's how we wrongly served declarations before).
            saved_path = client.download_invoice_pdf(
                inv.odoo_id, inv.invoice_number, subfolder=subfolder
            )

        if not saved_path:
            return None

        inv.pdf_path = saved_path
        db.commit()
        logger.info(f"[PDF] On-demand fetched {inv.invoice_number} -> {saved_path}")
        return Path(saved_path)
    except Exception as e:
        logger.warning(f"[PDF] On-demand fetch failed for {inv.invoice_number}: {e}")
        return None


def _serve_invoice_pdf(inv, subfolder: str, request: Request, db: Session) -> FileResponse:
    # Sync writes the proper Antelope invoice PDF to disk for each invoice via
    # the Odoo portal report. Serve straight from disk when we have it. Only
    # fall back to an on-demand render when the file is missing (e.g. user
    # deleted it, or the row predates the portal-render sync).
    if inv.pdf_path and _pdf_path_looks_like_main_invoice(inv.pdf_path, inv.invoice_number):
        cached = Path(inv.pdf_path)
        if cached.exists():
            return FileResponse(
                cached,
                media_type="application/pdf",
                headers={"Content-Disposition": f"inline; filename=\"{inv.invoice_number}.pdf\""}
            )

    fresh = _fetch_invoice_pdf_on_demand(inv, subfolder, request, db)
    if fresh and fresh.exists():
        return FileResponse(
            fresh,
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename=\"{inv.invoice_number}.pdf\""}
        )

    raise HTTPException(status_code=404, detail="PDF not found")


@app.get("/api/pdf/fret/{invoice_id}")
def download_fret_pdf(invoice_id: int, request: Request, db: Session = Depends(get_db)):
    """Download FRET invoice PDF."""
    inv = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="PDF not found")
    return _serve_invoice_pdf(inv, "fret", request, db)


@app.get("/api/pdf/fddq/{invoice_id}")
def download_fddq_pdf(invoice_id: int, request: Request, db: Session = Depends(get_db)):
    """Download FDDQ invoice PDF."""
    inv = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="PDF not found")
    return _serve_invoice_pdf(inv, "fddq", request, db)


@app.get("/api/pdf/document/{document_id}")
def download_document_pdf(document_id: int, db: Session = Depends(get_db)):
    """Download OB/IB document PDF."""
    doc = db.query(FretDocument).filter(FretDocument.id == document_id).first()

    if not doc or not doc.pdf_path:
        raise HTTPException(status_code=404, detail="Document not found")

    path = Path(doc.pdf_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Document file not found")

    # Detect media type from file extension
    media_type, _ = mimetypes.guess_type(str(path))
    if not media_type:
        media_type = "application/octet-stream"

    # Properly encode filename for Content-Disposition header
    filename = doc.document_name or path.name
    encoded_filename = quote(filename)

    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename=\"{encoded_filename}\"; filename*=UTF-8''{encoded_filename}"
        }
    )


@app.get("/api/pdf/fddq-document/{document_id}")
def download_fddq_document_pdf(document_id: int, db: Session = Depends(get_db)):
    """Download FDDQ attached document (declaration or invoice PDF)."""
    try:
        doc = db.query(FddqDocument).filter(FddqDocument.id == document_id).first()

        if not doc:
            raise HTTPException(status_code=404, detail=f"Document with id {document_id} not found in database")

        if not doc.pdf_path:
            raise HTTPException(status_code=404, detail=f"Document {doc.document_name} has no pdf_path set (file not downloaded)")

        path = Path(doc.pdf_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Document file not found at: {doc.pdf_path}")

        # Detect media type from file extension
        media_type, _ = mimetypes.guess_type(str(path))
        if not media_type:
            media_type = "application/octet-stream"

        # Properly encode filename for Content-Disposition header
        filename = doc.document_name or path.name
        # Use RFC 5987 encoding for non-ASCII characters
        encoded_filename = quote(filename)

        return FileResponse(
            path,
            media_type=media_type,
            headers={
                "Content-Disposition": f"inline; filename=\"{encoded_filename}\"; filename*=UTF-8''{encoded_filename}"
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving FDDQ document {document_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error serving document: {str(e)}")


# ============== AWB Endpoints ==============

@app.get("/api/awb/{awb_number}")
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

@app.get("/api/matches")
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


# ============== Health Check ==============

@app.get("/api/health")
def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


# ============== Authentication ==============

class LegacyLoginRequest(BaseModel):
    password: str


class OdooLoginRequest(BaseModel):
    odoo_url: str
    username: str
    password: str
    email: Optional[str] = None  # Optional, defaults to username if email-like


@app.get("/api/auth/status")
async def auth_status(request: Request, db: Session = Depends(get_db)):
    """Check authentication status."""
    multi_tenant = is_multi_tenant_mode()
    token = get_session_token(request)

    if multi_tenant:
        # Multi-tenant mode: validate against database
        user = OdooAuthService.validate_session(db, token) if token else None
        return {
            "auth_enabled": True,
            "authenticated": user is not None,
            "multi_tenant": True,
            "user": {
                "email": user.email,
                "display_name": user.display_name,
                "company_name": user.company_name,
                "odoo_url": user.odoo_url
            } if user else None
        }
    else:
        # Legacy mode
        authenticated = token and validate_legacy_session(token)
        return {
            "auth_enabled": True,
            "authenticated": authenticated,
            "multi_tenant": False
        }


@app.post("/api/auth/login")
async def login(request: Request, response: Response, db: Session = Depends(get_db)):
    """Login endpoint - handles both legacy and multi-tenant modes."""
    body = await request.json()

    if is_multi_tenant_mode():
        # Multi-tenant: expect Odoo credentials. The Odoo URL comes from the
        # server config; a URL sent by the client is ignored, otherwise anyone
        # could log in against an Odoo server they control.
        odoo_url = get_server_odoo_url()
        username = body.get("username", "").strip()
        password = body.get("password", "")
        # The Odoo login is the identity; an "email" field from the client is
        # ignored (it was never checked against Odoo).

        if not username or not password:
            raise HTTPException(status_code=400, detail="Nom d'utilisateur et mot de passe requis")

        if not is_login_allowed(username):
            raise HTTPException(status_code=403, detail="Ce compte n'a pas accès à l'application")

        # Validate against Odoo
        success, error, user_info = await OdooAuthService.validate_odoo_credentials(
            odoo_url, username, password
        )

        if not success:
            raise HTTPException(status_code=401, detail=error or "Identifiants invalides")

        # Create or update user
        odoo_db = os.getenv("ODOO_DB", "irokoo-antelope-main-8818808")
        user = OdooAuthService.create_or_update_user(
            db=db,
            email=username,
            odoo_url=odoo_url,
            odoo_db=odoo_db,
            odoo_username=username,
            odoo_password=password,
            display_name=user_info.get("name") if user_info else None
        )

        # Create session
        user_agent = request.headers.get("user-agent")
        ip_address = request.client.host if request.client else None
        token = OdooAuthService.create_session(db, user, user_agent, ip_address)

    else:
        # Legacy mode: expect password only
        password = body.get("password", "")
        if not verify_legacy_password(password):
            raise HTTPException(status_code=401, detail="Mot de passe invalide")

        token = create_legacy_session()
        user = None

    # Detect if request is HTTPS
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    # Set cookie
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=30 * 24 * 60 * 60  # 30 days
    )

    result = {"success": True, "token": token}
    if user:
        result["user"] = {
            "email": user.email,
            "display_name": user.display_name,
            "company_name": user.company_name
        }

    return result


@app.post("/api/auth/register")
async def register(request: Request, response: Response, db: Session = Depends(get_db)):
    """Register a new user with Odoo credentials (multi-tenant mode only)."""
    if not is_multi_tenant_mode():
        raise HTTPException(status_code=400, detail="Registration not available in legacy mode")

    body = await request.json()
    odoo_url = get_server_odoo_url()  # never the client's
    username = body.get("username", "").strip()
    password = body.get("password", "")

    if not username or not password:
        raise HTTPException(status_code=400, detail="Nom d'utilisateur et mot de passe requis")

    if not is_login_allowed(username):
        raise HTTPException(status_code=403, detail="Ce compte n'a pas accès à l'application")

    if OdooAuthService.find_user(db, username):
        raise HTTPException(status_code=400, detail="Un compte existe deja pour cet identifiant")

    # Validate against Odoo
    success, error, user_info = await OdooAuthService.validate_odoo_credentials(
        odoo_url, username, password
    )

    if not success:
        raise HTTPException(status_code=401, detail=error or "Impossible de valider les identifiants Odoo")

    # Create user
    user = OdooAuthService.create_or_update_user(
        db=db,
        email=username,
        odoo_url=odoo_url,
        odoo_db=os.getenv("ODOO_DB", "irokoo-antelope-main-8818808"),
        odoo_username=username,
        odoo_password=password,
        display_name=user_info.get("name") if user_info else None
    )

    # Create session
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    token = OdooAuthService.create_session(db, user, user_agent, ip_address)

    # Detect if request is HTTPS
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    # Set cookie
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=30 * 24 * 60 * 60  # 30 days
    )

    return {
        "success": True,
        "token": token,
        "user": {
            "email": user.email,
            "display_name": user.display_name,
            "company_name": user.company_name
        }
    }


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Logout and invalidate session."""
    token = get_session_token(request)

    if token:
        if is_multi_tenant_mode():
            OdooAuthService.invalidate_session(db, token)
        else:
            invalidate_legacy_session(token)

    response.delete_cookie(key="session_token")
    return {"success": True}


# ============== Exchange Rate ==============

@app.get("/api/exchange-rate")
async def get_exchange_rate():
    """Get current USD/EUR exchange rate."""
    rate = await get_usd_eur_rate()
    return {
        "usd_to_eur": rate,
        "eur_to_usd": round(1 / rate, 4) if rate else None,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


# ============== Shipments Grouped View ==============

@app.get("/api/shipments")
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


@app.get("/api/fret/{fret_id}/shipments")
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

@app.get("/api/v2/shipments")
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


@app.get("/api/v2/outgoing-shipments")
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


@app.get("/api/v2/shipments/{shipment_id}")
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


@app.patch("/api/v2/shipments/{shipment_id}")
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


@app.delete("/api/v2/shipments/{shipment_id}")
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


@app.post("/api/v2/shipments/{shipment_id}/notes")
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


@app.delete("/api/v2/shipments/{shipment_id}/notes/{note_id}")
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


@app.get("/api/v2/invoices/all")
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


@app.get("/api/v2/accounting/summary")
async def get_accounting_summary_v2(
    year: Optional[int] = None,
    month: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """Get accounting summary with paid/pending breakdown."""
    # Default to current year/month
    if year is None:
        year = datetime.now().year
    if month is None:
        month = datetime.now().month

    # Query all shipments for the period
    query = db.query(Shipment)

    # Note: This will be based on shipment_date - you might want invoice_date
    # For now, let's use shipment costs with invoice_date

    # Get all costs for the period
    costs_query = db.query(ShipmentCost)
    if year and month:
        from datetime import date
        start_date = date(year, month, 1)
        if month == 12:
            end_date = date(year + 1, 1, 1)
        else:
            end_date = date(year, month + 1, 1)
        costs_query = costs_query.filter(
            ShipmentCost.invoice_date >= start_date,
            ShipmentCost.invoice_date < end_date
        )
    elif year:
        from datetime import date
        start_date = date(year, 1, 1)
        end_date = date(year + 1, 1, 1)
        costs_query = costs_query.filter(
            ShipmentCost.invoice_date >= start_date,
            ShipmentCost.invoice_date < end_date
        )

    costs = costs_query.all()

    # Calculate totals
    fret_paid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fret" and c.status == "paid")
    fret_unpaid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fret" and c.status != "paid")
    fddq_paid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fddq" and c.status == "paid")
    fddq_unpaid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fddq" and c.status != "paid")

    total_paid = fret_paid + fddq_paid
    total_unpaid = fret_unpaid + fddq_unpaid

    # Get overdue invoices
    today = datetime.now().date()
    overdue = [c for c in costs if c.status != "paid" and c.due_date and c.due_date < today]

    return {
        "period": {
            "year": year,
            "month": month
        },
        "fret": {
            "paid": round(fret_paid, 2),
            "unpaid": round(fret_unpaid, 2),
            "total": round(fret_paid + fret_unpaid, 2),
            "count_paid": len([c for c in costs if c.cost_type == "fret" and c.status == "paid"]),
            "count_unpaid": len([c for c in costs if c.cost_type == "fret" and c.status != "paid"])
        },
        "fddq": {
            "paid": round(fddq_paid, 2),
            "unpaid": round(fddq_unpaid, 2),
            "total": round(fddq_paid + fddq_unpaid, 2),
            "count_paid": len([c for c in costs if c.cost_type == "fddq" and c.status == "paid"]),
            "count_unpaid": len([c for c in costs if c.cost_type == "fddq" and c.status != "paid"])
        },
        "totals": {
            "paid": round(total_paid, 2),
            "unpaid": round(total_unpaid, 2),
            "total": round(total_paid + total_unpaid, 2)
        },
        "overdue": {
            "count": len(overdue),
            "amount": round(sum(float(c.amount_eur or 0) for c in overdue), 2)
        }
    }


@app.get("/api/sync/current")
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


# ============== Debug Endpoint ==============

@app.get("/api/debug")
def debug_info(db: Session = Depends(get_db)):
    """Debug endpoint to check database state."""
    # Count records
    fret_count = db.query(FretInvoice).count()
    fret_with_pdf = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count()

    doc_count = db.query(FretDocument).count()
    doc_with_pdf = db.query(FretDocument).filter(FretDocument.pdf_path.isnot(None)).count()
    doc_parsed = db.query(FretDocument).filter(FretDocument.parsed == True).count()

    awb_count = db.query(AwbEntry).count()

    fddq_count = db.query(FddqInvoice).count()
    fddq_with_pdf = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).count()
    fddq_with_awb = db.query(FddqInvoice).filter(FddqInvoice.awb_number.isnot(None)).count()

    match_count = db.query(InvoiceMatch).count()

    # Sample data
    sample_fddq = db.query(FddqInvoice).limit(5).all()
    sample_awb = db.query(AwbEntry).limit(5).all()

    # Check PDF storage
    pdf_path = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
    pdf_files = list(pdf_path.rglob("*.pdf")) if pdf_path.exists() else []

    return {
        "fret_invoices": {
            "total": fret_count,
            "with_pdf": fret_with_pdf
        },
        "fret_documents": {
            "total": doc_count,
            "with_pdf": doc_with_pdf,
            "parsed": doc_parsed
        },
        "awb_entries": {
            "total": awb_count,
            "sample": [
                {"awb": e.awb_number, "origin": e.origin, "dest": e.destination}
                for e in sample_awb
            ]
        },
        "fddq_invoices": {
            "total": fddq_count,
            "with_pdf": fddq_with_pdf,
            "with_awb": fddq_with_awb,
            "sample": [
                {"number": f.invoice_number, "awb": f.awb_number, "pdf": f.pdf_path}
                for f in sample_fddq
            ]
        },
        "matches": {
            "total": match_count
        },
        "pdf_storage": {
            "path": str(pdf_path),
            "exists": pdf_path.exists(),
            "file_count": len(pdf_files),
            "sample_files": [str(f.name) for f in pdf_files[:10]]
        }
    }


@app.get("/api/debug/parsing-errors")
def get_parsing_errors(
    document_type: Optional[str] = Query(None, description="Filter by document type (fddq, ob, antelope)"),
    resolved: Optional[bool] = Query(None, description="Filter by resolved status"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """
    Get parsing errors for debugging and quality monitoring.

    Returns list of parsing errors with summary statistics.
    """
    query = db.query(ParsingError)

    if document_type:
        query = query.filter(ParsingError.document_type == document_type)
    if resolved is not None:
        query = query.filter(ParsingError.resolved == resolved)

    total = query.count()
    errors = query.order_by(desc(ParsingError.created_at)).offset(offset).limit(limit).all()

    # Summary by type
    summary = db.query(
        ParsingError.document_type,
        ParsingError.error_type,
        func.count(ParsingError.id).label("count")
    ).filter(
        ParsingError.resolved == False
    ).group_by(
        ParsingError.document_type,
        ParsingError.error_type
    ).all()

    return {
        "total": total,
        "unresolved_summary": [
            {"document_type": s[0], "error_type": s[1], "count": s[2]}
            for s in summary
        ],
        "errors": [
            {
                "id": e.id,
                "document_type": e.document_type,
                "document_name": e.document_name,
                "document_path": e.document_path,
                "error_type": e.error_type,
                "field_name": e.field_name,
                "error_message": e.error_message,
                "actual_value": e.actual_value,
                "expected_value": e.expected_value,
                "resolved": e.resolved,
                "created_at": e.created_at.isoformat() if e.created_at else None
            }
            for e in errors
        ]
    }


@app.post("/api/debug/parsing-errors/{error_id}/resolve")
def resolve_parsing_error(error_id: int, db: Session = Depends(get_db)):
    """Mark a parsing error as resolved."""
    error = db.query(ParsingError).filter(ParsingError.id == error_id).first()
    if not error:
        raise HTTPException(status_code=404, detail="Error not found")

    error.resolved = True
    db.commit()
    return {"success": True, "id": error_id}


@app.delete("/api/debug/parsing-errors")
def clear_resolved_errors(db: Session = Depends(get_db)):
    """Delete all resolved parsing errors."""
    deleted = db.query(ParsingError).filter(ParsingError.resolved == True).delete()
    db.commit()
    return {"deleted": deleted}


@app.get("/api/debug/fddq/{invoice_id}")
def debug_fddq_pdf(invoice_id: int, db: Session = Depends(get_db)):
    """Debug: View raw text extracted from a FDDQ PDF."""
    import pdfplumber

    fddq = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()
    if not fddq:
        raise HTTPException(status_code=404, detail="FDDQ not found")

    if not fddq.pdf_path:
        return {"error": "No PDF path", "invoice": fddq.invoice_number}

    pdf_path = Path(fddq.pdf_path)
    if not pdf_path.exists():
        return {"error": "PDF file not found", "path": str(pdf_path)}

    try:
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                text += f"\n=== PAGE {i+1} ===\n{page_text}"

        # Try to find AWB patterns
        awb_patterns = [
            (r"AWB[:\s]*(\d{10})", "AWB: followed by 10 digits"),
            (r"N°\s*AWB[:\s]*(\d{10})", "N° AWB: followed by 10 digits"),
            (r"LTA[:\s]*(\d{10})", "LTA: followed by 10 digits"),
            (r"Airwaybill[:\s]*(\d{10})", "Airwaybill: followed by 10 digits"),
            (r"\b(\d{10})\b", "Any 10-digit number"),
        ]

        found_patterns = []
        for pattern, desc in awb_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                found_patterns.append({"pattern": desc, "matches": matches})

        return {
            "invoice_number": fddq.invoice_number,
            "pdf_path": str(pdf_path),
            "raw_text": text,
            "text_length": len(text),
            "found_patterns": found_patterns
        }
    except Exception as e:
        return {"error": str(e), "path": str(pdf_path)}


@app.get("/api/debug/fret/{invoice_id}")
def debug_fret_pdf(invoice_id: int, db: Session = Depends(get_db)):
    """Debug: View raw text extracted from a FRET (Antelope) PDF and test parsing."""
    import pdfplumber

    fret = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    if not fret:
        raise HTTPException(status_code=404, detail="FRET invoice not found")

    result = {
        "invoice_number": fret.invoice_number,
        "current_amount": float(fret.amount) if fret.amount else None,
        "pdf_path": fret.pdf_path,
        "exchange_rate": float(fret.exchange_rate) if fret.exchange_rate else None,
    }

    if not fret.pdf_path:
        result["error"] = "No PDF path set for this invoice"
        return result

    pdf_path = Path(fret.pdf_path)
    if not pdf_path.exists():
        result["error"] = f"PDF file not found at: {pdf_path}"
        return result

    try:
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                text += f"\n=== PAGE {i+1} ===\n{page_text}"

        result["raw_text"] = text
        result["text_length"] = len(text)

        # Test the Antelope parser
        parsed = PdfParser.parse_antelope_invoice(str(pdf_path))
        result["parsed_data"] = {
            "total_eur": parsed.get("total_eur"),
            "exchange_rate": parsed.get("exchange_rate"),
            "sequence_number": parsed.get("sequence_number"),
            "shipment_count": parsed.get("shipment_count"),
            "payment_date": parsed.get("payment_date").isoformat() if parsed.get("payment_date") else None,
            "amount_due": parsed.get("amount_due"),
        }

        # Find Total patterns in text - using the STRICT pattern
        import re

        # Strict pattern: 1-3 digits, then optional groups of space+3digits, then comma/dot+2digits
        strict_amount_pattern = r"(\d{1,3}(?:[\s\xa0]\d{3})*[,\.]\d{2})"
        total_patterns = [
            (r"(?:^|\n)\s*Total\s+" + strict_amount_pattern + r"\s*€", "Standalone Total (strict)"),
            (r"[Tt]otal\s+" + strict_amount_pattern + r"\s*€", "Any Total with € (strict)"),
            (r"[Tt]otal\s+([\d\s,\.]+)\s*€", "Any Total with € (loose)"),  # For comparison
        ]
        found_totals = []
        for pattern, desc in total_patterns:
            matches = re.findall(pattern, text, re.MULTILINE)
            if matches:
                found_totals.append({"pattern": desc, "matches": matches})
        result["found_totals"] = found_totals

        # Show lines containing "Total" for manual inspection
        total_lines = [line.strip() for line in text.split('\n') if 'Total' in line or 'total' in line]
        result["lines_with_total"] = total_lines[:10]  # First 10

        return result
    except Exception as e:
        result["error"] = str(e)
        return result


@app.get("/api/debug/fret-list")
def debug_fret_list(limit: int = 10, db: Session = Depends(get_db)):
    """Debug: List FRET invoices with their PDF and amount status."""
    frets = db.query(FretInvoice).order_by(FretInvoice.invoice_date.desc()).limit(limit).all()

    result = []
    for fret in frets:
        result.append({
            "id": fret.id,
            "invoice_number": fret.invoice_number,
            "amount": float(fret.amount) if fret.amount else None,
            "pdf_path": fret.pdf_path,
            "has_pdf": bool(fret.pdf_path),
            "pdf_exists": Path(fret.pdf_path).exists() if fret.pdf_path else False,
        })

    return {
        "total_fret": db.query(FretInvoice).count(),
        "with_pdf_path": db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count(),
        "with_amount": db.query(FretInvoice).filter(FretInvoice.amount.isnot(None), FretInvoice.amount > 0).count(),
        "invoices": result
    }


@app.get("/api/debug/fddq-list")
def debug_fddq_list(limit: int = 20, db: Session = Depends(get_db)):
    """Debug: List FDDQ invoices with their documents status."""
    fddqs = db.query(FddqInvoice).order_by(FddqInvoice.invoice_date.desc()).limit(limit).all()

    result = []
    for fddq in fddqs:
        docs = db.query(FddqDocument).filter(FddqDocument.fddq_invoice_id == fddq.id).all()
        docs_info = [{
            "name": d.document_name,
            "type": d.document_type,
            "has_pdf": bool(d.pdf_path),
            "pdf_exists": Path(d.pdf_path).exists() if d.pdf_path else False
        } for d in docs]

        result.append({
            "id": fddq.id,
            "invoice_number": fddq.invoice_number,
            "odoo_id": fddq.odoo_id,
            "pdf_path": fddq.pdf_path,
            "has_pdf": bool(fddq.pdf_path),
            "pdf_exists": Path(fddq.pdf_path).exists() if fddq.pdf_path else False,
            "documents_count": len(docs),
            "documents": docs_info
        })

    total_docs = db.query(FddqDocument).count()
    docs_with_pdf = db.query(FddqDocument).filter(FddqDocument.pdf_path.isnot(None)).count()

    return {
        "total_fddq": db.query(FddqInvoice).count(),
        "with_pdf_path": db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).count(),
        "total_fddq_documents": total_docs,
        "documents_with_pdf": docs_with_pdf,
        "invoices": result
    }


@app.post("/api/reparse")
def reparse_documents(db: Session = Depends(get_db)):
    """Force re-parse all documents and re-run matching."""
    # Reset parsed status
    db.query(FretDocument).update({FretDocument.parsed: False})
    db.query(AwbEntry).delete()
    db.query(InvoiceMatch).delete()
    db.commit()

    # Re-parse documents
    docs = db.query(FretDocument).filter(FretDocument.pdf_path.isnot(None)).all()
    matcher = InvoiceMatcher(db)

    parsed_count = 0
    awb_count = 0
    for doc in docs:
        try:
            count = matcher.parse_and_store_document(doc)
            awb_count += count
            parsed_count += 1
            print(f"Parsed {doc.document_name}: {count} AWBs")
        except Exception as e:
            print(f"Error parsing {doc.document_name}: {e}")

    # Re-parse FDDQ for AWB
    fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
    fddq_awb_count = 0
    for fddq in fddqs:
        try:
            if matcher.update_fddq_awb(fddq):
                fddq_awb_count += 1
                print(f"FDDQ {fddq.invoice_number}: AWB {fddq.awb_number}")
        except Exception as e:
            print(f"Error parsing FDDQ {fddq.invoice_number}: {e}")

    # Run matching
    match_stats = matcher.run_matching()

    return {
        "documents_parsed": parsed_count,
        "awb_extracted": awb_count,
        "fddq_with_awb": fddq_awb_count,
        "matching": match_stats
    }


@app.post("/api/reparse-ob-addresses")
def reparse_ob_addresses(db: Session = Depends(get_db)):
    """
    Re-parse OB/IB documents to extract SHPR/CNEE addresses with improved parser.
    Updates existing AwbEntry and Shipment records without deleting data.
    """
    import time
    start_time = time.time()

    # Get all OB/IB documents with PDFs
    docs = db.query(FretDocument).filter(
        FretDocument.pdf_path.isnot(None),
        FretDocument.document_type.in_(['OB', 'IB'])
    ).all()

    if not docs:
        return {"total_documents": 0, "message": "No OB/IB documents found"}

    logger.info(f"[REPARSE] Starting OB/IB address re-parse for {len(docs)} documents")

    updated_awb = 0
    updated_shipments = 0
    errors = []

    for doc in docs:
        try:
            # Parse the document
            parsed = PdfParser.parse_ob_ib(doc.pdf_path)

            for awb_entry in parsed.get("awb_entries", []):
                awb_number = awb_entry.get("awb_number")
                if not awb_number:
                    continue

                # Update AwbEntry
                existing_awb = db.query(AwbEntry).filter(
                    AwbEntry.awb_number == awb_number,
                    AwbEntry.fret_document_id == doc.id
                ).first()

                if existing_awb:
                    # Update address fields
                    if awb_entry.get("shipper_name"):
                        existing_awb.shipper_name = awb_entry["shipper_name"]
                    if awb_entry.get("shipper_address"):
                        existing_awb.shipper_address = awb_entry["shipper_address"]
                    if awb_entry.get("consignee_name"):
                        existing_awb.consignee_name = awb_entry["consignee_name"]
                    if awb_entry.get("consignee_address"):
                        existing_awb.consignee_address = awb_entry["consignee_address"]
                    updated_awb += 1

                # Update Shipment
                shipment = db.query(Shipment).filter(
                    Shipment.awb_number == awb_number
                ).first()

                if shipment:
                    if awb_entry.get("shipper_name"):
                        shipment.shipper_name = awb_entry["shipper_name"]
                    if awb_entry.get("shipper_address"):
                        shipment.shipper_address = awb_entry["shipper_address"]
                    if awb_entry.get("consignee_name"):
                        shipment.consignee_name = awb_entry["consignee_name"]
                    if awb_entry.get("consignee_address"):
                        shipment.consignee_address = awb_entry["consignee_address"]

                    # Recalculate direction with updated address info
                    shipment.direction = determine_shipment_direction(
                        shipment.origin, shipment.destination,
                        shipment.shipper_name, shipment.shipper_address,
                        shipment.consignee_name, shipment.consignee_address
                    )

                    updated_shipments += 1

            db.commit()
            logger.debug(f"[REPARSE] Parsed {doc.document_name}")

        except Exception as e:
            logger.error(f"[REPARSE] Error parsing {doc.document_name}: {e}")
            errors.append({"document": doc.document_name, "error": str(e)})

    elapsed = time.time() - start_time
    logger.info(f"[REPARSE] OB/IB address re-parse complete: {updated_awb} AWB, {updated_shipments} shipments in {elapsed:.2f}s")

    return {
        "total_documents": len(docs),
        "updated_awb_entries": updated_awb,
        "updated_shipments": updated_shipments,
        "errors": errors,
        "elapsed_seconds": round(elapsed, 2),
        "message": f"Re-parsed {len(docs)} documents, updated {updated_awb} AWB entries and {updated_shipments} shipments"
    }


@app.post("/api/reparse-fddq-amounts")
def reparse_fddq_amounts(db: Session = Depends(get_db)):
    """
    Force re-parse ALL FDDQ invoice amounts from PDFs using parallel processing.
    Uses all available CPU cores for maximum speed.
    """
    import time
    from .parallel_parser import parse_fddq_batch, CPU_COUNT

    start_time = time.time()
    logger.info(f"Starting parallel FDDQ amount re-parse with {CPU_COUNT} workers")

    # Get all FDDQ with PDFs
    fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
    if not fddqs:
        return {"total_fddq": 0, "amounts_updated": 0, "errors": [], "message": "No FDDQ invoices with PDFs found"}

    # Create mapping of path -> fddq for quick lookup
    path_to_fddq = {fddq.pdf_path: fddq for fddq in fddqs}
    pdf_paths = list(path_to_fddq.keys())

    # Parse all PDFs in parallel
    parse_results = parse_fddq_batch(pdf_paths)

    # Update database with results
    updated_count = 0
    errors = []

    for path, result in parse_results.items():
        fddq = path_to_fddq.get(path)
        if not fddq:
            continue

        if result["error"]:
            errors.append(f"{fddq.invoice_number}: {result['error']}")
            continue

        data = result["data"]
        if not data:
            continue

        old_amount = float(fddq.amount) if fddq.amount else None

        # Update fields from parsed data
        if data.get("awb_number"):
            fddq.awb_number = data["awb_number"]
        if data.get("ddq_reference"):
            fddq.ddq_reference = data["ddq_reference"]
        if data.get("customs_value"):
            fddq.customs_value = data["customs_value"]
        if data.get("shipper_name"):
            fddq.shipper_name = data["shipper_name"]
        if data.get("shipper_address"):
            fddq.shipper_address = data["shipper_address"]
        if data.get("consignee_name"):
            fddq.consignee_name = data["consignee_name"]
        if data.get("consignee_address"):
            fddq.consignee_address = data["consignee_address"]
        # Accept 0.00 as valid amount (non-taxable items)
        if data.get("total_amount") is not None:
            fddq.amount = data["total_amount"]

        new_amount = float(fddq.amount) if fddq.amount else None
        if old_amount != new_amount:
            updated_count += 1
            logger.info(f"FDDQ {fddq.invoice_number}: {old_amount} -> {new_amount}")

    # Commit all changes at once
    db.commit()

    elapsed = time.time() - start_time
    logger.info(f"FDDQ re-parse complete: {updated_count} amounts updated in {elapsed:.2f}s")

    return {
        "total_fddq": len(fddqs),
        "amounts_updated": updated_count,
        "errors": errors,
        "elapsed_seconds": round(elapsed, 2),
        "workers_used": CPU_COUNT,
        "message": f"Re-parsed {len(fddqs)} FDDQ invoices in {elapsed:.1f}s, updated {updated_count} amounts"
    }


@app.post("/api/reparse-fret-amounts")
def reparse_fret_amounts(db: Session = Depends(get_db)):
    """
    Force re-parse ALL FRET invoice amounts from PDFs (Antelope invoices) using parallel processing.
    Uses all available CPU cores for maximum speed.
    """
    import time
    from .parallel_parser import parse_antelope_batch, CPU_COUNT

    start_time = time.time()
    logger.info(f"Starting parallel FRET amount re-parse with {CPU_COUNT} workers")

    # Get diagnostic counts
    total_fret_count = db.query(FretInvoice).count()
    fret_with_pdf_count = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count()
    fret_with_empty_pdf = db.query(FretInvoice).filter(FretInvoice.pdf_path == "").count()

    # Get all FRET invoices with PDFs
    frets = db.query(FretInvoice).filter(
        FretInvoice.pdf_path.isnot(None),
        FretInvoice.pdf_path != ""
    ).all()

    if not frets:
        return {
            "total_fret_in_db": total_fret_count,
            "fret_with_pdf_path": fret_with_pdf_count,
            "fret_with_empty_pdf": fret_with_empty_pdf,
            "amounts_updated": 0,
            "errors": [],
            "message": "No FRET invoices with PDF paths found"
        }

    # Check which files actually exist
    existing_files = []
    missing_files = []
    path_to_fret = {}

    for fret in frets:
        if os.path.exists(fret.pdf_path):
            existing_files.append(fret.pdf_path)
            path_to_fret[fret.pdf_path] = fret
        else:
            missing_files.append({
                "invoice": fret.invoice_number,
                "path": fret.pdf_path
            })

    if not existing_files:
        return {
            "total_fret_in_db": total_fret_count,
            "fret_with_pdf_path": len(frets),
            "files_exist": 0,
            "files_missing": len(missing_files),
            "missing_files_sample": missing_files[:5],  # Show first 5
            "amounts_updated": 0,
            "errors": [],
            "message": "No PDF files found on disk"
        }

    # Parse all existing PDFs in parallel
    parse_results = parse_antelope_batch(existing_files)

    # Update database with results
    updated_count = 0
    errors = []
    no_amount_found = []
    parsed_amounts = []

    for path, result in parse_results.items():
        fret = path_to_fret.get(path)
        if not fret:
            continue

        if result["error"]:
            errors.append(f"{fret.invoice_number}: {result['error']}")
            continue

        data = result["data"]
        if not data:
            errors.append(f"{fret.invoice_number}: No data returned from parser")
            continue

        old_amount = float(fret.amount) if fret.amount else None

        # Track what was parsed
        if data.get("total_eur"):
            parsed_amounts.append({
                "invoice": fret.invoice_number,
                "old": old_amount,
                "new": data["total_eur"]
            })
            fret.amount = data["total_eur"]
        else:
            no_amount_found.append(fret.invoice_number)

        if data.get("exchange_rate"):
            fret.exchange_rate = data["exchange_rate"]
        if data.get("shipment_count"):
            fret.shipment_count = data["shipment_count"]
        if data.get("total_weight_kg"):
            fret.total_weight_kg = data["total_weight_kg"]
        if data.get("sequence_number"):
            fret.sequence_number = data["sequence_number"]

        new_amount = float(fret.amount) if fret.amount else None
        if old_amount != new_amount:
            updated_count += 1
            logger.info(f"FRET {fret.invoice_number}: {old_amount} -> {new_amount}")

    # Commit FRET updates
    db.commit()

    # Also update ShipmentCost records that reference these FRET invoices
    # This fixes the EUR amounts when exchange_rate was corrected
    shipment_costs_updated = 0
    for path, result in parse_results.items():
        fret = path_to_fret.get(path)
        if not fret or not result.get("data"):
            continue

        data = result["data"]
        new_rate = data.get("exchange_rate")
        if not new_rate:
            continue

        # Find ShipmentCosts linked to this FRET invoice by invoice_number
        costs = db.query(ShipmentCost).filter(
            ShipmentCost.cost_type == "fret",
            ShipmentCost.invoice_number == fret.invoice_number
        ).all()

        for cost in costs:
            # cost.amount contains USD, we need to recalculate amount_eur with new rate
            if cost.exchange_rate != new_rate and cost.amount:
                old_eur = cost.amount_eur
                cost.exchange_rate = new_rate
                cost.amount_eur = round(float(cost.amount) * new_rate, 2)
                shipment_costs_updated += 1
                logger.info(f"ShipmentCost {cost.id}: rate {cost.exchange_rate}, EUR {old_eur} -> {cost.amount_eur}")

    db.commit()

    elapsed = time.time() - start_time
    logger.info(f"FRET re-parse complete: {updated_count} amounts updated, {shipment_costs_updated} shipment costs recalculated in {elapsed:.2f}s")

    return {
        "total_fret_in_db": total_fret_count,
        "fret_with_pdf_path": len(frets),
        "files_exist": len(existing_files),
        "files_missing": len(missing_files),
        "missing_files_sample": missing_files[:3] if missing_files else [],
        "parsed_successfully": len(parsed_amounts),
        "no_amount_found": len(no_amount_found),
        "no_amount_invoices": no_amount_found[:5] if no_amount_found else [],
        "amounts_updated": updated_count,
        "shipment_costs_updated": shipment_costs_updated,
        "parsed_amounts_sample": parsed_amounts[:5] if parsed_amounts else [],
        "errors": errors[:10],  # Limit errors shown
        "total_errors": len(errors),
        "elapsed_seconds": round(elapsed, 2),
        "workers_used": CPU_COUNT,
        "message": f"Re-parsed {len(existing_files)} FRET PDFs in {elapsed:.1f}s, updated {updated_count} amounts, {shipment_costs_updated} shipment costs"
    }


@app.get("/api/reparse-stream/{parse_type}")
async def reparse_stream(parse_type: str, db: Session = Depends(get_db)):
    """
    Stream reparse progress via SSE.
    parse_type can be: 'fddq', 'fret', 'all'
    """
    import time
    import queue
    import threading
    from .parallel_parser import parse_fddq_batch, parse_antelope_batch, CPU_COUNT

    progress_queue = queue.Queue()

    def progress_callback(completed, total, current_file):
        progress_queue.put({
            "completed": completed,
            "total": total,
            "percent": round((completed / total) * 100, 1) if total > 0 else 0,
            "current_file": os.path.basename(current_file) if current_file else None
        })

    def run_reparse():
        """Run reparse in a thread."""
        start_time = time.time()
        results = {"fddq": None, "fret": None, "errors": []}

        try:
            if parse_type in ('fddq', 'all'):
                progress_queue.put({"phase": "fddq", "message": "Parsing FDDQ invoices..."})
                fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
                path_to_fddq = {fddq.pdf_path: fddq for fddq in fddqs}
                pdf_paths = list(path_to_fddq.keys())

                if pdf_paths:
                    parse_results = parse_fddq_batch(pdf_paths, progress_callback=progress_callback)

                    updated = 0
                    for path, result in parse_results.items():
                        fddq = path_to_fddq.get(path)
                        if not fddq or result["error"]:
                            if result["error"]:
                                results["errors"].append(f"FDDQ {fddq.invoice_number if fddq else path}: {result['error']}")
                            continue

                        data = result["data"]
                        if data:
                            old_amount = float(fddq.amount) if fddq.amount else None
                            if data.get("awb_number"):
                                fddq.awb_number = data["awb_number"]
                            if data.get("ddq_reference"):
                                fddq.ddq_reference = data["ddq_reference"]
                            if data.get("total_amount") is not None:
                                fddq.amount = data["total_amount"]
                            if old_amount != (float(fddq.amount) if fddq.amount else None):
                                updated += 1

                    db.commit()
                    results["fddq"] = {"total": len(fddqs), "updated": updated}

            if parse_type in ('fret', 'all'):
                progress_queue.put({"phase": "fret", "message": "Parsing FRET invoices..."})
                frets = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).all()
                path_to_fret = {fret.pdf_path: fret for fret in frets}
                pdf_paths = list(path_to_fret.keys())

                if pdf_paths:
                    parse_results = parse_antelope_batch(pdf_paths, progress_callback=progress_callback)

                    updated = 0
                    for path, result in parse_results.items():
                        fret = path_to_fret.get(path)
                        if not fret or result["error"]:
                            if result["error"]:
                                results["errors"].append(f"FRET {fret.invoice_number if fret else path}: {result['error']}")
                            continue

                        data = result["data"]
                        if data:
                            old_amount = float(fret.amount) if fret.amount else None
                            if data.get("total_eur") is not None:
                                fret.amount = data["total_eur"]
                            if data.get("exchange_rate"):
                                fret.exchange_rate = data["exchange_rate"]
                            if data.get("sequence_number"):
                                fret.sequence_number = data["sequence_number"]
                            if old_amount != (float(fret.amount) if fret.amount else None):
                                updated += 1

                    db.commit()

                    # Update ShipmentCost records with new exchange rates
                    progress_queue.put({"phase": "fret", "message": "Updating shipment costs..."})
                    shipment_costs_updated = 0
                    for path, result in parse_results.items():
                        fret = path_to_fret.get(path)
                        if not fret or result.get("error"):
                            continue

                        data = result.get("data", {})
                        new_rate = data.get("exchange_rate")
                        if not new_rate:
                            continue

                        # Find ShipmentCost records for this FRET invoice
                        costs = db.query(ShipmentCost).filter(
                            ShipmentCost.cost_type == "fret",
                            ShipmentCost.invoice_number == fret.invoice_number
                        ).all()

                        for cost in costs:
                            # Recalculate amount_eur with new rate if it changed
                            if cost.exchange_rate != new_rate and cost.amount:
                                cost.exchange_rate = new_rate
                                cost.amount_eur = round(float(cost.amount) * new_rate, 2)
                                shipment_costs_updated += 1

                    db.commit()
                    results["fret"] = {"total": len(frets), "updated": updated, "shipment_costs_updated": shipment_costs_updated}

            elapsed = time.time() - start_time
            progress_queue.put({
                "phase": "completed",
                "results": results,
                "elapsed_seconds": round(elapsed, 2),
                "workers_used": CPU_COUNT
            })

        except Exception as e:
            logger.error(f"Reparse error: {e}")
            progress_queue.put({"phase": "error", "error": str(e)})

        finally:
            progress_queue.put(None)  # Signal end

    # Start reparse in thread
    thread = threading.Thread(target=run_reparse)
    thread.start()

    async def generate():
        while True:
            try:
                item = progress_queue.get(timeout=30)
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
            except queue.Empty:
                yield f"data: {json.dumps({'heartbeat': True})}\n\n"
            await asyncio.sleep(0.1)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.post("/api/fix-amounts")
def fix_invoice_amounts(db: Session = Depends(get_db)):
    """
    Fix FDDQ invoices with invalid amounts (e.g., AWB number as amount).
    Also re-create shipment costs with correct amounts.
    """
    from .matcher import InvoiceMatcher
    matcher = InvoiceMatcher(db)

    fixed_fddq = 0
    fixed_shipments = 0

    # Fix FDDQ invoices with invalid amounts (> 10000€ likely means AWB was parsed as amount)
    fddqs = db.query(FddqInvoice).filter(
        or_(
            FddqInvoice.amount > 10000,
            FddqInvoice.amount.is_(None)
        )
    ).all()

    for fddq in fddqs:
        old_amount = fddq.amount
        if fddq.pdf_path:
            matcher.update_fddq_awb(fddq)
            if fddq.amount != old_amount and fddq.amount and fddq.amount < 10000:
                fixed_fddq += 1
                print(f"Fixed FDDQ {fddq.invoice_number}: {old_amount} -> {fddq.amount}")

    # Re-create shipment costs
    # First delete existing ShipmentCost and Shipment records
    db.query(ShipmentCost).delete()
    db.query(Shipment).delete()
    db.commit()

    # Re-create shipments from data
    import asyncio
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        fixed_shipments = loop.run_until_complete(create_shipments_from_data(db))
    finally:
        loop.close()

    return {
        "fddq_fixed": fixed_fddq,
        "shipments_recreated": fixed_shipments,
        "message": f"Fixed {fixed_fddq} FDDQ invoices and recreated {fixed_shipments} shipments"
    }


# ============== Accounting Endpoints ==============

@app.get("/api/accounting/summary")
def get_accounting_summary(
    year: Optional[int] = Query(None, description="Filter by year"),
    month: Optional[int] = Query(None, ge=1, le=12, description="Filter by month"),
    season: Optional[int] = Query(None, description="Filter by season (start year, e.g., 2025 = Sept 2025 - Aug 2026)"),
    db: Session = Depends(get_db)
):
    """Get accounting summary with totals by status.

    Season filter: A season runs from September to August of the following year.
    Example: season=2025 means September 2025 to August 2026.
    """
    from sqlalchemy import extract, func, and_, or_
    from datetime import date

    # Base queries
    fret_query = db.query(FretInvoice)
    fddq_query = db.query(FddqInvoice)

    # Apply date filters - Season takes precedence over year/month
    if season:
        # Season = Sept of season_year to Aug of season_year+1
        season_start = date(season, 9, 1)  # September 1st
        season_end = date(season + 1, 8, 31)  # August 31st of next year

        fret_query = fret_query.filter(
            FretInvoice.invoice_date >= season_start,
            FretInvoice.invoice_date <= season_end
        )
        fddq_query = fddq_query.filter(
            FddqInvoice.invoice_date >= season_start,
            FddqInvoice.invoice_date <= season_end
        )
    else:
        if year:
            fret_query = fret_query.filter(extract('year', FretInvoice.invoice_date) == year)
            fddq_query = fddq_query.filter(extract('year', FddqInvoice.invoice_date) == year)
        if month:
            fret_query = fret_query.filter(extract('month', FretInvoice.invoice_date) == month)
            fddq_query = fddq_query.filter(extract('month', FddqInvoice.invoice_date) == month)

    # FRET totals - separate regular invoices from credit notes (avoirs)
    fret_all = fret_query.all()
    fret_regular = [f for f in fret_all if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
    fret_credit_notes = [f for f in fret_all if f.invoice_number and f.invoice_number.startswith("RDHL")]

    # Count only regular invoices (avoirs are not counted as invoices to pay)
    fret_total = len(fret_regular)
    fret_paid = len([f for f in fret_regular if f.status == "paid"])
    fret_unpaid = len([f for f in fret_regular if f.status != "paid"])
    fret_credit_notes_count = len(fret_credit_notes)

    # Calculate amounts: subtract credit note amounts from totals
    fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
    fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)

    # FRET total = regular invoices minus credit notes (no external FRET mixing)
    fddq_all = fddq_query.all()

    fret_amount_total = fret_regular_total - fret_credit_notes_total

    # For paid/unpaid: credit notes that are "paid" = refunds received (reduces net cash out)
    fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
    fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
    fret_amount_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

    fret_amount_unpaid = max(fret_amount_total - fret_amount_paid, 0)

    # FDDQ totals (using fddq_all already fetched above)
    fddq_total = len(fddq_all)
    fddq_paid = len([f for f in fddq_all if f.status == "paid"])
    fddq_unpaid = len([f for f in fddq_all if f.status != "paid"])
    fddq_amount_total = sum(float(f.amount or 0) for f in fddq_all)
    fddq_amount_paid = sum(float(f.amount or 0) for f in fddq_all if f.status == "paid")
    fddq_amount_unpaid = max(float(fddq_amount_total) - float(fddq_amount_paid), 0)

    # Overdue invoices (due date passed, not paid) - exclude credit notes
    today = datetime.now().date()
    fret_overdue = len([f for f in fret_regular if f.status != "paid" and f.due_date and f.due_date < today])
    fddq_overdue = fddq_query.filter(
        FddqInvoice.status != "paid",
        FddqInvoice.due_date < today
    ).count()

    return {
        "period": {
            "year": year,
            "month": month,
            "season": season,
            "season_label": f"Sept {season} - Aout {season + 1}" if season else None
        },
        "fret": {
            "total_count": fret_total,
            "paid_count": fret_paid,
            "unpaid_count": fret_unpaid,
            "overdue_count": fret_overdue,
            "total_amount": float(fret_amount_total),
            "paid_amount": float(fret_amount_paid),
            "unpaid_amount": float(fret_amount_unpaid),
            "credit_notes_count": fret_credit_notes_count,
            "credit_notes_amount": float(fret_credit_notes_total)
        },
        "fddq": {
            "total_count": fddq_total,
            "paid_count": fddq_paid,
            "unpaid_count": fddq_unpaid,
            "overdue_count": fddq_overdue,
            "total_amount": float(fddq_amount_total),
            "paid_amount": float(fddq_amount_paid),
            "unpaid_amount": float(fddq_amount_unpaid)
        },
        "combined": {
            "total_amount": float(fret_amount_total) + float(fddq_amount_total),
            "paid_amount": min(float(fret_amount_paid) + float(fddq_amount_paid), float(fret_amount_total) + float(fddq_amount_total)),
            "unpaid_amount": max(float(fret_amount_unpaid) + float(fddq_amount_unpaid), 0),
            "overdue_count": fret_overdue + fddq_overdue
        }
    }


@app.get("/api/accounting/monthly")
def get_monthly_breakdown(
    year: Optional[int] = Query(None, description="Year for breakdown"),
    season: Optional[int] = Query(None, description="Season start year (e.g., 2025 = Sept 2025 - Aug 2026)"),
    db: Session = Depends(get_db)
):
    """Get monthly breakdown of invoices for a year or season.

    Season mode: Returns months from September to August, spanning two calendar years.
    """
    from sqlalchemy import extract, func

    # Default to current year if neither is provided
    if not year and not season:
        year = datetime.now().year

    months = []

    if season:
        # Season mode: Sept(Y) -> Aug(Y+1)
        # Month order: 9, 10, 11, 12 (year=season), 1, 2, 3, 4, 5, 6, 7, 8 (year=season+1)
        month_sequence = [
            (season, 9), (season, 10), (season, 11), (season, 12),
            (season + 1, 1), (season + 1, 2), (season + 1, 3), (season + 1, 4),
            (season + 1, 5), (season + 1, 6), (season + 1, 7), (season + 1, 8)
        ]

        for yr, month in month_sequence:
            # FRET for this month - separate regular invoices from credit notes (avoirs)
            fret_invoices = db.query(FretInvoice).filter(
                extract('year', FretInvoice.invoice_date) == yr,
                extract('month', FretInvoice.invoice_date) == month
            ).all()

            fret_regular = [f for f in fret_invoices if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
            fret_credit_notes = [f for f in fret_invoices if f.invoice_number and f.invoice_number.startswith("RDHL")]

            # Calculate net amounts (regular - credit notes)
            fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
            fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)
            fret_total = fret_regular_total - fret_credit_notes_total

            fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
            fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
            fret_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

            # FDDQ for this month
            fddq_invoices = db.query(FddqInvoice).filter(
                extract('year', FddqInvoice.invoice_date) == yr,
                extract('month', FddqInvoice.invoice_date) == month
            ).all()

            fddq_total = sum(float(f.amount or 0) for f in fddq_invoices)
            fddq_paid = sum(float(f.amount or 0) for f in fddq_invoices if f.status == "paid")

            months.append({
                "month": month,
                "year": yr,
                "fret": {
                    "count": len(fret_regular),
                    "total": fret_total,
                    "paid": fret_paid,
                    "unpaid": max(fret_total - fret_paid, 0),
                    "credit_notes_count": len(fret_credit_notes),
                    "credit_notes_amount": fret_credit_notes_total
                },
                "fddq": {
                    "count": len(fddq_invoices),
                    "total": fddq_total,
                    "paid": fddq_paid,
                    "unpaid": max(fddq_total - fddq_paid, 0)
                },
                "combined_total": fret_total + fddq_total,
                "combined_paid": min(fret_paid + fddq_paid, fret_total + fddq_total),
                "fret_total": fret_total,
                "fddq_total": fddq_total
            })

        return {
            "season": season,
            "season_label": f"Sept {season} - Aout {season + 1}",
            "months": months,
            "yearly_total": sum(m["combined_total"] for m in months),
            "yearly_paid": sum(m["combined_paid"] for m in months)
        }

    else:
        # Calendar year mode
        for month in range(1, 13):
            # FRET for this month - separate regular invoices from credit notes (avoirs)
            fret_invoices = db.query(FretInvoice).filter(
                extract('year', FretInvoice.invoice_date) == year,
                extract('month', FretInvoice.invoice_date) == month
            ).all()

            fret_regular = [f for f in fret_invoices if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
            fret_credit_notes = [f for f in fret_invoices if f.invoice_number and f.invoice_number.startswith("RDHL")]

            # Calculate net amounts (regular - credit notes)
            fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
            fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)
            fret_total = fret_regular_total - fret_credit_notes_total

            fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
            fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
            fret_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

            # FDDQ for this month
            fddq_invoices = db.query(FddqInvoice).filter(
                extract('year', FddqInvoice.invoice_date) == year,
                extract('month', FddqInvoice.invoice_date) == month
            ).all()

            fddq_total = sum(float(f.amount or 0) for f in fddq_invoices)
            fddq_paid = sum(float(f.amount or 0) for f in fddq_invoices if f.status == "paid")

            months.append({
                "month": month,
                "year": year,
                "fret": {
                    "count": len(fret_regular),
                    "total": fret_total,
                    "paid": fret_paid,
                    "unpaid": max(fret_total - fret_paid, 0),
                    "credit_notes_count": len(fret_credit_notes),
                    "credit_notes_amount": fret_credit_notes_total
                },
                "fddq": {
                    "count": len(fddq_invoices),
                    "total": fddq_total,
                    "paid": fddq_paid,
                    "unpaid": max(fddq_total - fddq_paid, 0)
                },
                "combined_total": fret_total + fddq_total,
                "combined_paid": min(fret_paid + fddq_paid, fret_total + fddq_total),
                "fret_total": fret_total,
                "fddq_total": fddq_total
            })

        return {
            "year": year,
            "months": months,
            "yearly_total": sum(m["combined_total"] for m in months),
            "yearly_paid": sum(m["combined_paid"] for m in months)
        }


@app.get("/api/accounting/overdue")
def get_overdue_invoices(db: Session = Depends(get_db)):
    """Get all overdue unpaid invoices."""
    today = datetime.now().date()

    # Exclude credit notes (RDHL) from overdue - they are refunds, not invoices to pay
    fret_overdue = db.query(FretInvoice).filter(
        FretInvoice.status != "paid",
        FretInvoice.due_date < today,
        ~FretInvoice.invoice_number.like("RDHL%")
    ).order_by(FretInvoice.due_date.asc()).all()

    fddq_overdue = db.query(FddqInvoice).filter(
        FddqInvoice.status != "paid",
        FddqInvoice.due_date < today
    ).order_by(FddqInvoice.due_date.asc()).all()

    def days_overdue(due_date):
        if due_date:
            return (today - due_date).days
        return 0

    return {
        "fret": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "amount": float(f.amount) if f.amount else 0,
                "due_date": f.due_date.isoformat() if f.due_date else None,
                "days_overdue": days_overdue(f.due_date)
            }
            for f in fret_overdue
        ],
        "fddq": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "awb_number": f.awb_number,
                "amount": float(f.amount) if f.amount else 0,
                "due_date": f.due_date.isoformat() if f.due_date else None,
                "days_overdue": days_overdue(f.due_date)
            }
            for f in fddq_overdue
        ],
        "total_overdue_amount": sum(float(f.amount or 0) for f in fret_overdue) + sum(float(f.amount or 0) for f in fddq_overdue),
        "total_overdue_count": len(fret_overdue) + len(fddq_overdue)
    }


@app.get("/api/accounting/export")
def export_invoices(
    type: str = Query(..., description="Invoice type: fret, fddq, or all"),
    format: str = Query("csv", description="Export format: csv"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """Export invoices to CSV format."""
    from fastapi.responses import StreamingResponse
    from sqlalchemy import extract
    import csv
    import io

    # Build query based on type
    if type == "fret":
        query = db.query(FretInvoice)
        if year:
            query = query.filter(extract('year', FretInvoice.invoice_date) == year)
        if month:
            query = query.filter(extract('month', FretInvoice.invoice_date) == month)
        if status:
            query = query.filter(FretInvoice.status == status)
        invoices = query.order_by(FretInvoice.invoice_date.desc()).all()

        # Create CSV
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Numero", "Date Facture", "Date Echeance", "Montant TTC",
            "Montant HT", "TVA", "Statut", "Statut Odoo", "Client"
        ])
        for inv in invoices:
            writer.writerow([
                inv.invoice_number,
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_untaxed or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_tax or 0):.2f}".replace(".", ","),
                inv.status or "",
                inv.odoo_status or "",
                inv.partner_name or ""
            ])

    elif type == "fddq":
        query = db.query(FddqInvoice)
        if year:
            query = query.filter(extract('year', FddqInvoice.invoice_date) == year)
        if month:
            query = query.filter(extract('month', FddqInvoice.invoice_date) == month)
        if status:
            query = query.filter(FddqInvoice.status == status)
        invoices = query.order_by(FddqInvoice.invoice_date.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Numero", "AWB", "Reference DDQ", "Date Facture", "Date Echeance",
            "Montant TTC", "Montant HT", "TVA", "Valeur Douane", "Statut", "Expediteur"
        ])
        for inv in invoices:
            writer.writerow([
                inv.invoice_number,
                inv.awb_number or "",
                inv.ddq_reference or "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_untaxed or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_tax or 0):.2f}".replace(".", ","),
                f"{float(inv.customs_value or 0):.2f}".replace(".", ","),
                inv.status or "",
                inv.shipper_name or ""
            ])

    else:  # all - combined export
        fret_invoices = db.query(FretInvoice).order_by(FretInvoice.invoice_date.desc()).all()
        fddq_invoices = db.query(FddqInvoice).order_by(FddqInvoice.invoice_date.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Type", "Numero", "AWB", "Date Facture", "Date Echeance",
            "Montant TTC", "Statut"
        ])
        for inv in fret_invoices:
            writer.writerow([
                "FRET",
                inv.invoice_number,
                "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                inv.status or ""
            ])
        for inv in fddq_invoices:
            writer.writerow([
                "FDDQ",
                inv.invoice_number,
                inv.awb_number or "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                inv.status or ""
            ])

    output.seek(0)

    # Generate filename
    filename_parts = ["export", type]
    if year:
        filename_parts.append(str(year))
    if month:
        filename_parts.append(f"{month:02d}")
    filename = "_".join(filename_parts) + ".csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


# ============== Payment Proof Endpoints ==============

@app.post("/api/payment-proof/{invoice_type}/{invoice_id}")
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


@app.get("/api/payment-proof/{proof_id}")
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


@app.delete("/api/payment-proof/{proof_id}")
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


# ============== Notes Endpoints ==============

class NoteCreate(BaseModel):
    content: str


class NoteUpdate(BaseModel):
    content: str


@app.get("/api/notes/{invoice_type}/{invoice_id}")
def get_invoice_notes(
    invoice_type: str,
    invoice_id: int,
    db: Session = Depends(get_db)
):
    """Get all notes for an invoice."""
    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    notes = db.query(InvoiceNote).filter(
        InvoiceNote.invoice_type == invoice_type,
        InvoiceNote.invoice_id == invoice_id
    ).order_by(InvoiceNote.created_at.desc()).all()

    return {
        "notes": [
            {
                "id": note.id,
                "content": note.content,
                "created_at": note.created_at.isoformat() if note.created_at else None,
                "updated_at": note.updated_at.isoformat() if note.updated_at else None
            }
            for note in notes
        ]
    }


@app.post("/api/notes/{invoice_type}/{invoice_id}")
def create_invoice_note(
    invoice_type: str,
    invoice_id: int,
    note_data: NoteCreate,
    db: Session = Depends(get_db)
):
    """Create a new note for an invoice."""
    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    # Validate invoice exists
    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    note = InvoiceNote(
        invoice_type=invoice_type,
        invoice_id=invoice_id,
        content=note_data.content
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None
    }


@app.put("/api/notes/{note_id}")
def update_invoice_note(
    note_id: int,
    note_data: NoteUpdate,
    db: Session = Depends(get_db)
):
    """Update an existing note."""
    note = db.query(InvoiceNote).filter(InvoiceNote.id == note_id).first()

    if not note:
        raise HTTPException(status_code=404, detail="Note not found")

    note.content = note_data.content
    db.commit()
    db.refresh(note)

    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None
    }


@app.delete("/api/notes/{note_id}")
def delete_invoice_note(note_id: int, db: Session = Depends(get_db)):
    """Delete a note."""
    note = db.query(InvoiceNote).filter(InvoiceNote.id == note_id).first()

    if not note:
        raise HTTPException(status_code=404, detail="Note not found")

    db.delete(note)
    db.commit()

    return {"status": "deleted", "id": note_id}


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


@app.get("/api/tracking")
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


@app.get("/api/tracking/stats")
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


@app.post("/api/tracking")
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


@app.get("/api/tracking/{tracking_id}")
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


@app.patch("/api/tracking/{tracking_id}")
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


@app.delete("/api/tracking/{tracking_id}")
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


@app.post("/api/tracking/{tracking_id}/refresh")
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


@app.post("/api/tracking/{tracking_id}/receipt")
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


@app.delete("/api/tracking/{tracking_id}/receipt")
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


@app.post("/api/tracking/import-receipt")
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
    from .pdf_parser import PdfParser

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
            from .models import DeliveryDateLog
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


@app.get("/api/tracking/{tracking_id}/receipt")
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


@app.post("/api/tracking/refresh-all")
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


@app.post("/api/tracking/assign-user")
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


@app.post("/api/tracking/reparse-receipts")
async def reparse_all_receipts(db: Session = Depends(get_db)):
    """
    Re-parse all existing receipt PDFs to update address and destination data.
    Useful after improving the parser to extract more data from receipts.
    """
    from .pdf_parser import PdfParser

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


@app.post("/api/tracking/match-invoices")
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
    from datetime import timedelta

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


@app.post("/api/tracking/cleanup")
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


@app.post("/api/tracking/cleanup-delivered")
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
    from datetime import timedelta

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
        from .dhl_tracking import Ship24TrackingClient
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


@app.post("/api/invoices/deduplicate")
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
    from sqlalchemy import func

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


@app.post("/api/webhooks/ship24")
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


@app.get("/api/webhooks/ship24/config")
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


@app.post("/api/webhooks/ship24/test")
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


# ============== Push Notifications ==============

class PushSubscriptionRequest(BaseModel):
    """Request model for push subscription."""
    endpoint: str
    keys: dict  # Contains p256dh and auth


@app.get("/api/push/vapid-public-key")
async def get_vapid_public_key():
    """Get the VAPID public key for client-side push subscription."""
    if not push_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Push notifications not configured - VAPID keys missing"
        )
    return {"public_key": push_service.get_public_key()}


@app.post("/api/push/subscribe")
async def subscribe_push(
    request: Request,
    subscription: PushSubscriptionRequest,
    db: Session = Depends(get_db)
):
    """Subscribe to push notifications."""
    if not push_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Push notifications not configured"
        )

    # Check if subscription already exists
    existing = db.query(PushSubscription).filter(
        PushSubscription.endpoint == subscription.endpoint
    ).first()

    if existing:
        # Reactivate if inactive
        existing.is_active = True
        existing.p256dh_key = subscription.keys.get("p256dh", "")
        existing.auth_key = subscription.keys.get("auth", "")
        existing.user_agent = request.headers.get("user-agent", "")[:300]
        db.commit()
        return {"status": "updated", "id": existing.id}

    # Create new subscription
    new_sub = PushSubscription(
        endpoint=subscription.endpoint,
        p256dh_key=subscription.keys.get("p256dh", ""),
        auth_key=subscription.keys.get("auth", ""),
        user_agent=request.headers.get("user-agent", "")[:300],
        is_active=True
    )
    db.add(new_sub)
    db.commit()
    db.refresh(new_sub)

    logger.info(f"New push subscription created: {new_sub.id}")
    return {"status": "subscribed", "id": new_sub.id}


@app.post("/api/push/unsubscribe")
async def unsubscribe_push(
    subscription: PushSubscriptionRequest,
    db: Session = Depends(get_db)
):
    """Unsubscribe from push notifications."""
    existing = db.query(PushSubscription).filter(
        PushSubscription.endpoint == subscription.endpoint
    ).first()

    if existing:
        existing.is_active = False
        db.commit()
        return {"status": "unsubscribed"}

    return {"status": "not_found"}


@app.post("/api/push/test")
async def test_push_notification(db: Session = Depends(get_db)):
    """Send a test push notification to all active subscriptions."""
    if not push_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Push notifications not configured"
        )

    results = await push_service.send_to_all(
        db=db,
        title="Test Notification",
        body="Les notifications push fonctionnent correctement!",
        notification_type="test"
    )

    return {
        "status": "sent",
        "results": results
    }


@app.get("/api/push/status")
async def get_push_status(db: Session = Depends(get_db)):
    """Get push notification status and subscription count."""
    active_count = db.query(PushSubscription).filter(
        PushSubscription.is_active == True
    ).count()

    return {
        "configured": push_service.is_configured(),
        "active_subscriptions": active_count
    }


# ============== Static Files (Frontend) ==============

# Path to frontend build directory
FRONTEND_DIR = Path(__file__).parent.parent / "frontend" / "dist"

# Mount static assets if frontend is built
if FRONTEND_DIR.exists():
    # Mount static assets (JS, CSS, images)
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")

    # Serve service worker with correct MIME type
    @app.get("/sw.js")
    async def serve_service_worker():
        """Serve the service worker script."""
        sw_file = FRONTEND_DIR / "sw.js"
        if sw_file.exists():
            return FileResponse(sw_file, media_type="application/javascript")
        raise HTTPException(status_code=404, detail="Service worker not found")

    # Serve manifest.json
    @app.get("/manifest.json")
    async def serve_manifest():
        """Serve the PWA manifest."""
        manifest_file = FRONTEND_DIR / "manifest.json"
        if manifest_file.exists():
            return FileResponse(manifest_file, media_type="application/json")
        raise HTTPException(status_code=404, detail="Manifest not found")

    # Serve PWA icons
    @app.get("/icon-192.png")
    async def serve_icon_192():
        icon_file = FRONTEND_DIR / "icon-192.png"
        if icon_file.exists():
            return FileResponse(icon_file, media_type="image/png")
        raise HTTPException(status_code=404, detail="Icon not found")

    @app.get("/icon-512.png")
    async def serve_icon_512():
        icon_file = FRONTEND_DIR / "icon-512.png"
        if icon_file.exists():
            return FileResponse(icon_file, media_type="image/png")
        raise HTTPException(status_code=404, detail="Icon not found")

    @app.get("/icon.svg")
    async def serve_icon_svg():
        icon_file = FRONTEND_DIR / "icon.svg"
        if icon_file.exists():
            return FileResponse(icon_file, media_type="image/svg+xml")
        raise HTTPException(status_code=404, detail="Icon not found")

    # Serve index.html for all non-API routes (SPA routing)
    @app.get("/{full_path:path}")
    async def serve_spa(request: Request, full_path: str):
        """Serve the React SPA for all non-API routes."""
        # Don't intercept API routes
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")

        index_file = FRONTEND_DIR / "index.html"
        if index_file.exists():
            return FileResponse(index_file, media_type="text/html")

        raise HTTPException(status_code=404, detail="Frontend not built")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
