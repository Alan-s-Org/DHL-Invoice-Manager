"""API routes: push."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    PushSubscription
)
from ..push_notification import push_service
from pydantic import BaseModel

from ..common import (
    logger,
)

router = APIRouter()


# ============== Push Notifications ==============

class PushSubscriptionRequest(BaseModel):
    """Request model for push subscription."""
    endpoint: str
    keys: dict  # Contains p256dh and auth


@router.get("/api/push/vapid-public-key")
async def get_vapid_public_key():
    """Get the VAPID public key for client-side push subscription."""
    if not push_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail="Push notifications not configured - VAPID keys missing"
        )
    return {"public_key": push_service.get_public_key()}


@router.post("/api/push/subscribe")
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


@router.post("/api/push/unsubscribe")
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


@router.post("/api/push/test")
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


@router.get("/api/push/status")
async def get_push_status(db: Session = Depends(get_db)):
    """Get push notification status and subscription count."""
    active_count = db.query(PushSubscription).filter(
        PushSubscription.is_active == True
    ).count()

    return {
        "configured": push_service.is_configured(),
        "active_subscriptions": active_count
    }
