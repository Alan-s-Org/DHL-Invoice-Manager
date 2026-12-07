"""FastAPI application for Gestion Factures DHL."""
import os
import asyncio
import logging
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from dotenv import load_dotenv

from .database import engine, SessionLocal, is_mysql, is_postgresql
from .models import SyncLog, Base, TrackedShipment, User
from .dhl_tracking import tracking_service
from .sync_manager import sync_manager
from .auth import AuthMiddleware, is_multi_tenant_mode
from .tenancy import adopt_unowned_rows
from .common import logger, load_settings_from_db
from .routers import (
    sync, home, invoices, payments, pdfs, shipments,
    auth as auth_routes, accounting, admin, notes, tracking, parcels, envois, push,
)
from .routers.sync import run_api_sync_task

load_dotenv()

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

# Routers are included in the order the routes used to be declared, so a
# literal path still wins over a parameterised one exactly as before.
app.include_router(sync.router)
app.include_router(home.router)
app.include_router(invoices.router)
app.include_router(payments.router)
app.include_router(pdfs.router)
app.include_router(shipments.router)
app.include_router(auth_routes.router)
app.include_router(accounting.router)
app.include_router(admin.router)
app.include_router(notes.router)
app.include_router(tracking.router)
app.include_router(parcels.router)
app.include_router(envois.router)
app.include_router(push.router)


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
