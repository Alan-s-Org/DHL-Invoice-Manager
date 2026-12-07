"""Helpers and settings shared by the API routers."""
import os
import logging
from datetime import datetime, timezone
from pathlib import Path


from .database import SessionLocal
from .sync_manager import sync_manager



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


PDF_STORAGE_PATH = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
PROOFS_STORAGE_PATH = PDF_STORAGE_PATH / "proofs"
PROOFS_STORAGE_PATH.mkdir(parents=True, exist_ok=True)
