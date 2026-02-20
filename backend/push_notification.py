"""Web Push notification service for tracking updates."""
import os
import json
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List

from pywebpush import webpush, WebPushException
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("push-notification")

# VAPID keys for Web Push
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_CLAIMS_EMAIL = os.getenv("VAPID_CLAIMS_EMAIL", "mailto:admin@example.com")


class PushNotificationService:
    """Service for sending Web Push notifications."""

    def __init__(self):
        self.public_key = VAPID_PUBLIC_KEY
        self.private_key = VAPID_PRIVATE_KEY
        self.claims_email = VAPID_CLAIMS_EMAIL

    def is_configured(self) -> bool:
        """Check if VAPID keys are configured."""
        return bool(self.public_key and self.private_key)

    def get_public_key(self) -> str:
        """Get the VAPID public key for client subscription."""
        return self.public_key

    async def send_notification(
        self,
        subscription_info: Dict[str, Any],
        title: str,
        body: str,
        icon: str = "/icon-192.png",
        badge: str = "/icon-192.png",
        tag: str = None,
        data: Dict[str, Any] = None,
        notification_type: str = "status_change"
    ) -> bool:
        """
        Send a push notification to a single subscription.

        Returns True if sent successfully, False otherwise.
        """
        if not self.is_configured():
            logger.warning("Push notifications not configured - missing VAPID keys")
            return False

        payload = {
            "title": title,
            "body": body,
            "icon": icon,
            "badge": badge,
            "tag": tag or "dhl-notification",
            "notification_type": notification_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data or {}
        }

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
            # Return False for expired/invalid subscriptions
            if e.response and e.response.status_code in (404, 410):
                logger.info("Subscription expired or invalid")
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

        Returns dict with sent, failed counts.
        """
        from .models import PushSubscription

        results = {"sent": 0, "failed": 0, "removed": 0}

        if not self.is_configured():
            logger.warning("Push notifications not configured")
            return results

        subscriptions = db.query(PushSubscription).filter(
            PushSubscription.is_active == True
        ).all()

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
                notification_type=notification_type,
                **kwargs
            )

            if success:
                results["sent"] += 1
                sub.last_used_at = datetime.now(timezone.utc)
            else:
                results["failed"] += 1
                # Mark as inactive if failed
                sub.is_active = False
                results["removed"] += 1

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
        """
        # Don't notify if status hasn't changed
        if old_status == new_status:
            return {"sent": 0, "failed": 0, "removed": 0}

        # Determine notification message
        status_emoji = {
            "pending": "",
            "in_transit": "",
            "out_for_delivery": "",
            "delivered": "",
            "exception": ""
        }

        emoji = status_emoji.get(new_status, "")
        direction = "Entrant" if shipment_type == "incoming" else "Sortant"

        if new_status == "delivered":
            title = f"{emoji} Colis livre!"
            body = f"AWB {awb_number} ({direction}) a ete livre"
            notification_type = "delivered"
        elif new_status == "exception":
            title = f"{emoji} Alerte colis"
            body = f"AWB {awb_number} ({direction}) - Exception signalee"
            notification_type = "exception"
        elif new_status == "out_for_delivery":
            title = f"{emoji} Livraison en cours"
            body = f"AWB {awb_number} ({direction}) est en cours de livraison"
            notification_type = "status_change"
        else:
            title = f"{emoji} Mise a jour tracking"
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
            data={"awb": awb_number, "status": new_status, "url": "/tracking"}
        )

    async def notify_location_event(
        self,
        db,
        awb_number: str,
        location: str,
        description: str,
        event_type: str,
        shipment_type: str = "incoming"
    ) -> Dict[str, int]:
        """
        Send notification for a watched location event (arrival, departure, delay).
        """
        direction = "Entrant" if shipment_type == "incoming" else "Sortant"

        if event_type == "departure":
            title = f"Colis parti de {location}"
        elif event_type == "delay":
            title = f"Colis retarde - {location}" if location else "Colis retarde"
        else:
            title = f"Colis arrive a {location}"

        body = f"AWB {awb_number} ({direction}) - {description}"

        return await self.send_to_all(
            db=db,
            title=title,
            body=body,
            notification_type=f"location_{event_type}",
            tag=f"location-{event_type}-{awb_number}-{location.replace(' ', '_')}",
            data={"awb": awb_number, "location": location, "event_type": event_type, "url": "/tracking"}
        )

    async def notify_price_discrepancy(
        self,
        db,
        awb_number: str,
        quote_amount_usd: float,
        actual_amount_usd: float,
        invoice_number: str,
        shipment_type: str = "outgoing"
    ) -> Dict[str, int]:
        """
        Send notification when there's a discrepancy between quoted and actual invoice amount.
        """
        difference = actual_amount_usd - quote_amount_usd
        diff_percent = (difference / quote_amount_usd * 100) if quote_amount_usd else 0

        if difference > 0:
            emoji = ""
            diff_text = f"+{difference:.2f} USD (+{diff_percent:.1f}%)"
        else:
            emoji = ""
            diff_text = f"{difference:.2f} USD ({diff_percent:.1f}%)"

        title = f"{emoji} Ecart de prix detecte"
        body = f"AWB {awb_number}: Estime {quote_amount_usd:.2f} USD vs Facture {actual_amount_usd:.2f} USD ({diff_text})"

        return await self.send_to_all(
            db=db,
            title=title,
            body=body,
            notification_type="price_discrepancy",
            tag=f"price-{awb_number}",
            data={
                "awb": awb_number,
                "quote_amount_usd": quote_amount_usd,
                "actual_amount_usd": actual_amount_usd,
                "difference": difference,
                "difference_percent": diff_percent,
                "invoice_number": invoice_number,
                "url": "/tracking"
            }
        )

    async def notify_new_invoices(
        self,
        db,
        invoices: list
    ) -> Dict[str, int]:
        """
        Send notification for new unpaid invoices from Odoo sync.
        """
        if not invoices:
            return {"sent": 0, "failed": 0, "removed": 0}

        # Count by type
        fret_count = sum(1 for inv in invoices if inv.get("type") == "fret")
        fddq_count = sum(1 for inv in invoices if inv.get("type") == "fddq")

        # Calculate total amount
        total_amount = sum(inv.get("amount", 0) or 0 for inv in invoices)

        # Build message
        parts = []
        if fret_count:
            parts.append(f"{fret_count} FRET")
        if fddq_count:
            parts.append(f"{fddq_count} FDDQ")

        title = "Nouvelles factures"
        body = f"{', '.join(parts)} - Total: {total_amount:.2f} EUR"

        return await self.send_to_all(
            db=db,
            title=title,
            body=body,
            notification_type="new_invoices",
            tag="new-invoices",
            data={"count": len(invoices), "url": "/invoices"}
        )


# Global service instance
push_service = PushNotificationService()
