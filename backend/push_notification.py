"""Web Push notification service for tracking updates."""
import os
import json
import logging
from datetime import datetime
from typing import Optional, List, Dict, Any

from pywebpush import webpush, WebPushException
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("push-notification")

# VAPID keys for Web Push
# Generate with: openssl ecparam -genkey -name prime256v1 -out private_key.pem
# Then: openssl ec -in private_key.pem -pubout -out public_key.pem
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_CLAIMS_EMAIL = os.getenv("VAPID_CLAIMS_EMAIL", "mailto:admin@example.com")


class PushNotificationService:
    """Service for sending Web Push notifications."""

    def __init__(self):
        self.private_key = VAPID_PRIVATE_KEY
        self.public_key = VAPID_PUBLIC_KEY
        self.claims_email = VAPID_CLAIMS_EMAIL

    def is_configured(self) -> bool:
        """Check if VAPID keys are configured."""
        return bool(self.private_key and self.public_key)

    def get_public_key(self) -> str:
        """Get the VAPID public key for client subscription."""
        return self.public_key

    async def send_notification(
        self,
        subscription_info: Dict[str, Any],
        title: str,
        body: str,
        icon: str = "/favicon.ico",
        badge: str = "/favicon.ico",
        tag: str = None,
        data: Dict[str, Any] = None,
        url: str = None
    ) -> bool:
        """
        Send a push notification to a single subscription.

        Args:
            subscription_info: Dict with endpoint, keys.p256dh, keys.auth
            title: Notification title
            body: Notification body text
            icon: URL to notification icon
            badge: URL to badge icon
            tag: Unique tag to replace existing notifications
            data: Additional data to send
            url: URL to open when notification is clicked

        Returns:
            True if sent successfully, False otherwise
        """
        if not self.is_configured():
            logger.warning("Push notifications not configured - missing VAPID keys")
            return False

        payload = {
            "title": title,
            "body": body,
            "icon": icon,
            "badge": badge,
            "timestamp": datetime.utcnow().isoformat(),
        }

        if tag:
            payload["tag"] = tag
        if data:
            payload["data"] = data
        if url:
            payload["data"] = payload.get("data", {})
            payload["data"]["url"] = url

        try:
            webpush(
                subscription_info=subscription_info,
                data=json.dumps(payload),
                vapid_private_key=self.private_key,
                vapid_claims={"sub": self.claims_email}
            )
            logger.info(f"Push notification sent: {title}")
            return True

        except WebPushException as e:
            logger.error(f"Push notification failed: {e}")
            # Check if subscription is expired/invalid
            if e.response and e.response.status_code in (404, 410):
                logger.info("Subscription expired or invalid")
                return False
            return False

        except Exception as e:
            logger.error(f"Unexpected error sending push: {e}")
            return False

    async def send_to_all(
        self,
        db,
        title: str,
        body: str,
        notification_type: str = "status_change",
        **kwargs
    ) -> Dict[str, int]:
        """
        Send notification to all active subscriptions.

        Args:
            db: Database session
            title: Notification title
            body: Notification body
            notification_type: Type of notification (status_change, delivered, exception)
            **kwargs: Additional args for send_notification

        Returns:
            Dict with sent, failed, inactive counts
        """
        from .models import PushSubscription

        results = {"sent": 0, "failed": 0, "inactive": 0}

        if not self.is_configured():
            logger.warning("Push notifications not configured")
            return results

        # Get all active subscriptions that want this notification type
        query = db.query(PushSubscription).filter(PushSubscription.is_active == True)

        if notification_type == "status_change":
            query = query.filter(PushSubscription.notify_status_change == True)
        elif notification_type == "delivered":
            query = query.filter(PushSubscription.notify_delivered == True)
        elif notification_type == "exception":
            query = query.filter(PushSubscription.notify_exception == True)

        subscriptions = query.all()

        for sub in subscriptions:
            subscription_info = {
                "endpoint": sub.endpoint,
                "keys": {
                    "p256dh": sub.p256dh_key,
                    "auth": sub.auth_key
                }
            }

            success = await self.send_notification(
                subscription_info=subscription_info,
                title=title,
                body=body,
                **kwargs
            )

            if success:
                results["sent"] += 1
                sub.last_used_at = datetime.utcnow()
            else:
                results["failed"] += 1
                # Mark subscription as inactive if it failed
                sub.is_active = False
                results["inactive"] += 1

        db.commit()
        logger.info(f"Push notifications: {results}")
        return results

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
        Send notification for tracking status change.

        Args:
            db: Database session
            awb_number: The AWB number
            old_status: Previous tracking status
            new_status: New tracking status
            location: Current location
            shipment_type: 'incoming' or 'outgoing'
        """
        # Don't notify if status hasn't changed
        if old_status == new_status:
            return {"sent": 0, "failed": 0, "inactive": 0}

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

        return await self.send_to_all(
            db=db,
            title=title,
            body=body,
            notification_type=notification_type,
            tag=f"tracking-{awb_number}",
            url=f"/tracking?awb={awb_number}",
            data={"awb": awb_number, "status": new_status}
        )


# Global service instance
push_service = PushNotificationService()
