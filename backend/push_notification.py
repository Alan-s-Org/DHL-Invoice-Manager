"""SSE-based notification service for tracking updates."""
import logging
from datetime import datetime
from typing import Dict, Any

logger = logging.getLogger("tracking-notification")


class TrackingNotificationService:
    """Service for sending tracking notifications via SSE."""

    def __init__(self):
        self._subscribers = []

    def is_configured(self) -> bool:
        """SSE notifications are always available."""
        return True

    async def notify_tracking_update(
        self,
        db,
        awb_number: str,
        old_status: str,
        new_status: str,
        location: str = None,
        shipment_type: str = "incoming"
    ) -> Dict[str, int]:
        """
        Broadcast tracking status change via SSE.

        Args:
            db: Database session (unused but kept for compatibility)
            awb_number: The AWB number
            old_status: Previous tracking status
            new_status: New tracking status
            location: Current location
            shipment_type: 'incoming' or 'outgoing'
        """
        # Don't notify if status hasn't changed
        if old_status == new_status:
            return {"sent": 0}

        # Import here to avoid circular imports
        from .sync_manager import sync_manager

        # Determine notification type and message
        status_emoji = {
            "pending": "📦",
            "in_transit": "🚚",
            "out_for_delivery": "🛵",
            "delivered": "✅",
            "exception": "⚠️"
        }

        emoji = status_emoji.get(new_status, "📦")
        direction = "Entrant" if shipment_type == "incoming" else "Sortant"

        if new_status == "delivered":
            title = f"{emoji} Colis livré!"
            body = f"AWB {awb_number} ({direction}) a été livré"
            notification_type = "delivered"
        elif new_status == "exception":
            title = f"{emoji} Alerte colis"
            body = f"AWB {awb_number} ({direction}) - Exception signalée"
            notification_type = "exception"
        elif new_status == "out_for_delivery":
            title = f"{emoji} Livraison en cours"
            body = f"AWB {awb_number} ({direction}) est en cours de livraison"
            notification_type = "status_change"
        else:
            title = f"{emoji} Mise à jour tracking"
            body = f"AWB {awb_number} ({direction}): {new_status.replace('_', ' ').title()}"
            notification_type = "status_change"

        if location:
            body += f" - {location}"

        # Broadcast via SSE
        notification_data = {
            "type": "tracking_update",
            "notification_type": notification_type,
            "title": title,
            "body": body,
            "awb_number": awb_number,
            "old_status": old_status,
            "new_status": new_status,
            "location": location,
            "shipment_type": shipment_type,
            "timestamp": datetime.utcnow().isoformat()
        }

        try:
            await sync_manager.broadcast(None, notification_data)
            logger.info(f"Tracking notification sent: {title}")
            return {"sent": 1}
        except Exception as e:
            logger.error(f"Failed to broadcast tracking notification: {e}")
            return {"sent": 0, "error": str(e)}


# Global service instance
push_service = TrackingNotificationService()
