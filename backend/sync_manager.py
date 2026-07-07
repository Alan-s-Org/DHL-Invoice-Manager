"""Sync manager with real-time progress updates via SSE."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List, Set
from dataclasses import dataclass, field, asdict
from enum import Enum


class SyncPhase(str, Enum):
    CONNECTING = "connecting"
    FETCHING_FRET = "fetching_fret"
    PROCESSING_FRET = "processing_fret"
    DOWNLOADING_FRET = "downloading_fret"
    PARSING_FRET = "parsing_fret"
    FETCHING_FDDQ = "fetching_fddq"
    PROCESSING_FDDQ = "processing_fddq"
    DOWNLOADING_FDDQ = "downloading_fddq"
    PARSING_FDDQ = "parsing_fddq"
    PARSING_DOCUMENTS = "parsing_documents"
    MATCHING = "matching"
    CREATING_SHIPMENTS = "creating_shipments"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ERROR = "error"


@dataclass
class SyncProgress:
    """Tracks sync progress for SSE updates."""
    sync_id: int
    phase: SyncPhase = SyncPhase.CONNECTING
    message: str = ""
    progress_percent: int = 0
    # Current action details
    current_action: str = ""  # e.g., "Downloading PDF", "Parsing invoice"
    current_item: str = ""    # e.g., invoice number being processed
    # FRET stats
    fret_total: int = 0
    fret_processed: int = 0
    fret_new: int = 0
    fret_updated: int = 0
    fret_skipped: int = 0
    fret_downloading: int = 0  # Currently downloading
    fret_parsing: int = 0      # Currently parsing
    fret_pdfs_needed: int = 0  # PDFs that need downloading
    fret_pdfs_downloaded: int = 0  # PDFs successfully downloaded
    # FDDQ stats
    fddq_total: int = 0
    fddq_processed: int = 0
    fddq_new: int = 0
    fddq_updated: int = 0
    fddq_skipped: int = 0
    fddq_downloading: int = 0
    fddq_parsing: int = 0
    fddq_pdfs_needed: int = 0  # PDFs that need downloading
    fddq_pdfs_downloaded: int = 0  # PDFs successfully downloaded
    # Documents
    documents_total: int = 0
    documents_parsed: int = 0
    documents_downloaded: int = 0
    # Results
    matches_new: int = 0
    shipments_created: int = 0
    new_unpaid_invoices: List[Dict] = field(default_factory=list)
    error: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
    # Time estimation
    elapsed_seconds: float = 0.0
    estimated_remaining_seconds: Optional[float] = None
    items_per_second: float = 0.0

    def to_dict(self) -> Dict:
        return {
            "sync_id": self.sync_id,
            "phase": self.phase.value,
            "message": self.message,
            "progress_percent": self.progress_percent,
            "current_action": self.current_action,
            "current_item": self.current_item,
            "fret": {
                "total": self.fret_total,
                "processed": self.fret_processed,
                "new": self.fret_new,
                "updated": self.fret_updated,
                "skipped": self.fret_skipped,
                "downloading": self.fret_downloading,
                "parsing": self.fret_parsing,
                "pdfs_needed": self.fret_pdfs_needed,
                "pdfs_downloaded": self.fret_pdfs_downloaded,
            },
            "fddq": {
                "total": self.fddq_total,
                "processed": self.fddq_processed,
                "new": self.fddq_new,
                "updated": self.fddq_updated,
                "skipped": self.fddq_skipped,
                "downloading": self.fddq_downloading,
                "parsing": self.fddq_parsing,
                "pdfs_needed": self.fddq_pdfs_needed,
                "pdfs_downloaded": self.fddq_pdfs_downloaded,
            },
            "documents": {
                "total": self.documents_total,
                "parsed": self.documents_parsed,
                "downloaded": self.documents_downloaded,
            },
            "matches_new": self.matches_new,
            "shipments_created": self.shipments_created,
            "new_unpaid_invoices": self.new_unpaid_invoices,
            "error": self.error,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "time": {
                "elapsed_seconds": round(self.elapsed_seconds, 1),
                "estimated_remaining_seconds": round(self.estimated_remaining_seconds, 1) if self.estimated_remaining_seconds else None,
                "items_per_second": round(self.items_per_second, 2),
                "elapsed_formatted": self._format_duration(self.elapsed_seconds),
                "remaining_formatted": self._format_duration(self.estimated_remaining_seconds) if self.estimated_remaining_seconds else None,
            },
        }

    def _format_duration(self, seconds: float) -> str:
        """Format duration in human-readable format."""
        if seconds < 60:
            return f"{int(seconds)}s"
        elif seconds < 3600:
            minutes = int(seconds // 60)
            secs = int(seconds % 60)
            return f"{minutes}m {secs}s"
        else:
            hours = int(seconds // 3600)
            minutes = int((seconds % 3600) // 60)
            return f"{hours}h {minutes}m"

    def update_time_estimate(self, start_time: datetime):
        """Update elapsed time and estimate remaining time based on progress."""
        now = datetime.now(timezone.utc)
        self.elapsed_seconds = (now - start_time).total_seconds()

        # Calculate items per second and estimate remaining time
        total_items = self.fret_total + self.fddq_total + self.documents_total
        processed_items = self.fret_processed + self.fddq_processed + self.documents_parsed

        if processed_items > 0 and self.elapsed_seconds > 0:
            self.items_per_second = processed_items / self.elapsed_seconds
            remaining_items = total_items - processed_items
            if self.items_per_second > 0:
                self.estimated_remaining_seconds = remaining_items / self.items_per_second
            else:
                self.estimated_remaining_seconds = None
        else:
            self.items_per_second = 0.0
            self.estimated_remaining_seconds = None


class SyncManager:
    """Manages sync state and SSE subscriptions."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._subscribers: Dict[int, Set[asyncio.Queue]] = {}  # sync_id -> queues
        self._global_subscribers: Set[asyncio.Queue] = set()  # For notifications
        self._current_sync: Optional[SyncProgress] = None
        self._sync_lock = asyncio.Lock()
        # Auto-sync config (persisted to DB)
        self._auto_sync_enabled = True
        self._auto_sync_interval_minutes = 15
        self._last_sync_time: Optional[datetime] = None
        self._scheduler_task: Optional[asyncio.Task] = None
        self._cancel_requested: bool = False
        # Auto-tracking refresh config (persisted to DB)
        self._auto_tracking_enabled = True
        self._auto_tracking_interval_minutes = 20  # Default: 20 min (optimal for ~250 API calls/day)
        self._last_tracking_refresh_time: Optional[datetime] = None
        self._tracking_scheduler_task: Optional[asyncio.Task] = None

    def subscribe(self, sync_id: Optional[int] = None) -> asyncio.Queue:
        """Subscribe to sync updates."""
        queue = asyncio.Queue()
        if sync_id is not None:
            if sync_id not in self._subscribers:
                self._subscribers[sync_id] = set()
            self._subscribers[sync_id].add(queue)
        else:
            self._global_subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue, sync_id: Optional[int] = None):
        """Unsubscribe from sync updates."""
        if sync_id is not None and sync_id in self._subscribers:
            self._subscribers[sync_id].discard(queue)
        self._global_subscribers.discard(queue)

    async def broadcast(self, sync_id: int, data: Dict):
        """Broadcast update to all subscribers."""
        event_data = json.dumps(data)

        # Notify sync-specific subscribers
        if sync_id in self._subscribers:
            dead_queues = []
            # Use list() to create a copy to avoid "Set changed size during iteration"
            for queue in list(self._subscribers[sync_id]):
                try:
                    await asyncio.wait_for(queue.put(event_data), timeout=1.0)
                except (asyncio.TimeoutError, Exception):
                    dead_queues.append(queue)
            for q in dead_queues:
                self._subscribers[sync_id].discard(q)

        # Notify global subscribers (for notifications)
        dead_global = []
        # Use list() to create a copy to avoid "Set changed size during iteration"
        for queue in list(self._global_subscribers):
            try:
                await asyncio.wait_for(queue.put(event_data), timeout=1.0)
            except (asyncio.TimeoutError, Exception):
                dead_global.append(queue)
        for q in dead_global:
            self._global_subscribers.discard(q)

    async def notify_event(self, payload: Dict):
        """Push an arbitrary event to all global SSE subscribers."""
        event_data = json.dumps({
            **payload,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        # Use list() to create a copy to avoid "Set changed size during iteration"
        for queue in list(self._global_subscribers):
            try:
                await asyncio.wait_for(queue.put(event_data), timeout=1.0)
            except:
                pass

    async def notify_new_unpaid(self, invoices: List[Dict]):
        """Send notification about new unpaid invoices."""
        if not invoices:
            return
        await self.notify_event({
            "type": "new_unpaid_invoices",
            "invoices": invoices,
        })

    async def notify_payment_update(self, invoices: List[Dict]):
        """Notify clients that payment status changed for these invoices.

        The frontend uses this to refresh invoice lists/details live,
        without any user action.
        """
        if not invoices:
            return
        await self.notify_event({
            "type": "payment_update",
            "invoices": invoices,
        })

    def get_current_sync(self) -> Optional[SyncProgress]:
        return self._current_sync

    def is_syncing(self) -> bool:
        return self._current_sync is not None and self._current_sync.phase not in [
            SyncPhase.COMPLETED, SyncPhase.ERROR, SyncPhase.CANCELLED
        ]

    def request_cancel(self) -> bool:
        """Request cancellation of current sync."""
        if self.is_syncing():
            self._cancel_requested = True
            return True
        return False

    def is_cancel_requested(self) -> bool:
        """Check if cancellation was requested."""
        return self._cancel_requested

    def clear_cancel(self):
        """Clear the cancellation flag (call at start of new sync)."""
        self._cancel_requested = False

    def set_auto_sync(self, enabled: bool, interval_minutes: int = 15):
        """Configure automatic sync."""
        self._auto_sync_enabled = enabled
        self._auto_sync_interval_minutes = interval_minutes

    def get_auto_sync_config(self) -> Dict:
        # Format datetime properly - replace tzinfo to get clean ISO format
        def format_dt(dt):
            if dt is None:
                return None
            # If timezone-aware, convert to UTC and use Z suffix
            if dt.tzinfo is not None:
                dt_utc = dt.astimezone(timezone.utc)
                return dt_utc.strftime('%Y-%m-%dT%H:%M:%S') + 'Z'
            return dt.isoformat() + 'Z'

        next_sync = None
        if self._last_sync_time and self._auto_sync_enabled:
            next_sync = self._last_sync_time + timedelta(minutes=self._auto_sync_interval_minutes)

        return {
            "enabled": self._auto_sync_enabled,
            "interval_minutes": self._auto_sync_interval_minutes,
            "last_sync": format_dt(self._last_sync_time),
            "next_sync": format_dt(next_sync),
        }

    # ============== AUTO-TRACKING REFRESH CONFIG ==============

    def set_auto_tracking(self, enabled: bool, interval_minutes: int = 60):
        """Configure automatic tracking refresh."""
        self._auto_tracking_enabled = enabled
        self._auto_tracking_interval_minutes = interval_minutes

    def get_auto_tracking_config(self) -> Dict:
        # Format datetime properly - replace tzinfo to get clean ISO format
        def format_dt(dt):
            if dt is None:
                return None
            # If timezone-aware, convert to UTC and use Z suffix
            if dt.tzinfo is not None:
                dt_utc = dt.astimezone(timezone.utc)
                return dt_utc.strftime('%Y-%m-%dT%H:%M:%S') + 'Z'
            return dt.isoformat() + 'Z'

        next_refresh = None
        if self._last_tracking_refresh_time and self._auto_tracking_enabled:
            next_refresh = self._last_tracking_refresh_time + timedelta(minutes=self._auto_tracking_interval_minutes)

        return {
            "enabled": self._auto_tracking_enabled,
            "interval_minutes": self._auto_tracking_interval_minutes,
            "last_refresh": format_dt(self._last_tracking_refresh_time),
            "next_refresh": format_dt(next_refresh),
        }

    def update_last_tracking_refresh(self):
        """Update the last tracking refresh time."""
        self._last_tracking_refresh_time = datetime.now(timezone.utc)

    async def start_scheduler(self, sync_callback):
        """Start the auto-sync scheduler."""
        async def scheduler_loop():
            # Trigger immediate sync on startup if enabled
            if self._auto_sync_enabled:
                print(f"[AUTO-SYNC] Startup sync triggered")
                try:
                    await sync_callback()
                except Exception as e:
                    print(f"[AUTO-SYNC] Startup sync error: {e}")

            while True:
                try:
                    await asyncio.sleep(60)  # Check every minute

                    if not self._auto_sync_enabled:
                        continue

                    if self.is_syncing():
                        continue

                    # Check if it's time for auto sync
                    if self._last_sync_time is None:
                        # First sync
                        print(f"[AUTO-SYNC] No previous sync, triggering first sync")
                        await sync_callback()
                    else:
                        now = datetime.now(timezone.utc)
                        time_since_last = now - self._last_sync_time
                        minutes_since = time_since_last.total_seconds() / 60
                        if time_since_last >= timedelta(minutes=self._auto_sync_interval_minutes):
                            print(f"[AUTO-SYNC] {minutes_since:.1f} min since last sync, triggering auto-sync")
                            await sync_callback()

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    print(f"Scheduler error: {e}")

        self._scheduler_task = asyncio.create_task(scheduler_loop())

    def stop_scheduler(self):
        """Stop the auto-sync scheduler."""
        if self._scheduler_task:
            self._scheduler_task.cancel()
            self._scheduler_task = None

    # ============== TRACKING REFRESH SCHEDULER ==============

    async def start_tracking_scheduler(self, tracking_refresh_callback):
        """Start the auto-tracking refresh scheduler."""
        async def tracking_scheduler_loop():
            while True:
                try:
                    await asyncio.sleep(60)  # Check every minute

                    if not self._auto_tracking_enabled:
                        continue

                    # Check if it's time for tracking refresh
                    if self._last_tracking_refresh_time is None:
                        # First refresh after startup - wait for interval
                        self._last_tracking_refresh_time = datetime.now(timezone.utc)
                    else:
                        time_since_last = datetime.now(timezone.utc) - self._last_tracking_refresh_time
                        if time_since_last >= timedelta(minutes=self._auto_tracking_interval_minutes):
                            try:
                                await tracking_refresh_callback()
                                self._last_tracking_refresh_time = datetime.now(timezone.utc)
                            except Exception as e:
                                print(f"Auto-tracking refresh error: {e}")

                except asyncio.CancelledError:
                    break
                except Exception as e:
                    print(f"Tracking scheduler error: {e}")

        self._tracking_scheduler_task = asyncio.create_task(tracking_scheduler_loop())

    def stop_tracking_scheduler(self):
        """Stop the auto-tracking refresh scheduler."""
        if self._tracking_scheduler_task:
            self._tracking_scheduler_task.cancel()
            self._tracking_scheduler_task = None


# Global instance
sync_manager = SyncManager()
